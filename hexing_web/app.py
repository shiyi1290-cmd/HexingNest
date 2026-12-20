"""HTTP and WebSocket API for the single-node HexingNest workbench."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager, suppress
import hashlib
from io import BytesIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import (APIRouter, FastAPI, File, Form, Query, Request,
                     Response, UploadFile, WebSocket, WebSocketDisconnect)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import highspy
from PIL import Image, UnidentifiedImageError
import psutil
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from nesting.drawings import import_file, import_warnings
from nesting.model import Project
from nesting.output import export_files
from nesting.storage import dumps, load_project, save_project

from . import __version__
from .geometry_api import canvas_payload, check_input, parametric_part, transform_placement
from .runner import Runner
from .settings import DEFAULT_PRESETS, Settings
from .store import META_FIELDS, STOCK_FIELDS, NotFound, Store, new_id, now

Name = Annotated[str, Field(min_length=1, max_length=180)]
Amount = Annotated[float, Field(ge=0)]
Quantity = Annotated[StrictInt, Field(gt=0, le=100000)]
Angles = Annotated[list[StrictInt], Field(min_length=1, max_length=360)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)

    def values(self):
        return self.model_dump(exclude_none=True, by_alias=True)


class Stock(Input):
    name: Name | None = None
    notes: str | None = None
    material: str | None = None
    thickness_mm: Amount | None = None
    unit_price_m2: Amount | None = None
    width: float | None = None
    height: float | None = None
    sheets: Quantity | None = None
    gap: float | None = None
    margin: float | None = None
    allow_hole_nesting: bool | None = None


class ProjectFields(Stock):
    code: str | None = None
    preset_id: str | None = None


class PartFields(Input):
    kind: Literal["rect", "l_shape", "frame"]
    name: Name = "标准件"
    width: float
    height: float
    qty: Quantity = 1
    angles: Angles = [0, 90, 180, 270]
    hole_margin: float | None = None
    arm_width: float | None = None
    arm_height: float | None = None


class Batch(Input):
    uids: list[str] = Field(min_length=1)
    qty: Quantity | None = None
    angles: Angles | None = None
    name: Name | None = None


class Move(Input):
    uid: str
    copy_index: StrictInt = Field(alias="copy")
    x: float | None = None
    y: float | None = None
    dx: float | None = None
    dy: float | None = None
    angle: StrictInt | None = None
    sheet: StrictInt | None = None
    lock_after: bool = True


class Lock(Input):
    action: Literal["toggle", "lock", "unlock", "clear", "lock_all"]
    uid: str | None = None
    copy_index: StrictInt | None = Field(None, alias="copy")


class Solve(Input):
    use_locks: bool = True
    allow_hole_nesting: bool | None = None
    free_angle_step: Literal[15, 30, 45] | None = None
    label: str = Field("", max_length=180)


class Review(Input):
    review_status: Literal["approved", "rejected", "unreviewed"]
    review_note: str | None = None


class Export(Input):
    format: Literal["pdf", "svg", "dxf", "csv", "nest", "bundle"]
    plan_id: str | None = None
    partial: bool = False


class Node:
    def __init__(self, settings, loop):
        self.started = monotonic()
        self.loop = loop
        self.listeners = set()
        self.canvas_cache = OrderedDict()
        self.store = Store(settings)
        self.runner = Runner(self.store, self.signal)
        self.highs_version = highspy.Highs().version()
        self.store.audit("start", "node", "HexingNest " + __version__, "system")

    def signal(self, event):
        def publish():
            for queue in self.listeners:
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(event)
        self.loop.call_soon_threadsafe(publish)

    def updated(self, pid):
        with self.store.lock:
            if pid is None:
                self.canvas_cache.clear()
            else:
                for k in [k for k in self.canvas_cache if k[0] == pid]:
                    self.canvas_cache.pop(k, None)
        self.signal(dict(kind="project_updated", project_id=pid))

    def health(self):
        disk = shutil.disk_usage(self.store.data)
        alerts = []
        if disk.free < 1024 ** 3:
            alerts.append("数据盘可用空间不足 1 GB。")
        if not self.runner.thread.is_alive():
            alerts.append("求解队列已停止。")
        return dict(status="degraded" if alerts else "ok", version=__version__,
                    uptime_s=int(monotonic() - self.started), cpu_percent=psutil.cpu_percent(),
                    memory_percent=psutil.virtual_memory().percent, cpu_count=psutil.cpu_count(),
                    disk_free_gb=round(disk.free / 1e9, 2), disk_total_gb=round(disk.total / 1e9, 2),
                    highs_version=self.highs_version, alerts=alerts, **self.store.stats())

    def close(self):
        self.runner.close()
        self.store.audit("stop", "node", actor="system")
        self.store.close()


def _same_origin(request):
    if request.headers.get("sec-fetch-site") not in (None, "none", "same-origin"):
        return False
    scheme = {"ws": "http", "wss": "https"}.get(request.url.scheme, request.url.scheme)
    expected = (scheme, request.headers.get("host", "").lower())
    for key in ("origin", "referer"):
        if key in request.headers:
            try:
                url = urlsplit(request.headers[key])
            except ValueError:
                return False
            if (url.scheme, url.netloc.lower()) != expected:
                return False
    return True


def _stock(values):
    project = Project(**{key: values[key] for key in STOCK_FIELDS})
    check_input(project)
    return project


def _sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _export(store, pid, body):
    row, project, plan, locks = store.select_plan(pid, body.plan_id)
    plan_id = body.plan_id or row["active_plan_id"]
    fmt = body.format
    if not plan and fmt != "nest":
        raise ValueError("请先生成或激活方案。")
    eid = new_id()
    folder = store.data / "exports" / eid
    folder.mkdir()
    base = "HexingNest-" + eid[:10]
    try:
        with TemporaryDirectory(dir=folder) as tmp:
            work = Path(tmp)
            if fmt == "bundle":
                formats = ["pdf", "svg", "csv", "nest"]
                if not any(part.asset for part in project.parts):
                    formats.append("dxf")
            else:
                formats = [fmt]
            for kind in formats:
                path = work / (base + "." + kind)
                if kind == "nest":
                    save_project(path, project, plan, locks)
                else:
                    # A partial export of each format includes the same unplaced CSV.
                    export_files(project, plan, path, partial=body.partial, replace_existing=True)
            files = sorted(work.iterdir())
            if fmt == "bundle":
                manifest = dict(version=__version__, project_id=pid, project_name=row["name"],
                                plan_id=plan_id, revision=project.revision, created_at=now(),
                                partial=bool(plan.unplaced), placed=len(plan.placements),
                                unplaced=len(plan.unplaced), unit="mm",
                                files=[dict(name=p.name, size_bytes=p.stat().st_size,
                                            sha256=_sha256(p)) for p in files])
                info = work / "manifest.json"
                info.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                files.append(info)
            if len(files) > 1:
                artifact = folder / (base + ".zip")
                with ZipFile(artifact, "w", ZIP_DEFLATED) as z:
                    for path in files:
                        z.write(path, path.name)
            else:
                artifact = files[0].replace(folder / files[0].name)
        digest = _sha256(artifact)
        with store.write():
            current = store.project(pid)
            if current["revision"] != project.revision:
                raise ValueError("导出期间工程参数已变更，请重新选择方案。")
            store.db.execute(
                "INSERT INTO exports(id,project_id,plan_id,format,filename,size_bytes,sha256,"
                "partial,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (eid, pid, plan_id, fmt, artifact.name, artifact.stat().st_size, digest,
                 bool(plan and plan.unplaced), now()))
            store.audit("export.created", eid, f"{row['name']} {fmt.upper()}")
            return store.exports(export_id=eid)[0]
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _import_drawings(files, size, fit):
    parts, assets, warnings = [], {}, []
    with TemporaryDirectory() as tmp:
        for index, upload in enumerate(files):
            stem = Path(upload.filename or "").stem
            ext = Path(upload.filename or "").suffix.lower()
            if ext not in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".svg", ".dxf"):
                raise ValueError("请上传 SVG、DXF、PNG、JPEG、BMP 或 TIFF 图纸。")
            # Client filenames are display labels, never local paths.
            path = Path(tmp) / f"part-{index}{ext}"
            with path.open("wb") as output:
                shutil.copyfileobj(upload.file, output)
            items, resources = import_file(path, size=size, fit=fit)
            for part in items:
                part.name = part.name.replace(path.stem, stem, 1)
            parts.extend(items)
            assets.update(resources)
            warnings.extend(import_warnings(items, resources))
    return parts, assets, list(dict.fromkeys(warnings))


def create_app(settings: Settings | None = None):
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app):
        node = Node(settings, asyncio.get_running_loop())
        app.state.node = node
        app.state.store = node.store
        app.state.runner = node.runner
        try:
            yield
        finally:
            await asyncio.to_thread(node.close)

    app = FastAPI(title="合形排样 · HexingNest", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    api = APIRouter(prefix="/api/v1")

    def node() -> Node:
        return app.state.node

    @app.middleware("http")
    async def origin_guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and not _same_origin(request):
            return JSONResponse({"detail": "仅接受工作台同源请求。"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"],
                       www_redirect=False)

    @app.exception_handler(NotFound)
    async def not_found(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        error = exc.errors()[0]
        field = ".".join(map(str, error["loc"][1:])) or "请求体"
        return JSONResponse({"detail": f"参数 {field} 缺失或格式不正确。"}, status_code=422)

    @api.get("/health/live")
    def live():
        return {"ok": True}

    @api.get("/health")
    def health():
        return node().health()

    @api.get("/auth/me")
    def me():
        return dict(username="local", display_name="本机操作员", role="admin", mode="local")

    @api.websocket("/ws")
    async def events(ws: WebSocket):
        if not _same_origin(ws):
            await ws.close(code=1008)
            return
        await ws.accept()
        await ws.send_json(dict(kind="hello", version=__version__))
        queue = asyncio.Queue(maxsize=128)
        node().listeners.add(queue)

        async def send():
            while True:
                event = await queue.get()
                if event == "pong":
                    await ws.send_text(event)
                else:
                    await ws.send_json(event)

        sender = asyncio.create_task(send())
        try:
            while True:
                message = await ws.receive_text()
                if message == "ping":
                    await queue.put("pong")
                else:
                    with suppress(json.JSONDecodeError):
                        data = json.loads(message)
                        if isinstance(data, dict) and data.get("kind") == "ping":
                            await queue.put({"kind": "pong"})
        except WebSocketDisconnect:
            pass
        finally:
            node().listeners.discard(queue)
            sender.cancel()
            with suppress(asyncio.CancelledError, WebSocketDisconnect):
                await sender

    @api.get("/projects")
    def projects(q: str = "", status: str = "", source: str = ""):
        items = node().store.projects(q, status, source)
        return dict(items=items, total=len(items))

    def project_fields(body):
        fields = body.values()
        preset_id = fields.pop("preset_id", None)
        if preset_id:
            preset = node().store.presets(preset_id)[0]
            fields = {k: v for k, v in preset.items() if k not in ("id", "name", "notes", "builtin")} | fields
        return fields

    @api.post("/projects")
    def create(body: ProjectFields):
        fields = dict(DEFAULT_PRESETS[0], name="新建工程") | project_fields(body)
        project = _stock(fields)
        store = node().store
        pid = store.create_project(project, fields, "user")
        node().updated(pid)
        return store.detail(pid, project)

    @api.post("/projects/import-nest")
    def import_nest(file: UploadFile = File(...), name: str | None = Form(None)):
        if Path(file.filename or "").suffix.lower() != ".nest":
            raise ValueError("请选择 .nest 工程文件。")
        project, plan, locks = load_project(file.file)
        if type(project.revision) is not int or not 0 <= project.revision < 2 ** 62:
            raise ValueError("工程版本号无效。")
        if any(not isinstance(p.name, str) or not isinstance(p.asset, str) for p in project.parts):
            raise ValueError("零件名称或素材编号无效。")
        fields = {"name": (name or "").strip() or Path(file.filename).stem}
        store = node().store
        pid = store.create_project(project, fields, "import", plan, locks)
        node().updated(pid)
        return store.detail(pid, project, locks)

    @api.post("/projects/seed-demo")
    def seed_demo():
        seeded = node().store.seed_demos()
        if seeded:
            node().updated(None)
        return {"seeded": seeded}

    @api.get("/projects/{pid}")
    def detail(pid: str):
        return node().store.detail(pid)

    def save_edit(pid, project, action, detail):
        check_input(project)
        project.revision += 1
        store = node().store
        store.save(pid, project)
        store.audit(action, pid, detail)
        return store.detail(pid, project)

    @api.patch("/projects/{pid}")
    def update(pid: str, body: ProjectFields):
        store = node().store
        fields = project_fields(body)
        with store.write():
            _, project, _, locks = store.document(pid)
            changed = False
            for key in STOCK_FIELDS:
                if key in fields and getattr(project, key) != fields[key]:
                    setattr(project, key, fields[key])
                    changed = True
            store.edit_metadata(pid, fields)
            if changed:
                result = save_edit(pid, project, "project.updated", dumps(fields))
            else:
                store.audit("project.updated", pid, dumps(fields))
                result = store.detail(pid, project, locks)
        node().updated(pid)
        return result

    @api.delete("/projects/{pid}")
    def delete(pid: str):
        node().store.delete_project(pid)
        node().updated(pid)
        return dict(deleted=True, id=pid)

    @api.post("/projects/{pid}/duplicate")
    def duplicate(pid: str, body: ProjectFields | None = None):
        store = node().store
        row, project, plan, locks = store.document(pid)
        fields = {k: row[k] for k in META_FIELDS}
        fields.update(name=(body and body.name) or row["name"] + " - 副本", code="")
        copy_id = store.create_project(project, fields, "user", plan, locks)
        node().updated(copy_id)
        return store.detail(copy_id, project, locks)

    @api.post("/projects/{pid}/parts/import")
    def add_drawings(pid: str, files: list[UploadFile] = File(...),
                     width_mm: float | None = Form(None), height_mm: float | None = Form(None),
                     fit: Literal["contain", "cover"] = Form("contain")):
        size = None
        if width_mm is not None or height_mm is not None:
            if width_mm is None or height_mm is None or min(width_mm, height_mm) <= 0:
                raise ValueError("请同时提供大于 0 的实际宽度和高度。")
            size = width_mm, height_mm
        store = node().store
        store.project(pid)
        items, assets, warnings = _import_drawings(files, size, fit)
        with store.write():
            _, project, _, _ = store.document(pid)
            project.parts.extend(items)
            project.assets.update(assets)
            result = save_edit(pid, project, "part.import", f"导入 {len(items)} 种零件")
        node().updated(pid)
        return dict(project=result, added=len(items), warnings=warnings)

    @api.post("/projects/{pid}/parts")
    def add_part(pid: str, body: PartFields):
        part = parametric_part(**body.values())
        store = node().store
        with store.write():
            _, project, _, _ = store.document(pid)
            project.parts.append(part)
            result = save_edit(pid, project, "part.created", part.name)
        node().updated(pid)
        return result

    @api.patch("/projects/{pid}/parts/batch")
    def batch(pid: str, body: Batch):
        store = node().store
        with store.write():
            row, project, plan, locks = store.document(pid)
            parts = project.by_id()
            if not set(body.uids) <= parts.keys():
                raise NotFound("部分零件不存在，请刷新工程。")
            changed = False
            for uid in set(body.uids):
                part = parts[uid]
                if body.qty is not None and part.qty != body.qty:
                    part.qty = body.qty
                    changed = True
                if body.angles is not None and part.angles != tuple(body.angles):
                    part.angles = tuple(body.angles)
                    changed = True
                if body.name:
                    part.name = body.name
            if changed:
                result = save_edit(pid, project, "part.batch", dumps(body.values()))
            else:
                if body.name:
                    store.save(pid, project, plan, locks, plan_id=row["active_plan_id"])
                    store.audit("part.batch", pid, body.name)
                result = store.detail(pid, project, locks)
        node().updated(pid)
        return result

    @api.delete("/projects/{pid}/parts/{uid}")
    def remove_part(pid: str, uid: str):
        store = node().store
        with store.write():
            _, project, _, _ = store.document(pid)
            if uid not in project.by_id():
                raise NotFound("零件不存在。")
            project.parts = [p for p in project.parts if p.uid != uid]
            result = save_edit(pid, project, "part.deleted", uid)
        node().updated(pid)
        return result

    @api.get("/projects/{pid}/assets/{asset_name}")
    def asset(pid: str, asset_name: str):
        _, project, _, _ = node().store.document(pid)
        content = project.assets.get(asset_name)
        if not content:
            raise NotFound("图片素材不存在。")
        try:
            with Image.open(BytesIO(content)) as image:
                mime = Image.MIME.get(image.format)
                if mime not in ("image/png", "image/jpeg", "image/bmp", "image/tiff"):
                    raise NotFound("素材不是支持的位图。")
        except UnidentifiedImageError:
            raise NotFound("素材不是支持的位图。") from None
        return Response(content, media_type=mime)

    @api.get("/projects/{pid}/canvas")
    def canvas(pid: str, plan_id: str | None = None):
        n = node()
        row = n.store.project(pid)
        target = plan_id or row["active_plan_id"]
        key = (pid, target, row["revision"], row["updated_at"], row["unit_price_m2"])
        with n.store.lock:
            cached = n.canvas_cache.get(key)
            if cached is not None:
                n.canvas_cache.move_to_end(key)
                return cached
        row, project, plan, locks = n.store.select_plan(pid, plan_id, allow_stale=True)
        data = canvas_payload(project, plan, locks, target,
                              row["unit_price_m2"], project_id=pid, current_revision=row["revision"])
        with n.store.lock:
            n.canvas_cache[key] = data
            n.canvas_cache.move_to_end(key)
            while len(n.canvas_cache) > 16:
                n.canvas_cache.popitem(last=False)
        return data

    @api.post("/projects/{pid}/placements/transform")
    def transform(pid: str, body: Move):
        store = node().store
        with store.write():
            row, project, plan, locks = store.document(pid)
            candidate, locks = transform_placement(project, plan, locks, **body.values())
            payload = canvas_payload(project, candidate, locks, None, row["unit_price_m2"],
                                     project_id=pid)
            payload["plan_id"] = store.save(pid, project, candidate, locks, stats=payload["metrics"])
            store.audit("placement.transform", pid, dumps(body.values()))
        node().updated(pid)
        return payload

    @api.post("/projects/{pid}/locks")
    def edit_locks(pid: str, body: Lock):
        store = node().store
        with store.write():
            row, project, plan, locks = store.document(pid)
            keys = {(item.uid, item.copy) for item in plan.placements} if plan else set()
            key = (body.uid, body.copy_index)
            if body.action == "clear":
                locks.clear()
            elif body.action == "lock_all":
                locks = keys
            elif key not in keys:
                raise ValueError("当前方案中没有这个零件实例。")
            elif body.action == "unlock" or (body.action == "toggle" and key in locks):
                locks.discard(key)
            else:
                locks.add(key)
            store.save(pid, project, plan, locks, plan_id=row["active_plan_id"],
                       stats=row["active_metrics"])
            store.audit("locks." + body.action, pid, dumps(sorted(locks)))
        node().updated(pid)
        return {"locks": sorted(locks)}

    @api.post("/projects/{pid}/solve", status_code=202)
    def solve(pid: str, body: Solve | None = None):
        return node().runner.submit(pid, **(body or Solve()).values())

    @api.get("/jobs")
    def jobs(limit: int = Query(50, ge=1, le=1000)):
        return {"items": node().store.jobs(limit)}

    @api.get("/jobs/{job_id}")
    def job(job_id: str):
        return node().store.job(job_id)

    @api.post("/jobs/{job_id}/cancel")
    def cancel(job_id: str):
        return node().runner.cancel(job_id)

    @api.get("/projects/{pid}/plans")
    def project_plans(pid: str):
        store = node().store
        store.project(pid)
        return {"items": store.plans(pid=pid)}

    @api.get("/plans")
    def plans(status: str = "", q: str = "", limit: int = Query(60, ge=1, le=1000)):
        return {"items": node().store.plans(status=status, q=q, limit=limit)}

    @api.post("/projects/{pid}/plans/{plan_id}/activate")
    def activate(pid: str, plan_id: str):
        store = node().store
        with store.write():
            _, project, plan, locks = store.select_plan(pid, plan_id)
            if not plan:
                raise NotFound("没有可激活的方案。")
            store.save(pid, project, plan, locks, plan_id=plan_id)
            store.audit("plan.activated", plan_id, pid)
            result = store.detail(pid, project, locks)
        node().updated(pid)
        return result

    @api.post("/projects/{pid}/plans/{plan_id}/review")
    def review(pid: str, plan_id: str, body: Review):
        result = node().store.review(pid, plan_id, body.review_status, body.review_note or "")
        node().updated(pid)
        return result

    @api.post("/projects/{pid}/exports")
    def export(pid: str, body: Export):
        record = _export(node().store, pid, body)
        node().signal(dict(kind="export_created", project_id=pid, export_id=record["id"],
                           plan_id=record["plan_id"], export=record))
        return record

    @api.get("/exports")
    def exports(project_id: str = "", limit: int = Query(50, ge=1, le=1000)):
        return {"items": node().store.exports(project_id, limit)}

    @api.get("/exports/{export_id}/download")
    def download(export_id: str):
        store = node().store
        rows = store.exports(export_id=export_id)
        if not rows:
            raise NotFound("没有这条导出记录。")
        record = rows[0]
        path = store.data / "exports" / record["id"] / record["filename"]
        if not path.is_file():
            raise NotFound("导出文件已丢失，请重新导出。")
        return FileResponse(path, filename=path.name)

    @api.get("/presets")
    def presets():
        return {"items": node().store.presets()}

    @api.post("/presets")
    def add_preset(body: Stock):
        if not body.name:
            raise ValueError("请填写预设名称。")
        preset = DEFAULT_PRESETS[0] | body.values()
        _stock(preset)
        store, preset_id = node().store, new_id()
        with store.write():
            store.db.execute("INSERT INTO presets VALUES(?,?)", (preset_id, dumps(preset)))
            store.audit("preset.created", preset_id, preset["name"])
        return dict(preset, id=preset_id)

    @api.patch("/presets/{preset_id}")
    def edit_preset(preset_id: str, body: Stock):
        store = node().store
        with store.write():
            preset = store.presets(preset_id)[0] | body.values()
            preset.pop("id")
            _stock(preset)
            store.db.execute("UPDATE presets SET data=? WHERE id=?", (dumps(preset), preset_id))
            store.audit("preset.updated", preset_id, preset["name"])
        return dict(preset, id=preset_id)

    @api.delete("/presets/{preset_id}")
    def delete_preset(preset_id: str):
        store = node().store
        with store.write():
            preset = store.presets(preset_id)[0]
            store.db.execute("DELETE FROM presets WHERE id=?", (preset_id,))
            store.audit("preset.deleted", preset_id, preset["name"])
        return dict(deleted=True, id=preset_id)

    @api.get("/audit")
    def audit(limit: int = Query(100, ge=1, le=1000), q: str = ""):
        return {"items": node().store.audit_log(q, limit)}

    @api.post("/ops/backup")
    def backup():
        store = node().store
        path = store.data / ("backup-" + new_id() + ".sqlite3")
        try:
            store.audit("ops.backup", "hexing.sqlite3")
            store.backup_to(path)
            return FileResponse(path, filename="hexing.sqlite3",
                                background=BackgroundTask(path.unlink, missing_ok=True))
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    app.include_router(api)
    app.mount("/", StaticFiles(directory=settings.web_dir, html=True, check_dir=False), name="web")
    return app
