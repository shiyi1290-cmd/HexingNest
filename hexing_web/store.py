"""SQLite catalog and on-disk, versioned HexingNest documents."""

from contextlib import closing, contextmanager, ExitStack
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
from threading import RLock
from uuid import uuid4

from nesting.model import Project
from nesting.storage import (dumps, load_project, plan_from, project_data, project_from,
                             save_project)

from .geometry_api import layout, material_cost, part_detail, thumbnail_svg
from .settings import DEFAULT_PRESETS, Settings


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def new_id():
    return uuid4().hex


class NotFound(Exception):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS projects(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, code TEXT NOT NULL, material TEXT NOT NULL,
    thickness_mm REAL NOT NULL, unit_price_m2 REAL NOT NULL, notes TEXT NOT NULL,
    source_kind TEXT NOT NULL, demo_key TEXT UNIQUE, revision INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft', active_plan_id TEXT, summary TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plans(
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL, label TEXT NOT NULL, source_kind TEXT NOT NULL,
    metrics TEXT NOT NULL, created_at TEXT NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'unreviewed', review_note TEXT NOT NULL DEFAULT '',
    reviewed_at TEXT
);
CREATE INDEX IF NOT EXISTS plans_project ON plans(project_id, created_at);
CREATE TABLE IF NOT EXISTS jobs(
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL, label TEXT NOT NULL, status TEXT NOT NULL, options TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0, trial INTEGER DEFAULT 0, total INTEGER DEFAULT 0,
    done INTEGER DEFAULT 0, count INTEGER DEFAULT 0, error TEXT, plan_id TEXT,
    created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created_at);
CREATE TABLE IF NOT EXISTS exports(
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    plan_id TEXT, format TEXT NOT NULL, filename TEXT NOT NULL, size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL, partial INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS exports_project ON exports(project_id, created_at);
CREATE TABLE IF NOT EXISTS presets(id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_logs(
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
    actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL, detail TEXT NOT NULL
);
"""

STOCK_FIELDS = ("width", "height", "sheets", "margin", "gap", "allow_hole_nesting")
META_FIELDS = ("name", "code", "material", "thickness_mm", "unit_price_m2", "notes")


class Store:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.data = Path(settings.data).resolve()
        self.path = self.data / "hexing.sqlite3"
        self.lock = RLock()
        for sub in ("projects", "plans", "jobs", "exports"):
            (self.data / sub).mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;" + SCHEMA)
            with self.write():
                for job in self.rows("SELECT id FROM jobs WHERE status IN ('queued','running')"):
                    self.db.execute("UPDATE jobs SET status='cancelled',error=?,finished_at=? WHERE id=?",
                                    ("服务重启中断", now(), job["id"]))
                    self.audit("job.cancelled", job["id"], "服务重启中断", "system")
                if not self.rows("SELECT 1 FROM meta WHERE key='seeded_presets'"):
                    for preset in DEFAULT_PRESETS:
                        self.db.execute("INSERT INTO presets VALUES(?,?)",
                                        (new_id(), dumps(dict(preset, builtin=True))))
                    self.db.execute("INSERT INTO meta VALUES('seeded_presets','1')")
            if not self.rows("SELECT 1 FROM meta WHERE key='seeded_demos'"):
                with self.write():
                    if not self.rows("SELECT 1 FROM projects LIMIT 1"):
                        self.seed_demos()
                    self.db.execute("INSERT INTO meta VALUES('seeded_demos','1')")
        except BaseException:
            self.db.close()
            raise

    @contextmanager
    def write(self):
        """Serialize read-modify-write, including the archive swap, across request threads."""
        with self.lock:
            if self.db.in_transaction:
                yield
                return
            with ExitStack() as cleanup, ExitStack() as rollback:
                self._rollback = rollback
                self._cleanup = cleanup
                self._after_commit = ExitStack()
                self.db.execute("BEGIN IMMEDIATE")
                try:
                    yield
                    self.db.commit()
                    rollback.pop_all()
                except BaseException:
                    self.db.rollback()
                    rollback.close()
                    raise
                self._after_commit.close()

    def after_commit(self, callback, *args, **kwargs):
        self._after_commit.callback(callback, *args, **kwargs)

    def rows(self, sql, params=()):
        with self.lock:
            return [dict(row) for row in self.db.execute(sql, params)]

    def one(self, sql, params=()):
        rows = self.rows(sql, params)
        if not rows:
            raise NotFound("记录不存在或已删除。")
        return rows[0]

    def close(self):
        with self.lock:
            self.db.close()

    def backup_to(self, dest_path):
        with self.lock, closing(sqlite3.connect(dest_path)) as backup:
            self.db.backup(backup)

    def audit(self, action, target, detail="", actor="local"):
        with self.lock:
            self.db.execute("INSERT INTO audit_logs(created_at,actor,action,target,detail) "
                            "VALUES(?,?,?,?,?)", (now(), actor, action, target, detail))

    def audit_log(self, q, limit):
        return self.rows("SELECT * FROM audit_logs WHERE "
                         "instr(lower(actor||' '||action||' '||target||' '||detail),lower(?)) "
                         "ORDER BY id DESC LIMIT ?", (q.strip(), limit))

    def seed_demos(self):
        examples = sorted(self.settings.examples_dir.glob("*.nest"))
        trials = [self.settings.trials_dir / f"trial_{i:02d}.nest" for i in range(1, 6)]
        paths = sorted(examples + trials, key=lambda f: f.stem == "实图衍生-300件")
        seeded = 0
        with self.write():
            for path in paths:
                if not path.is_file() or self.rows("SELECT 1 FROM projects WHERE demo_key=?", (path.name,)):
                    continue
                project, plan, locks = load_project(path)
                preset = DEFAULT_PRESETS[4 if any(p.asset for p in project.parts) else 0]
                self.create_project(project, dict(preset, name=path.stem), "demo", plan, locks,
                                    copy_from=path)
                seeded += 1
        return seeded

    @staticmethod
    def _summary(row):
        row.pop("demo_key")
        row.update(json.loads(row.pop("summary") or "{}"))
        return row

    def project(self, pid):
        return self._summary(self.one("SELECT * FROM projects WHERE id=?", (pid,)))

    def projects(self, q, status, source):
        clauses, args = [], []
        if q.strip():
            clauses.append("instr(lower(name||' '||code||' '||material||' '||notes),lower(?))")
            args.append(q.strip())
        if status and status != "all":
            clauses.append("status=?")
            args.append(status)
        if source and source != "all":
            clauses.append("source_kind=?")
            args.append(source)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        return [self._summary(r) for r in
                self.rows("SELECT * FROM projects" + where + " ORDER BY updated_at DESC", args)]

    def document(self, pid):
        with self.lock:
            row = self.project(pid)
            project, plan, locks = load_project(self.data / "projects" / (row["id"] + ".nest"))
            return row, project, plan, locks

    def detail(self, pid, project=None, locks=None):
        with self.lock:
            if project is None:
                record, project, _, locks = self.document(pid)
            else:
                record = self.project(pid)
            plans = self.plans(pid=pid)
            active = next((item for item in plans if item["is_active"]), None)
            return dict(record, parts=[part_detail(p) for p in project.parts],
                        locks=sorted(locks or ()), plans=plans, active_plan=active,
                        active_job=self.active_job(pid))

    def create_project(self, project: Project, fields, source="manual", plan=None,
                       locks=(), *, copy_from=None):
        pid, created = new_id(), now()
        data = DEFAULT_PRESETS[0] | fields
        code = data.get("code") or "HX-" + pid[:8].upper()
        with self.write():
            self.db.execute(
                "INSERT INTO projects(id,name,code,material,thickness_mm,unit_price_m2,notes,"
                "source_kind,demo_key,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (pid, data["name"], code, data["material"], data["thickness_mm"],
                 data["unit_price_m2"], data.get("notes", ""), source,
                 copy_from.name if copy_from else None, created, created))
            self.save(pid, project, plan, locks, label="初始方案", source=source, copy_from=copy_from)
            self.audit("project.created", pid, data["name"], "system" if source == "demo" else "local")
        return pid

    def edit_metadata(self, pid, changes):
        fields = {key: changes[key] for key in META_FIELDS if key in changes}
        if not fields:
            return
        with self.write():
            row = self.project(pid)
            values = {**fields, "updated_at": now()}
            if "unit_price_m2" in fields and row.get("active_metrics"):
                summary = json.loads(self.one("SELECT summary FROM projects WHERE id=?", (pid,))["summary"])
                stats = summary["active_metrics"]
                stats["material_cost"] = material_cost(Project(row["width"], row["height"]),
                                                       stats["sheets"], fields["unit_price_m2"])
                values["summary"] = dumps(summary)
            self.db.execute("UPDATE projects SET " + ",".join(f"{k}=?" for k in values) +
                            " WHERE id=?", (*values.values(), pid))

    def _snapshot(self, pid, project, plan, locks, label, source, stats):
        # Keep source geometry as well, so a later deletion never corrupts history.
        plan_id = new_id()
        path = self.data / "plans" / (plan_id + ".json")
        self._rollback.callback(path.unlink, missing_ok=True)
        path.write_text(dumps(dict(asdict(plan), locks=sorted(locks), project=project_data(project))),
                        encoding="utf-8")
        self.db.execute("INSERT INTO plans(id,project_id,revision,label,source_kind,metrics,created_at)"
                        " VALUES(?,?,?,?,?,?,?)",
                        (plan_id, pid, project.revision, label, source, dumps(stats), now()))
        return plan_id

    def save(self, pid, project, plan=None, locks=(), *, plan_id=None, label="手动调整",
             source="manual", copy_from=None, stats=None):
        """Create an immutable plan if needed. A late solve cannot replace newer inputs."""
        with self.write():
            row = self.project(pid)
            if plan is not None and stats is None:
                stats = layout(project, plan, locks, row["unit_price_m2"])[0]
            if plan is not None and not plan_id:
                plan_id = self._snapshot(pid, project, plan, locks, label, source, stats)
            if source == "solver" and project.revision != row["revision"]:
                return plan_id
            summary = {k: getattr(project, k) for k in STOCK_FIELDS}
            summary.update(parts_count=project.count, types_count=len(project.parts),
                           holes_count=sum(len(p.holes) * p.qty for p in project.parts),
                           active_metrics=stats, thumbnail_svg=thumbnail_svg(project, plan))
            status = "draft" if plan is None else ("partial" if plan.unplaced else "solved")
            self.db.execute("UPDATE projects SET revision=?,status=?,active_plan_id=?,summary=?,"
                            "updated_at=? WHERE id=?",
                            (project.revision, status, plan_id, dumps(summary), now(), pid))
            path = self.data / "projects" / (row["id"] + ".nest")
            if path.exists():
                # save_project uses os.replace; preserve the previous inode until COMMIT.
                old = path.with_suffix("." + new_id() + ".bak")
                try:
                    os.link(path, old)
                except OSError:
                    shutil.copyfile(path, old)
                self._cleanup.callback(old.unlink, missing_ok=True)
                self._rollback.callback(os.replace, old, path)
            else:
                self._rollback.callback(path.unlink, missing_ok=True)
            if copy_from:
                shutil.copyfile(copy_from, path)
            else:
                save_project(path, project, plan, locks)
            return plan_id

    def delete_project(self, pid):
        with self.write():
            record = self.project(pid)
            if self.active_job(pid):
                raise ValueError("请先取消该工程的求解任务。")
            for plan in self.rows("SELECT id FROM plans WHERE project_id=?", (pid,)):
                path = self.data / "plans" / (plan["id"] + ".json")
                self.after_commit(path.unlink, missing_ok=True)
            for export in self.rows("SELECT id FROM exports WHERE project_id=?", (pid,)):
                folder = self.data / "exports" / export["id"]
                self.after_commit(shutil.rmtree, folder, ignore_errors=True)
            path = self.data / "projects" / (record["id"] + ".nest")
            self.after_commit(path.unlink, missing_ok=True)
            self.db.execute("DELETE FROM projects WHERE id=?", (pid,))
            self.audit("project.deleted", pid, record["name"])

    def plans(self, pid=None, status="", q="", limit=-1, plan_id=None):
        sql = ("SELECT a.*,p.name AS project_name,p.code AS project_code,"
               "round((julianday(j.finished_at)-julianday(j.started_at))*86400,2) AS elapsed_s,"
               "p.active_plan_id,p.revision AS current_revision FROM plans a "
               "JOIN projects p ON p.id=a.project_id LEFT JOIN jobs j ON j.plan_id=a.id WHERE 1=1")
        args = []
        for column, value in (("a.project_id", pid), ("a.id", plan_id),
                              ("a.review_status", None if status in ("", "all") else status)):
            if value is not None:
                sql += f" AND {column}=?"
                args.append(value)
        if q.strip():
            sql += " AND instr(lower(p.name||' '||p.code||' '||a.label||' '||a.review_note),lower(?))"
            args.append(q.strip())
        result = self.rows(sql + " ORDER BY a.created_at DESC LIMIT ?", (*args, limit))
        for row in result:
            row["metrics"] = json.loads(row["metrics"])
            row["plan_id"] = row["id"]
            row["is_active"] = row.pop("active_plan_id") == row["id"]
            row["stale"] = row["revision"] != row.pop("current_revision")
            row["valid"] = not row["stale"]
        return result

    def plan(self, pid, plan_id):
        result = self.plans(pid=pid, plan_id=plan_id)
        if not result:
            raise NotFound("工程中没有这个方案。")
        return result[0]

    def select_plan(self, pid, plan_id=None, *, allow_stale=False):
        with self.lock:
            row, project, active, locks = self.document(pid)
            if not plan_id or plan_id == row["active_plan_id"]:
                return row, project, active, locks
            record = self.plan(pid, plan_id)
            if record["stale"] and not allow_stale:
                raise ValueError("参数已变更，原方案已过期，请重新排样。")
            path = self.data / "plans" / (record["id"] + ".json")
            data = json.loads(path.read_text("utf-8"))
            if record["stale"]:
                project = project_from(data["project"], project.assets)
            return row, project, plan_from(data), {tuple(k) for k in data["locks"]}

    def review(self, pid, plan_id, status, note):
        with self.write():
            self.plan(pid, plan_id)
            self.db.execute("UPDATE plans SET review_status=?,review_note=?,reviewed_at=? WHERE id=?",
                            (status, note, None if status == "unreviewed" else now(), plan_id))
            self.audit("plan.review", plan_id, f"{status} {note}")
            return self.plan(pid, plan_id)

    def jobs(self, limit=50, *, job_id=None, pid=None, states=()):
        sql = ("SELECT j.*,p.name AS project_name FROM jobs j JOIN projects p ON "
               "p.id=j.project_id WHERE 1=1")
        args = []
        if job_id:
            sql += " AND j.id=?"
            args.append(job_id)
        if pid:
            sql += " AND j.project_id=?"
            args.append(pid)
        if states:
            sql += " AND j.status IN (" + ",".join("?" for _ in states) + ")"
            args.extend(states)
        result = self.rows(sql + " ORDER BY j.created_at DESC LIMIT ?", (*args, limit))
        for row in result:
            row["job_id"] = row["id"]
            row["options"] = json.loads(row["options"])
            stage = {"queued": "等待求解", "running": "正在排样", "completed": "求解完成",
                     "failed": "求解失败", "cancelled": "已取消"}
            row["stage"] = stage[row["status"]]
            if row["status"] == "running" and row["total"]:
                row["stage"] = f"正在优化：第 {row['trial']}/{row['total']} 组候选方案"
            row["progress"] = (1.0 if row["status"] == "completed" else
                               min(0.99, row["trial"] / row["total"]) if row["total"] else
                               (0.05 if row["status"] == "running" else 0.0))
            start = row["started_at"]
            end = row["finished_at"] or now()
            row["elapsed_s"] = (round((datetime.fromisoformat(end) -
                                       datetime.fromisoformat(start)).total_seconds(), 2)
                                if start else 0)
        return result

    def job(self, job_id):
        result = self.jobs(job_id=job_id)
        if not result:
            raise NotFound("求解任务不存在。")
        return result[0]

    def active_job(self, pid=None):
        running = self.jobs(1, pid=pid, states=("running",))
        if pid and not running:
            running = self.jobs(1, pid=pid, states=("queued",))
        return running[0] if running else None

    def stats(self):
        with self.lock:
            return dict(self.one("SELECT (SELECT count(*) FROM projects) AS project_count,"
                                 "(SELECT count(*) FROM plans) AS plan_count,"
                                 "(SELECT count(*) FROM exports) AS export_count,"
                                 "(SELECT count(*) FROM jobs WHERE status='queued') AS queued_jobs"),
                        active_job=self.active_job())

    def exports(self, pid="", limit=50, export_id=None):
        sql = ("SELECT e.*,p.name AS project_name FROM exports e JOIN projects p ON "
               "p.id=e.project_id WHERE 1=1")
        args = []
        if pid:
            sql += " AND e.project_id=?"
            args.append(pid)
        if export_id:
            sql += " AND e.id=?"
            args.append(export_id)
        items = self.rows(sql + " ORDER BY e.created_at DESC LIMIT ?", (*args, limit))
        for item in items:
            item["export_id"] = item["id"]
            item["partial"] = bool(item["partial"])
            item["download_url"] = f"/api/v1/exports/{item['id']}/download"
        return items

    def presets(self, preset_id=None):
        rows = (self.rows("SELECT * FROM presets ORDER BY rowid") if preset_id is None else
                [self.one("SELECT * FROM presets WHERE id=?", (preset_id,))])
        return [dict(json.loads(r["data"]), id=r["id"]) for r in rows]
