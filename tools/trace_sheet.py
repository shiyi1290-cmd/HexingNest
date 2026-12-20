"""Draw representative DXFs and their exact descendants from the 300-part order.

Run from the project root with the project's Python. No source CAD is edited.
Original and adapted designs: minilogique/plate-z, GPL-3.0, see references/plate-z.
"""
from functools import lru_cache
import os
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont
from shapely import Polygon
from shapely.affinity import affine_transform

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nesting.drawings import import_file
from nesting.variants import make_reference_order, source_info


W, H, S = 1728, 1492, 3
MARGIN, COL = 48, 544
INK = "#132e41"
LINE = "#cfdee3"
MUTED = "#536d7b"
TEAL = "#258e88"
ORANGE = "#ffae52"
FONTDIR = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
# Family and two actual IDs from the 300-piece order; no stand-in geometry.
SELECTION = ((4, 1, 6), (6, 1, 5), (1, 4, 1), (7, 8, 3), (2, 2, 7), (3, 3, 6))


@lru_cache(maxsize=None)
def face(size, bold=False):
    return ImageFont.truetype(str(FONTDIR / ("msyhbd.ttc" if bold else "msyh.ttc")), size*S)


def original_in_variant(base, variant):
    """Registration via the preserved hole pattern, independent of added features."""
    old = [pt for hole in base.holes for pt in hole]
    new = [pt for hole in variant.holes[:len(base.holes)] for pt in hole]
    assert len(old)==len(new) and old, variant.uid
    def center(points):
        return tuple(sum(values)/len(points) for values in zip(*points))
    (x,y),(a,b) = center(old),center(new)
    scale = sum((u-x)*(c-a)+(v-y)*(d-b) for (u,v),(c,d) in zip(old,new)) / sum(
        (u-x)**2+(v-y)**2 for u,v in old)
    tx,ty = a-scale*x,b-scale*y
    offset = max(max(abs(u*scale+tx-c), abs(v*scale+ty-d)) for (u,v),(c,d) in zip(old,new))
    assert offset<.012, (variant.uid, offset)
    return affine_transform(Polygon(base.points),[scale,0,0,scale,tx,ty])


def prepare():
    order = make_reference_order(300)
    by_id = order.by_id()
    assert len(by_id)==order.count==300
    assert sum(source_info(part)["kind"]=="原图" for part in order.parts)==7
    rows = []
    for family,first,second in SELECTION:
        group = [by_id[f"Z{family:02d}-{serial:03d}"] for serial in (0,first,second)]
        source = source_info(group[0])["source"]
        source_path = ROOT/"references"/"plate-z"/source
        (cad,),_ = import_file(source_path)
        assert cad.points==group[0].points and cad.holes==group[0].holes, source
        for part in group:
            assert source_info(part)["source"]==source
            assert Polygon(part.points,part.holes).is_valid
        rows.append(group)
    return rows


class Plate:
    def __init__(self):
        self.image = Image.new("RGB",(W*S,H*S),"white")
        self.draw = ImageDraw.Draw(self.image)

    def text(self,x,y,s,size=20,color=INK,bold=False,anchor="lm",limit=None):
        font = face(size,bold)
        if limit:
            assert self.draw.textlength(s,font=font)<=limit*S, (s,limit)
        self.draw.text((round(x*S),round(y*S)),s,font=font,fill=color,anchor=anchor)

    def rect(self,x0,y0,x1,y1,fill):
        self.draw.rectangle((x0*S,y0*S,x1*S,y1*S),fill=fill)

    def line(self,x0,y0,x1,y1,fill=LINE,width=1):
        self.draw.line((x0*S,y0*S,x1*S,y1*S),fill=fill,width=round(width*S))

    def figure(self,base,part,cx,cy,w,h,bg):
        scale = min(w/part.width,h/part.height)
        def map_ring(ring):
            return [(round((cx+(u-part.width/2)*scale)*S),
                     round((cy-(v-part.height/2)*scale)*S)) for u,v in ring]
        outline = map_ring(part.points)
        self.draw.polygon(outline,fill=TEAL)
        if base is not part:
            original = original_in_variant(base,part)
            ext = Polygon(part.points).difference(original)
            for feature in getattr(ext,"geoms",[ext]):
                if feature.geom_type=="Polygon" and feature.area>part.area*.0003:
                    self.draw.polygon(map_ring(feature.exterior.coords),fill=ORANGE)
        self.draw.line(outline+[outline[0]],fill="#104d55",width=round(1.55*S),joint="curve")
        for hole in part.holes:
            ring = map_ring(hole)
            self.draw.polygon(ring,fill=bg)
            self.draw.line(ring+[ring[0]],fill="#194955",width=round(1.05*S),joint="curve")

    def render(self,rows):
        self.rect(0,0,W,158,INK)
        self.rect(50,43,58,88,ORANGE)
        self.text(80,63,"从原始图纸到衍生零件",44,"white",True)
        self.text(50,120,"300 件混排工程中，7 件取自原图，293 件为衍生设计。下表选取 6 组对照。",21,"#d2e4e9")
        self.rect(1194,45,1220,70,"#4fc9ba")
        self.text(1236,57,"沿用的轮廓",21,"white",True)
        self.rect(1430,45,1456,70,ORANGE)
        self.text(1472,57,"新增的轮廓",21,"white",True)
        self.text(W-50,119,"各图独立缩放   /   宽 × 高，单位 mm",20,"#d2e4e9",anchor="rm")
        self.rect(0,158,W,227,"#e8f1f3")
        for i,title in enumerate(("原始 DXF 零件","衍生件 A","衍生件 B")):
            x = MARGIN+i*COL
            self.text(x+COL/2,191,title,25,INK,True,"mm")
        y = 227
        for r,group in enumerate(rows):
            wide = r==len(rows)-1
            row_h = 169 if wide else 195
            bg = "#f4f8f9" if r%2 else "#ffffff"
            self.rect(0,y,W,y+row_h,bg)
            self.line(MARGIN,y,W-MARGIN,y)
            for j,part in enumerate(group):
                x = MARGIN+j*COL
                label = part.name.split("·",1)[-1].split()[0]
                size = f"{part.width:.2f} × {part.height:.2f}"
                extra = len(part.holes)-len(group[0].holes)
                note = f"原有 {len(part.holes)} 处内孔" if j==0 else f"新增 {extra} 处孔槽"
                if wide:
                    self.figure(group[0],part,x+COL/2,y+58,462,86,bg)
                    self.text(x+36,y+127,label,22,INK,True)
                    self.text(x+166,y+127,part.uid,17,MUTED)
                    self.text(x+COL-35,y+127,size,19,INK,False,"rm")
                else:
                    self.figure(group[0],part,x+141,y+row_h/2,237,153,bg)
                    self.text(x+290,y+46,label,25,INK,True,limit=242)
                    self.text(x+290,y+81,part.uid,18,MUTED)
                    self.text(x+290,y+118,size,21,INK,True,limit=242)
                    self.text(x+290,y+151,note,17,MUTED)
            y += row_h
        for i in (1,2):
            self.line(MARGIN+i*COL,175,MARGIN+i*COL,y-17,LINE)
        self.line(MARGIN,y,W-MARGIN,y,INK,1.6)
        self.text(MARGIN,y+35,"原始图纸：github.com/minilogique/plate-z    ·    GPL-3.0",18,MUTED)
        self.text(W-MARGIN,y+35,"原图圆弧按折线显示。衍生件用于排样测试，未经制造验证。",18,MUTED,anchor="rm")
        self.text(MARGIN,y+77,"合形排样    /    零件结构对照",20,TEAL,True)
        self.text(W-MARGIN,y+77,"PLATE-Z    /    300",18,MUTED,True,anchor="rm")
        return self.image.resize((W,H),Image.Resampling.LANCZOS)


def main():
    target = ROOT/"qa"/"v011"/"零件原型与变体.png"
    target.parent.mkdir(parents=True,exist_ok=True)
    rows = prepare()
    result = Plate().render(rows)
    result.save(target)
    with Image.open(target) as verify:
        assert verify.size==(W,H) and verify.mode=="RGB"
        verify.verify()
    print(target)
    print("Verified 6 source DXFs and 12 traceable part variants.")


if __name__=="__main__":
    main()
