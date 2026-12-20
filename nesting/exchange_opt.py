"""Reversible, count-raster search. Only integer-grid GEOS tests decide legality."""
from dataclasses import dataclass, replace
from math import ceil

import numpy as np
import shapely

from .bitmap_board import FastBoard, Mask, _raster_runs, _raster_stamp
from .model import Missing, Part, Placement, Plan, oriented_contours
from .solver import grid, poses, score
from .tail_opt import outer_area
from .validation import validate


@dataclass(slots=True)
class _Entry:
    uid: str
    copy: int
    angle: int
    x: int
    y: int
    w: int
    h: int
    geom: shapely.Polygon
    stamp_slice: tuple[slice, slice]
    fp: np.ndarray
    area: float
    holes: tuple = ()


def _poly(mask, x, y):
    if mask.hole_xys:
        if hasattr(mask, "_template"):
            return shapely.transform(mask._template, lambda coords: coords + (x, y))
        return shapely.Polygon(mask.xy + (x, y), [ring + (x, y) for ring in mask.hole_xys])
    return shapely.polygons(mask.xy + (x, y))


def _footprint(poly, xx, yy, *, fine_cells=None):
    """Sample cell centres with the shared exact-boundary scanline rasterizer."""
    return _raster_stamp(poly, xx, yy)


class CountBoard:
    """Column-major, Y-down board. Counts may overlap; exact material may not."""

    def __init__(self, project, placements=(), step_mm=.80, *, max_x=None, masks=None):
        self.parts = project.by_id()
        self.m, self.gap = grid(project.margin), grid(project.gap)
        self.W = grid(project.width) - 2 * self.m
        self.H = grid(project.height) - 2 * self.m
        self.max_x = self.W if max_x is None else min(self.W, max_x)
        self.allow_holes = project.allow_hole_nesting
        self.step = s = grid(step_mm)
        if s <= 0:
            raise ValueError("Raster step must be at least 0.01 mm")
        self._fine_shape = ceil(self.W / s), ceil(self.H / s)
        self._factor = k = 1 + 2 * (max(self._fine_shape) // 750)
        # For odd k, len(range(k//2, n, k)) == (n + k//2) // k, even
        # when the last coarse cell is partial. Its centre is (i + .5)*pitch.
        pitch = k * s
        shape = tuple((n + k//2) // k for n in self._fine_shape)
        self.counts = np.zeros(shape, dtype=np.int32)
        self.items: dict[tuple[str, int], _Entry] = {}
        self.buckets = {}
        self.bin = max(12 * s, round((self.W * self.H) ** .5 / 20))
        self._masks = {} if masks is None else masks
        self._holes = {}
        self._openings = None
        self._initial = {}
        self._scan = FastBoard(self.W, self.H, self.gap, pitch, self.m, 0)
        self._dirty = True
        self._integral = None
        for pl in placements:
            part = self.parts[pl.uid]
            mask = self.mask(part, pl.angle)
            x, y = grid(pl.x) - self.m, self.H + self.m - grid(pl.y) - mask.h
            self.place(self.entry(part, pl.copy, pl.angle, x, y))
            self._initial[pl.uid, pl.copy] = pl

    def mask(self, part, angle):
        key = part.uid, angle
        if key not in self._masks:
            # A fixed angle need not be the representative chosen by poses().
            outer, holes = oriented_contours(part, angle)
            w, h = grid(max(x for x, _ in outer)), grid(max(y for _, y in outer))

            def flip(ring):
                return np.array([(grid(x), h - grid(y)) for x, y in ring], dtype=np.float64)

            rings = tuple(map(flip, holes)) if self.allow_holes else ()
            mask = Mask(part.uid, angle, w, h, flip(outer), [], [], rings)
            mask._template = shapely.Polygon(mask.xy, list(rings))
            self._masks[key] = mask
        return self._masks[key]

    def entry(self, part, copy, angle, x, y):
        mask = self.mask(part, angle)
        geom = _poly(mask, x, y)
        s, g = self.step, self.gap
        a, b = max(0, (x-g)//s), max(0, (y-g)//s)
        c = min(self._fine_shape[0], ceil((x + mask.w + g) / s))
        d = min(self._fine_shape[1], ceil((y + mask.h + g) / s))
        fine_cells = (c - a) * (d - b)
        k, pitch = self._factor, self._scan.step
        a, b, c, d = ((i + k//2) // k for i in (a, b, c, d))
        obstacle = geom.buffer(g, quad_segs=4) if g else geom
        xx, yy = (np.arange(a, c) + .5) * pitch, (np.arange(b, d) + .5) * pitch
        fp = _footprint(obstacle, xx, yy, fine_cells=fine_cells)
        holes = []
        if mask.hole_xys:
            # Reuse the translated interior rings in their original order.
            openings = shapely.polygons(shapely.get_rings(geom)[1:])
            for raw, bounds in zip(openings, shapely.bounds(openings).tolist()):
                l, t, r, bot = map(int, bounds)
                if r-l > 2*g and bot-t > 2*g:
                    holes.append((l+g, t+g, r-g, bot-g, raw))
        return _Entry(part.uid, copy, angle, x, y, mask.w, mask.h, geom,
                      (slice(a, c), slice(b, d)), fp, outer_area(part), tuple(holes))

    def _cells(self, x, y, w, h, gap=0):
        for col in range((x-gap)//self.bin, (x+w+gap)//self.bin + 1):
            for row in range((y-gap)//self.bin, (y+h+gap)//self.bin + 1):
                yield col, row

    def place(self, entry):
        key = entry.uid, entry.copy
        if key in self.items:
            raise ValueError(f"Duplicate placement: {key}")
        self.items[key] = entry
        self.counts[entry.stamp_slice] += entry.fp
        for cell in self._cells(entry.x, entry.y, entry.w, entry.h, self.gap):
            self.buckets.setdefault(cell, {})[key] = entry
        if entry.holes:
            self._holes[key] = entry.holes
            self._openings = None
        self._dirty = True
        self._integral = None

    def remove(self, key):
        entry = self.items.pop(key)
        self.counts[entry.stamp_slice] -= entry.fp
        for cell in self._cells(entry.x, entry.y, entry.w, entry.h, self.gap):
            bucket = self.buckets[cell]
            del bucket[key]
            if not bucket:
                del self.buckets[cell]
        if self._holes.pop(key, None):
            self._openings = None
        self._dirty = True
        self._integral = None
        return entry

    def _near(self, mask, x, y):
        near = {}
        for cell in self._cells(x, y, mask.w, mask.h):
            if cell in self.buckets:
                near.update(self.buckets[cell])
        return near

    def _collisions(self, mask, x, y, ignore_keys=()):
        g = self.gap
        geom = None
        for key, e in self._near(mask, x, y).items():
            if (key in ignore_keys or x >= e.x+e.w+g or y >= e.y+e.h+g
                    or x+mask.w+g <= e.x or y+mask.h+g <= e.y):
                continue
            if geom is None:
                geom = _poly(mask, x, y)
            if (geom.distance(e.geom) < g - 1e-9 if g else
                    geom.relate_pattern(e.geom, "T********")):
                yield key

    def legal(self, mask_data, x, y, ignore_keys=()) -> bool:
        return (0 <= x <= self.max_x - mask_data.w and 0 <= y <= self.H - mask_data.h
                and not any(self._collisions(mask_data, x, y, ignore_keys)))

    def colliding_donors(self, part, angle, x, y, fixed_keys, *,
                         max_donors=4) -> list[tuple[str, int]] | None:
        mask = self.mask(part, angle)
        if not (0 <= x <= self.max_x - mask.w and 0 <= y <= self.H - mask.h):
            return None
        hits = []
        for key in self._collisions(mask, x, y):
            if key in fixed_keys or len(hits) >= max_donors:
                return None
            hits.append(key)
        return sorted(hits)

    def _pixels(self, counts):
        scan = self._scan
        buf = np.zeros((counts.shape[0], scan.stride // 8), np.uint8)
        packed = np.packbits(counts > 0, axis=1, bitorder="little")
        buf[:, :packed.shape[1]] = packed
        scan.pixels = int.from_bytes(buf.tobytes(), "little")
        scan.dilation_v = {1: scan.pixels}
        scan.dilation_vh.clear()
        self._dirty = False

    def _anchors(self, mask, limit):
        scan = self._scan
        if self._dirty:
            self._pixels(self.counts)
        if scan.step not in mask._hcache:
            _, runs = _raster_runs(mask._template, mask.w, mask.h, scan.step)
            mask._hcache[scan.step] = runs
        mask.hruns = mask._hcache[scan.step]
        return scan.anchors(mask, max_cols=(limit-mask.w)//scan.step + 1)

    def _slide(self, mask, x, y):
        for dx, dy in ((-1, 0), (0, -1), (-1, -1), (-1, 1), (-1, 0)):
            hi = x if dx else y
            if dy:
                hi = min(hi, self.H - mask.h - y if dy > 0 else y)
            if hi <= 0 or not self.legal(mask, x+dx, y+dy):
                continue
            lo = 1
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if self.legal(mask, x + dx*mid, y + dy*mid):
                    lo = mid
                else:
                    hi = mid - 1
            x, y = x + dx*lo, y + dy*lo
        return x, y

    def _in_holes(self, mask, limit):
        if self._openings is None:
            self._openings = sorted((h for key in sorted(self._holes) for h in self._holes[key]),
                                    key=lambda h: -min(h[2]-h[0], h[3]-h[1]))
        short = min(mask.w, mask.h)
        for l, t, r, b, raw in self._openings:
            if r-l < short or b-t < short:
                break
            x1, y1 = min(r, limit) - mask.w, b - mask.h
            if x1 < l or y1 < t:
                continue
            for x, y in ((l, t), (l, y1), (x1, t), (x1, y1), ((l+x1)//2, (t+y1)//2)):
                if raw.contains(_poly(mask, x, y)) and self.legal(mask, x, y):
                    refined = self._slide(mask, x, y)
                    return refined if raw.contains(_poly(mask, *refined)) else (x, y)

    def _contacts(self, mask, limit):
        # Sheet and neighbour contacts recover exact sub-cell slots with no
        # lattice anchor (including touching edges at zero clearance).
        xmax, ymax, g = limit - mask.w, self.H - mask.h, self.gap
        yield 0, 0
        yield xmax, 0
        yield 0, ymax
        yield xmax, ymax
        for key in sorted(self.items):
            e = self.items[key]
            for x in (e.x+e.w+g, e.x-g-mask.w):
                if 0 <= x <= xmax:
                    yield x, min(e.y, ymax)
                    yield x, max(0, e.y+e.h-mask.h)
            for y in (e.y+e.h+g, e.y-g-mask.h):
                if 0 <= y <= ymax:
                    yield min(e.x, xmax), y
                    yield min(xmax, max(0, e.x+e.w-mask.w)), y

    def find_direct(self, part, angles, *, max_x=None) -> tuple[int, int, int] | None:
        limit = self.max_x if max_x is None else min(self.max_x, max_x)
        for angle in angles:
            mask = self.mask(part, angle)
            if mask.w > limit or mask.h > self.H:
                continue
            pos = self._in_holes(mask, limit)
            if pos is not None:
                return angle, *pos
            allowed = self._anchors(mask, limit)
            pitch = self._scan.step
            for trial in range(36):
                if not allowed:
                    break
                bit = allowed & -allowed
                col, row = divmod(bit.bit_length() - 1, self._scan.stride)
                x, y = col*pitch, row*pitch
                if self.legal(mask, x, y):
                    return angle, *self._slide(mask, x, y)
                if trial < 2 and self._factor > 1:
                    d = pitch // 2
                    for rx, ry in ((x+d, y), (x, y+d), (x+d, y+d), (x+d, y-d)):
                        if rx + mask.w <= limit and self.legal(mask, rx, ry):
                            return angle, *self._slide(mask, rx, ry)
                allowed ^= bit
            if len(self.items) <= 16:
                for x, y in dict.fromkeys(self._contacts(mask, limit)):
                    if x + mask.w <= limit and self.legal(mask, x, y):
                        return angle, *self._slide(mask, x, y)
        return None

    def _overlap(self, x, y, w, h):
        # Integral of sampled occupancy, used only to rank donor neighbourhoods.
        if self._integral is None:
            cols, rows = self.counts.shape
            acc = np.zeros((cols+1, rows+1), np.int32)
            np.cumsum(self.counts, axis=0, out=acc[1:, 1:])
            np.cumsum(acc, axis=1, out=acc)
            self._integral = acc
        acc, pitch = self._integral, self._scan.step
        a, b = x//pitch, y//pitch
        c, d = (x+w)//pitch, (y+h)//pitch
        return acc[c, d] - acc[c, b] - acc[a, d] + acc[a, b]

    def _exchange_pixels(self, eligible):
        """Temporarily omit eligible stamps from the search lattice only."""
        coarse = self.counts.copy()
        for e in eligible:
            coarse[e.stamp_slice] -= e.fp
        self._pixels(coarse)

    def _exchange_points(self, mask, limit):
        bits = self._anchors(mask, limit)
        if not bits:
            return None
        data = bits.to_bytes((bits.bit_length()+7)//8, "little")
        ids = np.flatnonzero(np.unpackbits(np.frombuffer(data, np.uint8), bitorder="little"))
        ids = ids[::max(1, len(ids)//512)]
        x, y = np.divmod(ids, self._scan.stride)
        return x*self._scan.step, y*self._scan.step

    def find_exchange_spots(self, part, angles, fixed_keys, max_donor_area, *,
                            max_x=None, max_spots=8
                            ) -> list[tuple[int, int, int, list[tuple[str, int]]]]:
        limit = self.max_x if max_x is None else min(self.max_x, max_x)
        eligible = [e for key, e in self.items.items()
                    if key not in fixed_keys and e.area <= max_donor_area]
        if not eligible or max_spots <= 0:
            return []
        lattice = len(self.items) > 16
        if lattice:
            self._exchange_pixels(eligible)
        else:
            eligible.sort(key=lambda e: (e.uid, e.copy))
            left, top, widths, heights = np.array([(e.x, e.y, e.w, e.h) for e in eligible]).T
        best = {}
        for angle in angles:
            m = self.mask(part, angle)
            if m.w > limit or m.h > self.H:
                continue
            if lattice:
                points = self._exchange_points(m, limit)
                if points is None:
                    continue
                x, y = points
            else:
                dx, dy = widths-m.w, heights-m.h
                x = np.concatenate((left+dx//2, left, left+dx, left, left+dx)).clip(0, limit-m.w)
                y = np.concatenate((top+dy//2, top, top, top+dy, top+dy)).clip(0, self.H-m.h)
            cost = self._overlap(x, y, m.w, m.h)
            seen = set()
            spacing = max(self._scan.step, min(m.w, m.h)//2) if lattice else 1
            for i in np.argsort(cost, kind="stable"):
                point = int(x[i]), int(y[i])
                cell = point[0]//spacing, point[1]//spacing
                if cell in seen:
                    continue
                seen.add(cell)
                donors = self.colliding_donors(part, angle, *point, fixed_keys)
                if donors:
                    area = sum(self.items[k].area for k in donors)
                    rank = area, len(donors), *point, angle
                    key = tuple(donors)
                    if area <= max_donor_area and (key not in best or rank < best[key]):
                        best[key] = rank
                if len(seen) >= (max_spots if lattice else 2 * max_spots):
                    break
        if lattice:
            self._dirty = True
        ranked = sorted((rank, keys) for keys, rank in best.items())
        return [(a, x, y, list(keys)) for (_, _, x, y, a), keys in ranked[:max_spots]]

    def to_placements(self, sheet_idx) -> list[Placement]:
        # Keep input order even if a failed trial removed and restored an entry.
        keys = [k for k in self._initial if k in self.items]
        keys.extend(sorted(self.items.keys() - self._initial.keys()))
        result = []
        for key in keys:
            e = self.items[key]
            orig = self._initial.get(key)
            if (orig is not None and orig.sheet == sheet_idx and orig.angle == e.angle
                    and grid(orig.x) == e.x + self.m
                    and grid(orig.y) == self.H + self.m - e.y - e.h):
                result.append(orig)
            else:
                result.append(Placement(e.uid, e.copy, sheet_idx, (e.x + self.m) / 100,
                                        (self.H + self.m - e.y - e.h) / 100, e.angle))
        return result


def _angles(part, allow_free_angles):
    cardinals = tuple(a for a in (0, 90, 180, 270) if a in part.angles)
    if cardinals and not allow_free_angles:
        part = replace(part, angles=cardinals)
    angles = sorted(o.angle for o in poses(part))
    if len(angles) <= 24:
        return tuple(angles)
    keep = [a for a in angles if a % 90 == 0]
    others = [a for a in angles if a % 90]
    n = 24 - len(keep)
    return tuple(keep + [others[i * len(others) // n] for i in range(n)])


def relocate_spillover_chains(project, sheet_placements_map, spillover_instances, fixed_keys, *,
                               target_sheets=None, allow_free_angles=False, first_step_mm=.80,
                               chain_step_mm=1.60, donor_cost_ratio=.97, donor_budget_ratio=2.0,
                               max_rounds=65, max_visited_uids=30, max_depth=6,
                               max_x_by_sheet=None) -> tuple[dict[int, list[Placement]], list[tuple[Part, int]]]:
    """Insert whole instances, committing only fully rehomed donor trees."""
    result = {i: list(items) for i, items in sheet_placements_map.items()}
    fixed_keys = set(fixed_keys)
    targets = sorted(result) if target_sheets is None else sorted(set(target_sheets))
    limits = max_x_by_sheet or {}
    parts = project.by_id()
    areas = {uid: outer_area(p) for uid, p in parts.items()}
    masks, choices = {}, {}

    def order(inst):
        p, copy = inst
        return -areas[p.uid], p.uid, copy

    def build(step):
        return {i: CountBoard(project, result.get(i, ()), step, max_x=limits.get(i), masks=masks)
                for i in targets}

    def unwind(log, mark):
        # None means the key was absent; an old entry owns its exact original stamp.
        while len(log) > mark:
            board, key, old = log.pop()
            if old is None:
                board.remove(key)
            else:
                board.place(old)

    def insert(inst, depth, visited, log):
        part, copy = inst
        key = part.uid, copy
        if key in fixed_keys:
            return False
        if part.uid not in choices:
            choices[part.uid] = _angles(part, allow_free_angles)
        angles = choices[part.uid]
        for board in boards.values():
            hit = board.find_direct(part, angles)
            if hit is not None:
                board.place(board.entry(part, copy, *hit))
                log.append((board, key, None))
                return True
        if depth >= depth_limit or len(visited) >= visit_limit:
            return False
        budget = ratio * areas[part.uid]
        spots = []
        beam = 8 if not depth else 3
        for i, board in boards.items():
            blocked = fixed_keys.union(k for k in board.items if k[0] in visited)
            for angle, x, y, donors in board.find_exchange_spots(
                    part, angles, blocked, budget, max_spots=beam):
                cost = sum(areas[k[0]] for k in donors)
                spots.append((cost, len(donors), x, y, angle, i, donors))
        for _, _, x, y, angle, i, donors in sorted(spots)[:beam]:
            uids = {k[0] for k in donors}
            if chain:
                # Exploration budget is per root, not per path. Failed subtrees
                # restore geometry but must not restore the search budget.
                if not visited.isdisjoint(uids) or len(visited) + len(uids) > visit_limit:
                    continue
                visited.update(uids)
            board = boards[i]
            mark = len(log)
            displaced = []
            for donor in donors:
                log.append((board, donor, board.remove(donor)))
                displaced.append((parts[donor[0]], donor[1]))
            board.place(board.entry(part, copy, angle, x, y))
            log.append((board, key, None))
            if all(insert(d, depth+1, visited, log) for d in sorted(displaced, key=order)):
                return True
            unwind(log, mark)
        return False

    remaining = sorted(spillover_instances, key=order)
    for chain, rounds, step, ratio, depth_limit, visit_limit in (
            (False, max_rounds, first_step_mm, donor_cost_ratio, 1, 6),
            (True, 1, chain_step_mm, donor_budget_ratio, max_depth, max_visited_uids)):
        if not remaining or not targets or rounds <= 0:
            continue
        boards = build(step)
        for _ in range(rounds):
            failed = []
            failed_uid = None
            for inst in remaining:
                part, copy = inst
                if (part.uid, copy) in fixed_keys:
                    failed.append(inst)
                elif part.uid == failed_uid or not insert(inst, 0, {part.uid}, []):
                    failed_uid = part.uid
                    failed.append(inst)
                else:
                    failed_uid = None
            if len(failed) == len(remaining):
                break
            remaining = failed
            if not remaining:
                break
        result.update((i, board.to_placements(i)) for i, board in boards.items())
    return result, remaining


def single_sheet_exchange_compress(project, sheet_placements, fixed_keys, *, step_mm=1.30,
                                   donor_budget_ratio=1.4, max_visited_uids=12, max_depth=5,
                                   allow_free_angles=False, shrinks_mm=(6.0, 3.0, 1.5)
                                   ) -> list[Placement] | None:
    if not sheet_placements:
        return None
    sheet = sheet_placements[0].sheet
    if any(p.sheet != sheet for p in sheet_placements):
        return None
    parts, margin = project.by_id(), grid(project.margin)
    widths = {}

    def right(p):
        k = p.uid, p.angle
        if k not in widths:
            shell, _ = oriented_contours(parts[p.uid], p.angle)
            widths[k] = grid(max(x for x, _ in shell))
        return grid(p.x) - margin + widths[k]

    # validate() expects every project instance, even for a single-sheet trial.
    keys = {(p.uid, p.copy) for p in sheet_placements}
    others = [Missing(uid, c, "Outside this sheet") for uid, part in parts.items()
              for c in range(1, part.qty + 1) if (uid, c) not in keys]
    cur = sheet_placements
    best = score(project, Plan(project.revision, cur))
    for shrink in shrinks_mm:
        target = max(map(right, cur)) - grid(shrink)
        if target <= 0:
            continue
        pulled = [(parts[p.uid], p.copy) for p in cur if right(p) > target]
        if not pulled or any((part.uid, c) in fixed_keys for part, c in pulled):
            continue
        kept = [p for p in cur if right(p) <= target]
        updated, remaining = relocate_spillover_chains(
            project, {sheet: kept}, pulled, fixed_keys, max_rounds=0, chain_step_mm=step_mm,
            donor_budget_ratio=donor_budget_ratio, max_visited_uids=max_visited_uids,
            max_depth=max_depth, allow_free_angles=allow_free_angles, max_x_by_sheet={sheet: target})
        if remaining:
            continue
        candidate = updated[sheet]
        value = score(project, Plan(project.revision, candidate))
        if value < best and not validate(project, Plan(project.revision, candidate, others)):
            best, cur = value, candidate
    return None if cur is sheet_placements else cur
