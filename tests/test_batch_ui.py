"""Qt interaction tests for large, mixed orders. No visible desktop windows."""
from dataclasses import replace
import os

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QSpinBox

from nesting.batch_ui import BatchList, _BatchDialog
from nesting.dialogs import Form
from nesting.model import Part, Project, rectangle
from nesting.style import setup


@pytest.fixture(scope="module")
def app():
    old = os.environ.get("QT_QPA_PLATFORM")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    qt = QApplication.instance() or QApplication(["batch-test"])
    setup(qt)
    yield qt
    if old is None:
        os.environ.pop("QT_QPA_PLATFORM", None)
    else:
        os.environ["QT_QPA_PLATFORM"] = old


@pytest.fixture
def panel(app):
    effects = BatchList()
    effects.setFixedSize(265, 585)
    effects.set_active(None)
    parts = [Part(f"P{i:03d}", f"P{i:03d} " + ("角码" if i % 2 else "阶梯板"),
                  rectangle(i+3, 10+i%7), 1+i%4, (0, 180)) for i in range(1,301)]
    effects.set_project(Project(width=2440, height=1220, parts=parts))
    effects.show()
    app.processEvents()
    yield effects
    effects.close()
    effects.deleteLater()
    app.processEvents()


def point(panel, row, x):
    rect = panel.view.visualRect(panel.model.index(row))
    return QPoint(x,rect.center().y())


def click_row(panel, row, x=100, mods=Qt.KeyboardModifier.NoModifier):
    QTest.mouseClick(panel.view.viewport(), Qt.MouseButton.LeftButton, mods, point(panel,row,x))
    QApplication.processEvents()


def test_virtual_list_draws_only_visible_rows_and_locates_across_search(panel):
    assert panel.model.rowCount()==300
    assert 0<len(panel.model.thumbs)<15
    assert not panel.view.findChildren(QSpinBox)
    found = []
    panel.selected.connect(found.append)
    panel.query.setText("p02")
    assert panel.model.rowCount()==10
    panel.order.setCurrentIndex(1)
    keys = panel.model.rows
    assert keys==sorted(keys,key=lambda i:-panel.model.parts[i].area)
    panel.query.setText("p029")
    QTest.keyClick(panel.query, Qt.Key.Key_Return)
    assert found==["P029"] and panel.model.active=="P029"
    panel.order.setCurrentIndex(0)
    panel.set_active("P300")
    QApplication.processEvents()
    assert not panel.query.text()
    assert panel.view.viewport().rect().intersects(panel.view.visualRect(panel.model.index(299)))
    assert found==["P029"]  # Canvas focus must not recursively select itself.
    panel.query.setText("找不到的零件")
    assert panel.empty.isVisible() and not panel.all.isEnabled()
    panel.query.clear()
    assert panel.view.isVisible() and panel.all.isEnabled()


def test_batch_range_filter_angle_and_quantity_preserve_input_order(panel, monkeypatch):
    result = []
    panel.batch_changed.connect(result.append)
    origin = panel.model.parts
    click_row(panel, 0, 18)
    click_row(panel, 3, 18, Qt.KeyboardModifier.ShiftModifier)
    assert panel.model.checked == {"P001","P002","P003","P004"}
    panel.query.setText("角码")
    QTest.mouseClick(panel.all,Qt.MouseButton.LeftButton)
    assert len(panel.model.checked)==152
    assert panel.batch.isEnabled()
    panel.order.setCurrentIndex(3)

    def handle(dialog):
        assert not dialog.apply.isEnabled()
        dialog.use_qty.click()
        dialog.qty.setValue(13)
        dialog.use_angles.click()
        for box in dialog.angles.values():
            box.setChecked(False)
        assert not dialog.apply.isEnabled()
        dialog.angles[90].setChecked(True)
        dialog.angles[270].setChecked(True)
        assert dialog.apply.isEnabled()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(_BatchDialog, "exec", handle)
    QTest.mouseClick(panel.batch,Qt.MouseButton.LeftButton)
    updated, = result
    assert len(updated)==300 and [p.uid for p in updated]==[p.uid for p in origin]
    assert sum(p.qty==13 and p.angles==(90,270) for p in updated)==152
    assert all(p.qty!=13 for p in origin)
    assert not panel.model.checked and not panel.batch.isEnabled()
    panel.set_project(Project(parts=updated))
    assert panel.query.text()=="角码" and panel.model.rowCount()==150
    panel.view.setFocus()
    QTest.keyClick(panel.view, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    assert len(panel.model.checked)==150
    panel.clear.click()
    assert not panel.model.checked


def test_individual_pick_quantity_edit_remove_and_reload(panel, monkeypatch):
    selected, changed, edited, removed = [],[],[],[]
    panel.selected.connect(selected.append)
    panel.changed.connect(lambda uid,qty:changed.append((uid,qty)))
    panel.edit.connect(edited.append)
    panel.remove.connect(removed.append)
    click_row(panel, 1)
    assert selected==["P002"] and panel.model.active=="P002"
    QTest.mouseDClick(panel.view.viewport(), Qt.MouseButton.LeftButton, pos=point(panel,1,100))
    assert edited==["P002"]

    def quantity(dialog):
        dialog.findChild(QSpinBox).setValue(57)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(Form,"exec",quantity)
    click_row(panel, 2, panel.view.viewport().width()-30)
    assert changed==[("P003",57)] and selected==["P002"]
    def choose_remove():
        popup = QApplication.activePopupWidget()
        if popup:
            popup.actions()[-1].trigger()
            popup.close()
    tick = QTimer(panel)
    tick.timeout.connect(choose_remove)
    tick.start(15)
    panel._menu(point(panel, 4, 100))
    tick.stop()
    assert removed==["P005"]
    panel.query.setText("角码")
    panel.all.click()
    new = [replace(p,uid=f"next-{i}") for i,p in enumerate(panel.model.parts[:30])]
    panel.set_project(Project(parts=new))
    assert panel.model.rowCount()==30 and not panel.model.checked
    assert panel.model.active is None and not panel.query.text()
