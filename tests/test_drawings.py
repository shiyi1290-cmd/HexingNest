from pathlib import Path
import io

import pytest
from PIL import Image

from nesting.drawings import (
    DrawingImportError,
    NeedSize,
    export_dxf,
    export_pdf,
    export_svg,
    image_for,
    import_file,
)
from nesting.model import Part, Placement, Plan, Project


@pytest.fixture
def svg_file(tmp_path):
    p = tmp_path / "part.svg"
    p.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="50mm" '
        'viewBox="0 0 100 50"><path id="l" d="M 0,0 L 60,0 L 60,40 L 30,40 L 30,50 L 0,50 Z"/></svg>',
        encoding="utf-8",
    )
    return p


def test_import_svg_real_size(svg_file):
    parts, assets = import_file(svg_file)
    assert len(parts) == 1
    assert pytest.approx(parts[0].width, abs=0.01) == 60
    assert pytest.approx(parts[0].height, abs=0.01) == 50
    assert len(assets) == 1 and next(iter(assets)).endswith(".svg")
    assert parts[0].angles == (0, 90, 180, 270)


def test_import_svg_without_size_requests_calibration(tmp_path):
    p = tmp_path / "unitless.svg"
    p.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2 1"><rect width="2" height="1"/></svg>', encoding="utf-8")
    with pytest.raises(NeedSize) as err:
        import_file(p)
    assert err.value.ratio == pytest.approx(2)
    parts, _ = import_file(p, size=(200, 100))
    assert parts[0].width == pytest.approx(200)


def test_import_png_requires_size_when_no_dpi(tmp_path):
    p = tmp_path / "photo.png"
    Image.new("RGB", (80, 40), "red").save(p)
    with pytest.raises(NeedSize):
        import_file(p)
    parts, assets = import_file(p, size=(40, 20))
    assert parts[0].width == pytest.approx(40)
    assert parts[0].angles == (0,)
    assert image_for(parts[0], assets).size == (80, 40)


def test_svg_export_pdf_and_dxf(tmp_path, svg_file):
    parts, _ = import_file(svg_file)
    project = Project(width=100, height=90, sheets=1, margin=4, gap=2, parts=parts)
    plan = Plan(revision=1, placements=[Placement(parts[0].uid, 1, 1, 4, 4, 0)], unplaced=[])
    svg = export_svg(project, plan, tmp_path / "sheet.svg")
    assert len(svg) == 1 and svg[0].read_text(encoding="utf-8").startswith("<svg")
    pdf = tmp_path / "sheet.pdf"
    export_pdf(project, plan, pdf)
    assert pdf.read_bytes().startswith(b"%PDF")
    dxf = export_dxf(project, plan, tmp_path / "sheet.dxf")
    assert len(dxf) == 1 and dxf[0].is_file() and dxf[0].stat().st_size > 100


def test_bad_svg_is_rejected(tmp_path):
    p = tmp_path / "bad.svg"
    p.write_text('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0,0 C1,1 2,2 3,3"/></svg>', encoding="utf-8")
    with pytest.raises(DrawingImportError):
        import_file(p, size=(10, 10))


def test_unmeasured_svg_is_calibrated_and_unsupported_shapes_are_explicit(tmp_path):
    p = tmp_path / "unitless-no-viewport.svg"
    p.write_text('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0 L10 0 L10 5 L0 5 Z"/></svg>', encoding="utf-8")
    with pytest.raises(NeedSize) as err:
        import_file(p)
    assert err.value.ratio == pytest.approx(2)
    parts, _ = import_file(p, size=(100, 50))
    assert parts[0].width == pytest.approx(100)
    bad = tmp_path / "circle.svg"
    bad.write_text('<svg xmlns="http://www.w3.org/2000/svg"><circle cx="2" cy="2" r="2"/></svg>', encoding="utf-8")
    with pytest.raises(DrawingImportError, match="circle"):
        import_file(bad, size=(10, 10))


def test_unknown_dxf_units_need_calibration_and_bulge_is_not_a_line(tmp_path):
    import ezdxf
    p = tmp_path / "unknown.dxf"
    doc = ezdxf.new("R2010"); doc.header["$INSUNITS"] = 0
    doc.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 5)], close=True); doc.saveas(p)
    with pytest.raises(NeedSize) as err:
        import_file(p)
    assert err.value.ratio == pytest.approx(2)
    assert import_file(p, size=(100, 50))[0][0].width == pytest.approx(100)
    curved = tmp_path / "bulge.dxf"
    doc = ezdxf.new("R2010"); doc.header["$INSUNITS"] = 4
    doc.modelspace().add_lwpolyline([(0, 0, 0, 0, 1), (10, 0), (10, 5)], close=True); doc.saveas(curved)
    (part,),assets = import_file(curved)
    from nesting.drawings import import_warnings
    assert part.height == 10 and len(part.points)>3
    assert "0.04 mm" in import_warnings([part],assets)[0]


@pytest.mark.parametrize("svg_text", [
    '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 NaN 100"><rect width="50" height="50"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100"><rect width="50" height="50" transform="rotate(NaN)"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100"><rect width="50" height="50" transform="translate(inf,0)"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100"><rect width="50" height="50" transform="matrix(1,0,0,1,nan,0)"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100"><rect width="1e308" height="1e308"/></svg>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">' + '<g>' * 1500 + '<rect width="50" height="50"/>' + '</g>' * 1500 + '</svg>',
])
def test_malformed_svg_raises_drawing_import_error(tmp_path, svg_text):
    p = tmp_path / "hostile.svg"
    p.write_text(svg_text, encoding="utf-8")
    with pytest.raises(DrawingImportError):
        import_file(p)


def test_extreme_dxf_coordinate_raises_drawing_import_error(tmp_path):
    import ezdxf
    p = tmp_path / "huge.dxf"
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    doc.modelspace().add_lwpolyline([(0, 0), (1e308, 0), (1e308, 100), (0, 100)], close=True)
    doc.saveas(p)
    with pytest.raises(DrawingImportError):
        import_file(p)
