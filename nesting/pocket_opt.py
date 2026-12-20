"""Reclaim free sheet regions and compact movable boundary parts."""
from shapely import Polygon, box, make_valid, unary_union
from shapely.errors import GEOSException

from .bitmap_board import FastBoard, Mask
from .hole_packer import _fits, _outer_area, _polygons, build_region_bitmap, find_in_holes, scan_region_bitmap
from .model import Placement, Plan


def _regions(board, max_x, min_area_cmm2, *, bays):
    limit = board.w if max_x is None else min(board.w, max_x)
    if limit <= 0:
        return []
    region = box(0, 0, limit, board.h)
    try:
        # Both searches use the same obstacles on an unchanged board.
        key = board.version, limit, board.gap
        cached = getattr(board, "_pocket_union", None)
        if cached is not None and cached[0] == key:
            union = cached[1]
        else:
            obstacles = [geom.buffer(board.gap, quad_segs=3) if board.gap > 0 else geom
                         for l, t, r, b, geom in board.records
                         if l < limit and r > 0 and t < board.h and b > 0]
            union = unary_union(obstacles)
            board._pocket_union = key, union
        if bays:
            region = union.convex_hull.intersection(region)
        diff = region.difference(union)
        if not diff.is_valid:
            diff = make_valid(diff)
        return sorted((p for p in _polygons(diff) if p.area >= min_area_cmm2),
                      key=lambda p: (-p.area, *p.bounds[:2]))
    except GEOSException:
        return []


def extract_free_pockets(board: FastBoard, *, max_x: int | None = None,
                         min_area_cmm2: float = 60000.0) -> list[Polygon]:
    return _regions(board, max_x, min_area_cmm2, bays=False)


def extract_open_bays(board: FastBoard, *, max_x: int | None = None,
                      min_area_cmm2: float = 40000.0) -> list[Polygon]:
    """Return gaps inside the occupied hull, excluding the unused outer strip."""
    return _regions(board, max_x, min_area_cmm2, bays=True)


def pocket_bitmap(pocket):
    l, t, r, b = pocket.bounds
    return build_region_bitmap(pocket, hs=100 if max(r-l, b-t) <= 24000 else 150)


def try_place_in_pockets(board: FastBoard, part, options: list[Mask], pockets: list[Polygon],
                         *, max_x: int | None = None, fine_step_mm: float = 0.6,
                         pocket_bitmaps=None, check_holes: bool = True) -> tuple[Mask, int, int] | None:
    """Prebuilt regions follow a separate hole pass; always check live obstacles."""
    if not options:
        return None
    limit = board.w if max_x is None else min(board.w, max_x)
    if check_holes and pocket_bitmaps is None and board.allow_holes:
        hit = find_in_holes(board, part, options, max_holes=128)
        if hit and hit[1] + hit[0].w <= limit:
            return hit
    minimum = _outer_area(part) * .85
    checked = 0
    for i, pocket in enumerate(pockets):
        if checked >= 24:
            break
        if pocket.area < minimum:
            continue
        l, t, r, b = pocket.bounds
        fitting = [m for m in options if _fits(m, r-l, b-t)]
        if not fitting:
            continue
        checked += 1
        bm = pocket_bitmaps[i] if pocket_bitmaps is not None else pocket_bitmap(pocket)
        if bm is None:
            continue
        near = board.local(options[0], bm["l0"], bm["t0"], max(bm["rw"], bm["rh"]) + 4)
        for mask in fitting:
            hit = scan_region_bitmap(bm, board, mask, near, cover_poly=None, max_x=limit)
            if hit is None:
                continue
            x, y = hit
            rx, ry = board.refine_wedge(mask, x, y)
            if 0 <= rx <= limit - mask.w and 0 <= ry <= board.h - mask.h:
                return mask, rx, ry
            if 0 <= x <= limit - mask.w and 0 <= y <= board.h - mask.h:
                return mask, x, y
    return None


def compact_sheet_boundary(project, sheet_placements: list[Placement], fixed_keys: set[tuple[str, int]],
                           board_factory, get_options_fn, max_rounds: int = 1) -> list[Placement] | None:
    from .compaction import shake_sheet, strip_shrink_lns
    from .solver import score

    current = strip_shrink_lns(
        project, sheet_placements, fixed_keys, board_factory, get_options_fn,
        hole_finder=find_in_holes, pocket_extractor=extract_free_pockets,
        pocket_scanner=try_place_in_pockets, max_rounds=max_rounds,
    ) or sheet_placements
    current = shake_sheet(project, current, fixed_keys, rounds=1) or current
    if current is not sheet_placements and score(project, Plan(project.revision, current)) < score(
            project, Plan(project.revision, sheet_placements)):
        return current
    return None
