"""Build small, redistributable inputs and sample documents from scratch."""
from pathlib import Path
import io
import sys
from dataclasses import replace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from PIL import Image,ImageDraw
from nesting import examples
from nesting.storage import save_project,load_project
from nesting.solver import solve
from nesting.output import export_files


def main():
    out = ROOT/"examples"
    out.mkdir(exist_ok=True)
    (out/"直角件.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="60mm" height="80mm" viewBox="0 0 60 80">'
        '<path id="bracket" d="M 0 80 L 60 80 L 60 40 L 30 40 L 30 0 L 0 0 Z" fill="#42b9a8"/></svg>',
        encoding="utf-8")
    for stem,pair in [("异形混排",examples.demo()),("双L形相扣",examples.elbow())]:
        f = out/(stem+".nest")
        save_project(f,*pair)
        assert load_project(f)[:2]==pair
    # A geometrical landscape tile with an unambiguous up direction.
    pic = Image.new("RGB",(350,490),"#d6eeed")
    d = ImageDraw.Draw(pic)
    d.ellipse((180,70,278,168),fill="#f1ae54")
    d.polygon([(0,300),(160,114),(360,333),(350,490),(0,490)],fill="#67bcaf")
    d.polygon([(0,332),(110,245),(212,320),(350,215),(350,490),(0,490)],fill="#287b75")
    d.polygon([(0,330),(350,385),(350,490),(0,490)],fill="#173c53")
    asset = "山景卡片.png"
    pic.save(out/asset,dpi=(254,254))
    p = examples.photos()
    p.assets[asset] = (out/asset).read_bytes()
    p.parts[0] = replace(p.parts[0],name="山景卡片",asset=asset)
    plan = solve(p)
    assert len(plan.placements)==26
    save_project(out/"A4照片拼版.nest",p,plan)
    export_files(*examples.elbow(),out/"直角件相扣.dxf",replace_existing=True)
    print("Examples:",sorted(x.name for x in out.iterdir()))


if __name__=="__main__":
    main()
