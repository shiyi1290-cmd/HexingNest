"""Contact search for mixed-size batches.

A bit represents a possible upper-left anchor, not a part. The translation
mask is a discrete configuration space: a run of k sampled points in a column
conflicts where the OR of the k shifted stock masks is set. All shapes use
their real contour and the final decision uses unsimplified GEOS geometry in
integer centi-mm. The coarse map can miss feasible pockets, never waive gaps.
"""
import os
from collections import OrderedDict, defaultdict, deque
from copy import copy
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from math import atan2, ceil, degrees, hypot
from multiprocessing import current_process

from shapely import Polygon, box, transform

from . import lp_compaction
from .bitmap_board import PROFILE_HOLED, PROFILE_SOLID, FastBoard, build_mask as _mask
from .compaction import free_angle_polish, refine_sheet_branch, shake_sheet, strip_shrink_lns
from .exchange_opt import relocate_spillover_chains, single_sheet_exchange_compress
from .hole_packer import expand_prematched, find_in_holes, prematch_holes
from .model import Missing, Plan
from .pocket_opt import extract_free_pockets, extract_open_bays, pocket_bitmap, try_place_in_pockets
from .solver import check_locks, grid, poses, score
from .tail_opt import backfill_plan, optimize_tail, sort_instances, sort_parametric
from .validation import validate


_FORCE_SERIAL = False
_DEFAULT = (0, 1, 2)
_WORKER_CACHE = OrderedDict()


def _worker_geometry(project):
    """Lazy process-local LRU. Snapshot even list-valued input coordinates."""
    shapes = tuple((p.uid, tuple(map(tuple, p.points)),
                    tuple(tuple(map(tuple, ring)) for ring in p.holes),
                    tuple(p.angles), p.asset) for p in project.parts)
    key = (project.width, project.height, project.margin, project.gap,
           project.allow_hole_nesting, shapes)
    cached = _WORKER_CACHE.get(key)
    if cached is None:
        cached = _WORKER_CACHE[key] = ({}, {}, {})
        if len(_WORKER_CACHE) > 2:
            _WORKER_CACHE.popitem(last=False)
    else:
        _WORKER_CACHE.move_to_end(key)
    return cached


class _Board(FastBoard):
    """Translate all rings in one GEOS operation instead of rebuilding every hole."""

    def _poly(self, mask, x, y):
        if not self.allow_holes or not mask.hole_xys:
            return super()._poly(mask, x, y)
        if not hasattr(mask, "_template"):
            mask._template = Polygon(mask.xy, list(mask.hole_xys))
        return transform(mask._template, lambda coords: coords + (x, y))

    def legal(self, mask, x, y, neighbors):
        if len(neighbors) > 32:
            neighbors = self.local(mask, x, y, 0)
        if not mask.hole_xys or not self.allow_holes:
            return super().legal(mask, x, y, neighbors)
        # A solid shell that clears the obstacles proves clearance immediately.
        # A conflict can disappear only if an obstacle fits inside an opening.
        if not hasattr(mask, "_shell"):
            mask._shell = replace(mask, hole_xys=())
        if super().legal(mask._shell, x, y, neighbors):
            return True
        if any(x <= l and y <= t and r <= x + mask.w and b <= y + mask.h
               for l, t, r, b, _ in neighbors):
            return super().legal(mask, x, y, neighbors)
        return False

    def _track_holes(self, parent, mask, x, y, geom):
        # Tiny drill holes cannot receive even the smallest part. Retain them
        # in the exact polygon and raster, but skip their erosion / indexing.
        minimum = getattr(self, "min_opening", 0)
        if minimum and mask.hole_xys:
            if not hasattr(mask, "_openings"):
                rings = tuple(r for r in mask.hole_xys
                              if min(r.max(axis=0) - r.min(axis=0)) >= minimum)
                mask._openings = replace(mask, hole_xys=rings)
            mask = mask._openings
        if mask.hole_xys or self.open_holes:
            super()._track_holes(parent, mask, x, y, geom)

    def anchors(self, mask, max_cols=None, use_hruns=True):
        # A few large rectangles usually rule out the entire packed prefix.
        # Shift that prefix away before applying the many small contour runs.
        runs = mask.hruns
        if not use_hruns or len(runs) < 10 or not self.pixels:
            return super().anchors(mask, max_cols, use_hruns)
        cols = (self.w - mask.w) // self.step + 1
        if max_cols is not None:
            cols = min(cols, max_cols)
        rows = (self.h - mask.h) // self.step + 1
        if cols <= 0 or rows <= 0:
            return 0
        stride = self.stride
        allowed = ((self.repeated << rows) - self.repeated) & ((1 << (cols * stride)) - 1)
        # Dilations shift only towards lower bits, so the empty suffix
        # cannot conflict. Carry it through without scanning it per run.
        suffix = 0
        occupied = self.pixels.bit_length()
        if occupied < allowed.bit_length():
            suffix = (allowed >> occupied) << occupied
            allowed ^= suffix
        offset = 0
        for i, (x, y, length, span) in enumerate(runs):
            bits = self.conflicts_vh(length, span) >> (offset + x * stride + y)
            allowed -= allowed & bits
            if not allowed:
                return suffix
            if i == 3 or i == 12:
                skip = (allowed & -allowed).bit_length() - 1
                offset += skip
                allowed >>= skip
        return suffix | (allowed << offset)

    def clone(self):
        board = super().clone()
        # FastBoard.clone allocates a base-class instance, even for subclasses.
        board.__class__ = type(self)
        return board


def _cardinal_choices(choices):
    cardinal = [o for o in choices if o.angle % 90 == 0]
    if cardinal:
        return cardinal
    if len(choices) <= 8:
        return choices
    ordered = sorted(choices, key=lambda o: o.angle)
    return [ordered[i * len(ordered) // 8] for i in range(8)]


def _global_choices(part, choices):
    if len(choices) <= 8:
        return choices
    ordered = sorted(choices, key=lambda o: o.angle)
    chosen = {o.angle for o in ordered if o.angle % 90 == 0}
    edges = [(x-a, y-b) for (a,b), (x,y) in zip(part.points, part.points[1:] + part.points[:1])]
    perim = sum(hypot(*edge) for edge in edges)
    diagonal = [(dx, dy) for dx, dy in edges if abs(dx) > 1e-6 and abs(dy) > 1e-6]
    if perim and sum(hypot(*edge) for edge in diagonal) / perim < .25:
        return _cardinal_choices(choices)
    if diagonal:
        dx, dy = max(diagonal, key=lambda edge: hypot(*edge))
        for axis in (0, 90, 180, 270):
            target = axis - degrees(atan2(dy, dx))
            nearest = min(ordered, key=lambda o: abs((o.angle-target+180) % 360 - 180))
            chosen.add(nearest.angle)
    return [o for o in choices if o.angle in chosen] or choices[:8]


def _key(pl):
    return pl.uid, pl.copy


def _hole(board, part, options):
    if board.allow_holes and board.open_holes:
        return find_in_holes(board, part, options, max_holes=128)
    return None


@dataclass(frozen=True)
class _Profile:
    order: str | tuple[float, float]
    method: str | int = "scored"
    halo: float = 0.
    pad: float = .05
    skips: int = 128
    holes_first: bool = True
    prematch: bool = False
    scale: int = 1100
    fill_sheet: bool = False

    def ordered(self, items, promoted=None):
        if isinstance(self.order, tuple):
            return sort_parametric(items, *self.order, promoted)
        return sort_instances(items, self.order, promoted)


def _classic(strategy, holed):
    return {
        0: _Profile("outer_area", 1),
        1: _Profile("net_area", 1),
        2: (_Profile("outer_area", 0, pad=.20, skips=96) if holed else
            _Profile("net_area", 0, skips=96, holes_first=False)),
        3: _Profile("net_area", 2, pad=.32, skips=96),
        4: _Profile("outer_area", 4),
        5: _Profile("outer_area", 5),
        6: _Profile("net_area", 0, pad=.28, holes_first=False),
        7: _Profile("outer_area", 0),
    }[strategy]


class _Search:
    """One task's locks, angle overrides and boards over shared geometry."""

    def __init__(self, project, fixed=()):
        self.project = project
        self.parts = project.by_id()
        self.fixed = sorted(fixed, key=lambda p: (p.sheet, p.uid, p.copy))
        self.margin = grid(project.margin)
        self.width = grid(project.width) - 2 * self.margin
        self.height = grid(project.height) - 2 * self.margin
        self.holed = project.allow_hole_nesting and any(p.holes for p in project.parts)
        self.weights = PROFILE_HOLED if self.holed else PROFILE_SOLID
        self.step = self.resolution(1100)
        self.min_opening = 0
        all_cardinal = all(a % 90 == 0 for p in project.parts for a in p.angles)
        if self.holed and all_cardinal and project.parts:
            smallest = min(min(p.width, p.height) for p in project.parts)
            self.min_opening = grid(smallest) + 2 * grid(project.gap)
        self.min_part_dim = 300
        self.min_hole_area = 12000.0
        if self.holed and project.parts:
            if not all_cardinal:
                # Non-cardinal poses can be much thinner than the axis-aligned box.
                self.min_part_dim = 1
            else:
                smallest = min(min(p.width, p.height) for p in project.parts)
                if grid(smallest) < 300:
                    self.min_part_dim = max(1, grid(smallest))
            smallest_area = min(p.area for p in project.parts) * 10000.0
            if smallest_area * 0.85 < 12000.0:
                self.min_hole_area = max(1.0, smallest_area * 0.85)
        self.choices, self.masks, self.options_cache = _worker_geometry(project)
        self._local_masks = {}
        self.extra = defaultdict(set)
        for pl in fixed:
            self.extra[pl.uid].add(pl.angle)

    def resolution(self, scale):
        return max(1, ceil(max(self.width, self.height) / scale))

    def orientations(self, uid):
        if uid not in self.choices:
            self.choices[uid] = tuple(o for o in poses(self.parts[uid])
                                      if o.w <= self.width and o.h <= self.height)
        return self.choices[uid]

    def instances(self, pinned):
        items, oversize = [], []
        for part in self.project.parts:
            fits = self.orientations(part.uid)
            for n in range(1, part.qty + 1):
                if (part.uid, n) not in pinned:
                    if fits:
                        items.append((part, n))
                    else:
                        oversize.append(Missing(part.uid, n, "单件尺寸超限"))
        return items, oversize

    def mask(self, step, uid, angle):
        key = step, uid, angle
        if key in self._local_masks:
            return self._local_masks[key]
        if key not in self.masks:
            # Freezing one pose need not enumerate every allowed free angle.
            pose = next((o for o in self.choices.get(uid, ()) if o.angle == angle), None)
            if pose is None:  # Also handles locked angles culled by symmetry.
                pose, = poses(replace(self.parts[uid], angles=(angle,)))
            self.masks[key] = _mask(uid, pose, step, allow_holes=self.project.allow_hole_nesting)
        # Share the contour arrays and runs, not mutable stamp/hole memoization.
        self._local_masks[key] = replace(self.masks[key])
        return self._local_masks[key]

    def options(self, part, step, *, full=False):
        key = step, part.uid, full
        if key not in self.options_cache:
            opts = self.orientations(part.uid)
            base = _global_choices(part, opts) if full else _cardinal_choices(opts)
            angles = [o.angle for o in base]
            if full:
                extra = sorted(o.angle for o in opts if o.angle not in angles)
                n = min(12 - len(base), len(extra))
                angles.extend(extra[i * len(extra) // n] for i in range(n))
                angles.extend(a for a in (15, 30, 45) if a in extra and a not in angles)
            self.options_cache[key] = tuple(angles)
        return [self.mask(step, part.uid, a) for a in self.options_cache[key]]

    def bulk(self, part, step, *, full=False):
        opts = self.options(part, step, full=full)
        if part.uid not in self.extra:
            return opts
        extra = self.extra[part.uid] - {o.angle for o in opts}
        return opts + [self.mask(step, part.uid, a) for a in sorted(extra)]

    def board(self, index, step=None, pad=.05, *, profile=None):
        scored = profile and profile.method == "scored"
        board = _Board(self.width, self.height, grid(self.project.gap), step or self.step,
                      self.margin, index, pad_factor=profile.pad if profile else pad,
                      allow_holes=self.project.allow_hole_nesting,
                      halo_radius=self.weights["radius"] if scored else 0,
                      footprint_halo_mm=profile.halo if profile else 0.)
        board.min_opening = self.min_opening
        board._min_part_dim = self.min_part_dim
        board._min_hole_area = self.min_hole_area
        return board

    def freeze(self, board, pl, *, check=False):
        mask = self.mask(board.step, pl.uid, pl.angle)
        x = grid(pl.x) - self.margin
        y = self.height + self.margin - grid(pl.y) - mask.h
        if check and not (0 <= x <= board.w - mask.w and 0 <= y <= board.h - mask.h
                          and board.legal(mask, x, y, board.local(mask, x, y, 0))):
            return False
        board.commit(self.parts[pl.uid], pl.copy, mask, x, y)
        board.entries[-1] = pl
        return True

    def classic(self, profile, order, oversize, limit=None):
        boards = {}
        for pl in self.fixed:
            if pl.sheet not in boards:
                boards[pl.sheet] = self.board(pl.sheet, profile=profile)
            self.freeze(boards[pl.sheet], pl)
        missing = list(oversize)
        for part, copy in order:
            opts = self.options(part, self.step)
            hit = None
            indices = sorted(boards)
            if self.holed and profile.holes_first:
                for i in indices:
                    board = boards[i]
                    hit = _hole(board, part, opts)
                    if hit:
                        break
            if not hit:
                for i in indices:
                    board = boards[i]
                    hit = board.find(opts, profile.method, post_refine=False,
                                     max_skips=profile.skips, wedge_refine=True)
                    if not hit and not profile.holes_first:
                        hit = _hole(board, part, opts)
                    if hit:
                        break
            if not hit and len(boards) < (limit or self.project.sheets):
                i = next(i for i in range(1, self.project.sheets + 1) if i not in boards)
                board = boards[i] = self.board(i, profile=profile)
                hit = board.find(opts, profile.method, post_refine=False,
                                 max_skips=profile.skips, wedge_refine=True)
            if hit:
                board.commit(part, copy, *hit)
            elif limit:
                return None
            else:
                missing.append(Missing(part.uid, copy, "本次轮廓搜索未找到可用位置"))
        return Plan(self.project.revision, [p for i in sorted(boards) for p in boards[i].entries],
                    missing)

    @staticmethod
    def footprint(board, opts, profile):
        if not profile.fill_sheet:
            return board.find_halo_footprint(opts, max_skips=64)
        # A sheet that is going to be filled has no marginal cost for width.
        # Give all anchors the same frontier during ranking only.
        edge = board.x_end
        try:
            board.x_end = board.w
            return board.find_halo_footprint(opts, max_skips=64, top_k=4)
        finally:
            board.x_end = edge

    def fill(self, sheet, profile, order, assemblies, *, final=False):
        """One FIFO per type makes a lookahead slot a distinct uid, not a copy."""
        step = self.resolution(profile.scale)
        board = self.board(sheet, step, profile=profile)
        for pl in self.fixed:
            if pl.sheet == sheet:
                self.freeze(board, pl)
        queues = defaultdict(deque)
        for part, copy in order:
            queues[part.uid].append(copy)
        pending = deque(queues)
        active, left = [], []
        window = 5 if profile.halo else 1
        hits = {}
        areas = {uid: part.area for uid, part in self.parts.items()} if profile.halo else {}

        def release(uid, n):
            if uid not in queues or not queues[uid]:
                pending.append(uid)
            queues[uid].append(n)

        while pending or active:
            while pending and len(active) < window:
                active.append(pending.popleft())
            hit = None
            if board.open_holes:
                for uid in active:
                    part = self.parts[uid]
                    hit = _hole(board, part, self.options(part, step))
                    if hit:
                        break
            if not hit:
                best = None
                # Compare incremental footprint per unit of useful material.
                # Raw pixel cost alone indefinitely defers wide parts.
                for rank, name in enumerate(active):
                    opts = self.options(self.parts[name], step)
                    if profile.halo:
                        if name in hits and hits[name] is None:
                            continue
                        candidate = hits.get(name)
                        if candidate:
                            shape, x, y = candidate
                            if not board.legal(shape, x, y, board.local(shape, x, y, 0)):
                                candidate = None
                        if not candidate:
                            candidate = self.footprint(board, opts, profile)
                            hits[name] = candidate
                        if not candidate:
                            continue
                        mask, x, y = candidate
                        new = (board._footprint(mask, x, y) & ~board._fp_pixels).bit_count()
                        key = new / areas[name], x, y, rank
                        if best is None or key < best:
                            best, uid, hit = key, name, candidate
                    else:
                        uid, hit = name, board.find_scored(opts, self.weights)
            if not hit:
                # Release reserved guests on the last sheet even if their parent
                # failed. Earlier sheets defer the complete group to the next one.
                for uid in active:
                    while queues[uid]:
                        copy = queues[uid].popleft()
                        left.append((uid, copy))
                        if final:
                            for child, n, *_ in assemblies.get((uid, copy), ()):
                                release(child, n)
                active.clear()
                continue
            hits.pop(uid, None)
            copy = queues[uid].popleft()
            if not queues[uid]:
                active.remove(uid)
            board.commit(self.parts[uid], copy, *hit)
            if (uid, copy) in assemblies:
                parent = board.entries[-1]
                if parent.angle % 90 == 0:
                    for child in expand_prematched(self.project, [parent], assemblies)[1:]:
                        if not self.freeze(board, child, check=True):
                            release(child.uid, child.copy)
                else:
                    for child, n, *_ in assemblies[(uid, copy)]:
                        release(child, n)
        return board.entries, board.x_end, left


def _eval_candidate_worker(project, fixed, profile, order, oversize, assemblies, sheet=None):
    search = _Search(project, fixed)
    items = [(search.parts[uid], n) for uid, n in order]
    if isinstance(profile.method, int):
        return search.classic(profile, items, oversize)
    if sheet is not None:
        return search.fill(sheet, profile, items, assemblies, final=sheet == project.sheets)
    placed = []
    for i in range(1, project.sheets + 1):
        entries, _, left = search.fill(i, profile, items, assemblies, final=i == project.sheets)
        placed.extend(entries)
        if not left:
            placed.extend(pl for pl in search.fixed if pl.sheet > i)
            break
        items = [(search.parts[uid], n) for uid, n in left]
    missing = list(oversize) + [Missing(uid, n, "本次轮廓搜索未找到可用位置") for uid, n in left]
    return Plan(project.revision, placed, missing)


_SHEET_PROFILES = (
    _Profile((.60, -1.10), "footprint", 30, fill_sheet=True),
    _Profile((.65, -1.40), "footprint", 40, scale=810, fill_sheet=True),
    _Profile((.50, -1.25), "footprint", 28, scale=950, fill_sheet=True),
    _Profile((.20, -.80), "footprint", 14, scale=810, fill_sheet=True),
)


def _candidates(search, items, strategies):
    match = strategies == _DEFAULT and search.holed
    profiles = []
    if strategies == _DEFAULT and search.project.count >= 240:
        if search.project.sheets > 1:
            profiles = [_Profile((.22, -.80), "footprint", 14, scale=950),
                        _Profile((.25, -.90), scale=800) if search.holed else _Profile((.90, -.65))]
        elif search.holed:
            profiles = [_Profile("outer_area", "footprint", 18, scale=950), _classic(4, True)]
        else:
            profiles = [_Profile((.90, -.65)), _classic(0, False)]
        strategies = ()
    elif strategies == _DEFAULT and search.project.count >= 40:
        if search.project.sheets > 1:
            profiles.append(_Profile((.22, -.80), "footprint", 14, scale=950))
        else:
            profiles.extend((_Profile("short_side", "footprint", 24, scale=810),
                             _Profile("outer_area", "footprint", 18, scale=950)))
        for mode in ("outer_area", "net_area", "max_side", "short_side", "aspect_weighted",
                     "concavity", (.25, -.90) if search.holed else (.90, -.65)):
            if search.holed:
                reserve = bool(match and mode in ("net_area", "short_side", "concavity"))
                profiles.append(_Profile(mode, scale=800, prematch=reserve))
            else:
                profiles.append(_Profile(mode))
        if not search.holed:
            profiles.append(_Profile("outer_area", pad=.10, scale=800))
    if strategies == _DEFAULT:
        strategies = (0, 1, 4, 5) if search.project.sheets > 1 else (*strategies, 4, 5)
    profiles.extend(_classic(i, search.holed) for i in strategies)
    if match and search.project.count < 40:
        profiles.append(_Profile("outer_area", prematch=True))
    # Start the independent jobs while the local hole assemblies are built.
    for profile in sorted(profiles, key=lambda p: p.prematch):
        yield profile, tuple((p.uid, n) for p, n in profile.ordered(items))


def _pockets(board, *, max_x):
    # Repack the frontier locally. Dynamic hole search and the final bitmap
    # pass still see the entire sheet, including cavities behind the cut.
    if len(board.records) > 80 and max_x > 0:
        board = copy(board)
        cut = int(max_x * .74)
        board.records = [r for r in board.records if r[2] > cut]
        board.records.append((0, 0, cut, board.h, box(0, 0, cut, board.h)))
        board._pocket_union = None
    free = extract_free_pockets(board, max_x=max_x)
    bays = extract_open_bays(board, max_x=max_x)
    # Interior pockets also occur in the hull difference; do not scan twice.
    regions = {(p.bounds, p.area): p for p in free + bays}
    return sorted(regions.values(), key=lambda p: (-p.area, *p.bounds))


_SEARCH = dict(hole_finder=_hole, pocket_extractor=_pockets, pocket_scanner=try_place_in_pockets)


def _eval_refine_worker(project, tail, fixed_keys, mode):
    if mode == "exchange":
        return single_sheet_exchange_compress(project, tail, fixed_keys, allow_free_angles=False)
    if mode == "free_exchange":
        return single_sheet_exchange_compress(project, tail, fixed_keys, allow_free_angles=True,
                                              shrinks_mm=(6., 3., 1.5))
    if mode == "shake":
        return shake_sheet(project, tail, fixed_keys, rounds=1 if len(tail) > 240 else 2)
    if mode == "earlier":
        return shake_sheet(project, tail, fixed_keys, rounds=1, require_improve=False)
    search = _Search(project, tail)
    if mode == "strip":
        single = len(tail) == project.count
        narrow = single and len(tail) > 240
        if narrow:
            fracs = (.06, .12) if len(tail) * .12 <= 32 else (.06,)
        elif len(tail) > 80:
            fracs = (.12, .18)
        else:
            fracs = (.20, .35)
        return strip_shrink_lns(project, tail, fixed_keys, search.board, search.bulk, **_SEARCH,
                                max_rounds=len(fracs), fracs=fracs, shake_kept=not narrow)
    return refine_sheet_branch(mode, project, tail, fixed_keys, search.board, search.bulk, **_SEARCH)


def _tail(plan):
    last = max(p.sheet for p in plan.placements)
    return last, [p for p in plan.placements if p.sheet == last]


def _with_tail(plan, last, tail):
    return Plan(plan.revision, [p for p in plan.placements if p.sheet != last] + tail, plan.unplaced)


def _improve(project, fixed, original, candidates):
    best = score(project, original)
    ranked = sorted((score(project, plan), i, plan)
                    for i, plan in enumerate(candidates) if plan is not None)
    for value, _, plan in ranked:
        if value >= best:
            break
        if all(lock in plan.placements for lock in fixed) and not validate(project, plan):
            return plan
    return original


def _refine(project, fixed, pinned, plan, run):
    last, tail = _tail(plan)
    if len(tail) < 12:
        return plan
    modes = ("alternating", "sequential", "frontier", "eject", "strip")
    if project.count >= 240:
        if len(tail) == project.count and project.allow_hole_nesting and any(p.holes for p in project.parts):
            modes = ("strip",)
        elif len(tail) >= 80:
            # Alternating already explores both frontier removals and ejections.
            modes = ("alternating", "frontier", "eject")
    results = run(_eval_refine_worker, [(project, tail, pinned, mode) for mode in modes])
    return _improve(project, fixed, plan, [_with_tail(plan, last, r) for r in results if r])


def _eval_exchange_worker(project, plan, fixed, rich=False):
    search = _Search(project, fixed)
    return _TailSearch(search, None).exchange(plan, {_key(pl) for pl in fixed}, rich=rich)


def _eval_lp_worker(project, tail, pinned, branch=None):
    if branch is None:
        return lp_compaction.lp_compact_sheet(project, tail, pinned)
    search = _Search(project, tail)
    return lp_compaction.lp_ruin_recreate_sheet(
        project, tail, pinned, search.board, search.bulk, branch=branch, **_SEARCH)


def _by_sheet(plan):
    sheets = defaultdict(list)
    for pl in plan.placements:
        sheets[pl.sheet].append(pl)
    return sheets


class _TailSearch:
    def __init__(self, search, jobs):
        self.search = search
        self.project = search.project
        self.jobs = jobs
        self.pending_exchange = None
        self.pending_compact = {}

    def pack(self, sub_instances, sub_fixed, target_sheet, fine_scale, pad_factor,
             max_skips, strategy, *, partial=False, rich=False):
        s = self.search
        step = s.resolution(fine_scale)
        scored = strategy == "scored"
        board = s.board(target_sheet, step, pad_factor,
                        profile=_Profile("outer_area", pad=pad_factor) if scored else None)
        for pl in sub_fixed:
            s.freeze(board, pl)
        if partial:
            pockets = extract_free_pockets(board)[:20]
            bitmaps = [pocket_bitmap(q) for q in pockets]
        for part, copy in sub_instances:
            opts = s.options(part, step, full=rich)
            if not opts:
                if partial:
                    continue
                return None
            hit = _hole(board, part, opts)
            if partial and not hit:
                hit = try_place_in_pockets(board, part, opts, pockets, pocket_bitmaps=bitmaps)
            if not hit:
                if scored:
                    hit = board.find_scored(opts, s.weights, max_skips=max_skips)
                else:
                    hit = board.find(opts, strategy, max_skips=max_skips,
                                     post_refine=False, wedge_refine=True)
            if hit:
                board.commit(part, copy, *hit)
            elif not partial:
                return None
        return board.entries if len(board.entries) > len(sub_fixed) else None

    def backfill(self, frozen, remaining, target, pad, skips, *, rich=False):
        return self.pack(remaining, frozen, target, 1100, pad, skips, 2,
                         partial=True, rich=rich)

    def rich_backfill(self, *args):
        return self.backfill(*args, rich=True)

    def repack_all(self, target_sheets, promoted_uids):
        items, oversize = self.search.instances({_key(pl) for pl in self.search.fixed})
        if oversize:
            return None
        for mode in ("tail_first", "outer_area", "net_area"):
            ordered = sort_instances(items, mode, promoted_uids)
            plan = self.search.classic(_classic(0, self.search.holed), ordered, [], target_sheets)
            if plan and not plan.unplaced:
                return plan
        return None

    def compact_earlier(self, sheet_idx, sheet_placements, fixed_keys):
        return self._compactions(sheet_idx, sheet_placements, fixed_keys, ("earlier",))[0]

    def precompact(self, plan, pinned):
        # Backfill can move parts, so speculative results are bound to exact rows.
        sheets = _by_sheet(plan)
        last = max(sheets)
        for i in sorted(sheets)[-3:]:
            for mode in (("shake", "exchange") if i == last else ("earlier",)):
                get = self.jobs.submit(_eval_refine_worker, (self.project, sheets[i], pinned, mode))
                self.pending_compact[i, mode] = sheets[i], get

    def _compactions(self, sheet, rows, pinned, modes):
        pending = []
        for mode in modes:
            cached = self.pending_compact.pop((sheet, mode), None)
            if cached and cached[0] == rows:
                pending.append(cached[1])
            else:
                pending.append(self.jobs.submit(_eval_refine_worker, (self.project, rows, pinned, mode)))
        return [get() for get in pending]

    def compact(self, last, tail, fixed_keys):
        modes = ("shake", "exchange") if self.project.count >= 40 else ("shake", "exchange", "strip")
        results = self._compactions(last, tail, fixed_keys, modes)
        best = min([tail] + [r for r in results if r],
                   key=lambda pl: score(self.project, Plan(self.project.revision, pl)))
        return best if best is not tail else None

    def exchange(self, plan, fixed_keys, *, rich=False, quick=False):
        if not rich and not quick and self.pending_exchange is not None:
            pending, self.pending_exchange = self.pending_exchange, None
            return pending()
        project, parts = self.project, self.search.parts
        last, tail = _tail(plan)
        if any(_key(pl) in fixed_keys for pl in tail):
            return None
        sheets = _by_sheet(plan)
        del sheets[last]
        earlier = sorted(sheets)
        spill = [(parts[pl.uid], pl.copy) for pl in tail]
        retained = []
        if (rich or quick) and len(spill) > 12:
            # Only a move on the frontier can immediately shorten a long tail.
            # Keep the interior in place instead of branching on every angle
            # of every part on an already densely filled sheet.
            frontier = sorted(tail, key=lambda pl: -(grid(pl.x) + self.search.mask(
                self.search.step, pl.uid, pl.angle).w))
            spill = [(parts[pl.uid], pl.copy) for pl in frontier[:8]]
            retained = frontier[8:]
        params = dict(target_sheets=earlier, allow_free_angles=rich, first_step_mm=.80,
                      chain_step_mm=1.60, donor_cost_ratio=.97, donor_budget_ratio=2.0,
                      max_visited_uids=30, max_depth=6)
        sheets, remaining = relocate_spillover_chains(project, sheets, spill, fixed_keys,
                                                       max_rounds=12 if quick else 65, **params)
        if len(remaining) == len(spill):
            return None
        if not rich and not quick and 0 < len(remaining) <= 12:
            sheets, remaining = relocate_spillover_chains(project, sheets, remaining, fixed_keys,
                                                           max_rounds=10, **params)
        placed = [p for i in earlier for p in sheets[i]]
        if retained:
            pending = {(part.uid, n) for part, n in remaining}
            kept = retained + [p for p in tail if _key(p) in pending]
            return Plan(project.revision, placed + kept, plan.unplaced)
        if not remaining:
            return Plan(project.revision, placed, plan.unplaced)
        keys = {(part.uid, n) for part, n in remaining}
        options = [[p for p in tail if _key(p) in keys]]
        for mode, strategy in (("outer_area", "scored"), ("outer_area", 1), ("short_side", 4)):
            result = self.pack(sort_instances(remaining, mode), [], last, 1100, .05, 128,
                               strategy, rich=rich)
            if result:
                options.append(result)
        packed = min(options, key=lambda pl: score(project, Plan(project.revision, pl)))
        return Plan(project.revision, placed + packed, plan.unplaced)

    def lp_sheets(self, plan, pinned, targets=None, *, ruin=False):
        """Each ruin branch starts with its own LP on the same, unshifted tail.

        Launch those solves alongside the sheet LPs to retain the active duals.
        Only consume their results after checking the post-LP squeeze.
        """
        sheets = _by_sheet(plan)
        indices = sorted(sheets if targets is None else targets)
        batch = [(self.project, sheets[i], pinned) for i in indices]
        tail = sheets[max(sheets)]
        if ruin and len(tail) >= 24:
            batch.extend((self.project, tail, pinned, i) for i in range(4))
        results = self.jobs.run(_eval_lp_worker, batch)
        changed = {i: r for i, r in zip(indices, results) if r}
        if changed:
            sheets.update(changed)
            rows = [p for i in sorted(sheets) for p in sheets[i]]
            candidate = Plan(plan.revision, rows, plan.unplaced)
            plan = _improve(self.project, self.search.fixed, plan, [candidate])
            if plan is not candidate:
                changed.clear()
        return plan, set(changed), results[len(indices):]

    def lp_finish(self, plan, pinned):
        plan, changed, branches = self.lp_sheets(plan, pinned, ruin=True)
        last, tail = _tail(plan)
        parts = self.search.parts
        usable = self.search.width * self.search.height / 10000
        if (changed - {last} and not plan.unplaced
                and (len(tail) <= 16 or sum(parts[p.uid].area for p in tail) <= .40 * usable)
                and not any(_key(p) in pinned for p in tail)):
            before = _by_sheet(plan)
            items = [(parts[p.uid], p.copy) for p in tail]
            proposal = backfill_plan(plan, items, reversed(sorted(before)[:-1]), self.backfill, last)
            squeezed = _improve(self.project, self.search.fixed, plan, [proposal])
            if any(p.sheet == last for p in squeezed.placements):
                exchanged = self.exchange(squeezed, pinned, quick=True)
                squeezed = _improve(self.project, self.search.fixed, squeezed, [exchanged])
            if squeezed is not plan:
                modified = [i for i, rows in _by_sheet(squeezed).items() if rows != before[i]]
                plan, _, branches = self.lp_sheets(squeezed, pinned, modified, ruin=True)
                last, _ = _tail(plan)

        if branches:
            # _Jobs.run collects in submission order, so _improve breaks score ties
            # by branch number regardless of worker completion order.
            plan = _improve(self.project, self.search.fixed, plan,
                            [_with_tail(plan, last, r) for r in branches if r])
        return plan

    def free_angles(self, plan, pinned):
        project, fixed = self.project, self.search.fixed
        usable = self.search.width * self.search.height / 10000
        pending = None
        if project.count >= 240 and plan.placements and not plan.unplaced:
            _, tail = _tail(plan)
            if (len(tail) < len(plan.placements)
                    and sum(self.search.parts[p.uid].area for p in tail) <= .48 * usable):
                pending = self.jobs.submit(_eval_exchange_worker, (project, plan, fixed, True))
        if plan.unplaced or len({p.sheet for p in plan.placements}) > 1:
            candidate = optimize_tail(project, plan, fixed, self.pack, self.rich_backfill)
            plan = _improve(project, fixed, plan, [candidate])
        if not plan.placements:
            return plan
        last, tail = _tail(plan)
        if len(tail) < len(plan.placements):
            if sum(self.search.parts[p.uid].area for p in tail) <= .48 * usable:
                exchanged = pending() if pending else self.exchange(plan, pinned, rich=True)
                plan = _improve(project, fixed, plan, [exchanged])
                last, tail = _tail(plan)
        compress = self.jobs.submit(_eval_refine_worker, (project, tail, pinned, "free_exchange"))
        if project.count < 240:
            compressed = compress()
            if compressed:
                plan = _improve(project, fixed, plan, [_with_tail(plan, last, compressed)])
                last, tail = _tail(plan)
        fracs = (.04, .08) if len(tail) == project.count else (.15, .20)
        limit = max(10, int(len(tail) * max(fracs)))
        search = _Search(_backbone(project, tail), tail)
        search.min_opening = self.search.min_opening
        search.min_part_dim = self.search.min_part_dim
        search.min_hole_area = self.search.min_hole_area
        movable = [p for p in tail if _key(p) not in pinned]
        frontier = sorted(movable, key=lambda p: -(grid(p.x) + search.mask(search.step, p.uid, p.angle).w))
        rich = {p.uid for p in frontier[:limit]}
        rich.update(p.uid for p in tail if p.angle % 90)
        for pl in tail:
            self.search.extra[pl.uid].add(pl.angle)

        def full(part, step):
            if part.uid in rich:
                return self.search.bulk(part, step, full=True)
            return search.bulk(part, step)

        polished = free_angle_polish(project, tail, pinned, search.board, full, **_SEARCH,
                                     max_rounds=len(fracs), fracs=fracs)
        results = [compress(), polished] if project.count >= 240 else [polished]
        return _improve(project, fixed, plan, [_with_tail(plan, last, r) for r in results if r])


class _Jobs:
    """Keep the reduction order independent of completion order or pool failure."""

    def __init__(self, pool):
        self.pool = pool

    def submit(self, worker, args):
        if self.pool is not None:
            try:
                future = self.pool.submit(worker, *args)
            except (PermissionError, OSError, RuntimeError):
                self.pool = None
            else:
                def collect():
                    try:
                        return future.result()
                    except (PermissionError, OSError, RuntimeError):
                        self.pool = None
                        return worker(*args)
                return collect
        return lambda: worker(*args)

    def run(self, worker, batch):
        pending = [self.submit(worker, args) for args in batch]
        return [get() for get in pending]


def _sheet_portfolio(search, items, oversize, jobs, submit_more):
    project = search.project
    areas = {uid: part.area for uid, part in search.parts.items()}
    sheet_load = .78 * search.width * search.height / 10000
    placed = []
    for i in range(1, project.sheets + 1):
        batch = []
        profiles = _SHEET_PROFILES
        if project.count >= 240:
            remaining = sum(areas[p.uid] for p, _ in items)
            if remaining < sheet_load:
                profiles = (_SHEET_PROFILES[1], _SHEET_PROFILES[3])
            elif remaining < 2 * sheet_load:
                # Near the penultimate sheet, test the narrow halo with both
                # parametric orders instead of the expensive finest raster.
                profiles = (*_SHEET_PROFILES[1:], replace(_SHEET_PROFILES[1], halo=14))
        for profile in profiles:
            keys = [(part.uid, n) for part, n in profile.ordered(items)]
            args = project, search.fixed, profile, keys, (), {}, i
            batch.append(jobs.submit(_eval_candidate_worker, args))
        submit_more()
        layouts = [get() for get in batch]
        # Quantities on different sheets can sum the same floats in a different
        # order. Compare twice the net area in integer centi-mm squared.
        def rank(j):
            entries, x_end, _ = layouts[j]
            return -sum(round(areas[p.uid] * 20000) for p in entries), x_end, j

        entries, _, left = layouts[min(range(len(layouts)), key=rank)]
        placed.extend(entries)
        items = [(search.parts[uid], n) for uid, n in left]
        if not left:
            placed.extend(pl for pl in search.fixed if pl.sheet > i)
            break
    missing = list(oversize) + [Missing(uid, n, "本次轮廓搜索未找到可用位置") for uid, n in left]
    return Plan(project.revision, placed, missing)


def _construct(search, pinned, strategies, jobs, progress):
    project = search.project
    items, oversize = search.instances(pinned)
    if not items:
        if progress:
            progress(1, 1, 0, 0)
        return Plan(project.revision, list(search.fixed), oversize)
    default = strategies == _DEFAULT
    candidates = list(_candidates(search, items, strategies))
    match = None
    if any(profile.prematch for profile, _ in candidates):
        excluded = pinned | {_key(m) for m in oversize}
        for p in project.parts:
            if p.holes and (any(a % 90 for a in p.angles)
                            or not any(o.angle % 90 == 0 for o in search.orientations(p.uid))):
                excluded.update((p.uid, n) for n in range(1, p.qty + 1))
        match = jobs.submit(prematch_holes, (project, excluded))
    multi = default and project.sheets > 1 and project.count >= 40
    total = len(candidates) + int(multi)
    if progress:
        progress(1, total, 0, len(items))
    pending = []
    seen = set()
    todo = deque(candidates)
    assemblies, consumed = {}, set()

    def submit_more(count=4):
        nonlocal match, assemblies, consumed
        for _ in range(min(count, len(todo))):
            profile, order = todo.popleft()
            if profile.prematch:
                if match is not None:
                    assemblies, consumed = match()
                    match = None
                if not assemblies:
                    if project.count < 40:
                        continue
                    profile = replace(profile, prematch=False)
                order = tuple(key for key in order if key not in consumed)
            key = replace(profile, order=""), order
            if key in seen:
                continue
            seen.add(key)
            args = (project, search.fixed, profile, order, oversize,
                    assemblies if profile.prematch else {})
            pending.append(jobs.submit(_eval_candidate_worker, args))

    plans = []
    if multi:
        plans.append(_sheet_portfolio(search, items, oversize, jobs, submit_more))
        if progress:
            progress(1, total, len(items), len(items))
    submit_more(len(candidates))
    for get in pending:
        plans.append(get())
        if progress:
            progress(len(plans), total, len(items), len(items))
    if progress and len(plans) < total:
        progress(total, total, len(items), len(items))
    ranked = sorted((score(project, plan), i, plan) for i, plan in enumerate(plans))
    for _, _, plan in ranked:
        if not validate(project, plan):
            return plan
    raise ValueError("轮廓搜索未生成有效排样")


def _backbone(project, fixed):
    # Keep non-cardinal-only parts and any pinned orientations. A part with
    # cardinal poses gets exactly the same search as in a four-way project.
    locks = defaultdict(set)
    for pl in fixed:
        locks[pl.uid].add(pl.angle)
    parts = []
    for p in project.parts:
        axes = tuple(a for a in p.angles if a % 90 == 0)
        angles = axes or p.angles
        if not locks[p.uid].issubset(angles):
            angles = (*angles, *sorted(locks[p.uid] - set(angles)))
        parts.append(replace(p, angles=angles))
    return replace(project, parts=parts)


def solve_dense(project, fixed, progress=None, strategies=(0, 1, 2)):
    strategies = tuple(strategies)
    if not strategies or any(type(s) is not int or s not in range(8) for s in strategies):
        raise ValueError(f"Unsupported strategies: {strategies!r}")
    fixed = tuple(fixed or ())
    pinned = check_locks(project, fixed)
    default = strategies == _DEFAULT
    free = any(a % 90 for p in project.parts for a in p.angles)
    backbone = _backbone(project, fixed) if free else project
    search = _Search(backbone, fixed)
    pool = None
    if default and project.count >= 80 and not _FORCE_SERIAL and not current_process().daemon:
        try:
            pool = ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 1))
        except (PermissionError, OSError, RuntimeError):
            pass
    try:
        jobs = _Jobs(pool)
        best = _construct(search, pinned, strategies, jobs, progress)
        tail = _TailSearch(search, jobs)
        if default and project.count >= 40 and best.placements and not best.unplaced:
            _, spill = _tail(best)
            if (len(spill) < len(best.placements)
                    and not any(_key(pl) in pinned for pl in spill)
                    and sum(search.parts[pl.uid].area for pl in spill) * 10000
                    <= .48 * search.width * search.height):
                if len(spill) <= 12:
                    # Try the untouched sheets before shaking: a tied translation
                    # can close one of the very few slots needed for elimination.
                    best = _improve(backbone, fixed, best, [tail.exchange(best, pinned)])
                else:
                    tail.pending_exchange = jobs.submit(_eval_exchange_worker,
                                                        (backbone, best, fixed))
            best = _refine(backbone, fixed, pinned, best, jobs.run)
            if tail.pending_exchange:
                tail.precompact(best, pinned)
        callbacks = {}
        if project.count >= 12:
            callbacks.update(compact_sheet_fn=tail.compact, compact_earlier_fn=tail.compact_earlier,
                             repack_all_fn=tail.repack_all, exchange_tail_fn=tail.exchange)
        best = optimize_tail(backbone, best, fixed, tail.pack, tail.backfill, **callbacks)
        use_lp = default and lp_compaction.highspy is not None
        if use_lp and best.placements:
            best = tail.lp_finish(best, pinned)
        if free:
            rich = _Search(project, fixed)
            if best.unplaced:
                # A diagonal may fit even when every axis-aligned pose is oversize.
                items, oversize = rich.instances(pinned)
                candidate = rich.classic(_classic(strategies[0], rich.holed),
                                         sort_instances(items, "outer_area"), oversize)
                best = _improve(project, fixed, best, [candidate])
            tail = _TailSearch(rich, jobs)
            best = tail.free_angles(best, pinned)
            if use_lp and best.placements:
                best, _, _ = tail.lp_sheets(best, pinned)
        return best
    finally:
        if pool is not None:
            pool.shutdown(wait=True)
