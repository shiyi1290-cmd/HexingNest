"""Render actual poses in the two validated plans, to an identical scale."""
from pathlib import Path
import sys
import shutil
from functools import lru_cache

from PIL import Image,ImageDraw,ImageFont

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from nesting.model import world,world_holes
from nesting.validation import validate,metrics
from nesting.storage import load_project

BASE=ROOT/"release"/"实图排样"
S=2
INK="#122d40"
TEAL="#087e73"
ORANGE="#ef9b3a"
MUTED="#4b6776"
LIGHT="#e8f0f3"
PARTS=["#49b6ab","#80b6cf","#e6ac5f","#57ada9","#93b5d9","#80b797","#bbabd5"]


@lru_cache(None)
def font(size,bold):
    return ImageFont.truetype("C:/Windows/Fonts/"+("msyhbd.ttc" if bold else "msyh.ttc"),int(S*size))


def text(d,x,y,s,size,color=INK,bold=False,anchor="lm"):
    d.text((x*S,y*S),s,fill=color,anchor=anchor,font=font(size,bold))


def rect(d,x,y,w,h,fill=None,outline=None,width=1):
    d.rectangle((int(x*S),int(y*S),int((x+w)*S),int((y+h)*S)),fill=fill,outline=outline,width=max(1,round(width*S)))


def draw_board(d,p,plan,x,y,w):
    assert not validate(p,plan) and not plan.unplaced
    scale=w/p.width
    h=p.height*scale
    parts=p.by_id()
    rings=[(parts[t.uid],world(parts[t.uid],t),world_holes(parts[t.uid],t)) for t in plan.placements]
    pts=[pt for _,contour,_ in rings for pt in contour]
    left,right=min(a for a,b in pts),max(a for a,b in pts)
    low,high=min(b for a,b in pts),max(b for a,b in pts)
    rect(d,x,y,w,h,fill="#eef3f5",outline="#8ba1ad",width=1.25)
    rect(d,x+scale*left,y+(p.height-high)*scale,(right-left)*scale,(high-low)*scale,fill="#fff1d8")
    for part,outer,holes in rings:
        def tr(ring):
            return [(round(S*(x+a*scale)),round(S*(y+(p.height-b)*scale))) for a,b in ring]
        color=PARTS[int(part.uid[1:3])-1]
        d.polygon(tr(outer),fill=color,outline="#224a5b",width=max(1,round(S*w/2700)))
        for hole in holes:
            d.polygon(tr(hole),fill="#ffffff",outline="#41606c",width=max(1,round(S*w/4000)))
    r=x+right*scale
    for yy in range(round(y+1),round(y+h),9):
        d.line([(r*S,yy*S),(r*S,min(yy+5,y+h)*S)],fill=TEAL,width=2)
    width=p.width-right
    nw=x+w-r
    mid=r+nw/2
    text(d,mid,y+h/2-22,"右侧留白",min(22,nw/7.5),MUTED,False,"mm")
    text(d,mid,y+h/2+12,f"{width:.2f} mm",min(28,nw/6.5),TEAL,True,"mm")
    d.line([((r+7)*S,(y+h/2+45)*S),((x+w-7)*S,(y+h/2+45)*S)],fill=TEAL,width=S)
    for xx in (r+7,x+w-7):
        d.line([(xx*S,(y+h/2+39)*S),(xx*S,(y+h/2+51)*S)],fill=TEAL,width=2*S)
    return right-left,high-low,width


def main():
    before,after=[load_project(BASE/"300件"/name)[:2] for name in ("对照-仅外接框定位.nest","实图衍生-300件.nest")]
    assert before[0]==after[0]
    w,h=1760,1660
    base=Image.new("RGB",(w*S,h*S),"white")
    d=ImageDraw.Draw(base)
    rect(d,0,0,w,147,INK)
    rect(d,43,33,8,45,"#ffb357")
    text(d,70,54,"300 件异形零件  /  同板排样对照",39,"white",True)
    text(d,45,112,"2440 × 1220 mm    ·    板边 8 mm    ·    件距 2 mm    ·    相同零件、角度和板材，等比例绘制",21,"#d6e6ed")
    text(d,w-45,53,"7 件原图   +   293 件衍生设计",24,"#91e4da",True,"rm")
    text(d,w-45,110,"3,046 个内孔与槽均已保留",21,"#d6e6ed",False,"rm")
    data=[]
    for j,(p,pl) in enumerate((before,after)):
        y=183+j*670
        rect(d,43,y,1200,600,"white")
        width,height,clear=draw_board(d,p,pl,43,y,1200)
        m=metrics(p,pl)
        data.append((m,clear))
        x=1292
        text(d,x,y+23,"01    外接框排样" if j==0 else "02    真实轮廓排样",30,INK if j==0 else TEAL,True)
        text(d,x,y+71,"只按每件的宽高找位置" if j==0 else "沿凹口和斜边寻找可放区域",20,MUTED)
        rect(d,x,y+111,420,2,LIGHT)
        for k,(caption,val) in enumerate([
            ("排样紧密度",f"{m['density']:.2%}"),
            ("范围内空隙（含内孔）",f"{m['waste']/1e6:.4f} m²"),
            ("排样范围  /  mm",f"{width:.2f} × {height:.2f}"),
            ("实际排入",f"{len(pl.placements)} / 300 件")]):
            top=y+149+k*112
            text(d,x,top,caption,21,MUTED)
            text(d,x,top+49,val,38 if k<2 else 31,TEAL if j==1 and k<2 else INK,True)
        if not j:
            rect(d,43,y+635,1670,1,"#c2d3db")
    m0,c0=data[0]
    m1,c1=data[1]
    rect(d,0,1491,w,100,"#e4f4f0")
    text(d,43,1540,f"右侧连续留白增加 {c1-c0:.2f} mm",31,TEAL,True)
    text(d,684,1540,f"范围内空隙减少 {1-m1['waste']/m0['waste']:.2%}",30,TEAL,True)
    text(d,w-44,1540,"两组均用 1 张板，未减少用板张数",22,MUTED,False,"rm")
    text(d,43,1625,"浅橙色为件间空隙，白色为内孔，外部灰色留白不计入空隙。圆弧按折线计算，示例未作制造验证。",19,MUTED)
    text(d,w-43,1625,"minilogique / plate-z    ·    GPL-3.0",18,MUTED,False,"rm")
    base.resize((w,h),Image.Resampling.LANCZOS).save(BASE/"300件排样对比.png")
    p,pl=after
    detail=Image.new("RGB",(3300*S,1650*S),"white")
    draw_board(ImageDraw.Draw(detail),p,pl,0,0,3300)
    detail.resize((3300,1650),Image.Resampling.LANCZOS).save(BASE/"300件"/"全板高清图.png")
    print("Compared verified plans; clear width increase",round(c1-c0,2),"mm")


if __name__=="__main__":
    main()
