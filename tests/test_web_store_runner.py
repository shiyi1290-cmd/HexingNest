"""Disk/SQLite transaction boundaries, catalog views and isolated worker protocol."""

from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, replace
import json
import sqlite3
from unittest.mock import Mock, patch

import pytest

from hexing_web import compute_worker as worker, documents, runner, store_views as views
from hexing_web.settings import Settings
from hexing_web.store import SCHEMA, NotFound, Store
from nesting.model import Part, Placement, Plan, Project, rectangle
from nesting.storage import dumps, save_project


@pytest.fixture
def store(tmp_path):
    settings = Settings(data=tmp_path, examples_dir=tmp_path / "none", trials_dir=tmp_path / "none")
    with closing(Store(settings)) as catalog:
        yield catalog


@pytest.fixture
def layout():
    project = Project(parts=[Part("a", "照片", rectangle(10, 10), qty=2, asset="a.png")],
                      assets={"a.png": b"image"}, revision=3)
    plan = Plan(3, [Placement("a", 1, 1, 5, 5, 0), Placement("a", 2, 1, 20, 5, 90)])
    return project, plan, {("a", 1)}


def test_first_write_and_snapshot_rollback(store, layout):
    project, plan, locks = layout
    with pytest.raises(RuntimeError, match="abort"), store.write():
        pid = store.create_project(project, {}, plan=plan, locks=locks)
        plan_id = store.project(pid)["active_plan_id"]
        assert documents.read_project_archive(store.data, pid) == layout
        assert documents.read_plan_snapshot(store.data, plan_id, project.assets) == layout
        assert not list((store.data / "projects").glob("*.tmp"))
        raise RuntimeError("abort")
    assert not documents.project_path(store.data, pid).exists()
    assert not documents.plan_path(store.data, plan_id).exists()
    with pytest.raises(NotFound):
        store.project(pid)
    assert store.plans() == []


@pytest.mark.parametrize("copy_source", [False, True])
@pytest.mark.parametrize("fallback", [False, True])
def test_archive_overwrite_rollback_and_commit(store, layout, monkeypatch, copy_source, fallback):
    project, plan, locks = layout
    pid = store.create_project(project, {}, plan=plan, locks=locks)
    path = documents.project_path(store.data, pid)
    original = path.read_bytes()
    changed = replace(project, width=250, revision=4)
    source = store.data / "source.nest" if copy_source else None
    if source:
        save_project(source, changed)
    if fallback:
        monkeypatch.setattr(documents.os, "link", Mock(side_effect=OSError("no hard links")))
    with pytest.raises(RuntimeError, match="abort"), store.write():
        store.save(pid, changed, copy_from=source)
        assert documents.read_project_archive(store.data, pid) == (changed, None, set())
        backup, = path.parent.glob("*.bak")
        assert backup.read_bytes() == original
        raise RuntimeError("abort")
    assert path.read_bytes() == original
    assert store.project(pid)["revision"] == project.revision
    assert list(path.parent.iterdir()) == [path]
    store.save(pid, changed, copy_from=source)
    assert store.document(pid)[1:] == (changed, None, set())
    assert list(path.parent.iterdir()) == [path]


def test_delete_files_only_after_commit(store, layout):
    project, plan, locks = layout
    pid = store.create_project(project, {}, plan=plan, locks=locks)
    plan_id = store.project(pid)["active_plan_id"]
    folder = documents.export_dir(store.data, "e")
    folder.mkdir()
    (folder / "file").write_bytes(b"test")
    store.db.execute("INSERT INTO exports VALUES('e', ?, ?, 'svg', 'file', 4, 'hash', 0, 'now')",
                     (pid, plan_id))
    paths = [documents.project_path(store.data, pid), documents.plan_path(store.data, plan_id), folder]
    with pytest.raises(RuntimeError, match="abort"), store.write():
        store.delete_project(pid)
        raise RuntimeError("abort")
    assert all(path.exists() for path in paths)
    with store.write():
        store.delete_project(pid)
        assert all(path.exists() for path in paths)
    assert not any(path.exists() for path in paths)


def test_late_solve_retains_history_but_not_active_document(store, layout):
    project, plan, locks = layout
    newer = replace(project, width=300, revision=4)
    pid = store.create_project(newer, {})
    plan_id = store.save(pid, project, plan, locks, source="solver")
    assert store.document(pid)[1:] == (newer, None, set())
    assert documents.read_plan_snapshot(store.data, plan_id, project.assets, include_project=False) == (
        None, plan, locks,
    )
    with pytest.raises(ValueError, match="过期"):
        store.select_plan(pid, plan_id)
    assert store.select_plan(pid, plan_id, allow_stale=True)[1:] == layout


def test_same_revision_uses_current_part_names_and_price(store, layout):
    project, plan, locks = layout
    pid = store.create_project(project, {}, plan=plan, locks=locks)
    first = store.project(pid)["active_plan_id"]
    renamed = replace(project, parts=[replace(project.parts[0], name="新名称")])
    store.save(pid, renamed, plan)
    assert store.select_plan(pid, first)[1:] == (renamed, plan, locks)
    store.edit_metadata(pid, {"unit_price_m2": 100})
    assert store.project(pid)["active_metrics"]["material_cost"] == round(210 * 297 / 1e6 * 100, 2)


def test_current_plan_prices_persist_and_legacy_rows_reprice(store, layout):
    project, plan, _ = layout
    pid = store.create_project(project, {"unit_price_m2": 100}, plan=plan)
    stale = store.project(pid)["active_plan_id"]
    project.sheets = 2
    project.revision = plan.revision = 4
    store.save(pid, project, plan)
    plan.placements[1].sheet = 2
    store.save(pid, project, plan)
    store.edit_metadata(pid, {"unit_price_m2": 200})
    rows = store.rows("SELECT metrics FROM plans WHERE project_id=? ORDER BY rowid", (pid,))
    assert [json.loads(r["metrics"])["material_cost"] for r in rows] == [6.24, 12.47, 24.95]
    with pytest.raises(RuntimeError, match="abort"), store.write():
        store.edit_metadata(pid, {"unit_price_m2": 50})
        raise RuntimeError("abort")
    assert store.project(pid)["unit_price_m2"] == 200
    assert store.rows("SELECT metrics FROM plans WHERE project_id=? ORDER BY rowid", (pid,)) == rows
    # Simulate an older database where only the project price was updated.
    store.db.execute("UPDATE projects SET unit_price_m2=0 WHERE id=?", (pid,))
    for row in store.plans(pid):
        assert row["metrics"]["material_cost"] == (6.24 if row["id"] == stale else 0)
        assert "current_unit_price_m2" not in row and "project_summary" not in row


def test_metadata_readback_mismatch_preserves_archive(tmp_path, layout):
    path = tmp_path / "existing.nest"
    save_project(path, *layout)
    original = path.read_bytes()
    with patch("nesting.storage.load_project_with_meta", return_value=(*layout, {"notes": "错误"})):
        with pytest.raises(ValueError, match="写入核对失败"):
            save_project(path, *layout, metadata={"notes": "原样保留"})
    assert path.read_bytes() == original and list(tmp_path.iterdir()) == [path]


def test_manual_version_migrates_existing_catalog(tmp_path):
    settings = Settings(data=tmp_path, examples_dir=tmp_path)
    with closing(sqlite3.connect(tmp_path / "hexing.sqlite3")) as db:
        db.executescript(SCHEMA)
        if "manual_version" in {row[1] for row in db.execute("PRAGMA table_info(projects)")}:
            db.execute("ALTER TABLE projects DROP COLUMN manual_version")
        db.execute("INSERT INTO projects(id,name,code,material,thickness_mm,unit_price_m2,notes,"
                   "source_kind,created_at,updated_at) VALUES('p','old','','',1,1,'','user','','')")
        db.commit()
    for _ in range(2):
        with closing(Store(settings)) as catalog:
            assert catalog.one("SELECT * FROM projects WHERE id='p'")["manual_version"] == 0
            assert "manual_version" not in catalog.project("p")


@pytest.mark.parametrize("fallback", [False, True])
def test_snapshot_lock_rollback(store, layout, monkeypatch, fallback):
    project, plan, locks = layout
    pid = store.create_project(project, {}, plan=plan, locks=locks)
    key = store.project(pid)["active_plan_id"]
    path = documents.plan_path(store.data, key)
    original = path.read_bytes()
    if fallback:
        monkeypatch.setattr(documents.os, "link", Mock(side_effect=OSError("no hard links")))
    with pytest.raises(RuntimeError, match="abort"), store.write():
        store.save(pid, project, plan, set(), plan_id=key, update_snapshot_locks=True)
        assert documents.read_plan_snapshot(store.data, key, project.assets)[2] == set()
        raise RuntimeError("abort")
    assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]
    assert store.document(pid)[1:] == documents.read_project_archive(store.data, pid) == layout


def test_free_angle_policy_can_switch_repeatedly(layout):
    project, _, _ = layout
    custom = [(0,), (0, 180), (0, 60, 120)]
    project.parts.append(Part("b", "自由", rectangle(20, 10)))
    project.parts.extend(Part(str(i), "受限", rectangle(20, 10), angles=angles)
                         for i, angles in enumerate(custom))
    for step, expected in ((45, True), (15, True), (30, True), (30, False)):
        previous = project.revision
        changed, _ = worker.prepare_submission(project, None, set(), use_locks=True,
                                               allow_hole_nesting=None, free_angle_step=step)
        assert changed is expected and project.revision == previous + int(expected)
        assert project.parts[0].angles == (0, 90, 180, 270)
        assert project.parts[1].angles == tuple(range(0, 360, step))
        assert [p.angles for p in project.parts[2:]] == custom


def test_cross_review_helpers_and_physical_lock_solve_guard(tmp_path, layout):
    project, plan, locks = layout
    assert documents.referenced_plan_assets(tmp_path, ["missing-snapshot"]) == set()
    metrics = {"material_cost": 12.34}
    views.reprice(metrics, {"width": 200, "height": 100}, 50)
    assert metrics["material_cost"] == 12.34
    metrics = {"sheets": 1, "material_cost": 12.34}
    views.reprice(metrics, {"width": 200}, 50)
    assert metrics["material_cost"] == 12.34
    with pytest.raises(ValueError, match="已锁定零件"):
        worker.prepare_submission(project, plan, locks, use_locks=False,
                                  allow_hole_nesting=None, free_angle_step=None)
    changed, fixed = worker.prepare_submission(project, plan, set(), use_locks=False,
                                               allow_hole_nesting=None, free_angle_step=None)
    assert not changed and fixed == []


@pytest.mark.parametrize("status,trial,total,stage,progress,elapsed", [
    ("queued", 0, 0, "等待求解", 0, 0),
    ("running", 0, 0, "正在排样", 0.05, 4.57),
    ("running", 1, 4, "正在优化：第 1/4 组候选方案", 0.25, 4.57),
    ("running", 4, 4, "正在优化：第 4/4 组候选方案", 0.99, 4.57),
    ("completed", 1, 4, "求解完成", 1, 2.12),
    ("failed", 2, 4, "求解失败", 0.5, 2.12),
    ("cancelled", 0, 0, "已取消", 0, 2.12),
])
def test_job_view(status, trial, total, stage, progress, elapsed):
    start = None if status == "queued" else "2026-12-24T10:00:00+00:00"
    finish = None if status in ("queued", "running") else "2026-12-24T10:00:02.123+00:00"
    row = dict(id="j", options='{"fixed_count":1}', status=status, trial=trial, total=total,
               started_at=start, finished_at=finish, progress=98)
    result = views.format_job_row(row, current_time="2026-12-24T10:00:04.567+00:00")
    assert result == dict(row, options={"fixed_count": 1}, job_id="j", stage=stage,
                          progress=progress, elapsed_s=elapsed)
    assert row["progress"] == 98


@pytest.mark.parametrize("active,current", [("p", 3), ("other", 3), (None, 4)])
def test_plan_view(active, current):
    row = dict(id="p", active_plan_id=active, revision=3, current_revision=current,
               metrics='{"sheets":1}')
    assert views.format_plan_row(row) == dict(id="p", plan_id="p", revision=3, metrics={"sheets": 1},
                                              is_active=active == "p", stale=current != 3, valid=current == 3)


@pytest.mark.parametrize("partial", [0, 1])
def test_export_view(partial):
    result = views.format_export_row(dict(id="e", partial=partial))
    assert result["export_id"] == "e"
    assert result["partial"] is bool(partial)
    assert result["download_url"] == "/api/v1/exports/e/download"


def test_compute_input_is_detached(tmp_path, layout):
    project, plan, _ = layout
    original = deepcopy(project)
    worker.prepare_compute_input(tmp_path, project, plan.placements[:1])
    data = json.loads((tmp_path / "input.json").read_text("utf-8"))
    assert data["fixed"] == [asdict(plan.placements[0])]
    part, = data["project"]["parts"]
    assert part["asset"] == "" and "assets" not in data["project"]
    assert part["angles"] == list(project.parts[0].angles)
    assert part["points"] == [list(point) for point in rectangle(10, 10)]
    assert project == original


def test_progress_sample(tmp_path):
    path = tmp_path / "progress.txt"
    assert worker.read_progress_sample(tmp_path, None) is None
    for malformed in (b"", b"1 2 3", b"1 2 x 4", b"1 2 3 4 5", b"\xff"):
        path.write_bytes(malformed)
        assert worker.read_progress_sample(tmp_path, None) is None
    path.write_text("2 4 1 3", encoding="ascii")
    sample = worker.read_progress_sample(tmp_path, None)
    assert sample == (["2", "4", "1", "3"], 2, 4, 1, 3, 33.3)
    assert worker.read_progress_sample(tmp_path, sample[0]) is None
    for text, percent in [("4 4 3 3", 99), ("0 0 0 0", 0)]:
        path.write_text(text, encoding="ascii")
        assert worker.read_progress_sample(tmp_path, sample[0])[-1] == percent


def test_compute_result_and_process_errors(tmp_path, layout):
    project, plan, _ = layout
    with pytest.raises(ValueError, match="异常退出，退出码 7"):
        worker.load_compute_result(tmp_path, 7, project)
    output = tmp_path / "output.json"
    output.write_text(dumps(dict(plan=asdict(plan))), encoding="utf-8")
    assert worker.load_compute_result(tmp_path, 0, project) == plan
    with pytest.raises(ValueError, match="求解失败，退出码 2"):
        worker.load_compute_result(tmp_path, 2, project)
    output.write_text(dumps(dict(error="计算中断")), encoding="utf-8")
    for code in (0, 1):
        with pytest.raises(ValueError, match="计算中断"):
            worker.load_compute_result(tmp_path, code, project)
    for bad in ("{not-json", dumps(dict(ok=True)), dumps(["not-a-dict"])):
        output.write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError, match="输出文件损坏或缺少方案数据"):
            worker.load_compute_result(tmp_path, 0, project)


@pytest.mark.parametrize("x,reason", [(210, "越界"), (6, "内部重叠"), (None, "缺少实例记录")])
def test_bad_worker_geometry_rejected(tmp_path, layout, x, reason):
    project, plan, _ = layout
    if x is None:
        plan.placements.pop()
    else:
        plan.placements[1].x = x
    (tmp_path / "output.json").write_text(dumps(dict(plan=asdict(plan))), encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        worker.load_compute_result(tmp_path, 0, project)


def test_windows_launcher_stops_descendants():
    assert runner._stop is worker.stop_process_tree
    proc = Mock(pid=123)
    proc.poll.return_value = None
    children = [Mock(), Mock()]
    with (patch.object(worker, "os") as platform,
          patch.object(worker.psutil, "Process") as process,
          patch.object(worker.psutil, "wait_procs") as wait):
        platform.name = "nt"
        process.return_value.children.return_value = children
        worker.stop_process_tree(proc)
    process.return_value.children.assert_called_once_with(recursive=True)
    proc.terminate.assert_called_once_with()
    for child in children:
        child.kill.assert_called_once_with()
    wait.assert_called_once_with(children, timeout=2)
    proc.wait.assert_called_once_with(timeout=2)


def test_posix_process_group_and_wait_timeout():
    proc = Mock(pid=123)
    proc.poll.return_value = None
    proc.wait.side_effect = [worker.subprocess.TimeoutExpired("compute", 2), 0]
    with (patch.object(worker, "os") as platform, patch.object(worker, "signal") as signals):
        platform.name = "posix"
        worker.stop_process_tree(proc)
    platform.killpg.assert_called_once_with(proc.pid, signals.SIGKILL)
    proc.kill.assert_called_once_with()
    assert proc.wait.call_count == 2


@pytest.mark.parametrize("frozen", [False, True])
def test_spawn_protocol(tmp_path, monkeypatch, frozen):
    monkeypatch.setattr(worker.sys, "frozen", frozen, raising=False)
    with patch.object(worker.subprocess, "Popen") as popen:
        assert worker.spawn_compute_process(tmp_path, root=tmp_path) is popen.return_value
    args, kwargs = popen.call_args
    entry = [] if frozen else [str(tmp_path / "main.py")]
    assert args[0] == [worker.sys.executable, *entry, "--compute", str(tmp_path)]
    assert kwargs["env"]["PYTHONUTF8"] == kwargs["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert kwargs["creationflags"] == getattr(worker.subprocess, "CREATE_NO_WINDOW", 0)
    assert kwargs["start_new_session"] == (worker.os.name != "nt")


def test_demo_archives_only_loads_curated_demos(tmp_path):
    examples = tmp_path / "examples"
    trials = tmp_path / "trials"
    examples.mkdir()
    trials.mkdir()
    project = Project(parts=[Part("a", "样例", rectangle(10, 10))])
    for target in (examples / "双L形相扣.nest", examples / "实图衍生-300件.nest", trials / "trial_01.nest"):
        save_project(target, project)
    settings = Settings(data=tmp_path / "data", examples_dir=examples, trials_dir=trials)
    found = [path.name for path, _ in documents.demo_archives(settings, existing=())]
    assert found == ["双L形相扣.nest"]
    assert list(documents.demo_archives(settings, existing=("双L形相扣.nest",))) == []
