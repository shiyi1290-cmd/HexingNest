"""Local placement proposals. Only validation.validate can approve a plan."""

from dataclasses import replace
from math import ceil, hypot, isfinite, sqrt

import numpy as np
from shapely import Polygon, STRtree, box, contains_xy, distance
from shapely.affinity import translate

from nesting.model import material_polygon, oriented_contours

SCALE = 100
_DIRECTIONS = [(i, j) for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j]


def _part_poly_relevant(part, item, short_side, allow_holes):
    """Keep all holes that could contain the moving outline in this orientation."""
    outer, holes = oriented_contours(part, item.angle)

    def grid(ring):
        return [(round((x + item.x) * SCALE), round((y + item.y) * SCALE)) for x, y in ring]

    relevant = []
    if allow_holes:
        for ring in holes:
            points = grid(ring)
            x, y = zip(*points)
            if min(max(x) - min(x), max(y) - min(y)) >= short_side:
                relevant.append(points)
    return Polygon(grid(outer), relevant)


def _neighbors(project, plan, target, sheet, window, short_side):
    parts = project.by_id()
    items, bounds = [], []
    for item in plan.placements:
        if item.sheet != sheet or (item.uid, item.copy) == (target.uid, target.copy):
            continue
        part = parts[item.uid]
        w, h = part.width, part.height
        if item.angle % 90:
            w = h = hypot(w, h)  # conservative for non-orthogonal rotations
        elif item.angle % 180:
            w, h = h, w
        x, y = round(item.x * SCALE), round(item.y * SCALE)
        bounds.append(box(x, y, x + ceil(w * SCALE), y + ceil(h * SCALE)))
        items.append(item)
    return [_part_poly_relevant(parts[items[i].uid], items[i], short_side,
                                project.allow_hole_nesting)
            for i in STRtree(bounds).query(window)]


def _valleys(moving, obstacles, limit, center, radius, inside):
    """Valid cross-correlation only: no circular wrap in the searched subarray."""
    cx, cy = center
    n = int(radius // SCALE)
    span = 2 * n + 1
    _, _, w, h = moving.bounds
    width, height = ceil(w / SCALE), ceil(h / SCALE)
    shape = height + 2 * n, width + 2 * n
    # A giant custom stock must not cause an unbounded FFT allocation.
    if shape[0] * shape[1] > 4_000_000:
        return
    xs = (np.arange(shape[1]) + 0.5) * SCALE
    ys = (np.arange(shape[0]) + 0.5) * SCALE
    mask = contains_xy(Polygon(moving.exterior), xs[:width], ys[:height, None])
    xs += cx - n * SCALE
    ys += cy - n * SCALE
    board = np.zeros(shape, dtype=bool)
    padding = max(0, limit - 0.8 * SCALE)
    for obstacle in obstacles:
        poly = obstacle.buffer(padding) if padding else obstacle
        a, b, c, d = poly.bounds
        cols = slice(*xs.searchsorted([a, c]))
        rows = slice(*ys.searchsorted([b, d]))
        board[rows, cols] |= contains_xy(poly, xs[cols], ys[rows, None])
    kernel = np.fft.rfft2(mask, s=shape, axes=(0, 1))
    overlap = np.fft.irfft2(np.fft.rfft2(board) * kernel.conj(), s=shape, axes=(0, 1))
    scores = np.rint(overlap[:span, :span])
    j, i = np.indices(scores.shape) - n
    taken = []
    for index in np.lexsort(((i*i + j*j).ravel(), scores.ravel())):
        x = cx + int(i.flat[index]) * SCALE
        y = cy + int(j.flat[index]) * SCALE
        if inside(x, y) and all(hypot(x-a, y-b) >= 2 * SCALE for a, b in taken):
            yield x, y
            taken.append((x, y))
            if len(taken) == 6:
                return


def find_nearest_valid_position(project, plan, target_item, target_x, target_y, angle, sheet,
                                *, radius=None) -> tuple[float, float, bool] | None:
    """Search on the validator's 0.01 mm grid, measuring radius from the drop."""
    if not all(isfinite(v) for v in (target_x, target_y)) or not 1 <= sheet <= project.sheets:
        return None
    part = project.by_id()[target_item.uid]
    origin = replace(target_item, x=0, y=0, angle=angle)
    moving = material_polygon(part, origin, allow_holes=project.allow_hole_nesting, scale=SCALE)
    if not moving.is_valid or moving.area <= 0:
        return None
    _, _, pw, ph = moving.bounds
    if radius is None:
        radius = min(max(30.0, max(pw, ph) / SCALE * 0.7), 85.0)
    radius *= SCALE
    margin = round(project.margin * SCALE)
    xmax = round(project.width * SCALE) - margin - int(pw)
    ymax = round(project.height * SCALE) - margin - int(ph)
    if xmax < margin or ymax < margin:
        return None
    # Distinguish a small margin miss from deliberately dropping off the board.
    if not (-4 <= target_x <= project.width + 4 and -4 <= target_y <= project.height + 4):
        return None
    tx, ty = round(round(target_x, 2) * SCALE), round(round(target_y, 2) * SCALE)
    cx = min(max(tx, margin), xmax)
    cy = min(max(ty, margin), ymax)

    def inside(x, y):
        return (margin <= x <= xmax and margin <= y <= ymax
                and hypot(x - tx, y - ty) <= radius)

    if not inside(cx, cy):
        return None
    limit = round(project.gap * SCALE)
    pad = radius + limit + 4 * SCALE
    window = box(cx - pad, cy - pad, cx + pw + pad, cy + ph + pad)
    obstacles = _neighbors(project, plan, target_item, sheet, window, min(pw, ph))
    tree = STRtree(obstacles)
    cache = {}

    def exact_violation(x, y):
        if not inside(x, y):
            return float("inf")
        if (x, y) in cache:
            return cache[x, y]
        candidate = translate(moving, xoff=x, yoff=y)
        nearby = tree.geometries[tree.query(box(x-limit, y-limit, x+pw+limit, y+ph+limit))]
        score = 0.0
        for other, d in zip(nearby, distance(candidate, nearby)):
            if d < limit - 1e-9:
                score += float(limit - d)
            if d == 0:
                # Distance alone is flat throughout an overlap. Its area gives
                # the search a gradient even when the requested gap is zero.
                score += sqrt(candidate.intersection(other).area)
        cache[x, y] = score
        return score

    if exact_violation(cx, cy) == 0:
        return cx / SCALE, cy / SCALE, (cx, cy) != (tx, ty)

    def refine(x, y, step):
        score = exact_violation(x, y)
        while step and score:
            for _ in range(10):
                trials = [(x + i * step, y + j * step) for i, j in _DIRECTIONS]
                best = min((exact_violation(a, b), hypot(a - cx, b - cy), a, b)
                           for a, b in trials)
                if best[0] >= score:
                    break
                score, _, x, y = best
                if not score:
                    return x, y
            step = step // 2 if step != 3 else 2
        return None if score else (x, y)

    def pull_back(point):
        bx, by = point
        low, high = 0.0, 1.0
        for _ in range(7):
            mid = (low + high) / 2
            x = round(cx + (point[0] - cx) * mid)
            y = round(cy + (point[1] - cy) * mid)
            if exact_violation(x, y) == 0:
                bx, by, high = x, y, mid
            else:
                low = mid
        # Seven bisections can still leave several grid ticks on a long
        # slide. Finish only that last interval, nearest to the drop first.
        length = max(abs(point[0] - cx), abs(point[1] - cy))
        for tick in range(int(low * length) + 1, ceil(high * length)):
            x = cx + round((point[0] - cx) * tick / length)
            y = cy + round((point[1] - cy) * tick / length)
            if exact_violation(x, y) == 0:
                return x, y
        return bx, by

    point = refine(cx, cy, 200)
    if point is not None:
        bx, by = pull_back(point)
    else:
        valid = []
        for x, y in _valleys(moving, obstacles, limit, (cx, cy), radius, inside):
            point = refine(x, y, 150)
            if point is not None:
                valid.append(pull_back(point))
        # A sub-grid exact fit can disappear entirely in a 1 mm raster.
        if target_item.sheet == sheet and target_item.angle == angle:
            old = round(target_item.x * SCALE), round(target_item.y * SCALE)
            if exact_violation(*old) == 0:
                valid.append(pull_back(old))
        if not valid:
            return None
        bx, by = min(valid, key=lambda p: hypot(p[0]-tx, p[1]-ty))
    return bx / SCALE, by / SCALE, True
