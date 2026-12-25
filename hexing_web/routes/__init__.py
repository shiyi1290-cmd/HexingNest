"""Versioned API for the local workbench."""

from fastapi import APIRouter

from . import exports, nesting, projects, system

api = APIRouter(prefix="/api/v1")
api.include_router(system.router)
api.include_router(projects.router)
api.include_router(nesting.router)
api.include_router(exports.router)
