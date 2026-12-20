"""Single-consumer queue for the original main.py --compute worker."""

from collections import OrderedDict
from dataclasses import asdict
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
from threading import Condition, Thread

import psutil

from nesting.solver import check_locks
from nesting.storage import dumps, plan_from, project_data
from nesting.validation import validate

from .geometry_api import check_input, layout, material_cost
from .settings import ROOT
from .store import new_id, now

log = logging.getLogger(__name__)


def _stop(proc):
    """Windows venv executables may be launchers, not the compute process itself."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            children = psutil.Process(proc.pid).children(recursive=True)
        except psutil.NoSuchProcess:
            children = []
        proc.terminate()
        # Terminating the interpreter closes nesting.worker's kill-on-close job.
        for child in children:
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs(children, timeout=2)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


class Runner:
    def __init__(self, store, signal_event):
        self.store = store
        self.signal = signal_event
        self.condition = Condition(store.lock)
        self.pending = OrderedDict()
        self.active = None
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
            if not project.parts:
                raise ValueError("请先添加零件。")
            if free_angle_step not in (None, 15, 30, 45):
                raise ValueError("自由角度步长应为 15°、30° 或 45°。")
            changed = False
            if allow_hole_nesting is not None and project.allow_hole_nesting != allow_hole_nesting:
                project.allow_hole_nesting = allow_hole_nesting
                changed = True
            if free_angle_step:
                for part in project.parts:
                    if not part.asset and set(part.angles) == {0, 90, 180, 270}:
                        part.angles = tuple(range(0, 360, free_angle_step))
                        changed = True
            if changed:
                project.revision += 1
                check_input(project)
            fixed = [p for p in active.placements if (p.uid, p.copy) in locks] if (
                active and locks and use_locks) else []
            if fixed:
                check_locks(project, fixed)
            jid = new_id()
            options = dict(use_locks=use_locks, allow_hole_nesting=project.allow_hole_nesting,
                           free_angle_step=free_angle_step, fixed_count=len(fixed))
            with self.store.write():
                if changed:
                    self.store.save(pid, project)
                    self.store.audit("project.constraints", pid, dumps(options))
                self.store.db.execute(
                    "INSERT INTO jobs(id,project_id,revision,label,status,options,count,created_at)"
                    " VALUES(?,?,?,?,'queued',?,?,?)",
                    (jid, pid, project.revision, label or "自动排样", dumps(options),
                     project.count, now()))
                self.store.audit("job.queued", jid, pid)
            self.pending[jid] = (project, fixed)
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

    def _finish(self, jid, status, *, error=None, plan_id=None):
        with self.store.write():
            self.store.db.execute(
                "UPDATE jobs SET status=?,error=?,plan_id=?,finished_at=?,"
                "progress=CASE WHEN ?='completed' THEN 100 ELSE progress END WHERE id=?",
                (status, error, plan_id, now(), status, jid))
            self.store.audit("job." + status, jid, error or plan_id or "")
            job = self.store.job(jid)
            self.store.after_commit(self._finished, job)
        return job

    def _finished(self, job):
        if self.active == job["id"]:
            self.active = None
        self._notify(job, final=True)

    def _dispatch(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending or self.closing)
                if self.closing:
                    return
                jid, (project, fixed) = self.pending.popitem(last=False)
                self.active = jid
            folder = self.store.data / "jobs" / jid
            try:
                folder.mkdir()
                # --compute intentionally receives no image bytes. Send only their
                # rectangular footprints and original allowed rotations; otherwise
                # the dense solver's internal validation sees missing assets.
                geometry = project_data(project)
                for part in geometry["parts"]:
                    part["asset"] = ""
                (folder / "input.json").write_text(
                    dumps(dict(project=geometry, fixed=[asdict(p) for p in fixed])),
                    encoding="utf-8")
                self._run(jid, folder, project, fixed)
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
                shutil.rmtree(folder, ignore_errors=True)

    def _run(self, jid, folder, project, fixed):
        with self.condition:
            if self.active != jid:
                return
            command = [sys.executable]
            if not getattr(sys, "frozen", False):
                command.append(str(ROOT / "main.py"))
            proc = self.process = subprocess.Popen(
                [*command, "--compute", str(folder)],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                start_new_session=os.name != "nt")
            self.store.db.execute("UPDATE jobs SET status='running',started_at=? WHERE id=?", (now(), jid))
            job = self.store.job(jid)
            self._notify(job)
        previous = None
        while proc.poll() is None:
            try:
                proc.wait(timeout=0.15)
            except subprocess.TimeoutExpired:
                pass
            try:
                data = (folder / "progress.txt").read_text("ascii").split()
                if data == previous:
                    continue
                trial, total, done, count = map(int, data)
            except (OSError, ValueError):  # worker may still be writing this sample
                continue
            previous = data
            percent = 100 * (trial - 1 + done / max(count, 1)) / max(total, 1)
            with self.condition:
                if self.active != jid:
                    return
                self.store.db.execute("UPDATE jobs SET progress=?,trial=?,total=?,done=?,count=? "
                                      "WHERE id=?", (min(99, max(0, round(percent, 1))),
                                                     trial, total, done, count, jid))
                self._notify(self.store.job(jid))
        if self.active != jid:
            return
        path = folder / "output.json"
        if not path.exists():
            raise ValueError(f"求解进程异常退出，退出码 {proc.returncode}。")
        result = json.loads(path.read_text("utf-8"))
        if result.get("error") or proc.returncode:
            raise ValueError(result.get("error") or f"求解失败，退出码 {proc.returncode}。")
        plan = plan_from(result["plan"])
        errors = validate(project, plan)
        if errors:
            raise ValueError("；".join(errors[:3]))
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
                plan_id = self.store.save(pid, project, plan, locks, label=job["label"],
                                          source="solver", stats=stats)
                self._finish(jid, "completed", plan_id=plan_id)
            self.signal(dict(kind="project_updated", project_id=pid, plan_id=plan_id))
