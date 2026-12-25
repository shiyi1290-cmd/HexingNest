"""Unpack a trusted local release, then exercise the actual tray, API and solver."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from zipfile import ZipFile

import httpx
from websockets.sync.client import connect


ROOT = Path(__file__).resolve().parents[1]


def solve(client, project, count):
    job = client.post(project + "/solve", json={}).raise_for_status().json()
    deadline = time.monotonic() + 240
    while job["status"] in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.25)
        job = client.get("/api/v1/jobs/" + job["id"]).raise_for_status().json()
    assert job["status"] == "completed", job
    canvas = client.get(project + "/canvas").raise_for_status().json()
    assert canvas["valid"] and not canvas["errors"], canvas["errors"]
    assert len(canvas["placements"]) == count and not canvas["unplaced"]
    print(f"solver: {count}/{count}, geometry errors: 0", flush=True)
    return canvas


def exercise(client, port, large, order=None):
    health = client.get("/api/v1/health").raise_for_status().json()
    assert health["status"] == "ok" and health["project_count"] == 3, health
    assert health["version"] == "0.6.1", health
    print("version:", health["version"], "demos:", health["project_count"], flush=True)
    for path in (ROOT / "web").rglob("*"):
        if path.is_file():
            url = "/" + path.relative_to(ROOT / "web").as_posix()
            response = client.get(url).raise_for_status()
            assert response.content == path.read_bytes(), url
            if path.suffix == ".js":
                assert "javascript" in response.headers["content-type"], url
                assert response.headers["cache-control"] == "no-store", url
    with connect(f"ws://127.0.0.1:{port}/api/v1/ws", proxy=None) as ws:
        assert json.loads(ws.recv(timeout=10))["kind"] == "hello"
        ws.send("ping")
        assert ws.recv(timeout=10) == "pong"
    print("web assets and WebSocket: OK", flush=True)
    stock = dict(name="打包验证", width=100, height=90, sheets=1, margin=4, gap=2)
    pid = client.post("/api/v1/projects", json=stock).raise_for_status().json()["id"]
    project = "/api/v1/projects/" + pid
    svg = ROOT / "examples" / "直角件.svg"
    result = client.post(project + "/parts/import", data={"quantities": "2"},
                         files={"files": (svg.name, svg.read_bytes(), "image/svg+xml")})
    assert result.raise_for_status().json()["added_qty"] == 2
    canvas = solve(client, project, 2)
    assert canvas["metrics"]["min_gap_mm"] == 2 and canvas["metrics"]["waste"] == 344
    formats = ("pdf", "svg", "dxf", "csv", "nest", "bundle")
    for fmt in formats:
        body = dict(format=fmt, plan_id=canvas["plan_id"])
        info = client.post(project + "/exports", json=body).raise_for_status().json()
        data = client.get(info["download_url"]).raise_for_status().content
        assert data and sha256(data).hexdigest() == info["sha256"]
        if fmt == "bundle":
            with ZipFile(BytesIO(data)) as z:
                assert z.testzip() is None and "manifest.json" in z.namelist()
        if fmt == "nest":
            again = client.post("/api/v1/projects/import-nest", files={"file": ("roundtrip.nest", data)})
            new_id = again.raise_for_status().json()["id"]
            restored = client.get("/api/v1/projects/" + new_id + "/canvas").raise_for_status().json()
            assert restored["valid"] and len(restored["placements"]) == 2
    print("export hashes:", ", ".join(formats), "| .nest roundtrip: OK", flush=True)
    batch = client.post("/api/v1/projects", json={**stock, "name": "清单验收"}).raise_for_status().json()
    parts = "/api/v1/projects/" + batch["id"] + "/parts"
    drawings = [("files", (n + ".svg", svg.read_bytes(), "image/svg+xml")) for n in "ABC"]
    added = client.post(parts + "/import", data={"quantities": ["2", "5", "2"]},
                        files=drawings).raise_for_status().json()
    assert [p["qty"] for p in added["project"]["parts"]] == [2, 5, 2]
    a, _, c = added["added_uids"]
    edited = client.patch(parts + "/batch", json={"uids": [c, a], "quantities": {a: 4, c: 7}})
    assert [p["qty"] for p in edited.raise_for_status().json()["parts"]] == [4, 5, 7]
    print("drawing counts: 2/5/2 -> 4/5/7, untouched row preserved", flush=True)
    if large or order:
        path = order or ROOT / "examples" / "实图衍生-300件.nest"
        imported = client.post("/api/v1/projects/import-nest",
                               files={"file": (path.name, path.read_bytes())}).raise_for_status().json()
        cv = solve(client, "/api/v1/projects/" + imported["id"], 300)
        print("sheets:", len(cv["per_sheet"]), "density:", round(cv["metrics"]["density"], 6),
              "usage:", round(cv["metrics"]["usage"], 6), flush=True)


def verify(archive, large, order=None):
    with tempfile.TemporaryDirectory(prefix="合形 便携验收 ") as temp:
        with ZipFile(archive) as z:
            assert z.testzip() is None and not any("/var/" in n for n in z.namelist())
            z.extractall(temp)
        exe, = Path(temp).glob("*/HexingNest.exe")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env = dict(os.environ, PATH=os.path.expandvars(r"%SystemRoot%\System32;%SystemRoot%"),
                   HEXING_PYTHON="missing-python.exe")
        for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "HEXING_DATA"):
            env.pop(key, None)
        args = [str(exe), "--background", "--port", str(port)]
        proc = subprocess.Popen(args, cwd=exe.parent, env=env)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=40) as client:
                for _ in range(240):
                    if proc.poll() is not None:
                        raise RuntimeError(f"Launcher exited early: {proc.returncode}")
                    try:
                        if client.get("/api/v1/health/live").is_success:
                            break
                    except httpx.ConnectError:
                        pass
                    time.sleep(0.25)
                else:
                    raise RuntimeError("Workbench startup timed out")
                exercise(client, port, large, order)
        finally:
            if proc.poll() is None:
                subprocess.run([*args, "--stop"], check=True, env=env, timeout=10)
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise
        assert proc.returncode == 0
        with socket.socket() as s:
            assert s.connect_ex(("127.0.0.1", port)) != 0
        print("tray shutdown: OK, port released")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--large", action="store_true", help="import and solve the 300-part example")
    parser.add_argument("--order", type=Path, help="use a separate 300-part .nest instead")
    args = parser.parse_args()
    verify(args.archive, args.large, args.order)
