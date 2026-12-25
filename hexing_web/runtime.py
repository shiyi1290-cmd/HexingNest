"""Per-application state and request access for the single-node workbench."""

from __future__ import annotations

from collections import OrderedDict
import shutil
from time import monotonic
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Request, WebSocket
import highspy
import psutil

from . import __version__
from .runner import Runner
from .store import Store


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

    def updated(self, pid, *, plan_id=None, preserve_cache=False):
        if not preserve_cache:
            with self.store.lock:
                if pid is None:
                    self.canvas_cache.clear()
                else:
                    for k in [k for k in self.canvas_cache if k[0] == pid]:
                        self.canvas_cache.pop(k, None)
        event = dict(kind="project_updated", project_id=pid)
        if plan_id:
            event["plan_id"] = plan_id
        self.signal(event)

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


def same_origin(request: Request | WebSocket) -> bool:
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


def get_node(request: Request) -> Node:
    return request.app.state.node


NodeDep = Annotated[Node, Depends(get_node)]
