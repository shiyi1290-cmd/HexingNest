"""Local, simultaneous translations and dual-guided single-sheet repacking.

GEOS uses the validator's Y-up integer hundredths of a millimetre. The LP
uses millimetres; only the FastBoard adapter flips Y.
"""
from dataclasses import replace
from math import hypot

import numpy as np
import shapely as sh

try:
    import highspy
except ImportError:
    highspy = None

from .bitmap_board import PROFILE_HOLED, PROFILE_SOLID, build_mask
from .compaction import _accepts_keyword, _commit, _pocket_bitmaps, _scan_pockets
from .model import Missing, Placement, Plan, material_polygon, oriented
from .solver import grid, poses, score
from .tail_opt import outer_area, sort_instances
from .validation import min_distance, validate


def _key(p):
    return p.uid, p.copy


def _valid(project, items):
    # validate accounts for every copy, even when optimizing just one sheet
    # or the temporary skeleton left by a removal.
    missing = []
    if len(items) < project.count:
        keys = set(map(_key, items))
        missing = [Missing(p.uid, c, "outside working set") for p in project.parts
                   for c in range(1, p.qty + 1) if (p.uid, c) not in keys]
    plan = Plan(project.revision, items, missing)
    return not validate(project, plan) and (
        len(items) < 2 or min_distance(project, plan, items[0].sheet) >= project.gap - 1e-9)


def _geometry(project, items):
    """Return filled shells and the immediate (parent, enclosing hole) of each child."""
    parts = project.by_id()
    material = np.asarray([material_polygon(parts[p.uid], p,
                                           allow_holes=project.allow_hole_nesting)
                           for p in items])
    if not sh.get_num_interior_rings(material).any():
        return material, {}
    rings, owners = sh.get_rings(material, return_index=True)
    first = np.r_[True, owners[1:] != owners[:-1]]
    outer, holes = sh.polygons(rings[first]), sh.polygons(rings[~first])
    owners = owners[~first]
    # At zero gap the validator permits a child to touch, but not cross, a wall.
    pred = "contains_properly" if project.gap else "covers"
    ids, children = sh.STRtree(outer).query(holes, predicate=pred)
    parents = {}
    for child, k in sorted(zip(children, ids), key=lambda pair: (holes[pair[1]].area, pair[1])):
        if child != owners[k]:
            parents.setdefault(int(child), (int(owners[k]), holes[k]))
    return outer, parents


def _translated(shapes, shift):
    coords, idx = sh.get_coordinates(shapes, return_index=True)
    return sh.set_coordinates(shapes.copy(), coords + shift[idx])


class _Layout:
    """Shell pairs exclude ancestors; a child has one extra, moving wall obstacle."""

    def __init__(self, project, items):
        outer, parents = _geometry(project, items)
        self.n = len(items)
        self.children = np.array(list(parents), dtype=int)
        self.owner = np.array([*range(self.n), *(p for p, _ in parents.values())])
        self.shapes = np.array([*outer, *(hole for _, hole in parents.values())])
        self.bounds = sh.bounds(outer)
        excluded = []
        for child in parents:
            j = child
            while j in parents:
                j = parents[j][0]
                excluded.append(min(child, j) * self.n + max(child, j))
        self.excluded = np.array(excluded, dtype=int)

    def nearby(self, shapes, radius):
        outer = shapes[:self.n]
        # Filter out self, symmetric duplicates and ancestors before asking
        # GEOS for the relatively expensive exact polygon distances.
        boxes = sh.bounds(outer) + [-radius, -radius, radius, radius]
        i, j = sh.STRtree(outer).query(sh.box(*boxes.T))
        keep = i < j
        if self.excluded.size:
            keep &= ~np.isin(i * self.n + j, self.excluded)
        i, j = i[keep], j[keep]
        close = sh.dwithin(outer[i], outer[j], radius)
        i, j = i[close], j[close]
        if self.children.size:
            holes = shapes[self.n:]
            close = sh.dwithin(outer[self.children], sh.get_exterior_ring(holes), radius)
            close |= ~sh.covers(holes, outer[self.children])
            i = np.r_[i, self.children[close]]
            j = np.r_[j, self.n + np.flatnonzero(close)]
        return i, j

    def trial(self, delta, gap):
        shift = np.rint(delta * 100)
        moved = _translated(self.shapes, shift[self.owner])
        i, j = self.nearby(moved, gap + .1 - 1e-9)
        return moved, shift, i, j

    def conflict_mask(self, moved, i, j, gap):
        wall = j >= self.n
        a, b = moved[i], moved[j].copy()
        bad = np.zeros(len(i), dtype=bool)
        bad[wall] = ~sh.covers(b[wall], a[wall])
        b[wall] = sh.get_exterior_ring(b[wall])
        if gap:
            bad |= sh.dwithin(a, b, gap - 1e-9)
        else:
            bad[~wall] = sh.relate_pattern(a[~wall], b[~wall], "T********")
        return bad

    def conflicts(self, moved, i, j, gap):
        return self.conflict_mask(moved, i, j, gap).any()


def _touch_normal(a, b, point, wall):
    """Use the boundary tangent, not a centroid vector (concave parts)."""
    best = None
    for poly, sign in ((b, -1 if wall else 1), (a, -1)):
        ring = poly.exterior
        xy = sh.get_coordinates(ring)
        edges = np.diff(xy, axis=0)
        length = np.hypot(*edges.T)
        tangents = edges / np.maximum(length[:, None], 1e-12)
        normals = tangents[:, ::-1] * (1, -1) * (sign if ring.is_ccw else -sign)
        offset = point - xy[:-1]
        along = (offset * tangents).sum(axis=1)
        dist = abs((offset * normals).sum(axis=1))
        for k in np.flatnonzero((dist < 1e-6) & (along >= -1e-6) &
                                (along <= length + 1e-6) & (length > 0)):
            # Prefer an edge-interior contact; at a common vertex prefer
            # a normal supporting both incident shapes.
            n = normals[k]
            pa, pb = sh.get_coordinates(a) - point, sh.get_coordinates(b) - point
            support = (pa @ n).min() >= -1e-6 and (wall or (pb @ n).max() <= 1e-6)
            rank = support, min(along[k], length[k] - along[k])
            if best is None or rank > best[0]:
                best = rank, n
    return best[1]


def _normals(layout, moved, shift, i, j):
    """Linearize at the trial, pulling penetrating pairs back to first contact."""
    wall = j >= layout.n
    a, b = moved[i], moved[j].copy()
    b[wall] = sh.get_exterior_ring(b[wall])
    relative = shift[i] - shift[layout.owner[j]]
    lines = sh.shortest_line(b, a)
    moved_rel = np.any(relative != 0, axis=1)
    crossed = (sh.length(lines) == 0) & moved_rel
    crossed[wall] |= (~sh.covers(moved[j[wall]], a[wall])) & moved_rel[wall]
    if crossed.any():
        # Work in the other body's frame. A nearest point inside overlapping
        # material gives no direction; sample just before the crossing.
        u = layout.shapes[i[crossed]]
        raw_v = layout.shapes[j[crossed]]
        v = raw_v.copy()
        inside = wall[crossed]
        v[inside] = sh.get_exterior_ring(v[inside])
        holes = raw_v[inside]
        diff = relative[crossed]
        lo, hi = np.zeros(len(u)), np.ones(len(u))
        for _ in range(9):
            mid = (lo + hi) / 2
            moved_u = _translated(u, diff * mid[:, None])
            hit = sh.intersects(moved_u, v)
            if inside.any():
                hit[inside] |= ~sh.covers(holes, moved_u[inside])
            hi[hit], lo[~hit] = mid[hit], mid[~hit]
        relative[crossed] = diff * lo[:, None]
        lines[crossed] = sh.shortest_line(v, _translated(u, relative[crossed]))
    pts = sh.get_coordinates(lines).reshape(-1, 2, 2)
    vector = pts[:, 1] - pts[:, 0]
    d = np.hypot(*vector.T)
    normal = vector / np.maximum(d[:, None], 1e-10)
    for k in np.flatnonzero(d < 1e-10):
        ref = layout.shapes if crossed[k] else moved
        normal[k] = _touch_normal(ref[i[k]], ref[j[k]], pts[k, 0], wall[k])
    # Convert the translated tangent plane back to displacement-from-start.
    return normal, (d - (relative * normal).sum(axis=1)) / 100


def _rows(h, lower, upper, columns, values):
    count, width = columns.shape
    h.addRows(count, lower, upper, columns.size, np.arange(count + 1, dtype=np.int32) * width,
              columns.astype(np.int32).ravel(), values.ravel())


class _Round:
    def __init__(self, project, layout, locked, step):
        h = self.h = highspy.Highs()
        h.setOptionValue("output_flag", False)
        h.setOptionValue("threads", 1)
        h.setOptionValue("random_seed", 0)
        self.layout, self.locked, self.gap = layout, locked, project.gap
        self.pairs = []
        n = layout.n
        low_g, high_g = layout.bounds[:, :2], layout.bounds[:, 2:]
        low, high = low_g / 100, high_g / 100
        self.size = high.max(axis=0) - low.min(axis=0)
        margin_g = grid(project.margin)
        edge_g = np.array([grid(project.width), grid(project.height)]) - margin_g
        margin = margin_g / 100
        edge = edge_g / 100
        # Intersect each step interval with its sheet-margin constraints.
        limit = np.where(locked[:, None], 0., step)
        lb = np.maximum(-limit, (margin_g - low_g) / 100)
        ub = np.minimum(limit, (edge_g - high_g) / 100)
        lb[locked] = 0.
        ub[locked] = 0.
        cols = 2 * n + 4  # dx,dy pairs followed by min_x,min_y,max_x,max_y
        h.addVars(cols, np.r_[lb.ravel(), [margin] * 4], np.r_[ub.ravel(), edge, edge])
        weights = self.size[::-1]
        cost = np.r_[np.tile([1e-4, 1e-5], n), -weights, weights]
        h.changeColsCost(cols, np.arange(cols, dtype=np.int32), cost)
        disp = np.arange(2 * n).reshape(n, 2)
        indices = np.column_stack((np.tile(disp, (1, 2)).ravel(),
                                   np.tile(np.arange(2*n, cols), n)))
        # delta - min >= -low; max - delta >= high
        _rows(h, np.column_stack((-low, high)).ravel(), np.full(4*n, np.inf),
              indices, np.tile([[1., -1.], [1., -1.], [-1., 1.], [-1., 1.]], (n, 1)))
        if layout.children.size:
            c = layout.children
            p = layout.owner[n:]
            free = ~(locked[c] & locked[p])
            if free.any():
                c, p = c[free], p[free]
                hb = sh.bounds(layout.shapes[n:][free])
                cb = layout.bounds[c]
                gap_g = grid(project.gap)
                row_lb = np.minimum(0., (hb[:, :2] + gap_g - cb[:, :2]) / 100)
                row_ub = np.maximum(0., (hb[:, 2:] - gap_g - cb[:, 2:]) / 100)
                cols_xy = np.column_stack((2 * c, 2 * p, 2 * c + 1, 2 * p + 1)).reshape(-1, 2)
                _rows(h, row_lb.ravel(), row_ub.ravel(), cols_xy,
                      np.tile([1., -1.], (2 * len(c), 1)))
                self.pairs.append((np.repeat(c, 2), np.repeat(p, 2)))

    def cuts(self, moved, shift, i, j, eps):
        other = self.layout.owner[j]
        free = ~(self.locked[i] & self.locked[other])
        if not free.any():
            return False
        i, j, other = i[free], j[free], other[free]
        normal, distance = _normals(self.layout, moved, shift, i, j)
        cols = np.column_stack((2*i, 2*i+1, 2*other, 2*other+1))
        _rows(self.h, self.gap + eps - distance, np.full(len(i), np.inf),
              cols, np.column_stack((normal, -normal)))
        self.pairs.append((i, other))
        return True

    def solve(self):
        self.h.run()
        if self.h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
            return None
        sol = self.h.getSolution()
        return np.array(sol.col_value[:2 * self.layout.n]).reshape(-1, 2), np.abs(sol.row_dual)

    def duals(self, rows):
        start = 4 * self.layout.n
        totals = rows[:start].reshape(-1, 4).sum(axis=1)
        for i, j in self.pairs:
            if start == len(rows):  # A later lazy pass was infeasible.
                break
            values = rows[start:start + len(i)]
            np.add.at(totals, i, values)
            np.add.at(totals, j, values)
            start += len(i)
        return totals


def _advance(project, layout, locked, step, eps, last_round):
    gap = grid(project.gap)
    i, j = layout.nearby(layout.shapes, gap + 45)
    lp = _Round(project, layout, locked, step)
    lp.cuts(layout.shapes, np.zeros((layout.n, 2)), i, j, eps)
    result = lp.solve()
    if result is None and eps > 0:
        # An exactly filled locked channel has no room for rounding slack.
        return _advance(project, layout, locked, step, 0., last_round)
    if result is None:
        return None
    for attempt in range(4):
        delta, rows = result
        moved, shift, i, j = layout.trial(delta, gap)
        if not len(i) or attempt == 3:
            break
        if not lp.cuts(moved, shift, i, j, eps):
            break
        result = lp.solve()
        if result is None:
            break
    # Keep coupled translations together. If rounding consumes the clearance
    # at a smaller step, relinearize with a smaller trust region next round.
    alpha = 1.
    while layout.conflicts(moved, i, j, gap):
        alpha *= .5
        if alpha * step < .005 or (not last_round and alpha < .25):
            return None
        moved, shift, i, j = layout.trial(delta * alpha, gap)
    bounds = layout.bounds + np.tile(shift, (1, 2))
    size = bounds[:, 2:].max(axis=0) - bounds[:, :2].min(axis=0)
    return moved, bounds, size, lp.duals(rows)


def lp_compact_sheet(project, sheet_placements, fixed_keys, *, max_rounds=12,
                     step_limit_mm=3.0, eps_mm=0.005, return_duals=False):
    """Minimize the linearized enclosing area, retaining only legal grid iterates."""
    items = sheet_placements
    empty = (None, {}) if return_duals else None
    if (highspy is None or not items or max_rounds <= 0 or step_limit_mm <= 0
            or any(p.sheet != items[0].sheet for p in items)):
        return empty
    locked = np.array([_key(p) in fixed_keys for p in items])
    if locked.all():
        return empty
    layout = _Layout(project, items)
    size = layout.bounds[:, 2:].max(axis=0) - layout.bounds[:, :2].min(axis=0)
    best_area, best, duals = size.prod(), None, {}
    step = step_limit_mm
    for rnd in range(max_rounds):
        # Independent 0.005 mm errors on both axes of both endpoints
        # can cost sqrt(2) * 0.01 mm along an oblique contact normal.
        result = _advance(project, layout, locked, step, max(.015, eps_mm), rnd == max_rounds - 1)
        if result is None:
            step *= .5
            if step < .005:
                break
            continue
        layout.shapes, layout.bounds, new_size, values = result
        if return_duals:
            duals = {_key(p): float(v) for p, v in zip(items, values)}
        if new_size.prod() < best_area:
            best_area, best = new_size.prod(), layout.bounds
        if size.sum() - new_size.sum() < 4:
            break
        size = new_size
    candidate = None
    if best is not None:
        trial = [p if fixed else replace(p, x=float(b[0])/100, y=float(b[1])/100)
                 for p, b, fixed in zip(items, best, locked)]
        if (score(project, Plan(project.revision, trial)) < score(project, Plan(project.revision, items))
                and _valid(project, trial)):
            candidate = trial
    return (candidate, duals) if return_duals else candidate


def _press_step(project, layout, locked, step, vertical):
    """Press the right edge or shrink the box, penalizing total displacement."""
    model = _Round(project, layout, locked, step)
    h, n = model.h, layout.n
    if vertical is not None:
        bottom, top = vertical
        h.changeColBounds(2*n + 1, bottom, bottom)
        h.changeColBounds(2*n + 3, top, top)
        costs = [0., 0., 4.*n, 0.]
    else:
        # Linearized area: H*dW + W*dH. Keep every edge inside the
        # previous envelope so pressing cannot consume a reserved strip.
        low = layout.bounds[:, :2].min(axis=0) / 100
        high = layout.bounds[:, 2:].max(axis=0) / 100
        for axis in (0, 1):
            for edge in (2*n + axis, 2*n + axis + 2):
                h.changeColBounds(edge, low[axis], high[axis])
        weights = model.size[::-1] * (4.*n / model.size.max())
        costs = np.r_[-weights, weights]
    # Sliding every part by the same amount costs at most 2*n per mm.
    count = 2*n + 4
    h.changeColsCost(count, np.arange(count, dtype=np.int32), np.r_[np.zeros(2*n), costs])
    coords = np.arange(2*n, dtype=np.int32)
    h.addVars(2*n, np.zeros(2*n), np.full(2*n, step))
    h.changeColsCost(2*n, coords + count, np.ones(2*n))
    cols = np.column_stack((coords, coords + count))
    for sign in (1., -1.):
        _rows(h, np.full(2*n, -np.inf), np.zeros(2*n), cols,
              np.tile([sign, -1.], (2*n, 1)))

    # Keep exact contacts feasible. Add rounding clearance only where the
    # proposed grid positions actually conflict, not to all touching pairs.
    gap = grid(project.gap)
    i, j = layout.nearby(layout.shapes, gap + 100)
    model.cuts(layout.shapes, np.zeros((n, 2)), i, j, 0.)
    for _ in range(12):
        result = model.solve()
        if result is None:
            return None
        moved, shift, i, j = layout.trial(result[0], gap)
        bad = layout.conflict_mask(moved, i, j, gap)
        if not bad.any():
            return moved, layout.bounds + np.tile(shift, (1, 2))
        if not model.cuts(moved, shift, i[bad], j[bad], .015):
            return None
    return None


def _press(project, items, fixed_keys, *, box, rounds):
    """Propose translations only. The caller validates the complete plan."""
    if highspy is None or not items:
        return items
    locked = np.array([_key(p) in fixed_keys for p in items])
    if locked.all():
        return items
    layout = _Layout(project, items)
    vertical = None if box else (layout.bounds[:, 1].min() / 100, layout.bounds[:, 3].max() / 100)

    def objective(bounds):
        if box:
            return (bounds[:, 2:].max(axis=0) - bounds[:, :2].min(axis=0)).prod()
        return bounds[:, 2].max()

    step = 4.
    for _ in range(rounds):
        trial = _press_step(project, layout, locked, step, vertical)
        if trial is not None and objective(trial[1]) < objective(layout.bounds):
            layout.shapes, layout.bounds = trial
        else:
            step *= .5
            if step < .1:
                break
    return [p if pin else replace(p, x=float(b[0])/100, y=float(b[1])/100)
            for p, b, pin in zip(items, layout.bounds, locked)]


def press_right_edge(project, items, fixed_keys):
    return _press(project, items, fixed_keys, box=False, rounds=10)


def press_box(project, items, fixed_keys):
    return _press(project, items, fixed_keys, box=True, rounds=8)


def _cluster(items, movable, parents, bounds, areas, duals, branch):
    """Choose a seed neighbourhood, closing each removal over its descendants."""
    right = bounds[:, 2] / 100
    centers = (bounds[:, :2] + bounds[:, 2:]) / 200
    weights = [duals.get(_key(p), 0.) for p in items]

    def tie(i):
        return -areas[items[i].uid], _key(items[i])

    def distance(i, j):
        return hypot(*(centers[i] - centers[j]))

    frontier = sorted(movable, key=lambda i: (-right[i], *tie(i)))
    interior = sorted(movable, key=lambda i: (-weights[i], *tie(i)))
    if branch in (0, 1):
        seed = interior[0]
        if branch == 1:
            seed = next((i for i in interior[1:] if distance(i, seed) >= 250), interior[1])
        near = sorted((i for i in movable if i != seed), key=lambda i: (distance(i, seed), *tie(i)))
        targets = [seed, *near[:10], *frontier[:10]]
    elif branch == 2:
        top = interior[:5]
        mass = sum(weights[i] for i in top)
        band = (sum(weights[i] * centers[i, 0] for i in top) / mass if mass
                else centers[top, 0].mean())
        targets = [i for i in interior if abs(centers[i, 0] - band) <= 120][:16] + frontier[:8]
    elif branch == 3:
        count = min(26, max(16, round(len(movable) * .22)))
        bonus = 120 / weights[interior[0]] if weights[interior[0]] else 0.
        targets = sorted(movable, key=lambda i: (-right[i] - bonus * weights[i], *tie(i)))[:count]
    else:
        raise ValueError(f"Unknown LP repack branch: {branch}")

    descendants = {}
    for child in parents:
        j = child
        while j in parents:
            j = parents[j][0]
            descendants.setdefault(j, set()).add(child)
    allowed, pulled = set(movable), set()
    for i in targets:
        group = {i} | descendants.get(i, set())
        if group <= allowed and len(pulled | group) <= 26:
            pulled.update(group)
    return pulled


def _board_with_kept(project, kept, sheet, parts, board_factory, get_options):
    board = board_factory(sheet)
    margin = grid(project.margin)
    for p in kept:
        part = parts[p.uid]
        mask = next((m for m in get_options(part, board.step) if m.angle == p.angle), None)
        if mask is None:
            # The option cache can omit a symmetric or non-cardinal locked pose.
            pose, = poses(replace(part, angles=(p.angle,)))
            mask = build_mask(p.uid, pose, board.step, project.allow_hole_nesting)
        if not _commit(board, part, p.copy, mask, grid(p.x) - margin,
                       board.h + margin - grid(p.y) - mask.h):
            return None
        board.entries[-1] = p
    return board


def _reinsert(board, order, get_options, limit, hole_finder, scanner, pockets, kwargs, profile):
    for part, copy in order:
        options = get_options(part, board.step)
        if not options:
            return None
        hit = hole_finder(board, part, options) if hole_finder else None
        if (not hit or hit[1] + hit[0].w > limit) and pockets:
            hit = scanner(board, part, options, pockets, **kwargs)
        if not hit or hit[1] + hit[0].w > limit:
            # FastBoard.find_scored requires halo data built at construction.
            radius = getattr(board, "halo_radius", 0)
            if radius and hasattr(board, "find_scored"):
                hit = board.find_scored(options, dict(profile, radius=radius))
            else:
                hit = board.find(options, 1, max_skips=128, wedge_refine=True)
        if not hit or hit[1] + hit[0].w > limit or not _commit(board, part, copy, *hit):
            return None
    return board.entries


def lp_ruin_recreate_sheet(project, sheet_placements, fixed_keys, board_factory, get_options_fn,
                           *, hole_finder=None, pocket_extractor=None, pocket_scanner=None,
                           branch: int = 0) -> list[Placement] | None:
    """Remove a bottleneck cluster, collapse its skeleton and try two fill orders."""
    if isinstance(branch, bool) or branch not in (0, 1, 2, 3):
        raise ValueError(f"Unknown LP repack branch: {branch}")
    best, duals = lp_compact_sheet(project, sheet_placements, fixed_keys, return_duals=True)
    items = best or sheet_placements
    if not items or any(p.sheet != items[0].sheet for p in items):
        return None
    movable = [i for i, p in enumerate(items) if _key(p) not in fixed_keys]
    if len(movable) < 12:
        return best

    sheet = items[0].sheet
    parts = project.by_id()
    areas = {uid: outer_area(part) for uid, part in parts.items()}
    outer, parents = _geometry(project, items)
    bounds = sh.bounds(outer)
    pulled = _cluster(items, movable, parents, bounds, areas, duals, branch)
    if not pulled:
        return best
    kept = [p for i, p in enumerate(items) if i not in pulled]
    best_x = int(bounds[:, 2].max()) - grid(project.margin)
    best_score = score(project, Plan(project.revision, items))
    keys = set(map(_key, items))
    locks = {_key(p): p for p in sheet_placements if _key(p) in fixed_keys}
    widths = {(p.uid, p.angle): int(b[2] - b[0]) for p, b in zip(items, bounds)}

    def right_edge(entries):
        for p in entries:
            key = p.uid, p.angle
            if key not in widths:
                widths[key] = grid(max(x for x, _ in oriented(parts[p.uid], p.angle)))
        return max(grid(p.x) + widths[p.uid, p.angle] for p in entries) - grid(project.margin)

    collapsed = lp_compact_sheet(project, kept, fixed_keys, max_rounds=6)
    if collapsed and right_edge(collapsed) <= best_x:
        kept = collapsed
    skeleton = _board_with_kept(project, kept, sheet, parts, board_factory, get_options_fn)
    if skeleton is None:
        return best

    limit = min(skeleton.w, best_x)
    scanner = pocket_scanner or _scan_pockets
    pockets = list(pocket_extractor(skeleton, max_x=limit))[:24] if pocket_extractor else []
    kwargs = dict(max_x=limit)
    if pockets and _accepts_keyword(scanner, "pocket_bitmaps"):
        kwargs["pocket_bitmaps"] = _pocket_bitmaps(pockets)
    if not project.allow_hole_nesting:
        hole_finder = None
    profile = PROFILE_HOLED if project.allow_hole_nesting and any(
        p.holes for p in parts.values()) else PROFILE_SOLID
    instances, depth = [], {}
    for i in sorted(pulled):
        p = items[i]
        instances.append((parts[p.uid], p.copy))
        level = 0
        while i in parents and parents[i][0] in pulled:
            i = parents[i][0]
            level += 1
        depth[_key(p)] = level

    for mode in ("outer_area", "short_side"):
        board = (skeleton.clone() if hasattr(skeleton, "clone") else
                 _board_with_kept(project, kept, sheet, parts, board_factory, get_options_fn))
        if board is None:
            break
        order = sort_instances(instances, mode)
        order.sort(key=lambda pair: depth[pair[0].uid, pair[1]])
        raw = _reinsert(board, order, get_options_fn, limit, hole_finder, scanner,
                        pockets, kwargs, profile)
        if (not raw or len(raw) != len(items) or set(map(_key, raw)) != keys
                or any(p is not locks[_key(p)] for p in raw if _key(p) in locks)):
            continue
        polished = lp_compact_sheet(project, raw, fixed_keys, max_rounds=10)
        trial = polished if polished and right_edge(polished) <= limit else raw
        value = score(project, Plan(project.revision, trial))
        if (value < best_score and right_edge(trial) <= limit
                and (trial is polished or _valid(project, trial))):
            best, best_score = trial, value
            limit = right_edge(trial)
            kwargs["max_x"] = limit
    return best
