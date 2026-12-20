"""Offscreen interaction and layout regressions for the desktop workspace."""

from dataclasses import replace
from io import BytesIO
from time import monotonic
from types import SimpleNamespace

import pytest
from PIL import Image
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QContextMenuEvent, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QLabel, QMenu, QMessageBox, QPushButton, QWidget,
)

from nesting import canvas, dialogs, examples
from nesting.dialogs import HelpDialog, MissingDialog, PartDialog, PositionDialog
from nesting.model import Missing, Part, Placement, Plan, Project, rectangle
from nesting.style import setup
from nesting.validation import validate
from nesting.window import Window


@pytest.fixture(scope="module")
def qt():
    with pytest.MonkeyPatch.context() as env:
        env.setenv("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication(["redesign-tests"])
        assert app.platformName() == "offscreen"
        setup(app)
        yield app


@pytest.fixture
def w(qt, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _, title, msg: warnings.append(msg))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    window = Window()
    window.resize(1120, 690)
    window.show()
    qt.processEvents()
    try:
        yield window
        assert not warnings
    finally:
        window.dirty = False
        window.close()
        window.deleteLater()
        qt.processEvents()


def click(widget):
    assert widget.isVisible() and widget.isEnabled()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def focus(widget):
    widget.setFocus()
    QApplication.processEvents()
    assert widget.hasFocus()


def parts(n):
    return [Part(str(i), f"零件{i}", rectangle(30, 20)) for i in range(n)]


def load_pair(w):
    items = parts(2)
    items[1].angles = (0,)
    w.reset(Project(160, 100, parts=items), Plan(0, [
        Placement("0", 1, 1, 20, 30, 0), Placement("1", 1, 1, 100, 30, 0)
    ]))
    QApplication.processEvents()


def test_fit_and_query(w):
    w.reset(Project(parts=parts(25)))
    for target in (w.canvas, w.batch_panel.view):
        focus(target)
        w.canvas.zoom_by(2)
        assert w.canvas.zoom == 2
        QTest.keyClick(target, Qt.Key.Key_F)
        assert w.canvas.zoom == 1
    query = w.batch_panel.query
    focus(query)
    w.canvas.zoom_by(2)
    for text in ("front", "FBR2"):
        query.clear()
        QTest.keyClicks(query, text)
        assert query.text() == text
        assert w.canvas.zoom == 2


def test_selection_rotation_lock_and_stale(w):
    load_pair(w)
    key = ("0", 1)
    w.pick(key)
    controls = (w.position_btn, w.lock_btn, w.rotate_btn)
    assert all(b.isEnabled() for b in controls)
    assert w.sel_badge.isVisible() and "A1" in w.sel_badge.text()
    assert "0°" in w.sel_badge.text()
    click(w.rotate_btn)
    assert w.item_for(key).angle == 90 and not validate(w.project, w.plan)
    focus(w.canvas)
    QTest.keyClick(w.canvas, Qt.Key.Key_R)
    assert w.item_for(key).angle == 180 and "180°" in w.sel_badge.text()
    assert not validate(w.project, w.plan)
    click(w.lock_btn)
    assert key in w.locks and not w.rotate_btn.isEnabled()
    assert w.lock_btn.text() == "解锁" and "已锁定" in w.sel_badge.text()
    focus(w.canvas)
    QTest.keyClick(w.canvas, Qt.Key.Key_R)
    assert w.item_for(key).angle == 180
    QTest.keyClick(w.canvas, Qt.Key.Key_L)
    assert key not in w.locks and w.rotate_btn.isEnabled()
    w.pick(("1", 1))
    assert not w.rotate_btn.isEnabled() and "一个角度" in w.rotate_btn.toolTip()
    w.pick(key)
    w.quantity("0", 2)
    assert not w.current and w.canvas.stale
    w.pick(key)
    assert not any(b.isEnabled() for b in controls)
    assert not w.sel_badge.isVisible()
    for cmd in ("rotate", "lock"):
        w.item_action(cmd, key)
        assert not w.locks and w.plan.placements[0].angle == 180


def test_context_selection_and_hover(w, monkeypatch):
    load_pair(w)
    board = w.canvas
    seen = []

    def inspect(menu, *args):
        action = next(a for a in menu.actions() if a.text() == "旋转到下一允许角度")
        seen.append((board.selected, action.isEnabled()))

    class TestMenu(QMenu):
        exec = inspect

    monkeypatch.setattr(canvas, "QMenu", TestMenu)
    assert not board.stale
    for uid, x, locked in (("0", 35, False), ("0", 35, True), ("1", 115, False)):
        key = (uid, 1)
        if locked:
            w.item_action("lock", key)
        w.pick(None)
        pos = board.point((x, 40)).toPoint()
        QTest.mouseMove(board, QPoint(2, 2))
        QTest.mouseMove(board, pos)
        expected = Qt.CursorShape.ArrowCursor if locked else Qt.CursorShape.OpenHandCursor
        assert board.cursor().shape() == expected
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, board.mapToGlobal(pos))
        QApplication.sendEvent(board, event)
        assert seen.pop() == (key, not locked and uid == "0")


def test_cursor_coordinates(w):
    load_pair(w)
    board = w.canvas
    positions = []
    board.cursorMoved.connect(positions.append)
    QTest.mouseMove(board, QPoint(3, 3))
    QTest.mouseMove(board, board.point((80, 50)).toPoint())
    assert positions[-1] == pytest.approx((80, 50), abs=1)
    assert all(t in w.coordinates.text() for t in ("X ", "Y ", "mm"))
    QApplication.sendEvent(board, QEvent(QEvent.Type.Leave))
    assert positions[-1] is None and w.coordinates.text().split("|")[0].strip() == "单位  mm"


def wait_for_scroll(w):
    bar = w.list_scroll.verticalScrollBar()
    deadline = monotonic() + 1
    while not bar.maximum() and monotonic() < deadline:
        QTest.qWait(10)
    assert bar.maximum() > 0


def test_scroll_and_navigation(w):
    project = Project(sheets=3, parts=parts(20))
    plan = Plan(0, [Placement(str(i), 1, 1, 10 + 40*(i%4), 10 + 30*(i//4), 0)
                    for i in range(20)])
    w.reset(project, plan)
    QApplication.processEvents()
    wait_for_scroll(w)
    bar = w.list_scroll.verticalScrollBar()
    bar.setValue(0)
    card = w.card_map["19"]
    viewport = w.list_scroll.viewport()
    assert card.mapTo(viewport, QPoint()).y() >= viewport.height()
    w.pick(("19", 1))
    assert bar.value() > 0
    assert viewport.rect().contains(card.mapTo(viewport, card.rect().center()))
    for step, index in [(-1, 0), (1, 1), (1, 2), (1, 2), (-1, 1)]:
        w.go_sheet(step)
        assert w.pages.count() == 3 and w.pages.currentIndex() == index
        assert w.sheet == index + 1


def render(widget):
    widget.show()
    QApplication.processEvents()
    widget.repaint()
    image = widget.grab().toImage()
    assert not image.isNull()
    return image


@pytest.mark.parametrize("kind", ["rect", "L", "T", "holes", "photo"])
def test_live_preview(w, kind):
    if kind in ("holes", "photo"):
        part = parts(1)[0]
        if kind == "holes":
            part.holes = [[(5, 5), (5, 10), (10, 10), (10, 5)]]
        else:
            buf = BytesIO()
            Image.new("RGB", (32, 18), "red").save(buf, "PNG")
            part.asset = "sample.png"
            w.project.assets[part.asset] = buf.getvalue()
        d = PartDialog(w, part)
    else:
        d = PartDialog(w, shape=kind)
    d.show()
    before = render(d.preview)
    d.w.setValue(d.w.value() + 10)
    assert render(d.preview) != before
    if kind == "photo":
        assert not d.preview.source.isNull()
    if kind == "holes":
        assert len(d.contours()[1]) == 1
    if kind == "rect":
        for label, angles in [("仅 0°", {0}), ("0°/180°", {0, 180}), ("四向", {0, 90, 180, 270})]:
            click(next(b for b in d.findChildren(QPushButton) if b.text() == label))
            assert {a for a, box in d.angles.items() if box.isChecked()} == angles
    d.close()


@pytest.mark.parametrize("shape", ["L", "T"])
@pytest.mark.parametrize("arm,limit,error", [
    ("stem", "w", "竖臂宽需小于总宽"), ("flange", "h", "横臂高需小于总高")
])
def test_invalid_arms(w, monkeypatch, shape, arm, limit, error):
    drawn, warnings = [], []

    class RecordingPainter(QPainter):
        def drawText(self, *args):
            drawn.extend(arg for arg in args if isinstance(arg, str))
            return super().drawText(*args)

    monkeypatch.setattr(dialogs, "QPainter", RecordingPainter)
    monkeypatch.setattr(QMessageBox, "warning", lambda _, title, msg: warnings.append(msg))
    d = PartDialog(w, shape=shape)
    d.show()
    for excess in (0, 1):
        getattr(d, arm).setValue(getattr(d, limit).value() + excess)
        drawn.clear()
        render(d.preview)
        assert error in drawn
        d.accept()
        assert warnings.pop() == error
        assert d.isVisible() and d.result() == QDialog.DialogCode.Rejected
    d.close()


def test_missing_location(w, monkeypatch):
    project = Project(parts=parts(18))
    missing = [Missing(p.uid, 1, "空间不足") for p in reversed(project.parts)]
    w.reset(project, Plan(0, unplaced=missing))
    QApplication.processEvents()
    wait_for_scroll(w)
    assert MissingDialog(w, project, []).selected_uid() is None
    d = MissingDialog(w, project, missing)
    assert d.table.currentRow() == 0 and d.selected_uid() == "17"
    w.list_scroll.verticalScrollBar().setValue(0)
    monkeypatch.setattr(MissingDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    w.show_missing()
    assert w.card_map["17"].property("active")
    assert w.list_scroll.verticalScrollBar().value() > 0


def test_help(w):
    d = HelpDialog(w, "v0.2.0")
    render(d)
    assert d.objectName() == "chrome"
    assert any("v0.2.0" in label.text() for label in d.findChildren(QLabel))
    assert len(d.findChildren(QFrame, "sectionCard")) == 3
    d.close()


def test_progress_and_usage(w, tmp_path):
    load_pair(w)
    assert w.current and w.usage_bar.value() > 0
    bar = w.solve_progress
    assert not bar.isVisible()
    w.running(True)
    assert bar.isVisible() and (bar.minimum(), bar.maximum()) == (0, 0)
    (tmp_path / "progress.txt").write_text("2 5 10 20", encoding="ascii")
    w.job = SimpleNamespace(folder=tmp_path, started_at=monotonic())
    try:
        w.tick()
        assert (bar.minimum(), bar.maximum(), bar.value()) == (0, 5, 2)
    finally:
        w.job = None
        w.running(False)
    assert not bar.isVisible() and (bar.minimum(), bar.maximum(), bar.value()) == (0, 100, 0)
    w.quantity("0", 2)
    assert not w.current and w.usage_bar.value() == 0
    w.reset(Project())
    assert w.usage_bar.value() == 0


@pytest.mark.parametrize("width,height", [(1000, 630), (1120, 690), (1360, 850)])
def test_responsive_workspace(w, width, height):
    w.reset(*examples.elbow())
    w.resize(width, height)
    QApplication.processEvents()
    assert (w.width(), w.height()) == (width, height)
    assert w.kpis[2].text() == "344"
    header = w.findChild(QWidget, "top")
    buttons = header.findChildren(QPushButton)
    assert len(buttons) >= 6
    groups = w.findChildren(QWidget, "toolbarGroup")
    cards = w.findChildren(QWidget, "kpiCard")
    assert len(groups) == 3 and len(cards) == 4
    for widget in [header, *buttons, *groups, *cards, *w.kpis, w.canvas, w.run_btn,
                   w.export_btn, w.prev_btn, w.next_btn, w.pages, w.position_btn,
                   w.rotate_btn, w.lock_btn, w.list_scroll, w.usage_bar]:
        assert widget.isVisible() and not widget.visibleRegion().isEmpty(), widget.objectName()
        assert widget.width() > 0 and widget.height() > 0
    for widget in groups + cards + buttons:
        assert widget.width() >= 20 and widget.height() >= 20


def test_audit_regressions(w):
    # 1. Corrupt photo asset falls back cleanly without raising inside QPainter.
    bad = Part("bad", "坏图", rectangle(20, 20), asset="bad.png")
    pix = canvas.photo(bad, {"bad.png": b"not-an-image"})
    assert not pix.isNull()
    thumb = canvas.thumbnail(bad, {"bad.png": b"not-an-image"}, 0, 34)
    assert not thumb.isNull()

    # 2. Locked part disables PositionDialog fields while checked and place() rejects moves.
    load_pair(w)
    key = ("0", 1)
    old = w.item_for(key)
    w.item_action("lock", key)
    dlg = PositionDialog(w, w.project, w.project.by_id()["0"], old, True)
    assert all(not f.isEnabled() for f in (dlg.sheet, dlg.x, dlg.y, dlg.angle))
    dlg.lock.setChecked(False)
    assert all(f.isEnabled() for f in (dlg.sheet, dlg.x, dlg.y, dlg.angle))
    dlg.close()
    assert not w.place(old, replace(old, x=old.x + 5), True)
    assert w.item_for(key) == old and key in w.locks

    # 3. Minimum window 1000x630 keeps locked selection badge unclipped.
    w.resize(1000, 630)
    w.pick(key)
    QApplication.processEvents()
    assert w.sel_badge.isVisible() and "已锁定" in w.sel_badge.text()
    assert w.sel_badge.width() >= w.sel_badge.sizeHint().width()

    # 4. Undoing back to clean saved snapshot clears dirty and hides dirty_dot.
    w.reset(*examples.elbow())
    assert not w.dirty and not w.dirty_dot.isVisible()
    w.quantity(w.project.parts[0].uid, 3)
    assert w.dirty and w.dirty_dot.isVisible()
    w.undo()
    assert not w.dirty and not w.dirty_dot.isVisible()

    # 5. set_data() and escape() clear stale hover, tooltip, drag, and offset.
    w.canvas.hover = ("L", 1)
    w.canvas.setToolTip("旧提示")
    w.canvas.drag = "part"
    w.canvas.offset = QPoint(12, 8)
    w.escape()
    assert w.canvas.hover is None and not w.canvas.toolTip()
    assert w.canvas.drag is None and w.canvas.offset.isNull()
    w.canvas.hover = ("L", 1)
    w.canvas.setToolTip("旧提示")
    w.canvas.drag = "part"
    w.canvas.offset = QPoint(9, 4)
    w.reset(*examples.demo())
    assert w.canvas.hover is None and not w.canvas.toolTip()
    assert w.canvas.drag is None and w.canvas.offset.isNull()


def test_hole_nesting_checkbox_and_arbitrary_angle_dialogs(w):
    from nesting.batch_ui import _BatchDialog

    part = Part("A", "框", rectangle(50, 50), holes=[[(5, 5), (45, 5), (45, 45), (5, 45)]])
    w.reset(Project(100, 100, parts=[part]), Plan(0, [Placement("A", 1, 1, 20, 20, 0)]))

    def check_mode(enabled):
        assert w.hole_nest_box.isChecked() is enabled
        assert w.project.allow_hole_nesting is enabled
        assert ("允许孔内套料" if enabled else "禁止套孔") in w.detail_note.text()
        assert bool(w.current) is enabled
        assert w.canvas.stale is not enabled

    check_mode(True)
    w.hole_nest_box.click()
    check_mode(False)
    w.undo()
    check_mode(True)
    w.redo()
    check_mode(False)

    def preset(dialog, label):
        next(b for b in dialog.findChildren(QPushButton) if b.text() == label).click()

    single = PartDialog(w, part)
    def angles():
        return dialogs.parse_angles(single.angles, single.custom_angles.text())

    for label, step in (("八向 45°", 45), ("二十四向 15°", 15)):
        preset(single, label)
        assert angles() == tuple(range(0, 360, step))
    single.custom_angles.setText("0, 17, 45, 135")
    assert angles() == (0, 17, 45, 135)
    preset(single, "四向")
    assert single.custom_angles.text() == ""
    assert angles() == (0, 90, 180, 270)

    batch = _BatchDialog(w, 2, 0)
    batch.use_angles.click()
    assert tuple(batch.angles) == (0, 90, 180, 270)
    preset(batch, "八向 45°")
    assert batch.changes()["angles"] == tuple(range(0, 360, 45))
    batch.custom_angles.setText("步进:30")
    assert batch.changes()["angles"] == tuple(range(0, 360, 30))
    batch.angles[90].click()
    assert batch.custom_angles.text() == ""
    assert batch.changes()["angles"] == (0, 180, 270)


def test_angle_parser_labels_and_bitmap_batch_guard(w):
    from nesting.batch_ui import _BatchDialog
    from nesting.dialogs import PartCard

    assert dialogs.parse_angles({}, "步进:15") == tuple(range(0, 360, 15))
    assert dialogs.parse_angles({}, "0, 15°, 30") == (0, 15, 30)
    for bad in (",,,", "步进:1 5", "15°°", "step: 1 5"):
        with pytest.raises(ValueError):
            dialogs.parse_angles({}, bad)

    four_non_cardinal = Part("P1", "四非直角", rectangle(20, 10), angles=(0, 15, 30, 45))
    twelve = Part("P2", "十二向", rectangle(20, 10), angles=tuple(range(0, 360, 30)))
    c1 = PartCard(four_non_cardinal, {}, 0)
    c2 = PartCard(twelve, {}, 1)
    assert any("0°/15°/30°/45°" in (lbl.toolTip() or lbl.text()) for lbl in c1.findChildren(QLabel))
    assert not any("四向" in (lbl.toolTip() or lbl.text()) for lbl in c1.findChildren(QLabel))
    assert any("12 向" in (lbl.toolTip() or lbl.text()) for lbl in c2.findChildren(QLabel))
    c1.close()
    c2.close()

    bmp_batch = _BatchDialog(w, 2, 0, allow_arbitrary=False)
    bmp_batch.use_angles.click()
    assert not bmp_batch.custom_angles.isEnabled()
    assert not bmp_batch.custom_angles.isVisible()
    assert bmp_batch.changes()["angles"] == (0, 90, 180, 270)
    assert not any(b.text() in ("八向 45°", "十二向 30°", "二十四向 15°")
                   for b in bmp_batch.findChildren(QPushButton))
    bmp_batch.close()
