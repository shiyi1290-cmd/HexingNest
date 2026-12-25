"""Repeated rectangular cells. Positions and dimensions use the 0.01 mm grid."""

from dataclasses import dataclass

from .model import Missing, Placement, Plan


@dataclass(frozen=True)
class Cell:
    width: int
    height: int
    # (dx, dy, permitted angle) from the lower left, for one or two real parts.
    members: tuple[tuple[int, int, int], ...]

    def expand(self, uid, first, sheet, x, y):
        for copy, (dx, dy, angle) in enumerate(self.members, first):
            yield Placement(uid, copy, sheet, (x + dx) / 100, (y + dy) / 100, angle)


def _bands(cells, width, height, gap, count):
    """Choose a split into two kinds of full columns, or two kinds of rows.

    Adding a gap to BOTH the pitch and stock span charges only internal gaps.
    For a fixed number of A bands the maximum number of B bands is known.
    """
    best = 0
    result = None
    for rows in (False, True):
        across, along = (height, width) if rows else (width, height)
        a, b = cells[0], cells[-1]
        aw, ah = (a.height, a.width) if rows else (a.width, a.height)
        bw, bh = (b.height, b.width) if rows else (b.width, b.height)
        na = (along + gap) // (ah + gap)
        nb = (along + gap) // (bh + gap)
        limit = min(count, (across + gap) // (aw + gap))
        for i in range(limit + 1 if a != b else 1):
            j = (across + gap - i * (aw + gap)) // (bw + gap)
            capacity = i * na + j * nb
            if capacity > best:
                best = capacity
                result = rows, ((a, i, na), (b, j, nb))
                if best >= count:
                    return result
    return result


def repeat_cells(project, part, cells, bounds, gap):
    """Tile one or two allowed cell shapes, stopping at the actual order size."""
    left, bottom, right, top = bounds
    size = len(cells[0].members)
    count = (part.qty + size - 1) // size
    pattern = _bands(cells, right - left, top - bottom, gap, count)
    if not pattern:
        return None
    rows, bands = pattern
    plan = Plan(project.revision)
    for sheet in range(1, project.sheets + 1):
        offset = 0
        for cell, n, per_band in bands:
            for _ in range(n):
                for k in range(per_band):
                    x = left + (k * (cell.width + gap) if rows else offset)
                    y = top - cell.height - (offset if rows else k * (cell.height + gap))
                    first = len(plan.placements) + 1
                    for entry in cell.expand(part.uid, first, sheet, x, y):
                        plan.placements.append(entry)
                        if len(plan.placements) == part.qty:
                            return plan
                offset += (cell.height if rows else cell.width) + gap
    plan.unplaced = [Missing(part.uid, n, "搜索范围内未找到可用位置")
                     for n in range(len(plan.placements) + 1, part.qty + 1)]
    return plan
