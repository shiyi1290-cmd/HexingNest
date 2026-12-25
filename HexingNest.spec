# -*- mode: python ; coding: utf-8 -*-
"""Freeze the local web server and solver, not the legacy Qt desktop app."""
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

root = Path(SPECPATH)
datas = [(str(root / "web"), "web")]
for name in ("A4照片拼版.nest", "双L形相扣.nest", "实图原件-7件.nest"):
    datas.append((str(root / "examples" / name), "examples"))
datas += collect_data_files("reportlab")
imports = collect_submodules("uvicorn")
imports += ["ezdxf", "reportlab.pdfbase._fontdata", "websockets", "multipart",
            "python_multipart", "httptools", "websockets.asyncio.server"]
a = Analysis(
    [str(root / "run.py")],
    pathex=[str(root)],
    binaries=collect_dynamic_libs("shapely") + collect_dynamic_libs("highspy"),
    datas=datas,
    hiddenimports=imports,
    excludes=["pytest", "PySide6", "tkinter", "matplotlib", "IPython", "jupyter"],
)
pyz = PYZ(a.pure)
# A redirected console pipe carries the readiness signal and shutdown request.
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="HexingEngine",
          icon=str(root / "assets" / "hexing.ico"), console=True, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="runtime", upx=False)
