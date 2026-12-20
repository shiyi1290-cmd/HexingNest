import re
from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import Qt, Signal, QSize, QRectF, QPointF
from PySide6.QtWidgets import (QComboBox, QCheckBox, QDialog, QFormLayout, QFrame,
    QLineEdit, QMessageBox, QWidget, QMenu, QSizePolicy, QHBoxLayout)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem, QHeaderView, QGridLayout
from .canvas import thumbnail, photo
from .model import Part, rectangle, normalize
from .style import button, label, column, row, number, fmt, letter, line, font, PALETTE


class Form(QDialog):
    def __init__(self,parent,title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(370)
        self.layout_main = column(self,15,22)
        self.layout_main.addWidget(label(title,"headline"))
        self.form = QFormLayout()
        self.form.setHorizontalSpacing(20)
        self.form.setVerticalSpacing(12)
        self.form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.layout_main.addLayout(self.form)

    def finish(self, ok="确定", hint=""):
        if hint:
            l = label(hint,"hint")
            l.setWordWrap(True)
            self.layout_main.addWidget(l)
        controls = row(gap=10)
        controls.addStretch()
        controls.addWidget(button("取消",callback=self.reject,role="outline"))
        confirm = button(ok,callback=self.accept,role="primary")
        confirm.setDefault(True)
        controls.addWidget(confirm)
        self.layout_main.addLayout(controls)

    def dimensions(self,w,h,locked=False):
        self.w,self.h = number(w),number(h)
        self.form.addRow("宽度  /  mm",self.w)
        self.form.addRow("高度  /  mm",self.h)
        self.link = QCheckBox("保持原始宽高比")
        self.link.setChecked(locked)
        self.form.addRow("",self.link)
        ratio = w/h
        def sync(target,val):
            if self.link.isChecked():
                target.blockSignals(True)
                target.setValue(round(val,2))
                target.blockSignals(False)
        self.w.valueChanged.connect(lambda v:sync(self.h,v/ratio))
        self.h.valueChanged.connect(lambda v:sync(self.w,v*ratio))
        self.link.toggled.connect(lambda _:sync(self.h,self.w.value()/ratio))

    def fit_options(self,fit):
        self.fit = QComboBox()
        self.fit.addItem("等比留白","contain")
        self.fit.addItem("居中裁切","cover")
        self.fit.setCurrentIndex(int(fit=="cover"))
        self.form.addRow("图片适配",self.fit)


class SizeDialog(Form):
    def __init__(self,parent,path,exc):
        super().__init__(parent,"确认实际尺寸")
        self.form.addRow("文件",label(path.name[:32]))
        ratio = exc.ratio
        self.dimensions(100,round(100/ratio,2) if ratio else 100, bool(ratio))
        if path.suffix.lower() in (".png",".jpg",".jpeg"):
            self.fit_options("contain")
        self.finish("按此尺寸导入",f"{exc}。请核对并输入实际毫米数。")
        self.w.setFocus()
        self.w.selectAll()


def parse_angles(boxes, custom_text=""):
    text = (custom_text or "").strip()
    if not text:
        return tuple(a for a, c in boxes.items() if c.isChecked())
    norm = text.replace("：", ":").strip()
    err = "请输入 0°–359° 整数角度（逗号分隔）或“步进:15”。"
    if norm.lower().startswith(("步进", "step")):
        m = re.fullmatch(r"(?:步进|step):?(\d+)°?", norm, re.IGNORECASE)
        if not m:
            raise ValueError(err)
        step = int(m.group(1))
        if not 1 <= step <= 180 or 360 % step != 0:
            raise ValueError("步进角度须为能整除 360 的 1–180 整数（如 15、30、45）。")
        return tuple(range(0, 360, step))
    tokens = [t for t in re.split(r"[,，;\s]+", norm) if t]
    if not tokens:
        raise ValueError(err)
    angles = []
    for tok in tokens:
        m = re.fullmatch(r"(\d+)°?", tok)
        if not m:
            raise ValueError(err)
        a = int(m.group(1))
        if not 0 <= a < 360:
            raise ValueError("角度须为 0–359 之间的整数。")
        if a not in angles:
            angles.append(a)
    return tuple(sorted(angles))


def format_custom_angles(angles):
    vals = sorted(set(angles))
    if all(a in (0, 90, 180, 270) for a in vals):
        return ""
    for step in (45, 30, 15, 10, 5):
        if vals == list(range(0, 360, step)):
            return f"步进:{step}"
    return ", ".join(str(a) for a in vals)


def angle_presets(boxes, enable=None, changed=None, custom=None, allow_arbitrary=True):
    outer = column(gap=5)
    layout = row(gap=5)
    def choose(values, custom_spec=""):
        if custom is not None:
            custom.blockSignals(True)
            custom.setText(custom_spec)
            custom.blockSignals(False)
        for angle, box in boxes.items():
            box.blockSignals(True)
            box.setChecked(angle in values)
            box.blockSignals(False)
        if changed:
            changed()
    for text, values in (("四向", (0,90,180,270)), ("0°/180°", (0,180)), ("仅 0°", (0,))):
        chip = button(text, callback=lambda checked=False, v=values: choose(v, ""), role="chip")
        chip.setAutoDefault(False)
        if enable is not None:
            chip.setEnabled(enable.isChecked())
            enable.toggled.connect(chip.setEnabled)
        layout.addWidget(chip)
    layout.addStretch()
    outer.addLayout(layout)
    if allow_arbitrary and custom is not None:
        extra = row(gap=5)
        for text, step in (("八向 45°", 45), ("十二向 30°", 30), ("二十四向 15°", 15)):
            vals = tuple(range(0, 360, step))
            chip = button(text, callback=lambda checked=False, v=vals, s=step: choose(v, f"步进:{s}"), role="chip")
            chip.setAutoDefault(False)
            if enable is not None:
                chip.setEnabled(enable.isChecked())
                enable.toggled.connect(chip.setEnabled)
            extra.addWidget(chip)
        extra.addStretch()
        outer.addLayout(extra)
    return outer


class _PartPreview(QWidget):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.setFixedHeight(132)
        self.setMinimumWidth(220)
        self.source = None
        for key in ("w", "h", "stem", "flange"):
            field = getattr(dialog, key, None)
            if field is not None:
                field.valueChanged.connect(self.update)
        dialog.link.toggled.connect(self.update)
        part = dialog.part
        if part and part.asset:
            dialog.fit.currentIndexChanged.connect(self.update)
            assets = getattr(getattr(dialog.parent(), "project", None), "assets", {})
            if part.asset in assets:
                # photo applies fit internally; request the uncropped EXIF-oriented ratio.
                from io import BytesIO
                from PIL import Image, UnidentifiedImageError
                try:
                    with Image.open(BytesIO(assets[part.asset])) as image:
                        w, h = image.size
                        if image.getexif().get(274) in (5,6,7,8):
                            w, h = h, w
                    if w > 0 and h > 0:
                        pix = photo(replace(part, points=rectangle(w, h)), assets)
                        self.source = pix if pix and not pix.isNull() else None
                except (OSError, ValueError, UnidentifiedImageError):
                    self.source = None

    def paintEvent(self, event):
        d = self.dialog
        w, h = d.w.value(), d.h.value()
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            frame = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
            p.setBrush(QColor("#f4f8fb"))
            p.setPen(QPen(QColor("#dce6ee"), 1))
            p.drawRoundedRect(frame, 8, 8)

            cx = self.width() / 2
            cy = 55.0
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(frame.adjusted(1, 1, -1, -1), 7, 7)
            p.setClipPath(clip)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#dce6ee"))
            step = 14
            for gx in range(int(frame.left() + step), int(frame.right()), step):
                for gy in range(int(frame.top() + step), int(frame.bottom()), step):
                    p.drawEllipse(QPointF(gx, gy), 0.9, 0.9)
            cross = QPen(QColor("#d8e3eb"), 1, Qt.PenStyle.DashLine)
            cross.setDashPattern([3, 3])
            p.setPen(cross)
            p.drawLine(QPointF(cx, 8), QPointF(cx, 100))
            p.drawLine(QPointF(10, cy), QPointF(self.width() - 10, cy))
            p.restore()

            p.setFont(font(11, True))
            fm = p.fontMetrics()
            fit_combo = getattr(d, "fit", None) if (d.part and d.part.asset) else None
            reserved_left = 7.0
            if fit_combo is not None:
                fit_text = fit_combo.currentText()
                fit_w = fm.horizontalAdvance(fit_text) + 16
                fit_pill = QRectF(7, 104, fit_w, 21)
                p.setBrush(QColor("#eaf2f7"))
                p.setPen(QPen(QColor("#d3e0e8"), 1))
                p.drawRoundedRect(fit_pill, 10.5, 10.5)
                p.setPen(QColor("#405970"))
                p.drawText(fit_pill, Qt.AlignmentFlag.AlignCenter, fit_text)
                reserved_left = fit_w + 15.0

            raw_text = f"{fmt(w)} × {fmt(h)} mm"
            max_pill_w = max(64.0, self.width() - reserved_left - 7.0)
            text = fm.elidedText(raw_text, Qt.TextElideMode.ElideRight, int(max_pill_w - 16))
            width = min(max_pill_w, fm.horizontalAdvance(text) + 16)
            pill = QRectF(self.width() - width - 7, 104, width, 21)
            p.setBrush(QColor("white"))
            p.setPen(QPen(QColor("#d4e1e9"), 1))
            p.drawRoundedRect(pill, 10.5, 10.5)
            p.setPen(QColor("#1b3144"))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

            try:
                points, holes = d.contours()
            except ValueError as error:
                p.setFont(font(12, True))
                efm = p.fontMetrics()
                max_err_w = max(84.0, self.width() - 28.0)
                err_text = efm.elidedText(str(error), Qt.TextElideMode.ElideRight, int(max_err_w - 28))
                badge_w = min(max_err_w, efm.horizontalAdvance(err_text) + 28)
                badge = QRectF(cx - badge_w / 2, cy - 15, badge_w, 30)
                p.setBrush(QColor("#fdf0ed"))
                p.setPen(QPen(QColor("#e8b4aa"), 1))
                p.drawRoundedRect(badge, 15, 15)
                p.setPen(QColor("#b33b27"))
                p.drawText(badge, Qt.AlignmentFlag.AlignCenter, err_text)
                return

            if w <= 0 or h <= 0:
                return
            k = min((self.width() - 36) / w, 84 / h)
            box = QRectF(cx - w * k / 2, cy - h * k / 2, w * k, h * k)
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            for ring in (points, *holes):
                path.addPolygon(QPolygonF([QPointF(box.left() + x * k, box.bottom() - y * k) for x, y in ring]))
                path.closeSubpath()
            has_source = self.source is not None and not self.source.isNull() and self.source.width() > 0 and self.source.height() > 0
            p.fillPath(path, QColor("white" if has_source else "#d5f2ec"))
            if has_source and fit_combo is not None:
                p.save()
                p.setClipPath(path)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                src = QRectF(self.source.rect())
                fit = max if fit_combo.currentData() == "cover" else min
                scale = fit(box.width() / src.width(), box.height() / src.height())
                target = QRectF(0, 0, src.width() * scale, src.height() * scale)
                target.moveCenter(box.center())
                p.drawPixmap(target, self.source, src)
                p.restore()
            pen = QPen(QColor("#0a877a"), 1.5, Qt.PenStyle.SolidLine,
                       Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.strokePath(path, pen)
        finally:
            p.end()


class PartDialog(Form):
    def __init__(self,parent,part=None,shape="rect"):
        super().__init__(parent,"编辑零件" if part else "添加零件")
        self.part = part
        self.shape = shape
        self.name = QLineEdit(part.name if part else {"rect":"矩形件","L":"L 形件","T":"T 形件"}[shape])
        self.name.setMaxLength(128)
        self.form.addRow("零件名称",self.name)
        self.dimensions(part.width if part else 60,part.height if part else (80 if shape=="L" else 40),bool(part))
        if not part and shape != "rect":
            self.stem = number(30 if shape=="L" else 20)
            self.flange = number(40 if shape=="L" else 15)
            self.form.addRow("竖臂宽  /  mm",self.stem)
            self.form.addRow("横臂高  /  mm",self.flange)
        self.qty = number(part.qty if part else 1,1,10000,True)
        self.form.addRow("数量",self.qty)
        self.angles = {}
        r = row(gap=10)
        for a in (0,90,180,270):
            self.angles[a] = c = QCheckBox(str(a)+"°")
            c.setChecked(not part or a in part.angles)
            r.addWidget(c)
        self.form.addRow("允许旋转",r)
        is_bitmap = bool(part and part.asset)
        self.custom_angles = None
        if not is_bitmap:
            self.custom_angles = QLineEdit(format_custom_angles(part.angles) if part else "")
            self.custom_angles.setPlaceholderText("任意角度，如 0, 15, 30, 45 或 步进:15")
            for c in self.angles.values():
                c.clicked.connect(lambda checked=False: self.custom_angles.clear())
            self.form.addRow("自定义角度", self.custom_angles)
        self.form.addRow("", angle_presets(self.angles, custom=self.custom_angles, allow_arbitrary=not is_bitmap))
        if part and part.asset:
            self.fit_options(part.fit)
        self.preview = _PartPreview(self)
        self.layout_main.insertWidget(1,self.preview)
        hint = "按原始方向逆时针旋转。至少选择一个允许角度。"
        if not is_bitmap:
            hint += "矢量件支持 0°–359° 任意整数角度。"
        self.finish("应用" if part else "添加", hint)

    def accept(self):
        name = self.name.text().strip()
        try:
            angles = parse_angles(self.angles, self.custom_angles.text() if self.custom_angles else "")
        except ValueError as error:
            QMessageBox.warning(self,"检查角度",str(error))
            return
        if not name or not angles:
            QMessageBox.warning(self,"检查输入","请填写名称并选择至少一个角度。")
            return
        try:
            pts, holes = self.contours()
        except ValueError as error:
            QMessageBox.warning(self,"检查尺寸",str(error))
            return
        if self.part:
            p = self.part
            self.result_part = replace(p,name=name,points=pts,holes=holes,qty=self.qty.value(),angles=angles,
                                       fit=self.fit.currentData() if p.asset else p.fit)
        else:
            self.result_part = Part(uuid4().hex[:10],name,pts,self.qty.value(),angles)
        super().accept()

    def contours(self):
        w,h = self.w.value(),self.h.value()
        if self.part:
            p = self.part
            sx, sy = w/p.width, h/p.height
            pts = normalize([(x*sx,y*sy) for x,y in p.points])
            holes = [[(round(x*sx,2),round(y*sy,2)) for x,y in ring] for ring in p.holes]
            return pts, holes
        if self.shape == "rect":
            return rectangle(w,h), []
        a,b = self.stem.value(),self.flange.value()
        if a >= w:
            raise ValueError("竖臂宽需小于总宽")
        if b >= h:
            raise ValueError("横臂高需小于总高")
        if self.shape == "L":
            pts = [(0,0),(w,0),(w,b),(a,b),(a,h),(0,h)]
        else:
            l,r = (w-a)/2,(w+a)/2
            pts = [(l,0),(r,0),(r,h-b),(w,h-b),(w,h),(0,h),(0,h-b),(l,h-b)]
        return normalize(pts), []



class PositionDialog(Form):
    def __init__(self,parent,project,part,item,locked):
        super().__init__(parent,"精确定位")
        self.form.addRow("选中零件",label(f"{part.name[:28]}  #{item.copy}"))
        self.sheet = number(item.sheet,1,project.sheets,True)
        self.x,self.y = number(item.x,0),number(item.y,0)
        self.angle = QComboBox()
        for a in part.angles:
            self.angle.addItem(f"{a}°",a)
        idx = self.angle.findData(item.angle)
        self.angle.setCurrentIndex(max(0, idx))
        self.lock = QCheckBox("重排时保留此位置")
        self.lock.setChecked(locked)
        self.form.addRow("板号",self.sheet)
        self.form.addRow("X  /  mm",self.x)
        self.form.addRow("Y  /  mm",self.y)
        self.form.addRow("旋转角度",self.angle)
        self.form.addRow("",self.lock)
        m = fmt(project.margin)
        hint = (f"可用范围  X: [{m}, {fmt(project.width-project.margin)}]   "
                f"Y: [{m}, {fmt(project.height-project.margin)}] mm\n"
                "X、Y 为零件旋转后外接框左下角到板材左边、底边的距离。")
        if locked:
            def sync_lock(on):
                for field in (self.sheet, self.x, self.y, self.angle):
                    field.setEnabled(not on)
            self.lock.toggled.connect(sync_lock)
            sync_lock(True)
            hint = "此件已锁定；取消下方勾选后可修改坐标和角度。\n" + hint
        self.finish("应用", hint)
        self.item = item

    def value(self):
        return replace(self.item,sheet=self.sheet.value(),x=self.x.value(),y=self.y.value(),
                       angle=self.angle.currentData())


class PartCard(QFrame):
    selected = Signal(str)
    edit = Signal(str)
    remove = Signal(str)
    changed = Signal(str,int)

    def __init__(self,part,assets,index):
        super().__init__()
        self.setObjectName("card")
        self.uid = part.uid
        self.setFixedHeight(92)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        body = row(self,8,(8,5,7,5))
        thumb = label()
        thumb.setFixedSize(48,52)
        thumb.setStyleSheet("background:#f4f8fb;border:1px solid #e2ebf1;border-radius:6px;")
        thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        thumb.setPixmap(thumbnail(part,assets,index,44))
        body.addWidget(thumb)
        stack = column(gap=0)
        body.addLayout(stack,1)
        namebar = row(gap=2)
        title = label()
        title.setFont(font(13,True))
        title.setStyleSheet("font-weight:600;color:#183449;")
        title.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        title.setText(title.fontMetrics().elidedText(f"{letter(index)}  {part.name}",
                                                     Qt.TextElideMode.ElideRight,148))
        title.setToolTip(part.name)
        namebar.addWidget(title,1)
        more = button("", "more",tip="编辑尺寸、旋转角度或移除零件")
        more.setFixedSize(24,24)
        more.setStyleSheet("padding:0; min-height:20px")
        menu = QMenu(more)
        menu.addAction("编辑尺寸和角度…",lambda:self.edit.emit(self.uid))
        menu.addAction("移除零件",lambda:self.remove.emit(self.uid))
        more.setMenu(menu)
        namebar.addWidget(more)
        stack.addLayout(namebar)
        if set(part.angles) == {0, 90, 180, 270}:
            tag = "四向"
        elif len(part.angles) > 4:
            tag = f"{len(part.angles)} 向"
        else:
            tag = "/".join(f"{a}°" for a in part.angles)
        if part.holes:
            tag = f"含 {len(part.holes)} 孔"
        details = f"{fmt(part.width)} × {fmt(part.height)} mm · {tag}"
        meta = label("", "muted")
        meta.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        meta.setToolTip(details)
        meta.setText(meta.fontMetrics().elidedText(details,Qt.TextElideMode.ElideRight,164))
        stack.addWidget(meta)
        step = QWidget()
        step.setObjectName("stepper")
        step.setFixedSize(96,27)
        step_row = row(step,gap=0,margin=(1,0,1,0))
        self.qty = number(part.qty,1,10000,True)
        self.qty.setObjectName("qty")
        self.qty.setAccessibleName(part.name+" 数量")
        self.qty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qty.setFixedSize(44,24)
        self.qty.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        for kind,cmd in (("minus",self.qty.stepDown),("plus",self.qty.stepUp)):
            b = button("",kind,cmd,tip="减少一件" if kind=="minus" else "增加一件")
            b.setIconSize(QSize(14,14))
            b.setFixedSize(24,23)
            b.setAutoRepeat(True)
            if kind=="plus":
                step_row.addWidget(self.qty)
            step_row.addWidget(b)
        self.qty.valueChanged.connect(lambda v:self.changed.emit(self.uid,v))
        controls = row(gap=3)
        controls.addWidget(step)
        controls.addStretch()
        edit = button("","edit",lambda:self.edit.emit(self.uid),tip="编辑零件")
        edit.setFixedSize(25,25)
        edit.setStyleSheet("min-height:23px; padding:0;")
        edit.setIconSize(QSize(14,14))
        controls.addWidget(edit)
        stack.addLayout(controls)

    def active(self,on):
        self.setProperty("active",on)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def mousePressEvent(self,e):
        self.selected.emit(self.uid)

    def mouseDoubleClickEvent(self,e):
        self.edit.emit(self.uid)


class MissingDialog(QDialog):
    def __init__(self, parent, project, unplaced):
        super().__init__(parent)
        self.setWindowTitle("未排入的零件")
        self.resize(580,410)
        self.unplaced = unplaced
        body = column(self,14,20)
        header = row(gap=10)
        header.addWidget(label("未排入的零件","headline"))
        badge = label(f"共 {len(unplaced)} 件")
        badge.setStyleSheet("background:#fff5de; border:1px solid #ecd095; color:#92580e; "
                            "font-weight:600; padding:3px 10px; border-radius:10px;")
        header.addWidget(badge)
        header.addStretch()
        body.addLayout(header)
        self.table = t = QTableWidget(len(unplaced),3)
        t.setHorizontalHeaderLabels(["零件","件号","原因"])
        t.setAlternatingRowColors(True)
        t.setEditTriggers(t.EditTrigger.NoEditTriggers)
        t.setSelectionBehavior(t.SelectionBehavior.SelectRows)
        t.setSelectionMode(t.SelectionMode.SingleSelection)
        t.verticalHeader().hide()
        t.verticalHeader().setDefaultSectionSize(32)
        t.setColumnWidth(0,150)
        t.setColumnWidth(1,62)
        t.horizontalHeader().setSectionResizeMode(2,QHeaderView.ResizeMode.Stretch)
        t.setShowGrid(False)
        t.setStyleSheet("QTableWidget {alternate-background-color:#f4f8fb;border:1px solid #dce5ec;}"
                        "QTableWidget::item {padding:4px 8px;}")
        parts = project.by_id()
        for i,item in enumerate(unplaced):
            for j,text in enumerate((parts[item.uid].name,str(item.copy),item.reason)):
                cell = QTableWidgetItem(text)
                if j == 1:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                cell.setToolTip(text)
                t.setItem(i,j,cell)
        if unplaced:
            t.selectRow(0)
        t.cellDoubleClicked.connect(lambda *_: self.accept())
        body.addWidget(t,1)
        footer = row(gap=10)
        footer.addStretch()
        footer.addWidget(button("关闭",callback=self.reject,role="outline"))
        locate = button("定位到清单",callback=self.accept,role="primary")
        locate.setEnabled(bool(unplaced))
        locate.setDefault(True)
        footer.addWidget(locate)
        body.addLayout(footer)

    def selected_uid(self) -> str | None:
        rows = self.table.selectionModel().selectedRows()
        if rows and 0 <= rows[0].row() < len(self.unplaced):
            return self.unplaced[rows[0].row()].uid
        return None


class HelpDialog(QDialog):
    def __init__(self, parent, version):
        super().__init__(parent)
        self.setObjectName("chrome")
        title = f"合形排样  {version}"
        self.setWindowTitle(title)
        self.setMinimumWidth(500)
        self.resize(548,540)
        body = column(self,10,18)
        body.addWidget(label(title,"headline"))

        def section(title, text=None):
            card = QFrame()
            card.setObjectName("sectionCard")
            layout = column(card,7,12)
            heading = label(title)
            heading.setStyleSheet("font-weight:600;color:#1b3144;")
            layout.addWidget(heading)
            if text:
                note = label(text,"muted")
                note.setWordWrap(True)
                layout.addWidget(note)
            body.addWidget(card)
            return layout

        section("① 排样操作流程","新建项目，设置板材和边距。导入零件或输入尺寸，开始排样。"
                "调整并锁定位置后，保存项目并导出图纸。")
        keys = section("② 快捷键一览")
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1,1)
        grid.setColumnStretch(3,1)
        shortcuts = (("Ctrl+N","新建"),("Ctrl+O","打开"),("Ctrl+S","保存"),("Ctrl+I","导入"),
                     ("Ctrl+E","导出 PDF"),("Ctrl+Z/Y","撤销/重做"),("Ctrl+Enter","开始/取消排样"),
                     ("Ctrl+F","搜索零件"),("F","适应全板（画布/清单）"),("R","旋转选中件"),
                     ("L","锁定/解锁"),("Esc","退出测距/取消选中"))
        for i,(key,action) in enumerate(shortcuts):
            r,c = i//2,2*(i%2)
            grid.addWidget(label(key,"keycap"),r,c,Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(label(action),r,c+1)
        keys.addLayout(grid)
        section("③ 图纸格式与精度说明","支持 SVG、DXF、PNG、JPG。内孔不允许套排，圆弧会离散为折线。"
                "打印时请选择 100% 实际尺寸。图纸不含机床刀路。")
        body.addStretch()
        ok = button("我知道了",callback=self.accept,role="primary")
        ok.setDefault(True)
        body.addWidget(ok,0,Qt.AlignmentFlag.AlignRight)
