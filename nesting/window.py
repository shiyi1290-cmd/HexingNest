"""Desktop controller. Edits replace snapshots; the last good plan stays inspectable."""
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import json
import sys

from PySide6.QtCore import Qt, QProcess, QTimer, QStandardPaths
from PySide6.QtWidgets import QMainWindow, QMessageBox, QFileDialog
from . import __version__, examples
from .dialogs import HelpDialog, MissingDialog, PartCard, PartDialog, PositionDialog, SizeDialog
from .drawings import import_file, import_warnings, NeedSize
from .model import Project, Plan, oriented
from .output import export_files
from .storage import load_project, save_project, project_data, plan_from, dumps
from .style import icon, label, letter, fmt, BASE
from .validation import validate_input, validate, metrics, min_distance
from .workspace import Workspace

STD = QMessageBox.StandardButton


class Window(QMainWindow, Workspace):
    def __init__(self):
        super().__init__()
        self.updating = True
        self.job = None
        self.recent_dir = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation))
        self.card_map = {}
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.tick)
        self.build()
        self.updating = False
        self.reset(*examples.demo(),name="异形混排 · 示例")
        self.say("当前为可编辑示例。点击「新建」开始自己的工程，或在画布上拖动零件。")

    @property
    def current(self):
        return self.plan is not None and self.plan.revision==self.project.revision

    def say(self, text, error=False):
        self.note.setStyleSheet("color:#b44a33;" if error else "color:#486777;")
        self.note.setText(text)
        self.note.setToolTip(text)

    def fail(self, text):
        self.say(str(text),True)
        QMessageBox.warning(self,"请检查",str(text))

    def ask(self, text):
        return QMessageBox.question(self,"确认",text,STD.Yes|STD.No,STD.No)==STD.Yes

    def can_leave(self):
        if not self.dirty:
            return True
        reply = QMessageBox.question(self,"保留修改","是否先保存当前工程的修改？",
                                     STD.Save|STD.Discard|STD.Cancel,STD.Save)
        return reply==STD.Discard or (reply==STD.Save and self.save())

    def reset(self, project, plan=None, locks=None, path=None, name="未命名工程"):
        if plan:
            errors = validate(project,plan)
            if errors:
                raise ValueError(errors[0])
        self.cancel()
        self.project = self.base = project
        self.plan = plan
        self.path = path
        self.name = path.stem if path else name
        self.locks = set(locks or ())
        self.sheet = min((p.sheet for p in plan.placements),default=1) if plan else 1
        self.dirty = False
        self.past,self.future = [],[]
        self.batch_panel.set_project(Project())
        self.canvas.selected = None
        self.canvas.photos.clear()
        self.canvas.fit()
        self.escape()
        self.refresh(True,True)
        self._saved = self.snapshot()
        self.say("工程已就绪。调整数量和参数后，点击「开始排样」。")

    def new(self):
        if self.can_leave():
            self.reset(Project())

    def example(self, kind):
        if not self.can_leave():
            return
        if kind=="demo":
            self.reset(*examples.demo(),name="异形混排 · 示例")
        elif kind=="elbow":
            self.reset(*examples.elbow(),name="双 L 形相扣 · 示例")
        elif kind!="photos":
            path = BASE/"examples"/(kind+".nest")
            try:
                self.reset(*load_project(path),name=kind.replace("-", " · "))
                if kind.startswith("实图"):
                    self.say("示例取自 plate-z 开源 DXF，前 7 件为原尺寸。点击清单定位，按 F 看全板。排自己的图纸请点「新建」。")
                else:
                    self.say("合成异形样件  ·  Ctrl+F 搜索，勾选多项可批量修改数量与旋转角度。")
            except (OSError,ValueError) as exc:
                self.fail(f"示例工程无法打开：{exc}")
        else:
            file = BASE/"examples"/"A4照片拼版.nest"
            if file.is_file():
                self.reset(*load_project(file),name="A4 照片拼版 · 示例")
            else:
                self.reset(examples.photos(),name="A4 照片拼版 · 示例")
                self.start_solve()

    def snapshot(self):
        return (self.project,self.plan,self.base,self.locks.copy(),self.sheet)

    def remember(self):
        self.past.append(self.snapshot())
        self.past = self.past[-35:]
        self.future.clear()
        self.dirty = True

    def history(self, source, target):
        if not source:
            return
        self.cancel()
        target.append(self.snapshot())
        self.project,self.plan,self.base,self.locks,self.sheet = source.pop()
        self.canvas.selected = None
        self.dirty = self.snapshot() != getattr(self, "_saved", None)
        self.refresh(True,True)
        self.say("已恢复版面与参数。")

    def undo(self):
        self.history(self.past,self.future)

    def redo(self):
        self.history(self.future,self.past)

    def update_coordinates(self, pos):
        if pos is None:
            self.coordinates.setText("单位  mm   |   离线运行")
        else:
            x, y = pos
            self.coordinates.setText(f"X {fmt(x)}   Y {fmt(y)} mm   |   离线运行")

    def update_title(self):
        self.title_text.setText(self.name)
        self.dirty_dot.setVisible(self.dirty)
        self.setWindowTitle(f"{self.name}{' *' if self.dirty else ''}  —  合形排样")

    def rebuild_cards(self):
        while self.cards.count():
            item = self.cards.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.card_map.clear()
        batch = len(self.project.parts)>=25
        self.small_tip.setVisible(not batch)
        self.list_scroll.setVisible(not batch)
        self.batch_panel.setVisible(batch)
        if batch:
            return
        for i,p in enumerate(self.project.parts):
            card = PartCard(p,self.project.assets,i)
            card.changed.connect(self.quantity)
            card.edit.connect(self.edit_part)
            card.remove.connect(self.remove_part)
            card.selected.connect(self.select_part)
            self.cards.addWidget(card)
            self.card_map[p.uid] = card
        if not self.project.parts:
            note = label("还没有零件\n\n支持 SVG、DXF 直线闭合轮廓，\n以及 PNG、JPG 图片。","hint")
            note.setWordWrap(True)
            self.cards.addWidget(note)
        self.cards.addStretch()

    def refresh(self,cards=False,params=False):
        self.updating = True
        self.update_title()
        if params:
            for k,field in self.fields.items():
                field.setValue(getattr(self.project,k))
            self.hole_nest_box.setChecked(bool(getattr(self.project,"allow_hole_nesting",True)))
        if cards:
            self.rebuild_cards()
        if len(self.project.parts)>=25:
            self.batch_panel.set_project(self.project)
        self.total_label.setText(f"{len(self.project.parts)} 种 · {self.project.count} 件")
        self.preset.setCurrentIndex(next((i for i in range(1,self.preset.count())
            if self.preset.itemData(i)==(self.project.width,self.project.height)),0))
        self.u_btn.setEnabled(bool(self.past))
        self.r_btn.setEnabled(bool(self.future))
        stale = self.plan is not None and not self.current
        view = self.base if stale else self.project
        self.sheet = min(self.sheet,view.sheets)
        if self.pages.count()!=view.sheets:
            self.pages.clear()
            self.pages.addItems([f"板 {n:02d}" for n in range(1,view.sheets+1)])
        self.pages.setCurrentIndex(self.sheet-1)
        self.prev_btn.setEnabled(self.sheet>1)
        self.next_btn.setEnabled(self.sheet<view.sheets)
        self.update_coordinates(None)
        self.canvas.set_data(view,self.plan,self.sheet,self.locks,stale)
        self.pick(self.canvas.selected if self.current else None)
        self.export_btn.setEnabled(self.current and bool(self.plan.placements) and not self.job)
        self.run_btn.setEnabled(bool(self.project.parts) or bool(self.job))
        self.shortage.setVisible(self.current and bool(self.plan.unplaced))
        self.unlock_btn.setVisible(bool(self.locks))
        holes = sum(len(p.holes)*p.qty for p in self.project.parts)
        curve = bool(import_warnings(self.project.parts,self.project.assets))
        self.detail_note.setVisible(bool(holes or curve))
        lines = []
        if holes:
            mode_txt = "允许孔内套料" if self.project.allow_hole_nesting else "禁止套孔"
            lines.append(f"内孔与槽  {holes:,} 个  ·  {mode_txt}")
        if curve:
            lines.append("圆弧按折线预览与导出")
        self.detail_note.setText("\n".join(lines))
        self.detail_note.setToolTip("孔随零件一起旋转，计算净面积时扣除。"+" ".join(import_warnings(self.project.parts,self.project.assets)))
        values = ["—"]*4
        used = distance = "—"
        style = "background:#eef3f7;color:#4f697b;border:1px solid #d5e0e8;"
        status = "等待排样" if self.project.parts else "等待添加零件"
        if stale:
            status = "参数已修改，请重新排样"
            style = "background:#fff5de;color:#92580e;border:1px solid #ecd095;"
        if self.current:
            m = metrics(self.project,self.plan)
            n = len(self.plan.placements)
            if self.canvas.entries:
                boxes = [p.boundingRect() for p in self.canvas.world_paths.values()]
                x0,y0 = min(b.left() for b in boxes),min(b.top() for b in boxes)
                x1,y1 = max(b.right() for b in boxes),max(b.bottom() for b in boxes)
                height = y1-y0
                self.details["size"].setText(f"{fmt(x1-x0)} × {fmt(height)}")
                self.details["right"].setText(f"{fmt(self.project.width-x1)} mm")
            values[0] = f"{n} / {self.project.count}"
            if n:
                values[1:] = [f"{m['density']:.2%}",fmt(m["waste"]),f"{m['usage']:.2%}"]
            dist = min_distance(self.project,self.plan,self.sheet)
            distance = f"{dist:.2f} mm" if dist is not None else "—"
            used = f"{m['sheets']} / {self.project.sheets} 张"
            if self.plan.unplaced:
                status = f"{len(self.plan.unplaced)} 件未排入"
                style = "background:#fff5de;color:#92580e;border:1px solid #ecd095;"
                self.shortage.setText(f" 查看未排项  ({len(self.plan.unplaced)})")
            else:
                status = "已全部排入，校验通过"
                style = "background:#e8f8f0;color:#136c49;border:1px solid #b9e4cf;"
        if self.current and n:
            self.usage_bar.setValue(max(0, min(1000, round(m["usage"] * 1000))))
            self.usage_bar.setToolTip(f"板材利用率 {m['usage']:.2%}")
        else:
            self.usage_bar.setValue(0)
            self.usage_bar.setToolTip("板材利用率")
        self.feedback.setText(status)
        self.feedback.setStyleSheet(style+"padding:6px 8px;border-radius:6px;font-weight:600;")
        for field,val in zip(self.kpis,values):
            field.setText(val)
            field.setStyleSheet(("color:#087e73;" if field is self.kpis[1] else "")+
                               f"font-size:{max(12,19-max(0,len(val)-7))}px;")
        for key,val in [("used",used),("distance",distance),("locked",f"{len(self.locks)} 件")]:
            self.details[key].setText(val)
        if not self.current or not self.canvas.entries:
            self.details["size"].setText("—")
            self.details["right"].setText("—")
        self.updating = False

    def change(self,project,*,cards=True,params=False):
        if project == self.project:
            return
        self.cancel()
        self.remember()
        self.project = replace(project,revision=self.project.revision+1)
        if self.plan:
            parts = self.project.by_id()
            old = self.base.by_id()
            self.locks = {(u,c) for u,c in self.locks if u in old and u in parts and c<=parts[u].qty
                          and old[u].points==parts[u].points and old[u].holes==parts[u].holes
                          and old[u].angles==parts[u].angles}
        self.canvas.selected = None
        if not project.parts:
            self.plan = None
        self.refresh(cards,params)
        self.say("参数已变更。请重新排样，或按 Ctrl+Z 撤销。")

    def parameters_changed(self,*args):
        if not self.updating:
            self.change(replace(self.project,
                                allow_hole_nesting=self.hole_nest_box.isChecked(),
                                **{k:f.value() for k,f in self.fields.items()}),cards=False)

    def apply_preset(self,index):
        dims = self.preset.itemData(index)
        if dims:
            self.change(replace(self.project,width=dims[0],height=dims[1]),cards=False,params=True)

    def swap_sheet(self):
        self.change(replace(self.project,width=self.project.height,height=self.project.width),cards=False,params=True)

    def quantity(self,uid,count):
        parts = [replace(p,qty=count) if p.uid==uid else p for p in self.project.parts]
        self.change(replace(self.project,parts=parts),cards=False)

    def add_part(self,shape="rect"):
        dlg = PartDialog(self,shape=shape)
        if dlg.exec():
            self.apply_parts(self.project.parts+[dlg.result_part])

    def edit_part(self,uid):
        dlg = PartDialog(self,self.project.by_id()[uid])
        if dlg.exec():
            self.apply_parts([dlg.result_part if p.uid==uid else p for p in self.project.parts])

    def apply_parts(self,parts):
        trial = replace(self.project,parts=parts)
        errors = validate_input(trial)
        if errors:
            self.fail(errors[0])
            return
        self.change(trial)

    def remove_part(self,uid):
        p = self.project.by_id()[uid]
        assets = self.project.assets.copy()
        parts = [item for item in self.project.parts if item.uid!=uid]
        if p.asset and not any(q.asset==p.asset for q in parts):
            assets.pop(p.asset,None)
        if not parts:
            assets.clear()
        self.change(replace(self.project,parts=parts,assets=assets))

    def choose_page(self,i):
        if not self.updating and i>=0:
            self.sheet = i+1
            self.canvas.selected = None
            self.refresh()

    def go_sheet(self,direction):
        if self.pages.count() <= 0:
            return
        target = max(0, min(self.pages.count() - 1, self.pages.currentIndex() + direction))
        self.pages.setCurrentIndex(target)

    def pick(self,key):
        item = self.item_for(key) if key and self.current else None
        if item is None:
            key = None
        self.canvas.selected = key
        self.canvas.update()
        self.position_btn.setEnabled(bool(key))
        self.lock_btn.setEnabled(bool(key))
        locked = key in self.locks
        self.lock_btn.setText("解锁" if locked else "锁定")
        part = self.project.by_id()[key[0]] if key else None
        self.rotate_btn.setEnabled(bool(part and not locked and len(part.angles) > 1))
        self.rotate_btn.setToolTip("请先解除锁定后再旋转" if locked else
                                   "此件只允许一个角度" if part and len(part.angles) == 1 else
                                   "旋转选中件到下一允许角度  R")
        badge = ""
        if key:
            idx = self.canvas.indices.get(key[0])
            if idx is None:
                idx = next(i for i,p in enumerate(self.project.parts) if p.uid == key[0])
            badge = f"{letter(idx)}{key[1]} · {item.angle}°" + (" · 已锁定" if locked else "")
            if key[0] in self.card_map:
                self.list_scroll.ensureWidgetVisible(self.card_map[key[0]])
        self.sel_badge.setText(badge)
        self.sel_badge.setToolTip(badge)
        self.sel_badge.setVisible(bool(key))
        if len(self.project.parts)>=25:
            self.batch_panel.set_active(key[0] if key else None)
        for uid,card in self.card_map.items():
            card.active(bool(key and key[0]==uid))
        if key:
            self.say(f"{item.uid}  {part.name}  #{key[1]}     X {fmt(item.x)}   Y {fmt(item.y)} mm    ·    {item.angle}°    ·    双击定位，按 F 看全板")

    def item_for(self,key):
        if self.current:
            return next((p for p in self.plan.placements if (p.uid,p.copy)==key),None)

    def select_part(self,uid):
        if self.current:
            item = next((x for x in self.plan.placements if x.uid==uid),None)
            if item:
                self.pages.setCurrentIndex(item.sheet-1)
                self.pick((uid,item.copy))
                if self.project.count>=50:
                    self.canvas.locate(item)
                return
        self.pick(None)
        if uid in self.card_map:
            self.card_map[uid].active(True)
        else:
            self.batch_panel.set_active(uid)
        self.say("双击零件编辑尺寸和允许角度。")

    def set_overlay(self,key,value):
        setattr(self.canvas,key,value)
        self.canvas.update()

    def escape(self):
        self.update_coordinates(None)
        self.tools["select"].click()
        self.canvas.set_mode("select")
        self.pick(None)

    def move_item(self,key,dx,dy):
        p = self.item_for(key)
        if p is None or key in self.locks:
            return False
        return self.place(p,replace(p,x=round(p.x+dx,2),y=round(p.y+dy,2)),False)

    def unlock_all(self):
        if self.locks:
            self.cancel()
            self.remember()
            self.locks.clear()
            self.refresh()
            self.say("已解除全部锁定，当前尺寸和数量保持不变。")

    def place(self,old,new,locked):
        old_key = (old.uid, old.copy)
        if old_key in self.locks and locked and new != old:
            self.say("请先解除锁定后再修改位置。", True)
            return False
        edited = replace(self.plan,placements=[new if p is old else p for p in self.plan.placements])
        errors = validate(self.project,edited)
        if errors:
            self.say("已恢复原位： "+errors[0],True)
            return False
        self.cancel()
        self.remember()
        self.plan = edited
        key = (new.uid,new.copy)
        if locked:
            self.locks.add(key)
        else:
            self.locks.discard(key)
        self.sheet = new.sheet
        self.canvas.selected = key
        self.refresh()
        self.say("已通过复核。锁定的零件在重排时保留位置。" if locked else "调整已通过复核。需要保留当前位置时，请先锁定再重排。")
        return True

    def item_action(self,cmd,key):
        if not key or not self.current:
            return
        item = self.item_for(key)
        if not item:
            return
        part = self.project.by_id()[item.uid]
        if cmd=="lock":
            self.place(item,item,key not in self.locks)
        elif cmd=="rotate":
            if key in self.locks:
                self.say("请先解除此零件的锁定。",True)
                return
            if len(part.angles)==1:
                self.say("此件只允许一个角度。请先双击左侧零件修改允许角度。",True)
                return
            a = part.angles[(part.angles.index(item.angle)+1)%len(part.angles)]
            self.place(item,replace(item,angle=a),False)
        else:
            dlg = PositionDialog(self,self.project,part,item,key in self.locks)
            while dlg.exec():
                if self.place(item,dlg.value(),dlg.lock.isChecked()):
                    break
                self.fail(self.note.text())

    def show_missing(self):
        if not self.current:
            return
        dlg = MissingDialog(self, self.project, self.plan.unplaced)
        if dlg.exec():
            uid = dlg.selected_uid()
            if uid:
                if uid in self.card_map:
                    self.list_scroll.ensureWidgetVisible(self.card_map[uid])
                self.select_part(uid)

    def import_dialog(self):
        paths,_ = QFileDialog.getOpenFileNames(self,"选择零件图纸或图片",str(self.recent_dir),
            "支持的图纸和图片 (*.svg *.dxf *.png *.jpg *.jpeg);;矢量图纸 (*.svg *.dxf);;图片 (*.png *.jpg *.jpeg)")
        if paths:
            self.import_paths(paths)

    def import_paths(self,paths):
        paths = list(map(Path,paths))
        if len(paths)==1 and paths[0].suffix.lower()==".nest":
            if self.can_leave():
                self.open_file(paths[0])
            return
        self.recent_dir = paths[0].parent
        parts,assets,errors = [],{},[]
        for path in paths:
            try:
                try:
                    new,raw = import_file(path)
                except NeedSize as exc:
                    dlg = SizeDialog(self,path,exc)
                    if not dlg.exec():
                        continue
                    new,raw = import_file(path,(dlg.w.value(),dlg.h.value()),
                                          dlg.fit.currentData() if hasattr(dlg,"fit") else "contain")
                issues = validate_input(Project(parts=new,assets=raw))
                if issues:
                    raise ValueError(issues[0])
                parts.extend(new)
                assets.update(raw)
            except Exception as exc:
                errors.append(f"{path.name}：{exc}")
        if parts:
            self.change(replace(self.project,parts=self.project.parts+parts,assets=self.project.assets|assets))
            self.say(f"已导入 {len(parts)} 种零件，双击条目可核对尺寸、角度和图片适配方式。")
            notices = import_warnings(parts,assets)
            if notices:
                self.say(f"已导入 {len(parts)} 种零件。"+" ".join(notices))
        if errors:
            self.fail("\n".join(errors[:8]))

    def open_dialog(self):
        path,_ = QFileDialog.getOpenFileName(self,"打开工程",str(self.recent_dir),"合形排样工程 (*.nest)")
        if path and self.can_leave():
            self.open_file(Path(path))

    def open_file(self,path):
        try:
            path = Path(path)
            project,plan,locks = load_project(path)
            if project.assets:
                from PIL import Image
                from io import BytesIO
                for asset in {p.asset for p in project.parts if p.asset}:
                    with Image.open(BytesIO(project.assets[asset])) as im:
                        im.verify()
            self.reset(project,plan,locks,path)
            self.recent_dir = path.parent
            self.say("已打开 "+path.name)
        except Exception as exc:
            self.fail(f"打开工程失败：{exc}")

    def save(self,save_as=False):
        path = None if save_as else self.path
        if not path:
            file,_ = QFileDialog.getSaveFileName(self,"保存工程",str(self.recent_dir/(self.name+".nest")),
                                                 "合形排样工程 (*.nest)")
            if not file:
                return False
            path = Path(file)
            if path.suffix.lower()!=".nest":
                path = Path(str(path)+".nest")
        if self.plan and not self.current and not self.ask("参数已修改。只保存新参数和素材，不保存已过期的版面？"):
            return False
        try:
            save_project(path,self.project,self.plan if self.current else None,self.locks if self.current else ())
        except Exception as exc:
            self.fail(f"保存失败：{exc}")
            return False
        self.path,self.name,self.recent_dir = path,path.stem,path.parent
        self.dirty = False
        self._saved = self.snapshot()
        self.update_title()
        self.say("已保存到 "+str(path))
        return True

    def export(self,ext):
        if not self.current or not self.plan.placements or self.job:
            self.say("请先完成排样并通过复核。",True)
            return
        if self.plan.unplaced and not self.ask(f"还有 {len(self.plan.unplaced)} 件未排入。导出已排部分并附带缺件清单？"):
            return
        file,_ = QFileDialog.getSaveFileName(self,"按实际尺寸导出",str(self.recent_dir/f"{self.name}.{ext}"),
            f"{ext.upper()} (*.{ext})",options=QFileDialog.Option.DontConfirmOverwrite)
        if not file:
            return
        path = Path(file)
        if path.suffix.lower()!="."+ext:
            path = Path(str(path)+"."+ext)
        try:
            try:
                files = export_files(self.project,self.plan,path,partial=True)
            except FileExistsError as exc:
                if not self.ask(str(exc)+"\n是否覆盖？"):
                    return
                files = export_files(self.project,self.plan,path,partial=True,replace_existing=True)
        except Exception as exc:
            self.fail(f"导出失败：{exc}")
            return
        self.recent_dir = path.parent
        self.say(f"已导出 {len(files)} 份文件：{files[0]}"+(" 等" if len(files)>1 else ""))

    def compute_or_cancel(self):
        if self.job:
            self.cancel()
        else:
            self.start_solve()

    def start_solve(self):
        if self.job or not self.project.parts:
            return
        errors = validate_input(self.project)
        if errors:
            self.fail("\n".join(errors[:3]))
            return
        fixed = [asdict(x) for x in self.plan.placements if (x.uid,x.copy) in self.locks] if self.plan else []
        task = QProcess(self)
        task.project = self.project
        task.temp = TemporaryDirectory(prefix="hexing-")
        task.started_at = monotonic()
        task.folder = Path(task.temp.name)
        try:
            (task.folder/"input.json").write_text(dumps(dict(project=project_data(self.project),fixed=fixed)),encoding="utf-8")
        except OSError as exc:
            task.temp.cleanup()
            self.fail(str(exc))
            return
        task.finished.connect(lambda code,status:self.finished(task,code))
        task.errorOccurred.connect(lambda err:self.finished(task,-1)
                                    if err==QProcess.ProcessError.FailedToStart else None)
        self.job = task
        self.timer.start()
        self.export_btn.setEnabled(False)
        self.running(True)
        self.say("正在独立进程中排样。可随时取消，上次方案会保留。")
        args = [] if getattr(sys,"frozen",False) else [str(BASE/"main.py")]
        task.start(sys.executable,args+["--compute",str(task.folder)])

    def running(self,on):
        self.run_btn.setObjectName("danger" if on else "cta")
        self.run_btn.setIcon(icon("stop" if on else "play","white"))
        self.run_btn.setText(" 取消计算" if on else " 开始排样")
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)
        self.run_hint.setText("正在搜索可行位置…" if on else "从左上角起排  ·  优先放大件")
        if on:
            self.solve_progress.setRange(0, 0)
            self.solve_progress.setVisible(True)
        else:
            self.solve_progress.setVisible(False)
            self.solve_progress.setRange(0, 100)
            self.solve_progress.setValue(0)
            self.timer.stop()
            self.export_btn.setEnabled(self.current and bool(self.plan.placements))

    def tick(self):
        if self.job:
            hint = "正在优化排样"
            try:
                trial,total,n,count = (self.job.folder/"progress.txt").read_text(encoding="ascii").split()
                t_idx = int(trial)
                t_tot = max(1, int(total))
                self.solve_progress.setRange(0, t_tot)
                self.solve_progress.setValue(max(0, min(t_tot, t_idx)))
                hint = f"第 {trial}/{total} 轮  ·  {n}/{count} 件"
            except (OSError,ValueError):
                pass
            self.run_hint.setText(f"{hint}   {monotonic()-self.job.started_at:.1f} s")

    def cancel(self):
        if not self.job:
            return
        task,self.job = self.job,None
        task.kill()
        task.waitForFinished(2500)
        self.running(False)
        self.say("已取消计算，原版面保持不变。")

    def finished(self,task,code):
        try:
            if self.job is not task:
                return
            self.job = None
            self.running(False)
            if self.project is not task.project:
                return
            out = task.folder/"output.json"
            if not out.is_file():
                raise ValueError(f"计算进程提前结束（{code}）。请检查可用内存和安装目录。")
            payload = json.loads(out.read_text(encoding="utf-8"))
            if "error" in payload:
                raise ValueError(payload["error"])
            plan = plan_from(payload["plan"])
            errors = validate(self.project,plan)
            if errors:
                raise ValueError("\n".join(errors[:3]))
            fixed = [x for x in self.plan.placements if (x.uid,x.copy) in self.locks] if self.plan else []
            if any(x not in plan.placements for x in fixed):
                raise ValueError("重排移动了锁定件，已保留原方案。")
            if self.current:
                from .solver import score
                if score(self.project,self.plan) < score(self.project,plan):
                    self.say("本次搜索没有找到更紧凑的方案，已保留原版面。")
                    return
            self.remember()
            self.plan,self.base = plan,self.project
            self.canvas.selected = None
            self.sheet = min((p.sheet for p in plan.placements),default=1)
            self.canvas.fit()
            self.refresh()
            self.say(f"排样完成，用时 {monotonic()-task.started_at:.2f} 秒。已排 {len(plan.placements)} 件，未排 {len(plan.unplaced)} 件。"
                     +("点击右侧「查看未排项」了解原因。" if plan.unplaced else "可拖动微调，双击精确定位。"))
        except Exception as exc:
            self.fail(f"排样未通过：{exc}")
        finally:
            task.temp.cleanup()
            task.deleteLater()

    def help(self):
        HelpDialog(self, __version__).exec()

    def closeEvent(self,event):
        if self.can_leave():
            self.cancel()
            event.accept()
        else:
            event.ignore()
