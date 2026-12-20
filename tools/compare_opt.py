"""Compare dense solver performance against the frozen standard and mixed orders."""
from dataclasses import replace
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nesting.solver import solve
from nesting.storage import load_project
from nesting.validation import metrics, min_distance, validate
from tools.mixed_pool_bench import (
    OUT, TRIAL_SEEDS, _render_hole_closeup, _render_trial_sheets, _sheet_stats,
    count_hole_nested,
)

ORDERS = ("实图衍生-200件", "实图衍生-256件", "实图衍生-300件",
          "异形压力测试-200件", "异形压力测试-300件")


def _check(project, plan, name):
    errors = validate(project, plan)
    if errors or plan.unplaced or len(plan.placements) != project.count:
        raise ValueError(f"{name}: {errors}, unplaced={len(plan.unplaced)}")
    gaps = [min_distance(project, plan, s) for s in {p.sheet for p in plan.placements}]
    clearance = min((d for d in gaps if d is not None), default=None)
    if clearance is not None and clearance < project.gap - 1e-6:
        raise ValueError(f"{name}: clearance {clearance} < {project.gap}")
    return clearance


def _run(path, before, trial=None):
    project, _, _ = load_project(path)
    project = replace(project, allow_hole_nesting=True)
    times = []
    for _ in range(3 if trial is None else 1):
        start = perf_counter()
        plan = solve(project)
        times.append(perf_counter() - start)
        gap = _check(project, plan, path.stem)
        if times[0] >= 6.0:
            break

    stats = _sheet_stats(project, plan)
    row = metrics(project, plan)
    row.update(min_gap_mm=gap, count=project.count, types=len(project.parts),
               hole_nested=count_hole_nested(project, plan))
    if trial is None:
        clock = "median_seconds"
        row.update(median_seconds=median(times), all_seconds=times,
                   right_free_mm=min(s["right_free_mm"] for s in stats))
    else:
        clock = "solve_seconds"
        seed = TRIAL_SEEDS[trial - 1]
        if before["seed"] != seed:
            raise ValueError(f"Trial {trial}: baseline seed mismatch")
        row.update(trial=trial, seed=seed, solve_seconds=times[0], per_sheet=stats)
        if trial in (1, 3):
            if solve(project) != plan:
                raise ValueError(f"Trial {trial}: non-deterministic plan")
            row["deterministic"] = True
            _render_trial_sheets(project, plan, trial, seed)
            if trial == 1:
                _render_hole_closeup(project, plan, OUT / "hole_nesting_closeup.png")

    row["before"] = {k: before[k] for k in (clock, "sheets", "density", "usage", "waste")}
    row["speedup"] = before[clock] / row[clock]
    for field in ("sheets", "density", "usage", "waste"):
        row[field + "_delta"] = row[field] - before[field]
    return row


def _table(title, rows, clock):
    print(f"\n{title}（优化前 -> 优化后）")
    print("订单                  耗时(s)          加速比    板数      密度              利用率            套孔件   废料(mm²)")
    for name, r in rows.items():
        b = r["before"]
        width = sum(2 if ord(c) > 127 else 1 for c in name)
        print(name + " " * max(1, 21 - width),
              f"{b[clock]:6.3f}->{r[clock]:6.3f}  {r['speedup']:5.2f}x   "
              f"{b['sheets']:2}->{r['sheets']:<2}  "
              f"{b['density']:.2%}->{r['density']:.2%}   "
              f"{b['usage']:.2%}->{r['usage']:.2%}   "
              f"{r['hole_nested']:5d}   "
              f"{b['waste']:.2f}->{r['waste']:.2f}")


def _free_angle_showcase():
    rows = {}
    angles = tuple(range(0, 360, 15))
    print("\n自由角度（15° 步进，24 个方向）")
    print("订单                  耗时(s)  板数    密度    利用率  套孔件  非直角件  最小净距(mm)")
    for path in (ROOT / "examples" / "实图衍生-300件.nest", OUT / "trial_01.nest"):
        project, _, _ = load_project(path)
        parts = [replace(p, angles=angles) if (not p.asset and set(p.angles) == {0, 90, 180, 270}) else p
                 for p in project.parts]
        project = replace(project, parts=parts, allow_hole_nesting=True)
        start = perf_counter()
        plan = solve(project)
        elapsed = perf_counter() - start
        gap = _check(project, plan, path.stem)
        m = metrics(project, plan)
        row = {key: m[key] for key in ("sheets", "density", "usage", "waste")}
        row.update(hole_nested=count_hole_nested(project, plan),
                   non_90_count=sum(p.angle % 90 != 0 for p in plan.placements),
                   min_gap_mm=gap, solve_seconds=elapsed)
        if path.stem == "实图衍生-300件":
            if solve(project) != plan:
                raise ValueError(f"{path.stem}: non-deterministic free-angle plan")
            row["deterministic"] = True
        rows[path.stem] = row
        width = sum(2 if ord(c) > 127 else 1 for c in path.stem)
        clearance = "—" if gap is None else f"{gap:.4f}"
        print(path.stem + " " * (21 - width),
              f"{elapsed:7.3f}  {m['sheets']:3d}  {m['density']:7.2%}  {m['usage']:7.2%}"
              f"  {row['hole_nested']:5d}  {row['non_90_count']:7d}  {clearance:>10}")
    return rows


def main():
    standard = json.loads((OUT / "baseline_real.json").read_text(encoding="utf-8-sig"))
    mixed = json.loads((OUT / "results_before.json").read_text(encoding="utf-8-sig"))
    baseline = {r["trial"]: dict(r, sheets=r["sheets_used"], waste=r["waste_mm2"])
                for r in mixed["trials"]}
    orders = {name: _run(ROOT / "examples" / f"{name}.nest", standard[name])
              for name in ORDERS}
    _table("标准订单（首轮不足 6 秒取三次中位数，否则单次）", orders, "median_seconds")
    trials = {f"Trial {i:02d}": _run(OUT / f"trial_{i:02d}.nest", baseline[i], i)
              for i in range(1, 6)}
    _table("混合订单（单次）", trials, "solve_seconds")
    report = {"standard": orders, "trials": list(trials.values()),
              "free_angle_showcase": _free_angle_showcase()}
    output = OUT / "opt_after.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
                      + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
