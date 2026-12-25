"""Project edits, drawing imports and export packaging, independent of HTTP."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from nesting.drawings import import_file, import_warnings
from nesting.model import Project
from nesting.output import export_files
from nesting.storage import save_project

from . import __version__
from .geometry_api import check_input
from .store import STOCK_FIELDS, new_id, now


def validate_stock(values):
    project = Project(**{key: values[key] for key in STOCK_FIELDS})
    check_input(project)
    return project


def sha256_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def referenced_assets(project, history=()):
    referenced = {p.asset for p in project.parts if p.asset}
    referenced.update(history)
    return {name: content for name, content in project.assets.items() if name in referenced}


def create_export(store, pid, body):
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
                    portable = replace(project, assets=referenced_assets(project))
                    metadata = {k: row[k] for k in ("name", "material", "thickness_mm", "unit_price_m2", "notes")}
                    save_project(path, portable, plan, locks, metadata=metadata)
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
                                            sha256=sha256_file(p)) for p in files])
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
        digest = sha256_file(artifact)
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


def import_drawings(files, size, fit, counts=None):
    parts, assets, warnings = [], {}, []
    with TemporaryDirectory() as tmp:
        for index, upload in enumerate(files):
            stem = Path(upload.filename or "").stem
            ext = Path(upload.filename or "").suffix.lower()
            if ext not in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".svg", ".dxf"):
                raise ValueError(f"「{stem}{ext}」：请上传 SVG、DXF、PNG、JPEG、BMP 或 TIFF 图纸。")
            # Client filenames are display labels, never local paths.
            path = Path(tmp) / f"part-{index}{ext}"
            with path.open("wb") as output:
                shutil.copyfileobj(upload.file, output)
            try:
                items, resources = import_file(path, size=size, fit=fit)
            except ValueError as exc:
                raise ValueError(f"「{stem}{ext}」：{exc}") from exc
            for part in items:
                part.name = part.name.replace(path.stem, stem, 1)
                if counts is not None:
                    part.qty = counts[index]
            parts.extend(items)
            assets.update(resources)
            warnings.extend(import_warnings(items, resources))
    return parts, assets, list(dict.fromkeys(warnings))


def resolve_project_fields(store, body):
    fields = body.values()
    preset_id = fields.pop("preset_id", None)
    if preset_id:
        preset = store.presets(preset_id)[0]
        fields = {k: v for k, v in preset.items() if k not in ("id", "name", "notes", "builtin")} | fields
    return fields


def save_project_edit(store, pid, project, action, detail):
    """Save a geometry change inside the caller's write transaction."""
    check_input(project)
    project.revision += 1
    store.save(pid, project)
    store.audit(action, pid, detail)
    return store.detail(pid, project)
