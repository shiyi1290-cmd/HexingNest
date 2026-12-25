"""Single-consumer queue and job state transitions."""

from collections import OrderedDict
import logging
import shutil
from subprocess import TimeoutExpired
from threading import Condition, Thread

from nesting.storage import dumps

from .compute_worker import (load_compute_result, prepare_compute_input, prepare_submission,
                             read_progress_sample, spawn_compute_process, stop_process_tree)
from .geometry_api import layout, material_cost
from .store import new_id, now

log = logging.getLogger(__name__)
_stop = stop_process_tree


class Runner:
    def __init__(self, store, signal_event):
        self.store = store
        self.signal = signal_event
        self.condition = Condition(store.lock)
        self.pending = OrderedDict()
        self.active = None
        self.active_item = None
        self.process = None
        self.closing = False
        self.thread = Thread(target=self._dispatch, name="hexing-solver", daemon=True)
        self.thread.start()

    def _notify(self, job, *, final=False):
        event = dict(kind="job_done" if final else "job_progress", job=job, **job)
        self.signal(event)

    def submit(self, pid, *, use_locks=True, allow_hole_nesting=None,
               free_angle_step=None, label=""):
        with self.condition:
            if self.closing:
                raise ValueError("服务正在关闭。")
            _, project, active, locks = self.store.document(pid)
            changed, fixed = prepare_submission(
                project, active, locks, use_locks=use_locks,
                allow_hole_nesting=allow_hole_nesting, free_angle_step=free_angle_step)
            jid = new_id()
            options = dict(use_locks=use_locks, allow_hole_nesting=project.allow_hole_nesting,
                           free_angle_step=free_angle_step, fixed_count=len(fixed))
            with self.store.write():
                if changed:
                    self.store.save(pid, project)
                    self.store.audit("project.constraints", pid, dumps(options))
                base_manual_version = self.store.manual_version(pid)
                self.store.db.execute(
                    "INSERT INTO jobs(id,project_id,revision,label,status,options,count,created_at)"
                    " VALUES(?,?,?,?,'queued',?,?,?)",
                    (jid, pid, project.revision, label or "自动排样", dumps(options),
                     project.count, now()))
                self.store.audit("job.queued", jid, pid)
            self.pending[jid] = (pid, project, fixed, base_manual_version)
            job = self.store.job(jid)
            if changed:
                self.signal(dict(kind="project_updated", project_id=pid))
            self._notify(job)
            self.condition.notify()
            return job

    def cancel(self, jid, reason="用户取消"):
        with self.condition:
            job = self.store.job(jid)
            if job["status"] not in ("running", "queued"):
                return job
            self.pending.pop(jid, None)
            if self.active == jid and self.process is not None:
                _stop(self.process)
            return self._finish(jid, "cancelled", error=reason)

    def close(self):
        with self.condition:
            self.closing = True
            for jid in list(self.pending):
                self.cancel(jid, "服务关闭")
            if self.active:
                self.cancel(self.active, "服务关闭")
            self.condition.notify_all()
        self.thread.join()

    def _finish(self, jid, status, *, error=None, plan_id=None, activated=False):
        with self.store.write():
            self.store.db.execute(
                "UPDATE jobs SET status=?,error=?,plan_id=?,finished_at=?,"
                "progress=CASE WHEN ?='completed' THEN 100 ELSE progress END WHERE id=?",
                (status, error, plan_id, now(), status, jid))
            self.store.audit("job." + status, jid, error or plan_id or "")
            job = self.store.job(jid)
            self.store.after_commit(self._finished, job, activated)
        return job

    def project_assets(self, pid):
        with self.condition:
            assets = set()
            if self.active_item is not None and self.active_item[0] == pid:
                assets.update(p.asset for p in self.active_item[1].parts if p.asset)
            for item_pid, project, _, _ in self.pending.values():
                if item_pid == pid:
                    assets.update(p.asset for p in project.parts if p.asset)
            return assets

    def _finished(self, job, activated):
        if self.active == job["id"]:
            self.active = None
            self.active_item = None
        self._notify(dict(job, activated=activated), final=True)

    def _dispatch(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending or self.closing)
                if self.closing:
                    return
                jid, (pid, project, fixed, base_manual_version) = self.pending.popitem(last=False)
                self.active = jid
                self.active_item = (pid, project)
            folder = self.store.data / "jobs" / jid
            try:
                folder.mkdir()
                prepare_compute_input(folder, project, fixed)
                self._run(jid, folder, project, fixed, base_manual_version)
            except Exception as exc:
                with self.condition:
                    if self.active == jid:
                        log.exception("求解失败：%s", jid)
                        if self.process is not None:
                            _stop(self.process)
                        self._finish(jid, "failed", error=str(exc))
            finally:
                with self.condition:
                    self.process = None
                    if self.active is None:
                        self.active_item = None
                shutil.rmtree(folder, ignore_errors=True)

    def _run(self, jid, folder, project, fixed, base_manual_version):
        with self.condition:
            if self.active != jid:
                return
            proc = self.process = spawn_compute_process(folder)
            self.store.db.execute("UPDATE jobs SET status='running',started_at=? WHERE id=?", (now(), jid))
            job = self.store.job(jid)
            self._notify(job)
        previous = None
        while proc.poll() is None:
            try:
                proc.wait(timeout=0.15)
            except TimeoutExpired:
                pass
            sample = read_progress_sample(folder, previous)
            if sample is None:
                continue
            previous, trial, total, done, count, percent = sample
            with self.condition:
                if self.active != jid:
                    return
                self.store.db.execute("UPDATE jobs SET progress=?,trial=?,total=?,done=?,count=? "
                                      "WHERE id=?", (percent, trial, total, done, count, jid))
                self._notify(self.store.job(jid))
        if self.active != jid:
            return
        plan = load_compute_result(folder, proc.returncode, project)
        locks = {(p.uid, p.copy) for p in fixed}
        stats = layout(project, plan, locks, 0)[0]
        pid = job["project_id"]
        with self.condition:
            if self.active != jid:
                return
            with self.store.write():
                current = self.store.project(pid)
                if current["revision"] == project.revision and current["updated_at"] > job["created_at"]:
                    # Names may be edited without changing the geometric revision.
                    _, project, _, _ = self.store.document(pid)
                stats["material_cost"] = material_cost(project, stats["sheets"], current["unit_price_m2"])
                plan_id, activated = self.store.save(
                    pid, project, plan, locks, label=job["label"], source="solver", stats=stats,
                    expected_manual_version=base_manual_version)
                self._finish(jid, "completed", plan_id=plan_id, activated=activated)
            self.signal(dict(kind="project_updated", project_id=pid, plan_id=plan_id, activated=activated))
