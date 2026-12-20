"""Geometry at the HTTP boundary. Layout coordinates always stay in Y-up mm."""

from collections import defaultdict
from dataclasses import asdict, replace
from urllib.parse import quote
from uuid import uuid4

from shapely import Polygon, STRtree

from nesting.model import Part, Plan, Project, rectangle, world, world_holes
from nesting.validation import metrics, min_distance, validate, validate_input


def check_input(project):
    errors = validate_input(project)
    if errors:
        raise ValueError("；".join(errors[:3]))


def parametric_part(kind, name, width, height, qty=1, angles=(0, 90, 180, 270),
                    hole_margin=None, arm_width=None, arm_height=None):
    w, h = width, height
    if min(w, h) <= 0:
        raise ValueError("零件宽度和高度必须大于 0。")
    points, holes = rectangle(w, h), []
    if kind == "l_shape":
        a = round(w / 2, 2) if arm_width is None else arm_width
        b = round(h / 2, 2) if arm_height is None else arm_height
        if not (0 < a < w and 0 < b < h):
            raise ValueError("L 形两臂尺寸须大于 0，且分别小于零件宽、高。")
        points = [(0, 0), (w, 0), (w, b), (a, b), (a, h), (0, h)]
    elif kind == "frame":
        m = round(min(w, h) / 5, 2) if hole_margin is None else hole_margin
        if not 0 < 2 * m < min(w, h):
            raise ValueError("框边宽度须大于 0，且小于短边的一半。")
        x, y = round(w - m, 2), round(h - m, 2)
        holes = [[(m, m), (x, m), (x, y), (m, y)]]
    elif kind != "rect":
        raise ValueError("仅支持矩形、L 形或矩形框。")
    part = Part(uuid4().hex[:12], name, points, qty, tuple(angles), holes=holes)
    check_input(Project(parts=[part]))
    return part


def _path(ring):
    return "M" + " ".join(f"{x:g},{y:g}" for x, y in ring) + "Z"


def part_detail(part):
    return dict(uid=part.uid, name=part.name, qty=part.qty, width=part.width,
                height=part.height, area=part.area, holes_count=len(part.holes),
                angles=part.angles, asset=part.asset, fit=part.fit,
                outer_svg_path=_path(part.points),
                holes_svg_paths=[_path(ring) for ring in part.holes])


def thumbnail_svg(project, plan=None):
    """A numeric-only, bounded SVG. Simplification never touches production geometry."""
    w, h = project.width, project.height
    rings = []
    if plan and plan.placements:
        sheet = min(item.sheet for item in plan.placements)
        parts = project.by_id()
        for item in plan.placements:
            if item.sheet == sheet:
                part = parts[item.uid]
                rings.append((world(part, item), world_holes(part, item)))
    elif project.parts:
        part = project.parts[0]
        w, h = part.width, part.height
        rings = [(part.points, part.holes)]

    head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:g} {h:g}">'
            f'<g transform="translate(0 {h:g}) scale(1 -1)" fill-rule="evenodd" '
            f'stroke="#164854" stroke-width="{max(w,h)/1200:g}">')
    colors = ("#34b5a4", "#77b3dc", "#87cec4", "#619bd1", "#e5b867")
    budget = 39500
    paths = []
    tolerance = max(w, h) / 440
    for i, (outer, holes) in enumerate(rings):
        # Reserve space for later parts rather than cutting off a dense sheet.
        share = budget // (len(rings) - i)
        if len(outer) > 12:
            simplified = Polygon(outer).simplify(tolerance)
            outer = list(simplified.exterior.coords)[:-1]
        def compact(points):
            return _path([(round(x, 1 if w < 400 else 0), round(y, 1 if h < 400 else 0))
                          for x, y in points])

        d = compact(outer)
        if len(d) + 30 > share and len(outer) > 4:
            x, y, r, t = Polygon(outer).bounds
            d = compact([(x, y), (r, y), (r, t), (x, t)])
        for ring in holes:
            if len(d) + 50 >= share:
                break
            hole = compact(ring)
            if len(d) + len(hole) + 30 <= share:
                d += hole
        path = f'<path fill="{colors[i % len(colors)]}" d="{d}"/>'
        if len(path) > budget:
            break
        paths.append(path)
        budget -= len(path)
    return head + "".join(paths) + "</g></svg>"


def material_cost(project, sheets, price):
    return round(sheets * (project.width / 1000) * (project.height / 1000) * price, 2)


def layout(project, plan, locks, unit_price_m2):
    parts = project.by_id()
    by_sheet = defaultdict(list)
    placements = []
    for item in plan.placements:
        part = parts[item.uid]
        outer, holes = world(part, item), world_holes(part, item)
        shell = Polygon(outer)
        row = dict(**vars(item), locked=(item.uid, item.copy) in locks, hole_nested=False,
                   outer=outer, holes=holes, bbox=list(shell.bounds))
        placements.append(row)
        by_sheet[item.sheet].append((item, row, shell))

    summary = metrics(project, plan)
    per_sheet, gaps = [], []
    for number, entries in sorted(by_sheet.items()):
        # validate() has already ruled out overlap with material. A contained
        # outer shell must therefore be inside a hole on this same sheet.
        shells = [entry[2] for entry in entries]
        if any(row["holes"] for _, row, _ in entries):
            tree = STRtree(shells)
            for i, (_, row, parent) in enumerate(entries):
                if row["holes"]:
                    for j in tree.query(parent, predicate="contains"):
                        if i != j:
                            entries[j][1]["hole_nested"] = True
        x, y, r, t = zip(*(row["bbox"] for _, row, _ in entries))
        subplan = Plan(plan.revision, [item for item, _, _ in entries])
        stats = summary if len(by_sheet) == 1 else metrics(project, subplan)
        gap = min_distance(project, subplan, number)
        if gap is not None:
            gaps.append(gap)
        per_sheet.append(dict(sheet=number, count=len(entries), density=stats["density"],
                              usage=stats["usage"], waste=stats["waste"],
                              right_free_mm=round(project.width - project.margin - max(r), 2),
                              min_gap_mm=gap, box_w=round(max(r) - min(x), 2),
                              box_h=round(max(t) - min(y), 2)))
    summary.update(min_gap_mm=min(gaps, default=None), placed=len(placements),
                   unplaced=len(plan.unplaced), hole_nested=sum(p["hole_nested"] for p in placements),
                   material_cost=material_cost(project, summary["sheets"], unit_price_m2))
    return summary, per_sheet, placements


def canvas_payload(project, plan, locks, plan_id, unit_price_m2, *, project_id=None,
                   current_revision=None):
    revision = project.revision if current_revision is None else current_revision
    stale = plan is not None and plan.revision != revision
    errors = validate(project, plan) if plan is not None else validate_input(project)
    if stale and not errors:
        errors = ["参数已变更，原方案已过期，请重新排样。"]
    display = plan or Plan(project.revision)
    known = project.by_id()
    if any(item.uid not in known for item in display.placements):
        display = Plan(project.revision)
    summary, per_sheet, placements = layout(project, display, locks, unit_price_m2)
    stock = dict(width=project.width, height=project.height, margin=project.margin,
                 gap=project.gap, sheets_limit=project.sheets,
                 allow_hole_nesting=project.allow_hole_nesting)
    base = f"/api/v1/projects/{project_id}/assets/"
    parts = {p.uid: dict(name=p.name, width=p.width, height=p.height, area=p.area,
                         holes_count=len(p.holes), fit=p.fit,
                         asset_url=base + quote(p.asset, safe="") if p.asset else None)
             for p in project.parts}
    return dict(project_id=project_id, plan_id=plan_id, revision=revision, stale=stale,
                stock=stock, valid=plan is not None and not errors, errors=errors,
                metrics=summary, per_sheet=per_sheet, parts=parts, placements=placements,
                unplaced=[asdict(item) for item in display.unplaced], locks=sorted(locks))


def transform_placement(project, plan, locks, *, uid, copy, x=None, y=None,
                        dx=None, dy=None, angle=None, sheet=None, lock_after=True):
    """Return a new plan and lock set. Never update the original placement in place."""
    if plan is None or plan.revision != project.revision:
        raise ValueError("请先生成或激活当前版本的排样方案。")
    key = (uid, copy)
    items = list(plan.placements)
    for index, old in enumerate(items):
        if (old.uid, old.copy) != key:
            continue
        part = project.by_id()[uid]
        if angle is not None and (type(angle) is not int or angle not in part.angles):
            raise ValueError(f"{part.name}：不允许旋转到 {angle}°。")
        items[index] = replace(old,
                               x=round((old.x if x is None else x) + (dx or 0), 2),
                               y=round((old.y if y is None else y) + (dy or 0), 2),
                               angle=old.angle if angle is None else angle,
                               sheet=old.sheet if sheet is None else sheet)
        break
    else:
        raise ValueError("当前方案中没有这个零件实例。")
    candidate = replace(plan, placements=items)
    errors = validate(project, candidate)
    if errors:
        raise ValueError("；".join(errors[:3]))
    updated = set(locks)
    if lock_after:
        updated.add(key)
    else:
        updated.discard(key)
    return candidate, updated
