"""Integration tests for the local HexingNest FastAPI workbench and runner."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from threading import Event
import time
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from hexing_web import documents, runner
from hexing_web.app import create_app
from hexing_web.settings import Settings
from nesting import storage
from nesting.model import Part, Placement, Plan, Project, rectangle

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def client(tmp_path):
    app = create_app(Settings(data=tmp_path / "var"))
    with TestClient(app) as tc:
        yield tc


def _wait_job(client, job_id, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in ("completed", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"Job {job_id} did not finish within {timeout}s")


def _two_plans(client):
    store = client.app.state.store
    project = Project(parts=[Part("a", "A", rectangle(20, 10))])
    plan = Plan(0, [Placement("a", 1, 1, 30, 30, 0)])
    pid = store.create_project(project, {}, plan=plan)
    first = store.project(pid)["active_plan_id"]
    plan.placements[0].x = 60
    store.save(pid, project, plan)
    return pid, first, store.project(pid)["active_plan_id"]


@pytest.mark.parametrize("edit", ["move", "lock", "activate", "rename", "geometry"])
def test_solver_respects_intervening_edits(client, monkeypatch, edit):
    pid, first, _ = _two_plans(client)
    base = f"/api/v1/projects/{pid}"
    store = client.app.state.store
    ready, release = Event(), Event()
    events = []
    load = runner.load_compute_result

    def pause_before_save(*args):
        result = load(*args)
        ready.set()
        assert release.wait(15)
        return result

    monkeypatch.setattr(runner, "load_compute_result", pause_before_save)
    monkeypatch.setattr(client.app.state.runner, "signal", events.append)
    options = {"free_angle_step": 45} if edit == "rename" else {}
    jid = client.post(base + "/solve", json=options).json()["id"]
    try:
        assert ready.wait(15)
        if edit == "move":
            response = client.post(base + "/placements/transform", json=dict(uid="a", copy=1, dx=5))
        elif edit == "lock":
            response = client.post(base + "/locks", json=dict(uid="a", copy=1, action="lock"))
        elif edit == "activate":
            response = client.post(base + f"/plans/{first}/activate")
        elif edit == "rename":
            response = client.patch(base + "/parts/batch", json=dict(uids=["a"], name="新名称"))
        else:
            response = client.patch(base, json=dict(width=300))
        assert response.status_code == 200, response.text
        before = store.document(pid)
        archive = documents.project_path(store.data, pid)
        original = archive.read_bytes()
    finally:
        release.set()
    job = _wait_job(client, jid)
    assert job["status"] == "completed", job
    activated = edit == "rename"
    assert store.plan(pid, job["plan_id"])["is_active"] is activated
    if activated:
        assert store.document(pid)[1].parts[0].name == "新名称"
    else:
        assert store.document(pid) == before and archive.read_bytes() == original
        assert documents.plan_path(store.data, job["plan_id"]).exists()
    done, updated = events[-2:]
    assert done["kind"] == "job_done" and done["activated"] is activated
    assert updated["kind"] == "project_updated" and updated["activated"] is activated
    assert updated["plan_id"] == job["plan_id"]


def test_locks_survive_plan_switch_and_solve(client):
    pid, a, b = _two_plans(client)
    base = f"/api/v1/projects/{pid}"

    def activate(plan_id):
        return client.post(base + f"/plans/{plan_id}/activate").json()["locks"]

    for action in ("lock", "unlock", "lock_all", "clear", "toggle"):
        expected = [] if action in ("unlock", "clear") else [["a", 1]]
        assert client.post(base + "/locks", json=dict(action=action, uid="a", copy=1)).json()["locks"] == expected
        assert activate(a) == []
        assert activate(b) == expected
    job = client.post(base + "/solve", json={"use_locks": True}).json()
    assert job["options"]["fixed_count"] == 1
    assert _wait_job(client, job["id"])["status"] == "completed"
    canvas = client.get(base + "/canvas").json()
    assert canvas["locks"] == [["a", 1]] and canvas["placements"][0]["x"] == 60
    blocked = client.post(base + "/solve", json={"use_locks": False})
    assert blocked.status_code == 422 and "已锁定零件" in blocked.json()["detail"]
    client.post(base + "/locks", json=dict(action="unlock", uid="a", copy=1))
    unblocked = client.post(base + "/solve", json={"use_locks": False})
    assert unblocked.status_code == 202
    assert _wait_job(client, unblocked.json()["id"])["status"] == "completed"


def test_patch_geometry_and_price_preserves_stale_plan_cost(client):
    pid, _, plan_id = _two_plans(client)
    base = f"/api/v1/projects/{pid}"
    before = client.app.state.store.plan(pid, plan_id)["metrics"]["material_cost"]
    res = client.patch(base, json={"width": 300, "unit_price_m2": 999})
    assert res.status_code == 200
    after_row = client.app.state.store.plan(pid, plan_id)
    assert after_row["stale"] is True
    assert after_row["metrics"]["material_cost"] == before
    assert client.get(base + "/canvas").json()["stock"]["unit_price_m2"] == 999


def test_activate_emits_plan_id_and_inflight_solve_retains_deleted_photo(client, monkeypatch):
    # 1. activate broadcasts exact plan_id
    pid, first, _ = _two_plans(client)
    base = f"/api/v1/projects/{pid}"
    events = []
    monkeypatch.setattr(client.app.state.node, "signal", events.append)
    res = client.post(base + f"/plans/{first}/activate")
    assert res.status_code == 200
    assert events and events[-1]["kind"] == "project_updated" and events[-1]["plan_id"] == first

    # 2. deleting a photo part during its first solve retains asset locally for the late plan,
    #    while exported .nest still excludes the deleted photo.
    store = client.app.state.store
    from PIL import Image
    buf = BytesIO()
    Image.new("RGB", (8, 8), (20, 120, 200)).save(buf, format="PNG")
    photo_bytes = buf.getvalue()
    project = Project(parts=[Part("p", "照片", rectangle(10, 10), asset="photo.png"),
                             Part("v", "板件", rectangle(10, 10))],
                      assets={"photo.png": photo_bytes})
    photo_pid = store.create_project(project, {}, plan=None)
    photo_base = f"/api/v1/projects/{photo_pid}"
    ready, release = Event(), Event()
    orig_load = runner.load_compute_result

    def pause(*args):
        out = orig_load(*args)
        ready.set()
        assert release.wait(15)
        return out

    monkeypatch.setattr(runner, "load_compute_result", pause)
    jid = client.post(photo_base + "/solve", json={}).json()["id"]
    try:
        assert ready.wait(15)
        deleted = client.delete(photo_base + "/parts/p")
        assert deleted.status_code == 200
    finally:
        release.set()
    job = _wait_job(client, jid)
    assert job["status"] == "completed" and store.plan(photo_pid, job["plan_id"])["is_active"] is False
    asset_res = client.get(photo_base + "/assets/photo.png")
    assert asset_res.status_code == 200 and asset_res.content == photo_bytes
    old_proj = store.select_plan(photo_pid, job["plan_id"], allow_stale=True)[1]
    assert old_proj.assets["photo.png"] == photo_bytes
    with ZipFile(BytesIO(_export_nest(client, photo_base, "nest"))) as z:
        assert "assets/photo.png" not in z.namelist()


def _export_nest(client, base, fmt):
    record = client.post(base + "/exports", json={"format": fmt}).json()
    content = client.get(record["download_url"]).content
    if fmt == "bundle":
        with ZipFile(BytesIO(content)) as bundle:
            return bundle.read(next(name for name in bundle.namelist() if name.endswith(".nest")))
    return content


@pytest.mark.parametrize("history", [False, True])
def test_deleted_photo_only_retained_for_local_history(client, history):
    store = client.app.state.store
    project = Project(parts=[Part("p", "照片", rectangle(10, 10), asset="photo.png"),
                             Part("v", "板件", rectangle(10, 10))],
                      assets={"photo.png": b"photo", "unused.png": b"unused"})
    plan = Plan(0, [Placement("p", 1, 1, 10, 10, 0), Placement("v", 1, 1, 40, 10, 0)])
    pid = store.create_project(project, {}, plan=plan if history else None)
    previous = store.project(pid)
    base = f"/api/v1/projects/{pid}"
    with ZipFile(BytesIO(_export_nest(client, base, "nest"))) as archive:
        assert archive.read("assets/photo.png") == b"photo"
        assert "assets/unused.png" not in archive.namelist()
    deleted = client.delete(base + "/parts/p").json()
    current = store.document(pid)[1]
    assert current.assets == ({"photo.png": b"photo"} if history else {})
    if history:
        old = store.select_plan(pid, previous["active_plan_id"], allow_stale=True)[1]
        assert old.assets["photo.png"] == b"photo"
    store.save(pid, current, Plan(current.revision, plan.placements[1:]))
    copy_id = client.post(base + "/duplicate").json()["id"]
    assert documents.read_project_archive(store.data, copy_id)[0].assets == {}
    for fmt in ("nest", "bundle"):
        with ZipFile(BytesIO(_export_nest(client, base, fmt))) as archive:
            assert archive.namelist() == ["project.json"]
            assert json.loads(archive.read("project.json"))["assets"] == []
    assert previous["has_images"] and not deleted["has_images"]


def test_nest_metadata_roundtrip_and_old_archives(client, tmp_path):
    pid, _, _ = _two_plans(client)
    base = f"/api/v1/projects/{pid}"
    fields = dict(material="铝合金", thickness_mm=2.5, unit_price_m2=123.45, notes="首件复核")
    original = client.patch(base, json=dict(fields, name="原工程", code="HX-OLD")).json()
    for fmt in ("nest", "bundle"):
        content = _export_nest(client, base, fmt)
        with ZipFile(BytesIO(content)) as archive:
            assert json.loads(archive.read("project.json"))["metadata"] == dict(fields, name="原工程")
        assert storage.load_project(BytesIO(content)) == storage.load_project_with_meta(BytesIO(content))[:3]
        data = {"name": "表单名"} if fmt == "bundle" else {}
        imported = client.post("/api/v1/projects/import-nest", data=data,
                               files={"file": ("文件名.nest", content)}).json()
        assert {k: imported[k] for k in fields} == fields
        assert imported["code"] != original["code"] and imported["name"] == data.get("name", "文件名")
    path = tmp_path / "old.nest"
    storage.save_project(path, Project())
    assert storage.load_project_with_meta(path) == (Project(), None, set(), {})
    old = client.post("/api/v1/projects/import-nest", files={"file": ("old.nest", path.read_bytes())})
    assert old.status_code == 200 and old.json()["notes"] == ""


def test_import_nest_rejects_invalid_metadata(client):
    for value in (None, [], {"material": 1}, {"material": "a" * 121}, {"notes": "b" * 4001},
                  {"notes": None}, {"thickness_mm": -1}, {"thickness_mm": 10001},
                  {"thickness_mm": float("nan")}, {"unit_price_m2": float("inf")},
                  {"unit_price_m2": 1000001}, {"unit_price_m2": True}, {"unit_price_m2": "5"}):
        content = BytesIO()
        with ZipFile(content, "w") as z:
            z.writestr("project.json", json.dumps(dict(schema=2, unit="mm", assets=[], plan=None,
                       project=storage.project_data(Project()), metadata=value)))
        result = client.post("/api/v1/projects/import-nest", files={"file": ("bad.nest", content.getvalue())})
        assert result.status_code == 422, value


def test_web_health_auth_and_static_assets(client):
    index = client.get("/")
    assert index.status_code == 200
    assert index.headers.get("cache-control") == "no-store"
    for asset in (
        "/app.js",
        "/base.css",
        "/brand.svg",
        "/studio.js",
        "/studio/template.js",
        "/studio/bom.js",
        "/studio/dock.js",
        "/studio/import.js",
        "/studio/parts.js",
        "/studio/quantities.js",
        "/studio/inspector.js",
        "/studio/panels.js",
        "/studio/modals.js",
        "/canvas.js",
        "/canvas/geometry.js",
        "/canvas/photo.js",
        "/canvas/mini.js",
        "/canvas/overlays.js",
        "/compare.js",
        "/compare/metrics.js",
        "/compare/render.js",
        "/compare/modals.js",
        "/sheets.js",
        "/sheets/template.js",
        "/sheets/presets.js",
        "/sheets/exports.js",
        "/sheets/engine.js",
    ):
        res = client.get(asset)
        assert res.status_code == 200 and len(res.content) > 0
        if asset.endswith(".js"):
            assert "javascript" in res.headers.get("content-type", "").lower(), (asset, res.headers)
        if asset.endswith((".html", ".js", ".css")):
            assert res.headers.get("cache-control") == "no-store", (asset, res.headers)

    assert client.get("/api/v1/health/live").json() == {"ok": True}
    health = client.get("/api/v1/health").json()
    assert health["status"] == "ok"
    assert health["highs_version"]
    assert health["project_count"] == 3
    demo_names = {p["name"] for p in client.get("/api/v1/projects?source=demo").json()["items"]}
    assert demo_names == {"双L形相扣", "A4照片拼版", "实图原件-7件"}

    me = client.get("/api/v1/auth/me").json()
    assert me["mode"] == "local" and me["role"] == "admin"


def test_web_projects_crud_parametric_parts_and_canvas(client):
    created = client.post("/api/v1/projects", json={
        "name": "API 集成测试",
        "width": 300,
        "height": 200,
        "sheets": 1,
        "margin": 5,
        "gap": 2,
        "allow_hole_nesting": True,
    })
    assert created.status_code == 200, created.text
    pid = created.json()["id"]

    p1 = client.post(f"/api/v1/projects/{pid}/parts", json={
        "kind": "rect", "name": "矩形板", "width": 40, "height": 20, "qty": 2,
        "angles": [0, 90],
    }).json()
    p2 = client.post(f"/api/v1/projects/{pid}/parts", json={
        "kind": "l_shape", "name": "L形件", "width": 60, "height": 80, "qty": 1,
        "angles": [0, 180], "arm_width": 30, "arm_height": 40,
    }).json()
    p3 = client.post(f"/api/v1/projects/{pid}/parts", json={
        "kind": "frame", "name": "带孔框", "width": 80, "height": 60, "qty": 1,
        "angles": [0, 90], "hole_margin": 10,
    }).json()
    assert len(p1["parts"]) == 1 and len(p2["parts"]) == 2 and len(p3["parts"]) == 3

    uids = [p["uid"] for p in p3["parts"]]
    batched = client.patch(f"/api/v1/projects/{pid}/parts/batch", json={
        "uids": uids[:2], "qty": 3, "angles": [0, 90, 180, 270],
    })
    assert batched.status_code == 200, batched.text
    qty_map = {p["uid"]: p["qty"] for p in batched.json()["parts"]}
    assert qty_map[uids[0]] == 3 and qty_map[uids[1]] == 3

    canvas = client.get(f"/api/v1/projects/{pid}/canvas")
    assert canvas.status_code == 200, canvas.text
    data = canvas.json()
    assert data["stock"]["width"] == 300 and data["stock"]["height"] == 200
    assert len(data["parts"]) == 3

    detail = client.get(f"/api/v1/projects/{pid}").json()
    assert detail["holes_count"] >= 1

    # Form float parameters must reject NaN / Inf explicitly (beyond Pydantic JSON models).
    bad_size = client.post(
        f"/api/v1/projects/{pid}/parts/import",
        files=[("files", ("part.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml"))],
        data={"width_mm": "nan", "height_mm": "10"},
    )
    assert bad_size.status_code == 422

    assert client.delete(f"/api/v1/projects/{pid}").json()["deleted"] is True


def test_drawing_quantities_follow_files_and_batch_preserves_uid_order(client):
    pid = client.post("/api/v1/projects", json={"name": "清单"}).json()["id"]
    path = f"/api/v1/projects/{pid}"
    head = b'<svg xmlns="http://www.w3.org/2000/svg" width="80mm" height="40mm" viewBox="0 0 80 40">'
    rect = b'<rect width="10" height="20"/>'
    pair = head + rect + b'<rect x="25" width="12" height="24"/></svg>'
    files = [("files", ("a.svg", pair, "image/svg+xml")),
             ("files", ("b.svg", head + rect + b"</svg>", "image/svg+xml"))]
    result = client.post(path + "/parts/import", files=files, data={"quantities": ["2", "5"]})
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["added"] == 3 and data["added_qty"] == 9
    parts = data["project"]["parts"]
    assert [p["qty"] for p in parts] == [2, 2, 5]
    a, b, c = data["added_uids"]
    assert [a, b, c] == [p["uid"] for p in parts]
    response = client.patch(path + "/parts/batch",
                            json={"uids": [c, a], "quantities": {a: 8, c: 3}})
    assert response.status_code == 200, response.text
    edited = response.json()
    assert [p["qty"] for p in edited["parts"]] == [8, 2, 3]
    assert edited["revision"] == data["project"]["revision"] + 1
    assert [p["angles"] for p in edited["parts"]] == [p["angles"] for p in parts]
    for fields in ({"qty": 1, "quantities": {a: 2}}, {"quantities": {b: 2}},
                   {"quantities": {a: 3, c: 4}}, {"quantities": {a: True}},
                   {"quantities": {a: 0}}, {"quantities": {a: 100001}}):
        assert client.patch(path + "/parts/batch", json={"uids": [a], **fields}).status_code == 422
    assert client.get(path).json()["parts"] == edited["parts"]


def test_import_quantities_are_optional_and_invalid_batches_are_atomic(client):
    pid = client.post("/api/v1/projects", json={"name": "导入"}).json()["id"]
    path = f"/api/v1/projects/{pid}"
    svg = (b'<svg xmlns="http://www.w3.org/2000/svg" width="80mm" height="40mm" '
           b'viewBox="0 0 80 40"><rect width="30" height="20"/></svg>')
    item = ("files", ("one.svg", svg, "image/svg+xml"))
    for raw in (["2"], ["1", "2", "3"], ["2", "0"], ["2", "2.5"], ["2", "100001"]):
        response = client.post(path + "/parts/import", files=[item, item], data={"quantities": raw})
        assert response.status_code == 422
    response = client.post(path + "/parts/import", files=[
        item, ("files", ("broken.svg", b"<svg/>", "image/svg+xml"))])
    assert response.status_code == 422 and "broken.svg" in response.text
    assert client.get(path).json()["parts"] == []
    assert client.post(path + "/parts/import", files=[item]).json()["added_qty"] == 1
    result = client.post(path + "/parts/import", files=[item], data={"quantities": "100000"})
    assert result.status_code == 200 and result.json()["added_qty"] == 100000


def test_web_subprocess_solve_websocket_and_transform(client):
    pid = client.post("/api/v1/projects", json={
        "name": "双L求解测试",
        "width": 100, "height": 90, "sheets": 1, "margin": 4, "gap": 2,
        "allow_hole_nesting": False,
    }).json()["id"]
    client.post(f"/api/v1/projects/{pid}/parts", json={
        "kind": "l_shape", "name": "L件", "width": 60, "height": 80, "qty": 2,
        "angles": [0, 180], "arm_width": 30, "arm_height": 40,
    })

    with client.websocket_connect("/api/v1/ws") as ws:
        hello = ws.receive_json()
        assert hello["kind"] == "hello"
        ws.send_text("ping")
        assert ws.receive_text() == "pong"

        res = client.post(f"/api/v1/projects/{pid}/solve", json={"label": "双L验证"})
        assert res.status_code == 202, res.text
        jid = res.json()["id"]
        job = _wait_job(client, jid)
        assert job["status"] == "completed", job
        assert job["progress"] == 1.0

    canvas = client.get(f"/api/v1/projects/{pid}/canvas").json()
    assert canvas["valid"] is True and canvas["errors"] == []
    assert canvas["metrics"]["waste"] == 344.0
    assert canvas["metrics"]["min_gap_mm"] == 2.0
    assert len(canvas["placements"]) == 2

    first = canvas["placements"][0]
    second = canvas["placements"][1]
    assert first["outer"] and isinstance(first["holes"], list)

    # Illegal move overlapping/out of bounds must return 422 without changing plan.
    bad = client.post(f"/api/v1/projects/{pid}/placements/transform", json={
        "uid": first["uid"], "copy": first["copy"], "x": -10, "y": -10,
    })
    assert bad.status_code == 422
    unchanged = client.get(f"/api/v1/projects/{pid}/canvas").json()
    assert unchanged["plan_id"] == canvas["plan_id"]

    # Legal lock_all / clear / toggle flow.
    assert len(client.post(f"/api/v1/projects/{pid}/locks", json={"action": "lock_all"}).json()["locks"]) == 2
    assert client.post(f"/api/v1/projects/{pid}/locks", json={"action": "clear"}).json()["locks"] == []
    toggled = client.post(f"/api/v1/projects/{pid}/locks", json={
        "action": "toggle", "uid": second["uid"], "copy": second["copy"],
    }).json()["locks"]
    assert toggled == [[second["uid"], second["copy"]]]

    # Small valid shift away from margin and other part (if feasible) — move sheet size up slightly.
    # Instead verify valid transform on a roomy project.
    roomy = client.post("/api/v1/projects", json={
        "name": "拖拽测试", "width": 120, "height": 80, "sheets": 1, "margin": 4, "gap": 2,
    }).json()["id"]
    client.post(f"/api/v1/projects/{roomy}/parts", json={
        "kind": "rect", "name": "方块", "width": 20, "height": 20, "qty": 1, "angles": [0, 90],
    })
    rjob = _wait_job(client, client.post(f"/api/v1/projects/{roomy}/solve").json()["id"])
    assert rjob["status"] == "completed"
    pl = client.get(f"/api/v1/projects/{roomy}/canvas").json()["placements"][0]
    moved = client.post(f"/api/v1/projects/{roomy}/placements/transform", json={
        "uid": pl["uid"], "copy": pl["copy"], "x": 30.0, "y": 25.0, "lock_after": True,
    })
    assert moved.status_code == 200, moved.text
    mpl = moved.json()["placements"][0]
    assert mpl["x"] == 30.0 and mpl["y"] == 25.0 and mpl["locked"] is True


def test_web_plans_review_exports_and_backup(client):
    projects = client.get("/api/v1/projects").json()["items"]
    demo = next(p for p in projects if p["name"] == "双L形相扣")
    pid = demo["id"]
    plans = client.get(f"/api/v1/projects/{pid}/plans").json()["items"]
    assert plans
    plan_id = plans[0]["id"]

    activated = client.post(f"/api/v1/projects/{pid}/plans/{plan_id}/activate")
    assert activated.status_code == 200
    reviewed = client.post(f"/api/v1/projects/{pid}/plans/{plan_id}/review", json={
        "review_status": "approved", "review_note": "复核通过",
    })
    assert reviewed.status_code == 200
    assert reviewed.json()["review_status"] == "approved"

    for fmt in ("pdf", "svg", "dxf", "csv", "nest", "bundle"):
        rec = client.post(f"/api/v1/projects/{pid}/exports", json={"format": fmt, "plan_id": plan_id})
        assert rec.status_code == 200, (fmt, rec.text)
        info = rec.json()
        dl = client.get(info["download_url"])
        assert dl.status_code == 200
        assert sha256(dl.content).hexdigest() == info["sha256"]
        if fmt == "bundle":
            with ZipFile(BytesIO(dl.content)) as zf:
                assert "manifest.json" in zf.namelist()

    backup = client.post("/api/v1/ops/backup")
    assert backup.status_code == 200
    assert backup.content.startswith(b"SQLite format 3\x00")


def test_web_presets_audit_and_security(client):
    created = client.post("/api/v1/presets", json={
        "name": "测试板材", "width": 1200, "height": 800, "margin": 5, "gap": 2,
        "material": "Q235", "thickness_mm": 2.0, "unit_price_m2": 100.0,
    })
    assert created.status_code == 200, created.text
    preset_id = created.json()["id"]
    assert any(p["id"] == preset_id for p in client.get("/api/v1/presets").json()["items"])

    patched = client.patch(f"/api/v1/presets/{preset_id}", json={"unit_price_m2": 150.0})
    assert patched.status_code == 200 and patched.json()["unit_price_m2"] == 150.0
    assert client.delete(f"/api/v1/presets/{preset_id}").json()["deleted"] is True

    audit = client.get("/api/v1/audit?q=preset").json()["items"]
    assert len(audit) >= 3

    evil = client.post("/api/v1/presets", json={"name": "恶"}, headers={"Origin": "http://evil.example"})
    assert evil.status_code == 403


def test_web_run_py_check():
    proc = subprocess.run([sys.executable, "-B", str(ROOT / "run.py"), "check"],
                          cwd=str(ROOT), capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_web_extreme_inputs_hostile_imports_and_ws_binary(client):
    assert client.post("/api/v1/projects", json={
        "name": "极大板宽", "width": 1e308, "height": 500,
    }).status_code == 422
    assert client.post("/api/v1/projects", json={
        "name": "极大单价", "width": 500, "height": 500, "unit_price_m2": 1e308,
    }).status_code == 422

    pid = client.post("/api/v1/projects", json={
        "name": "边界回归", "width": 1000, "height": 1000,
    }).json()["id"]
    assert client.post(f"/api/v1/projects/{pid}/parts", json={
        "kind": "rect", "name": "极大件", "width": 1e308, "height": 50,
    }).status_code == 422
    assert client.post(
        f"/api/v1/projects/{pid}/parts/import",
        files=[("files", ("part.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml"))],
        data={"width_mm": "1e9", "height_mm": "50"},
    ).status_code == 422

    for idx, svg in enumerate((
        b'<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 NaN 100"><rect width="50" height="50"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100"><rect width="50" height="50" transform="rotate(NaN)"/></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">' + b'<g>' * 1500 + b'<rect width="50" height="50"/>' + b'</g>' * 1500 + b'</svg>',
    )):
        r = client.post(
            f"/api/v1/projects/{pid}/parts/import",
            files=[("files", (f"bad-{idx}.svg", svg, "image/svg+xml"))],
        )
        assert r.status_code == 422, (idx, r.status_code, r.text)

    import ezdxf
    from io import StringIO
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4
    doc.modelspace().add_lwpolyline([(0, 0), (1e308, 0), (1e308, 100), (0, 100)], close=True)
    buf_dxf = StringIO()
    doc.write(buf_dxf)
    assert client.post(
        f"/api/v1/projects/{pid}/parts/import",
        files=[("files", ("huge.dxf", buf_dxf.getvalue().encode("utf-8"), "application/dxf"))],
    ).status_code == 422

    # Zip Slip asset path traversal & oversized qty in .nest must return 422
    trav_buf = BytesIO()
    with ZipFile(trav_buf, "w") as zf:
        zf.writestr("project.json", json.dumps({
            "schema": 2, "unit": "mm",
            "project": {"width": 500, "height": 500, "sheets": 1, "margin": 5, "gap": 2,
                        "revision": 0, "allow_hole_nesting": False,
                        "parts": [{"uid": "P1", "name": "evil", "qty": 1, "angles": [0],
                                   "points": [[0, 0], [50, 0], [50, 50], [0, 50]], "holes": [],
                                   "asset": "../../evil.png", "fit": "contain"}]},
            "plan": None, "locks": [], "assets": ["../../evil.png"],
        }))
        zf.writestr("assets/../../evil.png", b"fake")
    assert client.post(
        "/api/v1/projects/import-nest",
        files={"file": ("trav.nest", trav_buf.getvalue(), "application/zip")},
    ).status_code == 422

    qty_buf = BytesIO()
    with ZipFile(qty_buf, "w") as zf:
        zf.writestr("project.json", json.dumps({
            "schema": 2, "unit": "mm",
            "project": {"width": 500, "height": 500, "sheets": 1, "margin": 5, "gap": 2,
                        "revision": 0, "allow_hole_nesting": True,
                        "parts": [{"uid": "P1", "name": "box", "qty": 5_000_000, "angles": [0, 90],
                                   "points": [[0, 0], [50, 0], [50, 50], [0, 50]], "holes": [],
                                   "asset": "", "fit": "contain"}]},
            "plan": None, "locks": [], "assets": [],
        }))
    assert client.post(
        "/api/v1/projects/import-nest",
        files={"file": ("hugeq.nest", qty_buf.getvalue(), "application/zip")},
    ).status_code == 422

    # WebSocket must ignore binary frames instead of crashing with KeyError: 'text'
    with client.websocket_connect("/api/v1/ws") as ws:
        assert ws.receive_json()["kind"] == "hello"
        ws.send_bytes(b"\x00\x01\x02\xff")
        ws.send_text("ping")
        assert ws.receive_text() == "pong"
