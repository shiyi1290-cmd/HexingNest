"""Pure catalog response formatting, independent of SQLite and the system clock."""

from datetime import datetime
import json

from nesting.model import Project
from nesting.storage import dumps

from .geometry_api import material_cost, part_detail, thumbnail_svg

STOCK_FIELDS = ("width", "height", "sheets", "margin", "gap", "allow_hole_nesting")
_JOB_STAGES = {"queued": "等待求解", "running": "正在排样", "completed": "求解完成",
               "failed": "求解失败", "cancelled": "已取消"}


def build_project_summary(project, plan, stats):
    summary = {k: getattr(project, k) for k in STOCK_FIELDS}
    summary.update(parts_count=project.count, types_count=len(project.parts),
                   has_images=any(bool(p.asset) for p in project.parts),
                   holes_count=sum(len(p.holes) * p.qty for p in project.parts),
                   active_metrics=stats, thumbnail_svg=thumbnail_svg(project, plan))
    return summary


def format_project_summary_row(row):
    result = dict(row)
    result.pop("demo_key")
    result.pop("manual_version", None)
    result.update(json.loads(result.pop("summary") or "{}"))
    return result


def project_detail(record, project, locks, plans, active_job):
    active = next((item for item in plans if item["is_active"]), None)
    return dict(record, parts=[part_detail(p) for p in project.parts],
                locks=sorted(locks or ()), plans=plans, active_plan=active, active_job=active_job)


def reprice(metrics, summary, price):
    if "width" not in summary or "height" not in summary or "sheets" not in metrics:
        return
    stock = Project(summary["width"], summary["height"])
    metrics["material_cost"] = material_cost(stock, metrics["sheets"], price)


def metadata_values(fields, summary_json, updated_at):
    values = dict(fields, updated_at=updated_at)
    if "unit_price_m2" in fields:
        summary = json.loads(summary_json or "{}")
        if stats := summary.get("active_metrics"):
            reprice(stats, summary, fields["unit_price_m2"])
            values["summary"] = dumps(summary)
    return values


def format_plan_row(row):
    result = dict(row)
    result["metrics"] = json.loads(row["metrics"])
    result["plan_id"] = row["id"]
    result["is_active"] = result.pop("active_plan_id") == row["id"]
    result["stale"] = row["revision"] != result.pop("current_revision")
    result["valid"] = not result["stale"]
    price = result.pop("current_unit_price_m2", None)
    summary = result.pop("project_summary", None)
    if not result["stale"] and price is not None and summary:
        reprice(result["metrics"], json.loads(summary), price)
    return result


def format_job_row(row, *, current_time):
    status, total = row["status"], row["total"]
    stage = _JOB_STAGES[status]
    if status == "running" and total:
        stage = f"正在优化：第 {row['trial']}/{total} 组候选方案"
    if status == "completed":
        progress = 1.0
    elif total:
        progress = min(0.99, row["trial"] / total)
    else:
        progress = 0.05 if status == "running" else 0.0
    elapsed = 0
    if row["started_at"]:
        start = datetime.fromisoformat(row["started_at"])
        end = datetime.fromisoformat(row["finished_at"] or current_time)
        elapsed = round((end - start).total_seconds(), 2)
    return dict(row, job_id=row["id"], options=json.loads(row["options"]),
                stage=stage, progress=progress, elapsed_s=elapsed)


def format_export_row(row):
    return dict(row, export_id=row["id"], partial=bool(row["partial"]),
                download_url=f"/api/v1/exports/{row['id']}/download")
