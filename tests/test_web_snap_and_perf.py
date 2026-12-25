"""Manual move correctness and reproducible TestClient timings (pytest -s)."""

from dataclasses import replace
from math import hypot
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from hexing_web import documents, geometry_api, snap
from hexing_web.app import create_app
from hexing_web.geometry_api import layout, transform_placement, transform_placement_with_meta
from hexing_web.settings import Settings
from nesting.model import Part, Placement, Plan, Project, rectangle
from nesting.storage import load_project, save_project
from nesting.validation import metrics, min_distance, validate

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
DENSE = EXAMPLES / "实图衍生-300件.nest"
OFFSETS = [(1.5, -1.2), (4.0, 3.5), (-6.0, 5.0), (12.0, -8.0)]


@pytest.fixture(scope="module")
def dense():
    return load_project(DENSE)


@pytest.fixture
def client(tmp_path):
    settings = Settings(data=tmp_path, examples_dir=tmp_path / "empty", trials_dir=tmp_path / "empty")
    with TestClient(create_app(settings)) as tc:
        yield tc


def roomy():
    project = Project(parts=[Part("a", "A", rectangle(20, 10))])
    return project, Plan(0, [Placement("a", 1, 1, 30, 30, 0)])


@pytest.mark.parametrize("index", [20, 80, 100])
@pytest.mark.parametrize("dx,dy", OFFSETS)
def test_dense_snap_back_into_vacancy(dense, index, dx, dy):
    project, plan, locks = dense
    old = plan.placements[index]
    # Drag from the unused right side, not from the known solution. The
    # algorithm must find the vacancy without the original pose as a seed.
    items = plan.placements.copy()
    items[index] = replace(old, x=2200, y=100)
    start = replace(plan, placements=items)
    candidate, updated, meta = transform_placement_with_meta(
        project, start, locks, uid=old.uid, copy=old.copy, x=old.x + dx, y=old.y + dy, snap=True)
    moved = candidate.placements[index]
    assert meta["snapped"] and updated == locks
    assert hypot(moved.x - old.x, moved.y - old.y) <= 0.1
    assert meta["snapped_shift_mm"] == round(hypot(moved.x - old.x - dx, moved.y - old.y - dy), 2)
    assert validate(project, candidate) == []


def test_fft_finds_a_new_position_from_flat_overlap():
    # A 10 mm part completely inside a 30 mm obstacle: every first step
    # has identical intersection area. The previous position is out of range.
    project = Project(parts=[Part("a", "A", rectangle(10, 10)), Part("b", "B", rectangle(30, 30))])
    plan = Plan(0, [Placement("a", 1, 1, 120, 120, 0), Placement("b", 1, 1, 30, 30, 0)])
    with patch.object(snap, "_valleys", wraps=snap._valleys) as search:
        candidate, _, meta = transform_placement_with_meta(
            project, plan, set(), uid="a", copy=1, x=40, y=40, snap=True)
    search.assert_called_once()
    assert meta == {"snapped": True, "snapped_shift_mm": 22.0}
    assert validate(project, candidate) == []


def test_hole_nesting_and_zero_gap():
    frame = Part("b", "B", rectangle(50, 50), holes=[[(5, 5), (45, 5), (45, 45), (5, 45)]])
    project = Project(parts=[Part("a", "A", rectangle(10, 10)), frame], gap=0)
    plan = Plan(0, [Placement("a", 1, 1, 100, 100, 0), Placement("b", 1, 1, 30, 30, 0)])
    moved, _ = transform_placement(project, plan, set(), uid="a", copy=1, x=34, y=50, snap=True)
    assert moved.placements[0].x == 35
    assert validate(project, moved) == []
    assert layout(project, moved, set(), 0)[0]["hole_nested"] == 1


def test_move_contract_and_locks(client):
    project, plan = roomy()
    project.sheets = 2
    store = client.app.state.store
    pid = store.create_project(project, {}, plan=plan)
    url = f"/api/v1/projects/{pid}/placements/transform"

    def post(**kwargs):
        return client.post(url, json=dict(uid="a", copy=1, **kwargs))

    original = store.project(pid)["active_plan_id"]
    for body in (dict(x=4), dict(x=-10, y=-10, snap=True), dict(x=4, snap=True, snap_radius=0.5),
                 dict(snap_radius=0), dict(snap_radius=201)):
        assert post(**body).status_code == 422
    assert store.project(pid)["active_plan_id"] == original
    plain = post(x=80, y=50, snap=True).json()
    assert not plain["snapped"] and plain["snapped_shift_mm"] == 0 and plain["locks"] == []
    assert (plain["placements"][0]["x"], plain["placements"][0]["y"]) == (80, 50)
    edge = post(x=4.5, snap=True, lock_after=True).json()
    assert edge["snapped"] and edge["snapped_shift_mm"] == 0.5
    assert edge["placements"][0]["x"] == 5 and edge["placements"][0]["locked"]
    locked = store.document(pid)
    for body in (dict(dx=1), dict(x=30, y=40), dict(angle=90), dict(sheet=2),
                 dict(x=4.5, snap=True), dict(dx=1, lock_after=False), dict(lock_after=False)):
        response = post(**body)
        assert response.status_code == 422
        assert response.json()["detail"] == "该零件已锁定，请先解锁后再调整位置或角度。"
        assert store.document(pid) == locked
    unlock = client.post(f"/api/v1/projects/{pid}/locks", json=dict(action="unlock", uid="a", copy=1))
    assert unlock.json()["locks"] == []
    moved = post(dx=1).json()
    assert moved["placements"][0]["x"] == 6 and moved["locks"] == []


@pytest.mark.parametrize("path", [EXAMPLES / "双L形相扣.nest", DENSE])
def test_layout_matches_independent_metrics(path):
    project, plan, locks = load_project(path)
    summary, sheets, _ = layout(project, plan, locks, 0)
    expected = metrics(project, plan)
    assert {k: summary[k] for k in expected} == expected
    for row in sheets:
        sheet = row["sheet"]
        expected = metrics(project, plan, sheet)
        for field in ("density", "usage", "waste"):
            assert row[field] == expected[field]
        assert row["min_gap_mm"] == min_distance(project, plan, sheet)
    assert summary["min_gap_mm"] == min(row["min_gap_mm"] for row in sheets)


def test_cache_isolation_external_change_and_rollback(client):
    store = client.app.state.store
    project, plan = roomy()
    pid = store.create_project(project, {}, plan=plan)
    path = documents.project_path(store.data, pid)
    original = path.read_bytes()
    row, cached, active, locks = store.document(pid)
    cached.parts[0].points.clear()
    active.placements[0].x = 55
    locks.add(("a", 1))
    assert store.document(pid)[1:] == (project, plan, set())
    changed, locks = transform_placement(project, plan, set(), uid="a", copy=1, x=45, lock_after=True)
    with pytest.raises(RuntimeError, match="abort"), store.write():
        store.save(pid, project, changed, locks, verified=True)
        assert store.document(pid)[1:] == (project, changed, locks)
        raise RuntimeError("abort")
    assert path.read_bytes() == original
    assert store.document(pid) == (row, project, plan, set())
    save_project(path, replace(project, width=222), plan)
    assert store.document(pid)[1].width == 222
    store.delete_project(pid)
    assert pid not in store._documents


def test_verified_archive_still_requires_equal_readback(tmp_path):
    project, plan = roomy()
    path = tmp_path / "test.nest"
    save_project(path, project, plan)
    old = path.read_bytes()
    changed, locks = transform_placement(project, plan, set(), uid="a", copy=1, dx=10)
    with patch("nesting.storage.load_project", return_value=(project, plan, set())) as read:
        with pytest.raises(ValueError, match="写入核对失败"):
            save_project(path, project, changed, locks, verified=True)
        assert read.call_args.kwargs == {"verify": False}
    assert path.read_bytes() == old and list(tmp_path.iterdir()) == [path]


def test_dense_transform_http_and_cache(client, dense):
    project, plan, locks = dense
    store = client.app.state.store
    pid = store.create_project(project, {}, plan=plan, locks=locks, copy_from=DENSE)
    base = f"/api/v1/projects/{pid}"
    assert client.get(base + "/canvas").status_code == 200
    old = plan.placements[100]
    with client.websocket_connect("/api/v1/ws") as ws:
        assert ws.receive_json()["kind"] == "hello"
        with (patch.object(geometry_api, "validate", wraps=validate) as full,
              patch("nesting.storage.check", side_effect=AssertionError("redundant archive validation")),
              patch.object(documents, "read_project_archive", side_effect=AssertionError("cache miss"))):
            for dx, dy in OFFSETS:
                body = dict(uid=old.uid, copy=old.copy, x=old.x + dx, y=old.y + dy, snap=True)
                t = perf_counter()
                response = client.post(base + "/placements/transform", json=body)
                elapsed = perf_counter() - t
                assert response.status_code == 200, response.text[:200]
                data = response.json()
                print(f"300 POST offset=({dx},{dy}) {elapsed:.4f}s shift={data['snapped_shift_mm']}mm")
                assert data["valid"] and data["snapped"] and data["locks"] == []
                assert ws.receive_json() == dict(kind="project_updated", project_id=pid, plan_id=data["plan_id"])
                expected_canvas = {k: v for k, v in data.items() if k not in ("snapped", "snapped_shift_mm")}
                assert client.get(base + "/canvas").json() == expected_canvas
                assert full.call_count == 1
                full.reset_mock()
    assert load_project(documents.project_path(store.data, pid)) == store.document(pid)[1:]
