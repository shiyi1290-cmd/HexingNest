"""Solver subprocess. Only point lists and parameters cross the process boundary."""
import json
import sys
from dataclasses import asdict
from pathlib import Path
from .model import Placement
from .storage import project_from, dumps


def _bind_kill_on_close():
    """Put this compute process and its future pool workers in a private job."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import c_int64, c_size_t, c_uint32, c_uint64, wintypes

        class BasicLimitInformation(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", c_int64),
                ("PerJobUserTimeLimit", c_int64),
                ("LimitFlags", c_uint32),
                ("MinimumWorkingSetSize", c_size_t),
                ("MaximumWorkingSetSize", c_size_t),
                ("ActiveProcessLimit", c_uint32),
                ("Affinity", c_size_t),
                ("PriorityClass", c_uint32),
                ("SchedulingClass", c_uint32),
            ]

        class IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", c_uint64),
                ("WriteOperationCount", c_uint64),
                ("OtherOperationCount", c_uint64),
                ("ReadTransferCount", c_uint64),
                ("WriteTransferCount", c_uint64),
                ("OtherTransferCount", c_uint64),
            ]

        class ExtendedLimitInformation(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimitInformation),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", c_size_t),
                ("JobMemoryLimit", c_size_t),
                ("PeakProcessMemoryUsed", c_size_t),
                ("PeakJobMemoryUsed", c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        kernel32.CreateJobObjectW.restype = handle
        kernel32.SetInformationJobObject.argtypes = (handle, ctypes.c_int, ctypes.c_void_p, c_uint32)
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.GetCurrentProcess.argtypes = ()
        kernel32.GetCurrentProcess.restype = handle
        kernel32.AssignProcessToJobObject.argtypes = (handle, handle)
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (handle,)
        kernel32.CloseHandle.restype = wintypes.BOOL

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        assigned = False
        try:
            info = ExtendedLimitInformation()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                return None
            assigned = kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())
            return job if assigned else None
        finally:
            if not assigned:
                kernel32.CloseHandle(job)
    except Exception:
        return None


def run_job(folder):
    # The worker itself belongs to the job. Let Windows close its handle at exit.
    _job_handle = _bind_kill_on_close()
    root = Path(folder)
    dense = None
    prev_force_serial = False
    try:
        from . import dense as _dense
        from .solver import solve
        if sys.platform == "win32" and _job_handle is None:
            dense = _dense
            prev_force_serial = dense._FORCE_SERIAL
            dense._FORCE_SERIAL = True
        data = json.loads((root / "input.json").read_text(encoding="utf-8"))
        project = project_from(data["project"])
        # Older senders keep photo names in this geometry-only protocol.
        # Match the Web submission on the worker copy; the caller validates
        # the returned plan against the original project, including its assets.
        for part in project.parts:
            if part.asset:
                part.asset = ""
        fixed = [Placement(**p) for p in data["fixed"]]
        def progress(trial, total, done, count):
            (root/"progress.txt").write_text(f"{trial} {total} {done} {count}",encoding="ascii")
        plan = solve(project, fixed=fixed, progress=progress)
        result = {"plan": asdict(plan)}
    except Exception as exc:
        result = {"error": f"{type(exc).__name__}：{exc}"}
    finally:
        if dense is not None:
            dense._FORCE_SERIAL = prev_force_serial
    (root / "output.json").write_text(dumps(result), encoding="utf-8")
    return int("error" in result)
