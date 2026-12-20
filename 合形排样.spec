# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir build for the offline Windows application."""
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

root = Path(SPECPATH)
datas = [
    (str(root / "assets"), "assets"),
    (str(root / "examples"), "examples"),
]
datas += collect_data_files(
    "PySide6",
    includes=["translations/qtbase_zh_CN.qm", "translations/qt_zh_CN.qm"],
)
datas += collect_data_files("reportlab")
binaries = collect_dynamic_libs("shapely")
binaries += collect_dynamic_libs("highspy")
hiddenimports = [
    "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets", "PySide6.QtSvg",
    "ezdxf", "reportlab.pdfbase._fontdata", "highspy",
]

a = Analysis(
    [str(root / "main.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "matplotlib", "tkinter", "IPython", "jupyter", "notebook"],
    noarchive=False,
)
# The Qt hooks collect every locale for each dependency by default.
a.datas = [item for item in a.datas if not item[0].endswith(".qm")
           or item[0].endswith(("qtbase_zh_CN.qm", "qt_zh_CN.qm"))]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="合形排样",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon=str(root / "assets" / "hexing.ico"),
)
coll = COLLECT(
    exe, a.binaries, a.datas,
    strip=False,
    upx=False,
    name="合形排样-0.2.0",
)
