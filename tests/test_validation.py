"""Geometric acceptance cases with manually specified positions, no solver."""

from dataclasses import replace
from math import hypot

import pytest

from nesting.model import Missing, Part, Placement, Plan, Project, rectangle
from nesting.validation import metrics, min_distance, validate, validate_input


L = [(0, 0), (60, 0), (60, 40), (30, 40), (30, 80), (0, 80)]


def interlocked():
    project = Project(100, 90, 1, 4, 2, [Part("L", "折件", L, 2, (0, 180))])
    plan = Plan(0, [Placement("L", 1, 1, 4, 4, 0),
                    Placement("L", 2, 1, 36, 6, 180)])
    return project, plan


def test_t03_interlocked_rectangles_overlap_but_contours_do_not():
    project, plan = interlocked()
    assert validate(project, plan) == []
    assert min_distance(project, plan, 1) == 2
    assert metrics(project, plan) == pytest.approx({
        "sheets": 1, "area": 7200, "box": 92 * 82, "waste": 344,
        "density": 7200 / 7544, "usage": 0.8,
    })


def test_t04_moving_by_one_grid_unit_breaks_the_exact_clearance():
    project, plan = interlocked()
    plan.placements[1].x = 35.99
    assert min_distance(project, plan, 1) == 1.99
    error, = validate(project, plan)
    assert all(word in error for word in ("L#1", "L#2", "1.99 < 2"))
    project.gap = 0
    plan.placements[1].x = 33.99
    assert "内部重叠" in validate(project, plan)[0]


@pytest.mark.parametrize("xy,valid", [((10, 0), True), ((10, 10), True),
                                      ((9.99, 0), False), ((0, 0), False), ((2, 2), False)])
def test_zero_gap_contacts_allowed_but_intersection_and_containment_prohibited(xy, valid):
    project = Project(margin=0, gap=0, parts=[
        Part("A", "底座", rectangle(10, 10)), Part("B", "垫片", rectangle(3, 3))])
    plan = Plan(0, [Placement("A", 1, 1, 0, 0, 0), Placement("B", 1, 1, *xy, 0)])
    assert (not validate(project, plan)) is valid
    assert min_distance(project, plan, 1) == 0


def test_diagonal_gap_not_rounded_up_to_display_precision():
    project = Project(margin=0, gap=2, parts=[Part("A", "片", rectangle(10, 10), 2)])
    plan = Plan(0, [Placement("A", 1, 1, 0, 0, 0), Placement("A", 2, 1, 11.48, 11.34, 0)])
    distance = min_distance(project, plan, 1)
    assert distance == pytest.approx(hypot(1.48, 1.34))
    assert round(distance, 2) == 2 and distance < 2
    assert "净距不足" in validate(project, plan)[0]
    plan.placements[1].x = 11.49
    assert not validate(project, plan)


def test_rotated_sloping_edges_are_checked_by_euclidean_distance():
    project = Project(margin=0, gap=2, parts=[Part("T", "三角板", [(0, 0), (10, 0), (0, 10)], 2)])
    plan = Plan(0, [Placement("T", 1, 1, 0, 0, 0), Placement("T", 2, 1, 1.41, 1.41, 180)])
    assert min_distance(project, plan, 1) == pytest.approx(2.82 / 2**0.5)
    assert validate(project, plan)
    plan.placements[1].x = 1.42
    assert not validate(project, plan)


def test_t12_fill_notch_changes_waste_but_not_the_enclosing_rectangle():
    project = Project(68, 88, 1, 4, 2, [
        Part("L", "折件", L), Part("P", "图", rectangle(10, 10))])
    plan = Plan(0, [Placement("L", 1, 1, 4, 4, 0)], [Missing("P", 1, "待放置")])
    assert validate(project, plan) == []
    hand = metrics(project, plan)
    assert (hand["waste"], hand["box"]) == (1200, 4800)
    plan.placements.append(Placement("P", 1, 1, 36, 46, 0))
    plan.unplaced.clear()
    assert validate(project, plan) == []
    assert metrics(project, plan)["waste"] == 1100
    project.width = project.height = 1000
    assert metrics(project, plan)["waste"] == 1100
    assert metrics(project, plan)["usage"] == pytest.approx(0.0037)


def test_per_sheet_boxes_and_weighted_density_ignore_unopened_stock():
    project = Project(200, 100, 4, 0, 0, [
        Part("R", "矩形", rectangle(100, 20)), Part("L", "折件", L)])
    plan = Plan(0, [Placement("R", 1, 2, 0, 80, 0), Placement("L", 1, 1, 100, 0, 0)])
    assert validate(project, plan) == []
    all_boards = metrics(project, plan)
    assert all_boards["sheets"] == 2
    assert all_boards["box"] == 6800 and all_boards["waste"] == 1200
    assert all_boards["density"] == pytest.approx(5600 / 6800)
    assert all_boards["usage"] == pytest.approx(5600 / 40000)
    assert metrics(project, plan, 1)["density"] == 0.75
    assert metrics(project, plan, 2)["density"] == 1
    assert not any(metrics(project, plan, 3).values())
    assert min_distance(project, plan, 2) is None
    assert min_distance(project, plan, 4) is None


def test_t07_revision_count_and_duplicate_checks_are_independent_of_geometry():
    project, plan = interlocked()
    assert "过期" in validate(project, replace(plan, revision=1))[0]
    plan.placements.pop()
    assert "L#2" in validate(project, plan)[0]
    plan.unplaced.append(Missing("L", 2, "搜索预算内未找到位置"))
    assert validate(project, plan) == []
    plan.unplaced.append(Missing("L", 1, "重复报缺"))
    assert "重复" in validate(project, plan)[0]
    plan.unplaced = [Missing("L", 2, " ")]
    assert "未排原因" in validate(project, plan)[0]
    plan.unplaced = [Missing("X", 2, "其它件")]
    assert "X#2" in validate(project, plan)[0]


@pytest.mark.parametrize("change,word", [
    ({"sheet": 0}, "板号"), ({"sheet": 2}, "板号"), ({"angle": 90}, "不允许"),
    ({"copy": 0}, "编号"), ({"copy": 3}, "编号"), ({"x": 3.99}, "边距"),
    ({"y": 3.99}, "边距"), ({"y": 6.01}, "边距"), ({"x": 36.01}, "边距"),
    ({"x": 4.001}, "网格"), ({"x": float("nan")}, "坐标"),
])
def test_invalid_placements_name_the_affected_instance(change, word):
    project, plan = interlocked()
    plan.placements[0] = replace(plan.placements[0], **change)
    error = validate(project, plan)[0]
    assert "L#" in error and word in error


@pytest.mark.parametrize("change", [
    {"margin": -1}, {"gap": -1}, {"gap": 0.001}, {"margin": 105},
    {"width": 0}, {"height": float("inf")}, {"sheets": 0}, {"sheets": 1.5},
])
def test_bad_project_parameters(change):
    assert validate_input(Project(**change))


@pytest.mark.parametrize("change", [
    {"points": [(0, 0), (1, 1), (0, 1), (1, 0)]}, {"points": [(0, 0), (1, 0), (2, 0)]},
    {"points": [(0, 0), (1.002, 0), (1, 1)]}, {"points": [(0, 0), (1, 0)]},
    {"angles": ()}, {"angles": (-1,)}, {"angles": (360,)},
    {"angles": (15.5,)}, {"angles": (0, 0)}, {"qty": 0}, {"qty": 1.5}, {"asset": "lost.png"},
])
def test_bad_part_reports_its_name(change):
    part = replace(Part("R", "垫板", rectangle(4, 4)), **change)
    assert "垫板" in validate_input(Project(parts=[part]))[0]


def test_empty_project_has_no_phantom_sheet_or_area():
    project, plan = Project(), Plan(0)
    assert not validate(project, plan)
    assert not any(metrics(project, plan).values())
    assert min_distance(project, plan, 1) is None


def test_arbitrary_angles_validated_for_vectors_and_restricted_for_bitmaps():
    from io import BytesIO
    from PIL import Image

    part = Part("V", "向量", rectangle(20, 10), angles=(0, 15, 37, 45, 315))
    project = Project(parts=[part])
    assert validate_input(project) == []
    for angle in (37, 45):
        assert validate(project, Plan(0, [Placement("V", 1, 1, 20, 20, angle)])) == []

    png = BytesIO()
    Image.new("RGB", (20, 10)).save(png, "PNG")
    bitmap = replace(part, asset="a.png", angles=(0, 90))
    project = Project(parts=[bitmap], assets={"a.png": png.getvalue()})
    assert validate_input(project) == []
    bitmap.angles = (45,)
    assert validate_input(project)


def test_hole_nesting_validation_toggle_and_clearance():
    frame = Part("A", "外框", rectangle(80, 80),
                 holes=[[(10, 10), (70, 10), (70, 70), (10, 70)]])
    square = Part("C", "方块", rectangle(10, 10))
    project = Project(100, 100, 1, 5, 2, [frame, square], allow_hole_nesting=True)
    outer = Placement("A", 1, 1, 10, 10, 0)
    child = Placement("C", 1, 1, 22, 40, 0)
    plan = Plan(0, [outer, child])
    assert validate(project, plan) == []
    assert min_distance(project, plan, 1) == pytest.approx(2.0)
    blocked = replace(project, allow_hole_nesting=False)
    assert any("内部重叠" in e for e in validate(blocked, plan))
    for x, message in ((21.99, "净距不足"), (19, "内部重叠")):
        moved = Plan(0, [outer, replace(child, x=x)])
        assert any(message in e for e in validate(project, moved))

    inner = Part("B", "内框", rectangle(40, 40),
                 holes=[[(5, 5), (35, 5), (35, 35), (5, 35)]])
    nested = Plan(0, [outer, Placement("B", 1, 1, 30, 30, 0), replace(child, x=40)])
    assert validate(replace(project, parts=[frame, inner, square]), nested) == []


@pytest.mark.parametrize("change", [
    {"width": 100_001}, {"height": 1e308}, {"gap": 100_001}, {"margin": 100_001},
    {"sheets": 100_001}, {"assets": {"../evil.png": b"x"}},
])
def test_project_extreme_limits_and_unsafe_asset_names_rejected(change):
    assert validate_input(Project(**change))


@pytest.mark.parametrize("asset_name", ["../evil.png", "a/b.png", "a\\b.png", ".."])
def test_part_unsafe_asset_name_and_extreme_bounds_rejected(asset_name):
    part = Part("P", "极值件", rectangle(10, 10), asset=asset_name, angles=(0,))
    assert validate_input(Project(parts=[part], assets={asset_name: b"x"}))

    over_qty = Part("Q", "超大数量", rectangle(10, 10), qty=100_001)
    assert validate_input(Project(parts=[over_qty]))

    over_coord = Part("C", "超大轮廓", [(0, 0), (1e308, 0), (1e308, 10), (0, 10)])
    assert validate_input(Project(parts=[over_coord]))

    project = Project(parts=[Part("R", "测试件", rectangle(10, 10))])
    plan = Plan(0, [Placement("R", 1, 1, 1e308, 0, 0)])
    assert validate(project, plan)



@pytest.mark.parametrize("angle", [15, 37])
@pytest.mark.parametrize("allow", [True, False])
def test_invalid_rotated_hole_rejected_regardless_of_toggle(angle, allow):
    from nesting.solver import poses

    part = Part("T", "薄壁孔件", [(0, 0), (10, 0), (0, 9.99)], angles=(0, angle),
                holes=[[(1, 1), (2.04, 7.95), (1, 2)]])
    project = Project(50, 50, 1, 5, 0, [part], allow_hole_nesting=allow)
    plan = Plan(0, [Placement("T", 1, 1, 10, 10, angle)])
    assert any("无效或塌缩" in e for e in validate(project, plan))
    kept = [o.angle for o in poses(part)]
    assert 0 in kept and angle not in kept
