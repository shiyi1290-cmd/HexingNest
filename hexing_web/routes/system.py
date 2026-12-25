"""Node status, local identity, events and operations."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import json

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from .. import __version__
from ..runtime import NodeDep, same_origin
from ..store import new_id

router = APIRouter()


@router.get("/health/live")
def live():
    return {"ok": True}


@router.get("/health")
def health(node: NodeDep):
    return node.health()


@router.get("/auth/me")
def me():
    return dict(username="local", display_name="本机操作员", role="admin", mode="local")


@router.websocket("/ws")
async def events(ws: WebSocket):
    if not same_origin(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    await ws.send_json(dict(kind="hello", version=__version__))
    queue = asyncio.Queue(maxsize=128)
    node = ws.app.state.node
    node.listeners.add(queue)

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
            packet = await ws.receive()
            if packet.get("type") == "websocket.disconnect":
                break
            message = packet.get("text")
            if message is None:
                continue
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
        node.listeners.discard(queue)
        sender.cancel()
        with suppress(asyncio.CancelledError, WebSocketDisconnect):
            await sender


@router.get("/audit")
def audit(node: NodeDep, limit: int = Query(100, ge=1, le=1000), q: str = ""):
    return {"items": node.store.audit_log(q, limit)}


@router.post("/ops/backup")
def backup(node: NodeDep):
    store = node.store
    path = store.data / ("backup-" + new_id() + ".sqlite3")
    try:
        store.audit("ops.backup", "hexing.sqlite3")
        store.backup_to(path)
        return FileResponse(path, filename="hexing.sqlite3",
                            background=BackgroundTask(path.unlink, missing_ok=True))
    except BaseException:
        path.unlink(missing_ok=True)
        raise
