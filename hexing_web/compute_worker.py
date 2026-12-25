"""Adapter for the isolated main.py --compute process and its file protocol."""

from dataclasses import asdict
import json
import os
import signal
import subprocess
import sys

import psutil

from nesting.solver import check_locks
from nesting.storage import dumps, plan_from, project_data
from nesting.validation import validate

from .geometry_api import check_input
from .settings import ROOT

_SYSTEM_ANGLE_SETS = frozenset(frozenset(range(0, 360, step)) for step in (90, 45, 30, 15))


def stop_process_tree(proc):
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


def prepare_submission(project, active, locks, *, use_locks, allow_hole_nesting, free_angle_step):
    """Apply requested constraints to the submitted document and check fixed placements."""
    if not project.parts:
        raise ValueError("请先添加零件。")
    if free_angle_step not in (None, 15, 30, 45):
        raise ValueError("自由角度步长应为 15°、30° 或 45°。")
    changed = False
    if allow_hole_nesting is not None and project.allow_hole_nesting != allow_hole_nesting:
        project.allow_hole_nesting = allow_hole_nesting
        changed = True
    if free_angle_step:
        target = tuple(range(0, 360, free_angle_step))
        target_set = frozenset(target)
        for part in project.parts:
            angles = frozenset(part.angles)
            if not part.asset and angles in _SYSTEM_ANGLE_SETS and angles != target_set:
                part.angles = target
                changed = True
    if changed:
        project.revision += 1
        check_input(project)
    if active and locks and not use_locks:
        raise ValueError("当前存在已锁定零件，请先解锁后再取消保留锁定位置。")
    fixed = [p for p in active.placements if (p.uid, p.copy) in locks] if (
        active and locks and use_locks) else []
    if fixed:
        check_locks(project, fixed)
    return changed, fixed


def prepare_compute_input(folder, project, fixed):
    # project_data copies each part. Keep image footprints and rotations, but
    # omit asset references because the worker receives no bitmap bytes.
    geometry = project_data(project)
    for part in geometry["parts"]:
        part["asset"] = ""
    (folder / "input.json").write_text(
        dumps(dict(project=geometry, fixed=[asdict(p) for p in fixed])), encoding="utf-8")


def spawn_compute_process(folder, root=ROOT):
    # The portable engine dispatches --compute itself; there is no main.py
    # alongside the frozen runtime. Source builds still use the Python entry.
    command = [sys.executable]
    if not getattr(sys, "frozen", False):
        command.append(str(root / "main.py"))
    return subprocess.Popen(
        [*command, "--compute", str(folder)],
        cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        start_new_session=os.name != "nt")


def read_progress_sample(folder, previous):
    try:
        tokens = (folder / "progress.txt").read_text("ascii").split()
        if tokens == previous:
            return None
        trial, total, done, count = map(int, tokens)
        percent = 100 * (trial - 1 + done / max(count, 1)) / max(total, 1)
    except (OSError, ValueError, OverflowError):  # worker may still be writing
        return None
    return tokens, trial, total, done, count, min(99, max(0, round(percent, 1)))


def load_compute_result(folder, returncode, project):
    path = folder / "output.json"
    if not path.exists():
        raise ValueError(f"求解进程异常退出，退出码 {returncode}。")
    try:
        result = json.loads(path.read_text("utf-8"))
        if not isinstance(result, dict):
            raise TypeError("output root must be a dict")
    except (json.JSONDecodeError, TypeError):
        raise ValueError("求解输出文件损坏或缺少方案数据。") from None
    if result.get("error") or returncode:
        raise ValueError(result.get("error") or f"求解失败，退出码 {returncode}。")
    try:
        plan = plan_from(result["plan"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("求解输出文件损坏或缺少方案数据。") from None
    errors = validate(project, plan)
    if errors:
        raise ValueError("；".join(errors[:3]))
    return plan
