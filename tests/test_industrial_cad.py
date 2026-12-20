"""CAD batch and physical-geometry regression tests; no web or user files required."""
from collections import Counter
from math import dist, pi
from pathlib import Path
from random import Random
import re
from xml.etree import ElementTree as ET

import ezdxf
from pypdf import PdfReader
import pytest
from shapely import Polygon
from shapely.affinity import translate

from nesting.drawings import (DrawingImportError, NeedSize, export_dxf, export_pdf,
                              export_svg, import_file, import_warnings)
from nesting.model import Part, Plan, Placement, Project, rectangle, world, world_holes
from nesting.storage import load_project, save_project
from nesting.validation import validate


def document():
    return ezdxf.new("R2010", units=4)


def read(doc, tmp_path, name="批量图纸.dxf", **kwargs):
    path = tmp_path/name
    doc.saveas(path)
    return import_file(path,**kwargs)


def test_300_unsorted_reversible_line_loops_and_svg_reimport(tmp_path):
    """1,800 interleaved LINEs, 300 concave pieces; no inferred holes."""
    doc = document()
    rng = Random(108)
    edges = []
    for i in range(300):
        x,y = (i%20)*42,(i//20)*43
        width = 10+i/100
        pts = [(x,y),(x+width,y),(x+width,y+5),(x+7,y+4),(x+6,y+12),(x,y+8)]
        for a,b in zip(pts,pts[1:]+pts[:1]):
            edges.append((a,b) if rng.randrange(2) else (b,a))
    rng.shuffle(edges)
    for a,b in edges:
        doc.modelspace().add_line(a,b)
    parts,assets = read(doc,tmp_path)
    assert len(parts)==300 and not import_warnings(parts,assets)
    assert len({p.name for p in parts})==300 and len({p.uid for p in parts})==300
    assert sorted(p.width for p in parts)==pytest.approx([10+i/100 for i in range(300)])
    assert all(len(p.points)==6 and not p.holes for p in parts)
    # Hostile ID punctuation, non-ASCII names and leading digits must never
    # invalidate XML or collide after UID sanitization.
    parts[0].uid = '123-甲"&'
    parts[1].uid = '123-乙"&'
    project = Project(900,700,1,2,1,parts,assets=assets)
    entries = [Placement(p.uid,1,1,3+i%20*42,3+i//20*43,i%4*90) for i,p in enumerate(parts)]
    plan = Plan(0,entries)
    assert not validate(project,plan)
    (dxf,) = export_dxf(project,plan,tmp_path/"测试.dxf")
    (svg,) = export_svg(project,plan,tmp_path/"测试.svg")
    ids = [el.get("id") for el in ET.parse(svg).findall(".//{*}polygon")]
    assert len(set(ids))==len(ids)==300
    assert all(re.fullmatch("[A-Za-z][a-zA-Z0-9._-]*",v) for v in ids)
    for path in (dxf,svg):
        restored,_ = import_file(path)
        assert len(restored)==300
        for p,q,pose in zip(parts,restored,entries):
            expected = Polygon(world(p,pose))
            actual = translate(Polygon(q.points),pose.x,pose.y)
            assert expected.symmetric_difference(actual).area<1e-8


def test_large_transformed_svg_does_not_scale_translations_twice(tmp_path):
    path = tmp_path/"比例.svg"
    path.write_text('<svg width="500mm" height="500mm" viewBox="0 0 250 250">'+
        ''.join(f'<g transform="translate({i%20*12} {i//20*12})"><rect width="10" height="10"/></g>'
                for i in range(300))+'</svg>',encoding="utf-8")
    parts,_ = import_file(path)
    assert len(parts)==300 and all(p.width==p.height==20 for p in parts)


@pytest.mark.parametrize("kind",["LWPOLYLINE","POLYLINE"])
@pytest.mark.parametrize("bulge",[-1,1])
def test_bulge_orientation_and_semicircle_extrema(tmp_path,kind,bulge):
    doc = document()
    points = [(0,0),(20,0),(20,15),(0,15)]
    if kind=="LWPOLYLINE":
        doc.modelspace().add_lwpolyline([(x,y,bulge if i==0 else 0)
                                         for i,(x,y) in enumerate(points)],format="xyb",close=True)
    else:
        line = doc.modelspace().add_polyline2d(points,close=True)
        line.vertices[0].dxf.bulge = bulge
    (part,),assets = read(doc,tmp_path)
    assert part.height==(25 if bulge>0 else 15)
    assert part.area==pytest.approx(300+bulge*50*pi,abs=1.2)
    assert part.width==20
    assert import_warnings([part],assets) and next(iter(assets.values()))==(tmp_path/"批量图纸.dxf").read_bytes()


def test_rolling_arcs_are_joined_in_either_direction(tmp_path):
    doc = document()
    m = doc.modelspace()
    m.add_line((10,0.003),(50,0))
    m.add_arc((10,10),10,90,270)
    m.add_line((10,20),(50,20))
    m.add_arc((50,10),10,270,90)
    (part,),assets = read(doc,tmp_path)
    assert (part.width,part.height)==(60,20)
    assert part.area==pytest.approx(800+100*pi,abs=2)
    assert "0.04 mm" in import_warnings([part],assets)[0]


def test_dxf_units_calibrated_before_arc_sampling_and_grid(tmp_path):
    doc = document()
    doc.header["$INSUNITS"] = 0
    doc.modelspace().add_circle((30,-4),1)
    with pytest.raises(NeedSize) as exc:
        read(doc,tmp_path)
    assert exc.value.ratio==pytest.approx(1)
    (part,),_ = read(doc,tmp_path,size=(500,500))
    assert part.width==part.height==500
    # Both chord endpoints and all chord midpoints must remain within
    # 0.04 mm chord + 0.01 mm two-dimensional grid allowance.
    for a,b in zip(part.points,part.points[1:]+part.points[:1]):
        mid = ((a[0]+b[0])/2,(a[1]+b[1])/2)
        assert abs(dist(mid,(250,250))-250)<.05
        assert abs(dist(a,(250,250))-250)<.01


def test_negative_z_ocs_and_source_preserved_after_project_reopen(tmp_path):
    doc = document()
    m = doc.modelspace()
    m.add_lwpolyline([(20,20),(60,20),(60,55),(20,55)],close=True)
    m.add_circle((-31,32,1e-11),3,dxfattribs={"extrusion":(0,0,-1)})
    (part,),assets = read(doc,tmp_path)
    assert len(part.holes)==1
    assert Polygon(part.holes[0]).bounds==(8.,9.,14.,15.)
    project = Project(75,70,1,1,1,[part],assets=assets)
    plan = Plan(0,[Placement(part.uid,1,1,7,4,270)])
    assert not validate(project,plan)
    save_project(tmp_path/"可移动.nest",project,plan)
    restored,layout,_ = load_project(tmp_path/"可移动.nest")
    assert restored==project and layout==plan and import_warnings(restored.parts,restored.assets)
    (part2,),assets2 = read(doc,tmp_path)
    assert part.uid!=part2.uid and not set(assets).intersection(assets2)


@pytest.mark.parametrize("angle",[0,90,180,270])
def test_every_export_keeps_off_center_holes_and_orientation(tmp_path,angle):
    doc = document()
    m = doc.modelspace()
    m.add_circle((30,42),3)
    m.add_lwpolyline([(15,15),(68,15),(67,36),(49,57),(15,57)],close=True)
    m.add_lwpolyline([(40,23),(48,23),(50,28),(40,28)],close=True)
    (part,),assets = read(doc,tmp_path)
    assert len(part.holes)==2
    project = Project(140,120,1,5,1,[part],assets=assets)
    pose = Placement(part.uid,1,1,13,24,angle)
    plan = Plan(0,[pose])
    expected = Polygon(world(part,pose),world_holes(part,pose))
    assert not validate(project,plan)
    (dxf,) = export_dxf(project,plan,tmp_path/"带孔.dxf")
    layers = Counter(e.dxf.layer for e in ezdxf.readfile(dxf).modelspace())
    assert layers=={"SHEET_1":1,"HOLES_1":2}
    (restored,),_ = import_file(dxf)
    actual = translate(Polygon(restored.points,restored.holes),pose.x,pose.y)
    assert actual.symmetric_difference(expected).area<1e-8
    (svg,) = export_svg(project,plan,tmp_path/"带孔.svg")
    path = ET.parse(svg).find(".//{*}path")
    assert path.get("fill-rule")=="evenodd"
    rings = [[tuple(map(float,pt.split(","))) for pt in subpath.split()]
             for subpath in re.findall(r"M (.*?) Z",path.get("d"))]
    assert Polygon(rings[0],rings[1:]).equals(expected)
    (restored,),_ = import_file(svg)
    assert translate(Polygon(restored.points,restored.holes),pose.x,pose.y).symmetric_difference(expected).area<1e-8
    pdf = tmp_path/"带孔.pdf"
    export_pdf(project,plan,pdf)
    ops = PdfReader(pdf).pages[0].get_contents().operations
    assert sum(op==b"m" for _,op in ops)==3 and any(op==b"B*" for _,op in ops)


@pytest.mark.parametrize("error",["开口","分叉","多层嵌套","交叠","三维","块"])
def test_ambiguous_or_spatial_geometry_is_rejected(tmp_path,error):
    doc = document()
    m = doc.modelspace()
    if error=="开口":
        m.add_line((0,0),(10,0))
    elif error=="分叉":
        for point in [(10,0),(0,10),(0,-10)]:
            m.add_line((0,0),point)
    elif error=="多层嵌套":
        for r in [8,15,3]:
            m.add_circle((0,0),r)
    elif error=="交叠":
        m.add_circle((0,0),6)
        m.add_circle((8,0),6)
    elif error=="三维":
        m.add_line((0,0,0),(10,5,20))
    else:
        doc.blocks.new("FRAME")
        m.add_blockref("FRAME",(0,0))
    with pytest.raises(DrawingImportError,match="二维" if error=="三维" else error):
        read(doc,tmp_path)


def test_300_holed_parts_export_and_reimport(tmp_path):
    parts = []
    slots = []
    for i in range(300):
        width = 60+i/100
        part = Part(f"p{i:03d}","支架",[(0,0),(width,0),(width,35),(30,30),(5,35),(0,10)],
                    holes=[[(5,4),(9,4),(9,9),(5,9)],[(16,10),(22,8),(23,13),(16,13)]])
        parts.append(part)
        slots.append(Placement(part.uid,1,1,5+(i%20)*78,5+(i//20)*78,(i%4)*90))
    project = Project(1600,1200,1,4,2,parts)
    plan = Plan(0,slots)
    assert not validate(project,plan)
    (dxf,) = export_dxf(project,plan,tmp_path/"300件.dxf")
    (svg,) = export_svg(project,plan,tmp_path/"300件.svg")
    for path in (dxf,svg):
        restored,_ = import_file(path)
        assert len(restored)==300 and sum(len(p.holes) for p in restored)==600
        for p,q,pose in zip(parts,restored,slots):
            expected = Polygon(world(p,pose),world_holes(p,pose))
            actual = translate(Polygon(q.points,q.holes),pose.x,pose.y)
            assert expected.symmetric_difference(actual).area<1e-8
            local = lambda ring:[(round(x-pose.x,2),round(y-pose.y,2)) for x,y in ring]
            assert q.points==local(world(p,pose))
            assert q.holes==[local(r) for r in world_holes(p,pose)]


def test_compound_svg_transform_relative_moves_and_calibration(tmp_path):
    path = tmp_path/"矩阵.svg"
    path.write_text('<svg><g transform="translate(61 20)"><path fill-rule="evenodd" '
                    'transform="matrix(2 0 0 2 5 3)" d="M10 10h30v20h-30z '
                    'm2 4 h3v2h-3z m10 1 h5v5h-5z"/></g></svg>',encoding="utf-8")
    with pytest.raises(NeedSize):
        import_file(path)
    (part,),_ = import_file(path,size=(60,40))
    assert (part.width,part.height)==(60,40)
    assert [Polygon(r).bounds for r in part.holes]==[(4.,28.,10.,32.),(24.,20.,34.,30.)]


@pytest.mark.parametrize("rule,subpaths",[
    ("","M1 1 H5 V5 H1 Z"),("nonzero","M1 1 H5 V5 H1 Z"),
    ("evenodd","M40 40 H45 V45 H40 Z"),  # second exterior
    ("evenodd","M1 1 H15 V15 H1 Z M3 3 H5 V5 H3 Z"),  # hole in a hole
    ("evenodd","M1 1 H8 V8 H1 Z M3 2 H10 V6 H3 Z"),  # overlap
    ("evenodd","M1 1 H8 V8 H1 Z M8 8 H10 V10 H8 Z"),  # point contact
    ("evenodd","M0 2 H4 V5 H0 Z"),  # touches exterior
    ("evenodd","M0.003 2 H4 V5 H0.003 Z"),  # closes gap after snapping
    ("evenodd","M1 1 L5 5 L5 1 L1 5 Z"),  # crossing
    ("evenodd","M1 1 H4 V5 H1"),  # open
    ("evenodd","M1 1 Q2 2 3 3 L4 1 Z"),  # unsupported curve
])
def test_reject_ambiguous_svg_compounds(tmp_path,rule,subpaths):
    svg = tmp_path/"invalid.svg"
    svg.write_text('<svg width="100mm" height="100mm" viewBox="0 0 100 100">'
                   f'<path fill-rule="{rule}" d="M0 0 H30 V30 H0 Z {subpaths}"/></svg>')
    with pytest.raises(DrawingImportError):
        import_file(svg)


def _roundtrip_files(project, plan, tmp_path):
    assert validate(project, plan) == []
    dxf, = export_dxf(project, plan, tmp_path / "plan.dxf")
    svg, = export_svg(project, plan, tmp_path / "plan.svg")
    pdf = tmp_path / "plan.pdf"
    export_pdf(project, plan, pdf)
    assert len(PdfReader(pdf).pages) == 1
    return dxf, svg


def test_hole_nested_dxf_cut_order_and_dxf_svg_roundtrip(tmp_path):
    parts = [
        Part("A", "外框", rectangle(90, 90), holes=[[(10, 10), (80, 10), (80, 80), (10, 80)]]),
        Part("B", "内框", rectangle(50, 50), holes=[[(10, 10), (40, 10), (40, 40), (10, 40)]]),
        Part("C", "方块", rectangle(10, 10)),
    ]
    project = Project(110, 110, 1, 5, 2, parts, allow_hole_nesting=True)
    plan = Plan(0, [Placement(uid, 1, 1, xy, xy, 0) for uid, xy in zip("ABC", (10, 30, 50))])
    dxf, svg = _roundtrip_files(project, plan, tmp_path)
    cuts = [(e.dxf.layer, Polygon(e.get_points("xy")).area)
            for e in ezdxf.readfile(dxf).modelspace()]
    assert cuts == [("SHEET_1", 100), ("HOLES_1", 900), ("SHEET_1", 2500),
                    ("HOLES_1", 4900), ("SHEET_1", 8100)]
    for path in (dxf, svg):
        restored, _ = import_file(path)
        assert sorted((len(p.holes), Polygon(p.points, p.holes).area) for p in restored) == [
            (0, 100), (1, 1600), (1, 3200)]


def test_arbitrary_angle_export_and_reimport(tmp_path):
    part = Part("A", "偏心孔", rectangle(30, 18), angles=(37,),
                holes=[[(3, 4), (10, 4), (10, 9), (3, 9)]])
    project = Project(100, 100, parts=[part])
    pose = Placement("A", 1, 1, 20, 20, 37)
    expected = Polygon(world(part, pose), world_holes(part, pose))
    for path in _roundtrip_files(project, Plan(0, [pose]), tmp_path):
        (restored,), _ = import_file(path)
        actual = translate(Polygon(restored.points, restored.holes), pose.x, pose.y)
        assert actual.symmetric_difference(expected).area < 0.05


def test_zero_gap_hole_nested_svg_roundtrip(tmp_path):
    outer = Part("A", "外框", rectangle(60, 60), holes=[[(10, 10), (50, 10), (50, 50), (10, 50)]])
    inner = Part("B", "内块", rectangle(40, 40))
    project = Project(100, 100, 1, 5, 0, [outer, inner], allow_hole_nesting=True)
    plan = Plan(0, [Placement("A", 1, 1, 10, 10, 0), Placement("B", 1, 1, 20, 20, 0)])
    assert validate(project, plan) == []
    svg, = export_svg(project, plan, tmp_path / "zero_gap.svg")
    restored, _ = import_file(svg)
    assert sorted((len(p.holes), round(Polygon(p.points, p.holes).area, 2)) for p in restored) == [
        (0, 1600.0), (1, 2000.0)]
