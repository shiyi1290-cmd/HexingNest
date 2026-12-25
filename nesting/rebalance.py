"""Reassign the last two occupied sheets without spending the saved remnant."""
from dataclasses import replace

from .exchange_opt import relocate_spillover_chains
from .lp_compaction import lp_compact_sheet, press_box
from .model import Plan
from .remnant import _room, sheet_bounds
from .solver import grid, score
from .tail_opt import outer_area
from .validation import validate


def _key(p):
    return p.uid, p.copy


def _transfer(search, first, tail, pinned, step):
    """Free a few edge contacts by filling pockets inside the old tail box."""
    parts = search.parts
    board = search.board(tail[0].sheet, step, pad=.01)
    for p in tail:
        search.freeze(board, p)
    left, bottom, right, top = sheet_bounds(parts, tail)
    x0, y0, x1, y1 = sheet_bounds(parts, first)

    def area(p):
        return outer_area(parts[p.uid])

    def edge(p):
        mask = search.mask(step, p.uid, p.angle)
        x, y = grid(p.x), grid(p.y)
        return min(x-x0, y-y0, x1-x-mask.w, y1-y-mask.h), -area(p)

    movable = [p for p in first if _key(p) not in pinned]
    small = sorted(movable, key=area)[:100]
    moved = set()
    for p in sorted(small, key=edge):
        part = parts[p.uid]
        hit = board.find(search.options(part, step), 1, post_refine=False,
                         max_skips=128, wedge_refine=True)
        if hit:
            mask, u, v = hit
            x = search.margin + u
            y = search.margin + board.h - v - mask.h
            if left <= x <= right - mask.w and bottom <= y <= top - mask.h:
                board.commit(part, p.copy, *hit)
                moved.add(_key(p))
    return [p for p in first if _key(p) not in moved], board.entries


def _reverse_fill(search_type, project, narrow, first, tail, fixed, pinned, profiles, keep):
    """Pack the constrained sheet first; the wider one absorbs the residual."""
    i, j = first[0].sheet, tail[0].sheet
    parts = project.by_id()
    # Large anchors are temporary, unlike physical locks. Release them for
    # exchange and compression once both sheets have been constructed.
    movable = [p for p in first if _key(p) not in pinned]
    anchors = sorted(movable, key=lambda p: -outer_area(parts[p.uid]))[:keep]
    reserved = pinned.union(map(_key, anchors))
    order = [(parts[p.uid], p.copy) for p in first + tail if _key(p) not in reserved]
    back, front = profiles
    last = search_type(narrow, fixed)
    b, _, left = last.fill(j, back, back.ordered(order), {}, final=True)
    order = [(parts[uid], n) for uid, n in left]
    full = search_type(project, fixed + anchors)
    a, _, missing = full.fill(i, front, front.ordered(order), {}, final=True)
    if not a or not b or len(missing) > 6:
        return None
    if missing:
        sheets = {k: lp_compact_sheet(project, rows, pinned, max_rounds=8) or rows
                  for k, rows in ((i, a), (j, b))}
        sheets, left = relocate_spillover_chains(
            project, sheets, [(parts[u], n) for u, n in missing], pinned,
            target_sheets=[i, j], max_x_by_sheet={j: last.width}, max_rounds=2,
            first_step_mm=1.2, chain_step_mm=1.4, max_visited_uids=24,
            max_depth=5, donor_budget_ratio=2.6)
        if left:
            return None
        a, b = sheets[i], sheets[j]
    return [lp_compact_sheet(project, rows, pinned, max_rounds=10) or rows for rows in (a, b)]


def _candidate(search_type, project, first, tail, fixed, right, profiles, keep, cut):
    pinned = set(map(_key, fixed))
    # Width is just a search limit; keep the original height and Y-up origin.
    m = grid(project.margin)
    limit = right - grid(cut)
    if limit <= m:
        return None
    if cut:
        locks = [p for p in fixed if p.sheet == tail[0].sheet]
        if locks and sheet_bounds(project.by_id(), locks)[2] > limit:
            return None
    narrow = replace(project, width=(limit + m) / 100)
    if profiles:
        pair = _reverse_fill(search_type, project, narrow, first, tail, fixed, pinned,
                             profiles, keep)
    else:
        step = search_type(project).resolution(1050)
        pair = _transfer(search_type(narrow), first, tail, pinned, step)
    if not pair or not all(pair):
        return None
    a, b = pair
    return press_box(project, a, pinned) + press_box(project, b, pinned)


def _select(project, plan, first, tail, fixed, candidates):
    """Compare complete orders; a better sum cannot pay for a narrower strip."""
    parts = project.by_id()
    pair = {first[0].sheet, tail[0].sheet}
    prior = [p for p in plan.placements if p.sheet not in pair]
    expected = set(map(_key, first + tail))
    area, width = _room(project, parts, tail)
    original = score(project, plan)
    proposals = []
    for rows in candidates:
        if not rows or len(rows) != len(expected) or {p.sheet for p in rows} != pair:
            continue
        placed = {_key(p): p for p in rows}
        if placed.keys() != expected or any(placed[_key(p)] != p for p in fixed):
            continue
        end = [p for p in rows if p.sheet == tail[0].sheet]
        new_area, new_width = _room(project, parts, end)
        if new_area < area or new_width < width:
            continue
        trial = Plan(plan.revision, prior + rows)
        rank = score(project, trial)
        if rank < original:
            proposals.append(((rank, -new_area, -new_width), trial))
    for _, trial in sorted(proposals, key=lambda item: item[0]):
        if not validate(project, trial):
            return trial
    return plan


def rebalance(project, plan, fixed, run, search_type, coarse, fine):
    """One bounded portfolio, collected in submission order even in parallel."""
    if plan.unplaced:
        return plan
    used = sorted({p.sheet for p in plan.placements})
    if len(used) < 2:
        return plan
    i, j = used[-2:]
    first = [p for p in plan.placements if p.sheet == i]
    tail = [p for p in plan.placements if p.sheet == j]
    locks = [p for p in fixed if p.sheet in (i, j)]
    if len(first) + len(tail) == len(locks):
        return plan
    right = sheet_bounds(project.by_id(), tail)[2]
    # (tail profile, earlier profile), temporary anchors, extra strip in mm.
    variants = [(None, 0, 0), ((coarse, coarse), 0, 0), ((coarse, fine), 0, 0),
                ((fine, coarse), 0, 0), ((fine, fine), 0, 15),
                ((fine, coarse), 4, 0), ((fine, fine), 4, 0), ((fine, fine), 8, 0)]
    batch = [(search_type, project, first, tail, locks, right, *v) for v in variants]
    return _select(project, plan, first, tail, locks, run(_candidate, batch))
