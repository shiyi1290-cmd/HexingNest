"""Application factory for the single-node HexingNest workbench."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__
from .routes import api
from .runtime import Node, same_origin
from .settings import Settings
from .store import NotFound


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a workbench whose node lives only for this application's lifespan."""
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

    app = FastAPI(
        title="合形排样 · HexingNest",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )

    @app.middleware("http")
    async def origin_guard(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and not same_origin(request):
            return JSONResponse({"detail": "仅接受工作台同源请求。"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        path = request.url.path
        if path.startswith("/api/") or path == "/" or path.endswith((".html", ".js", ".css")):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "testserver"],
        www_redirect=False,
    )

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

    app.include_router(api)
    app.mount(
        "/",
        StaticFiles(directory=settings.web_dir, html=True, check_dir=False),
        name="web",
    )
    return app
