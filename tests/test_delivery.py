"""Regression tests for production drawings, measurements and free-angle defaults."""
import base64
import io
from dataclasses import replace
from xml.etree import ElementTree as ET
from pathlib import Path
import pytest
from PIL import Image
from pypdf import PdfReader
from nesting.model import Project, Part, Plan, Placement, rectangle
from nesting.solver import solve
from nesting.validation import validate, metrics, min_distance
from nesting.drawings import import_file, DrawingImportError, NeedSize
from nesting.output import export_files

SAMPLES = Path(__file__).resolve().parents[1]/"examples"


def test_default_four_angle_import_nests_both_elbows():
    parts,assets = import_file(SAMPLES/"直角件.svg")
    assert parts[0].angles==(0,90,180,270)
    parts[0].qty = 2
    p = Project(100,90,1,4,2,parts,assets=assets)
    plan = solve(p)
    assert not validate(p,plan) and not plan.unplaced
    assert metrics(p,plan)["waste"]==344 and min_distance(p,plan,1)==2


@pytest.mark.parametrize("angle",[0,90,180,270])
def test_colored_bitmap_export_orientation_and_coordinates(tmp_path,angle):
    src = tmp_path/"方向.png"
    im = Image.new("RGB",(18,12),"red")
    im.paste((0,255,0),(0,0,5,4))
    im.paste((0,0,255),(12,8,18,12))
    im.save(src)
    parts,assets = import_file(src,size=(36,24))
    parts[0].angles = (angle,)
    doc = Project(110,80,1,2,2,parts,assets=assets)
    layout = Plan(0,[Placement(parts[0].uid,1,1,10,20,angle)])
    path, = export_files(doc,layout,tmp_path/"方向.svg")
    node = ET.parse(path).find(".//{*}image")
    raw = next(v for v in node.attrib.values() if v.startswith("data:image/"))
    svg_im = Image.open(io.BytesIO(base64.b64decode(raw.split(",",1)[1])))
    ref = im.rotate(angle,expand=True)
    assert float(node.get("width"))==ref.width*2
    assert float(node.get("height"))==ref.height*2
    assert float(node.get("x"))==10 and float(node.get("y"))==80-20-ref.height*2
    assert svg_im.convert("RGB").tobytes()==ref.tobytes()
    pdf, = export_files(doc,layout,tmp_path/"方向.pdf")
    page, = PdfReader(pdf).pages
    embedded, = list(page.images)
    assert embedded.image.convert("RGB").tobytes()==ref.tobytes()


@pytest.mark.parametrize("d",["M0 0 C2 1 3 1 4 0 L4 5 L0 5 Z","M0 0 L20 0 L20 20 Z M3 3 L4 3 L4 4 Z",
                               "M0 0 L4 0 L4 4 L0 4","M0 0 L4 4 L4 0 L0 4 Z"])
def test_bad_path_never_silently_changes_shape(tmp_path,d):
    f = tmp_path/"错误轮廓.svg"
    f.write_text(f'<svg width="20mm" height="20mm" viewBox="0 0 20 20"><path d="{d}"/></svg>')
    with pytest.raises(DrawingImportError):
        import_file(f)


def test_svg_without_physical_units_needs_confirmation(tmp_path):
    file = tmp_path/"无单位.svg"
    file.write_text('<svg width="100" height="100" viewBox="0 0 100 100"><rect width="20" height="50"/></svg>')
    with pytest.raises(NeedSize):
        import_file(file)
    parts,_=import_file(file,size=(200,200))
    assert (parts[0].width,parts[0].height)==(40,100)


def test_real_300_dpi(tmp_path):
    f = tmp_path/"300dpi.jpg"
    Image.new("RGB",(1200,600),"orange").save(f,dpi=(300,300))
    parts,_ = import_file(f)
    assert (parts[0].width,parts[0].height)==(101.6,50.8)


def test_mm_reference_roundtrip(tmp_path):
    part = Part("r","100mm 标尺",rectangle(100,10),angles=(0,))
    p = Project(125,80,1,2,2,[part])
    plan = solve(p)
    for ext in ["svg","dxf","pdf"]:
        dest, = export_files(p,plan,tmp_path/("实物图."+ext))
        if ext!="pdf":
            pieces,_=import_file(dest)
            assert len(pieces)==1 and pieces[0].width==pytest.approx(100,abs=.01)
        else:
            ops = PdfReader(dest).pages[0].get_contents().operations
            xs = [float(args[0])*25.4/72 for args,op in ops if op in {b"m",b"l"}]
            assert max(xs)-min(xs)==pytest.approx(100,abs=.01)


def test_angled_edges_and_oriented_pins():
    p = Project(150,125,2,2.01,1.42,[
        Part("tri","斜边零件",[(0,0),(70,0),(21,40)],3),
        Part("r","小方片",rectangle(14,12),3)])
    plan = solve(p)
    assert not validate(p,plan) and not plan.unplaced
    locked = plan.placements[0]
    second = solve(p,[locked])
    assert locked in second.placements and not validate(p,second)


def test_multi_sheet_identifiers_and_no_image_squashing(tmp_path):
    p = Project(40,30,3,2,2,[Part("a","压板",rectangle(30,20),3,(0,))])
    pl=solve(p)
    assert not validate(p,pl) and len(pl.placements)==3
    assert [d.name for d in export_files(p,pl,tmp_path/"板.svg")]==["板-01.svg","板-02.svg","板-03.svg"]
    assert [d.name for d in export_files(p,pl,tmp_path/"板.dxf")]==["板-01.dxf","板-02.dxf","板-03.dxf"]
    path, = export_files(p,pl,tmp_path/"板.pdf")
    assert len(PdfReader(path).pages)==3
