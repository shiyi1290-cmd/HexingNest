"""Deterministic single-sheet compaction in FastBoard's top-left 0.01 mm grid."""
from dataclasses import dataclass, replace
from inspect import Parameter, signature

import numpy as np
import shapely

from . import hole_packer
from .bitmap_board import build_mask
from .model import Placement, Plan, oriented_contours
from .solver import grid, poses, score
from .tail_opt import outer_area, sort_instances


def _key(p):
    return p.uid, p.copy


@dataclass
class _Body:
    x: int
    y: int
    w: int
    h: int
    outer: np.ndarray
    template: shapely.Polygon | None
    edges: np.ndarray
    geom: shapely.Polygon | None = None

    def __post_init__(self):
        if self.geom is None:
            self.geom = self.at(self.x, self.y)

    def at(self, x, y):
        if self.template is not None:
            return shapely.transform(self.template, lambda coords: coords + (x, y))
        return shapely.polygons(self.outer + (x, y))

    def sweep(self, dx, dy):
        # The initial material plus the parallelograms traced by its edges
        # is the exact sweep, even for concavities and moving hole walls.
        # Parallel edges add no area. The initial position is already legal.
        delta = self.edges[:, 1] - self.edges[:, 0]
        edges = self.edges[delta[:, 0] * dy != delta[:, 1] * dx] + (self.x, self.y)
        return shapely.polygons(np.concatenate((edges, edges[:, ::-1] + (dx, dy)), axis=1))


def _body(part, p, margin, height, allow_holes):
    outer, holes = oriented_contours(part, p.angle)
    w, h = grid(max(x for x, _ in outer)), grid(max(y for _, y in outer))

    def flip(ring):
        return np.asarray([(grid(x), h - grid(y)) for x, y in ring], dtype=np.float64)

    shell = flip(outer)
    rings = tuple(map(flip, holes)) if allow_holes else ()
    edges = np.concatenate([np.stack((r, np.roll(r, -1, axis=0)), axis=1)
                            for r in (shell, *rings)])
    x, y = grid(p.x) - margin, height + margin - grid(p.y) - h
    template = shapely.Polygon(shell, rings) if rings else None
    return _Body(x, y, w, h, shell, template, edges)


_UP_WEDGE = ((-1, 0), (-1, -1), (-1, 1), (-2, -1), (-2, 1))
_DOWN_WEDGE = ((-1, 0), (-1, 1), (-1, -1), (-2, 1), (-2, -1))
_LEFT_WEDGE = _UP_WEDGE + ((-1, -2), (-1, 2), (-1, 0))


def shake_sheet(project, sheet_placements: list[Placement], fixed_keys: set[tuple[str, int]],
                *, rounds: int = 2, require_improve: bool = True) -> list[Placement] | None:
    """Slide movable parts without crossing material. Never mutate the input."""
    if not sheet_placements or rounds <= 0:
        return None
    sheet_idx = sheet_placements[0].sheet
    if any(p.sheet != sheet_idx for p in sheet_placements):
        return None
    movable = [i for i, p in enumerate(sheet_placements) if _key(p) not in fixed_keys]
    if not movable:
        return None
    m, g = grid(project.margin), grid(project.gap)
    width, height = grid(project.width) - 2*m, grid(project.height) - 2*m
    parts = project.by_id()
    bodies = [_body(parts[p.uid], p, m, height, project.allow_hole_nesting)
              for p in sheet_placements]
    bin_sz = max(4000, min(20000, round((width * height) ** .5 / 15)))
    bins = {}

    def cells(left, top, right, bottom):
        for col in range(left // bin_sz, right // bin_sz + 1):
            for row in range(top // bin_sz, bottom // bin_sz + 1):
                yield col, row

    def occupied(b):
        return cells(b.x - g, b.y - g, b.x + b.w + g, b.y + b.h + g)

    def insert(i, b):
        for cell in occupied(b):
            bins.setdefault(cell, {})[i] = b

    for i, body in enumerate(bodies):
        insert(i, body)

    def slide_ray(idx, dx, dy, max_span=12000):
        b = bodies[idx]
        x, y, w, h = b.x, b.y, b.w, b.h
        span = max_span
        for pos, delta, end in ((x, dx, width - w), (y, dy, height - h)):
            if delta:
                span = min(span, (end - pos if delta > 0 else pos) // abs(delta))
        if span <= 0:
            return
        end_x, end_y = x + dx * span, y + dy * span
        nearby = {}
        for cell in cells(min(x, end_x), min(y, end_y), max(x, end_x) + w, max(y, end_y) + h):
            nearby.update(bins.get(cell, {}))
        nearby.pop(idx, None)
        obstacles = [(o.x - g, o.y - g, o.x + o.w + g, o.y + o.h + g, o.geom)
                     for o in nearby.values()]

        def legal(d, swept=False):
            nx, ny = x + dx*d, y + dy*d
            left, top, right, bottom = nx, ny, nx+w, ny+h
            if swept:
                left, top = min(x, nx), min(y, ny)
                right, bottom = max(x, nx) + w, max(y, ny) + h
            geom = None
            for l, t, r, bot, other in obstacles:
                if left >= r or top >= bot or right <= l or bottom <= t:
                    continue
                if geom is None:
                    geom = b.sweep(nx - x, ny - y) if swept else b.at(nx, ny)
                if swept:
                    conflict = (shapely.distance(geom, other) < g - 1e-9 if g else
                                shapely.relate_pattern(geom, other, "T********"))
                    if conflict.any():
                        return False
                elif (geom.distance(other) < g - 1e-9 if g else
                      geom.relate_pattern(other, "T********")):
                    return False
            return True

        def bisect(lo, hi, *, swept):
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if legal(mid, swept):
                    lo = mid
                else:
                    hi = mid
            return lo

        if not legal(1):
            return
        lo = 1
        while lo < span:
            hi = min(2 * lo, span)
            if not legal(hi):
                lo = bisect(lo, hi, swept=False)
                break
            lo = hi
        # Endpoint tests are cheap but not monotone. Certify the entire
        # proposed path once; on tunneling, bisect the monotone swept test.
        if not legal(lo, swept=True):
            lo = bisect(0, lo, swept=True)
            if not lo:
                return
        for cell in occupied(b):
            del bins[cell][idx]
        b.x, b.y = x + dx*lo, y + dy*lo
        b.geom = b.at(b.x, b.y)
        insert(idx, b)

    def pull(order, rays):
        for i in sorted(movable, key=lambda i: (*order(bodies[i]), *_key(sheet_placements[i]))):
            for dx, dy in rays:
                slide_ray(i, dx, dy)

    for _ in range(rounds):
        pull(lambda b: (b.x, b.y), _LEFT_WEDGE)
        pull(lambda b: (b.y, b.x), ((0, -1), (-1, 0)))
        pull(lambda b: (b.x, b.y), _UP_WEDGE)
        pull(lambda b: (-b.y - b.h, b.x), ((0, 1), (-1, 0)))
        pull(lambda b: (b.x, -b.y), _DOWN_WEDGE)

    candidate = list(sheet_placements)
    for i in movable:
        b = bodies[i]
        candidate[i] = replace(candidate[i], x=(b.x + m)/100, y=(height + m - b.y - b.h)/100)
    if candidate == sheet_placements:
        return None
    if require_improve and score(project, Plan(project.revision, candidate)) >= score(
            project, Plan(project.revision, sheet_placements)):
        return None
    return candidate


def _accepts_keyword(fn, name):
    params = signature(fn).parameters
    return name in params or any(p.kind == Parameter.VAR_KEYWORD for p in params.values())


def _pocket_bitmaps(pockets):
    build = getattr(hole_packer, "build_region_bitmap", None)
    if build is None:
        return None
    bitmaps = []
    for pocket in pockets:
        l, t, r, b = pocket.bounds
        bitmaps.append(build(pocket, hs=100 if max(r-l, b-t) <= 24000 else 150))
    return bitmaps


def _scan_pockets(board, part, options, pockets, *, max_x, pocket_bitmaps):
    scan = getattr(hole_packer, "scan_region_bitmap", None)
    if scan is None or not pocket_bitmaps:
        return None
    for pocket, bitmap in zip(pockets, pocket_bitmaps):
        if bitmap is None:
            continue
        l, t, r, b = pocket.bounds
        near = None
        for mask in options:
            if mask.w > min(r, max_x) - l + 2 or mask.h > b - t + 2:
                continue
            # The bitmap describes the kept geometry only. Test against live
            # local records as well, including parts reinserted earlier in this trial.
            if near is None:
                near = board.local(options[0], bitmap["l0"], bitmap["t0"],
                                   max(bitmap["rw"], bitmap["rh"]) + 4)
            pos = scan(bitmap, board, mask, near, cover_poly=pocket, max_x=max_x)
            if pos is not None:
                return mask, *pos
    return None


def _commit(board, part, copy, mask, x, y):
    if not (0 <= x <= board.w - mask.w and 0 <= y <= board.h - mask.h):
        return False
    if not board.legal(mask, x, y, board.local(mask, x, y, 0)):
        return False
    board.commit(part, copy, mask, x, y)
    return True


_TRIALS = (("outer_area", 1), ("max_side", 1), ("concavity", 0), ("bbox_area", 1))


def strip_shrink_lns(project, sheet_placements, fixed_keys, board_factory, get_options_fn,
                     *, hole_finder=None, pocket_extractor=None, pocket_scanner=None,
                     max_rounds: int = 4, fracs: tuple[float, ...] = (.20, .35, .25, .45),
                     allow_full_angles: bool = False, shake_kept: bool = True,
                     improve_mode: str = "x_end") -> list[Placement] | None:
    """Remove and reinsert the right frontier, accepting only better scores.

    board_factory(sheet_idx) returns an empty FastBoard. get_options_fn(part,
    step) supplies all masks to try, including exact kept angles. The caller
    selects cardinal or full options; allow_full_angles never prunes that list.
    hole_finder(board, part, options) and pocket_scanner(board, part, options,
    pockets, *, max_x[, pocket_bitmaps]) return (mask, x, y) or None.
    pocket_extractor(board, *, max_x) returns polygons in board units. Optional
    bitmaps are aligned with those polygons and shared across trials.
    """
    if not sheet_placements or not fracs:
        return None
    sheet_idx = sheet_placements[0].sheet
    if any(p.sheet != sheet_idx for p in sheet_placements):
        return None
    if improve_mode not in ("x_end", "score"):
        raise ValueError(f"Unknown improvement mode: {improve_mode}")
    parts = project.by_id()
    margin = grid(project.margin)
    areas = {uid: outer_area(part) for uid, part in parts.items()}
    widths = {}
    locks = {_key(p): p for p in sheet_placements if _key(p) in fixed_keys}

    def right_x(p):
        key = p.uid, p.angle
        if key not in widths:
            outer, _ = oriented_contours(parts[p.uid], p.angle)
            widths[key] = grid(max(x for x, _ in outer))
        return grid(p.x) - margin + widths[key]

    def locks_match(items):
        return (not locks or
                {_key(p): p for p in items if _key(p) in fixed_keys} == locks)

    def build_board(items):
        board = board_factory(sheet_idx)
        for p in items:
            part = parts[p.uid]
            mask = next((o for o in get_options_fn(part, board.step) if o.angle == p.angle), None)
            if mask is None or not _commit(board, part, p.copy, mask, grid(p.x) - margin,
                                           board.h + margin - grid(p.y) - mask.h):
                return None
            if _key(p) in locks:
                board.entries[-1] = locks[_key(p)]
        return board if locks_match(board.entries) else None

    scanner = pocket_scanner or _scan_pockets
    use_bitmaps = _accepts_keyword(scanner, "pocket_bitmaps")
    find_kwargs = None
    cur = sheet_placements
    best_score = score(project, Plan(project.revision, cur))
    best_x = max(map(right_x, cur))
    for rnd in range(max_rounds):
        movable = [p for p in cur if _key(p) not in fixed_keys]
        if not movable:
            break
        movable.sort(key=lambda p: (-right_x(p), -areas[p.uid], p.uid, p.copy))
        k = max(10, min(len(movable), int(len(cur) * fracs[rnd % len(fracs)])))
        pulled = movable[:k]
        pulled_keys = {_key(p) for p in pulled}
        instances = [(parts[p.uid], p.copy) for p in pulled]
        kept = [p for p in cur if _key(p) not in pulled_keys]
        b0 = None
        if shake_kept and rnd == 0 and len(kept) >= 20:
            shaken = shake_sheet(project, kept, fixed_keys, rounds=1, require_improve=False)
            if shaken and locks_match(shaken):
                b0 = build_board(shaken)
                if b0 is not None:
                    kept = shaken
        if b0 is None:
            b0 = build_board(kept)
            if b0 is None:
                continue
        if find_kwargs is None:
            find_kwargs = dict(max_skips=128, post_refine=False, enhanced_refine=True)
            if _accepts_keyword(b0.find, "wedge_refine"):
                find_kwargs["wedge_refine"] = True

        limit = best_x - 1 if improve_mode == "x_end" else best_x
        pockets = []
        scan_kwargs = dict(max_x=limit)
        if pocket_extractor:
            regions = pocket_extractor(b0, max_x=best_x)
            pockets = sorted((p for p in regions if p.area >= 60000),
                             key=lambda p: (-p.area, *p.bounds))[:16]
            if pockets and use_bitmaps:
                scan_kwargs["pocket_bitmaps"] = _pocket_bitmaps(pockets)

        for mode, strategy in _TRIALS:
            board = b0.clone() if hasattr(b0, "clone") else build_board(kept)
            if board is None:
                break
            for part, copy in sort_instances(instances, mode):
                options = get_options_fn(part, board.step)
                if not options:
                    break
                hit = None
                if project.allow_hole_nesting and hole_finder:
                    hit = hole_finder(board, part, options)
                if hit is None and pockets:
                    hit = scanner(board, part, options, pockets, **scan_kwargs)
                if hit is None:
                    hit = board.find(options, strategy, **find_kwargs)
                if not hit or hit[1] + hit[0].w > limit or not _commit(board, part, copy, *hit):
                    break
            else:
                candidate = board.entries
                if len(candidate) != len(cur) or not locks_match(candidate):
                    continue
                cand_x = max(map(right_x, candidate))
                if cand_x > limit:
                    continue
                cand_score = score(project, Plan(project.revision, candidate))
                if cand_score < best_score:
                    cur, best_x, best_score = candidate, cand_x, cand_score
                    break
    return None if cur is sheet_placements else cur


def free_angle_polish(project, sheet_placements, fixed_keys, board_factory, get_full_options_fn,
                      *, hole_finder=None, pocket_extractor=None, pocket_scanner=None,
                      max_rounds: int = 2,
                      fracs: tuple[float, ...] = (.30, .50)) -> list[Placement] | None:
    """Try all supplied angles; a tied right edge may still reduce waste."""
    return strip_shrink_lns(project, sheet_placements, fixed_keys, board_factory,
                            get_full_options_fn, hole_finder=hole_finder,
                            pocket_extractor=pocket_extractor, pocket_scanner=pocket_scanner,
                            max_rounds=max_rounds, fracs=fracs, allow_full_angles=True,
                            shake_kept=False, improve_mode="score")


_BRANCH_TRIALS = (("outer_area", 4), ("max_side", 1), ("aspect_weighted", 5), ("min_side", 0))
_OFFSETS = (0, 100, -100, 250, -250, 450, -450, 750, -750, 1250, -1250, 2100, -2100)
_FRONTIER_COUNTS = (8, 19, 12, 26)
_EJECT_SHRINKS = (6.50, 4.00, 10.50, 2.10)


def _branch_order(instances, mode):
    if mode in ("outer_area", "max_side"):
        return sort_instances(instances, mode)

    def key(instance):
        part, copy = instance
        area = outer_area(part)
        short, long = sorted((part.width, part.height))
        weight = area * (long / max(1e-6, short)) ** .38 if mode == "aspect_weighted" else short
        return -weight, -area, part.uid, copy

    return sorted(instances, key=key)


def _clamp_frontier(kept, pulled, fixed_keys, target, height, gap, areas):
    """Retain a protruding body only if moving its neighbours costs less."""
    ejected = []
    for key, body in pulled:
        cx = target - body.w
        best = None
        if cx >= 0:
            near = [(k, o) for k, o in kept.items()
                    if o.x < target + gap and o.x + o.w + gap > cx]
            for dy in _OFFSETS:
                cy = body.y + dy
                if not 0 <= cy <= height - body.h:
                    continue
                geom = body.at(cx, cy)
                hits = []
                for k, other in near:
                    if cy >= other.y + other.h + gap or cy + body.h + gap <= other.y:
                        continue
                    if (geom.distance(other.geom) < gap - 1e-9 if gap else
                            geom.relate_pattern(other.geom, "T********")):
                        if k in fixed_keys:
                            break
                        hits.append(k)
                else:
                    cost = sum(areas[k[0]] for k in hits), len(hits), abs(dy)
                    if best is None or cost < best[0]:
                        best = cost, cy, geom, hits
                    if not hits:
                        break
        if best is None or best[0][0] > 1.65 * areas[key[0]]:
            ejected.append(key)
            continue
        _, cy, geom, hits = best
        for k in hits:
            del kept[k]
        ejected.extend(hits)
        kept[key] = replace(body, x=cx, y=cy, geom=geom)
    return ejected


def _reinsert_trials(b0, instances, target, get_options_fn, hole_finder, pocket_extractor, scanner):
    if not instances:
        yield b0.entries
        return
    pockets = []
    kwargs = dict(max_x=target)
    if pocket_extractor:
        pockets = list(pocket_extractor(b0, max_x=target))[:24]
        if pockets and _accepts_keyword(scanner, "pocket_bitmaps"):
            kwargs["pocket_bitmaps"] = _pocket_bitmaps(pockets)
    for mode, strategy in _BRANCH_TRIALS:
        board = b0.clone()
        for part, copy in _branch_order(instances, mode):
            options = get_options_fn(part, board.step)
            if not options:
                break
            hit = hole_finder(board, part, options) if hole_finder else None
            if hit is None and pockets:
                hit = scanner(board, part, options, pockets, **kwargs)
            if hit is None:
                hit = board.find(options, strategy, max_skips=128, post_refine=False,
                                 wedge_refine=True)
            if not hit or hit[1] + hit[0].w > target or not _commit(board, part, copy, *hit):
                break
        else:
            yield board.entries


def _repack_steps(project, sheet_placements, fixed_keys, board_factory, get_options_fn,
                  steps, hole_finder, pocket_extractor, pocket_scanner):
    if not sheet_placements:
        return None
    sheet = sheet_placements[0].sheet
    if any(p.sheet != sheet for p in sheet_placements):
        return None
    parts = project.by_id()
    areas = {uid: outer_area(part) for uid, part in parts.items()}
    margin, gap = grid(project.margin), grid(project.gap)
    height = grid(project.height) - 2 * margin
    locks = {_key(p): p for p in sheet_placements if _key(p) in fixed_keys}
    scanner = pocket_scanner or _scan_pockets
    if not project.allow_hole_nesting:
        hole_finder = None
    cur = sheet_placements
    best = score(project, Plan(project.revision, cur))
    bodies = {}
    for kind, amount in steps:
        if amount <= 0:
            continue
        if not bodies:
            bodies = {_key(p): _body(parts[p.uid], p, margin, height, project.allow_hole_nesting)
                      for p in cur}
        edge = max(b.x + b.w for b in bodies.values())
        target = edge - (1 if kind == "frontier" else grid(amount))
        if target <= 0 or any(bodies[k].x + bodies[k].w > target for k in locks):
            continue
        movable = [(k, b) for k, b in bodies.items() if k not in fixed_keys]
        if kind == "frontier":
            movable.sort(key=lambda pair: (-pair[1].x - pair[1].w, -areas[pair[0][0]], pair[0]))
            pulled = movable[:amount]
        else:
            pulled = [(k, b) for k, b in movable if b.x + b.w > target]
            pulled.sort(key=lambda pair: (-areas[pair[0][0]], pair[0]))
        if not pulled:
            continue
        kept = bodies.copy()
        for k, _ in pulled:
            del kept[k]
        if any(b.x + b.w > target for b in kept.values()):
            continue
        ejected = ([k for k, _ in pulled] if kind == "frontier" else
                   _clamp_frontier(kept, pulled, fixed_keys, target, height, gap, areas))
        instances = [(parts[uid], copy) for uid, copy in ejected]
        b0 = board_factory(sheet)
        if not project.allow_hole_nesting:
            b0.allow_holes = False
        angles = {_key(p): p.angle for p in cur}
        for key, body in kept.items():
            uid, copy = key
            part, angle = parts[uid], angles[key]
            mask = next((m for m in get_options_fn(part, b0.step) if m.angle == angle), None)
            if mask is None:
                # poses() deduplicates symmetric orientations, including locked ones.
                pose, = poses(replace(part, angles=(angle,)))
                mask = build_mask(uid, pose, b0.step, project.allow_hole_nesting)
            if not _commit(b0, part, copy, mask, body.x, body.y):
                break
            if key in locks:
                b0.entries[-1] = locks[key]
        else:
            for candidate in _reinsert_trials(b0, instances, target, get_options_fn,
                                              hole_finder, pocket_extractor, scanner):
                if len(candidate) != len(cur) or any(p not in candidate for p in locks.values()):
                    continue
                value = score(project, Plan(project.revision, candidate))
                if value < best:
                    cur, best = candidate, value
                    bodies = {}
    return None if cur is sheet_placements else cur


def collision_eject_compress(project, sheet_placements, fixed_keys, board_factory, get_options_fn,
                             *, hole_finder=None, pocket_extractor=None, pocket_scanner=None,
                             shrinks_mm=_EJECT_SHRINKS) -> list[Placement] | None:
    return _repack_steps(project, sheet_placements, fixed_keys, board_factory, get_options_fn,
                         (("eject", s) for s in shrinks_mm), hole_finder,
                         pocket_extractor, pocket_scanner)


def frontier_repack_branches(project, sheet_placements, fixed_keys, board_factory, get_options_fn,
                             *, hole_finder=None, pocket_extractor=None, pocket_scanner=None,
                             counts=_FRONTIER_COUNTS) -> list[Placement] | None:
    return _repack_steps(project, sheet_placements, fixed_keys, board_factory, get_options_fn,
                         (("frontier", n) for n in counts), hole_finder,
                         pocket_extractor, pocket_scanner)


def refine_sheet_branch(mode: str, project, sheet_placements, fixed_keys, board_factory,
                        get_options_fn, *, hole_finder=None, pocket_extractor=None,
                        pocket_scanner=None) -> list[Placement] | None:
    """Start each independent branch from the supplied layout."""
    frontier = [("frontier", n) for n in _FRONTIER_COUNTS]
    eject = [("eject", s) for s in _EJECT_SHRINKS]
    if mode == "frontier":
        steps = frontier
    elif mode == "eject":
        steps = eject
    elif mode == "alternating":
        steps = [step for pair in zip(frontier, eject) for step in pair]
    elif mode == "sequential":
        steps = eject + frontier
    else:
        raise ValueError(f"Unknown refinement mode: {mode}")
    return _repack_steps(project, sheet_placements, fixed_keys, board_factory, get_options_fn,
                         steps, hole_finder, pocket_extractor, pocket_scanner)
