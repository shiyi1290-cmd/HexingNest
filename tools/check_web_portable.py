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


def exercise(client, port, large):
    health = client.get("/api/v1/health").raise_for_status().json()
    assert health["status"] == "ok" and health["project_count"] == 14, health
    print("version:", health["version"], "demos:", health["project_count"], flush=True)
    for path in (ROOT / "web").iterdir():
        if path.is_file():
            assert client.get("/" + path.name).raise_for_status().content == path.read_bytes()
    with connect(f"ws://127.0.0.1:{port}/api/v1/ws", proxy=None) as ws:
        assert json.loads(ws.recv(timeout=10))["kind"] == "hello"
        ws.send("ping")
        assert ws.recv(timeout=10) == "pong"
    print("web assets and WebSocket: OK", flush=True)
    stock = dict(name="打包验证", width=100, height=90, sheets=1, margin=4, gap=2)
    pid = client.post("/api/v1/projects", json=stock).raise_for_status().json()["id"]
    project = "/api/v1/projects/" + pid
    svg = ROOT / "examples" / "直角件.svg"
    result = client.post(project + "/parts/import",
                         files={"files": (svg.name, svg.read_bytes(), "image/svg+xml")})
    uid = result.raise_for_status().json()["project"]["parts"][0]["uid"]
    client.patch(project + "/parts/batch", json=dict(uids=[uid], qty=2)).raise_for_status()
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
    if large:
        items = client.get("/api/v1/projects").raise_for_status().json()["items"]
        demo = next(p for p in items if p["name"] == "实图衍生-300件")
        solve(client, "/api/v1/projects/" + demo["id"], 300)


def verify(archive, large):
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
                exercise(client, port, large)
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
    parser.add_argument("--large", action="store_true", help="also solve the 300-part example")
    args = parser.parse_args()
    verify(args.archive, args.large)
