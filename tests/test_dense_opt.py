"""Regression tests for bitmap search and dense packing (board units: 0.01 mm)."""
from dataclasses import replace

import pytest

from nesting.bitmap_board import PROFILE_HOLED, PROFILE_SOLID, FastBoard, build_mask
from nesting.hole_packer import expand_prematched, prematch_holes
from nesting.model import Part, Placement, Plan, Project, rectangle
from nesting.solver import grid, poses, score, solve
from nesting.tail_opt import outer_area
from nesting.validation import min_distance, validate

STEP = 100


def _parts():
    return [
        Part("U", "Slot", [(0, 0), (18, 0), (18, 14), (12, 14),
                           (12, 4), (6, 4), (6, 14), (0, 14)], qty=8),
        Part("L", "Angle", [(0, 0), (20, 0), (20, 5), (6, 5), (6, 12), (0, 12)], qty=8),
        Part("H", "Frame", [(0, 0), (16, 0), (16, 12), (0, 12)], qty=8,
             holes=[[(3, 3), (3, 9), (13, 9), (13, 3)]])
    ]


def _board(gap=2.0):
    return FastBoard(grid(90), grid(60), grid(gap), STEP, 0, 1)


def _mask(part):
    return build_mask(part.uid, poses(part)[0], STEP)


def _populate(board):
    for part, x, y in zip(_parts(), (0, 23, 0), (0, 7, 25)):
        board.commit(part, 1, _mask(part), grid(x), grid(y))


def test_hruns_bit_exact_with_runs():
    masks = [_mask(p) for p in _parts()]
    for gap in (2.0, 0.0):
        b = _board(gap)
        for populated in (False, True):
            if populated:
                _populate(b)
            for mask in masks:
                assert b.anchors(mask, use_hruns=True) == b.anchors(mask, use_hruns=False)
            for cols in (1, b.cols // 2, b.cols):
                limit = (1 << (cols * b.stride)) - 1
                for rows in (1, 3, 17, b.stride - 1):
                    assert ((b.repeated << rows) - b.repeated) & limit == (
                        b.repeated * ((1 << rows) - 1)) & limit


def test_two_layer_cache_non_monotonic_safety(monkeypatch):
    b = _board()
    slot, angle, frame = _parts()
    mask = _mask(angle)
    key = mask.uid, mask.angle
    # Only the first raster anchor is a false positive.
    legal = b.legal
    monkeypatch.setattr(b, "legal", lambda m, x, y, near:
                        (x, y) != (0, 0) and legal(m, x, y, near))
    assert b.find([mask], 0, max_skips=1) is None
    assert b._fail_ver[key] == b.version
    assert key not in b._dead_masks
    big = _mask(Part("big", "Big", [(0, 0), (92, 0), (92, 10), (0, 10)]))
    assert b.anchors(big) == 0
    assert b.find([big], 0) is None
    assert (big.uid, big.angle) in b._dead_masks
    version = b.version
    b.commit(frame, 1, _mask(frame), grid(65), grid(35))
    assert b.version == version + 1
    result = b.find([mask], 0)
    assert result is not None
    _, x, y = result
    assert b.legal(mask, x, y, b.local(mask, x, y, 0))


def test_max_cols_pruning_preserves_optimum(monkeypatch):
    b = _board()
    _populate(b)
    part = _parts()[1]
    options = [build_mask(part.uid, o, STEP) for o in poses(part)]
    assert len({m.w for m in options}) >= 2
    anchors = b.anchors
    for strategy in (0, 1, 2):
        def key(result):
            m, x, y = result
            if strategy == 1:
                return max(b.x_end, x + m.w), x, y, m.angle
            return x + .58 * m.w, y, x, m.angle

        actual = b.find(options, strategy, post_refine=True, use_cache=False)
        with monkeypatch.context() as patch:
            patch.setattr(b, "anchors", lambda mask, max_cols=None, use_hruns=True:
                          anchors(mask, max_cols=None, use_hruns=use_hruns))
            oracle = [b.find([m], strategy, post_refine=True, use_cache=False)
                      for m in options]
        assert actual is not None
        assert key(actual) <= min(key(r) for r in oracle if r is not None)


def test_per_column_skip_does_not_leak_across_columns(monkeypatch):
    b = _board()
    mask = _mask(_parts()[1])
    # Seven failures in column zero, then one failure before a valid pocket.
    bits = 0b1111111 | (0b11 << b.stride)
    monkeypatch.setattr(b, "anchors", lambda *args, **kwargs: bits)
    monkeypatch.setattr(b, "legal", lambda m, x, y, near: (x, y) == (STEP, STEP))
    monkeypatch.setattr(b, "refine", lambda m, x, y, enhanced=True: (x, y))
    opts = dict(per_col_skips=8, use_cache=False, post_refine=False)
    assert b.find([mask], 0, legacy_skip=True, **opts) is None
    assert b.find([mask], 0, legacy_skip=False, **opts)[1:] == (STEP, STEP)


def test_enhanced_refine_angled_legality():
    b = _board()
    wedge = Part("W", "Wedge", [(0, 24), (24, 24), (0, 0)])
    angle = _parts()[1]
    b.commit(wedge, 1, _mask(wedge), 0, 0)
    b.commit(angle, 1, _mask(angle), grid(34), grid(5))
    mask = _mask(_parts()[2])
    x = y = grid(15)
    assert b.legal(mask, x, y, b.local(mask, x, y, 0))
    basic = b.refine(mask, x, y, enhanced=False)
    enhanced = b.refine(mask, x, y, enhanced=True)
    for rx, ry in (basic, enhanced):
        assert 0 <= rx <= min(x, b.w - mask.w)
        assert 0 <= ry <= min(y, b.h - mask.h)
        assert b.legal(mask, rx, ry, b.local(mask, rx, ry, 0))
    assert enhanced <= basic


def test_determinism_locks_and_zero_gap():
    for gap in (2.0, 0.0):
        project = Project(gap=gap, parts=_parts())
        frame = project.parts[-1]
        assert outer_area(frame) > frame.area
        fixed = (Placement("H", 1, 1, 5, 5, 0), Placement("L", 2, 1, 36, 8, 90))
        plan = solve(project, fixed)
        assert plan == solve(project, fixed)
        assert not plan.unplaced
        assert validate(project, plan) == []
        assert all(p in plan.placements for p in fixed)
        if gap:
            assert min_distance(project, plan, 1) >= gap - 1e-6


def test_progress_callback_invoked():
    project = Project(parts=_parts())
    calls = []
    # Solver callbacks receive four positional arguments, not one tuple.
    solve(project, progress=lambda *args: calls.append(args))
    assert calls
    for trial, total_trials, done, total_items in calls:
        assert 1 <= trial <= total_trials
        assert 0 <= done <= total_items


def test_randomized_stress_concave_holed_locked_and_zero_gap():
    import random

    for seed in range(24):
        rng = random.Random(1000 + seed)
        parts = _parts() + [
            Part("S", "Step", [(0, 0), (18, 0), (18, 5), (12, 5),
                               (12, 9), (7, 9), (7, 14), (0, 14)]),
            Part("T", "Triangle", [(0, 0), (rng.randint(12, 20), 0), (0, 12)]),
        ]
        for part in parts:
            part.qty = 4
            part.angles = tuple(rng.sample(part.angles, rng.choice((1, 1, 2))))
        margin = (0.0, 4.0, 8.0)[seed % 3]
        project = Project(width=rng.randint(160, 210), height=rng.randint(120, 160),
                          sheets=rng.randint(3, 5), margin=margin,
                          gap=(0.0, 2.0)[seed % 2], parts=parts)
        fixed = ()
        if seed % 4 < 2:
            fixed = tuple(Placement(p.uid, 1, sheet, margin + rng.randint(0, 30),
                                    margin + rng.randint(0, 30), p.angles[0])
                          for sheet, p in enumerate(parts[1:3], 1))

        plan = solve(project, fixed)
        assert validate(project, plan) == [], seed
        assert not plan.unplaced, seed
        assert all(lock in plan.placements for lock in fixed), seed
        if project.gap:
            for sheet in {p.sheet for p in plan.placements}:
                distance = min_distance(project, plan, sheet)
                assert distance is None or distance >= project.gap - 1e-6, seed
        if seed < 6:
            assert solve(project, fixed) == plan, seed


def test_tail_sheet_elimination_end_to_end(monkeypatch):
    from nesting import dense
    from nesting.model import Plan
    from nesting.solver import score
    from nesting.tail_opt import optimize_tail

    slot, angle, frame = _parts()
    slot.qty, angle.qty, frame.qty = 1, 2, 1
    project = Project(width=100, height=70, sheets=2, margin=5, gap=2,
                      parts=[slot, angle, frame])
    first, last = (FastBoard(grid(90), grid(60), grid(project.gap), STEP,
                             grid(project.margin), sheet) for sheet in (1, 2))
    first.commit(slot, 1, _mask(slot), 0, 0)
    first.commit(frame, 1, _mask(frame), grid(30), 0)
    last.commit(angle, 1, _mask(angle), 0, 0)
    last.commit(angle, 2, _mask(angle), grid(25), 0)
    initial = Plan(project.revision, first.entries + last.entries)
    assert validate(project, initial) == []

    # Substitute only the starting layout; keep both production packing callbacks.
    def optimize_fixture(project, best_plan, fixed, pack_subset_fn, backfill_fn):
        return optimize_tail(project, initial, fixed, pack_subset_fn, backfill_fn)

    monkeypatch.setattr(dense, "optimize_tail", optimize_fixture)
    lock = first.entries[0]
    result = dense.solve_dense(project, (lock,), strategies=(0,))
    assert {p.sheet for p in result.placements} == {1}
    assert score(project, result) < score(project, initial)
    assert lock in result.placements
    assert sorted((p.uid, p.copy) for p in result.placements) == sorted(
        (p.uid, p.copy) for p in initial.placements)
    assert validate(project, result) == []
    assert min_distance(project, result, 1) >= project.gap - 1e-6

    tail_lock = last.entries[0]
    guarded = dense.solve_dense(project, (lock, tail_lock), strategies=(0,))
    assert {p.sheet for p in guarded.placements} == {1, 2}
    assert guarded == initial
    assert tail_lock in guarded.placements
    assert validate(project, guarded) == []


def test_audit_m1_integer_pruning_and_m3_budget_cache(monkeypatch):
    # M1: exact integer pruning must retain tied angle 0 regardless of order.
    from nesting.bitmap_board import Mask
    import numpy as np

    tri = np.array([(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)], dtype=np.float64)
    m0 = Mask("T", 0, 1, 1, tri, [(0, 0, 1)], [(0, 0, 1, 1)])
    m180 = Mask("T", 180, 1, 1, tri, [(0, 0, 1)], [(0, 0, 1, 1)])
    b1 = FastBoard(20, 10, 0, 1, 0, 1)
    monkeypatch.setattr(b1, "anchors", lambda mask, max_cols=None, use_hruns=True:
                        (1 << (16 * b1.stride)) if (max_cols is None or max_cols > 16) else 0)
    monkeypatch.setattr(b1, "legal", lambda *args: True)
    res_rev = b1.find([m180, m0], 0, post_refine=False, use_cache=False)
    res_fwd = b1.find([m0, m180], 0, post_refine=False, use_cache=False)
    assert res_rev is not None and res_rev[0].angle == 0
    assert res_fwd is not None and res_fwd[0].angle == 0

    # M3: truncated failure cache must not block a larger budget at same version.
    b2 = _board()
    mask = _mask(_parts()[1])
    legal = b2.legal
    monkeypatch.setattr(b2, "legal", lambda m, x, y, near:
                        (x, y) != (0, 0) and legal(m, x, y, near))
    assert b2.find([mask], 0, max_skips=1, use_cache=True) is None
    assert (mask.uid, mask.angle) not in b2._dead_masks
    found = b2.find([mask], 0, max_skips=16, use_cache=True)
    assert found is not None
    assert b2.legal(mask, found[1], found[2], b2.local(mask, found[1], found[2], 0))


def _frame(uid, size, opening):
    from nesting.model import rectangle

    inset = (size - opening) / 2
    hole = [(x + inset, y + inset) for x, y in rectangle(opening, opening)]
    return Part(uid, uid, rectangle(size, size), holes=[hole])


def _hole_project(size, *parts):
    return Project(width=size, height=size, sheets=1, margin=4, gap=2,
                   allow_hole_nesting=True, parts=list(parts))


def _assert_inside(plan, frame, child):
    from shapely import Polygon
    from nesting.model import world, world_holes

    parent, = [p for p in plan.placements if p.uid == frame.uid]
    hole = Polygon(world_holes(frame, parent)[0])
    children = [p for p in plan.placements if p.uid == child.uid]
    assert len(children) == child.qty
    for p in children:
        assert p.sheet == parent.sheet
        assert hole.contains_properly(Polygon(world(child, p)))


def _assert_complete(project, plan):
    assert plan.unplaced == []
    assert len(plan.placements) == sum(part.qty for part in project.parts)
    assert validate(project, plan) == []
    for sheet in {p.sheet for p in plan.placements}:
        assert min_distance(project, plan, sheet) >= project.gap - 1e-6


def test_mandatory_hole_nesting_toggle_acceptance():
    from nesting.model import rectangle

    frame = _frame("A", 100, 60)
    small = Part("S", "Insert", rectangle(24, 20))
    project = _hole_project(116, frame, small)
    plan = solve(project)
    _assert_complete(project, plan)
    _assert_inside(plan, frame, small)

    project.allow_hole_nesting = False
    plan = solve(project)
    assert [p.uid for p in plan.unplaced] == [small.uid]
    assert validate(project, plan) == []


def test_multi_part_in_single_hole_and_two_level_nesting():
    from shapely import Point
    from nesting.model import rectangle

    circle = Point(80, 80).buffer(55, quad_segs=8)
    hole = [(round(x, 2), round(y, 2)) for x, y in circle.exterior.coords[:-1]]
    frame = Part("A", "Round opening", rectangle(160, 160), holes=[hole])
    inserts = Part("S", "Insert", rectangle(25, 20), qty=4)
    project = _hole_project(180, frame, inserts)
    plan = solve(project)
    _assert_complete(project, plan)
    _assert_inside(plan, frame, inserts)

    outer = _frame("A", 180, 130)
    inner = _frame("B", 100, 60)
    core = Part("C", "Core", rectangle(25, 20))
    project = _hole_project(196, outer, inner, core)
    plan = solve(project)
    _assert_complete(project, plan)
    _assert_inside(plan, outer, inner)
    _assert_inside(plan, inner, core)


def test_arbitrary_angles_end_to_end_and_determinism():
    angles = (0, 15, 30, 45, 90, 135, 180, 270)
    project = _hole_project(
        220,
        Part("C", "Chamfer", [(0, 0), (32, 0), (32, 13), (24, 21), (0, 21)],
             qty=7, angles=angles),
        Part("W", "Wedge", [(0, 0), (30, 0), (19, 16), (4, 19)],
             qty=8, angles=(0, 37, 127)),
        Part("B", "Bracket", [(0, 0), (46, 0), (46, 24), (38, 32), (0, 32)],
             qty=3, angles=angles, holes=[[(5, 5), (35, 5), (35, 27), (5, 27)]]),
    )
    plan = solve(project)
    assert plan == solve(project)
    _assert_complete(project, plan)


def test_off_center_hole_orientations_and_unplaced_recovery():
    from nesting.hole_packer import find_in_holes
    from nesting.model import Missing, Plan, rectangle
    from nesting.solver import score
    from nesting.tail_opt import optimize_tail

    offset = Part("O", "Offset", rectangle(40, 40), angles=(0, 90, 180, 270),
                  holes=[[(6, 6), (14, 6), (14, 14), (6, 14)]])
    assert len(poses(offset)) == 4

    frame = _frame("A", 100, 60)
    small = Part("S", "Insert", rectangle(24, 20))
    project = _hole_project(116, frame, small)
    board = FastBoard(grid(108), grid(108), grid(2), STEP, grid(4), 1, allow_holes=True)
    mask = build_mask(frame.uid, poses(frame)[0], STEP, allow_holes=True)
    board.commit(frame, 1, mask, 0, 0)
    initial = Plan(project.revision, board.entries.copy(), [Missing("S", 1, "No space")])

    def backfill(frozen, remaining, target, fine_step, budget):
        assert target == 1 and frozen == board.entries
        (part, copy), = remaining
        hit = find_in_holes(board, part, [_mask(part)], fine_step_mm=fine_step)
        assert hit is not None
        board.commit(part, copy, *hit)
        return board.entries.copy()

    # Disable repacking so only Stage 0 can recover the missing insert.
    result = optimize_tail(project, initial, (), lambda *args: None, backfill)
    _assert_complete(project, result)
    _assert_inside(result, frame, small)
    assert score(project, result) < score(project, initial)


def test_clone_isolates_live_hole_and_search_caches():
    from copy import deepcopy
    from nesting.hole_packer import find_in_holes
    from nesting.model import rectangle

    board = FastBoard(grid(90), grid(60), grid(1), STEP, 0, 1, allow_holes=True)
    frame = _frame("F", 40, 30)
    board.commit(frame, 1, build_mask("F", poses(frame)[0], STEP, allow_holes=True), 0, 0)
    insert = Part("I", "Insert", rectangle(8, 8), qty=2)
    mask = _mask(insert)
    board.commit(insert, 1, *find_in_holes(board, insert, [mask]))

    # These fit the eroded opening's bounding box but not beside the insert.
    def miss(b, side):
        part = Part(str(side), "Blocked", rectangle(side, side))
        assert find_in_holes(b, part, [_mask(part)]) is None
        big = _mask(Part("big" + str(side), "Blocked on sheet", rectangle(58, 58)))
        assert b.find([big], 0) is None
        assert (big.uid, big.angle) in b._dead_masks
        assert b._fail_ver[big.uid, big.angle] == b.version

    miss(board, 24)
    hole, = board.open_holes
    assert len(hole["children"]) == 1 and hole["_failed"]
    assert len(hole["_bm"]["dv"]) > 1 and hole["_bm"]["dvh"]
    anchors = board.anchors(mask)
    before = deepcopy(vars(board))
    clone = board.clone()
    assert vars(clone) == before

    # Search before committing: a commit can invalidate and replace the bitmap.
    miss(clone, 25)
    other, = clone.open_holes
    assert other["_failed"] != hole["_failed"]
    for key in ("dv", "dvh"):
        assert other["_bm"][key] != hole["_bm"][key]
    clone.commit(insert, 2, *find_in_holes(clone, insert, [mask]))
    assert len(other["children"]) == 2
    outside = _parts()[1]
    clone.commit(outside, 1, _mask(outside), grid(45), 0)
    assert clone.find([mask], 4, wedge_refine=True) is not None
    assert clone.x_end > board.x_end and clone.anchors(mask) != anchors
    assert vars(board) == before
    assert board.anchors(mask) == anchors


def test_refine_wedge_slides_down_left_without_overlap():
    from nesting.model import rectangle

    slope = Part("W", "Slope", [(0, 24), (24, 24), (0, 0)])
    mask = _mask(Part("S", "Slider", rectangle(4, 4)))
    for gap in (0.0, 2.0):
        board = _board(gap)
        board.commit(slope, 1, _mask(slope), 0, 0)
        # In board coordinates the diagonal is x + y = 24 mm.
        x, y = grid(12 + 1.5 * gap), grid(12)
        assert board.legal(mask, x, y, board.records)
        basic_x, _ = board.refine(mask, x, y)
        rx, ry = board.refine_wedge(mask, x, y)
        assert rx < basic_x and ry > y
        for px, py in ((rx, ry), board.refine_wedge(mask, board.w - mask.w, board.h - mask.h)):
            assert 0 <= px <= board.w - mask.w and 0 <= py <= board.h - mask.h
            assert board.legal(mask, px, py, board.records)
            assert board._poly(mask, px, py).intersection(board.records[0][-1]).area == 0


def test_width_strategies_prune_like_unpruned_oracle(monkeypatch):
    from nesting.model import rectangle

    part = Part("R", "Rotatable", rectangle(20, 10))
    options = [build_mask(part.uid, pose, STEP) for pose in poses(part)]
    # Wide fits at x=0; narrow first fits at the right edge of the blocker.
    # At 9 mm strategies 4 and 5 disagree; at 10 mm strategy 4 ties.
    for width in (7, 9, 10):
        board = _board(0)
        block = Part("B", "Block", rectangle(width, 50))
        board.commit(block, 1, _mask(block), 0, grid(10))
        anchors = board.anchors
        limits = []

        def observed(mask, max_cols=None, use_hruns=True):
            if max_cols is not None:
                limits.append(max_cols)
            return anchors(mask, max_cols, use_hruns)

        monkeypatch.setattr(board, "anchors", observed)
        for strategy in (4, 5):
            def key(hit):
                m, x, y = hit
                if strategy == 4:
                    return x + m.w, x, y, m.angle
                return 100 * x + 85 * m.w, y, x, m.angle

            for post in (False, True):
                kwargs = dict(post_refine=post, wedge_refine=True, use_cache=False)
                # A singleton has no incumbent and therefore no column cap.
                limits.clear()
                oracle = min(key(board.find([m], strategy, **kwargs)) for m in options)
                assert not limits
                for order in (options, options[::-1]):
                    assert key(board.find(order, strategy, **kwargs)) == oracle
                assert any(0 < n < (board.w - grid(20)) // STEP + 1 for n in limits)


def test_region_bitmap_exact_cover_and_inclusive_max_x():
    from shapely import Point, box
    from nesting.hole_packer import build_region_bitmap, scan_region_bitmap
    from nesting.model import rectangle

    board = _board(0)
    region = box(123, 77, 1123, 627).difference(box(123, 227, 423, 477))
    bm = build_region_bitmap(region, hs=50)
    # Check every pixel including the forbidden padding of each 11-row column.
    for col in range(bm["cols"]):
        for row in range(bm["stride"]):
            center = Point(123 + 50 * col + 25, 77 + 50 * row + 25)
            bit = 1 << (col * bm["stride"] + row)
            assert bool(bm["pixels"] & bit) == (not region.covers(center))

    mask = _mask(Part("S", "Square", rectangle(2, 2)))
    assert scan_region_bitmap(bm, board, mask, board.records) == (423, 77)
    # A one-unit cut excludes the first column; a live obstacle excludes two rows.
    cover = box(424, 77, 1123, 627)
    block = Part("B", "Block", rectangle(1, 1))
    board.commit(block, 1, _mask(block), 473, 77)
    assert scan_region_bitmap(bm, board, mask, board.records, cover_poly=cover,
                              max_x=673) == (473, 177)
    assert scan_region_bitmap(bm, board, mask, board.records, cover_poly=cover,
                              max_x=672) is None


def test_round_hole_subcell_fit_uses_exact_fallback():
    from shapely import Point
    from nesting.hole_packer import build_region_bitmap, find_in_holes, scan_region_bitmap
    from nesting.model import Plan, rectangle

    def ring(center, radius):
        circle = Point(center, center).buffer(radius, quad_segs=8)
        return [(round(x, 2), round(y, 2)) for x, y in circle.exterior.coords[:-1]]

    frame = Part("F", "Frame", rectangle(30, 30), holes=[ring(15, 10)])
    disk = Part("D", "Disk", ring(9.9, 9.9))
    board = FastBoard(3000, 3000, 0, STEP, 0, 1, allow_holes=True)
    board.commit(frame, 1, build_mask("F", poses(frame)[0], STEP, allow_holes=True), 0, 0)
    hole = board.open_holes[0]["raw"]
    bm = build_region_bitmap(hole)
    mask = _mask(disk)
    assert 0 < bm["rw"] - mask.w < bm["hs"]
    assert scan_region_bitmap(bm, board, mask, board.records, cover_poly=hole) is None
    hit = find_in_holes(board, disk, [mask])
    assert hit is not None and hole.covers(board._poly(*hit))
    board.commit(disk, 1, *hit)
    project = Project(width=30, height=30, margin=0, gap=0, parts=[frame, disk])
    assert validate(project, Plan(project.revision, board.entries)) == []


def test_zero_gap_four_inserts_tile_one_hole_only_when_enabled():
    from dataclasses import replace
    from nesting.model import rectangle

    frame = _frame("F", 30, 20)
    inserts = Part("S", "Tile", rectangle(10, 10), qty=4)
    project = Project(width=30, height=30, margin=0, gap=0, parts=[frame, inserts])
    plan = solve(project)
    assert not plan.unplaced and validate(project, plan) == []
    assert {(p.x, p.y) for p in plan.placements if p.uid == "S"} == {
        (5, 5), (5, 15), (15, 5), (15, 15)}
    solid = replace(project, allow_hole_nesting=False)
    blocked = solve(solid)
    assert [p.uid for p in blocked.placements] == ["F"]
    assert {(p.uid, p.copy) for p in blocked.unplaced} == {("S", i) for i in range(1, 5)}
    assert validate(solid, blocked) == []


def test_shake_sheet_cannot_tunnel_through_thin_wall_or_frame():
    from dataclasses import replace
    from nesting.compaction import shake_sheet
    from nesting.model import Plan, rectangle

    chip = Part("C", "Chip", rectangle(2, 2))
    for barrier in (Part("F", "Wall", rectangle(.1, 60)), _frame("F", 40, 39.8)):
        project = Project(width=100, height=60, margin=0, gap=0, parts=[barrier, chip])
        lock = Placement("F", 1, 1, 30, 10 if barrier.holes else 0, 0)
        # The 15 mm crossing falls between the 10.24 and 20.48 mm ray probes.
        start = [lock, Placement("C", 1, 1, 45, 22, 0)]
        assert validate(project, Plan(0, start)) == []

        def shake():
            return shake_sheet(project, [replace(p) for p in start], {("F", 1)},
                               rounds=1, require_improve=False)

        result = shake()
        assert result is not None and result == shake()
        assert lock in result and validate(project, Plan(0, result)) == []
        moved, = [p for p in result if p.uid == "C"]
        assert moved.x == 30.1
        if barrier.holes:
            assert 10.1 <= moved.y <= 47.9


def test_strip_shrink_and_free_angle_polish_preserve_rotated_lock():
    from dataclasses import replace
    from nesting.compaction import free_angle_polish, strip_shrink_lns
    from nesting.model import Plan, rectangle
    from nesting.solver import score

    wall = Part("W", "Wall", rectangle(30, .1))
    diamond = Part("D", "Diamond", [(0, 4), (4, 0), (8, 4), (4, 8)],
                   angles=tuple(range(0, 360, 15)))
    project = Project(width=80, height=34, sheets=2, margin=2, gap=0, parts=[wall, diamond])
    lock = Placement("W", 1, 2, 5, 2, 90)
    initial = Plan(0, [lock, Placement("D", 1, 2, 50, 5, 0)])
    assert validate(project, initial) == []

    def factory(sheet):
        return FastBoard(grid(76), grid(30), 0, STEP, grid(2), sheet)

    def run(optimize, full):
        def options(part, step):
            return [build_mask(part.uid, o, step) for o in poses(part) if full or o.angle % 90 == 0]

        def compact():
            return optimize(project, [replace(p) for p in initial.placements], {("W", 1)},
                            factory, options, max_rounds=1)

        result = compact()
        assert result is not None and result == compact()
        plan = Plan(0, result)
        assert lock in result and validate(project, plan) == []
        moved, = [p for p in result if p.uid == "D"]
        assert 5.1 <= moved.x < 50
        if full:
            assert moved.angle % 90 != 0
        return score(project, plan)

    cardinal = run(strip_shrink_lns, False)
    polished = run(free_angle_polish, True)
    assert polished < cardinal < score(project, initial)


def test_tail_accepts_tied_compaction_only_after_backfill_and_guards_lock():
    from dataclasses import replace
    from nesting.model import Plan, rectangle
    from nesting.solver import score
    from nesting.tail_opt import optimize_tail

    project = Project(width=30, height=14, sheets=2, margin=0, gap=0, parts=[
        Part("L", "Rail", rectangle(30, 4)), Part("S", "Block", rectangle(10, 10)),
        Part("T", "Tail", rectangle(16, 10))])
    lock = Placement("L", 1, 1, 0, 10, 0)
    block = Placement("S", 1, 1, 10, 0, 0)
    tail = Placement("T", 1, 2, 0, 0, 0)
    initial = Plan(0, [lock, block, tail])
    tied = [lock, replace(block, x=0)]
    assert validate(project, initial) == []
    assert score(project, Plan(0, tied + [tail])) == score(project, initial)
    attempts = []

    def compact(target, sheet, fixed):
        assert target == 1 and sheet == [lock, block] and fixed == {("L", 1)}
        return tied

    def backfill(frozen, remaining, target, pad, skips):
        assert target == 1 and remaining == [(project.parts[2], 1)]
        attempts.append(frozen)
        if frozen == tied:
            return frozen + [replace(tail, sheet=1, x=10)]

    def optimize(callback, fill):
        return optimize_tail(project, initial, (lock,), lambda *args: None, fill,
                             compact_earlier_fn=callback)

    result = optimize(compact, backfill)
    assert attempts == [[lock, block], tied]
    assert result.placements == tied + [replace(tail, sheet=1, x=10)]
    assert score(project, result) < score(project, initial)
    assert validate(project, result) == []
    assert optimize(compact, lambda *args: None) == initial

    # This equally good layout is legal but moves the locked rail to the bottom.
    moved_lock = [replace(lock, y=0), replace(block, x=0, y=4)]
    assert validate(project, Plan(0, moved_lock + [tail])) == []
    attempts.clear()
    assert optimize(lambda *args: moved_lock, backfill) == initial
    assert attempts == [[lock, block]]


def test_fifteen_degree_mixed_packing_preserves_four_way_score():
    from dataclasses import replace
    from nesting.solver import score

    cardinal = Project(width=210, height=72, margin=4, gap=2, parts=[
        Part("C", "Chamfer", [(0, 0), (18, 0), (18, 9), (14, 13), (0, 13)], qty=2),
        Part("W", "Wedge", [(0, 0), (20, 0), (13, 11), (3, 12)], qty=3),
        _frame("F", 36, 24)])
    angles = tuple(range(0, 360, 15))
    free = replace(cardinal, parts=[replace(p, angles=angles) for p in cardinal.parts])
    assert all(len(poses(p)) > 8 for p in free.parts[:2])
    fixed = (Placement("F", 1, 1, 4, 4, 0),)
    baseline = solve(cardinal, fixed)
    result = solve(free, fixed)
    assert result == solve(free, fixed)
    for project, plan in ((cardinal, baseline), (free, result)):
        _assert_complete(project, plan)
        assert fixed[0] in plan.placements
    assert score(free, result) <= score(cardinal, baseline)


def test_collapsed_non_cardinal_rotation_skipped():
    from nesting.model import rectangle

    part = Part("T", "TinyHole", rectangle(20, 20), angles=(0, 19),
                holes=[[(5, 5), (5.01, 5), (5, 5.01)]])
    project = Project(width=40, height=40, sheets=1, margin=2, gap=2,
                      allow_hole_nesting=True, parts=[part])
    plan = solve(project)
    assert plan.unplaced == []
    assert len(plan.placements) == 1
    assert plan.placements[0].angle == 0
    assert validate(project, plan) == []


def test_locked_frame_after_locked_insert_tracks_hole_occupancy():
    from nesting.model import rectangle

    frame = Part("Z", "Frame", rectangle(18.41, 12), angles=(0,),
                 holes=[[(2, 2), (16.41, 2), (16.41, 10), (2, 10)]])
    insert_a = Part("A", "InsertA", rectangle(7.01, 4), angles=(0,))
    insert_b = Part("B", "InsertB", rectangle(1.4, 4), angles=(0,))
    project = Project(width=18.41, height=12, sheets=1, margin=0, gap=2,
                      allow_hole_nesting=True, parts=[frame, insert_a, insert_b])
    fixed = (Placement("Z", 1, 1, 0, 0, 0), Placement("A", 1, 1, 4, 4, 0))
    plan = solve(project, fixed)
    assert plan.unplaced == []
    assert all(lock in plan.placements for lock in fixed)
    assert validate(project, plan) == []
    assert min_distance(project, plan, 1) >= project.gap - 1e-6


def test_hole_fail_cache_respects_sampling_step():
    from nesting.hole_packer import find_in_holes
    from nesting.model import rectangle

    pts_d = [(1.2, 0.95), (2.2, 0.95), (2.2, 1.2), (5.2, 1.2), (5.2, 2.2), (5.7, 2.2),
             (5.7, 3.2), (5.2, 3.2), (5.2, 5.2), (3.2, 5.2), (3.2, 5.7), (2.2, 5.7),
             (2.2, 5.2), (1.2, 5.2), (1.2, 3.2), (0.95, 3.2), (0.95, 2.2), (1.2, 2.2)]
    hole = [(x, 10 - y) for x, y in pts_d]
    frame = Part("F", "Cross", rectangle(10, 10), holes=[hole])
    insert = Part("S", "Sq", rectangle(4, 4))
    board = FastBoard(grid(10), grid(10), 0, STEP, 0, 1, allow_holes=True)
    board.commit(frame, 1, build_mask("F", poses(frame)[0], STEP, allow_holes=True), 0, 0)
    mask = build_mask("S", poses(insert)[0], STEP, allow_holes=True)
    assert find_in_holes(board, insert, [mask], fine_step_mm=0.5, tight_step_mm=0.5) is None
    hit = find_in_holes(board, insert, [mask], fine_step_mm=0.5, tight_step_mm=0.25)
    assert hit is not None and hit[1:] == (120, 120)


@pytest.mark.parametrize("profile,radius", [(PROFILE_SOLID, 5), (PROFILE_HOLED, 4)],
                         ids=["solid", "holed"])
def test_scored_and_footprint_search_isolate_live_clone_state(profile, radius):
    from copy import deepcopy

    holed = profile is PROFILE_HOLED
    board = FastBoard(grid(90), grid(60), grid(2), STEP, 0, 1, allow_holes=holed,
                      halo_radius=radius, footprint_halo_mm=3)
    frame = _frame("F", 32, 16)
    board.commit(frame, 1, build_mask("F", poses(frame)[0], STEP, holed), 0, 0)
    part = Part("P", "Chip", rectangle(17, 11))
    options = [build_mask("P", o, STEP) for o in poses(part)]
    scored = board.find_scored(options, profile)
    footprint = board.find_halo_footprint(options)
    for hit in (scored, footprint):
        assert hit is not None
        mask, x, y = hit
        assert mask in options and 0 <= x <= board.w - mask.w and 0 <= y <= board.h - mask.h
        assert board.legal(mask, x, y, board.records)
    assert board.find_scored(options[::-1], profile) == scored
    assert board.find_halo_footprint(options[::-1]) == footprint
    with pytest.raises(ValueError, match="halo_radius"):
        board.find_scored(options, PROFILE_SOLID if holed else PROFILE_HOLED)

    caches = ("_halo_cache", "_contact_cache", "_fp_cache", "_fp_geoms")
    fields = ("_skyline", "_halo_pixels", "_fp_pixels", *caches)
    before = {name: deepcopy(getattr(board, name)) for name in fields}
    clone = board.clone()
    for name in fields:
        assert before[name] and getattr(clone, name) == before[name]
    clone.commit(part, 1, *scored)
    assert clone._skyline != board._skyline
    assert clone._halo_pixels != board._halo_pixels
    assert clone._fp_pixels != board._fp_pixels
    for name in caches:
        getattr(clone, name).clear()
    assert {name: getattr(board, name) for name in fields} == before


@pytest.mark.parametrize("halo", [0, -1])
def test_footprint_requires_positive_halo(halo):
    board = FastBoard(grid(90), grid(60), 0, STEP, 0, 1, footprint_halo_mm=halo)
    with pytest.raises(ValueError, match="footprint_halo_mm"):
        board.find_halo_footprint([_mask(_parts()[0])])


def test_prematch_flattens_rotated_descendants_in_offset_holes():
    # Only a quarter turn fits the inner frame into the 36 x 44 opening.
    outer = Part("O", "Outer", rectangle(70, 54),
                 holes=[[(9, 7), (45, 7), (45, 51), (9, 51)]])
    inner = Part("I", "Inner", rectangle(40, 32),
                 holes=[[(5, 4), (31, 4), (31, 24), (5, 24)]])
    core = Part("C", "Core", rectangle(17, 11))
    project = _hole_project(96, outer, inner, core)
    assemblies, consumed = prematch_holes(project)
    assert set(assemblies) == {("O", 1)}
    assert consumed == {("I", 1), ("C", 1)}
    for angle in (0, 90, 180, 270):
        parent = Placement("O", 1, 1, 7.32, 8.57, angle)
        plan = Plan(0, expand_prematched(project, [parent], assemblies))
        _assert_complete(project, plan)
        _assert_inside(plan, outer, inner)
        _assert_inside(plan, inner, core)
        assert parent in plan.placements
        for uid, copy, rel, *_ in assemblies["O", 1]:
            child, = [p for p in plan.placements if (p.uid, p.copy) == (uid, copy)]
            assert child.angle == (angle + rel) % 360
            assert child.angle in project.by_id()[uid].angles


def test_prematch_requires_joint_angles_and_excludes_oversize_hosts():
    frame = replace(_frame("F", 40, 28), angles=(0, 180))
    guest = Part("G", "Guest", rectangle(18, 12), angles=(90, 270))
    project = _hole_project(56, frame, guest)
    assemblies, consumed = prematch_holes(project)
    assert consumed == {("G", 1)}
    for angle in frame.angles:
        parent = Placement("F", 1, 1, 4, 4, angle)
        plan = Plan(0, expand_prematched(project, [parent], assemblies))
        _assert_complete(project, plan)
        assert plan.placements[1].angle in guest.angles

    incompatible = replace(project, parts=[frame, replace(guest, angles=(90,))])
    assert prematch_holes(incompatible) == ({}, set())
    assert prematch_holes(replace(project, allow_hole_nesting=False)) == ({}, set())

    small = replace(project, width=32, height=32)
    assert prematch_holes(small, fixed_keys={("F", 1)}) == ({}, set())
    plan = solve(small)
    assert [(p.uid, p.copy) for p in plan.unplaced] == [("F", 1)]
    assert [(p.uid, p.copy) for p in plan.placements] == [("G", 1)]
    assert validate(small, plan) == []


def test_prematched_guest_blocked_by_lock_is_requeued():
    from nesting import dense

    frame = replace(_frame("F", 40, 24), angles=(0,))
    guest = Part("G", "Guest", rectangle(18, 18), angles=(0,))
    pinned = replace(guest, uid="L", name="Locked")
    project = Project(width=66, height=40, margin=0, gap=2, parts=[frame, guest, pinned])
    lock = Placement("L", 1, 1, 10, 10, 0)
    assemblies, consumed = prematch_holes(project, fixed_keys={("L", 1)})
    assert consumed == {("G", 1)}
    # Run the reserved branch itself: a competing classic plan could mask a lost guest.
    profile = dense._Profile("outer_area", prematch=True)
    plan = dense._eval_candidate_worker(project, (lock,), profile, [("F", 1)], [], assemblies)
    _assert_complete(project, plan)
    assert lock in plan.placements
    _assert_inside(plan, frame, pinned)
    parent, = [p for p in plan.placements if p.uid == "F"]
    reserved = expand_prematched(project, [parent], assemblies)[1]
    assert validate(project, Plan(0, [parent, lock, reserved]))
    moved, = [p for p in plan.placements if p.uid == "G"]
    assert moved.x >= parent.x + frame.width + project.gap


def test_count_board_reverses_overlapping_stamps_and_guards_fixed_donors():
    from nesting.exchange_opt import CountBoard

    part = Part("P", "Tile", rectangle(10, 10), qty=3)
    project = Project(width=42, height=10, gap=2, margin=0, parts=[part])
    first = Placement("P", 1, 1, 0, 0, 0)
    board = CountBoard(project, [first], step_mm=1)
    mask = board.mask(part, 0)

    def snapshot():
        anchors = board._anchors(mask, board.W)  # refresh the lazy packed occupancy
        return board.counts.tobytes(), board._scan.pixels, anchors

    before = snapshot()
    second = board.entry(part, 2, 0, grid(12), 0)
    board.place(second)
    assert board.counts.max() == 2  # legal material, overlapping gap stamps
    assert snapshot()[1] != before[1]
    assert board.colliding_donors(part, 0, grid(6), 0, set()) == [("P", 1), ("P", 2)]
    assert board.colliding_donors(part, 0, grid(6), 0, {("P", 1)}) is None
    assert board.remove(("P", 2)) is second
    assert snapshot() == before
    assert board.to_placements(1) == [first]


@pytest.mark.parametrize("gap", [0.0, 2.0])
def test_recursive_spillover_needs_two_ejections_and_rolls_back_failed_chains(gap):
    from nesting.exchange_opt import relocate_spillover_chains

    # Locked walls partition the sheet into usable widths 30 | 20 | 12.
    # X must evict A, which must evict B into the only empty slot.
    x2 = 34 + 2 * gap
    x3 = x2 + 24 + 2 * gap
    spill, a, b, wall = [Part(uid, uid, rectangle(w, 10), qty=n, angles=(0,))
                         for uid, w, n in (("X", 30, 1), ("A", 20, 1),
                                           ("B", 12, 1), ("W", 4, 2))]
    project = Project(width=x3 + 12, height=10, sheets=2, margin=0, gap=gap,
                      parts=[spill, a, b, wall])
    locks = [Placement("W", 1, 1, 30 + gap, 0, 0), Placement("W", 2, 1, x2 + 20 + gap, 0, 0)]
    first = [Placement("A", 1, 1, 0, 0, 0), Placement("B", 1, 1, x2, 0, 0), *locks]
    initial = Plan(0, first + [Placement("X", 1, 2, 0, 0, 0)])
    assert validate(project, initial) == [] and score(project, initial)[1] == 2
    fixed = {("W", 1), ("W", 2)}

    def relocate(depth, pinned):
        return relocate_spillover_chains(project, {1: first}, [(spill, 1)], pinned,
                                         max_depth=depth)

    unchanged = ({1: first}, [(spill, 1)])
    assert relocate(1, fixed) == unchanged
    assert relocate(2, fixed | {("B", 1)}) == unchanged
    sheets, remaining = relocate(2, fixed)
    assert (sheets, remaining) == relocate(2, fixed)
    assert not remaining and set(sheets) == {1}
    plan = Plan(0, sheets[1])
    _assert_complete(project, plan)
    assert score(project, plan)[1] == 1
    assert all(lock in plan.placements for lock in locks)
    assert {p.uid: p.x for p in plan.placements if p.uid != "W"} == {"X": 0, "A": x2, "B": x3}


@pytest.mark.parametrize("mode", ["exchange", "collision", "repack", "frontier", "eject",
                                  "alternating", "sequential"])
def test_compress_branches_reduce_waste_and_respect_locked_frontier(mode):
    from nesting.compaction import (collision_eject_compress, frontier_repack_branches,
                                    refine_sheet_branch)
    from nesting.exchange_opt import single_sheet_exchange_compress

    tile = Part("T", "Tile", rectangle(10, 10), qty=3)
    project = Project(width=70, height=10, margin=0, gap=2, parts=[tile])
    lock = Placement("T", 1, 1, 0, 0, 90)
    initial = Plan(0, [lock, Placement("T", 2, 1, 42, 0, 0), Placement("T", 3, 1, 54, 0, 0)])
    _assert_complete(project, initial)

    def factory(sheet):
        return FastBoard(grid(70), grid(10), grid(2), STEP, 0, sheet)

    def options(part, step):
        return [build_mask(part.uid, pose, step) for pose in poses(part)]

    def run(fixed):
        items = [replace(p) for p in initial.placements]
        if mode == "exchange":
            return single_sheet_exchange_compress(project, items, fixed)
        args = project, items, fixed, factory, options
        if mode == "collision":
            return collision_eject_compress(*args)
        if mode == "repack":
            return frontier_repack_branches(*args)
        return refine_sheet_branch(mode, *args)

    result = run({("T", 1)})
    assert result is not None and result == run({("T", 1)})
    assert lock in result
    plan = Plan(0, result)
    _assert_complete(project, plan)
    assert score(project, plan)[2] < score(project, initial)[2]
    assert run({("T", 1), ("T", 3)}) is None


def test_compress_branches_reject_unknown_mode():
    from nesting.compaction import refine_sheet_branch

    with pytest.raises(ValueError, match="unknown-mode"):
        refine_sheet_branch("unknown-mode", Project(), [], set(), None, None)


@pytest.mark.parametrize("gap", [0.0, 2.0])
def test_open_bays_clip_to_hull_gap_and_max_x(gap):
    from shapely import LineString, Point
    from nesting.pocket_opt import extract_open_bays

    board = _board(gap)
    assert extract_open_bays(board) == []
    # The three bars form a U open at the bottom in board coordinates.
    cross = Part("C", "Crossbar", rectangle(40, 6))
    leg = Part("L", "Leg", rectangle(6, 24), qty=2)
    board.commit(cross, 1, _mask(cross), 0, 0)
    for copy, x in enumerate((0, 34), 1):
        board.commit(leg, copy, _mask(leg), grid(x), grid(6 + gap))
    bays = extract_open_bays(board)
    center = Point(grid(20), grid(14))
    bay, = [p for p in bays if p.contains(center)]
    # Rounded buffers flare at the open ends. Measure between the straight legs.
    section = bay.intersection(LineString([(0, grid(14)), (board.w, grid(14))]))
    assert section.bounds[::2] == (grid(6 + gap), grid(34 - gap))
    assert bay.bounds[1] == grid(6 + gap)
    assert all(p.bounds[2] <= grid(40 + gap) for p in bays)
    clipped = extract_open_bays(board, max_x=grid(26))
    assert any(p.contains(center) for p in clipped)
    assert max(p.bounds[2] for p in clipped) == grid(26)
    assert extract_open_bays(board, max_x=0) == []
    assert extract_open_bays(board) == bays


def test_parametric_and_short_side_orders_break_ties_independently_of_input():
    from nesting.tail_opt import sort_instances, sort_parametric

    square = Part("S", "Square", rectangle(10, 10), qty=2)
    bar = Part("B", "Bar", rectangle(4, 22))
    wedge = Part("W", "Wedge", [(0, 0), (12, 0), (0, 8)])
    items = [(square, 2), (bar, 1), (wedge, 1), (square, 1)]
    squares = [(square, 1), (square, 2)]
    for order in (items, items[::-1]):
        for mode in ("short_side", "min_side"):
            assert sort_instances(order, mode) == [*squares, (wedge, 1), (bar, 1)]
        assert sort_instances(order, "aspect_weighted") == [(bar, 1), *squares, (wedge, 1)]
        assert sort_parametric(order, 2, 0) == [(bar, 1), (wedge, 1), *squares]
        assert sort_parametric(order, 1, 0) == [*squares, (wedge, 1), (bar, 1)]
        # The half-filled wedge gets twice its bounding-box weight when b=1.
        assert sort_parametric(order, 1, 1) == [(wedge, 1), *squares, (bar, 1)]
        assert sort_parametric(order, 1, 1, promoted_uids={"B"}) == [
            (bar, 1), (wedge, 1), *squares]


def test_tail_exchange_accepts_only_complete_legal_strict_improvements():
    from nesting.tail_opt import optimize_tail

    project = Project(width=40, height=12, sheets=2, margin=0, gap=2,
                      parts=[Part("T", "Tile", rectangle(10, 10), qty=2)])
    lock = Placement("T", 1, 1, 0, 0, 0)
    spill = Placement("T", 2, 2, 0, 0, 0)
    initial = Plan(0, [lock, spill])
    moved = replace(spill, sheet=1, x=12)
    merged = Plan(0, [lock, moved])
    _assert_complete(project, merged)
    assert score(project, merged) < score(project, initial)

    def run(candidate):
        calls = []

        def exchange(plan, fixed):
            calls.append((plan, fixed))
            return candidate

        result = optimize_tail(project, initial, (lock,), lambda *args: None,
                               lambda *args: None, exchange_tail_fn=exchange)
        assert calls == [(initial, {("T", 1)})]
        return result

    assert run(merged) == merged
    moved_lock = Plan(0, [replace(lock, x=25), moved])
    tied = Plan(0, [lock, replace(spill, x=5)])
    assert validate(project, moved_lock) == validate(project, tied) == []
    assert score(project, moved_lock) < score(project, initial) == score(project, tied)
    for candidate in (moved_lock, tied, Plan(0, [lock]), Plan(0, [lock, moved, moved]),
                      Plan(0, [lock, replace(moved, x=9)]), Plan(0, [lock, None])):
        assert run(candidate) == initial


def test_dense_parallel_matches_serial_and_pool_failure(monkeypatch):
    from nesting import dense

    # A single row keeps geometry cheap. Equal bounding boxes but different net
    # areas give the workers different orders and expose tie-breaking changes.
    project = Project(width=840, height=8, margin=0, gap=1, parts=[
        Part("F", "Frame", rectangle(9, 8), qty=42, angles=(0,),
             holes=[[(2, 2), (5, 2), (5, 4), (2, 4)]]),
        Part("C", "Chamfer", [(0, 0), (9, 0), (9, 6), (7, 8), (0, 8)], qty=42, angles=(0,))])
    futures = []
    failures = []

    class RecordingPool(dense.ProcessPoolExecutor):
        def submit(self, fn, /, *args, **kwargs):
            future = super().submit(fn, *args, **kwargs)
            futures.append(future)
            return future

    def denied_pool(*args, **kwargs):
        failures.append(True)
        raise PermissionError("process creation denied")

    try:
        dense._FORCE_SERIAL = False
        monkeypatch.setattr(dense, "ProcessPoolExecutor", RecordingPool)
        parallel = solve(project)
        assert futures and all(f.done() and f.exception() is None for f in futures)
        assert len(parallel.placements) == project.count == 84
        assert parallel.unplaced == [] and validate(project, parallel) == []

        monkeypatch.setattr(dense, "ProcessPoolExecutor", denied_pool)
        dense._FORCE_SERIAL = True
        serial = solve(project)
        assert not failures
        assert parallel == serial
        dense._FORCE_SERIAL = False
        assert solve(project) == serial
        assert failures == [True]
    finally:
        dense._FORCE_SERIAL = False


def test_fifteen_degree_movable_frame_preserves_cardinal_score():
    frame = Part("F", "Diamond frame", [(0, 16), (16, 0), (32, 16), (16, 32)], qty=2,
                 holes=[[(8, 16), (16, 8), (24, 16), (16, 24)]])
    chip = Part("C", "Chip", rectangle(5, 5), qty=2)
    cardinal = Project(width=96, height=44, margin=2, gap=2, parts=[frame, chip])
    free = replace(cardinal, parts=[replace(p, angles=tuple(range(0, 360, 15)))
                                    for p in cardinal.parts])
    baseline = solve(cardinal)
    result = solve(free)
    _assert_complete(cardinal, baseline)
    _assert_complete(free, result)
    assert result == solve(free)
    assert score(free, result) <= score(cardinal, baseline)


def test_audit_h1_non_cardinal_locked_frame_prematch():
    from nesting.model import rectangle

    frame = Part("F", "Frame", rectangle(40, 10), qty=2, angles=(0, 45),
                 holes=[[(3, 2), (11, 2), (11, 8), (3, 8)]])
    insert = Part("I", "Insert", rectangle(4, 4))
    for gap in (0.0, 1.0):
        project = Project(width=36, height=36, sheets=2, margin=0, gap=gap, parts=[frame, insert])
        lock = Placement("F", 1, 1, 0, 0, 45)
        plan = solve(project, [lock])
        assert plan.unplaced == []
        assert len(plan.placements) == 3
        assert lock in plan.placements
        assert validate(project, plan) == []


def test_audit_m1_float_lock_preserved_across_exchange_and_compaction():
    from nesting.compaction import refine_sheet_branch, strip_shrink_lns
    from nesting.exchange_opt import (
        CountBoard, relocate_spillover_chains, single_sheet_exchange_compress,
    )
    from nesting.model import Plan, rectangle

    a = Part("A", "A", rectangle(5, 5), angles=(0,))
    b = Part("B", "B", rectangle(5, 5), angles=(0,))
    project = Project(width=45, height=10, sheets=2, margin=0, gap=2, parts=[a, b])
    lock = Placement("A", 1, 1, 0.1 + 0.2, 5, 0)
    moving = Placement("B", 1, 1, 30, 5, 0)
    fixed_keys = {("A", 1)}

    board = CountBoard(project, [lock, moving])
    assert lock in board.to_placements(1)

    sheets, remaining = relocate_spillover_chains(
        project, {1: [lock]}, [(b, 1)], fixed_keys, target_sheets=[1])
    assert not remaining and lock in sheets[1]

    compressed = single_sheet_exchange_compress(project, [lock, moving], fixed_keys)
    assert compressed is not None and lock in compressed and validate(project, Plan(0, compressed)) == []

    def factory(sheet):
        return FastBoard(grid(45), grid(10), grid(2), STEP, 0, sheet)

    def options(part, step):
        return [build_mask(part.uid, o, step) for o in poses(part)]

    stripped = strip_shrink_lns(project, [lock, moving], fixed_keys, factory, options, max_rounds=1)
    assert stripped is not None and lock in stripped and validate(project, Plan(0, stripped)) == []

    refined = refine_sheet_branch("frontier", project, [lock, moving], fixed_keys, factory, options)
    assert refined is not None and lock in refined and validate(project, Plan(0, refined)) == []


def test_audit_m2_worker_disables_pool_when_job_bind_fails(monkeypatch, tmp_path):
    import json
    import sys
    from nesting import dense, solver, storage, worker
    from nesting.model import Plan, rectangle

    project = Project(width=20, height=20, margin=0, gap=0, parts=[Part("A", "A", rectangle(5, 5))])
    (tmp_path / "input.json").write_text(
        json.dumps({"project": storage.project_data(project), "fixed": []}), encoding="utf-8")
    seen = []

    def fake_solve(proj, fixed=None, progress=None):
        seen.append(dense._FORCE_SERIAL)
        return Plan(proj.revision, [Placement("A", 1, 1, 0, 0, 0)])

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(worker, "_bind_kill_on_close", lambda: None)
    monkeypatch.setattr(solver, "solve", fake_solve)
    monkeypatch.setattr(dense, "_FORCE_SERIAL", False)
    assert worker.run_job(tmp_path) == 0
    assert seen == [True]
    assert dense._FORCE_SERIAL is False


def test_audit_m3_small_exact_fit_opening_nested():
    from nesting.model import rectangle

    for gap in (0.0, 0.01, 1.0):
        ox, oy = 3.03, 3.03
        hw, hh = 2.01 + 2 * gap, 2.50 + 2 * gap
        hole = [(ox, oy), (ox + hw, oy), (ox + hw, oy + hh), (ox, oy + hh)]
        frame = Part("F", "Frame", rectangle(40, 20), angles=(0,), holes=[hole])
        insert = Part("I", "Insert", rectangle(2.01, 2.50), angles=(0,))
        project = Project(width=40, height=20, sheets=1, margin=0, gap=gap,
                          allow_hole_nesting=True, parts=[frame, insert])
        lock = Placement("F", 1, 1, 0, 0, 0)
        plan = solve(project, [lock])
        assert plan.unplaced == [], gap
        assert lock in plan.placements, gap
        assert validate(project, plan) == [], gap


def test_audit_l1_pockets_invalidates_union_cache():
    from nesting import dense
    from nesting.model import rectangle
    from nesting.pocket_opt import extract_free_pockets

    board = FastBoard(10000, 2000, 0, STEP, 0, 1)
    tile = Part("T", "Tile", rectangle(1, 1), angles=(0,))
    mask = build_mask("T", poses(tile)[0], STEP)
    for idx in range(81):
        col, row = divmod(idx, 3)
        board.commit(tile, idx + 1, mask, col * 200, row * 200)
    cold = [(p.bounds, p.area) for p in dense._pockets(board, max_x=10000)]
    extract_free_pockets(board, max_x=10000)
    assert getattr(board, "_pocket_union", None) is not None
    warm = [(p.bounds, p.area) for p in dense._pockets(board, max_x=10000)]
    assert warm == cold


def test_audit_l2_invalid_strategies_rejected_before_progress():
    from nesting import dense
    from nesting.model import rectangle

    project = Project(width=20, height=20, margin=0, gap=0, parts=[Part("A", "A", rectangle(5, 5))])
    calls = []
    for bad in ((), (99,)):
        try:
            dense.solve_dense(project, (), progress=lambda *args: calls.append(args), strategies=bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError for strategies={bad!r}")
    assert calls == []


@pytest.mark.parametrize("angle", [0, 15, 45])
@pytest.mark.parametrize("part", [
    Part("V", "Convex", [(0, 0), (19, 0), (16, 13), (3, 16)]),
    *_parts(),
    # Both sides of this slit toggle the same raster cell.
    Part("S", "Slit", rectangle(18, 14),
         holes=[[(3, 6.05), (15, 6.05), (15, 6.15), (3, 6.15)]]),
], ids=["convex", "concave", "L", "holed", "slit"])
def test_scanline_xor_matches_geos(part, angle):
    import numpy as np
    from shapely import Polygon, intersects_xy
    from nesting.bitmap_board import _raster_stamp

    pose, = poses(replace(part, angles=(angle,)))
    mask = build_mask(part.uid, pose, 25, allow_holes=True)
    shape = Polygon(mask.xy, list(mask.hole_xys))
    # Include vertices, boundary samples, and exterior cells. Stay above the
    # small-stamp cutoff even on the unrotated shapes.
    xx = np.arange(-100., mask.w + 100, 25)
    yy = np.arange(-100., mask.h + 100, 25)
    assert len(xx) * len(yy) >= 1536
    for poly in (shape, shape.buffer(73, quad_segs=3)):
        expected = intersects_xy(poly, xx[:, None], yy[None, :])
        np.testing.assert_array_equal(_raster_stamp(poly, xx, yy), expected)


def test_repeat_freeze_reuses_only_matching_local_stamp(monkeypatch):
    from unittest.mock import Mock
    from nesting import bitmap_board, dense

    frame = _frame("F", 24, 16)
    tile = Part("T", "Tile", rectangle(6, 6), qty=2)
    project = _hole_project(80, frame, tile)
    search = dense._Search(project)
    lock = Placement("F", 1, 1, 4, 4, 0)
    mask = search.mask(STEP, "F", 0)
    raster = Mock(wraps=bitmap_board._raster_stamp)
    monkeypatch.setattr(bitmap_board, "_raster_stamp", raster)
    first = search.board(1, STEP)
    search.freeze(first, lock)
    stamp = mask._last_stamp
    live = search.board(1, STEP)
    search.freeze(live, Placement("T", 1, 1, 40, 4, 0))
    before = live.pixels
    clone = live.clone()
    probe = _mask(tile)
    old = clone.anchors(probe)
    for board in (live, clone):
        search.freeze(board, lock)
        assert board.pixels == before | first.pixels
        assert board.anchors(probe) != old
        assert board.entries[-1] is lock and board.version == 2
    assert raster.call_count == 2 and mask._last_stamp is stamp
    search.freeze(clone, Placement("T", 2, 1, 55, 4, 0))
    assert clone.pixels != live.pixels == before | first.pixels

    # Reuse the same mask on different boards; compare with cold masks.
    for gap, pad, height, x in [(2, .32, 72, 0), (0, .32, 72, 0),
                                (0, .32, 84, 0), (0, .32, 84, 12)]:
        hot, cold = [FastBoard(grid(72), grid(height), grid(gap), STEP, 0, 1,
                               pad_factor=pad, allow_holes=True) for _ in range(2)]
        hot.commit(frame, 1, mask, grid(x), grid(48))
        cold.commit(frame, 1, replace(mask), grid(x), grid(48))
        assert hot.pixels == cold.pixels and mask._last_stamp is not stamp
        stamp = mask._last_stamp


@pytest.mark.parametrize("left", [0, 9])
def test_shifted_anchors_and_pruned_footprint_match_full_board(left, monkeypatch):
    from unittest.mock import Mock

    board = FastBoard(grid(45), grid(50), 0, STEP, 0, 1, footprint_halo_mm=3)
    if left:
        wall = Part("W", "Wall", rectangle(left, 50))
        board.commit(wall, 1, _mask(wall), 0, 0)
    for y, width, height in [(0, 4, 14), (43, 10, 7)]:
        block = Part(str(y), "Block", rectangle(width, height))
        board.commit(block, 1, _mask(block), grid(left), grid(y))
    part = Part("T", "Tile", rectangle(5, 14))
    narrow, wide = [build_mask("T", pose, STEP) for pose in poses(part)]
    anchors = list(board._spaced_anchors(narrow, 12, 128, 16))
    assert anchors == ([(left, r) for r in range(14, 30, 3)]
                       + [(left + 4, r) for r in range(0, 10, 3)]
                       + [(left + 10, 32), (left + 10, 35)])

    # Unpruned oracle: shift and clip every footprint to the whole board.
    candidates = []
    for mask in (narrow, wide):
        for col, row in board._spaced_anchors(mask, 12, 128, 16):
            x, y = col * STEP, row * STEP
            added = (board._footprint(mask, x, y) & ~board._fp_pixels).bit_count()
            key = max(board.x_end, x + mask.w), added, x, y, mask.angle
            candidates.append((key, (mask, x, y)))
    _, winner = min(candidates)
    assert winner == (narrow, grid(left), grid(29))
    expected = board._refine_winner(winner, True)
    stamp = Mock(wraps=board._footprint_stamp)
    monkeypatch.setattr(board, "_footprint_stamp", stamp)
    hit = board.find_halo_footprint([narrow, wide], top_k=12)
    assert hit == expected
    assert stamp.call_count == 10  # neither the last column nor the wider pose
    assert board.find_halo_footprint([wide, narrow], top_k=12) == hit
    assert board.legal(*hit, board.records)


def test_scored_contact_bound_includes_hole_perimeter(monkeypatch):
    from unittest.mock import Mock

    board = FastBoard(grid(60), grid(20), grid(1), STEP, 0, 1,
                      allow_holes=True, halo_radius=4)
    chip = Part("C", "Chip", rectangle(10, 10))
    wall = Part("B", "Bar", rectangle(4, 20))
    board.commit(chip, 1, _mask(chip), grid(5), grid(5))
    board.commit(wall, 1, _mask(wall), grid(21), 0)
    strip = _mask(Part("S", "Strip", rectangle(3, 20)))
    frame = build_mask("F", poses(_frame("F", 20, 12))[0], STEP, allow_holes=True)
    wide = _mask(Part("W", "Wide", rectangle(33, 2)))
    # Full contact: the frame beats the strip only with its 48 mm inner
    # perimeter. The far-right pose cannot win even with full contact.
    profile = dict(PROFILE_HOLED, W=.45, C=.12, S=0, I=0, D=0, F=0)
    contact = Mock(wraps=board._polygon_contact)
    monkeypatch.setattr(board, "_polygon_contact", contact)
    options = [strip, frame, wide]
    hit = board.find_scored(options, profile)
    assert hit == (frame, 0, 0)
    assert [call.args[0].uid for call in contact.call_args_list] == ["S", "F"]
    assert board.find_scored(options[::-1], profile) == hit
    assert board.legal(*hit, board.records)


def test_prematch_reuses_poses_but_separates_steps_and_clearances(monkeypatch):
    from unittest.mock import Mock
    from nesting import hole_packer

    frames = [_frame("A", 150, 20), _frame("B", 60, 20)]
    guest = Part("G", "Guest", rectangle(16, 16), qty=2)
    hosts = [Placement("A", 1, 1, 0, 0, 0), Placement("B", 1, 1, 170, 0, 0)]
    orient = Mock(wraps=hole_packer.poses)
    build = Mock(wraps=hole_packer.build_mask)
    monkeypatch.setattr(hole_packer, "poses", orient)
    monkeypatch.setattr(hole_packer, "build_mask", build)
    for gap in (1, 2.01, 2):
        project = Project(width=250, height=200, margin=0, gap=gap, parts=[*frames, guest])
        orient.reset_mock()
        build.reset_mock()
        assemblies, consumed = prematch_holes(project)
        if gap > 2:
            assert not assemblies and not consumed
            continue
        assert consumed == {("G", 1), ("G", 2)}
        assert sum(c.args[0].uid == "G" for c in orient.call_args_list) == 1
        masks = [c.args for c in build.call_args_list if c.args[0] == "G"]
        assert [args[2] for args in masks] == [50, 25]
        assert masks[0][1] is masks[1][1]
        _assert_complete(project, Plan(0, expand_prematched(project, hosts, assemblies)))


@pytest.mark.parametrize("gap", [0, 2])
def test_coarse_counts_collision_oracle_and_rollback_identity(gap):
    import numpy as np
    from shapely import box, intersects_xy
    from nesting.exchange_opt import CountBoard

    tile = Part("T", "Tile", rectangle(10, 10), qty=3)
    project = Project(width=604.7, height=19.3, margin=1, gap=gap, parts=[tile])
    lock = Placement("T", 1, 1, 1.1 + .2, 1, 0)
    other = Placement("T", 2, 1, 593.7, 1, 90)
    board = CountBoard(project, [lock, other], step_mm=.8)
    mask = board.mask(tile, 0)
    k = board._factor
    assert k == 3
    xx, yy = [(np.arange(k // 2, n, k) + .5) * board.step for n in board._fine_shape]

    def check_counts():
        expected = np.zeros((len(xx), len(yy)), dtype=int)
        for entry in board.items.values():
            obstacle = entry.geom.buffer(board.gap, quad_segs=4) if gap else entry.geom
            expected += intersects_xy(obstacle, xx[:, None], yy[None, :])
        np.testing.assert_array_equal(board.counts, expected)
        return board.counts.tobytes(), board._anchors(mask, board.W)

    before = check_counts()
    first = board.items["T", 1]
    for dx in (0, 999, 1000, 1000 + board.gap - 1, 1000 + board.gap, 1001 + board.gap):
        x, y = first.x + dx, first.y
        probe = box(x, y, x + mask.w, y + mask.h)
        hits = sorted(key for key, e in board.items.items()
                      if probe.intersection(e.geom).area or probe.distance(e.geom) < board.gap)
        assert board.colliding_donors(tile, 0, x, y, set()) == hits
        assert board.legal(mask, x, y) == (not hits)
        assert board.colliding_donors(tile, 0, x, y, {("T", 1)}) == (None if hits else [])

    trial = board.entry(tile, 3, 0, first.x + 500, first.y)
    board.place(trial)
    assert check_counts() != before and board.counts.max() == 2
    removed = board.remove(("T", 1))
    check_counts()
    assert board.remove(("T", 3)) is trial
    board.place(removed)
    assert check_counts() == before
    restored, untouched = board.to_placements(1)
    assert restored is lock and untouched is other


def _loose_nested_sheet():
    bar = Part("B", "Bar", rectangle(8, 24), angles=(0,))
    frame = _frame("F", 24, 16)
    chip = Part("C", "Chip", rectangle(6, 6))
    project = Project(width=85, height=28, margin=2, gap=2, parts=[bar, frame, chip])
    items = [Placement("B", 1, 1, 2, 2, 0), Placement("F", 1, 1, 32, 2, 0),
             Placement("C", 1, 1, 41, 11, 0)]
    return project, items


@pytest.mark.parametrize("gap", [0, 2.01])
def test_strip_press_preserves_exact_gap_locks_and_full_height(gap):
    from nesting.lp_compaction import press_right_edge

    p = Project(120, 45, 3, 3, gap, [Part("t", "tile", rectangle(10, 39), 4)])
    rows = [Placement("t", i, 3, x, 3, 0) for i, x in
            enumerate((3, 13 + gap, 70, 80 + gap), 1)]
    fixed = {("t", 1), ("t", 2)}
    before = [replace(q) for q in rows]
    result = press_right_edge(p, rows, fixed)
    assert rows == before and result[:2] == before[:2]
    assert result == press_right_edge(p, rows, fixed)
    assert max(q.x for q in result) < max(q.x for q in rows)
    assert not validate(p, Plan(0, result))
    assert min_distance(p, Plan(0, result), 3) == pytest.approx(gap)


def test_strip_press_keeps_frame_and_hole_child_valid(monkeypatch):
    from nesting import lp_compaction

    p, rows = _loose_nested_sheet()
    fixed = {("B", 1)}
    result = lp_compaction.press_right_edge(p, rows, fixed)
    assert result[0] == rows[0] and result[1].x < rows[1].x
    assert not validate(p, Plan(0, result))
    _assert_inside(Plan(0, result), *p.parts[1:])
    monkeypatch.setattr(lp_compaction, "highspy", None)
    assert lp_compaction.press_right_edge(p, rows, fixed) is rows


def test_remnant_only_changes_last_used_sheet_and_never_moves_lock():
    from nesting import dense
    from nesting.remnant import finish_remnant

    part = Part("K", "angle", [(0, 0), (14, 0), (14, 6), (8, 6), (8, 12), (0, 12)],
                17, angles=(0, 180))
    p = Project(310, 18, 5, 3, 2, [part], revision=8)
    lock = Placement("K", 2, 4, 3, 3, 0)
    rows = [Placement("K", 1, 1, 3, 3, 0), lock]
    rows.extend(Placement("K", i, 4, 18 * (i - 2) + 3, 3, 0) for i in range(3, 18))
    original = Plan(p.revision, rows)
    assert not validate(p, original)
    out = finish_remnant(p, original, (lock,), dense._Jobs(None).run, dense._eval_remnant_worker)
    assert out.placements[0] == rows[0] and lock in out.placements
    assert {r.sheet for r in out.placements} == {1, 4}
    assert not out.unplaced and not validate(p, out)
    assert max(r.x for r in out.placements) < max(r.x for r in rows)
    assert score(p, out) <= score(p, original)


def _sparse_order():
    tile = Part("T", "Tile", rectangle(10, 10), qty=6, angles=(0, 180))
    p = Project(110, 100, 7, 2, 2, [tile], revision=8)
    prior = Placement("T", 1, 1, 2, 2, 0)
    first = [Placement("T", 2, 3, 2, 2, 180), Placement("T", 3, 3, 14, 2, 0),
             Placement("T", 4, 3, 82, 2, 0)]
    tail = [Placement("T", 5, 5, 2, 2, 0), Placement("T", 6, 5, 32, 2, 0)]
    return p, Plan(p.revision, [prior] + first + tail), first, tail


def test_rebalance_requires_strict_gain_full_identity_and_both_strips():
    from nesting.rebalance import _select
    from nesting.remnant import _room

    p, old, a, b = _sparse_order()
    fixed = [a[0], b[0]]
    moved = replace(a[2], sheet=5, x=14)
    good = a[:2] + [moved] + b
    overlaps = good[:2] + [replace(moved, x=2)] + b
    short_gap = good[:2] + [replace(moved, x=13.99)] + b
    narrower = good[:-1] + [replace(b[1], x=33)]
    less_area = good[:-1] + [replace(b[1], y=4)]
    area, width = _room(p, p.by_id(), b)
    assert _room(p, p.by_id(), narrower[2:]) == (area, width - 100)
    assert _room(p, p.by_id(), less_area[2:])[0] < area
    assert _room(p, p.by_id(), less_area[2:])[1] == width
    bad = [None, a + b, overlaps, short_gap, narrower, less_area, good[:-1],
           good[:-1] + [b[0]], [replace(a[0], angle=0)] + good[1:],
           good[:2] + [replace(moved, sheet=4)] + b,
           good[:2] + [replace(moved, angle=90)] + b]
    assert _select(p, old, a, b, fixed, bad) is old
    out = _select(p, old, a, b, fixed, bad + [good])
    assert out == Plan(8, [old.placements[0]] + good)
    assert score(p, out) < score(p, old) and not validate(p, out)


def test_rebalance_sparse_sheets_transfers_unlocked_copy_only():
    from nesting import dense
    from nesting.rebalance import rebalance
    from nesting.remnant import _room

    p, old, a, b = _sparse_order()
    # A single row has one open slot between the two locked tail tiles.
    p.height = 14
    before = [replace(r) for r in old.placements]
    fixed = [old.placements[0], a[0], a[1], b[0], b[1]]
    profiles = dense._SHEET_PROFILES[3], dense._SHEET_PROFILES[0]
    result = rebalance(p, old, fixed, dense._Jobs(None).run, dense._Search, *profiles)
    assert not validate(p, result) and score(p, result) < score(p, old)
    assert {v.sheet for v in result.placements} == {1, 3, 5}
    assert result.placements[0] == before[0] and all(v in result.placements for v in fixed)
    assert any(v.copy == 4 and v.sheet == 5 for v in result.placements)
    end = [v for v in result.placements if v.sheet == 5]
    assert all(x >= y for x, y in zip(_room(p, p.by_id(), end), _room(p, p.by_id(), b)))
    assert old.placements == before


def test_reverse_fill_returns_oversize_to_wide_sheet_and_respects_tail_lock():
    from nesting import dense
    from nesting.rebalance import _candidate

    p, old, a, b = _sparse_order()
    p.parts[0].qty = 5
    p.parts.append(Part("W", "wide", rectangle(70, 10), angles=(0,)))
    a[2] = Placement("W", 1, 3, 26, 2, 0)
    b[1] = replace(b[1], copy=4)
    fixed = [a[0], b[1]]
    args = (dense._Search, p, a, b, fixed, grid(42), dense._SHEET_PROFILES[:2], 0)
    assert _candidate(*args, 15) is None  # would clip the frozen tile
    rows = _candidate(*args, 0)
    assert rows and all(v in rows for v in fixed)
    assert any(v.uid == "W" and v.sheet == 3 for v in rows)
    assert not validate(p, Plan(p.revision, [old.placements[0]] + rows))


def test_rebalance_skips_partial_single_and_pinned_orders():
    from nesting.model import Missing
    from nesting.rebalance import rebalance

    p, old, a, b = _sparse_order()
    partial = Plan(p.revision, old.placements[:-1], [Missing("T", 6, "test")])
    for plan, fixed in ((partial, ()), (Plan(p.revision, a), ()), (old, a + b)):
        assert rebalance(p, plan, fixed, None, None, None, None) is plan


def test_press_box_preserves_hole_containment_and_works_without_highs(monkeypatch):
    from nesting import lp_compaction
    from nesting.remnant import sheet_bounds

    p, rows = _loose_nested_sheet()
    fixed = {("B", 1)}
    out = lp_compaction.press_box(p, rows, fixed)
    assert out[0] == rows[0] and score(p, Plan(0, out)) < score(p, Plan(0, rows))
    assert not validate(p, Plan(0, out))
    _assert_inside(Plan(0, out), *p.parts[1:])
    before = sheet_bounds(p.by_id(), rows)
    after = sheet_bounds(p.by_id(), out)
    assert all(x >= y for x, y in zip(after[:2], before[:2]))
    assert all(x <= y for x, y in zip(after[2:], before[2:]))
    monkeypatch.setattr(lp_compaction, "highspy", None)
    assert lp_compaction.press_box(p, rows, fixed) is rows


def test_remnant_rejects_better_looking_invalid_or_incomplete_candidates():
    from nesting.remnant import finish_remnant

    p = Project(210, 20, 2, 2, 2, [Part("r", "plate", rectangle(9, 16), 13, (0, 180))])
    first = Placement("r", 1, 1, 2, 2, 0)
    rows = [Placement("r", i+2, 2, 2 + 15*i, 2, 0) for i in range(12)]
    plan = Plan(0, [first] + rows)
    assert not validate(p, plan)
    tight = [replace(row, x=2 + 11*i) for i, row in enumerate(rows)]
    invalid = [
        tight[:-1], tight[1:] + [tight[1]],
        [replace(tight[0], angle=180)] + tight[1:],  # footprint same, lock changed
        tight[:-1] + [replace(tight[-1], x=tight[-1].x - .01)],  # gap 1.99
        tight[:-1] + [replace(tight[-1], sheet=1)],
    ]
    def attempt(candidates):
        return finish_remnant(p, plan, (rows[0],), lambda fn, jobs: candidates, None)

    assert attempt(invalid) is plan
    accepted = attempt(invalid + [tight])
    assert accepted.placements == [first] + tight and not validate(p, accepted)


def test_remnant_preserves_existing_larger_cross_strip_and_ignores_partial_plans():
    from nesting.model import Missing
    from nesting.remnant import finish_remnant

    p = Project(200, 100, 3, 2, 2, [Part("r", "plate", rectangle(10, 10), 13)])
    first = Placement("r", 1, 1, 2, 2, 0)
    rows = [Placement("r", i+2, 3, 2 + 15*i, 2, 0) for i in range(12)]
    plan = Plan(0, [first] + rows)
    tight = [replace(row, x=2+12*i) for i, row in enumerate(rows)]
    # The top strip is larger, and has not grown. Do not claim a benefit.
    assert finish_remnant(p, plan, (), lambda fn, jobs: [tight], None) is plan
    partial = Plan(0, plan.placements[:-1], [Missing("r", 13, "not placed")])
    assert finish_remnant(p, partial, (), None, None) is partial
    assert finish_remnant(p, plan, rows, None, None) is plan


def test_remnant_uses_rotated_bounds_and_subtracts_one_gap():
    from nesting.remnant import _room

    p = Project(100, 50, 2, 3, 2.01, [Part("t", "tab", rectangle(44, 13.25))])
    row = Placement("t", 1, 2, 3, 3, 90)
    assert _room(p, p.by_id(), [row]) == (7874 * 4400, 7874)


@pytest.mark.parametrize("method", ["shake", "lp"])
def test_moving_frame_keeps_nested_child_and_margin_lock(method):
    from nesting.compaction import shake_sheet
    from nesting.lp_compaction import lp_compact_sheet

    project, items = _loose_nested_sheet()
    before = Plan(0, [replace(p) for p in items])
    _assert_complete(project, before)
    compact = shake_sheet if method == "shake" else lp_compact_sheet
    result = compact(project, items, {("B", 1)})
    assert result is not None and result == compact(project, items, {("B", 1)})
    assert items == before.placements and result[0] is items[0]
    assert result[1].x < items[1].x and result[2].x < items[2].x
    plan = Plan(0, result)
    _assert_complete(project, plan)
    _assert_inside(plan, *project.parts[1:])
    assert min_distance(project, plan, 1) >= project.gap
    assert score(project, plan)[2] < score(project, before)[2]


@pytest.mark.parametrize("gap", [0, 2])
def test_lp_compact_duals_touching_and_exact_locks(gap):
    import math
    import pickle
    from nesting.lp_compaction import lp_compact_sheet

    tile = Part("T", "Tile", rectangle(10, 10), qty=4)
    project = Project(width=70, height=14, margin=2, gap=gap, parts=[tile])
    items = [Placement("T", 1, 1, 2, 2, 90), Placement("T", 2, 1, 12 + gap, 2, 0),
             Placement("T", 3, 1, 40, 2, 0), Placement("T", 4, 1, 50 + gap, 2, 0)]
    initial = Plan(0, [replace(p) for p in items])
    assert min_distance(project, initial, 1) == gap
    fixed = {("T", 1), ("T", 2)}
    result, duals = lp_compact_sheet(project, items, fixed, return_duals=True)
    assert result is not None
    assert result[0] is items[0] and result[1] is items[1]
    assert items == initial.placements
    assert set(duals) == {("T", n) for n in range(1, 5)}
    assert all(math.isfinite(v) and v >= 0 for v in duals.values())
    assert any(duals.values())
    repeat = lp_compact_sheet(project, items, fixed, return_duals=True)
    assert pickle.dumps(repeat) == pickle.dumps((result, duals))
    assert lp_compact_sheet(project, items, fixed) == result
    plan = Plan(0, result)
    _assert_complete(project, plan)
    assert min_distance(project, plan, 1) == gap
    assert score(project, plan)[2] < score(project, initial)[2]


def test_dense_and_lp_without_highspy(monkeypatch):
    from nesting import dense, lp_compaction

    project, items = _loose_nested_sheet()
    monkeypatch.setattr(lp_compaction, "highspy", None)
    args = project, items, {("B", 1)}
    assert lp_compaction.lp_compact_sheet(*args) is None
    assert lp_compaction.lp_compact_sheet(*args, return_duals=True) == (None, {})

    def unexpected_lp(*args, **kwargs):
        pytest.fail("solve_dense scheduled an LP without HiGHS")

    monkeypatch.setattr(dense, "_eval_lp_worker", unexpected_lp)
    plan = dense.solve_dense(project, items[:1])
    assert plan == dense.solve_dense(project, items[:1])
    assert items[0] in plan.placements
    _assert_complete(project, plan)


def _ruin_fixture():
    project, _ = _loose_nested_sheet()
    project.width = 340
    project.parts[0].qty = 24
    items = [Placement("F", 1, 1, 5, 2, 0), Placement("C", 1, 1, 14, 11, 0)]
    items.extend(Placement("B", n + 1, 1, 45 + 12 * n, 2, 0) for n in range(24))
    return project, items


@pytest.mark.parametrize("branch", range(4))
def test_lp_ruin_recreates_cluster_without_pulling_locked_child(branch, monkeypatch):
    from nesting import dense, lp_compaction

    project, items = _ruin_fixture()
    fixed = {("C", 1)}
    search = dense._Search(project, items)
    baseline = lp_compaction.lp_compact_sheet(project, items, fixed)
    assert baseline is not None
    reinsert = lp_compaction._reinsert
    orders = []

    def checked_reinsert(board, order, *args):
        # The frame itself is movable, but cannot be torn off its locked child.
        assert any(p is items[1] for p in board.entries)
        assert any(p.uid == "F" for p in board.entries)
        assert order and all(part.uid == "B" for part, _ in order)
        orders.append([copy for _, copy in order])
        return reinsert(board, order, *args)

    monkeypatch.setattr(lp_compaction, "_reinsert", checked_reinsert)
    args = project, items, fixed, search.board, search.bulk
    result = lp_compaction.lp_ruin_recreate_sheet(*args, branch=branch)
    assert result is not None and orders
    assert result == lp_compaction.lp_ruin_recreate_sheet(*args, branch=branch)
    assert orders[:2] == orders[2:]
    assert any(p is items[1] for p in result)
    plan = Plan(0, result)
    _assert_complete(project, plan)
    _assert_inside(plan, *project.parts[1:])
    # Returning the initial LP without a successful reinsert is not enough.
    assert score(project, plan) < score(project, Plan(0, baseline))


def test_lp_ruin_rejects_unknown_branch():
    from nesting import dense, lp_compaction

    project, items = _ruin_fixture()
    search = dense._Search(project, items)
    with pytest.raises(ValueError, match="99"):
        lp_compaction.lp_ruin_recreate_sheet(project, items, {("C", 1)},
                                             search.board, search.bulk, branch=99)


def test_worker_geometry_lru_promotes_hits_and_isolates_project_fields(monkeypatch):
    from collections import OrderedDict
    from nesting import dense

    cache = OrderedDict()
    monkeypatch.setattr(dense, "_WORKER_CACHE", cache)
    frame = _frame("F", 24, 16)
    project = _hole_project(80, frame)
    original = dense._worker_geometry(project)
    variants = [
        replace(project, width=81), replace(project, height=81),
        replace(project, margin=3), replace(project, gap=1),
        replace(project, allow_hole_nesting=False),
        replace(project, parts=[replace(frame, points=rectangle(25, 24))]),
        replace(project, parts=[_frame("F", 24, 14)]),
        replace(project, parts=[replace(frame, angles=(90,))]),
    ]
    previous = None
    for variant in variants:
        assert dense._worker_geometry(project) is original
        current = dense._worker_geometry(variant)
        assert len(cache) == 2
        assert next(iter(cache.values())) is original  # previous variant was evicted
        assert current is not previous
        assert all(a is not b for a, b in zip(original, current))
        previous = current
    # Mutating list-valued input must not mutate a key already in the LRU.
    frame.holes[0][0] = (5, 5)
    assert dense._worker_geometry(project) is not original


def test_worker_fixed_angles_and_live_masks_are_search_local(monkeypatch):
    from collections import OrderedDict
    from nesting import dense

    monkeypatch.setattr(dense, "_WORKER_CACHE", OrderedDict())
    frame = _frame("F", 24, 16)
    project = _hole_project(80, frame)
    searches = []
    for x, angle in [(4, 180), (30, 90)]:
        lock = Placement("F", 1, 1, x, 4, angle)
        search = dense._Search(project, [lock])
        options = search.bulk(frame, STEP)
        assert [m.angle for m in options] == [0, angle]
        board = search.board(1, STEP)
        assert search.freeze(board, lock, check=True)
        assert board.entries == [lock]
        searches.append(search)
    fresh = dense._Search(project)
    assert [m.angle for m in fresh.bulk(frame, STEP)] == [0]
    for angle, search in zip((180, 90), searches):
        hot = search.mask(STEP, "F", angle)
        cold = fresh.mask(STEP, "F", angle)
        assert hot._last_stamp is not None and cold._last_stamp is None
        assert hot is not cold and hot._hcache is not cold._hcache
    assert [m.angle for m in searches[0].bulk(frame, STEP)] == [0, 180]


def test_post_lp_squeeze_backfills_exchanges_and_recompacts(monkeypatch):
    from unittest.mock import Mock
    from nesting import dense

    # Compacting the first sheet opens a slot under the locked bar. Only
    # the tile fits there, leaving a full-height wall for quick exchange.
    project = Project(width=37, height=14, sheets=2, gap=2, margin=1, parts=[
        Part("B", "Bar", rectangle(26, 5), angles=(0,)),
        Part("T", "Tile", rectangle(10, 5), qty=2, angles=(0,)),
        Part("W", "Wall", rectangle(10, 12), angles=(0,))])
    lock = Placement("B", 1, 1, 1, 8, 0)
    initial = Plan(0, [lock, Placement("T", 1, 1, 26, 1, 0),
                       Placement("T", 2, 2, 1, 1, 0), Placement("W", 1, 2, 23, 1, 0)])
    _assert_complete(project, initial)
    tail = dense._TailSearch(dense._Search(project, [lock]), dense._Jobs(None))
    log = Mock()
    for name in ("lp_sheets", "backfill", "exchange"):
        spy = Mock(wraps=getattr(tail, name))
        log.attach_mock(spy, name)
        monkeypatch.setattr(tail, name, spy)
    result = tail.lp_finish(initial, {("B", 1)})
    assert [name for name, _, _ in log.method_calls] == [
        "lp_sheets", "backfill", "exchange", "lp_sheets"]
    assert log.exchange.call_args.kwargs["quick"]
    assert log.lp_sheets.call_args.args[2] == [1, 2]
    assert result == tail.lp_finish(initial, {("B", 1)})
    assert lock in result.placements and validate(project, result) == []
    assert score(project, result) < score(project, initial)
    assert {p.uid for p in result.placements if p.sheet == 2} == {"W"}
    assert min_distance(project, result, 1) >= project.gap


def test_dense_free_angles_runs_lp_after_polish(monkeypatch):
    from nesting import dense, lp_compaction

    project = Project(width=55, height=30, margin=2, gap=1, parts=[
        Part("T", "Tile", rectangle(12, 6), qty=4, angles=(0, 15, 45, 90))])
    lock = Placement("T", 1, 1, 2, 2, 45)
    events = []
    polish, compact = dense.free_angle_polish, lp_compaction.lp_compact_sheet

    def trace_polish(*args, **kwargs):
        result = polish(*args, **kwargs)
        events.append("polish")
        return result

    def trace_lp(proj, rows, fixed):
        assert lock in rows and ("T", 1) in fixed
        events.append("full" if 15 in proj.parts[0].angles else "backbone")
        return compact(proj, rows, fixed)

    monkeypatch.setattr(dense, "free_angle_polish", trace_polish)
    monkeypatch.setattr(lp_compaction, "lp_compact_sheet", trace_lp)
    result = dense.solve_dense(project, [lock])
    assert events == ["backbone", "polish", "full"]
    assert result == dense.solve_dense(project, [lock])
    assert lock in result.placements
    _assert_complete(project, result)


def test_dense_active_lp_serial_equals_process_pool(monkeypatch):
    from unittest.mock import patch
    from nesting import dense, lp_compaction

    project = Project(width=485, height=7, margin=1, gap=1, parts=[
        Part("T", "Tile", rectangle(5, 5), qty=80, angles=(0,))])
    lock = Placement("T", 1, 1, 1, 1, 0)
    assert lp_compaction.highspy is not None
    monkeypatch.setattr(dense, "_FORCE_SERIAL", True)
    compact = lp_compaction.lp_compact_sheet
    with patch.object(lp_compaction, "lp_compact_sheet", wraps=compact) as lp:
        serial = dense.solve_dense(project, [lock])
        assert lp.called
    _assert_complete(project, serial)
    assert lock in serial.placements

    futures = []

    class RecordingPool(dense.ProcessPoolExecutor):
        def submit(self, fn, /, *args, **kwargs):
            future = super().submit(fn, *args, **kwargs)
            if fn is dense._eval_lp_worker:
                futures.append(future)
            return future

    monkeypatch.setattr(dense, "ProcessPoolExecutor", RecordingPool)
    monkeypatch.setattr(dense, "_FORCE_SERIAL", False)
    parallel = dense.solve_dense(project, [lock])
    assert futures and all(f.done() and f.exception() is None for f in futures)
    assert parallel == serial


def test_audit_v6_m1_large_candidate_does_not_poison_hole_bitmap():
    frame = Part("F", "Frame", rectangle(1000, 5), angles=(0,),
                 holes=[[(1, 1), (4, 1), (4, 4), (1, 4)]])
    insert = Part("I", "Insert", rectangle(1.25, 1.25), angles=(0,))
    big = Part("B", "Big", rectangle(1.2, 1.2), angles=(0,))
    tiny = Part("S", "Tiny", rectangle(0.2, 0.2), angles=(0,))
    project = Project(width=1000, height=5, margin=0, gap=0.5,
                      allow_hole_nesting=True, parts=[frame, insert, big, tiny])
    locks = [Placement("F", 1, 1, 0, 0, 0), Placement("I", 1, 1, 1.5, 2.25, 0)]
    plan = solve(project, fixed=locks)
    assert validate(project, plan) == []
    placed = {p.uid for p in plan.placements}
    assert {"F", "I", "S"} <= placed
    assert min_distance(project, plan, 1) >= project.gap


@pytest.mark.parametrize("angles", [(45,), (0, 45)])
def test_audit_v6_m2_rotated_thin_guest_fits_narrow_hole(angles):
    frame = Part("F", "Frame", rectangle(40, 20), angles=(0,),
                 holes=[[(3.03, 3.03), (7.27, 3.03), (7.27, 3.74), (3.03, 3.74)]])
    guest = Part("G", "Guest", [(0, 3), (3, 0), (3.5, 0.5), (0.5, 3.5)], angles=angles)
    project = Project(width=40, height=20, margin=0, gap=0,
                      allow_hole_nesting=True, parts=[frame, guest])
    lock = Placement("F", 1, 1, 0, 0, 0)
    plan = solve(project, fixed=[lock])
    assert validate(project, plan) == []
    assert not plan.unplaced
    assert {p.uid for p in plan.placements} == {"F", "G"}


@pytest.mark.parametrize("gap", [0, 0.05])
def test_audit_v6_m3_lp_escaped_child_bisection_stays_inward(gap):
    from nesting import lp_compaction

    frame = Part("F", "Frame", rectangle(6, 6), angles=(0,),
                 holes=[[(3, 3), (4.4, 3), (4.4, 4.4), (3, 4.4)]])
    guest = Part("G", "Guest", rectangle(0.2, 0.2), angles=(0,))
    free = Part("P", "Part", rectangle(1, 1), angles=(0,))
    project = Project(width=100, height=20, margin=0, gap=gap,
                      allow_hole_nesting=True, parts=[frame, guest, free])
    items = [Placement("F", 1, 1, 0, 0, 0), Placement("G", 1, 1, 3.6, 3.6, 0),
             Placement("P", 1, 1, 80, 6, 0)]
    result = lp_compaction.lp_compact_sheet(project, items, {("F", 1)})
    assert result is not None
    plan = Plan(project.revision, result)
    assert validate(project, plan) == []
    by_uid = {p.uid: p for p in result}
    assert by_uid["P"].x < 50
    assert 3 <= by_uid["G"].x <= 4.2 and 3 <= by_uid["G"].y <= 4.2


@pytest.mark.parametrize("gap", [0, 0.01, 1, 2])
def test_audit_v6_m4_exact_fit_locked_child_does_not_stall_lp(gap):
    from nesting import lp_compaction

    side = round(16 - 2 * gap, 2)
    frame = Part("F", "Frame", rectangle(20, 20), angles=(0,),
                 holes=[[(2, 2), (18, 2), (18, 18), (2, 18)]])
    child = Part("C", "Child", rectangle(side, side), angles=(0,))
    block = Part("B", "Block", rectangle(5, 5), angles=(0,))
    project = Project(width=100, height=20, margin=0, gap=gap,
                      allow_hole_nesting=True, parts=[frame, child, block])
    items = [Placement("F", 1, 1, 0, 0, 0),
             Placement("C", 1, 1, round(2 + gap, 2), round(2 + gap, 2), 0),
             Placement("B", 1, 1, 50, 0, 0)]
    result = lp_compaction.lp_compact_sheet(project, items, {("C", 1)})
    assert result is not None and result[1] is items[1]
    assert validate(project, Plan(project.revision, result)) == []
    block_pl = next(p for p in result if p.uid == "B")
    assert block_pl.x == pytest.approx(20 + gap)


def test_audit_v6_l1_l4_margin_lock_bounds_and_min_distance_rounding():
    import numpy as np
    from nesting import lp_compaction

    locked_part = Part("L", "Locked", rectangle(1, 1), angles=(0,))
    free_part = Part("M", "Movable", rectangle(1, 1), angles=(0,))
    proj_l1 = Project(width=10, height=6, margin=1.12, gap=0, parts=[locked_part, free_part])
    lock_pl = Placement("L", 1, 1, 7.88, 1.12, 0)
    free_pl = Placement("M", 1, 1, 4.0, 1.12, 0)
    layout = lp_compaction._Layout(proj_l1, [lock_pl, free_pl])
    rnd = lp_compaction._Round(proj_l1, layout, np.array([True, False]), 3.0)
    assert rnd.h.getLp().col_lower_[0] == 0.0
    assert rnd.h.getLp().col_upper_[0] == 0.0
    compacted = lp_compaction.lp_compact_sheet(proj_l1, [lock_pl, free_pl], {("L", 1)})
    assert compacted is not None and compacted[0] is lock_pl
    assert validate(proj_l1, Plan(proj_l1.revision, compacted)) == []

    tri = Part("T", "Tri", [(0, 0), (0, 3.66), (4.88, 0)], angles=(0,))
    sq = Part("S", "Sq", rectangle(1, 1), angles=(0,))
    proj_l4 = Project(width=20, height=20, margin=0, gap=2, parts=[tri, sq])
    exact_plan = Plan(proj_l4.revision, [Placement("T", 1, 1, 0, 0, 0),
                                         Placement("S", 1, 1, 3.64, 3.43, 0)])
    assert validate(proj_l4, exact_plan) == []
    assert min_distance(proj_l4, exact_plan, 1) == 2.0
    close_plan = Plan(proj_l4.revision, [Placement("T", 1, 1, 0, 0, 0),
                                         Placement("S", 1, 1, 3.63, 3.43, 0)])
    assert min_distance(proj_l4, close_plan, 1) < 2.0


def test_audit_v6_l2_l3_countboard_oblique_raster_and_find_direct_max_x():
    from math import ceil
    import numpy as np
    import shapely
    from nesting.exchange_opt import CountBoard

    tri = Part("T", "Tri", [(0, 390), (208, 390), (0, 0)], angles=(0,))
    proj_l2 = Project(width=1300, height=450, margin=0, gap=2, parts=[tri])
    board = CountBoard(proj_l2, [Placement("T", 1, 1, 0, 0, 0)], step_mm=0.8)
    entry = board.items[("T", 1)]
    s, g, k, pitch = board.step, board.gap, board._factor, board._scan.step
    a, b = max(0, (entry.x - g) // s), max(0, (entry.y - g) // s)
    c = min(board._fine_shape[0], ceil((entry.x + entry.w + g) / s))
    d = min(board._fine_shape[1], ceil((entry.y + entry.h + g) / s))
    a, b, c, d = ((i + k // 2) // k for i in (a, b, c, d))
    obstacle = entry.geom.buffer(g, quad_segs=4)
    xx, yy = (np.arange(a, c) + 0.5) * pitch, (np.arange(b, d) + 0.5) * pitch
    shapely.prepare(obstacle)
    ref = shapely.intersects_xy(obstacle, xx[:, None], yy[None, :])
    assert np.array_equal(entry.fp, ref)

    big = Part("B", "Big", rectangle(10, 10), angles=(0,))
    small = Part("S", "Small", rectangle(2, 2), qty=2, angles=(0,))
    proj_l3 = Project(width=20, height=10, margin=0, gap=0, parts=[big, small])
    cb = CountBoard(proj_l3, [Placement("B", 1, 1, 0, 0, 0),
                              Placement("S", 1, 1, 12, 6, 0)], step_mm=0.8)
    hit = cb.find_direct(small, (0,), max_x=1000)
    assert hit is None or hit[1] + cb.mask(small, hit[0]).w <= 1000


def test_audit_v6_l5_and_small_sheet_unknown_lp_branch(tmp_path):
    from nesting import lp_compaction
    from tools import release_assets

    assert "highspy" in release_assets._PACKAGES
    written = release_assets.collect_licenses(tmp_path)
    assert any("highspy" in p.as_posix().lower() for p in written)

    sq = Part("S", "Sq", rectangle(2, 2), qty=2, angles=(0,))
    project = Project(width=20, height=10, margin=0, gap=1, parts=[sq])
    items = [Placement("S", 1, 1, 0, 0, 0), Placement("S", 2, 1, 10, 0, 0)]
    for bad in (99, True):
        with pytest.raises(ValueError, match="Unknown LP repack branch"):
            lp_compaction.lp_ruin_recreate_sheet(
                project, items, set(), lambda s: None, lambda p, s: [], branch=bad)
