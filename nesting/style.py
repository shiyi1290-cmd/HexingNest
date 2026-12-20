"""Shared visual language: ink, sea glass and a warm drafting-paper canvas."""
from pathlib import Path
import os
import sys
from PySide6.QtCore import Qt, QSize, QByteArray, QRectF
from PySide6.QtGui import QColor, QIcon, QPixmap, QFont, QFontDatabase, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QLabel, QPushButton, QFrame, QWidget,
    QHBoxLayout, QVBoxLayout, QDoubleSpinBox, QSpinBox, QAbstractSpinBox)

BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
COLORS = {
    "header_bg": "#0e2233", "chrome_bg": "#f4f7fa", "canvas_bg": "#e8eff4",
    "brand": "#0a877a", "brand_hover": "#087267", "brand_soft": "#e6f7f4",
    "ink": "#1b3144", "muted": "#62788a", "border": "#dce5ec",
    "pass_bg": "#e8f8f0", "pass_fg": "#136c49", "warn_bg": "#fff5de",
    "warn_fg": "#92580e", "danger": "#c44d38",
}
PALETTE = [
    ("#69cabb", "#09665e"), ("#f4bf80", "#995314"),
    ("#92bff0", "#315f98"), ("#baade9", "#614b9b"),
    ("#f0a298", "#9e3d34"), ("#acd691", "#47752e"),
    ("#89d0e2", "#226981"), ("#dfaeca", "#8d3e70"),
]
MARK = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">
<rect width="40" height="40" rx="10" fill="#133046"/>
<path fill="#54d7c4" d="M7 8h9v16h8v9H7Z"/>
<path fill="#f9b766" d="M19 8h14v25h-6V21h-8Z"/>
</svg>"""
PATHS = {
    "unlock":"M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0M12 14v3",
    "info":"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 11v6M12 7h.1",
    "warning":"M12 3 2 21h20zM12 9v5m0 3h.1",
    "target":"M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M12 2v5m0 10v5M2 12h5m10 0h5M12 12h.1",
    "keyboard":"M2 5h20v14H2zM6 9h.2m3.8 0h.2m3.8 0h.2m3.8 0h.2M6 12h.2m3.8 0h.2m3.8 0h.2m3.8 0h.2M8 15h8",
    "plus":"M12 5v14M5 12h14", "minus":"M5 12h14",
    "new":"M14 3H5v18h14V8L14 3v5h5 M9 14h6m-3-3v6",
    "open":"M3 18V5h7l2 3h8v3M3 19l3-8h16l-3 8z",
    "save":"M4 4h13l3 3v13H4z M8 4v6h8V4M8 20v-6h8v6",
    "export":"M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
    "import":"M12 15V3m-5 5 5-5 5 5M4 14v6h16v-6",
    "rect":"M3 5h18v14H3zM8 12h8m-4-4v8",
    "fit":"M3 9V4h5M16 4h5v5M3 15v5h5m8 0h5v-5M8 9h8v6H8z",
    "pointer":"M5 3l14 9-6 1.5-3 6z",
    "pan":"M6 13V8a1.5 1.5 0 013 0v4-7a1.5 1.5 0 013 0v7-8a1.5 1.5 0 013 0v8-5a1.5 1.5 0 013 0v8q0 7-6 7h-1q-3 0-5-3l-3-5q-1-3 3-1z",
    "measure":"M3 15 15 3l6 6L9 21zM7 11l2 2m1-5 3 3m0-6 2 2",
    "back":"M15 5l-7 7 7 7","next":"M9 5l7 7-7 7","down":"M6 9l6 6 6-6",
    "play":"M6 4v16l13-8z","stop":"M5 5h14v14H5z",
    "trash":"M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
    "edit":"M4 16 16 4l4 4L8 20l-5 1zM13 7l4 4",
    "swap":"M4 7h15l-4-4m5 14H5l4 4",
    "undo":"M8 5l-5 5 5 5M4 10h10q7 0 7 9",
    "redo":"M16 5l5 5-5 5m4-5H10q-7 0-7 9",
    "close":"M6 6l12 12m0-12L6 18",
    "rotate":"M5 4v6h6M5 10a8 8 0 11.5 6",
    "check":"M4 12l5 5 11-11","lock":"M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3M12 14v3",
    "grid":"M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    "more":"M5 12h.2m6.8 0h.2m6.8 0h.2",
    "help":"M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M9 9a3 3 0 1 1 4 3q-1 .5-1 2m0 3h.1",
}


def svg_pix(svg, size):
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    return pix


def icon(kind, color="#40546a"):
    stroke = 3.5 if kind == "more" else 1.75
    data = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{PATHS[kind]}" fill="none" stroke="{color}" stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    return QIcon(svg_pix(data, 48))


def font(size, bold=False):
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(size)
    f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return f


def fmt(v):
    return f"{v:.2f}".rstrip("0").rstrip(".")


def letter(i):
    return chr(65+i) if i < 26 else f"P{i+1}"


def label(text="", role=""):
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        w.setObjectName(role)
    return w


def button(text="", kind=None, callback=None, role="flat", tip="", color=None):
    b = QPushButton(text)
    b.setObjectName(role)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if kind:
        default = "#405970"
        if role in ("primary", "header", "cta", "danger"):
            default = "#ffffff"
        elif role in ("tinted", "link"):
            default = COLORS["brand_hover"]
        b.setIcon(icon(kind, color or default))
        b.setIconSize(QSize(17,17))
    if not text:
        b.setFixedSize(30, 30)
    if callback:
        b.clicked.connect(callback)
    if tip:
        b.setToolTip(tip)
        b.setAccessibleName(tip)
    b.setAutoDefault(False)
    return b


def row(parent=None, gap=6, margin=0):
    layout = QHBoxLayout(parent)
    layout.setSpacing(gap)
    layout.setContentsMargins(*((margin,)*4 if type(margin) is int else margin))
    return layout


def column(parent=None, gap=6, margin=0):
    layout = QVBoxLayout(parent)
    layout.setSpacing(gap)
    layout.setContentsMargins(*((margin,)*4 if type(margin) is int else margin))
    return layout


def line(vertical=False):
    w = QFrame()
    w.setObjectName("divider")
    if vertical:
        w.setFixedWidth(1)
    else:
        w.setFixedHeight(1)
    return w


class Number(QDoubleSpinBox):
    def textFromValue(self, value):
        return fmt(value)

    def wheelEvent(self, event):
        event.ignore()


class Count(QSpinBox):
    def wheelEvent(self, event):
        event.ignore()


def number(value, lo=0.01, hi=1000000, integer=False):
    w = Count() if integer else Number()
    if not integer:
        w.setDecimals(2)
    w.setRange(lo, hi)
    w.setValue(value)
    w.setKeyboardTracking(False)
    w.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
    w.setMinimumWidth(44)
    w.setMinimumHeight(32)
    return w


QSS = """
QWidget { color: #1b3144; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QWidget:disabled { color: #95a5b4; }
QMainWindow, QDialog, QWidget#panel, QScrollArea { background: white; }
QWidget#top { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #102638, stop:1 #0b1c2a); border-bottom: 1px solid #1e3a50; }
QFrame#topDivider { background: #26465f; border: 0; }
QWidget#top QLabel, QWidget#docPill QLabel, QFrame#docPill QLabel { background: transparent; color: #f4f9fe; }
QWidget#docPill, QFrame#docPill { background:#173247; border:1px solid #284a64; border-radius:7px; }
QLabel#dirtyDot, QWidget#top QLabel#dirtyDot { color:#f5b84b; font-size:10px; font-weight:700; background:transparent; }
QWidget#chrome, QDialog#chrome { background:#f3f7fa; }
QScrollArea#chrome { background:#f3f7fa; }
QWidget#sectionCard, QFrame#sectionCard { background:#ffffff; border:1px solid #dfe8ee; border-radius:10px; }
QWidget#kpiStrip { background:#f4f7fa; }
QWidget#kpiCard, QFrame#kpiCard { background:#ffffff; border:1px solid #dfe7ee; border-radius:8px; }
QWidget#toolbarGroup, QFrame#toolbarGroup { background:#f2f6fa; border:1px solid #dde6ee; border-radius:8px; }
QWidget#toolbarGroup QPushButton, QFrame#toolbarGroup QPushButton { background:transparent; border:1px solid transparent; border-radius:5px; min-height:28px; padding:0; }
QWidget#toolbarGroup QPushButton:hover, QFrame#toolbarGroup QPushButton:hover { background:#e6eef4; }
QWidget#toolbarGroup QPushButton:pressed, QFrame#toolbarGroup QPushButton:pressed { background:#dae6ee; }
QWidget#toolbarGroup QPushButton:checked, QFrame#toolbarGroup QPushButton:checked { background:#daf3ee; border:1px solid #85ccc3; color:#07635b; }
QWidget#toolbarGroup QComboBox, QFrame#toolbarGroup QComboBox { min-height:28px; padding:0 6px; border:1px solid #d5e0e8; border-radius:5px; background:white; }
QWidget#toolbarGroup QComboBox:hover, QFrame#toolbarGroup QComboBox:hover { border-color:#a6bccb; }
QWidget#toolbarGroup QComboBox:focus, QFrame#toolbarGroup QComboBox:focus { border:1px solid #0a877a; }
QLabel#selectionBadge { background:#e6f7f4; color:#07635b; border:1px solid #b4e2da; border-radius:6px; padding:2px 6px; font-size:12px; font-weight:600; }
QLabel#metaTag { color:#5b7285; background:#eef4f8; border-radius:4px; padding:1px 5px; font-size:11px; }
QLabel#keycap { background:#f1f5f8; border:1px solid #cfdbe4; border-radius:4px; color:#1b3144; padding:2px 6px; font-size:11px; font-weight:700; }
QLabel#brand { font-size: 17px; font-weight: 700; }
QLabel#title { font-size: 15px; font-weight: 700; color: #192e42; }
QLabel#headline { font-size: 18px; font-weight: 700; }
QLabel#muted { color: #62788a; font-size: 12px; }
QLabel#pill { color: #077c71; background:#e4f6f2; border-radius: 5px; padding: 3px 7px; font-size:12px; }
QLabel#value { font-size: 19px; font-weight: 700; color: #183447; }
QLabel#hint { background:#eef6f8; color:#466677; border-radius:6px; padding:10px; font-size:12px; }
QFrame#divider { background:#dce5ec; border: 0; }
QPushButton { min-height: 30px; border:1px solid transparent; padding: 0 7px; border-radius: 5px; background: transparent; }
QPushButton:hover { background: #eff4f7; }
QPushButton:pressed { background:#e5eef2; }
QPushButton:checked { color: #106c65; background:#dff4f0; border-color:#bde5df; }
QPushButton#header { color:#e9f3fb; min-height:32px; padding:0 9px; border-radius:6px; border:1px solid transparent; }
QPushButton#header:hover { background:#1c3a52; border-color:#2a4d68; }
QPushButton#header:pressed { background:#274a66; border-color:#345b79; }
QPushButton#header:disabled { color:#7a93a6; }
QPushButton#primary, QPushButton#cta { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0c9183, stop:1 #087c70); color:white; border:1px solid #08776c; font-weight:600; min-height:34px; padding:0 14px; border-radius:6px; }
QPushButton#primary:hover, QPushButton#cta:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0a8275, stop:1 #076c61); border-color:#076c61; }
QPushButton#primary:pressed, QPushButton#cta:pressed { background:#065e56; border-color:#065e56; }
QPushButton#cta { font-size:15px; min-height:42px; border-radius:8px; }
QPushButton#primary:disabled, QPushButton#cta:disabled { background:#a8c4c2; border-color:#a8c4c2; color:#f6fcfd; }
QPushButton#danger { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #c84e39, stop:1 #b5412d); color:white; border:1px solid #a93b28; min-height:42px; font-weight:600; border-radius:8px; }
QPushButton#danger:hover { background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #b94430, stop:1 #a13724); border-color:#983220; }
QPushButton#danger:pressed { background:#8e301f; border-color:#8e301f; }
QPushButton#outline { border:1px solid #d6e0e8; background:white; min-height:32px; border-radius:6px; }
QPushButton#outline:hover { background:#f1f6f8; border-color:#9fb6c3; }
QPushButton#tinted { color:#06796e; border:1px solid #acdcd4; background:#edf9f7; min-height:32px; font-weight:600; border-radius:6px; }
QPushButton#tinted:hover { background:#dff4f0; border-color:#82c9be; }
QPushButton#link { color:#0a877a; }
QPushButton#link:hover { background:#e6f7f4; color:#07635b; }
QPushButton#chip { min-height:24px; padding:0 7px; font-size:12px; background:white; border:1px solid #cfdbe4; border-radius:5px; }
QPushButton#chip:hover { border-color:#0a877a; }
QPushButton#chip:checked { background:#daf3ee; border-color:#85ccc3; color:#07635b; }
QPushButton#outline:pressed, QPushButton#tinted:pressed { background:#d8efec; }
QPushButton::menu-indicator { image:none; width:0; }
QMenu { background:white; padding:5px; border:1px solid #dce5ec; border-radius:7px; }
QMenu::item { padding:7px 24px 7px 12px; border-radius:4px; }
QMenu::item:selected { background:#e1f5f1; color:#096f64; }
QMenu::separator { height:1px; background:#dfe8ec; margin:4px; }
QComboBox,QLineEdit,QSpinBox,QDoubleSpinBox { border:1px solid #cfdbe4; border-radius:6px; padding:0 8px; min-height:32px; background:white; selection-background-color:#0a877a; }
QComboBox:hover,QLineEdit:hover,QSpinBox:hover,QDoubleSpinBox:hover { border-color:#a6bccb; }
QComboBox:focus,QLineEdit:focus,QSpinBox:focus,QDoubleSpinBox:focus { border:1px solid #0a877a; }
QComboBox::drop-down { border:0; width:21px; }
QComboBox QAbstractItemView { background:white; border:1px solid #dce5ec; selection-background-color:#dff4f0; selection-color:#116c64; padding:5px; }
QSpinBox#qty { padding:0 1px; min-height:25px; border:0; background:transparent; font-size:13px; font-weight:600; }
QWidget#stepper { border:1px solid #cfdbe4; border-radius:5px; background:white; }
QWidget#stepper QPushButton { min-height:23px; padding:0; }
QCheckBox { spacing:6px; }
QCheckBox::indicator { width:15px; height:15px; border-radius:4px; border:1px solid #b8c8d4; background:white; }
QCheckBox::indicator:hover { border-color:#0a877a; }
QCheckBox::indicator:checked, QCheckBox::indicator:indeterminate { background:#0a877a; border-color:#0a877a; }
QCheckBox::indicator:disabled { background:#edf2f5; border-color:#dce5ec; }
QCheckBox::indicator:checked:disabled, QCheckBox::indicator:indeterminate:disabled { background:#aebfc9; border-color:#aebfc9; }
QProgressBar#solveProgress { min-height:5px; max-height:5px; background:#e1ebf0; border:0; border-radius:2px; qproperty-textVisible:false; }
QProgressBar#usageBar { min-height:6px; max-height:6px; background:#e5edf2; border:0; border-radius:3px; qproperty-textVisible:false; }
QProgressBar#solveProgress::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0a877a, stop:1 #22b2a3); border-radius:2px; }
QProgressBar#usageBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0a877a, stop:1 #18a596); border-radius:3px; }
QTableWidget { background:white; alternate-background-color:#f8fbfd; qproperty-alternatingRowColors:true;
    border:1px solid #dce5ec; gridline-color:#dce5ec; selection-background-color:#e2f5f2; selection-color:#0c5e56; outline:0; }
QHeaderView::section, QTableCornerButton::section { background:#f1f6fa; color:#405970; border:0; border-right:1px solid #dce5ec; border-bottom:1px solid #dce5ec; padding:5px; font-weight:600; }
QWidget#card, QFrame#card { border:1px solid #dce6ee; border-radius:10px; background:#ffffff; }
QWidget#card:hover, QFrame#card:hover { border-color:#74beb5; }
QWidget#card[active="true"], QFrame#card[active="true"] { background:#eaf8f5; border:1.5px solid #0a877a; }
QWidget#status { background:#f7fafc; border-top:1px solid #dce5ec; }
QScrollArea { border:0; }
QScrollBar:vertical { width:7px; background:transparent; margin:0; }
QScrollBar::handle:vertical { background:#cad6dc; min-height:25px; border-radius:3px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:none; }
QScrollBar:horizontal { height:7px; background:transparent; margin:0; }
QScrollBar::handle:horizontal { background:#cad6dc; min-width:25px; border-radius:3px; }
QScrollBar::handle:hover { background:#91a9ba; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width:0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background:none; }
QToolTip { color:#f4f9fe; background:#142d41; border:1px solid #284b66; border-radius:4px; padding:5px 8px; }
"""


def setup(app):
    app.setStyle("Fusion")
    if app.platformName() == "offscreen":
        for filename in ("msyh.ttc", "msyhbd.ttc", "seguiemj.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / filename))
    app.setFont(font(13))
    assets = BASE / "assets"
    arrow = (assets / "chevron.svg").as_posix()
    check = (assets / "check.svg").as_posix()
    partial = (assets / "indeterminate.svg").as_posix()
    app.setStyleSheet(QSS + f"""
QComboBox::down-arrow {{ image:url("{arrow}"); width:13px; height:13px; }}
QCheckBox::indicator:checked {{ image:url("{check}"); }}
QCheckBox::indicator:indeterminate {{ image:url("{partial}"); }}
""")
    app.setWindowIcon(QIcon(svg_pix(MARK, 128)))
