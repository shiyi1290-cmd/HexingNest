"""Geometry at the HTTP boundary. Layout coordinates always stay in Y-up mm."""

from collections import defaultdict
from dataclasses import asdict, replace
from math import hypot
from urllib.parse import quote
from uuid import uuid4

from shapely import Polygon, STRtree, distance

from nesting.model import Part, Plan, Project, oriented_contours, rectangle, world, world_holes
from nesting.validation import MAX_DIM_MM, validate, validate_input

from .snap import SCALE, find_nearest_valid_position


def check_input(project):
    errors = validate_input(project)
    if errors:
        raise ValueError("；".join(errors[:3]))


def parametric_part(kind, name, width, height, qty=1, angles=(0, 90, 180, 270),
                    hole_margin=None, arm_width=None, arm_height=None):
    w, h = width, height
    if min(w, h) <= 0:
        raise ValueError("零件宽度和高度必须大于 0。")
    if max(w, h) > MAX_DIM_MM:
        raise ValueError(f"零件尺寸不能超过 {int(MAX_DIM_MM)} mm。")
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


def _statistics(area, box, stock_area, sheets):
    total = sheets * stock_area
    return dict(area=area / SCALE**2, box=box / SCALE**2, waste=(box - area) / SCALE**2,
                density=area / box if box else 0.0, usage=area / total if total else 0.0,
                sheets=sheets)


def _min_distance(shapes, gap):
    """Same exclusive-nearest and integer-grid tolerance as validation.min_distance."""
    if len(shapes) < 2:
        return None
    tree = STRtree(shapes)
    limit = round(gap * SCALE)
    # Dense layouts usually have a pair within one grid unit of the gap.
    # If one exists, no excluded pair can improve that exact minimum. This
    # also catches identical shapes excluded by query_nearest(exclusive=True).
    i, j = tree.query(shapes, predicate="dwithin", distance=limit + 1)
    pairs = i < j
    if pairs.any():
        distances = distance(tree.geometries[i[pairs]], tree.geometries[j[pairs]])
    else:
        _, distances = tree.query_nearest(shapes, exclusive=True, all_matches=False,
                                          return_distance=True)
    raw = float(distances.min())
    return float(gap) if limit and abs(raw - limit) <= 1e-9 else raw / SCALE


def _contours(part, item):
    outer, holes = oriented_contours(part, item.angle)

    def place(ring):
        return [(round(x + item.x, 2), round(y + item.y, 2)) for x, y in ring]

    return place(outer), [place(ring) for ring in holes]


def _grid(ring):
    return [(round(x * SCALE), round(y * SCALE)) for x, y in ring]


def layout(project, plan, locks, unit_price_m2):
    parts = project.by_id()
    net = ({p.uid: round(p.area * SCALE**2 * 2) / 2 for p in project.parts}
           if any(p.holes for p in project.parts) else {})
    stock_area = round(project.width * SCALE) * round(project.height * SCALE)
    by_sheet = defaultdict(list)
    placements = []
    total_area = 0.0
    for item in plan.placements:
        part = parts[item.uid]
        outer, holes = _contours(part, item)
        boundary = _grid(outer)
        shell = Polygon(boundary)
        shape = (Polygon(boundary, [_grid(h) for h in holes])
                 if holes and project.allow_hole_nesting else shell)
        area = net[item.uid] if net else shape.area
        total_area += area
        row = dict(**vars(item), locked=(item.uid, item.copy) in locks, hole_nested=False,
                   outer=outer, holes=holes, bbox=[v / SCALE for v in shell.bounds])
        placements.append(row)
        by_sheet[item.sheet].append((row, shell, shape, area))

    total_box = 0
    per_sheet, gaps = [], []
    for number, entries in sorted(by_sheet.items()):
        # validate() has already ruled out overlap with material. A contained
        # outer shell must therefore be inside a hole on this same sheet.
        rows, shells, shapes, areas = zip(*entries)
        if any(row["holes"] for row in rows):
            tree = STRtree(shells)
            for i, (row, parent) in enumerate(zip(rows, shells)):
                if row["holes"]:
                    for j in tree.query(parent, predicate="contains"):
                        if i != j:
                            rows[j]["hole_nested"] = True
        x, y, r, t = zip(*(row["bbox"] for row in rows))
        box = round((max(r) - min(x)) * SCALE) * round((max(t) - min(y)) * SCALE)
        total_box += box
        stats = _statistics(sum(areas), box, stock_area, 1)
        gap = _min_distance(shapes, project.gap)
        if gap is not None:
            gaps.append(gap)
        per_sheet.append(dict(sheet=number, count=len(entries), density=stats["density"],
                              usage=stats["usage"], waste=stats["waste"],
                              right_free_mm=round(project.width - project.margin - max(r), 2),
                              min_gap_mm=gap, box_w=round(max(r) - min(x), 2),
                              box_h=round(max(t) - min(y), 2)))
    summary = _statistics(total_area, total_box, stock_area, len(by_sheet))
    summary.update(min_gap_mm=min(gaps, default=None), placed=len(placements),
                   unplaced=len(plan.unplaced), hole_nested=sum(p["hole_nested"] for p in placements),
                   material_cost=material_cost(project, summary["sheets"], unit_price_m2))
    return summary, per_sheet, placements


def canvas_payload(project, plan, locks, plan_id, unit_price_m2, *, project_id=None,
                   current_revision=None, prevalidated_errors=None):
    revision = project.revision if current_revision is None else current_revision
    stale = plan is not None and plan.revision != revision
    if prevalidated_errors is None:
        errors = validate(project, plan) if plan is not None else validate_input(project)
    else:
        errors = list(prevalidated_errors)
    if stale and not errors:
        errors = ["参数已变更，原方案已过期，请重新排样。"]
    display = plan or Plan(project.revision)
    known = project.by_id()
    if any(item.uid not in known for item in display.placements):
        display = Plan(project.revision)
    summary, per_sheet, placements = layout(project, display, locks, unit_price_m2)
    stock = dict(width=project.width, height=project.height, margin=project.margin,
                 gap=project.gap, sheets_limit=project.sheets,
                 allow_hole_nesting=project.allow_hole_nesting,
                 unit_price_m2=unit_price_m2)
    base = f"/api/v1/projects/{project_id}/assets/"
    parts = {p.uid: dict(name=p.name, width=p.width, height=p.height, area=p.area,
                         holes_count=len(p.holes), fit=p.fit,
                         asset_url=base + quote(p.asset, safe="") if p.asset else None)
             for p in project.parts}
    return dict(project_id=project_id, plan_id=plan_id, revision=revision, stale=stale,
                stock=stock, valid=plan is not None and not errors, errors=errors,
                metrics=summary, per_sheet=per_sheet, parts=parts, placements=placements,
                unplaced=[asdict(item) for item in display.unplaced], locks=sorted(locks))


def transform_placement_with_meta(project, plan, locks, *, uid, copy, x=None, y=None,
                                  dx=None, dy=None, angle=None, sheet=None, lock_after=None,
                                  snap=False, snap_radius=None) -> tuple[Plan, set, dict]:
    """Return a new plan and lock set. Never update the original placement in place."""
    if plan is None or plan.revision != project.revision:
        raise ValueError("请先生成或激活当前版本的排样方案。")
    key = (uid, copy)
    items = list(plan.placements)
    for index, old in enumerate(items):
        if (old.uid, old.copy) != key:
            continue
        if key in locks:
            raise ValueError("该零件已锁定，请先解锁后再调整位置或角度。")
        part = project.by_id()[uid]
        if angle is not None and (type(angle) is not int or angle not in part.angles):
            raise ValueError(f"{part.name}：不允许旋转到 {angle}°。")
        tx = round((old.x if x is None else x) + (dx or 0), 2)
        ty = round((old.y if y is None else y) + (dy or 0), 2)
        angle = old.angle if angle is None else angle
        sheet = old.sheet if sheet is None else sheet
        bx, by, snapped = tx, ty, False
        if snap:
            result = find_nearest_valid_position(project, plan, old, tx, ty, angle, sheet,
                                                 radius=snap_radius)
            if result is None:
                raise ValueError("落点越界或附近没有满足边距和件距的空位。")
            bx, by, snapped = result
        items[index] = replace(old, x=bx, y=by, angle=angle, sheet=sheet)
        break
    else:
        raise ValueError("当前方案中没有这个零件实例。")
    candidate = replace(plan, placements=items)
    errors = validate(project, candidate)
    if errors:
        raise ValueError("；".join(errors[:3]))
    updated = set(locks)
    if lock_after is True:
        updated.add(key)
    elif lock_after is False:
        updated.discard(key)
    if not updated <= {(p.uid, p.copy) for p in items}:
        raise ValueError("锁定件与当前版面不一致。")
    return candidate, updated, dict(snapped=snapped, snapped_shift_mm=round(hypot(bx - tx, by - ty), 2))


def transform_placement(project, plan, locks, **kwargs):
    candidate, updated, _ = transform_placement_with_meta(project, plan, locks, **kwargs)
    return candidate, updated
