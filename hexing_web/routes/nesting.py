"""Canvas, placement edits, solver jobs and plans."""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from nesting.storage import dumps

from ..geometry_api import canvas_payload, transform_placement_with_meta
from ..runtime import NodeDep
from ..schemas import Lock, Move, Review, Solve
from ..store import NotFound

router = APIRouter()


def _canvas_key(row, plan_id):
    return row["id"], plan_id, row["revision"], row["updated_at"], row["unit_price_m2"]


def _cache_canvas(node, key, data):
    with node.store.lock:
        node.canvas_cache[key] = data
        node.canvas_cache.move_to_end(key)
        while len(node.canvas_cache) > 16:
            node.canvas_cache.popitem(last=False)


@router.get("/projects/{pid}/canvas")
def canvas(node: NodeDep, pid: str, plan_id: str | None = None):
    with node.store.lock:
        row = node.store.project(pid)
        target = plan_id or row["active_plan_id"]
        key = _canvas_key(row, target)
        cached = node.canvas_cache.get(key)
        if cached is not None:
            node.canvas_cache.move_to_end(key)
        else:
            row, project, plan, locks = node.store.select_plan(pid, plan_id, allow_stale=True)
    if cached is not None:
        return JSONResponse(cached)
    data = canvas_payload(project, plan, locks, target,
                          row["unit_price_m2"], project_id=pid, current_revision=row["revision"])
    _cache_canvas(node, key, data)
    return JSONResponse(data)


@router.post("/projects/{pid}/placements/transform")
def transform(node: NodeDep, pid: str, body: Move):
    store = node.store
    with store.write():
        row, project, plan, locks = store.document(pid)
        candidate, locks, meta = transform_placement_with_meta(project, plan, locks, **body.values())
        payload = canvas_payload(project, candidate, locks, None, row["unit_price_m2"],
                                 project_id=pid, prevalidated_errors=())
        plan_id = store.save(pid, project, candidate, locks, stats=payload["metrics"], verified=True)
        payload["plan_id"] = plan_id
        cached_payload = dict(payload)
        payload.update(meta)
        store.audit("placement.transform", pid, dumps(body.values()))
        key = _canvas_key(store.project(pid), plan_id)
        store.after_commit(_cache_canvas, node, key, cached_payload)
    node.updated(pid, plan_id=plan_id, preserve_cache=True)
    return JSONResponse(payload)


@router.post("/projects/{pid}/locks")
def edit_locks(node: NodeDep, pid: str, body: Lock):
    store = node.store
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
                   stats=row["active_metrics"], update_snapshot_locks=True)
        store.audit("locks." + body.action, pid, dumps(sorted(locks)))
    node.updated(pid)
    return {"locks": sorted(locks)}


@router.post("/projects/{pid}/solve", status_code=202)
def solve(node: NodeDep, pid: str, body: Solve | None = None):
    return node.runner.submit(pid, **(body or Solve()).values())


@router.get("/jobs")
def jobs(node: NodeDep, limit: int = Query(50, ge=1, le=1000)):
    return {"items": node.store.jobs(limit)}


@router.get("/jobs/{job_id}")
def job(node: NodeDep, job_id: str):
    return node.store.job(job_id)


@router.post("/jobs/{job_id}/cancel")
def cancel(node: NodeDep, job_id: str):
    return node.runner.cancel(job_id)


@router.get("/projects/{pid}/plans")
def project_plans(node: NodeDep, pid: str):
    store = node.store
    store.project(pid)
    return {"items": store.plans(pid=pid)}


@router.get("/plans")
def plans(node: NodeDep, status: str = "", q: str = "", limit: int = Query(60, ge=1, le=1000)):
    return {"items": node.store.plans(status=status, q=q, limit=limit)}


@router.post("/projects/{pid}/plans/{plan_id}/activate")
def activate(node: NodeDep, pid: str, plan_id: str):
    store = node.store
    with store.write():
        _, project, plan, locks = store.select_plan(pid, plan_id)
        if not plan:
            raise NotFound("没有可激活的方案。")
        store.save(pid, project, plan, locks, plan_id=plan_id)
        store.audit("plan.activated", plan_id, pid)
        result = store.detail(pid, project, locks)
    node.updated(pid, plan_id=plan_id)
    return result


@router.post("/projects/{pid}/plans/{plan_id}/review")
def review(node: NodeDep, pid: str, plan_id: str, body: Review):
    result = node.store.review(pid, plan_id, body.review_status, body.review_note or "")
    node.updated(pid)
    return result
