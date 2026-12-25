"""Build the Windows x64 workbench in a fresh directory, never in a user's var/."""
from hashlib import sha256
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from release_assets import ROOT, collect_licenses
from hexing_web import __version__


PACKAGES = """
annotated-doc annotated-types anyio certifi charset-normalizer click colorama defusedxml
ezdxf fastapi fonttools h11 highspy httpcore httptools httpx idna numpy opentelemetry-api
packaging pillow psutil pydantic pydantic-core pyinstaller pyinstaller-hooks-contrib
pyparsing python-dotenv python-multipart pyyaml reportlab shapely starlette typing-extensions
typing-inspection uvicorn watchfiles websockets
""".split()


def build():
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise SystemExit("请使用 Windows x64 上的 64 位 Python 构建。")
    os.environ["PYTHONUTF8"] = "1"
    out = ROOT / "release"
    out.mkdir(exist_ok=True)
    (ROOT / "build").mkdir(exist_ok=True)
    name = f"HexingNest-{__version__}-Windows-x64"
    archive = out / (name + ".zip")
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as temp:
        app = Path(temp) / name
        app.mkdir()
        subprocess.run([sys.executable, "-m", "PyInstaller", "--log-level", "WARN",
                        "--distpath", str(app), "--workpath", str(Path(temp) / "work"),
                        "HexingNest.spec"], check=True, cwd=ROOT)
        shell = shutil.which("pwsh") or "powershell.exe"
        subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", "tools/windows/build.ps1",
                        "-OutputDirectory", str(app)], cwd=ROOT, check=True)
        subprocess.run([app / "runtime" / "HexingEngine.exe", "check"], cwd=app, check=True)
        collect_licenses(app / "第三方许可", PACKAGES)
        shutil.copytree(ROOT / "references" / "plate-z", app / "样件来源")
        shutil.copyfile(ROOT / "docs" / "工作台使用说明.txt", app / "使用说明.txt")
        with ZipFile(Path(temp) / "portable.zip", "w", ZIP_DEFLATED, compresslevel=6) as z:
            for file in sorted(app.rglob("*")):
                if file.is_file():
                    z.write(file, file.relative_to(temp).as_posix())
        with ZipFile(Path(temp) / "portable.zip") as z:
            if z.testzip() is not None:
                raise RuntimeError("压缩包完整性校验失败")
        os.replace(Path(temp) / "portable.zip", archive)
    digest = sha256(archive.read_bytes()).hexdigest()
    checksums = out / "SHA256SUMS.txt"
    checksums.write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    print(archive)
    print(checksums.read_text("ascii").strip())


if __name__ == "__main__":
    build()
