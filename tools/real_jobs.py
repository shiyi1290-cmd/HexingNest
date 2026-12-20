"""Create and verify editable real-DXF-based jobs and a like-for-like baseline."""
import csv
import json
import sys
import time
import statistics
import shutil
from pathlib import Path
from dataclasses import replace
from hashlib import sha256
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from nesting.model import Project,rectangle,world,world_holes
from nesting.drawings import import_file,export_dxf,export_svg,export_pdf
from nesting.industrial import make_case
from nesting.variants import make_reference_order,source_info,SOURCES
from nesting.solver import solve,score
from nesting.storage import save_project,load_project
from nesting.validation import validate,validate_input,metrics,min_distance
from nesting.output import report
from shapely import Polygon

EXAMPLES = ROOT/"examples"
QA = ROOT/"qa"/"v011"
SAMPLE = ROOT/"release"/"实图排样"
REFERENCE = ROOT/"references"/"plate-z"


def calculate(p,order_name,attempts=1):
    assert not validate_input(p)
    timings=[]
    for i in range(attempts):
        t=time.perf_counter()
        result=solve(p)
        timings.append(time.perf_counter()-t)
        if i:
            assert result==pl
        pl=result
    assert not validate(p,pl) and not pl.unplaced
    m=metrics(p,pl)
    m.update(name=order_name,n=len(pl.placements),types=len(p.parts),
             holes=sum(len(t.holes)*t.qty for t in p.parts),
             min_gap=round(min_distance(p,pl,1),6),seconds=[round(t,4) for t in timings],
             median=round(statistics.median(timings),4),slowest=round(max(timings),4))
    pmap=p.by_id()
    bounds = [Polygon(world(pmap[t.uid],t)).bounds for t in pl.placements]
    m.update(width=round(max(b[2] for b in bounds)-min(b[0] for b in bounds),2),
             height=round(max(b[3] for b in bounds)-min(b[1] for b in bounds),2),
             gross_area=sum(Polygon(t.points).area*t.qty for t in p.parts),
             min_long_side=min(max(t.width,t.height) for t in p.parts),
             max_long_side=max(max(t.width,t.height) for t in p.parts))
    m["interpart_waste"]=m["box"]-m["gross_area"]
    dest=EXAMPLES/(order_name+".nest")
    save_project(dest,p,pl)
    assert load_project(dest)==(p,pl,set())
    print(order_name,m["n"],"placed,",m["holes"],"holes,",m["median"],"s,",round(m["density"]*100,2),"%",flush=True)
    return pl,m


def as_boxes(p):
    return replace(p,parts=[replace(q,points=rectangle(q.width,q.height),holes=[]) for q in p.parts])


def index(p,pl,file):
    positions = {t.uid:t for t in pl.placements}
    with open(file,"w",encoding="utf-8-sig",newline="") as f:
        out=csv.writer(f)
        out.writerow(["编号","名称","类别","原图文件","来源与改动","原始方向宽 mm","原始方向高 mm",
                      "孔槽数","净面积 mm²","板号","排样 X mm","排样 Y mm","角度 °"])
        for part in p.parts:
            data=source_info(part)
            item=positions[part.uid]
            out.writerow([part.uid,part.name,data["kind"],data["source"],data["change"],part.width,part.height,
                          len(part.holes),round(part.area,4),item.sheet,item.x,item.y,item.angle])


def loose_parts(p,dest):
    """Loose CAD entities make a reproducible input, not an alternative optimized plan."""
    import ezdxf
    from nesting.model import Placement, Plan
    save_project(dest/"待排工程.nest",p)
    doc=ezdxf.new("R2010")
    doc.header["$INSUNITS"]=4
    space=doc.modelspace()
    x,y,h=0,0,0
    poses=[]
    for part in p.parts:
        if x+part.width>2600 and x>0:
            x,y,h=0,round(y+h+30,2),0
        pos=Placement(part.uid,1,1,x,y,0)
        poses.append(pos)
        doc.layers.add(part.uid)
        for ring in [world(part,pos),*world_holes(part,pos)]:
            space.add_lwpolyline(ring,close=True,dxfattribs={"layer":part.uid})
        x=round(x+part.width+30,2)
        h=max(h,part.height)
    path=dest/"待排零件.dxf"
    doc.saveas(path)
    roundtrip(p,Plan(p.revision,poses),path)


def signature(outer,holes):
    # Compare independent of entity order, traversing direction and translation.
    geom=Polygon(outer,holes).normalize()
    return geom.wkb


def roundtrip(p,plan,path):
    from shapely import set_precision
    from shapely.affinity import translate
    parts,_=import_file(path)
    assert len(parts)==len(plan.placements)
    pmap=p.by_id()
    def normalized(geom):
        return set_precision(translate(geom,-geom.bounds[0],-geom.bounds[1]),.01).normalize().wkb
    got=Counter(normalized(Polygon(q.points,q.holes)) for q in parts)
    expected=Counter(normalized(Polygon(world(pmap[t.uid],t),world_holes(pmap[t.uid],t))) for t in plan.placements)
    assert got==expected, (path,len(got-expected),len(expected-got))
    print(path.suffix, "roundtrip OK",len(parts),sum(len(q.holes) for q in parts),flush=True)


def main():
    EXAMPLES.mkdir(exist_ok=True)
    SAMPLE.mkdir(exist_ok=True,parents=True)
    QA.mkdir(exist_ok=True,parents=True)
    results=[]
    for n in (300,200,256):
        p=make_reference_order(n)
        name=f"实图衍生-{n}件"
        pl,m=calculate(p,name,5 if "--repeat" in sys.argv else 1)
        dest=SAMPLE/f"{n}件"
        dest.mkdir(exist_ok=True)
        shutil.copyfile(EXAMPLES/(name+".nest"),dest/(name+".nest"))
        loose_parts(p,dest)
        export_dxf(p,pl,dest/"优化排样.dxf")
        export_svg(p,pl,dest/"优化排样.svg")
        export_pdf(p,pl,dest/"优化排样.pdf")
        index(p,pl,dest/"逐件来源与坐标.csv")
        for ext in ("dxf","svg"):
            roundtrip(p,pl,dest/("优化排样."+ext))
        simple=solve(as_boxes(p))
        assert not validate(p,simple)
        m["box_baseline"]=metrics(p,simple)
        m["box_missing"]=len(simple.unplaced)
        if not simple.unplaced:
            m["waste_reduction"]=1-m["waste"]/m["box_baseline"]["waste"]
            m["external_reduction"]=1-m["interpart_waste"]/(m["box_baseline"]["box"]-m["gross_area"])
        print("baseline:",m["box_baseline"],"missing",len(simple.unplaced),flush=True)
        if n==300:
            save_project(dest/"对照-仅外接框定位.nest",p,simple)
            export_dxf(p,simple,dest/"对照-仅外接框定位.dxf")
            ref=replace(p,width=680,height=220,parts=p.parts[:7])
            original,_=calculate(ref,"实图原件-7件")
            shutil.copyfile(EXAMPLES/"实图原件-7件.nest",SAMPLE/"实图原件-7件.nest")
            index(ref,original,SAMPLE/"原件索引.csv")
        results.append(m)
        (QA/"orders.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
    for n in (200,300):
        p=make_case(n)
        result,m=calculate(p,f"异形压力测试-{n}件")
        results.append(m)
    (QA/"orders.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
    shutil.copytree(REFERENCE,SAMPLE/"原始DXF与许可",dirs_exist_ok=True)
    print("real & stress sample batch complete")


if __name__=="__main__":
    main()
