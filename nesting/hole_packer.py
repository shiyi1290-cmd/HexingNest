"""Local free-region bitmaps with exact polygon contact checks (centi-mm)."""
from dataclasses import replace
from math import ceil, floor

import numpy as np
from shapely import Polygon, intersects_xy, prepare, unary_union

from .bitmap_board import FastBoard, Mask, _conflicts_vh, _raster_runs, build_mask
from .model import Placement
from .solver import grid, poses


def mask_hruns_at(mask: Mask, hs: int) -> list[tuple[int, int, int, int]]:
    """Cache the outer contour at each local resolution, independent of the sheet."""
    if hs not in mask._hcache:
        _, hruns = _raster_runs(Polygon(mask.xy), mask.w, mask.h, hs)
        mask._hcache[hs] = hruns
    return mask._hcache[hs]


def build_region_bitmap(poly: Polygon, hs: int | None = None) -> dict | None:
    if poly.is_empty or poly.area <= 0:
        return None
    l, t, r, b = poly.bounds
    l0, t0 = floor(l), floor(t)
    rw, rh = ceil(r - l0), ceil(b - t0)
    if hs is None:
        size = max(rw, rh)
        hs = 50 if size <= 6000 else 100 if size <= 18000 else 150
    if hs <= 0:
        raise ValueError("region step must be positive")
    cols, rows = (rw + hs - 1) // hs, (rh + hs - 1) // hs
    stride = (rows + 7) // 8 * 8
    xx = l0 + (np.arange(cols) + .5) * hs
    yy = t0 + (np.arange(rows) + .5) * hs
    prepare(poly)
    forbidden = ~intersects_xy(poly, xx[:, None], yy[None, :])
    packed = np.packbits(forbidden, axis=1, bitorder="little")
    if rows % 8:
        packed[:, -1] |= 256 - (1 << (rows % 8))
    pixels = int.from_bytes(packed.tobytes(), "little")
    rep = ((1 << (cols * stride)) - 1) // ((1 << stride) - 1)
    return dict(l0=l0, t0=t0, rw=rw, rh=rh, hs=hs, cols=cols, rows=rows,
                stride=stride, pixels=pixels, rep=rep, dv={1: pixels}, dvh={})


def scan_region_bitmap(bm: dict, board: FastBoard, mask: Mask, near, *,
                       cover_poly=None, max_x: int | None = None,
                       max_skips: int = 32) -> tuple[int, int] | None:
    """Find the first exact feasible anchor in column-major order."""
    l0, t0, rw, rh = bm["l0"], bm["t0"], bm["rw"], bm["rh"]
    limit = board.w if max_x is None else min(board.w, max_x)
    xmax, ymax = limit - mask.w, board.h - mask.h
    if (not _fits(mask, rw, rh) or xmax < 0 or ymax < 0 or l0 > xmax
            or t0 > ymax or max_skips <= 0):
        return None

    def valid(x, y):
        return (0 <= x and x + mask.w <= limit and 0 <= y <= ymax
                and (cover_poly is None or cover_poly.covers(board._poly(mask, x, y)))
                and board.legal(mask, x, y, near))

    hs = bm["hs"]
    mcols = (min(rw, limit - l0) - mask.w) // hs + 1
    mrows = (min(rh, board.h - t0) - mask.h) // hs + 1
    if mcols <= 0 or mrows <= 0:
        # The two-unit fit tolerance can leave no raster anchor at all.
        dx, dy = rw - mask.w, rh - mask.h
        for ox, oy in ((dx // 2, dy // 2), (0, 0), (dx, dy))[:max_skips]:
            tx = min(xmax, max(0, l0 + ox))
            ty = min(ymax, max(0, t0 + oy))
            if valid(tx, ty):
                return tx, ty
        return None

    stride, rep = bm["stride"], bm["rep"]
    allowed = ((rep << mrows) - rep) & ((1 << (mcols * stride)) - 1)
    dv, dvh = bm["dv"], bm["dvh"]
    for dx, dy, length, span in mask_hruns_at(mask, hs):
        conflicts = _conflicts_vh(dv, dvh, stride, length, span)
        allowed -= allowed & (conflicts >> (dx * stride + dy))
        if not allowed:
            return None
    for _ in range(max_skips):
        if not allowed:
            break
        index = (allowed & -allowed).bit_length() - 1
        c, row = divmod(index, stride)
        x = min(xmax, max(0, l0 + c * hs))
        y = min(ymax, max(0, t0 + row * hs))
        if valid(x, y):
            return x, y
        allowed &= allowed - 1
    return None


def _outer_area(part):
    pts = part.points
    return abs(sum(x*b - y*a for (x, y), (a, b) in zip(pts, pts[1:] + pts[:1]))) * 5000


def _polygons(geom):
    if isinstance(geom, Polygon):
        if not geom.is_empty:
            yield geom
    else:
        for child in getattr(geom, "geoms", ()):
            yield from _polygons(child)


def _fits(mask, w, h):
    return mask.w <= w + 2 and mask.h <= h + 2


def _axis(start, end, step, cap):
    a, b = round(start), round(end)
    n = min(cap - 1, ceil((b - a) / max(1, step)))
    return [a] if n <= 0 else [a + round(i * (b - a) / n) for i in range(n + 1)]


def _samples(board, poly, options, fine, tight=None, cap=10):
    l, t, r, b = poly.bounds
    w, h = r - l, b - t
    # One query covers all orientations, including rounding at the edges.
    near = board.local(options[0], l, t, ceil(max(w, h)) + 4)
    point = poly.representative_point()
    centers = [(point.x, point.y), ((l + r) / 2, (t + b) / 2)]
    if tight is not None:
        centers.reverse()
    for mask in options:
        if not _fits(mask, w, h) or mask.w > board.w or mask.h > board.h:
            continue
        mm = tight if tight is not None and max(w - mask.w, h - mask.h) <= 600 else fine
        step = round(mm * 100)
        xs = _axis(l, r - mask.w, step, cap)
        ys = _axis(t, b - mask.h, step, cap)
        anchors = [(round(x) - mask.w // 2, round(y) - mask.h // 2) for x, y in centers]
        center_count = len(set(anchors))
        anchors.extend((x, y) for x in xs for y in ys)
        for idx, (x, y) in enumerate(dict.fromkeys(anchors)):
            x = min(board.w - mask.w, max(0, x))
            y = min(board.h - mask.h, max(0, y))
            yield mask, x, y, near, idx < center_count


def find_in_holes(board: FastBoard, part, options: list[Mask], *, fine_step_mm: float = 0.5,
                  tight_step_mm: float = 0.25, max_holes: int = 48) -> tuple[Mask, int, int] | None:
    if not board.allow_holes or not board.open_holes or not options or max_holes <= 0:
        return None
    minimum = _outer_area(part) * .85
    key = part.uid, tuple(m.angle for m in options), fine_step_mm, tight_step_mm
    holes = [h for h in board.open_holes if h["free_area"] >= minimum
             and h.get("_failed", {}).get(key) not in (-1, len(h["children"]))
             and any(_fits(m, h["w"], h["h"]) for m in options)]
    holes.sort(key=lambda h: (h["free_area"], h["area"], *h["bounds"][:2]))
    if len(holes) > max_holes:
        half = max_holes // 2
        holes = holes[:half] + holes[-(max_holes - half):]
    quad_dirs = (((-1, 0), (0, -1), (-1, 0)), ((1, 0), (0, -1), (1, 0)),
                 ((-1, 0), (0, 1), (-1, 0)), ((1, 0), (0, 1), (1, 0)))
    for hole in holes:
        children = hole["children"]
        count = len(children)
        if hole.get("_bm_ver") != count:
            avail = hole["eroded"]
            if children:
                taken = ([c.buffer(board.gap, quad_segs=3) for c in children]
                         if board.gap else children)
                avail = avail.difference(unary_union(taken))
            hole["_avail"] = avail
            hole["_bm"] = build_region_bitmap(avail)
            hole["_bm_ver"] = count
        avail, bm = hole["_avail"], hole["_bm"]
        failed = hole.setdefault("_failed", {})
        if bm is None or avail.area < minimum:
            failed[key] = -1
            continue
        raw = hole["raw"]
        prepare(raw)
        l, t, r, b = avail.bounds
        rw, rh = bm["rw"], bm["rh"]
        near = board.local(options[0], l, t, max(rw, rh) + 4)
        for mask in options:
            if not _fits(mask, rw, rh):
                continue
            hit = scan_region_bitmap(bm, board, mask, near, cover_poly=raw)
            if hit is None and max(rw - mask.w, rh - mask.h) <= 600:
                # Tight fits may sit between grid points, especially in round holes.
                for _, tx, ty, _, _ in _samples(board, avail, [mask], fine_step_mm,
                                                 tight_step_mm, cap=5):
                    if (raw.covers(board._poly(mask, tx, ty))
                            and board.legal(mask, tx, ty, near)):
                        hit = tx, ty
                        break
            if hit is None:
                continue
            x, y = hit
            for dx, dy in quad_dirs[count % 4]:
                if dx:
                    span = x - round(l) if dx < 0 else round(r) - x - mask.w
                else:
                    span = y - round(t) if dy < 0 else round(b) - y - mask.h
                if span > 0:
                    x, y = board.slide_direction(mask, x, y, dx, dy, span, near)
            if (0 <= x <= board.w - mask.w and 0 <= y <= board.h - mask.h
                    and raw.covers(board._poly(mask, x, y))):
                return mask, x, y
            # A slide across a concavity may leave this opening; retain the exact hit.
            return mask, *hit
        failed[key] = count
    return None


_CARDINAL = (0, 90, 180, 270)


def _rotate_child(parent, angle, child, rel, x, y):
    """Rotate a Y-up local box, then normalize to the rotated parent minimum."""
    if angle == 0:
        return x, y
    # Dimensions before the parent turn: at 90 degrees the old height
    # becomes the final width, and at 270 the old width is the final height.
    w, h = grid(child.width), grid(child.height)
    if rel in (90, 270):
        w, h = h, w
    if angle == 90:
        return grid(parent.height) - y - h, x
    if angle == 180:
        return grid(parent.width) - x - w, grid(parent.height) - y - h
    if angle == 270:
        return y, grid(parent.width) - x - w
    raise ValueError("prematched parents require a cardinal rotation")


def prematch_holes(project, fixed_keys=()) -> tuple[
    dict[tuple[str, int], list[tuple[str, int, int, int, int]]], set[tuple[str, int]]
]:
    """Pack each opening once in the parent's unrotated frame, before sheet search."""
    if not getattr(project, "allow_hole_nesting", True):
        return {}, set()
    fixed = set(fixed_keys)
    parts = project.by_id()
    areas = {p.uid: _outer_area(p) for p in project.parts}
    sizes = {p.uid: sorted((grid(p.width), grid(p.height))) for p in project.parts}
    order = sorted(((p.uid, c) for p in project.parts for c in range(1, p.qty + 1)
                    if (p.uid, c) not in fixed), key=lambda k: (-areas[k[0]], *k))
    gap = grid(project.gap)
    children = {}
    consumed = set()
    pose_cache = {}
    masks = {}

    def options(part, angles, step, holes):
        orientation = part.uid, angles
        key = orientation, step, holes
        if key not in masks:
            if orientation not in pose_cache:
                pose_cache[orientation] = poses(replace(part, angles=angles))
            masks[key] = [build_mask(part.uid, pose, step, allow_holes=holes)
                          for pose in pose_cache[orientation]]
        return masks[key]

    for index, parent_key in enumerate(order):
        uid, copy = parent_key
        parent = parts[uid]
        if not parent.holes or not set(parent.angles).issubset(_CARDINAL):
            continue
        # Bounding boxes can only shrink under erosion. Avoid constructing a
        # local board for the many small drill holes with no possible guest.
        openings = []
        for ring in parent.holes:
            xs, ys = zip(*ring)
            short, long = sorted((grid(max(xs) - min(xs)), grid(max(ys) - min(ys))))
            openings.append((short - 2 * gap, long - 2 * gap))
        board = None
        step = min(100, max(25, round(max(parent.width, parent.height) * 100 / 300)))
        # A contained outer contour is strictly smaller. A consumed frame
        # still gets its own turn here, allowing any number of nested levels.
        for guest_key in order[index + 1:]:
            if guest_key in consumed:
                continue
            gid, number = guest_key
            short, long = sizes[gid]
            if not any(short <= a and long <= b for a, b in openings):
                continue
            guest = parts[gid]
            angles = tuple(rel for rel in _CARDINAL
                           if all((pa + rel) % 360 in guest.angles for pa in parent.angles))
            if not angles:
                continue
            if board is None:
                board = FastBoard(grid(parent.width), grid(parent.height), gap, step,
                                  margin=0, index=1, allow_holes=True)
                board.commit(parent, copy, options(parent, (0,), step, True)[0], 0, 0)
            if not any(h["free_area"] >= areas[gid] * .85 for h in board.open_holes):
                continue
            # Reserve the entire guest shell here. Its own holes are filled
            # separately, so siblings cannot collide with future descendants.
            hit = find_in_holes(board, guest, options(guest, angles, step, False), max_holes=128)
            if hit is None:
                continue
            mask, x, y = hit
            geom = board._poly(mask, x, y)
            if (not any(h["raw"].contains(geom) for h in board.open_holes)
                    or not board.legal(mask, x, y, board.records)):
                continue
            board.commit(guest, number, mask, x, y)
            children.setdefault(parent_key, []).append((gid, number, mask.angle,
                                                        x, board.h - y - mask.h))
            consumed.add(guest_key)

    # Each edge accepts every allowed turn of its parent, so angle feasibility
    # is transitive. Compose the integer transforms once, from leaves to roots.
    for key in reversed(order):
        if key not in children:
            continue
        direct = children[key]
        for gid, number, rel, x, y in tuple(direct):
            for sid, scopy, sub_rel, sx, sy in children.pop((gid, number), ()):
                dx, dy = _rotate_child(parts[gid], rel, parts[sid], sub_rel, sx, sy)
                direct.append((sid, scopy, (rel + sub_rel) % 360, x + dx, y + dy))
    return children, consumed


def expand_prematched(project, placements, assemblies) -> list[Placement]:
    """Expand flattened assemblies on their parent's sheet in world millimetres."""
    parts = project.by_id()
    result = []
    for pl in placements:
        result.append(pl)
        for uid, copy, rel, lx, ly in assemblies.get((pl.uid, pl.copy), ()):
            dx, dy = _rotate_child(parts[pl.uid], pl.angle, parts[uid], rel, lx, ly)
            result.append(Placement(uid, copy, pl.sheet, (grid(pl.x) + dx) / 100,
                                    (grid(pl.y) + dy) / 100, (pl.angle + rel) % 360))
    return result
