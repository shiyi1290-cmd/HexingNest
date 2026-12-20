"""Cross-module checks of the user's workflow with real files and geometry."""

from collections import Counter
import csv
from dataclasses import asdict, replace
import json
from xml.etree import ElementTree

from PIL import Image
from pypdf import PdfReader
import pytest

from nesting.examples import demo, elbow
from nesting.model import Missing, Part, Placement, Project, rectangle
from nesting.output import export_files
from nesting.storage import dumps, load_project, plan_from, project_data, save_project
from nesting.validation import metrics, min_distance, validate
from nesting.worker import run_job


L_SHAPE = [(0, 0), (60, 0), (60, 40), (30, 40), (30, 80), (0, 80)]


def solve_checked(project, **kwargs):
    from nesting.solver import solve
    plan = solve(project, **kwargs)
    assert validate(project, plan) == []
    assert len(plan.placements) + len(plan.unplaced) == project.count
    return plan


def test_t02_finite_stock_and_top_left_column_first():
    photo = Part("photo", "照片", rectangle(35, 49), 26, (0,))
    project = Project(210, 297, 2, 5, 2, [photo], revision=3)
    plan = solve_checked(project)
    assert not plan.unplaced
    assert Counter(p.sheet for p in plan.placements) == {1: 25, 2: 1}
    assert {(p.x, p.y) for p in plan.placements if p.sheet == 1} == {
        (5 + i * 37, 243 - j * 51) for i in range(5) for j in range(5)}
    one_sheet = solve_checked(replace(project, sheets=1))
    assert len(one_sheet.unplaced) == 1 and one_sheet.unplaced[0].reason
    start = sorted(one_sheet.placements, key=lambda p: p.copy)[:2]
    assert [(p.x, p.y) for p in start] == [(5, 243), (5, 192)]


def test_t03_true_contour_beats_bounding_box_on_the_same_stock():
    part = Part("L", "L 形", L_SHAPE, 2, (0, 180))
    project = Project(100, 90, 1, 4, 2, [part])
    boxes = replace(project, parts=[replace(part, points=rectangle(60, 80))])
    assert len(solve_checked(boxes).placements) == 1
    plan = solve_checked(project)
    assert len(plan.placements) == 2
    assert min_distance(project, plan, 1) == 2
    result = metrics(project, plan)
    assert result["usage"] == 0.8
    assert result["waste"] == 344
    assert result["density"] == pytest.approx(7200 / 7544)


def test_rotating_the_larger_piece_eliminates_internal_waste():
    big = Part("B", "主件", rectangle(4, 3), angles=(0, 90))
    small = Part("S", "小件", rectangle(2, 4), angles=(0,))
    project = Project(100, 90, 1, 4, 0, [big, small])
    locked_orientation = replace(project, parts=[replace(big, angles=(0,)), small])
    baseline = solve_checked(locked_orientation)
    assert metrics(locked_orientation, baseline)["waste"] > 0
    improved = solve_checked(project)
    assert len(improved.placements) == 2
    assert metrics(project, improved)["waste"] == 0
    assert metrics(project, improved)["box"] == 20
    assert next(p for p in improved.placements if p.uid == "B").angle == 90


def test_t06_t12_import_fill_serialize_worker_reopen_and_export(tmp_path):
    from nesting.drawings import export_pdf, export_svg, import_file
    contour = tmp_path / "直角件.svg"
    contour.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="80mm" '
        'viewBox="0 0 60 80"><path d="M 0 80 L 60 80 L 60 40 L 30 40 '
        'L 30 0 L 0 0 Z"/></svg>', encoding="utf-8")
    photo = tmp_path / "小图片.png"
    Image.new("RGB", (80, 80), "#285e89").save(photo)
    large, vectors = import_file(contour)
    tiny, images = import_file(photo, size=(10, 10))
    assert len(large) == len(tiny) == 1
    assert large[0].area == 3600 and tiny[0].area == 100
    assert set(large[0].points) == set(L_SHAPE)  # SVG Y-down must not mirror the part
    # Give the solver the smaller part first to exercise its actual area sort.
    large[0].angles = (0,)
    project = Project(68, 88, 1, 4, 2, tiny + large, 12, images | vectors)
    transfer = {"project": project_data(project), "fixed": []}
    (tmp_path / "input.json").write_text(dumps(transfer), encoding="utf-8")
    code = run_job(tmp_path)
    response = json.loads((tmp_path / "output.json").read_text(encoding="utf-8"))
    assert code == 0, response
    plan = plan_from(response["plan"])
    assert not validate(project, plan)
    assert len(plan.placements) == 2
    assert metrics(project, plan)["waste"] == 1100
    path = tmp_path / "组合工程.nest"
    save_project(path, project, plan)
    photo.rename(tmp_path / "已移动.png")
    contour.rename(tmp_path / "已移动.svg")
    restored, layout, locks = load_project(path)
    assert (restored, layout, locks) == (project, plan, set())
    assert restored.assets[tiny[0].asset] == (tmp_path / "已移动.png").read_bytes()
    pdf = tmp_path / "套排.pdf"
    export_pdf(restored, layout, pdf)
    page, = PdfReader(pdf).pages
    assert float(page.mediabox.width) * 25.4 / 72 == pytest.approx(68, abs=0.01)
    assert float(page.mediabox.height) * 25.4 / 72 == pytest.approx(88, abs=0.01)
    assert len(page.images) >= 1
    exported, = export_svg(restored, layout, tmp_path / "套排.svg")
    svg = ElementTree.parse(exported).getroot()
    for attr, value in (("width", 68), ("height", 88)):
        assert svg.get(attr).endswith("mm")
        assert float(svg.get(attr)[:-2]) == value
    assert any(node.tag.endswith("image") and any(v.startswith("data:image/")
               for v in node.attrib.values()) for node in svg.iter())


def test_t07_rejected_stale_save_preserves_a_reopenable_previous_file(tmp_path):
    project = Project(parts=[Part("A", "片", rectangle(20, 30), 3)])
    plan = solve_checked(project)
    path = tmp_path / "原版.nest"
    save_project(path, project, plan)
    original = path.read_bytes()
    with pytest.raises(ValueError, match="过期"):
        save_project(path, replace(project, revision=1), plan)
    assert path.read_bytes() == original
    assert load_project(path) == (project, plan, set())


def test_t11_worker_lock_is_preserved_in_archive_and_during_repacking(tmp_path):
    part = Part("R", "长片", rectangle(20, 30), 3)
    project = Project(100, 90, 1, 4, 2, [part], revision=7)
    pin = Placement("R", 2, 1, 40, 4, 90)
    data = {"project": project_data(project), "fixed": [asdict(pin)]}
    (tmp_path / "input.json").write_text(dumps(data), encoding="utf-8")
    code = run_job(tmp_path)
    result = json.loads((tmp_path / "output.json").read_text(encoding="utf-8"))
    assert code == 0, result
    plan = plan_from(result["plan"])
    assert validate(project, plan) == [] and not plan.unplaced
    assert pin in plan.placements
    path = tmp_path / "保留位置.nest"
    save_project(path, project, plan, {("R", 2)})
    assert load_project(path) == (project, plan, {("R", 2)})


def test_t11_lock_outside_stock_fails_with_instance_number(tmp_path):
    project = Project(parts=[Part("R", "长片", rectangle(20, 30), 3)])
    outside = Placement("R", 2, 1, 0, 4, 90)
    data = {"project": project_data(project), "fixed": [asdict(outside)]}
    (tmp_path / "input.json").write_text(dumps(data), encoding="utf-8")
    assert run_job(tmp_path) != 0
    result = json.loads((tmp_path / "output.json").read_text(encoding="utf-8"))
    assert "R#2" in result["error"] and "plan" not in result


def test_demo_has_every_part_and_passes_independent_clearance_checks():
    project, plan = demo()
    assert validate(project, plan) == []
    assert not plan.unplaced and len(plan.placements) == project.count
    assert min_distance(project, plan, 1) >= project.gap
    summary = metrics(project, plan)
    assert summary["area"] == pytest.approx(sum(part.qty * part.area for part in project.parts))
    assert 0 < summary["usage"] <= summary["density"] <= 1


@pytest.mark.parametrize("suffix", [".pdf", ".svg", ".dxf", ".csv"])
def test_t04_final_export_revalidates_even_if_user_allowed_replacement(tmp_path, suffix):
    project, plan = elbow()
    target = tmp_path / ("原输出" + suffix)
    target.write_bytes(b"previous")
    plan.placements[1].x = 35.99
    with pytest.raises(ValueError, match="1.99 < 2"):
        export_files(project, plan, target, partial=True, replace_existing=True)
    assert target.read_bytes() == b"previous"
    plan.placements[1].x = 36
    project.revision += 1
    with pytest.raises(ValueError, match="过期"):
        export_files(project, plan, target, replace_existing=True)
    assert target.read_bytes() == b"previous"


def test_partial_export_needs_confirmation_and_preserves_existing_list(tmp_path):
    project, plan = elbow()
    second = plan.placements.pop()
    plan.unplaced.append(Missing(second.uid, second.copy, "搜索预算内未找到位置"))
    pdf = tmp_path / "未排样例.pdf"
    listing = tmp_path / "未排样例-含未排件清单.csv"
    with pytest.raises(ValueError, match="确认"):
        export_files(project, plan, pdf)
    assert not list(tmp_path.iterdir())
    listing.write_bytes(b"previous list")
    with pytest.raises(FileExistsError):
        export_files(project, plan, pdf, partial=True)
    assert listing.read_bytes() == b"previous list" and not pdf.exists()
    assert set(export_files(project, plan, pdf, partial=True, replace_existing=True)) == {pdf, listing}
    assert len(PdfReader(pdf).pages) == 1
    with listing.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [(row["实例号"], row["状态"]) for row in rows] == [("L#1", "已排"), ("L#2", "未排")]
    assert rows[-1]["未排原因"] == plan.unplaced[0].reason
    previous_pdf = pdf.read_bytes()
    with pytest.raises(FileExistsError):
        export_files(project, plan, pdf, partial=True)
    assert pdf.read_bytes() == previous_pdf
