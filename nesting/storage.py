"""Self-contained, versioned project archives. No files are extracted on open."""
import json
import os
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile

from .model import Part, Placement, Missing, Plan, Project

SCHEMA = 2


def project_data(project):
    return {k: getattr(project, k) for k in
            ("width", "height", "sheets", "margin", "gap", "revision", "allow_hole_nesting")} | {
                "parts": [asdict(p) for p in project.parts]}


def project_from(data, assets=None):
    d = dict(data)
    d.setdefault("allow_hole_nesting", False)
    parts = []
    for item in d.pop("parts"):
        part = Part(**item)
        part.points = [tuple(p) for p in part.points]
        part.holes = [[tuple(p) for p in ring] for ring in part.holes]
        part.angles = tuple(part.angles)
        parts.append(part)
    return Project(parts=parts, assets=assets or {}, **d)


def plan_from(data):
    if data is None:
        return None
    return Plan(data["revision"], [Placement(**p) for p in data["placements"]],
                [Missing(**u) for u in data["unplaced"]])


def dumps(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def check(project, plan, locks):
    from .validation import validate, validate_input
    errors = validate(project, plan) if plan is not None else validate_input(project)
    if errors:
        raise ValueError("；".join(errors[:4]))
    keys = {(p.uid, p.copy) for p in plan.placements} if plan else set()
    if not locks <= keys:
        raise ValueError("锁定件与当前版面不一致。")


def save_project(path, project, plan=None, locks=()):
    """Stage, reopen and compare the document before replacing an existing file."""
    path = Path(path)
    locks = set(locks)
    check(project, plan, locks)
    data = dict(schema=SCHEMA, unit="mm", project=project_data(project),
                plan=asdict(plan) if plan is not None else None, locks=sorted(locks),
                assets=sorted(project.assets))
    with NamedTemporaryFile(dir=path.parent, prefix=".nest-", suffix=".tmp",
                            delete=False) as f:
        temp = Path(f.name)
    try:
        with ZipFile(temp, "w", ZIP_DEFLATED) as z:
            z.writestr("project.json", dumps(data))
            for name, content in project.assets.items():
                z.writestr("assets/" + name, content)
        restored = load_project(temp)
        if restored != (project, plan, locks):
            raise ValueError("写入核对失败，已保留旧工程。")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def load_project(path):
    try:
        with ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > 1024 ** 3:
                raise ValueError("工程解压后超过 1 GB，请拆分工程。")
            data = json.loads(z.read("project.json"))
            if data.get("schema") not in (1,SCHEMA) or data.get("unit") != "mm":
                raise ValueError("工程版本或单位不匹配，请使用对应版本打开。")
            assets = {name: z.read("assets/" + name) for name in data["assets"]}
            project = project_from(data["project"], assets)
            plan = plan_from(data["plan"])
            locks = {tuple(key) for key in data.get("locks", [])}
            check(project, plan, locks)
            return project, plan, locks
    except (BadZipFile, KeyError, TypeError, AttributeError, IndexError,
            json.JSONDecodeError) as exc:
        raise ValueError("工程内容不完整或格式错误。") from exc
