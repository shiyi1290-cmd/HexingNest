"""Prepare small, deterministic assets for the Windows release.

This script is intentionally independent of the build command: it can be run
on a clean checkout before PyInstaller.  It renders the same mark used by the
application (rather than inventing a second logo), writes a multi-size ICO,
and collects license texts for packages that are actually installed in the
release virtual environment.
"""
from __future__ import annotations

import argparse
import importlib.metadata as metadata
import os
from pathlib import Path
import re
import shutil
import sys


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
DIST = ROOT / "dist" / "合形排样-0.2.0"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def make_icon(path: Path) -> None:
    """Render nesting.style.MARK with Qt offscreen and save a multi-size ICO."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QByteArray, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtWidgets import QApplication
    from nesting.style import MARK

    app = QApplication.instance() or QApplication(["release-assets"])
    rendered = []
    for size in (16, 24, 32, 48, 64, 128, 256):
        image = QImage(size, size, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        QSvgRenderer(QByteArray(MARK.encode("utf-8"))).render(painter)
        painter.end()
        # Pillow writes an ICO containing all requested resolutions, preserving
        # the transparent background from Qt.
        rendered.append(image)

    from PIL import Image
    frames = []
    for image in rendered:
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        ptr = image.constBits()
        pil = Image.frombuffer("RGBA", (image.width(), image.height()), bytes(ptr), "raw", "RGBA", 0, 1).copy()
        frames.append(pil)
    path.parent.mkdir(parents=True, exist_ok=True)
    frames[-1].save(path, format="ICO", sizes=[(im.width, im.height) for im in frames], append_images=frames[:-1])


_PACKAGES = (
    "PySide6-Essentials", "shiboken6", "Shapely", "numpy", "Pillow",
    "reportlab", "ezdxf", "defusedxml", "PyInstaller", "charset_normalizer",
    "fonttools", "pyparsing", "typing_extensions", "highspy",
)


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)


def collect_licenses(destination: Path, packages=_PACKAGES) -> list[Path]:
    """Copy wheel license trees, including GEOS and bundled numerical libraries."""
    destination.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    manifest = []
    for package in packages:
        try:
            dist = metadata.distribution(package)
        except metadata.PackageNotFoundError:
            continue
        files = list(dist.files or ())
        prefix = f"{_safe_name(dist.metadata['Name'])}-{dist.version}"
        license_id = dist.metadata.get("License-Expression", "")
        manifest.append(f"{prefix} {license_id}".rstrip())
        for rel in files:
            if not re.search(r"license|copying|notice", str(rel), re.I):
                continue
            source = Path(dist.locate_file(rel))
            if not source.is_file() or source.suffix.lower() in (".py", ".pyc"):
                continue
            subpath = str(rel).replace("\\", "/").split(".dist-info/licenses/")[-1]
            target = destination / prefix / _safe_name(subpath)
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(source.read_bytes())
            written.append(target)
            manifest.append(f"  {target.name}")
    extra = {"Python-LICENSE.txt": Path(sys.base_prefix)/"LICENSE.txt"}
    git = shutil.which("git")
    if git:
        shared = Path(git).resolve().parents[1]/"mingw64/share/licenses/libunistring"
        extra.update({"LGPL-3.0.txt": shared/"LICENSE.LIB", "GPL-3.0.txt": shared/"LICENSE"})
    for name, source in extra.items():
        if not source.is_file():
            continue
        target = destination / name
        target.write_bytes(source.read_bytes())
        written.append(target)
        manifest.append(name)
    (destination / "清单.txt").write_text(
        "合形排样发布包随包许可证清单\n\n" + "\n".join(manifest) + "\n",
        encoding="utf-8",
    )
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--icon", action="store_true")
    parser.add_argument("--licenses", action="store_true")
    args = parser.parse_args(argv)
    if not args.icon and not args.licenses:
        args.icon = args.licenses = True
    if args.icon:
        make_icon(ASSETS / "hexing.ico")
        print(ASSETS / "hexing.ico")
    if args.licenses:
        print("licenses:", len(collect_licenses(DIST / "第三方许可")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
