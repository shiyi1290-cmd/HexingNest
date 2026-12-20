"""Millimetre canvas: screen Y increases downwards; engineering Y points up."""
from functools import lru_cache
from math import hypot
from PySide6.QtCore import Qt, QPoint, QPointF, QRectF, Signal, QSize
from PySide6.QtGui import (QBrush, QColor, QImage, QPainter, QPainterPath, QPen,
                          QPolygonF, QPixmap, QTransform)
from PySide6.QtWidgets import QWidget, QMenu
from shapely import Polygon
from shapely.ops import polylabel
from .model import world, world_holes
from .style import font, fmt, letter, PALETTE

NO = Qt.PenStyle.NoPen
CENTER = Qt.AlignmentFlag.AlignCenter
LEFT = Qt.MouseButton.LeftButton
MID = Qt.MouseButton.MiddleButton


def pen(color, width=1, dash=None):
    p = QPen(QColor(color), width)
    p.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    if dash:
        p.setDashPattern(dash)
    return p


def _placeholder_pixmap(size=96):
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(2, 2, size - 4, size - 4)
        p.setBrush(QColor("#f3f7fa"))
        p.setPen(pen("#d5e0e8", max(1.0, size / 48)))
        p.drawRoundedRect(rect, max(4.0, size / 12), max(4.0, size / 12))
        c = size / 2
        r = size * 0.22
        p.setPen(pen("#b9514d", max(1.4, size / 28)))
        p.drawLine(QPointF(c - r, c - r), QPointF(c + r, c + r))
        p.drawLine(QPointF(c - r, c + r), QPointF(c + r, c - r))
    finally:
        p.end()
    return pix


def photo(part, assets):
    try:
        from .drawings import image_for
        im = image_for(part, assets).convert("RGBA")
        im.thumbnail((1800, 1800))
        data = im.tobytes()
        pix = QPixmap.fromImage(QImage(data, im.width, im.height, im.width * 4,
                                       QImage.Format.Format_RGBA8888).copy())
        return pix if not pix.isNull() else _placeholder_pixmap(120)
    except Exception:
        return _placeholder_pixmap(120)


def thumbnail(part, assets, index, size=46):
    pix = QPixmap(size*2, size*2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.scale(2, 2)
        scale = (size-6) / max(part.width,part.height)
        w, h = part.width*scale, part.height*scale
        p.translate((size-w)/2,(size-h)/2)
        if part.asset:
            src = photo(part,assets)
            p.drawPixmap(QRectF(0,0,w,h), src, QRectF(src.rect()))
        else:
            fill, stroke = PALETTE[index % len(PALETTE)]
            p.setBrush(QColor(fill))
            p.setPen(pen(stroke,.8 if part.holes else 1.1))
            shape = QPainterPath()
            shape.setFillRule(Qt.FillRule.OddEvenFill)
            for contour in [part.points,*part.holes]:
                shape.addPolygon(QPolygonF([QPointF(x*scale,h-y*scale) for x,y in contour]))
                shape.closeSubpath()
            p.drawPath(shape)
    except Exception:
        fallback = _placeholder_pixmap(max(16, size * 2))
        p.resetTransform()
        p.drawPixmap(QRectF(0, 0, size * 2, size * 2), fallback, QRectF(fallback.rect()))
    finally:
        p.end()
    pix.setDevicePixelRatio(2)
    return pix


@lru_cache(maxsize=1024)
def pole(local,holes=()):
    shape = Polygon(local,holes)
    x0,y0,x1,y1 = shape.bounds
    if abs((x1-x0)*(y1-y0)-shape.area) < 1e-7:
        return (x0+x1)/2, (y0+y1)/2, min(x1-x0,y1-y0)/2
    # Avoid over-refining a long, thin part to place a short screen label.
    point = polylabel(shape, tolerance=max(x1-x0,y1-y0)/40)
    return point.x,point.y,point.distance(shape.boundary)


class Board(QWidget):
    picked = Signal(object)
    moved = Signal(object, float, float)
    command = Signal(str, object)
    zoomed = Signal(int)
    hint = Signal(str)
    dropped = Signal(list)
    newPart = Signal()
    cursorMoved = Signal(object)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(280,255)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.proj = self.plan = None
        self.sheet = 1
        self.locks = set()
        self.selected = None
        self.zoom = 1.
        self.pan = QPointF()
        self.mode = "select"
        self.drag = None
        self.offset = QPointF()
        self.tape = []
        self.cursor_at = QPointF()
        self.show_box = True
        self.show_codes = True
        self.stale = False
        self.photos = {}
        self.key_paths = {}
        self.world_paths = {}
        self.hole_rings = {}
        self.hover = None
        self._drop_active = False
        self._grid_tile = QPixmap(20,20)
        self._grid_tile.fill(QColor("#e7eef3"))
        p = QPainter(self._grid_tile)
        p.fillRect(0,0,2,2,QColor("#c5d4df"))
        p.end()

    def _reset_interaction(self):
        self.hover = None
        self.drag = None
        self.offset = QPointF()
        self.setToolTip("")
        self.setCursor({"select":Qt.CursorShape.ArrowCursor, "move":Qt.CursorShape.OpenHandCursor,
                        "measure":Qt.CursorShape.CrossCursor}[self.mode])

    def set_data(self, project, plan, sheet, locks, stale=False):
        if self.proj is not project:
            self.photos.clear()
        if self.sheet != sheet or self.proj is not project:
            self.tape.clear()
        same_geometry = self.proj is project and self.plan is plan and self.sheet==sheet
        self.proj,self.plan,self.sheet,self.locks,self.stale = project,plan,sheet,locks,stale
        if same_geometry:
            if stale:
                self.drag = None
                self.offset = QPointF()
            if self.mode=="select" and not self.drag:
                self._hover_part(self.hover)
            self.update()
            return
        self.key_paths.clear()
        self.world_paths.clear()
        self.hole_rings.clear()
        self._reset_interaction()
        self.lookup = project.by_id()
        self.indices = {p.uid:i for i,p in enumerate(project.parts)}
        self.entries = []
        if plan is not None:
            raw_entries = []
            for x in plan.placements:
                if x.sheet != sheet:
                    continue
                part = self.lookup[x.uid]
                pts = world(part,x)
                outer_area = abs(sum(a*d - b*c for (a,b),(c,d) in zip(pts,pts[1:]+pts[:1]))) / 2
                raw_entries.append((-outer_area, x.uid, x.copy, x, part, pts))
            raw_entries.sort(key=lambda r: (r[0], r[1], r[2]))
            for _, _, _, x, part, pts in raw_entries:
                self.entries.append((x,part,pts))
                key = (x.uid,x.copy)
                holes = world_holes(part,x)
                path = QPainterPath()
                path.setFillRule(Qt.FillRule.OddEvenFill)
                for ring in [pts,*holes]:
                    path.addPolygon(QPolygonF([QPointF(a,b) for a,b in ring]))
                    path.closeSubpath()
                self.world_paths[key] = path
                self.hole_rings[key] = holes
        self.update()

    def set_mode(self, mode):
        self.mode = mode
        self.tape.clear()
        self._reset_interaction()
        self.update()

    def transform_values(self):
        w, h = self.proj.width,self.proj.height
        scale = max(1e-6,min((self.width()-104)/w,(self.height()-112)/h))*self.zoom
        return scale, QPointF((self.width()-w*scale)/2+10,(self.height()-h*scale)/2+1)+self.pan

    def point(self, pt):
        scale, origin = self.transform_values()
        return QPointF(origin.x()+pt[0]*scale,origin.y()+(self.proj.height-pt[1])*scale)

    def logical(self, pos):
        scale, origin = self.transform_values()
        return ((pos.x()-origin.x())/scale,self.proj.height-(pos.y()-origin.y())/scale)

    def fit(self):
        self.pan = QPointF()
        self.zoom = 1.
        self.zoomed.emit(100)
        self.update()

    def locate(self,item):
        path = self.world_paths.get((item.uid,item.copy))
        if not path:
            return
        b = path.boundingRect()
        self.pan = QPointF()
        self.zoom = 1.
        base,_ = self.transform_values()
        self.zoom = min(32.,max(1.,min(self.width()*.36/b.width(),self.height()*.4/b.height())/base))
        center = self.point((b.center().x(),b.center().y()))
        self.pan = QPointF(self.rect().center())-center
        self.zoomed.emit(round(self.zoom*100))
        self.update()

    def zoom_by(self, factor, anchor=None):
        if not self.proj:
            return
        anchor = anchor if anchor is not None else QPointF(self.rect().center())
        fixed = self.logical(anchor)
        self.zoom = min(32.,max(.2,self.zoom*factor))
        self.pan += anchor-self.point(fixed)
        self.zoomed.emit(round(self.zoom*100))
        self.update()

    def wheelEvent(self, e):
        self.zoom_by(1.16**(e.angleDelta().y()/120),e.position())
        e.accept()

    def dimension(self,p,origin,length,text,vertical=False):
        p.save()
        p.translate(origin)
        if vertical:
            p.rotate(-90)
        p.setFont(font(12))
        p.setPen(pen("#8197a7"))
        p.drawLine(QPointF(),QPointF(length,0))
        for x in (0,length):
            p.drawLine(QPointF(x,-5),QPointF(x,7))
        tw = p.fontMetrics().horizontalAdvance(text)+14
        p.setPen(NO)
        p.setBrush(QColor("#e7eef3"))
        p.drawRoundedRect(QRectF((length-tw)/2,-10,tw,20),10,10)
        p.setPen(QColor("#4c6577"))
        p.drawText(QRectF((length-tw)/2,-11,tw,22),CENTER,text)
        p.restore()

    def _pill(self,p,text,center,color,warning=False):
        p.save()
        p.setFont(font(12,True))
        pad = 44 if warning else 28
        bounds = QRectF(self.rect().adjusted(8,8,-8,-8))
        metrics = p.fontMetrics()
        w = min(bounds.width(),metrics.horizontalAdvance(text)+pad)
        x = max(bounds.left(),min(center.x()-w/2,bounds.right()-w))
        y = max(bounds.top(),min(center.y()-14,bounds.bottom()-28))
        rect = QRectF(x,y,w,28)
        p.setPen(NO)
        p.setBrush(QColor(143,84,13,20) if warning else QColor(14,34,51,28))
        p.drawRoundedRect(rect.translated(0,1.5),14,14)
        p.setPen(pen("#e7c275") if warning else NO)
        p.setBrush(QColor(color))
        p.drawRoundedRect(rect,14,14)
        if warning:
            p.setPen(NO)
            p.setBrush(QColor("#d59020"))
            p.drawEllipse(QPointF(x+14,y+14),3,3)
            text_rect = rect.adjusted(22,0,-6,0)
        else:
            text_rect = rect.adjusted(6,0,-6,0)
        p.setPen(QColor("#8f540d" if warning else "white"))
        avail = max(24,int(text_rect.width()-10))
        p.drawText(text_rect,CENTER,metrics.elidedText(text,Qt.TextElideMode.ElideMiddle,avail))
        p.restore()

    def _lock_badge_rect(self,path,box,fallback=None):
        candidates = (
            QPointF(box.right()-9,box.top()+9),
            QPointF(box.left()+9,box.top()+9),
            QPointF(box.left()+9,box.bottom()-9),
        )
        center = next((c for c in candidates if path.contains(c)),None)
        if center is None:
            center = fallback if fallback is not None else box.center()
            inner = box.adjusted(8,8,-8,-8)
            if inner.isValid():
                center = QPointF(
                    max(inner.left(),min(center.x(),inner.right())),
                    max(inner.top(),min(center.y(),inner.bottom())),
                )
        return QRectF(center.x()-8,center.y()-8,16,16)

    def _lock_badge(self,p,path,box,rect=None):
        if rect is None:
            rect = self._lock_badge_rect(path,box)
        p.save()
        p.translate(rect.topLeft())
        p.setPen(pen(QColor(255,255,255,210),1))
        p.setBrush(QColor("#b87914"))
        p.drawRoundedRect(QRectF(0,0,16,16),5,5)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(pen("white",1.3))
        p.drawArc(QRectF(5,3,6,8),0,180*16)
        p.drawRoundedRect(QRectF(4,7,8,6),1,1)
        p.drawLine(QPointF(8,9),QPointF(8,11))
        p.restore()
        return rect

    def paintEvent(self,event):
        p = QPainter(self)
        p.drawTiledPixmap(self.rect(),self._grid_tile,
                          QPoint((-int(self.pan.x()))%20,(-int(self.pan.y()))%20))
        if not self.proj:
            self._drop_overlay(p)
            p.end()
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        s, tl = self.transform_values()
        b = QRectF(tl.x(),tl.y(),self.proj.width*s,self.proj.height*s)
        p.setPen(NO)
        for i in range(6,0,-1):
            p.setBrush(QColor(22,44,62,max(2,16-i*2)))
            p.drawRoundedRect(b.adjusted(-i,1-i/3,i,2+i),i+1,i+1)
        p.setBrush(QColor("#ffffff"))
        p.setPen(pen("#8ea6b6",1))
        p.drawRect(b)
        self.dimension(p,tl-QPointF(0,21),b.width(),fmt(self.proj.width)+" mm")
        self.dimension(p,b.bottomLeft()-QPointF(23,0),b.height(),fmt(self.proj.height)+" mm",True)
        if b.width()>140:
            p.save()
            p.translate(b.bottomLeft())
            p.setPen(pen("#597586"))
            p.drawLine(-6,0,0,0)
            p.drawLine(0,0,0,7)
            p.setFont(font(10))
            p.drawText(QPointF(4,15),"(0,0)")
            p.restore()
        m = self.proj.margin*s
        p.setBrush(Qt.BrushStyle.NoBrush)
        if m > 0 and min(b.width(),b.height()) > 2*m:
            p.setPen(pen("#a6bac6",1,[4,4]))
            p.drawRect(b.adjusted(m,m,-m,-m))
        self.key_paths = {}
        outer = QRectF()
        transform = QTransform(s,0,0,-s,tl.x(),b.bottom())
        dense = len(self.entries)>50
        for item,part,pts in self.entries:
            key = (item.uid,item.copy)
            path = transform.map(self.world_paths[key])
            self.key_paths[key] = path
            outer = outer.united(path.boundingRect())
        if self.show_box and self.entries:
            p.fillRect(outer,QColor("#fff3e0"))
        drawn = sorted(self.entries,key=lambda k:(k[0].uid,k[0].copy)==self.selected)
        for item,part,pts in drawn:
            key = item.uid,item.copy
            path = self.key_paths[key]
            if not path.boundingRect().intersects(QRectF(self.rect())) and self.selected!=key:
                continue
            i = self.indices[item.uid]
            fill,edge = PALETTE[i%len(PALETTE)]
            active = self.selected == key
            p.save()
            if self.drag == "part" and active:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(pen("#0a877a",1.5,[5,4]))
                p.drawPath(path)
                p.translate(self.offset)
                p.setOpacity(.84)
            if part.asset:
                cache_key = (part.uid,item.angle,part.width,part.height,part.fit)
                if cache_key not in self.photos:
                    src = photo(part,self.proj.assets)
                    self.photos[cache_key] = src.transformed(QTransform().rotate(-item.angle))
                pix = self.photos[cache_key]
                p.drawPixmap(path.boundingRect(),pix,QRectF(pix.rect()))
                p.setBrush(Qt.BrushStyle.NoBrush)
            else:
                p.setBrush(QColor(fill).lighter(107) if self.hover == key else QColor(fill))
                if active:
                    p.setPen(NO)
                    p.drawPath(path)
                    p.setBrush(Qt.BrushStyle.NoBrush)
            if active:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(pen(QColor(10,135,122,68),5.5))
                p.drawPath(path)
                p.setPen(pen("#0f293c",2.4))
                p.drawPath(path)
            else:
                p.setPen(pen(edge,.58 if dense and self.zoom<2 else 1.1))
                p.drawPath(path)
            box = path.boundingRect()
            locked = key in self.locks
            if locked:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(pen("#b87914",1.6))
                p.drawPath(path)
            badge = locked and min(box.width(),box.height())>=18
            badge_rect = None
            pole_pt = None
            if badge:
                badge_rect = self._lock_badge_rect(path,box)
                if not path.contains(badge_rect.center()):
                    px,py,pr = pole(tuple(pts),tuple(tuple(r) for r in self.hole_rings[key]))
                    pole_pt = (px,py,pr)
                    badge_rect = self._lock_badge_rect(path,box,self.point((px,py)))
            if (not part.asset and self.show_codes
                    and (not dense or self.zoom>=1.8 or active)):
                if pole_pt is None:
                    x,y,r = pole(tuple(pts),tuple(tuple(r) for r in self.hole_rings[key]))
                else:
                    x,y,r = pole_pt
                pt = self.point((x,y))
                name = f"{letter(i)}·{item.copy}" if dense else f"{letter(i)}{item.copy}"
                fs = min(16,max(10,int(r*s*.68)))
                p.setFont(font(fs,True))
                tw = p.fontMetrics().horizontalAdvance(name)
                if badge_rect is not None:
                    label_rect = QRectF(pt.x()-tw/2,pt.y()-fs/2,tw,fs)
                    if label_rect.intersects(badge_rect.adjusted(-2,-2,2,2)):
                        name = ""
                if name and r*s*2 > max(tw+2,13):
                    p.setPen(QColor("#163947"))
                    p.drawText(QRectF(pt.x()-55,pt.y()-14,110,28),CENTER,name)
            if badge:
                self._lock_badge(p,path,box,badge_rect)
            p.restore()
        if self.show_box and self.entries:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(pen("#855814",1.0,[6,5]))
            p.drawRect(outer)
        if not self.entries and b.width()>175 and b.height()>100:
            p.setFont(font(15,True))
            p.setPen(QColor("#5c7484"))
            text = "导入图纸或添加零件" if not self.proj.parts else ("本板暂无零件" if self.plan else "准备排样")
            p.drawText(b.adjusted(0,-22,0,0),CENTER,text)
            p.setFont(font(12))
            p.setPen(QColor("#8095a3"))
            text = "也可以把文件拖到这里" if not self.proj.parts else ("请切换板号查看" if self.plan else "确认参数后，点击「开始排样」")
            p.drawText(b.adjusted(0,28,0,0),CENTER,text)
        if self.tape and s>0:
            a = self.point(self.tape[0])
            z = self.point(self.tape[1]) if len(self.tape)>1 else self.cursor_at
            dx,dy = (z.x()-a.x())/s,(a.y()-z.y())/s
            distance = hypot(dx,dy)
            if abs(dx)>.5 and abs(dy)>.5:
                corner = QPointF(z.x(),a.y())
                p.setPen(pen(QColor(165,77,55,125),1,[4,4]))
                p.drawLine(a,corner)
                p.drawLine(corner,z)
            p.setPen(pen("#c44b37",1.7))
            p.drawLine(a,z)
            p.setBrush(QColor("#ffffff"))
            for pt in (a,z):
                p.drawEllipse(pt,3.5,3.5)
            mid = (a+z)/2
            self._pill(p,f"{distance:.2f} mm",mid-QPointF(0,21),"#773e32")
        if self.drag=="part" and s>0:
            delta = f"ΔX {self.offset.x()/s:+.2f}  ΔY {-self.offset.y()/s:+.2f} mm"
            self._pill(p,delta,self.cursor_at+QPointF(0,30),"#112c40")
        if self.stale:
            self._pill(p,"参数已变更  ·  正在显示上次方案，请重新排样",
                       QPointF(self.width()/2,22),"#fff5de",True)
        self._drop_overlay(p)
        p.end()

    def _drop_overlay(self,p):
        if self._drop_active:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(QColor(10,135,122,22))
            p.setPen(pen("#0a877a",2,[5,4]))
            p.drawRoundedRect(self.rect().adjusted(12,12,-12,-12),12,12)
            self._pill(p,"释放以导入 SVG / DXF / PNG / JPG 或 .nest 工程",
                       self.rect().center(),"#0a877a")

    def hit(self, pos):
        if self.selected in self.key_paths and self.key_paths[self.selected].contains(pos):
            return self.selected
        return next((key for key,path in reversed(list(self.key_paths.items()))
                     if key!=self.selected and path.contains(pos)),None)

    def mousePressEvent(self,e):
        self.setFocus()
        pos = e.position()
        self.start = pos
        self.offset = QPointF()
        if e.button()==MID or (self.mode=="move" and e.button()==LEFT):
            self.drag = "pan"
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self.mode=="measure" and e.button()==LEFT:
            if len(self.tape)==2:
                self.tape.clear()
            self.cursor_at = pos
            self.tape.append(self.logical(pos))
            self.update()
        elif self.mode=="select" and not self.stale:
            self.selected = self.hit(pos)
            self.picked.emit(self.selected)
            if self.selected and e.button()==LEFT and self.selected not in self.locks:
                self.drag = "part"
                self.cursor_at = pos
                self.setToolTip("")
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.update()

    def mouseMoveEvent(self,e):
        pos = e.position()
        if self.drag=="pan":
            self.pan += pos-self.start
            self.start = pos
        elif self.drag=="part":
            self.offset = pos-self.start
        self.cursor_at = pos
        if self.proj:
            x,y = self.logical(pos)
            inside = 0<=x<=self.proj.width and 0<=y<=self.proj.height
            self.cursorMoved.emit((round(x,2),round(y,2)) if inside else None)
        if self.drag or (self.mode=="measure" and len(self.tape)==1):
            self.update()
        elif self.mode=="select":
            new = self.hit(pos)
            if new != self.hover:
                self._hover_part(new)
                self.update()

    def _hover_part(self,new):
        self.hover = new
        movable = new and new not in self.locks and not self.stale
        self.setCursor(Qt.CursorShape.OpenHandCursor if movable else Qt.CursorShape.ArrowCursor)
        tip = ""
        if new:
            part = self.lookup[new[0]]
            tip = f"{part.name}  #{new[1]}  ·  {fmt(part.width)} × {fmt(part.height)} mm"
            if new in self.locks:
                tip += "  ·  已锁定"
        self.setToolTip(tip)

    def leaveEvent(self,e):
        self.hover = None
        self.setToolTip("")
        self.cursorMoved.emit(None)
        if not self.drag and self.mode=="select":
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def mouseReleaseEvent(self,e):
        drag,self.drag = self.drag,None
        self.offset = QPointF()
        if drag == "part" and self.selected:
            off = e.position()-self.start
            if off.manhattanLength() >= 3:
                s,_ = self.transform_values()
                self.moved.emit(self.selected,round(off.x()/s,2),round(-off.y()/s,2))
        if self.mode=="select":
            self._hover_part(self.hit(e.position()))
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor if self.mode=="move" else Qt.CursorShape.CrossCursor)
        self.update()

    def mouseDoubleClickEvent(self,e):
        self.drag = None
        if self.mode != "select":
            return
        key = self.hit(e.position())
        if key and not self.stale:
            self.command.emit("edit",key)
        elif not self.proj.parts:
            self.newPart.emit()

    def contextMenuEvent(self,e):
        key = self.hit(QPointF(e.pos()))
        if not key or self.stale:
            return
        self.selected = key
        self.picked.emit(key)
        self.update()
        menu = QMenu(self)
        menu.addAction("精确定位…",lambda: self.command.emit("edit",key))
        rotate = menu.addAction("旋转到下一允许角度",lambda: self.command.emit("rotate",key))
        rotate.setDisabled(key in self.locks or len(self.lookup[key[0]].angles)==1)
        menu.addSeparator()
        menu.addAction("解除锁定" if key in self.locks else "锁定位置后重排",lambda: self.command.emit("lock",key))
        menu.exec(e.globalPos())

    def dragEnterEvent(self,e):
        if e.mimeData().hasUrls():
            self._drop_active = True
            self.update()
            e.acceptProposedAction()

    def dragLeaveEvent(self,e):
        self._drop_active = False
        self.update()

    def dropEvent(self,e):
        self._drop_active = False
        self.update()
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.dropped.emit(paths)
            e.acceptProposedAction()
