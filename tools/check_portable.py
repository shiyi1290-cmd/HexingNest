"""Validate a relocated binary copy without any development paths in its PATH."""
import os
import shutil
import subprocess
import sys
import tempfile
import json
from pathlib import Path
from hashlib import sha256
from zipfile import ZipFile
from pypdf import PdfReader
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
bundle=ROOT/"release"/"合形排样-0.2.0-Windows-x64.zip"
platform=sys.argv[1] if len(sys.argv)>1 else "offscreen"
assert platform in ["windows","offscreen"]
output=ROOT/"qa"/"v011"/("解压验收-"+platform)
output.mkdir(parents=True,exist_ok=True)
with tempfile.TemporaryDirectory(prefix="异地 复测-",dir=ROOT/"qa") as temp:
    with ZipFile(bundle) as z:
        assert z.testzip() is None
        z.extractall(temp)
    app=Path(temp)/"合形排样"
    exe=app/"合形排样.exe"
    assert sha256(exe.read_bytes()).digest()==sha256((ROOT/"dist"/"合形排样-0.2.0"/exe.name).read_bytes()).digest()
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(("PYTHON","QT_","VIRTUAL_ENV","CONDA"))}
    env["QT_QPA_PLATFORM"]=platform
    system=os.environ["SystemRoot"]
    env["PATH"]=os.pathsep.join((str(Path(system)/"System32"),system))
    assert not shutil.which("python",path=env["PATH"])
    start=subprocess.STARTUPINFO()
    start.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    start.wShowWindow = subprocess.SW_HIDE
    result=subprocess.run([str(exe),"--smoke-test",str(output)],cwd=temp,env=env,timeout=90,
                          startupinfo=start,creationflags=subprocess.CREATE_NO_WINDOW)
    print("extracted executable exit:",result.returncode,flush=True)
    data=json.loads((output/"smoke.json").read_text(encoding="utf-8"))
    print(data,flush=True)
    assert result.returncode==0 and data["status"]=="PASS" and data["frozen"] and data["platform"]==platform
    assert len(PdfReader(output/"拼版.pdf").pages)==2
    p,=PdfReader(output/"排样图.pdf").pages
    dims = [float(v)*25.4/72 for v in [p.mediabox.width,p.mediabox.height]]
    assert max(abs(v-expected) for v,expected in zip(dims,[100,90]))<.01
    svg=ET.parse(output/"排样图.svg").getroot()
    assert svg.get("width")=="100mm" and len(svg.findall(".//{*}polygon"))==2
    assert len(list((app/"示例工程").glob("*.nest")))==9
    assert data["batch"]["placed"]==300 and data["batch"]["holes"]==3046
    print("Verified PDF dimensions, SVG contours, 25+1 pages, 300-part batch and nine projects. No Python on child PATH.")
