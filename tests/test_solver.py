from __future__ import annotations

import time

import pytest

from nesting.model import Part, Placement, Project, normalize, rectangle, world
from nesting.solver import solve


def l_part(qty: int = 2) -> Part:
    return Part(
        "L",
        "L piece",
        normalize([(0, 0), (60, 0), (60, 40), (30, 40), (30, 80), (0, 80)]),
        qty=qty,
        angles=(0, 180),
    )


def test_l_parts_fit_by_real_outline_and_keep_gap() -> None:
    part = l_part()
    plan = solve(Project(100, 90, sheets=1, margin=4, gap=2, parts=[part]))
    assert not plan.unplaced
    assert len(plan.placements) == 2
    assert {p.angle for p in plan.placements} == {0, 180}
    a, b = (world(part, p) for p in plan.placements)
    from shapely.geometry import Polygon
    pa, pb = Polygon(a), Polygon(b)
    assert pa.intersection(pb).area == pytest.approx(0)
    assert pa.distance(pb) >= 2 - 1e-7


def test_rectangular_grid_respects_quantity_and_sheet_limit() -> None:
    part = Part("R", "rectangle", rectangle(35, 49), qty=26, angles=(0,))
    plan = solve(Project(210, 297, sheets=1, margin=5, gap=2, parts=[part]))
    assert len(plan.placements) == 25
    assert len(plan.unplaced) == 1
    assert plan.unplaced[0].uid == "R"
    assert plan.unplaced[0].copy == 26
    ys = sorted({round(p.y, 2) for p in plan.placements}, reverse=True)
    xs = sorted({round(p.x, 2) for p in plan.placements})
    assert len(xs) == 5 and len(ys) == 5


def test_fixed_placement_is_preserved_and_complement_is_found() -> None:
    part = l_part()
    fixed = Placement("L", 1, 1, 4, 4, 0)
    plan = solve(Project(100, 90, 1, 4, 2, [part]), fixed=[fixed])
    assert not plan.unplaced
    locked = next(p for p in plan.placements if p.copy == 1)
    assert (locked.x, locked.y, locked.angle) == (4, 4, 0)


def test_invalid_fixed_placement_is_not_silently_moved() -> None:
    part = l_part()
    with pytest.raises(ValueError):
        solve(Project(100, 90, 1, 4, 2, [part]), fixed=[Placement("L", 1, 1, 50, 50, 0)])


def test_many_small_rectangles_finish_in_reasonable_time() -> None:
    part = Part("P", "photo", rectangle(10, 10), qty=100, angles=(0,))
    t0 = time.perf_counter()
    plan = solve(Project(500, 500, 1, 5, 2, [part]))
    elapsed = time.perf_counter() - t0
    assert len(plan.placements) == 100
    assert elapsed < 15

