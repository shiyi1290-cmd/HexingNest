"""Keep a usable, straight-cut remnant on the last occupied sheet."""

from .model import Plan, oriented
from .solver import grid, score
from .validation import validate


def _key(p):
    return p.uid, p.copy


def sheet_bounds(parts, rows):
    """World-space bounds of one occupied sheet in centi-mm."""
    left = right = grid(rows[0].x)
    bottom = top = grid(rows[0].y)
    sizes = {}
    for p in rows:
        key = p.uid, p.angle
        if key not in sizes:
            xs, ys = zip(*oriented(parts[p.uid], p.angle))
            sizes[key] = grid(max(xs)), grid(max(ys))
        dx, dy = sizes[key]
        x, y = grid(p.x), grid(p.y)
        left, bottom = min(left, x), min(bottom, y)
        right, top = max(right, x + dx), max(top, y + dy)
    return left, bottom, right, top


def _room(project, parts, rows):
    """Full-span clear strips, in grid units, excluding both margins and gap."""
    m, g = grid(project.margin), grid(project.gap)
    w, h = grid(project.width) - 2*m, grid(project.height) - 2*m
    left, bottom, right, top = sheet_bounds(parts, rows)
    width = max(0, w + m - right - g)
    area = max(width*h, (left-m-g)*h, (bottom-m-g)*w, (h+m-top-g)*w)
    return area, width


def repack_edge(search, rows, locked, count, scale):
    """Leave the interior in place. Rebuild the right fringe with three search variants."""
    sheet = rows[0].sheet
    board = search.board(sheet, search.resolution(scale), pad=.01)
    parts = search.parts

    def width(p):
        return search.mask(board.step, p.uid, p.angle).w

    movable = [p for p in rows if _key(p) not in locked]
    movable.sort(key=lambda p: (-(grid(p.x) + width(p)), p.y))
    pulled = movable[:count]
    if not pulled:
        return None
    for p in movable[count:]:
        search.freeze(board, p)
    for p in rows:
        if _key(p) in locked:
            search.freeze(board, p)

    by_x = sorted(pulled, key=lambda p: (p.x, p.y))
    by_width = sorted(pulled, key=lambda p: -width(p))
    best = None
    for order, strategy in ((by_x, 1), (by_x, 0), (by_width, 1)):
        trial = board.clone()
        for p in order:
            part = parts[p.uid]
            hit = trial.find(search.bulk(part, trial.step), strategy, post_refine=False,
                             max_skips=128, wedge_refine=True)
            if not hit or (best is not None and hit[1] + hit[0].w >= best.x_end):
                break
            trial.commit(part, p.copy, *hit)
        else:
            if best is None or trial.x_end < best.x_end:
                best = trial
    return best.entries if best is not None else None


def finish_remnant(project, plan, fixed, run, worker):
    """Never trade a part, an earlier sheet, a lock or internal waste for a strip."""
    if plan.unplaced or not plan.placements:
        return plan
    last = max(p.sheet for p in plan.placements)
    tail = [p for p in plan.placements if p.sheet == last]
    if len(tail) == len(plan.placements) or len(tail) < 12:
        return plan
    parts = project.by_id()
    locks = {_key(p): p for p in fixed if p.sheet == last}
    target = {_key(p) for p in tail}
    if target == locks.keys():
        return plan
    prior = [p for p in plan.placements if p.sheet != last]
    area, width = _room(project, parts, tail)
    original = score(project, plan)
    # A translation-only pass and two bounded reconstructions use the same
    # worker pool as the main search. Collect in fixed order, not finish order.
    branches = ((0, 0), (14, 1400), (24, 1500))
    batch = [(project, tail, set(locks), n, scale) for n, scale in branches]
    proposals = []
    for rows in run(worker, batch):
        if not rows or len(rows) != len(tail) or any(p.sheet != last for p in rows):
            continue
        placed = {_key(p): p for p in rows}
        if placed.keys() != target or any(placed[k] != p for k, p in locks.items()):
            continue
        new_area, new_width = _room(project, parts, rows)
        if new_area <= area or new_width <= width:
            continue
        trial = Plan(plan.revision, prior + rows)
        rank = score(project, trial)
        if rank <= original:
            proposals.append(((-new_area, rank), trial))
    for _, candidate in sorted(proposals, key=lambda pair: pair[0]):
        if not validate(project, candidate):
            return candidate
    return plan
