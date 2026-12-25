"""Project archives and plan snapshots; the caller owns the transaction."""

from dataclasses import asdict
import json
import os
import shutil
from uuid import uuid4

from nesting.storage import (dumps, load_project, plan_from, project_data, project_from,
                             save_project)


def ensure_directories(data_dir):
    for sub in ("projects", "plans", "jobs", "exports"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)


def project_path(data_dir, pid):
    return data_dir / "projects" / (pid + ".nest")


def plan_path(data_dir, plan_id):
    return data_dir / "plans" / (plan_id + ".json")


def export_dir(data_dir, export_id):
    return data_dir / "exports" / export_id


DEFAULT_DEMO_FILES = (
    "A4照片拼版.nest",
    "双L形相扣.nest",
    "实图原件-7件.nest",
)


def demo_archives(settings, existing):
    seen = set(existing)
    for name in DEFAULT_DEMO_FILES:
        path = settings.examples_dir / name
        if path.name not in seen and path.is_file():
            seen.add(path.name)
            yield path, load_project(path)


def read_project_archive(data_dir, pid):
    return load_project(project_path(data_dir, pid))


def _backup_for_rollback(path, on_rollback, on_cleanup):
    if path.exists():
        old = path.with_suffix(f".{uuid4().hex}.bak")
        try:
            os.link(path, old)
        except OSError:
            shutil.copyfile(path, old)
        on_cleanup(old.unlink, missing_ok=True)
        on_rollback(os.replace, old, path)
    else:
        on_rollback(path.unlink, missing_ok=True)


def write_project_archive(data_dir, pid, project, plan, locks, *, copy_from=None, verified=False,
                          on_rollback, on_cleanup):
    path = project_path(data_dir, pid)
    _backup_for_rollback(path, on_rollback, on_cleanup)
    if copy_from:
        # Never truncate the destination: the backup may share its inode.
        temp = path.with_suffix(f".{uuid4().hex}.tmp")
        try:
            shutil.copyfile(copy_from, temp)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    else:
        return save_project(path, project, plan, locks, verified=verified)


def write_plan_snapshot(data_dir, plan_id, project, plan, locks, *, on_rollback):
    # Retain the original geometry even if a later edit deletes a part.
    path = plan_path(data_dir, plan_id)
    on_rollback(path.unlink, missing_ok=True)
    data = dict(asdict(plan), locks=sorted(locks), project=project_data(project))
    path.write_text(dumps(data), encoding="utf-8")


def update_plan_snapshot_locks(data_dir, plan_id, locks, *, on_rollback, on_cleanup):
    path = plan_path(data_dir, plan_id)
    data = json.loads(path.read_text("utf-8"))
    data["locks"] = sorted(locks)
    temp = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        temp.write_text(dumps(data), encoding="utf-8")
        _backup_for_rollback(path, on_rollback, on_cleanup)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def referenced_plan_assets(data_dir, plan_ids):
    referenced = set()
    for plan_id in plan_ids:
        path = plan_path(data_dir, plan_id)
        if not path.is_file():
            continue
        snapshot = json.loads(path.read_text("utf-8"))
        referenced.update(p["asset"] for p in snapshot["project"]["parts"] if p.get("asset"))
    return referenced


def read_plan_snapshot(data_dir, plan_id, assets, *, include_project=True):
    data = json.loads(plan_path(data_dir, plan_id).read_text("utf-8"))
    project = project_from(data["project"], assets) if include_project else None
    return project, plan_from(data), {tuple(k) for k in data["locks"]}


def schedule_project_cleanup(data_dir, pid, plan_ids, export_ids, *, after_commit):
    for plan_id in plan_ids:
        after_commit(plan_path(data_dir, plan_id).unlink, missing_ok=True)
    for export_id in export_ids:
        after_commit(shutil.rmtree, export_dir(data_dir, export_id), ignore_errors=True)
    after_commit(project_path(data_dir, pid).unlink, missing_ok=True)
