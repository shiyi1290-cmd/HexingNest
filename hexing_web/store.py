"""SQLite WAL catalog and transaction boundary for HexingNest documents."""

from collections import OrderedDict
from contextlib import closing, contextmanager, ExitStack
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from threading import RLock
from uuid import uuid4

from nesting.model import Project
from nesting.storage import dumps

from . import documents, store_views
from .geometry_api import layout
from .settings import DEFAULT_PRESETS, Settings
from .store_views import STOCK_FIELDS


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
    manual_version INTEGER NOT NULL DEFAULT 0,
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

META_FIELDS = ("name", "code", "material", "thickness_mm", "unit_price_m2", "notes")


class Store:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.data = Path(settings.data).resolve()
        self.path = self.data / "hexing.sqlite3"
        self.lock = RLock()
        self._documents = OrderedDict()
        documents.ensure_directories(self.data)
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.executescript("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;" + SCHEMA)
            with self.write():
                if not any(r["name"] == "manual_version" for r in self.rows("PRAGMA table_info(projects)")):
                    self.db.execute("ALTER TABLE projects ADD COLUMN manual_version INTEGER NOT NULL DEFAULT 0")
                for job in self.rows("SELECT id FROM jobs WHERE status IN ('queued','running')"):
                    self.db.execute("UPDATE jobs SET status='cancelled',error=?,finished_at=? WHERE id=?",
                                    ("服务重启中断", now(), job["id"]))
                    self.audit("job.cancelled", job["id"], "服务重启中断", "system")
                if not self.rows("SELECT 1 FROM meta WHERE key='seeded_presets'"):
                    self.db.executemany("INSERT INTO presets VALUES(?,?)",
                                        ((new_id(), dumps(dict(p, builtin=True))) for p in DEFAULT_PRESETS))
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
                self._rollback, self._cleanup, self._after_commit = rollback, cleanup, ExitStack()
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

    @staticmethod
    def _first(rows, message):
        if not rows:
            raise NotFound(message)
        return rows[0]

    def one(self, sql, params=()):
        return self._first(self.rows(sql, params), "记录不存在或已删除。")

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
        seeded = 0
        with self.write():
            keys = self.db.execute("SELECT demo_key FROM projects WHERE demo_key IS NOT NULL")
            for path, (project, plan, locks) in documents.demo_archives(self.settings, (r[0] for r in keys)):
                preset = DEFAULT_PRESETS[4 if any(p.asset for p in project.parts) else 0]
                self.create_project(project, dict(preset, name=path.stem), "demo", plan, locks, copy_from=path)
                seeded += 1
        return seeded

    def project(self, pid):
        return store_views.format_project_summary_row(self.one("SELECT * FROM projects WHERE id=?", (pid,)))

    def manual_version(self, pid):
        return self.one("SELECT manual_version FROM projects WHERE id=?", (pid,))["manual_version"]

    def _listing(self, sql, order, filters, limit=-1):
        # Predicates and ordering are internal SQL fragments; bind every filter value.
        predicates, args = [], []
        for predicate, value in filters:
            if value is not None:
                predicates.append(predicate)
                args.extend(value if isinstance(value, tuple) else (value,))
        where = " WHERE " + " AND ".join(predicates) if predicates else ""
        return self.rows(f"{sql}{where} ORDER BY {order} DESC LIMIT ?", (*args, limit))

    def projects(self, q, status, source):
        rows = self._listing("SELECT * FROM projects", "updated_at", [
            ("instr(lower(name||' '||code||' '||material||' '||notes),lower(?))", q.strip() or None),
            ("status=?", status if status and status != "all" else None),
            ("source_kind=?", source if source and source != "all" else None)])
        return [store_views.format_project_summary_row(row) for row in rows]

    def _stamp(self, pid):
        stat = documents.project_path(self.data, pid).stat()
        return stat.st_mtime_ns, stat.st_size

    def _remember(self, pid, stamp, document):
        self._documents[pid] = stamp, document
        self._documents.move_to_end(pid)
        if len(self._documents) > 8:
            self._documents.popitem(last=False)

    def document(self, pid):
        with self.lock:
            row = self.project(pid)
            stamp = self._stamp(pid)
            cached = self._documents.get(pid)
            if cached is None or cached[0] != stamp:
                self._remember(pid, stamp, documents.read_project_archive(self.data, pid))
            self._documents.move_to_end(pid)
            project, plan, locks = self._documents[pid][1]
            # Only decoded archives enter the cache: points/angles are tuples
            # and asset bytes immutable. Give editors their own mutable lists.
            parts = [replace(p, points=p.points.copy(), holes=[r.copy() for r in p.holes])
                     for p in project.parts]
            project = replace(project, parts=parts, assets=project.assets.copy())
            if plan is not None:
                plan = replace(plan, placements=[replace(p) for p in plan.placements],
                               unplaced=[replace(u) for u in plan.unplaced])
            return row, project, plan, locks.copy()

    def detail(self, pid, project=None, locks=None):
        with self.lock:
            if project is None:
                record, project, _, locks = self.document(pid)
            else:
                record = self.project(pid)
            return store_views.project_detail(record, project, locks, self.plans(pid=pid), self.active_job(pid))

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
            self.save(pid, project, plan, locks, label="初始方案", source=source, copy_from=copy_from,
                      bump_manual=False)
            self.audit("project.created", pid, data["name"], "system" if source == "demo" else "local")
        return pid

    def edit_metadata(self, pid, changes, *, reprice_plans=True):
        fields = {key: changes[key] for key in META_FIELDS if key in changes}
        if not fields:
            return
        with self.write():
            row = self.one("SELECT revision,summary FROM projects WHERE id=?", (pid,))
            values = store_views.metadata_values(fields, row["summary"], now())
            self.db.execute("UPDATE projects SET " + ",".join(f"{k}=?" for k in values) +
                            " WHERE id=?", (*values.values(), pid))
            if reprice_plans and "unit_price_m2" in fields:
                summary = json.loads(row["summary"] or "{}")
                plans = self.rows("SELECT id,metrics FROM plans WHERE project_id=? AND revision=?",
                                  (pid, row["revision"]))
                for plan in plans:
                    metrics = json.loads(plan["metrics"])
                    store_views.reprice(metrics, summary, fields["unit_price_m2"])
                    self.db.execute("UPDATE plans SET metrics=? WHERE id=?", (dumps(metrics), plan["id"]))

    def save(self, pid, project, plan=None, locks=(), *, plan_id=None, label="手动调整",
             source="manual", copy_from=None, stats=None, verified=False, bump_manual: bool = True,
             expected_manual_version: int | None = None, update_snapshot_locks=False):
        """Return the plan ID, or (ID, activated) for a version-guarded solver write."""
        with self.write():
            row = self.one("SELECT id,revision,manual_version,unit_price_m2 FROM projects WHERE id=?", (pid,))
            guarded = source == "solver" and expected_manual_version is not None
            if plan is not None and stats is None:
                stats = layout(project, plan, locks, row["unit_price_m2"])[0]
            new_plan = plan is not None and not plan_id
            if new_plan:
                plan_id = new_id()
                documents.write_plan_snapshot(self.data, plan_id, project, plan, locks,
                                              on_rollback=self._rollback.callback)
                self.db.execute("INSERT INTO plans(id,project_id,revision,label,source_kind,metrics,created_at)"
                                " VALUES(?,?,?,?,?,?,?)",
                                (plan_id, pid, project.revision, label, source, dumps(stats), now()))
            if source == "solver" and (project.revision != row["revision"] or
                                       (guarded and row["manual_version"] != expected_manual_version)):
                return (plan_id, False) if guarded else plan_id
            if update_snapshot_locks and plan is not None and not new_plan:
                documents.update_plan_snapshot_locks(
                    self.data, plan_id, locks, on_rollback=self._rollback.callback,
                    on_cleanup=self._cleanup.callback)
            summary = store_views.build_project_summary(project, plan, stats)
            status = "draft" if plan is None else ("partial" if plan.unplaced else "solved")
            self.db.execute("UPDATE projects SET revision=?,status=?,active_plan_id=?,summary=?,"
                            "updated_at=?,manual_version=manual_version+? WHERE id=?",
                            (project.revision, status, plan_id, dumps(summary), now(),
                             int(bump_manual and source != "solver"), pid))
            self._documents.pop(pid, None)
            self._rollback.callback(self._documents.pop, pid, None)
            restored = documents.write_project_archive(
                self.data, row["id"], project, plan, locks, copy_from=copy_from,
                verified=verified,
                on_rollback=self._rollback.callback, on_cleanup=self._cleanup.callback)
            if restored is not None:
                self._remember(pid, self._stamp(pid), restored)
            return (plan_id, True) if guarded else plan_id

    def delete_project(self, pid):
        with self.write():
            record = self.project(pid)
            if self.active_job(pid):
                raise ValueError("请先取消该工程的求解任务。")
            plans = self.db.execute("SELECT id FROM plans WHERE project_id=?", (pid,))
            exports = self.db.execute("SELECT id FROM exports WHERE project_id=?", (pid,))
            documents.schedule_project_cleanup(self.data, record["id"], (p[0] for p in plans),
                                               (e[0] for e in exports), after_commit=self.after_commit)
            self.db.execute("DELETE FROM projects WHERE id=?", (pid,))
            self._documents.pop(pid, None)
            self.audit("project.deleted", pid, record["name"])

    def plans(self, pid=None, status="", q="", limit=-1, plan_id=None):
        sql = ("SELECT a.*,p.name AS project_name,p.code AS project_code,"
               "p.unit_price_m2 AS current_unit_price_m2,p.summary AS project_summary,"
               "round((julianday(j.finished_at)-julianday(j.started_at))*86400,2) AS elapsed_s,"
               "p.active_plan_id,p.revision AS current_revision FROM plans a "
               "JOIN projects p ON p.id=a.project_id LEFT JOIN jobs j ON j.plan_id=a.id")
        rows = self._listing(sql, "a.created_at", [
            ("a.project_id=?", pid), ("a.id=?", plan_id),
            ("a.review_status=?", None if status in ("", "all") else status),
            ("instr(lower(p.name||' '||p.code||' '||a.label||' '||a.review_note),lower(?))",
             q.strip() or None)], limit)
        return [store_views.format_plan_row(row) for row in rows]

    def plan(self, pid, plan_id):
        return self._first(self.plans(pid=pid, plan_id=plan_id), "工程中没有这个方案。")

    def plan_assets(self, pid):
        plans = self.rows("SELECT id FROM plans WHERE project_id=?", (pid,))
        return documents.referenced_plan_assets(self.data, (p["id"] for p in plans))

    def select_plan(self, pid, plan_id=None, *, allow_stale=False):
        with self.lock:
            row, project, active, locks = self.document(pid)
            if not plan_id or plan_id == row["active_plan_id"]:
                return row, project, active, locks
            record = self.plan(pid, plan_id)
            if record["stale"] and not allow_stale:
                raise ValueError("参数已变更，原方案已过期，请重新排样。")
            original, plan, locks = documents.read_plan_snapshot(
                self.data, record["id"], project.assets, include_project=record["stale"])
            return row, original if record["stale"] else project, plan, locks

    def review(self, pid, plan_id, status, note):
        with self.write():
            self.plan(pid, plan_id)
            self.db.execute("UPDATE plans SET review_status=?,review_note=?,reviewed_at=? WHERE id=?",
                            (status, note, None if status == "unreviewed" else now(), plan_id))
            self.audit("plan.review", plan_id, f"{status} {note}")
            return self.plan(pid, plan_id)

    def jobs(self, limit=50, *, job_id=None, pid=None, states=()):
        sql = "SELECT j.*,p.name AS project_name FROM jobs j JOIN projects p ON p.id=j.project_id"
        filters = [("j.id=?", job_id or None), ("j.project_id=?", pid or None)]
        if states:
            states = tuple(states)
            filters.append(("j.status IN (" + ",".join("?" for _ in states) + ")", states))
        rows = self._listing(sql, "j.created_at", filters, limit)
        return [store_views.format_job_row(row, current_time=now()) for row in rows]

    def job(self, job_id):
        return self._first(self.jobs(job_id=job_id), "求解任务不存在。")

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
        sql = "SELECT e.*,p.name AS project_name FROM exports e JOIN projects p ON p.id=e.project_id"
        rows = self._listing(sql, "e.created_at", [("e.project_id=?", pid or None),
                                                   ("e.id=?", export_id or None)], limit)
        return [store_views.format_export_row(row) for row in rows]

    def presets(self, preset_id=None):
        rows = (self.rows("SELECT * FROM presets ORDER BY rowid") if preset_id is None else
                [self.one("SELECT * FROM presets WHERE id=?", (preset_id,))])
        return [dict(json.loads(r["data"]), id=r["id"]) for r in rows]
