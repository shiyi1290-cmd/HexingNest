"""Export artifacts and stock presets."""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from nesting.storage import dumps

from ..runtime import NodeDep
from ..schemas import Export, Stock
from ..services import create_export, validate_stock
from ..settings import DEFAULT_PRESETS
from ..store import NotFound, new_id

router = APIRouter()


@router.post("/projects/{pid}/exports")
def export(node: NodeDep, pid: str, body: Export):
    record = create_export(node.store, pid, body)
    node.signal(dict(kind="export_created", project_id=pid, export_id=record["id"],
                     plan_id=record["plan_id"], export=record))
    return record


@router.get("/exports")
def exports(node: NodeDep, project_id: str = "", limit: int = Query(50, ge=1, le=1000)):
    return {"items": node.store.exports(project_id, limit)}


@router.get("/exports/{export_id}/download")
def download(node: NodeDep, export_id: str):
    store = node.store
    rows = store.exports(export_id=export_id)
    if not rows:
        raise NotFound("没有这条导出记录。")
    record = rows[0]
    path = store.data / "exports" / record["id"] / record["filename"]
    if not path.is_file():
        raise NotFound("导出文件已丢失，请重新导出。")
    return FileResponse(path, filename=path.name)


@router.get("/presets")
def presets(node: NodeDep):
    return {"items": node.store.presets()}


@router.post("/presets")
def add_preset(node: NodeDep, body: Stock):
    if not body.name:
        raise ValueError("请填写预设名称。")
    preset = DEFAULT_PRESETS[0] | body.values()
    validate_stock(preset)
    store, preset_id = node.store, new_id()
    with store.write():
        store.db.execute("INSERT INTO presets VALUES(?,?)", (preset_id, dumps(preset)))
        store.audit("preset.created", preset_id, preset["name"])
    return dict(preset, id=preset_id)


@router.patch("/presets/{preset_id}")
def edit_preset(node: NodeDep, preset_id: str, body: Stock):
    store = node.store
    with store.write():
        preset = store.presets(preset_id)[0] | body.values()
        preset.pop("id")
        validate_stock(preset)
        store.db.execute("UPDATE presets SET data=? WHERE id=?", (dumps(preset), preset_id))
        store.audit("preset.updated", preset_id, preset["name"])
    return dict(preset, id=preset_id)


@router.delete("/presets/{preset_id}")
def delete_preset(node: NodeDep, preset_id: str):
    store = node.store
    with store.write():
        preset = store.presets(preset_id)[0]
        store.db.execute("DELETE FROM presets WHERE id=?", (preset_id,))
        store.audit("preset.deleted", preset_id, preset["name"])
    return dict(deleted=True, id=preset_id)
