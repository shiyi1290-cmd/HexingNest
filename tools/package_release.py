"""Create a transportable user ZIP and a separate reproducible source snapshot."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
import shutil

root = Path(__file__).resolve().parents[1]
dist = root/"dist"/"合形排样-0.2.0"
out = root/"release"
out.mkdir(exist_ok=True)
for title in ("使用说明.txt","版本说明.txt"):
    (dist/title).write_text((root/"docs"/title).read_text(encoding="utf-8-sig"),encoding="utf-8-sig")
shutil.copytree(root/"examples",dist/"示例工程",dirs_exist_ok=True)
sample=out/"实图排样"
sample.mkdir(exist_ok=True)
shutil.copyfile(root/"docs"/"实图样件说明.txt",sample/"先读我.txt")
shutil.copytree(root/"references"/"plate-z",dist/"样件来源",dirs_exist_ok=True)
shutil.copytree(root/"references"/"plate-z",sample/"原始DXF与许可",dirs_exist_ok=True)
shutil.copyfile(root/"qa"/"v011"/"零件原型与变体.png",sample/"零件原型与变体.png")
shutil.copyfile(root/"qa"/"v011"/"orders.json",sample/"复测数据.json")
shutil.copyfile(sample/"零件原型与变体.png",dist/"示例工程"/"零件原型与变体.png")
shutil.copyfile(sample/"300件排样对比.png",dist/"示例工程"/"300件排样对比.png")


def make(name,files,base,prefix):
    zipfile = out/name
    with ZipFile(zipfile,"w",compression=ZIP_DEFLATED,compresslevel=6) as z:
        for path in sorted(files):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix!=".pyc":
                z.write(path,prefix+"/"+path.relative_to(base).as_posix())
    with ZipFile(zipfile) as z:
        assert z.testzip() is None
        print(f"{name}: {len(z.namelist())} files, {zipfile.stat().st_size:,} bytes")
    return zipfile


sources = [root/f for f in ("main.py","requirements-lock.txt","合形排样.spec","README.md",".gitignore")]
for folder in ("nesting","tests","tools","assets","examples","docs","references"):
    sources.extend((root/folder).rglob("*"))
source = make("合形排样-0.2.0-源代码.zip",sources,root,"合形排样-源代码")
for place in [dist/"样件来源",sample/"原始DXF与许可"]:
    shutil.copyfile(source,place/"生成脚本与源码.zip")
binary = make("合形排样-0.2.0-Windows-x64.zip",dist.rglob("*"),dist,"合形排样")
jobs = make("实图排样-200至300件.zip",sample.rglob("*"),sample,"实图排样")
checks = out/"SHA256-0.2.0.txt"
checks.write_text("".join(f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                          for p in [binary,source,jobs,dist/"合形排样.exe"]),encoding="utf-8-sig")
print(checks.read_text(encoding="utf-8-sig"))
