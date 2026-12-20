"""Real Qt workflow for a one-sheet order derived from seven plate-z drawings."""
from dataclasses import replace
import os
from time import monotonic

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox
from shapely import Polygon
from shapely.ops import polylabel

from nesting.batch_ui import _BatchDialog
from nesting.model import Part, Placement, Plan, Project, rectangle, world, world_holes
from nesting.solver import solve
from nesting.style import setup
from nesting.validation import validate
from nesting.variants import make_reference_order
from nesting.window import Window


@pytest.fixture(scope="module")
def batch_app():
    old = os.environ.get("QT_QPA_PLATFORM")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication(["batch-workflow"])
    assert app.platformName() == "offscreen"
    setup(app)
    yield app
    if old is None:
        os.environ.pop("QT_QPA_PLATFORM", None)
    else:
        os.environ["QT_QPA_PLATFORM"] = old


@pytest.fixture(scope="module")
def batch_order():
    project = make_reference_order(300)
    plan = solve(project)
    assert len(plan.placements) == 300 and not plan.unplaced
    assert not validate(project, plan)
    return project, plan


@pytest.fixture
def editor(batch_app, monkeypatch):
    alerts = []
    monkeypatch.setattr(QMessageBox, "warning", lambda owner, title, msg: alerts.append(msg))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    w = Window()
    w.resize(1280, 780)
    w.show()
    w.activateWindow()
    batch_app.processEvents()
    try:
        yield w
        assert not alerts
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()
        batch_app.processEvents()


def click(widget, pos=None):
    assert widget.isVisible() and widget.isEnabled()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=pos or widget.rect().center())
    QApplication.processEvents()


def locate(w, uid):
    listing = w.batch_panel
    listing.query.setText(uid)
    QApplication.processEvents()
    assert listing.model.rowCount() == 1
    rect = listing.view.visualRect(listing.model.index(0))
    click(listing.view.viewport(), QPoint(100,rect.center().y()))
    assert w.canvas.selected == (uid,1) and listing.model.active == uid
    assert w.canvas.zoom > 1
    center = w.canvas.key_paths[uid,1].boundingRect().center().toPoint()
    assert (center - w.canvas.rect().center()).manhattanLength() <= 1


def test_threshold_counts_kinds_not_copies(editor, batch_order):
    w = editor
    project, _ = batch_order
    first = replace(project.parts[0],qty=300)
    w.reset(replace(project,parts=[first,*project.parts[1:24]]))
    assert len(w.card_map)==24 and w.list_scroll.isVisible() and not w.batch_panel.isVisible()
    w.apply_parts([*w.project.parts,project.parts[24]])
    QApplication.processEvents()
    assert not w.card_map and not w.list_scroll.isVisible() and w.batch_panel.isVisible()
    assert w.batch_panel.model.rowCount()==25
    w.remove_part(project.parts[24].uid)
    assert len(w.card_map)==24 and not w.batch_panel.isVisible()
    click(w.u_btn)
    assert w.batch_panel.isVisible() and w.batch_panel.model.rowCount()==25


def test_locate_pick_solid_or_hole_and_fit(editor, batch_order):
    w = editor
    w.reset(*batch_order)
    QApplication.processEvents()
    assert w.batch_panel.isVisible() and w.batch_panel.model.rowCount()==300
    parts = w.project.by_id()
    placements = sorted(w.plan.placements, key=lambda p: p.uid != "Z04-000")
    outlines = [(p, Polygon(world(parts[p.uid], p))) for p in placements]
    item, hole = next(
        (p, ring) for p in placements
        for ring in sorted(map(Polygon, world_holes(parts[p.uid], p)), key=lambda r: -r.area)
        if not any(q.sheet == p.sheet and ring.contains(outline) for q, outline in outlines)
    )
    uid = item.uid
    locate(w, uid)
    part = parts[uid]
    holes = world_holes(part, item)
    void = hole.representative_point()
    solid = polylabel(Polygon(world(part,item),holes),tolerance=.3)
    to_screen = lambda p: w.canvas.point((p.x,p.y)).toPoint()
    click(w.canvas,to_screen(void))
    assert w.canvas.selected is None and not w.lock_btn.isEnabled()
    click(w.canvas,to_screen(solid))
    assert w.canvas.selected==(uid,1) and w.batch_panel.model.active==uid
    QTest.keyClick(w.canvas,Qt.Key.Key_F)
    QApplication.processEvents()
    assert w.canvas.zoom==1 and w.canvas.pan.isNull()


def test_batch_edit_revokes_export_and_undo_restores_all(editor,batch_order,monkeypatch):
    w = editor
    w.reset(*batch_order)
    QApplication.processEvents()
    panel = w.batch_panel
    panel.query.setText("-000")
    click(panel.all)
    assert len(panel.model.checked)==7
    ids = panel.model.checked.copy()
    def quantity(dialog):
        dialog.use_qty.click()
        dialog.qty.setValue(2)
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(_BatchDialog,"exec",quantity)
    click(panel.batch)
    assert w.project.count==307
    assert {p.uid for p in w.project.parts if p.qty==2}==ids
    assert not w.current and w.canvas.stale and not w.export_btn.isEnabled()
    assert len(w.canvas.entries)==300
    click(w.u_btn)
    assert w.current and not w.canvas.stale and w.export_btn.isEnabled()
    assert w.project.count==300 and w.plan==batch_order[1]
    assert not panel.model.checked


def test_lock_repack_reopen_keeps_hole_geometry(editor,batch_order,monkeypatch,tmp_path):
    w = editor
    w.reset(*batch_order)
    QApplication.processEvents()
    chosen = next(p for p in w.plan.placements if p.angle and w.project.by_id()[p.uid].holes)
    key = chosen.uid,chosen.copy
    locate(w,chosen.uid)
    rings = world_holes(w.project.by_id()[chosen.uid],chosen)
    click(w.lock_btn)
    assert w.locks=={key}
    # Changing width invalidates the plan, so retaining the previous good plan
    # instead of receiving a real subprocess result would fail this test.
    w.fields["width"].setValue(w.project.width+50)
    assert not w.current and w.locks=={key}
    click(w.run_btn)
    deadline = monotonic()+45
    while w.job and monotonic()<deadline:
        QTest.qWait(30)
    assert not w.job and w.current and w.export_btn.isEnabled(), w.note.text()
    assert len(w.plan.placements)==300 and not validate(w.project,w.plan)
    assert w.item_for(key)==chosen
    dest = tmp_path/"三百件带孔工程.nest"
    monkeypatch.setattr(QFileDialog,"getSaveFileName",lambda *a,**k:(str(dest),""))
    assert w.save() and dest.is_file()
    saved_project,saved_plan = w.project,w.plan
    w.new()
    assert not w.batch_panel.isVisible()
    w.open_file(dest)
    QApplication.processEvents()
    assert w.project==saved_project and w.plan==saved_plan and w.locks=={key}
    assert w.item_for(key)==chosen and w.canvas.hole_rings[key]==rings
    assert w.batch_panel.model.rowCount()==300 and not w.batch_panel.query.text()


def test_canvas_picks_nested_child_inside_hole(editor):
    frame = Part("A", "外框", rectangle(80, 80),
                 holes=[[(10, 10), (70, 10), (70, 70), (10, 70)]])
    child = Part("B", "方块", rectangle(20, 20))
    project = Project(100, 100, 1, 5, 2, [frame, child], allow_hole_nesting=True)
    plan = Plan(0, [Placement("A", 1, 1, 10, 10, 0), Placement("B", 1, 1, 40, 40, 0)])
    assert validate(project, plan) == []
    editor.reset(project, plan)
    QApplication.processEvents()
    board = editor.canvas
    for x, expected in ((50, ("B", 1)), (30, None), (15, ("A", 1))):
        click(board, board.point((x, 50)).toPoint())
        assert board.selected == expected
        assert editor.lock_btn.isEnabled() == (expected is not None)
