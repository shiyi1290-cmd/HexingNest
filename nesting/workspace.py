"""Widgets and shortcuts of the desktop editor."""
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import (QWidget, QMenu, QComboBox, QScrollArea, QCheckBox,
    QButtonGroup, QSizePolicy, QFrame, QProgressBar, QLineEdit, QAbstractSpinBox)
from .canvas import Board
from .batch_ui import BatchList
from .style import MARK, button, label, row, column, number, line, svg_pix


def pane():
    w = QWidget()
    w.setObjectName("panel")
    return w


def chrome_pane():
    w = QWidget()
    w.setObjectName("chrome")
    return w


def scroll_widget(inner):
    sc = QScrollArea()
    if inner.objectName() == "chrome":
        sc.setObjectName("chrome")
    sc.setWidgetResizable(True)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sc.setWidget(inner)
    return sc


def top_divider():
    d = QFrame()
    d.setObjectName("topDivider")
    d.setFixedSize(1, 22)
    return d


def tool_group():
    g = QFrame()
    g.setObjectName("toolbarGroup")
    return g, row(g, 2, (3, 3, 3, 3))


def section_card(gap=6, margin=(12, 8, 12, 9)):
    c = QFrame()
    c.setObjectName("sectionCard")
    return c, column(c, gap, margin)


class Workspace:
    def build(self):
        self.setMinimumSize(1000,630)
        self.resize(1360,850)
        shell = pane()
        self.setCentralWidget(shell)
        main = column(shell,0)
        main.addWidget(self.header())
        body = row(gap=0)
        main.addLayout(body,1)
        body.addWidget(self.left())
        body.addWidget(line(True))
        body.addWidget(self.middle(),1)
        body.addWidget(line(True))
        body.addWidget(self.right())
        bottom = QWidget()
        bottom.setObjectName("status")
        bottom.setFixedHeight(31)
        status = row(bottom,12,(15,0,16,0))
        self.note = label("","muted")
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        status.addWidget(self.note,1)
        self.coordinates = label("单位  mm    |    离线运行","muted")
        status.addWidget(self.coordinates)
        main.addWidget(bottom)
        for keys,action in (
            ("Ctrl+N",self.new),("Ctrl+O",self.open_dialog),
            ("Ctrl+S",self.save),("Ctrl+Shift+S",lambda:self.save(True)),
            ("Ctrl+I",self.import_dialog),("Ctrl+E",lambda:self.export("pdf")),
            ("Ctrl+Z",self.undo),("Ctrl+Y",self.redo),
            ("Ctrl+Return",self.compute_or_cancel),("Ctrl+Enter",self.compute_or_cancel),
            ("F1",self.help),("Escape",self.escape)):
            sc = QShortcut(QKeySequence(keys),self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(action)
        for widget,keys,action in (
            (self.canvas,"F",self.canvas.fit),
            (self.batch_panel.view,"F",self.canvas.fit),
            (self.canvas,"R",lambda:self.item_action("rotate",self.canvas.selected)),
            (self.canvas,"L",lambda:self.item_action("lock",self.canvas.selected))):
            sc = QShortcut(QKeySequence(keys),widget)
            sc.setContext(Qt.ShortcutContext.WidgetShortcut)
            sc.activated.connect(action)
        sc = QShortcut(QKeySequence("F"),self.list_scroll)
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc.activated.connect(lambda: None if isinstance(self.focusWidget(), (QLineEdit, QAbstractSpinBox))
                             else self.canvas.fit())

    def header(self):
        bar = QWidget()
        bar.setObjectName("top")
        bar.setFixedHeight(58)
        r = row(bar,6,(16,0,14,0))
        mark = label()
        mark.setPixmap(svg_pix(MARK,36))
        r.addWidget(mark)
        r.addSpacing(2)
        r.addWidget(label("合形排样","brand"))
        r.addSpacing(8)
        r.addWidget(top_divider())
        r.addSpacing(8)
        pill = QFrame()
        pill.setObjectName("docPill")
        pill.setMinimumWidth(140)
        pill.setMaximumWidth(360)
        pill.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
        pill_row = row(pill,6,(10,4,10,4))
        self.title_text = label()
        self.title_text.setStyleSheet("color:#d6e5ed;font-size:13px;")
        self.title_text.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        self.dirty_dot = label("●","dirtyDot")
        self.dirty_dot.setToolTip("有未保存的更改")
        self.dirty_dot.hide()
        pill_row.addWidget(self.title_text,1)
        pill_row.addWidget(self.dirty_dot)
        r.addWidget(pill,4,Qt.AlignmentFlag.AlignVCenter)
        r.addStretch(1)
        r.addWidget(button("新建","new",self.new,"header","新建空白工程  Ctrl+N"))
        r.addWidget(button("打开","open",self.open_dialog,"header","打开 .nest 工程  Ctrl+O"))
        r.addWidget(button("保存","save",lambda:self.save(),"header","保存工程  Ctrl+S"))
        example_btn = button("样件库","grid",role="header",tip="查看真实 DXF 原件和批量衍生排样")
        samples = QMenu(example_btn)
        for file,title in [
            ("实图衍生-300件","300 件  ·  原图与派生件"),
            ("实图衍生-256件","256 件  ·  原图与派生件"),
            ("实图衍生-200件","200 件  ·  原图与派生件"),
            ("实图原件-7件","7 件  ·  plate-z 原始尺寸"),
            ("异形压力测试-300件","300 件  ·  多类异形件"),
            ("异形压力测试-200件","200 件  ·  重复与混合订单")]:
            samples.addAction(title,lambda checked=False,k=file:self.example(k))
        samples.addSeparator()
        samples.addAction("13 件  ·  异形混排",lambda:self.example("demo"))
        samples.addAction("2 件  ·  双 L 形相扣",lambda:self.example("elbow"))
        samples.addAction("26 张  ·  照片拼版",lambda:self.example("photos"))
        example_btn.setMenu(samples)
        r.addWidget(example_btn)
        more = button("","more",role="header",tip="另存为、示例与使用帮助")
        more.setFixedSize(32,32)
        more.setStyleSheet("padding:0;")
        menu = QMenu(more)
        menu.addAction("另存为…     Ctrl+Shift+S",lambda:self.save(True))
        menu.addSeparator()
        menu.addAction("示例  ·  异形混排",lambda:self.example("demo"))
        menu.addAction("示例  ·  双 L 形相扣",lambda:self.example("elbow"))
        menu.addAction("示例  ·  A4 照片拼版",lambda:self.example("photos"))
        menu.addSeparator()
        menu.addAction("使用帮助     F1",self.help)
        more.setMenu(menu)
        r.addWidget(more)
        r.addSpacing(4)
        r.addWidget(top_divider())
        r.addSpacing(6)
        self.export_btn = button(" 导出图纸","export",role="primary",tip="导出 1:1 图纸或清单")
        self.exports = QMenu(self.export_btn)
        for kind,desc in (("pdf","PDF   ·  每板一页"),("svg","SVG   ·  每板一份"),
                          ("dxf","DXF   ·  矢量轮廓"),("csv","CSV   ·  零件与坐标清单")):
            self.exports.addAction(desc,lambda checked=False,k=kind:self.export(k))
        self.export_btn.setMenu(self.exports)
        self.export_btn.setMinimumWidth(124)
        r.addWidget(self.export_btn)
        return bar

    def left(self):
        w = pane()
        w.setFixedWidth(272)
        v = column(w,0)
        r = row(gap=9,margin=(16,16,14,12))
        r.addWidget(label("零件清单","title"))
        self.total_label = label("","pill")
        r.addWidget(self.total_label)
        r.addStretch()
        v.addLayout(r)
        actions = row(gap=7,margin=(14,0,14,10))
        actions.addWidget(button(" 导入图纸","import",self.import_dialog,"tinted","导入 SVG / DXF / PNG / JPG  Ctrl+I","#087e73"), 1)
        add = button(" 添加","plus",role="outline",tip="绘制一个简单零件")
        add.setFixedWidth(84)
        shapes = QMenu(add)
        for k,name in [("rect","矩形件"),("L","L 形件"),("T","T 形件")]:
            shapes.addAction(name,lambda checked=False,s=k:self.add_part(s))
        add.setMenu(shapes)
        actions.addWidget(add)
        v.addLayout(actions)
        labels = row(gap=6,margin=(15,0,12,8))
        self.small_tip = label("双击编辑尺寸和旋转角度","muted")
        labels.addWidget(self.small_tip)
        labels.addStretch()
        v.addLayout(labels)
        v.addWidget(line())
        list_pane = chrome_pane()
        self.cards = column(list_pane,8,(10,8,10,10))
        self.list_scroll = scroll_widget(list_pane)
        v.addWidget(self.list_scroll,1)
        self.batch_panel = BatchList()
        self.batch_panel.selected.connect(self.select_part)
        self.batch_panel.edit.connect(self.edit_part)
        self.batch_panel.remove.connect(self.remove_part)
        self.batch_panel.changed.connect(self.quantity)
        self.batch_panel.batch_changed.connect(self.apply_parts)
        self.batch_panel.hide()
        v.addWidget(self.batch_panel,1)
        v.addWidget(line())
        controls = row(gap=3,margin=(12,6,12,6))
        self.u_btn = button("","undo",self.undo,tip="撤销  Ctrl+Z")
        self.r_btn = button("","redo",self.redo,tip="重做  Ctrl+Y")
        controls.addWidget(self.u_btn)
        controls.addWidget(self.r_btn)
        controls.addStretch()
        controls.addWidget(button("使用帮助","help",self.help,tip="操作说明  F1"))
        v.addLayout(controls)
        return w

    def middle(self):
        w = pane()
        v = column(w,0)
        tools = row(gap=6,margin=(8,8,8,8))
        nav_box, nav = tool_group()
        self.prev_btn = button("","back",lambda:self.go_sheet(-1),tip="上一张板")
        self.next_btn = button("","next",lambda:self.go_sheet(1),tip="下一张板")
        self.pages = QComboBox()
        self.pages.setMinimumWidth(82)
        self.pages.setToolTip("切换预览板材")
        self.pages.currentIndexChanged.connect(self.choose_page)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.pages)
        nav.addWidget(self.next_btn)
        tools.addWidget(nav_box)
        self.canvas = Board()
        self.canvas.picked.connect(self.pick)
        self.canvas.moved.connect(self.move_item)
        self.canvas.command.connect(self.item_action)
        self.canvas.dropped.connect(self.import_paths)
        self.canvas.newPart.connect(self.import_dialog)
        self.canvas.cursorMoved.connect(self.update_coordinates)
        mode_box, mode_row = tool_group()
        self.mode_group = QButtonGroup(self)
        self.tools = {}
        for mode,kind,tip in [("select","pointer","选择和拖动零件"),("move","pan","平移画布（也可按住中键）"),
                              ("measure","measure","测距：依次单击两点，Esc 退出")]:
            b = button("",kind,lambda checked=False,m=mode:self.canvas.set_mode(m),tip=tip)
            b.setCheckable(True)
            b.setChecked(mode=="select")
            self.mode_group.addButton(b)
            self.tools[mode] = b
            mode_row.addWidget(b)
        tools.addWidget(mode_box)
        tools.addStretch()
        zoom_box, zoom_row = tool_group()
        zoom_row.addWidget(button("","minus",lambda:self.canvas.zoom_by(.8),tip="缩小"))
        self.zoom = label("100%","muted")
        self.zoom.setFixedWidth(40)
        self.zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.canvas.zoomed.connect(lambda n:self.zoom.setText(str(n)+"%"))
        zoom_row.addWidget(self.zoom)
        zoom_row.addWidget(button("","plus",lambda:self.canvas.zoom_by(1.25),tip="放大"))
        zoom_row.addWidget(button("","fit",self.canvas.fit,tip="适应窗口  F"))
        tools.addWidget(zoom_box)
        v.addLayout(tools)
        v.addWidget(line())
        v.addWidget(self.canvas,1)
        v.addWidget(line())
        options = row(gap=4,margin=(10,4,8,4))
        outer = QCheckBox("排样范围")
        outer.setToolTip("浅橙色为外接矩形内的空隙；外部留白不计入空隙。")
        outer.setChecked(True)
        outer.toggled.connect(lambda on:self.set_overlay("show_box",on))
        ids = QCheckBox("编号")
        ids.setChecked(True)
        ids.toggled.connect(lambda on:self.set_overlay("show_codes",on))
        options.addWidget(outer)
        options.addWidget(ids)
        options.addStretch()
        self.sel_badge = label("","selectionBadge")
        self.sel_badge.hide()
        self.position_btn = button("定位","edit",lambda:self.item_action("edit",self.canvas.selected),tip="选中后精确输入坐标")
        self.rotate_btn = button("旋转","rotate",lambda:self.item_action("rotate",self.canvas.selected),tip="旋转选中件到下一允许角度  R")
        self.rotate_btn.setEnabled(False)
        self.lock_btn = button("锁定","lock",lambda:self.item_action("lock",self.canvas.selected),tip="锁定选中的零件，再次排样时保持原位")
        for b in (self.position_btn, self.rotate_btn, self.lock_btn):
            b.setIconSize(QSize(15, 15))
            b.setStyleSheet("padding:0 5px;")
        options.addWidget(self.sel_badge)
        options.addWidget(self.position_btn)
        options.addWidget(self.rotate_btn)
        options.addWidget(self.lock_btn)
        v.addLayout(options)
        v.addWidget(line())
        kpi_wrap = QWidget()
        kpi_wrap.setObjectName("kpiStrip")
        stats = row(kpi_wrap,8,(12,8,12,10))
        self.kpis = []
        for i,(key,tip) in enumerate([("已排 / 需求","所有板材的已排数和需求总数"),
            ("排样紧密度","零件净面积 ÷ 各板排样外接矩形面积之和"),
            ("空隙面积 · mm²","各板排样外接矩形总面积减去零件净面积"),
            ("板材利用率","已排零件净面积 ÷ 所有已用板材总面积")]):
            card = QFrame()
            card.setObjectName("kpiCard")
            cell = column(card,2,(11,7,11,8))
            item = label("—","value")
            if i==1:
                item.setStyleSheet("color:#087e73;")
            caption = label(key,"muted")
            caption.setToolTip(tip)
            item.setToolTip(tip)
            item.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
            self.kpis.append(item)
            cell.addWidget(caption)
            cell.addWidget(item)
            stats.addWidget(card,12 if i==2 else 10)
        v.addWidget(kpi_wrap)
        return w

    def right(self):
        w = pane()
        w.setFixedWidth(264)
        main = column(w,0)
        inner = chrome_pane()
        v = column(inner,7,(10,8,10,8))
        sheet_card, sv = section_card(6,(12,8,12,9))
        heading = row()
        heading.addWidget(label("板材设置","title"))
        heading.addStretch()
        heading.addWidget(label("单位  mm","muted"))
        sv.addLayout(heading)
        self.preset = QComboBox()
        self.preset.setMinimumHeight(34)
        self.preset.addItem("自定义尺寸",None)
        for name,dims in [("A4    210 × 297",(210,297)),("A3    297 × 420",(297,420)),
                          ("A2    420 × 594",(420,594)),("A1    594 × 841",(594,841)),
                          ("横板    2440 × 1220",(2440,1220)),("横板    3000 × 1500",(3000,1500)),
                          ("标准板    1220 × 2440",(1220,2440)),("标准板    1500 × 3000",(1500,3000))]:
            self.preset.addItem(name,dims)
        self.preset.activated.connect(self.apply_preset)
        sv.addWidget(self.preset)
        self.fields = {}
        dimensions = QWidget()
        dimensions.setFixedHeight(55)
        dims = row(dimensions,gap=6)
        for key,title in (("width","宽度"),("height","高度")):
            if key=="height":
                swap = column(gap=0)
                swap.addStretch()
                swap.addWidget(button("","swap",self.swap_sheet,tip="交换宽度和高度"))
                dims.addLayout(swap)
            control = column(gap=3)
            control.addWidget(label(title,"muted"))
            self.fields[key] = number(210)
            self.fields[key].setAccessibleName(title)
            control.addWidget(self.fields[key])
            dims.addLayout(control,1)
        sv.addWidget(dimensions)
        s = row(gap=10)
        s.addWidget(label("可用张数"))
        s.addStretch()
        self.fields["sheets"] = number(1,1,1000,True)
        self.fields["sheets"].setAccessibleName("可用张数")
        self.fields["sheets"].setFixedWidth(90)
        s.addWidget(self.fields["sheets"])
        sv.addLayout(s)
        v.addWidget(sheet_card)
        rule_card, rv = section_card(6,(12,8,12,9))
        rv.addWidget(label("排样约束","title"))
        for key,txt in (("margin","板边留距"),("gap","零件净距")):
            r = row(gap=8)
            r.addWidget(label(txt))
            r.addStretch()
            f = self.fields[key] = number(2,0)
            f.setFixedWidth(90)
            f.setAccessibleName(txt)
            r.addWidget(f)
            rv.addLayout(r)
        for f in self.fields.values():
            f.valueChanged.connect(self.parameters_changed)
        self.hole_nest_box = QCheckBox("允许孔内套料")
        self.hole_nest_box.setChecked(True)
        self.hole_nest_box.setToolTip("允许将尺寸合适的小零件排入大零件内孔中（严格保持净距与先内后外切孔顺序）")
        self.hole_nest_box.toggled.connect(self.parameters_changed)
        rv.addWidget(self.hole_nest_box)
        v.addWidget(rule_card)
        check_card, cv = section_card(6,(12,8,12,9))
        cv.addWidget(label("校验结果","title"))
        self.feedback = label("","pill")
        self.feedback.setWordWrap(True)
        cv.addWidget(self.feedback)
        self.usage_bar = QProgressBar()
        self.usage_bar.setObjectName("usageBar")
        self.usage_bar.setRange(0,1000)
        self.usage_bar.setValue(0)
        self.usage_bar.setTextVisible(False)
        self.usage_bar.setFixedHeight(6)
        self.usage_bar.setToolTip("板材利用率")
        cv.addWidget(self.usage_bar)
        self.details = {}
        detail_rows = column(gap=4)
        for key,title in [("used","已用板材"),("size","本板排样范围"),("right","右侧留白"),("distance","本板最小净距"),("locked","已锁定")]:
            info = row(gap=6)
            info.addWidget(label(title,"muted"))
            info.addStretch()
            self.details[key] = label("—")
            if key=="size":
                self.details[key].setToolTip("本板所有已排件的外接矩形，宽 × 高，单位 mm。")
                self.details[key].setStyleSheet("font-size:12px")
            if key=="right":
                self.details[key].setToolTip("最右零件到板右边的连续留白宽度，包含板边留距，未扣切割损耗。")
            info.addWidget(self.details[key])
            detail_rows.addLayout(info)
        cv.addLayout(detail_rows)
        self.shortage = button("查看未排项","grid",self.show_missing,"outline")
        cv.addWidget(self.shortage)
        self.unlock_btn = button("解锁全部",callback=self.unlock_all,role="outline")
        cv.addWidget(self.unlock_btn)
        self.detail_note = label("","hint")
        self.detail_note.setWordWrap(True)
        self.detail_note.hide()
        cv.addWidget(self.detail_note)
        v.addWidget(check_card)
        v.addStretch()
        main.addWidget(scroll_widget(inner),1)
        main.addWidget(line())
        bottom = column(gap=6,margin=(14,9,14,12))
        self.solve_progress = QProgressBar()
        self.solve_progress.setObjectName("solveProgress")
        self.solve_progress.setTextVisible(False)
        self.solve_progress.setFixedHeight(5)
        self.solve_progress.hide()
        self.run_hint = label("极致省料  ·  支持孔内套料与任意角度","muted")
        self.run_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.run_btn = button(" 开始排样","play",self.compute_or_cancel,"cta","开始排样 / 取消计算  Ctrl+Enter")
        bottom.addWidget(self.solve_progress)
        bottom.addWidget(self.run_hint)
        bottom.addWidget(self.run_btn)
        main.addLayout(bottom)
        return w
