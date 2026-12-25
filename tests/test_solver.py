from __future__ import annotations

from dataclasses import replace
import time

import pytest

from nesting.model import Part, Placement, Project, normalize, rectangle, world
from nesting.solver import solve
from nesting.validation import metrics, validate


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


@pytest.mark.parametrize("width,height,qty", [(210, 297, 27), (297, 210, 27), (297, 420, 62)])
def test_photo_bands_mix_only_allowed_rotations(width, height, qty):
    # The right-hand strip on A4 takes seven landscape photos beside 4 x 5.
    part = Part("P", "photo", rectangle(35, 49), qty, (180, 270))
    project = Project(width, height, 2, 5, 2, [part])
    plan = solve(project)
    assert not validate(project, plan)
    assert not plan.unplaced and {p.sheet for p in plan.placements} == {1}
    assert {p.angle for p in plan.placements} == {180, 270}
    assert metrics(project, plan)["usage"] == pytest.approx(qty * 35 * 49 / (width * height))


def test_repeat_interlocks_fill_one_sheet_and_account_for_odd_copy():
    # 5 columns x 3 rows of complementary 92 x 82 mm pairs, 2 mm gaps.
    project = Project(500, 260, 1, 4, 2, [l_part(30)])
    plan = solve(project)
    assert not validate(project, plan)
    assert len(plan.placements) == 30 and not plan.unplaced
    assert solve(project) == plan
    odd = replace(project, sheets=2, parts=[l_part(31)])
    result = solve(odd)
    assert not validate(odd, result) and not result.unplaced
    assert len({p.copy for p in result.placements}) == 31


def test_mixed_interlocks_use_real_parts_not_proxy_rectangles():
    from nesting.examples import demo

    project = replace(demo()[0], width=240, sheets=2, revision=9)
    plan = solve(project)
    assert not validate(project, plan)
    assert not plan.unplaced and {p.sheet for p in plan.placements} == {1}
    assert metrics(project, plan)["area"] == pytest.approx(sum(p.area * p.qty for p in project.parts))


def test_repeated_layout_reused_only_with_identical_locks():
    part = Part("P", "photo", rectangle(35, 49), 27, (0, 90))
    project = Project(210, 297, 2, 5, 2, [part])
    plan = solve(project)
    locks = [plan.placements[0], plan.placements[-1]]
    again = solve(project, fixed=iter(locks))
    assert not validate(project, again) and not again.unplaced
    assert {p.sheet for p in again.placements} == {1}
    assert all(p in again.placements for p in locks)
    moved = replace(locks[0], sheet=2, x=6.01, y=8.02)
    other = solve(project, fixed=[moved])
    assert not validate(project, other) and moved in other.placements


def test_tight_free_rectangles_leave_room_for_smaller_photos():
    project = Project(210, 297, 2, 5, 2, [
        Part("a", "portrait", rectangle(35, 49), 2, (0, 90)),
        Part("b", "large", rectangle(50, 80), 11, (0, 90)),
    ])
    plan = solve(project)
    assert not validate(project, plan)
    assert len(plan.placements) == 13 and {p.sheet for p in plan.placements} == {1}


def test_sparse_pinned_sheets_and_full_prefix_reset_for_next_family():
    large = Part("large", "large", rectangle(70, 90), 5, (0,))
    thin = Part("small", "filler", rectangle(18, 90), 4, (0,))
    project = Project(100, 100, 4, 5, 2, [large, thin])
    pin = Placement("large", 2, 4, 5, 5, 0)
    plan = solve(project, fixed=[pin])
    assert not validate(project, plan) and pin in plan.placements
    assert {p.sheet for p in plan.placements if p.uid == "small"} == {1, 2, 3, 4}
    assert [(p.uid, p.copy) for p in plan.unplaced] == [("large", 5)]


def test_pattern_validation_rejection_keeps_the_original(monkeypatch):
    from nesting import solver

    part = Part("P", "photo", rectangle(35, 49), 27, (0, 90))
    project = Project(210, 297, 2, 5, 2, [part])
    original = solver._solve_core(project, ())
    rejected = []

    def reject(project, candidate):
        rejected.append(candidate)
        return ["invalid candidate"]

    monkeypatch.setattr(solver, "validate", reject)
    result = solve(project)
    assert len(rejected) == 1 and result == original and not validate(project, result)


def test_mixed_odd_pair_ids_and_fractional_gap_survive_expansion():
    from nesting.solver import _pattern_plan, grid

    project = Project(320.04, 200.04, 1, 2.01, 2.01, [
        l_part(3), Part("L:pair", "bar", rectangle(20, 80), 2, (0,))])
    m = grid(project.margin)
    bounds = m, m, grid(project.width) - m, grid(project.height) - m
    result = _pattern_plan(project, bounds, grid(project.gap))
    assert result is not None and not result.unplaced and not validate(project, result)
    assert sorted((p.uid, p.copy) for p in result.placements) == [
        ("L", 1), ("L", 2), ("L", 3), ("L:pair", 1), ("L:pair", 2)]


def test_compute_photo_reference_without_bytes_matches_web(tmp_path):
    import json
    from pathlib import Path
    from nesting.storage import dumps, load_project, plan_from, project_data
    from nesting.worker import run_job

    original, _, _ = load_project(Path(__file__).resolve().parents[1] / "examples" / "A4照片拼版.nest")
    project = replace(original, parts=[replace(original.parts[0], qty=27, angles=(0, 90))])
    data = project_data(project)
    assert data["parts"][0]["asset"] and "assets" not in data
    raw = dumps({"project": data, "fixed": []})
    (tmp_path / "input.json").write_text(raw, encoding="utf-8")
    assert run_job(tmp_path) == 0
    result = plan_from(json.loads((tmp_path / "output.json").read_text("utf-8"))["plan"])
    assert not validate(project, result) and not result.unplaced
    assert {p.sheet for p in result.placements} == {1}
    assert (tmp_path / "input.json").read_text("utf-8") == raw

