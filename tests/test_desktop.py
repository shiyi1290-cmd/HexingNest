"""Exercise the real Qt widgets and solver subprocess without opening desktop windows."""
import os
from pathlib import Path
from time import monotonic

import pytest
from PIL import Image
from pypdf import PdfReader
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox, QPushButton

from nesting.style import setup
from nesting.validation import validate
from nesting.window import Window


@pytest.fixture(scope="module")
def qt():
    previous = os.environ.get("QT_QPA_PLATFORM")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication(["desktop-tests"])
    assert app.platformName() == "offscreen"
    setup(app)
    yield app
    if previous is None:
        os.environ.pop("QT_QPA_PLATFORM", None)
    else:
        os.environ["QT_QPA_PLATFORM"] = previous


@pytest.fixture
def editor(qt, monkeypatch):
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda owner, title, msg: messages.append(msg))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    w = Window()
    w.resize(1120, 690)
    w.show()
    qt.processEvents()
    try:
        yield w
        assert not messages, messages
    finally:
        w.dirty = False
        w.close()
        w.deleteLater()
        qt.processEvents()


def button(parent, name):
    return next(b for b in parent.findChildren(QPushButton)
                if name in (b.toolTip(), b.text().strip()))


def click(widget):
    assert widget.isVisible() and widget.isEnabled()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    QApplication.processEvents()


def type_value(field, text):
    click(field)
    QTest.keyClick(field, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(field, text)
    QTest.keyClick(field, Qt.Key.Key_Return)
    QApplication.processEvents()


def run_solver(w):
    click(w.run_btn)
    deadline = monotonic()+20
    while w.job is not None and monotonic() < deadline:
        QTest.qWait(20)
    assert w.job is None, "solver timeout"
    assert w.current and w.export_btn.isEnabled(), w.note.text()
    assert not validate(w.project, w.plan)


def test_stepper_keyboard_dimensions_and_undo(editor):
    w = editor
    card = w.card_map["a"]
    click(button(card, "增加一件"))
    assert w.project.count == 14 and card.qty.value() == 5
    assert not w.export_btn.isEnabled() and w.canvas.stale
    click(button(card, "减少一件"))
    assert w.project.count == 13 and card.qty.value() == 4
    click(w.u_btn)
    click(w.u_btn)
    assert w.current and w.export_btn.isEnabled()
    type_value(w.fields["width"], "312.5")
    assert w.project.width == 312.5 and not w.current
    click(button(w, "交换宽度和高度"))
    assert (w.project.width, w.project.height) == (190, 312.5)
    click(w.u_btn)
    click(w.u_btn)
    assert w.current and w.project.width == 280


def test_drag_reject_collision_lock_undo_redo_and_measure(editor):
    w, board = editor, editor.canvas
    key = ("e", 1)
    old = w.item_for(key)
    start = board.point((205, 142)).toPoint()

    def drag(a, b):
        QTest.mousePress(board, Qt.MouseButton.LeftButton, pos=a)
        QTest.mouseMove(board, b)
        QTest.mouseRelease(board, Qt.MouseButton.LeftButton, pos=b)
        QApplication.processEvents()

    # The empty strip is on the right. Moving across the board to the left collides.
    drag(start, board.point((148, 142)).toPoint())
    assert w.item_for(key) == old and not w.dirty
    end = start+QPoint(24, 0)
    drag(start, end)
    new = w.item_for(key)
    assert new.x > old.x and new.y == old.y and not validate(w.project, w.plan)
    click(w.u_btn)
    assert w.item_for(key) == old
    click(w.r_btn)
    assert w.item_for(key) == new
    QTest.mouseClick(board, Qt.MouseButton.LeftButton, pos=end)
    click(w.lock_btn)
    assert key in w.locks
    drag(end, start)
    assert w.item_for(key) == new
    click(w.tools["measure"])
    for pt in (start, end):
        QTest.mouseClick(board, Qt.MouseButton.LeftButton, pos=pt)
    assert len(board.tape) == 2
    QTest.keyClick(board, Qt.Key.Key_Escape)
    assert board.mode == "select" and not board.tape


def test_examples_bitmap_pages_save_reopen_and_repack(editor, tmp_path, monkeypatch):
    w = editor
    project = str(tmp_path / "另存项目.nest")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (project, ""))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (project, ""))
    actions = [act for menu in w.findChildren(QMenu) for act in menu.actions()]
    next(act for act in actions if "双 L" in act.text()).trigger()
    assert len(w.plan.placements) == 2 and w.kpis[2].text() == "344"
    next(act for act in actions if "A4 照片" in act.text()).trigger()
    QApplication.processEvents()
    assert w.project.assets and w.canvas.photos and len(w.canvas.entries) == 25
    click(w.next_btn)
    assert w.sheet == 2 and len(w.canvas.entries) == 1
    click(w.prev_btn)
    assert w.sheet == 1
    original = w.project, w.plan
    click(button(w, "保存"))
    assert Path(project).is_file() and not w.dirty
    click(button(w, "新建"))
    assert not w.project.parts and not w.run_btn.isEnabled()
    click(button(w, "打开"))
    assert original == (w.project, w.plan) and w.canvas.photos
    type_value(w.fields["sheets"], "1")
    run_solver(w)
    assert len(w.plan.placements) == 25 and len(w.plan.unplaced) == 1
    assert w.shortage.isVisible()
    click(w.u_btn)
    assert not w.current
    click(w.u_btn)
    assert w.current and original == (w.project, w.plan)


def test_new_import_mixed_cancel_then_export(editor, tmp_path, monkeypatch):
    w = editor
    small = tmp_path / "小卡片.png"
    Image.new("RGB", (100, 100), "#297b71").save(small, dpi=(254, 254))
    large = Path(__file__).resolve().parents[1] / "examples" / "直角件.svg"
    monkeypatch.setattr(QFileDialog, "getOpenFileNames",
                        lambda *a, **k: ([str(small), str(large)], ""))
    click(button(w, "新建"))
    for key, val in (("width", "68"), ("height", "88"), ("margin", "4")):
        type_value(w.fields[key], val)
    click(button(w, "导入图纸"))
    assert w.project.count == 2 and len(w.card_map) == 2
    assert w.project.parts[0].width == 10 and w.project.parts[0].asset
    assert w.project.parts[1].area == 3600
    run_solver(w)
    assert not w.plan.unplaced and w.kpis[2].text() == "1100"
    previous = w.plan
    # Cancel in the same event loop turn so that even a fast worker cannot win a race.
    QTest.mouseClick(w.run_btn, Qt.MouseButton.LeftButton)
    assert w.job is not None and not w.export_btn.isEnabled()
    click(w.run_btn)
    assert w.job is None and w.plan is previous and w.export_btn.isEnabled()
    path = tmp_path / "实际混排.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    next(a for a in w.exports.actions() if a.text().startswith("PDF")).trigger()
    page, = PdfReader(path).pages
    assert len(page.images) == 1
    assert float(page.mediabox.width) * 25.4 / 72 == pytest.approx(68, abs=.01)
