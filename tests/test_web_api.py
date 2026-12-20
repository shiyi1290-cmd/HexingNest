"""Integration tests for the local HexingNest FastAPI workbench and runner."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import time
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from hexing_web.app import create_app
from hexing_web.settings import Settings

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


def test_web_health_auth_and_static_assets(client):
    assert client.get("/").status_code == 200
    for asset in ("/app.js", "/base.css", "/brand.svg"):
        res = client.get(asset)
        assert res.status_code == 200 and len(res.content) > 0

    assert client.get("/api/v1/health/live").json() == {"ok": True}
    health = client.get("/api/v1/health").json()
    assert health["status"] == "ok"
    assert health["highs_version"]
    assert health["project_count"] >= 9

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
    assert client.delete(f"/api/v1/projects/{pid}").json()["deleted"] is True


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
