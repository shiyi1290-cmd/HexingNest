"""Deterministic ordering and callback-driven tail-sheet optimization."""
from dataclasses import replace
from statistics import median

from shapely import Polygon

from .model import Part, Placement, Plan, Project
from .validation import validate


def outer_area(part: Part) -> float:
    ring = part.points
    return abs(sum(x * b - y * a for (x, y), (a, b) in
                   zip(ring, ring[1:] + ring[:1]))) / 2


def hull_area(part: Part) -> float:
    return float(Polygon(part.points).convex_hull.area)


def sort_instances(instances, mode: str, promoted_uids=None) -> list[tuple[Part, int]]:
    if mode not in ("outer_area", "net_area", "max_side", "bbox_area",
                    "short_side", "min_side", "aspect_weighted",
                    "concavity", "tail_first", "tail_large"):
        raise ValueError(f"Unknown ordering: {mode}")
    items = list(instances)
    promoted = set(promoted_uids or ())
    parts = {p.uid: p for p, _ in items}
    longest = {uid: max(p.width, p.height) for uid, p in parts.items()}
    median_long = 0
    if mode == "tail_large" and items:
        median_long = median(longest[p.uid] for p, _ in items)

    # Cache the entire geometric prefix (including hull and exterior areas).
    prefixes = {}
    for uid, p in parts.items():
        side = longest[uid]
        area = outer_area(p)
        if mode == "net_area":
            prefix = (-p.area, -side)
        elif mode == "max_side":
            prefix = (-side, -area)
        elif mode in ("short_side", "min_side"):
            prefix = (-min(p.width, p.height), -area)
        elif mode == "aspect_weighted":
            aspect = side / max(1e-6, min(p.width, p.height))
            prefix = (-area * aspect ** 0.38, -area)
        elif mode == "bbox_area":
            prefix = (-(p.width * p.height), -area)
        elif mode == "concavity":
            prefix = (-(hull_area(p) - area), -area)
        elif mode in ("tail_first", "tail_large"):
            first = uid in promoted and side >= median_long
            prefix = (0 if first else 1, -area, -side)
        else:
            prefix = (-area, -side)
        prefixes[uid] = prefix
    return sorted(items, key=lambda pair: (*prefixes[pair[0].uid], pair[0].uid, pair[1]))


def sort_parametric(instances, a: float, b: float, promoted_uids=None) -> list[tuple[Part, int]]:
    """Rank by side lengths and bounding-box fill, once per distinct part."""
    items = list(instances)
    promoted = set(promoted_uids or ())
    prefixes = {}
    for p, _ in items:
        if p.uid in prefixes:
            continue
        width, height = p.width, p.height
        short_side = max(1e-6, min(width, height))
        long_side = max(1e-6, max(width, height))
        area = max(1e-6, outer_area(p))
        priority = short_side ** (2 - a) * long_side ** a * (width * height / area) ** b
        prefixes[p.uid] = (0 if not promoted or p.uid in promoted else 1, -priority, -area)
    return sorted(items, key=lambda pair: (*prefixes[pair[0].uid], pair[0].uid, pair[1]))


_MERGE = (
    ("outer_area", 1100, 0.05, 128, 1),
    ("tail_first", 1100, 0.05, 128, 1),
    ("outer_area", 1100, 0.14, 96, 0),
    ("max_side", 1100, 0.05, 128, 1),
    ("concavity", 1100, 0.05, 128, 1),
)


def _key(pl: Placement):
    return pl.uid, pl.copy


def _additions(result, target, frozen, instances):
    """Return added keys only for a well-formed full sheet."""
    if not result or any(not isinstance(pl, Placement) or pl.sheet != target for pl in result):
        return set()
    records = {_key(pl): pl for pl in result}
    if len(records) != len(result) or any(records.get(_key(pl)) != pl for pl in frozen):
        return set()
    added = records.keys() - {_key(pl) for pl in frozen}
    return added if added <= {(p.uid, i) for p, i in instances} else set()


def backfill_plan(current, items, targets, backfill_fn, source=None):
    """Build a proposal only; the caller scores and validates it against its baseline."""
    remaining = sort_instances(items, "outer_area")
    sheets = {}
    for pl in current.placements:
        sheets.setdefault(pl.sheet, []).append(pl)
    for target in targets:
        frozen = sheets[target]
        result = backfill_fn([replace(pl) for pl in frozen], remaining.copy(), target, 0.08, 128)
        added = _additions(result, target, frozen, remaining)
        if added:
            sheets[target] = result
            remaining = [(p, i) for p, i in remaining if (p.uid, i) not in added]
            if not remaining:
                break
    pending = {(p.uid, i) for p, i in remaining}
    if source is not None:
        sheets[source] = [p for p in sheets[source] if _key(p) in pending]
    return Plan(current.revision, [p for i in sorted(sheets) for p in sheets[i]],
                [p for p in current.unplaced if _key(p) in pending])


def optimize_tail(project: Project, best_plan: Plan, fixed, pack_subset_fn, backfill_fn, *,
                  compact_sheet_fn=None, repack_all_fn=None, compact_earlier_fn=None,
                  exchange_tail_fn=None) -> Plan:
    if not best_plan.placements:
        return best_plan
    from .solver import score

    best = best_plan
    parts = project.by_id()
    locks = list(fixed or ())
    fixed_keys = {_key(pl) for pl in locks}

    expected = {(p.uid, i) for p in project.parts for i in range(1, p.qty + 1)}

    def _accept(current_plan, candidate_plan, *, allow_tie=False):
        try:
            new, old = score(project, candidate_plan), score(project, current_plan)
            if not (new < old or (allow_tie and new == old)):
                return False
            records = {_key(pl): pl for pl in candidate_plan.placements}
            missing = {_key(p) for p in candidate_plan.unplaced}
            return (len(missing) == len(candidate_plan.unplaced) <= len(current_plan.unplaced)
                    and not records.keys() & missing
                    and len(records) == len(candidate_plan.placements)
                    and (records.keys() | missing) == expected
                    and all(records.get(_key(pl)) == pl for pl in locks)
                    and validate(project, candidate_plan) == [])
        except Exception:
            # Malformed callback geometry can fail scoring or GEOS validation.
            return False

    def repack(current, sheets, target, attempts, promoted=None):
        subset = [pl for pl in current.placements if pl.sheet in sheets]
        frozen = [pl for pl in subset if _key(pl) in fixed_keys]
        movable = [(parts[pl.uid], pl.copy) for pl in subset if _key(pl) not in fixed_keys]
        if not movable:
            return current
        outside = [pl for pl in current.placements if pl.sheet not in sheets]
        for mode, *params in attempts:
            ordered = sort_instances(movable, mode, promoted)
            try:
                packed = pack_subset_fn(ordered, [replace(pl) for pl in frozen], target, *params)
            except Exception:
                packed = None
            if len(_additions(packed, target, frozen, movable)) != len(movable):
                continue
            candidate = Plan(project.revision, outside + packed, list(current.unplaced))
            if _accept(current, candidate):
                current = candidate
                if len(sheets) > 1:
                    break
        return current

    def backfill(current, items, targets, source=None, *, baseline=None):
        candidate = backfill_plan(current, items, targets, backfill_fn, source)
        baseline = current if baseline is None else baseline
        return candidate if _accept(baseline, candidate) else baseline

    used = sorted({p.sheet for p in best.placements})
    if best.unplaced:
        best = backfill(best, [(parts[p.uid], p.copy) for p in best.unplaced], used)
        if best.unplaced:
            return best

    areas = {uid: part.area for uid, part in parts.items()}

    def net(items):
        return sum(areas[p.uid] for p in items)

    usable = (project.width - 2 * project.margin) * (project.height - 2 * project.margin)
    last = used[-1]
    tail = [p for p in best.placements if p.sheet == last]
    if (len(used) >= 2 and net(tail) <= .48 * usable
            and not any(_key(p) in fixed_keys for p in tail)):
        best = backfill(best, [(parts[p.uid], p.copy) for p in tail], reversed(used[:-1]), last)
        tail = [p for p in best.placements if p.sheet == last]
        if tail and compact_earlier_fn:
            # A tied sheet may expose a useful pocket. Keep ties speculative
            # until backfilling yields a strict, validated improvement.
            trial = best
            for target in reversed(used[:-1][-2:]):
                original = [p for p in trial.placements if p.sheet == target]
                packed = compact_earlier_fn(target, [replace(p) for p in original],
                                            fixed_keys.copy())
                if (not packed or len(packed) != len(original)
                        or any(not isinstance(p, Placement) or p.sheet != target for p in packed)
                        or {_key(p) for p in packed} != {_key(p) for p in original}):
                    continue
                outside = [p for p in trial.placements if p.sheet != target]
                candidate = Plan(project.revision, outside + packed)
                if _accept(trial, candidate, allow_tie=True):
                    trial = candidate
            if trial is not best:
                if _accept(best, trial):
                    best = trial
                best = backfill(trial, [(parts[p.uid], p.copy) for p in tail],
                                reversed(used[:-1]), last, baseline=best)
                used = sorted({p.sheet for p in best.placements})
                tail = [p for p in best.placements if p.sheet == last]
        if tail and exchange_tail_fn is not None:
            try:
                candidate = exchange_tail_fn(best, fixed_keys.copy())
            except Exception:
                candidate = None
            if candidate is not None and _accept(best, candidate):
                best = candidate
                used = sorted({p.sheet for p in best.placements})
                last = used[-1]
                tail = [p for p in best.placements if p.sheet == last]
        if tail and len(used) >= 2:
            prev = used[-2]
            merge_limit = .93 if project.allow_hole_nesting else .90
            if net(p for p in best.placements if p.sheet in (prev, last)) <= merge_limit * usable:
                best = repack(best, (prev, last), prev, _MERGE, {p.uid for p in tail})
                tail = [p for p in best.placements if p.sheet == last]
        if (tail and repack_all_fn and len(used) >= 3 and net(tail) <= .20 * usable
                and net(best.placements) <= (len(used)-1) * .90 * usable):
            candidate = repack_all_fn(target_sheets=len(used)-1, promoted_uids={p.uid for p in tail})
            if (candidate and _accept(best, candidate)
                    and len({p.sheet for p in candidate.placements}) == len(used)-1):
                best = candidate

    if compact_sheet_fn:
        last = max(p.sheet for p in best.placements)
        tail = [replace(p) for p in best.placements if p.sheet == last]
        if len(tail) >= 12:
            packed = compact_sheet_fn(last, tail, fixed_keys)
            if packed:
                outside = [p for p in best.placements if p.sheet != last]
                candidate = Plan(project.revision, outside + packed)
                if _accept(best, candidate):
                    best = candidate
    return best
