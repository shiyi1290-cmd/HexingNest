"""Virtual parts list. A checked set for batch work is independent of the canvas focus."""
from dataclasses import replace

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QLineEdit,
                               QListView, QMenu, QPushButton, QStyledItemDelegate,
                               QStyle, QWidget)
from .canvas import thumbnail
from .dialogs import Form, angle_presets, parse_angles
from .style import button, column, fmt, font, label, letter, line, number, row, svg_pix


class _Parts(QAbstractListModel):
    """Rows are original input indices, never sorted copies of the underlying parts."""
    def __init__(self, parent):
        super().__init__(parent)
        self.parts = []
        self.rows = []
        self.search_text = []
        self.row_for = {}
        self.thumbs = {}
        self.checked = set()
        self.active = None
        self.assets = {}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return
        i = self.rows[index.row()]
        part = self.parts[i]
        if role == Qt.ItemDataRole.DisplayRole:
            return self.names[i]
        if role == Qt.ItemDataRole.UserRole:
            return part.uid
        if role == Qt.ItemDataRole.ToolTipRole:
            angles = " / ".join(f"{a}°" for a in part.angles)
            return (f"{part.name}   ·   {part.uid}\n{self.dims[i]}   ·   {part.qty} 件"
                    f"\n允许角度：{angles}\n单击定位，双击编辑，右键查看更多操作")

    def update_parts(self, project):
        previous = {p.uid for p in self.parts}
        next_ids = {p.uid for p in project.parts}
        self.checked.intersection_update(next_ids)
        if self.active not in next_ids:
            self.active = None
        if self.assets is not project.assets:
            self.thumbs.clear()
        else:
            self.thumbs = {i: pix for i, pix in self.thumbs.items()
                           if i < len(project.parts) and project.parts[i] is self.parts[i]}
        self.parts, self.assets = project.parts, project.assets
        self.names, self.dims, self.search_text = [], [], []
        for i, part in enumerate(self.parts):
            code = letter(i)
            name = part.name.strip()
            tag, _, suffix = name.partition(" ")
            if tag == code:
                full = name
            elif suffix and code.startswith("P") and tag == f"P{i+1:03d}":
                full = f"{code}  {suffix}"
            else:
                full = f"{code}  {name}"
            self.names.append(full)
            self.dims.append(f"{fmt(part.width)} × {fmt(part.height)} mm")
            self.search_text.append(f"{code} {part.uid} {name}".casefold())
        return not previous.isdisjoint(next_ids)

    def filter(self, value, order):
        words = value.casefold().split()
        visible = [i for i, text in enumerate(self.search_text) if all(w in text for w in words)]
        if order in (1, 2):
            visible.sort(key=lambda i: self.parts[i].area, reverse=order == 1)
        elif order in (3, 4):
            visible.sort(key=lambda i: max(self.parts[i].width, self.parts[i].height),
                         reverse=order == 3)
        self.beginResetModel()
        self.rows = visible
        self.row_for = {self.parts[i].uid: pos for pos, i in enumerate(visible)}
        self.endResetModel()


class _DrawPart(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(210, 57)

    @staticmethod
    def qty_rect(rect):
        return QRect(rect.right()-54, rect.center().y()-12, 46, 24)

    def paint(self, painter, option, index):
        m = index.model()
        i = m.rows[index.row()]
        part = m.parts[i]
        active, checked = part.uid == m.active, part.uid in m.checked
        r = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if active or checked or option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(r, QColor("#e4f6f2" if active else "#f2faf8" if checked else "#f4f7fa"))
        if active:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#0a877a"))
            painter.drawRoundedRect(QRectF(r.left(), r.top()+5, 3.5, r.height()-10), 1.75, 1.75)
        mid = r.center().y()
        tick = QRectF(r.x()+13.5, mid-6.5, 13, 13)
        painter.setBrush(QColor("#087e73" if checked else "#ffffff"))
        painter.setPen(QPen(QColor("#087e73" if checked else "#b7c7d2"), 1))
        painter.drawRoundedRect(tick, 3, 3)
        if checked:
            painter.setPen(QPen(QColor("white"), 1.8, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            x = r.x()+13
            painter.drawLine(QPointF(x+3.2, mid), QPointF(x+6, mid+2.8))
            painter.drawLine(QPointF(x+6, mid+2.8), QPointF(x+10.8, mid-2.8))
        if i not in m.thumbs:
            m.thumbs[i] = thumbnail(part, m.assets, i, 34)
        painter.setBrush(QColor("#f4f8fb"))
        painter.setPen(QPen(QColor("#e2ebf1"), 1))
        painter.drawRoundedRect(QRectF(r.left()+32.5, mid-18.5, 37, 37), 6, 6)
        painter.drawPixmap(r.left()+34, mid-17, m.thumbs[i])
        qty = self.qty_rect(r)
        painter.setPen(QPen(QColor("#b5dfd8" if active else "#cde5e0" if checked else "#dbe4eb"), 1))
        painter.setBrush(QColor("#c9ebe6" if active else "#e4f4f1" if checked else "#edf2f6"))
        painter.drawRoundedRect(QRectF(qty).adjusted(.5, .5, -.5, -.5), 5, 5)
        painter.setFont(font(11, True))
        painter.setPen(QColor("#075f58" if active else "#0b6c63" if checked else "#445f71"))
        painter.drawText(qty, Qt.AlignmentFlag.AlignCenter, f"×{part.qty}")
        dims = m.dims[i] + (f" · {len(part.holes)}孔" if part.holes else "")
        for text, y, width, size, color, bold in (
                (m.names[i], mid-20, r.width()-134, 13, "#183449", True),
                (dims, mid, r.width()-134, 11, "#5e7587", False)):
            painter.setFont(font(size, bold))
            painter.setPen(QColor(color))
            text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, width)
            painter.drawText(QRect(r.x()+75, y, width, 20), Qt.AlignmentFlag.AlignVCenter, text)
        painter.setPen(QPen(QColor("#e8eef3"), 1))
        painter.drawLine(QPointF(r.left()+12, r.bottom()-0.5), QPointF(r.right()-8, r.bottom()-0.5))
        painter.restore()


class _List(QListView):
    toggle = Signal(str, bool)
    quantity = Signal(str)
    check_all = Signal()
    locate = Signal(str)
    edit_part = Signal(str)

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        index = self.indexAt(pos)
        if index.isValid() and event.button() == Qt.MouseButton.LeftButton:
            mods = event.modifiers()
            uid = index.data(Qt.ItemDataRole.UserRole)
            if pos.x() - self.visualRect(index).left() < 32 or mods & (
                    Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
                self.toggle.emit(uid, bool(mods & Qt.KeyboardModifier.ShiftModifier))
                return
            if _DrawPart.qty_rect(self.visualRect(index)).contains(pos):
                self.quantity.emit(uid)
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        index = self.currentIndex()
        if key == Qt.Key.Key_A and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.check_all.emit()
            return
        if index.isValid():
            uid = index.data(Qt.ItemDataRole.UserRole)
            if key == Qt.Key.Key_Space:
                self.toggle.emit(uid, False)
                return
            if key in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and event.modifiers() == Qt.KeyboardModifier.NoModifier:
                self.edit_part.emit(uid)
                return
        super().keyPressEvent(event)
        current = self.currentIndex()
        if current.isValid() and index != current:
            self.locate.emit(current.data(Qt.ItemDataRole.UserRole))


class _BatchDialog(Form):
    def __init__(self, parent, count, hidden, *, allow_arbitrary=True):
        super().__init__(parent, f"批量设置 · {count} 种零件")
        self.allow_arbitrary = allow_arbitrary
        self.use_qty = QCheckBox("统一数量")
        self.qty = number(1, 1, 10000, True)
        self.qty.setEnabled(False)
        self.use_qty.toggled.connect(self.qty.setEnabled)
        self.form.addRow(self.use_qty, self.qty)
        self.use_angles = QCheckBox("统一角度")
        self.angles = {}
        angles = row(gap=9)
        for a in (0, 90, 180, 270):
            self.angles[a] = box = QCheckBox(f"{a}°")
            box.setEnabled(False)
            box.setChecked(True)
            self.use_angles.toggled.connect(box.setEnabled)
            box.toggled.connect(self.update_apply)
            angles.addWidget(box)
        self.form.addRow(self.use_angles, angles)
        self.custom_angles = QLineEdit()
        self.custom_angles.setPlaceholderText(
            "任意角度，如 0, 15, 30, 45 或 步进:15" if allow_arbitrary
            else "含位图零件，仅支持 0°/90°/180°/270°")
        self.custom_angles.setEnabled(False)
        if allow_arbitrary:
            self.use_angles.toggled.connect(self.custom_angles.setEnabled)
            self.custom_angles.textChanged.connect(self.update_apply)
            for box in self.angles.values():
                box.clicked.connect(lambda checked=False: self.custom_angles.clear())
            self.form.addRow("自定义角度", self.custom_angles)
        else:
            self.custom_angles.hide()
        self.form.addRow("", angle_presets(self.angles, self.use_angles, self.update_apply,
                                           custom=self.custom_angles if allow_arbitrary else None,
                                           allow_arbitrary=allow_arbitrary))
        hint = ("只修改勾选的字段，其余设置保持不变。矢量件支持 0°–359° 任意整数角度。"
                if allow_arbitrary else
                "只修改勾选的字段，其余设置保持不变。所选包含位图零件，仅支持 0°/90°/180°/270° 四个直角方向。")
        if hidden:
            hint += f"已选范围包含筛选后暂时隐藏的 {hidden} 种零件。"
        self.finish("应用", hint)
        self.apply = next(b for b in self.findChildren(QPushButton) if b.isDefault())
        self.use_qty.toggled.connect(self.update_apply)
        self.use_angles.toggled.connect(self.update_apply)
        self.update_apply()

    def update_apply(self):
        has_qty = self.use_qty.isChecked()
        has_angles = self.use_angles.isChecked()
        angles_ok = True
        if has_angles:
            try:
                text = self.custom_angles.text() if self.allow_arbitrary else ""
                angles_ok = bool(parse_angles(self.angles, text))
            except ValueError:
                angles_ok = False
        self.apply.setEnabled((has_qty or has_angles) and angles_ok)

    def changes(self):
        values = {}
        if self.use_qty.isChecked():
            values["qty"] = self.qty.value()
        if self.use_angles.isChecked():
            text = self.custom_angles.text() if self.allow_arbitrary else ""
            values["angles"] = parse_angles(self.angles, text)
        return values


class BatchList(QWidget):
    selected = Signal(str)
    edit = Signal(str)
    remove = Signal(str)
    changed = Signal(str, int)
    batch_changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.model = _Parts(self)
        self.anchor = None
        self.query = QLineEdit()
        self.query.setPlaceholderText("搜索名称或编号  ·  Ctrl+F")
        self.query.setClearButtonEnabled(True)
        self.query.setAccessibleName("搜索零件")
        search = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M16 16l5 5" stroke="#738797" stroke-width="2"/><circle cx="10" cy="10" r="7" fill="none" stroke="#738797" stroke-width="2"/></svg>'
        self.query.addAction(QIcon(svg_pix(search, 32)), QLineEdit.ActionPosition.LeadingPosition)
        self.query.returnPressed.connect(self._locate_first)
        self.query.textChanged.connect(self._filter)
        shortcut = QShortcut("Ctrl+F", self)
        shortcut.activated.connect(self.query.setFocus)
        shortcut.activated.connect(self.query.selectAll)
        panel = column(self, 0)
        header = column(gap=5, margin=(12, 0, 12, 5))
        header.addWidget(self.query)
        tools = row(gap=5)
        self.all = QCheckBox("全选")
        self.all.setToolTip("勾选或取消当前筛选结果；按住 Shift 可连续勾选")
        self.all.clicked.connect(self._toggle_visible)
        tools.addWidget(self.all)
        self.count = label("", "muted")
        tools.addWidget(self.count)
        tools.addStretch()
        self.order = QComboBox()
        self.order.setAccessibleName("清单排序")
        self.order.addItems(["编号顺序", "面积从大到小", "面积从小到大", "长边从长到短", "长边从短到长"])
        self.order.setFixedWidth(114)
        self.order.setStyleSheet("QComboBox {min-height:26px; font-size:12px; padding:0 5px;}")
        self.order.currentIndexChanged.connect(self._filter)
        tools.addWidget(self.order)
        header.addLayout(tools)
        panel.addLayout(header)
        panel.addWidget(line())
        self.view = _List()
        self.view.setAccessibleName("零件清单")
        self.view.setMouseTracking(True)
        self.view.setUniformItemSizes(True)
        self.view.setItemDelegate(_DrawPart(self.view))
        self.view.setModel(self.model)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setStyleSheet("QListView {background:white; border:0; outline:none;}")
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        self.view.clicked.connect(lambda idx: self._locate(idx.data(Qt.ItemDataRole.UserRole)))
        self.view.doubleClicked.connect(lambda idx: self.edit.emit(idx.data(Qt.ItemDataRole.UserRole)))
        self.view.locate.connect(self._locate)
        self.view.edit_part.connect(self.edit)
        self.view.toggle.connect(self._toggle)
        self.view.check_all.connect(self._toggle_visible)
        self.view.quantity.connect(self._quantity)
        self.empty = label("没有匹配的零件", "muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.hide()
        panel.addWidget(self.view, 1)
        panel.addWidget(self.empty, 1)
        self.footer = QWidget()
        self.footer.setObjectName("batchFooter")
        self.footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._footer_active = None
        actions = row(self.footer, gap=4, margin=(12, 7, 12, 7))
        self.summary = label("勾选后批量修改", "muted")
        self.clear = button("清空", callback=self._clear, role="link", tip="取消所有勾选")
        self.clear.hide()
        self.batch = button("批量设置", callback=self._batch, role="outline")
        self.batch.setEnabled(False)
        actions.addWidget(self.summary)
        actions.addStretch()
        actions.addWidget(self.clear)
        actions.addWidget(self.batch)
        panel.addWidget(self.footer)

    def set_project(self, project):
        if project.parts is self.model.parts and project.assets is self.model.assets:
            return
        same_order = self.model.update_parts(project)
        if not same_order:
            self.query.clear()
            self.order.setCurrentIndex(0)
        self._filter()

    def set_active(self, uid):
        if uid and uid not in self.model.row_for:
            self.query.clear()
        self.model.active = uid
        if uid in self.model.row_for:
            idx = self.model.index(self.model.row_for[uid])
            self.view.setCurrentIndex(idx)
            self.view.scrollTo(idx, QAbstractItemView.ScrollHint.EnsureVisible)
        self.view.viewport().update()

    def _locate(self, uid):
        self.set_active(uid)
        self.selected.emit(uid)

    def _locate_first(self):
        if self.model.rows:
            keyword = self.query.text().strip().casefold()
            exact = next((i for i in self.model.rows if keyword in
                          (self.model.parts[i].uid.casefold(), letter(i).casefold())),
                         self.model.rows[0])
            self._locate(self.model.parts[exact].uid)
            self.view.setFocus()

    def _filter(self):
        self.model.filter(self.query.text(), self.order.currentIndex())
        self.anchor = None
        self.view.setVisible(bool(self.model.rows))
        self.empty.setVisible(not self.model.rows)
        self.view.scrollToTop()
        self._summary()

    def _summary(self):
        shown = self.model.row_for.keys()
        checked = self.model.checked
        n = len(checked)
        count = len(shown & checked)
        self.count.setText(f"{len(shown)} 种")
        state = Qt.CheckState.Unchecked if not count else (
            Qt.CheckState.Checked if count == len(shown) else Qt.CheckState.PartiallyChecked)
        self.all.setCheckState(state)
        self.all.setEnabled(bool(shown))
        self.clear.setVisible(bool(n))
        self.batch.setEnabled(bool(n))
        self.summary.setStyleSheet("color:#07635b; font-weight:600; background:transparent;" if n else
                                   "color:#62788a; font-weight:400; background:transparent;")
        active_footer = bool(n)
        if self._footer_active is not active_footer:
            self._footer_active = active_footer
            self.footer.setStyleSheet(
                "QWidget#batchFooter {background:#edf8f6; border-top:1px solid #c8e5e0;}"
                if active_footer else
                "QWidget#batchFooter {background:#f7fafc; border-top:1px solid #dce5ec;}"
            )
        role = "tinted" if n else "outline"
        if self.batch.objectName() != role:
            self.batch.setObjectName(role)
            style = self.batch.style()
            style.unpolish(self.batch)
            style.polish(self.batch)
            self.batch.update()
        self.summary.setText(f"已选 {n} 种" if n else "勾选后批量修改")
        self.view.viewport().update()

    def _toggle_visible(self):
        visible = self.model.row_for.keys()
        checked = self.model.checked
        if visible <= checked:
            checked.difference_update(visible)
        else:
            checked.update(visible)
        self._summary()

    def _toggle(self, uid, span):
        if uid not in self.model.row_for:
            return
        if span and self.anchor is not None and 0 <= self.anchor < len(self.model.rows):
            start, stop = sorted([self.anchor, self.model.row_for[uid]])
            for i in self.model.rows[start:stop+1]:
                self.model.checked.add(self.model.parts[i].uid)
        else:
            self.model.checked.symmetric_difference_update([uid])
            self.anchor = self.model.row_for[uid]
        self._summary()

    def _clear(self):
        self.model.checked.clear()
        self.anchor = None
        self._summary()

    def _quantity(self, uid):
        if uid not in self.model.row_for:
            return
        part = self.model.parts[self.model.rows[self.model.row_for[uid]]]
        dialog = Form(self, "设置数量")
        qty = number(part.qty, 1, 10000, True)
        dialog.form.addRow("零件", label(part.name[:30]))
        dialog.form.addRow("数量", qty)
        dialog.finish("应用")
        qty.setFocus()
        qty.selectAll()
        if dialog.exec() and qty.value()!=part.qty:
            self.changed.emit(uid, qty.value())

    def _batch(self):
        checked = self.model.checked.copy()
        if not checked:
            return
        has_bitmap = any(p.asset for p in self.model.parts if p.uid in checked)
        dlg = _BatchDialog(self, len(checked), len(checked - self.model.row_for.keys()),
                           allow_arbitrary=not has_bitmap)
        if dlg.exec() and dlg.apply.isEnabled():
            values = dlg.changes()
            parts = [replace(p, **values) if p.uid in checked else p for p in self.model.parts]
            self._clear()
            self.batch_changed.emit(parts)

    def _menu(self, pos):
        idx = self.view.indexAt(pos)
        if not idx.isValid():
            return
        uid = idx.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        menu.addAction("在画布中定位", lambda: self._locate(uid))
        menu.addAction("编辑零件…", lambda: self.edit.emit(uid))
        menu.addAction("修改数量…", lambda: self._quantity(uid))
        menu.addSeparator()
        menu.addAction("移除零件", lambda: self.remove.emit(uid))
        menu.exec(self.view.viewport().mapToGlobal(pos))
        menu.deleteLater()
