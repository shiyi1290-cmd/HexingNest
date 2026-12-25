"""Project documents, parts and source assets."""

from __future__ import annotations

from io import BytesIO
import math
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, Form, Response, UploadFile
from PIL import Image, UnidentifiedImageError

from nesting.storage import dumps, load_project_with_meta
from nesting.validation import MAX_COUNT, MAX_DIM_MM

from ..geometry_api import parametric_part
from ..runtime import NodeDep
from ..schemas import MAX_PRICE, MAX_THICKNESS_MM, Batch, PartFields, ProjectFields
from ..services import (import_drawings, referenced_assets, resolve_project_fields,
                        save_project_edit, validate_stock)
from ..settings import DEFAULT_PRESETS
from ..store import META_FIELDS, STOCK_FIELDS, NotFound

router = APIRouter()


@router.get("/projects")
def projects(node: NodeDep, q: str = "", status: str = "", source: str = ""):
    items = node.store.projects(q, status, source)
    return dict(items=items, total=len(items))


@router.post("/projects")
def create(node: NodeDep, body: ProjectFields):
    store = node.store
    fields = dict(DEFAULT_PRESETS[0], name="新建工程") | resolve_project_fields(store, body)
    project = validate_stock(fields)
    pid = store.create_project(project, fields, "user")
    node.updated(pid)
    return store.detail(pid, project)


@router.post("/projects/import-nest")
def import_nest(node: NodeDep, file: UploadFile = File(...), name: str | None = Form(None)):
    if Path(file.filename or "").suffix.lower() != ".nest":
        raise ValueError("请选择 .nest 工程文件。")
    project, plan, locks, metadata = load_project_with_meta(file.file)
    if type(project.revision) is not int or not 0 <= project.revision < 2 ** 62:
        raise ValueError("工程版本号无效。")
    if any(not isinstance(p.name, str) or not isinstance(p.asset, str) for p in project.parts):
        raise ValueError("零件名称或素材编号无效。")
    fields = {"name": (name or "").strip() or Path(file.filename).stem}
    for key, limit in (("material", 120), ("notes", 4000)):
        if key in metadata:
            value = metadata[key]
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f"工程属性 {key} 应为不超过 {limit} 字的文本。")
            fields[key] = value
    for key, limit in (("thickness_mm", MAX_THICKNESS_MM), ("unit_price_m2", MAX_PRICE)):
        if key in metadata:
            value = metadata[key]
            if type(value) not in (int, float) or not 0 <= value <= limit or not math.isfinite(value):
                raise ValueError(f"工程属性 {key} 应为 0 到 {limit:g} 之间的有限数。")
            fields[key] = value
    store = node.store
    pid = store.create_project(project, fields, "import", plan, locks)
    node.updated(pid)
    return store.detail(pid, project, locks)


@router.post("/projects/seed-demo")
def seed_demo(node: NodeDep):
    seeded = node.store.seed_demos()
    if seeded:
        node.updated(None)
    return {"seeded": seeded}


@router.get("/projects/{pid}")
def detail(node: NodeDep, pid: str):
    return node.store.detail(pid)


@router.patch("/projects/{pid}")
def update(node: NodeDep, pid: str, body: ProjectFields):
    store = node.store
    fields = resolve_project_fields(store, body)
    with store.write():
        _, project, _, locks = store.document(pid)
        changed = False
        for key in STOCK_FIELDS:
            if key in fields and getattr(project, key) != fields[key]:
                setattr(project, key, fields[key])
                changed = True
        store.edit_metadata(pid, fields, reprice_plans=not changed)
        if changed:
            result = save_project_edit(store, pid, project, "project.updated", dumps(fields))
        else:
            store.audit("project.updated", pid, dumps(fields))
            result = store.detail(pid, project, locks)
    node.updated(pid)
    return result


@router.delete("/projects/{pid}")
def delete(node: NodeDep, pid: str):
    node.store.delete_project(pid)
    node.updated(pid)
    return dict(deleted=True, id=pid)


@router.post("/projects/{pid}/duplicate")
def duplicate(node: NodeDep, pid: str, body: ProjectFields | None = None):
    store = node.store
    row, project, plan, locks = store.document(pid)
    fields = {k: row[k] for k in META_FIELDS}
    fields.update(name=(body and body.name) or row["name"] + " - 副本", code="")
    project.assets = referenced_assets(project)
    copy_id = store.create_project(project, fields, "user", plan, locks)
    node.updated(copy_id)
    return store.detail(copy_id, project, locks)


@router.post("/projects/{pid}/parts/import")
def add_drawings(node: NodeDep, pid: str, files: list[UploadFile] = File(...),
                 width_mm: float | None = Form(None), height_mm: float | None = Form(None),
                 fit: Literal["contain", "cover"] = Form("contain"),
                 quantities: list[str] | None = Form(None)):
    counts = None
    if quantities is not None:
        if len(quantities) != len(files):
            raise ValueError("每个导入文件须对应一个数量。")
        counts = []
        for i, raw in enumerate(quantities, 1):
            if not (raw.isascii() and raw.isdecimal() and len(raw) <= len(str(MAX_COUNT))
                    and 1 <= int(raw) <= MAX_COUNT):
                raise ValueError(f"第 {i} 个文件的数量须为 1–{MAX_COUNT} 的整数。")
            counts.append(int(raw))
    size = None
    if width_mm is not None or height_mm is not None:
        if (width_mm is None or height_mm is None
                or not (math.isfinite(width_mm) and math.isfinite(height_mm))
                or min(width_mm, height_mm) <= 0
                or max(width_mm, height_mm) > MAX_DIM_MM):
            raise ValueError(f"请同时提供大于 0 且不超过 {int(MAX_DIM_MM)} mm 的实际宽度和高度。")
        size = width_mm, height_mm
    store = node.store
    store.project(pid)
    items, assets, warnings = import_drawings(files, size, fit, counts)
    with store.write():
        _, project, _, _ = store.document(pid)
        project.parts.extend(items)
        project.assets.update(assets)
        result = save_project_edit(store, pid, project, "part.import", f"导入 {len(items)} 种零件")
    node.updated(pid)
    return dict(project=result, added=len(items), added_qty=sum(p.qty for p in items),
                added_uids=[p.uid for p in items], warnings=warnings)


@router.post("/projects/{pid}/parts")
def add_part(node: NodeDep, pid: str, body: PartFields):
    part = parametric_part(**body.values())
    store = node.store
    with store.write():
        _, project, _, _ = store.document(pid)
        project.parts.append(part)
        result = save_project_edit(store, pid, project, "part.created", part.name)
    node.updated(pid)
    return result


@router.patch("/projects/{pid}/parts/batch")
def batch(node: NodeDep, pid: str, body: Batch):
    store = node.store
    with store.write():
        row, project, plan, locks = store.document(pid)
        parts = project.by_id()
        if not set(body.uids) <= parts.keys():
            raise NotFound("部分零件不存在，请刷新工程。")
        changed = False
        for uid in set(body.uids):
            part = parts[uid]
            qty = body.quantities[uid] if body.quantities is not None else body.qty
            if qty is not None and part.qty != qty:
                part.qty = qty
                changed = True
            if body.angles is not None and part.angles != tuple(body.angles):
                part.angles = tuple(body.angles)
                changed = True
            if body.name:
                part.name = body.name
        if changed:
            result = save_project_edit(store, pid, project, "part.batch", dumps(body.values()))
        else:
            if body.name:
                store.save(pid, project, plan, locks, plan_id=row["active_plan_id"], bump_manual=False)
                store.audit("part.batch", pid, body.name)
            result = store.detail(pid, project, locks)
    node.updated(pid)
    return result


@router.delete("/projects/{pid}/parts/{uid}")
def remove_part(node: NodeDep, pid: str, uid: str):
    store = node.store
    with store.write():
        _, project, _, _ = store.document(pid)
        if uid not in project.by_id():
            raise NotFound("零件不存在。")
        project.parts = [p for p in project.parts if p.uid != uid]
        if project.assets:
            keep = store.plan_assets(pid) | node.runner.project_assets(pid)
            project.assets = referenced_assets(project, keep)
        result = save_project_edit(store, pid, project, "part.deleted", uid)
    node.updated(pid)
    return result


@router.get("/projects/{pid}/assets/{asset_name}")
def asset(node: NodeDep, pid: str, asset_name: str):
    _, project, _, _ = node.store.document(pid)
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
