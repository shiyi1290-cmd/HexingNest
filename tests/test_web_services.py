"""Direct tests of the workbench request, origin and file-service boundaries."""

from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

from fastapi import Request, WebSocket
from pydantic import ValidationError
import pytest

from hexing_web.runtime import same_origin
from hexing_web.schemas import Batch, Export, Lock, Move, PartFields, ProjectFields, Review, Solve, Stock
from hexing_web.services import (create_export, import_drawings, resolve_project_fields,
                                 save_project_edit, sha256_file, validate_stock)
from hexing_web.settings import DEFAULT_PRESETS, Settings
from hexing_web.store import Store
from nesting.examples import elbow
from nesting.storage import load_project


def test_schema_values_strip_whitespace_omit_none_and_use_copy_alias():
    move = Move(uid="  L  ", copy=1, x=0, dy=None)
    assert move.copy_index == 1
    assert move.lock_after is None
    assert move.values() == {"uid": "L", "copy": 1, "x": 0, "snap": False}
    lock = Lock(action="toggle", uid="L", copy=2)
    assert lock.values() == {"action": "toggle", "uid": "L", "copy": 2}


@pytest.mark.parametrize("model, fields", [
    (ProjectFields, {"unknown": 1}),
    (Stock, {"name": "  "}),
    (Stock, {"width": float("inf")}),
    (Stock, {"height": float("nan")}),
    (Stock, {"thickness_mm": -1}),
    (Stock, {"sheets": True}),
    (Batch, {"uids": ["L"], "qty": 0}),
    (Batch, {"uids": ["L"], "angles": [0, "90"]}),
    (Move, {"uid": "L", "copy_index": 1}),
    (Solve, {"free_angle_step": 20}),
    (Export, {"format": "zip"}),
    (Stock, {"width": 1e308}),
    (Stock, {"unit_price_m2": 1_000_001}),
    (Stock, {"thickness_mm": 10_001}),
    (Stock, {"notes": "a" * 4001}),
    (ProjectFields, {"code": "c" * 121}),
    (PartFields, {"kind": "rect", "width": 1e308, "height": 50}),
    (Move, {"uid": "L", "copy": 1, "dx": 100_001}),
    (Review, {"review_status": "approved", "review_note": "n" * 4001}),
])
def test_schemas_reject_invalid_fields(model, fields):
    with pytest.raises(ValidationError):
        model.model_validate(fields)


def test_load_project_rejects_zip_slip_asset(tmp_path):
    bad = tmp_path / "trav.nest"
    doc = {
        "schema": 2,
        "unit": "mm",
        "project": {"width": 200, "height": 200, "sheets": 1, "margin": 5, "gap": 2,
                    "revision": 0, "allow_hole_nesting": False, "parts": []},
        "plan": None,
        "locks": [],
        "assets": ["../../evil.png"],
    }
    with ZipFile(bad, "w") as zf:
        zf.writestr("project.json", json.dumps(doc))
        zf.writestr("assets/../../evil.png", b"fake")
    with pytest.raises(ValueError, match="素材名称无效"):
        load_project(bad, verify=False)


@pytest.mark.parametrize("scheme, headers, expected", [
    ("http", {}, True),
    ("http", {"origin": "http://LOCALHOST:8780", "sec-fetch-site": "same-origin"}, True),
    ("http", {"referer": "http://localhost:8780/studio", "sec-fetch-site": "none"}, True),
    ("http", {"origin": "http://localhost:8781"}, False),
    ("http", {"origin": "http://localhost:8780", "referer": "http://other.test/"}, False),
    ("http", {"sec-fetch-site": "same-site"}, False),
    ("http", {"sec-fetch-site": "cross-site", "origin": "http://localhost:8780"}, False),
    ("ws", {"origin": "http://localhost:8780"}, True),
    ("wss", {"origin": "https://localhost:8780"}, True),
    ("wss", {"origin": "http://localhost:8780"}, False),
    ("ws", {"origin": "http://["}, False),
    ("https", {"referer": "https://[broken"}, False),
])
def test_same_origin(scheme, headers, expected):
    pairs = {"host": "localhost:8780", **headers}
    scope = dict(scheme=scheme, path="/", headers=[(k.encode(), v.encode()) for k, v in pairs.items()])
    if scheme in ("ws", "wss"):
        request = WebSocket(dict(scope, type="websocket"), receive=None, send=None)
    else:
        request = Request(dict(scope, type="http"))
    assert same_origin(request) is expected


def test_validate_stock():
    project = validate_stock(DEFAULT_PRESETS[0] | {"width": 80, "height": 60, "sheets": 3})
    assert (project.width, project.height, project.sheets) == (80, 60, 3)


@pytest.mark.parametrize("changes, message", [
    ({"width": 0}, "板材宽度和高度必须大于 0。"),
    ({"gap": -1}, "边距和件距不得小于 0。"),
    ({"height": 20, "margin": 10}, "边距过大，板材没有可用区域。"),
    ({"sheets": 0}, "可用板材张数必须是正整数。"),
])
def test_invalid_stock(changes, message):
    with pytest.raises(ValueError) as exc:
        validate_stock(DEFAULT_PRESETS[0] | changes)
    assert str(exc.value) == message


def test_import_drawings_rejects_unknown_suffix():
    upload = SimpleNamespace(filename="part.svg.txt", file=BytesIO())
    with pytest.raises(ValueError, match="请上传 SVG、DXF、PNG、JPEG、BMP 或 TIFF 图纸。"):
        import_drawings([upload], None, "contain")


def test_import_svg_preserves_name_dimensions_and_source():
    svg = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 20">'
           b'<rect width="40" height="20"/></svg>')
    upload = SimpleNamespace(filename="面板.SVG", file=BytesIO(svg))
    parts, assets, warnings = import_drawings([upload], (80, 40), "contain")
    assert [(p.name, p.width, p.height) for p in parts] == [("面板", 80, 40)]
    assert list(assets.values()) == [svg]
    assert warnings == []


@pytest.fixture()
def store(tmp_path):
    settings = Settings(data=tmp_path / "data", examples_dir=tmp_path, trials_dir=tmp_path)
    with closing(Store(settings)) as db:
        yield db


def test_project_preset_overrides_and_geometry_edit(store):
    preset = store.presets()[0]
    body = ProjectFields(preset_id=preset["id"], name="面板", width=300)
    fields = resolve_project_fields(store, body)
    assert fields == DEFAULT_PRESETS[0] | {"name": "面板", "width": 300}
    project = validate_stock(fields)
    pid = store.create_project(project, fields)
    revision = project.revision
    project.width = 350
    with store.write():
        result = save_project_edit(store, pid, project, "project.updated", "调整板宽")
    assert result["revision"] == revision + 1
    assert store.document(pid)[1].width == 350
    assert store.audit_log("project.updated", 1)[0]["target"] == pid


def test_export_bundle_digests_and_manifest(store):
    project, plan = elbow()
    pid = store.create_project(project, {"name": "双L"}, plan=plan)
    record = create_export(store, pid, Export(format="bundle"))
    path = store.data / "exports" / record["id"] / record["filename"]
    assert record["sha256"] == sha256_file(path) == sha256(path.read_bytes()).hexdigest()
    assert record["size_bytes"] == path.stat().st_size
    with ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["project_id"] == pid
        assert manifest["plan_id"] == store.project(pid)["active_plan_id"]
        assert manifest["placed"] == 2 and manifest["unplaced"] == 0
        names = sorted(set(archive.namelist()) - {"manifest.json"})
        assert {Path(name).suffix for name in names} == {".pdf", ".svg", ".csv", ".nest", ".dxf"}
        assert [entry["name"] for entry in manifest["files"]] == names
        for entry in manifest["files"]:
            content = archive.read(entry["name"])
            assert entry["size_bytes"] == len(content)
            assert entry["sha256"] == sha256(content).hexdigest()
