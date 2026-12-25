"""Independent checks of millimetre geometry and counts before preview/export."""

from collections import defaultdict
from math import isfinite
from pathlib import Path

from shapely import Polygon, STRtree

from .model import Plan, Project, material_polygon, world, world_holes


# Keep all GEOS operands in hundredths of a millimetre. In particular,
# subtracting fractional coordinates must not turn an exact 2 mm into 1.99.
_SCALE = 100
MAX_DIM_MM = 100_000.0
MAX_COUNT = 100_000


def valid_asset_name(name) -> bool:
    return (isinstance(name, str) and 0 < len(name) <= 255
            and "/" not in name and "\\" not in name and "\x00" not in name
            and name not in (".", "..") and Path(name).name == name)


def _on_grid(value):
    return (type(value) in (int, float) and isfinite(value)
            and abs(value - round(value, 2)) < 1e-10)


def _positive_count(value):
    return type(value) is int and value > 0


def _polygon(points):
    return Polygon([(round(x * _SCALE), round(y * _SCALE)) for x, y in points])


def validate_input(project: Project) -> list[str]:
    """Validate project parameters without requiring a plan or any parts."""
    errors = []
    if type(project.allow_hole_nesting) is not bool:
        errors.append("孔内套料选项必须是布尔值。")
    if not _positive_count(project.sheets):
        errors.append("可用板材张数必须是正整数。")
    elif project.sheets > MAX_COUNT:
        errors.append(f"可用板材张数不能超过 {MAX_COUNT} 张。")
    if not all(_on_grid(v) for v in (project.width, project.height,
                                    project.gap, project.margin)):
        errors.append("板材尺寸、边距和件距须为有效数值，精度为 0.01 mm。")
    elif min(project.width, project.height) <= 0:
        errors.append("板材宽度和高度必须大于 0。")
    elif min(project.margin, project.gap) < 0:
        errors.append("边距和件距不得小于 0。")
    elif 2 * project.margin >= min(project.width, project.height):
        errors.append("边距过大，板材没有可用区域。")
    elif max(project.width, project.height, project.gap, project.margin) > MAX_DIM_MM:
        errors.append(f"板材尺寸、边距和件距不能超过 {int(MAX_DIM_MM)} mm。")

    if any(not valid_asset_name(name) for name in project.assets):
        errors.append("工程素材名称无效，禁止包含路径分隔符或特殊字符。")

    seen = set()
    for part in project.parts:
        label = f"{part.name}（{part.uid}）"
        if not isinstance(part.uid, str) or not part.uid.strip() or part.uid in seen:
            errors.append(f"{label}：零件编号为空或重复。")
        else:
            seen.add(part.uid)
        if not _positive_count(part.qty):
            errors.append(f"{label}：数量必须是正整数。")
        elif part.qty > MAX_COUNT:
            errors.append(f"{label}：数量不能超过 {MAX_COUNT} 件。")
        allowed = (0, 90, 180, 270) if part.asset else range(360)
        if (not part.angles or any(type(a) is not int or a not in allowed for a in part.angles)
                or len(set(part.angles)) != len(part.angles)):
            choices = "0°、90°、180°、270°" if part.asset else "0°–359° 整数角度"
            errors.append(f"{label}：请至少选择一个旋转角度（{choices}），且不可重复。")
        if part.asset and not valid_asset_name(part.asset):
            errors.append(f"{label}：素材名称无效，禁止包含路径分隔符或特殊字符。")
        elif part.asset and not project.assets.get(part.asset):
            errors.append(f"{label}：缺少图片素材 {part.asset}。")
        if part.asset and part.fit not in ("contain", "cover"):
            errors.append(f"{label}：图片需要选择留白或裁切。")
        if not part.points or len(part.points) < 3:
            errors.append(f"{label}：轮廓至少需要三个顶点。")
            continue
        if any(not isinstance(p, (list, tuple)) or len(p) != 2
               or not all(_on_grid(v) for v in p) for p in part.points):
            errors.append(f"{label}：轮廓坐标无效或不在 0.01 mm 网格上。")
            continue
        if any(max(abs(p[0]), abs(p[1])) > MAX_DIM_MM for p in part.points):
            errors.append(f"{label}：轮廓坐标超出允许范围（最大 {int(MAX_DIM_MM)} mm）。")
            continue
        shape = _polygon(part.points)
        if not shape.is_valid or shape.area <= 0:
            errors.append(f"{label}：轮廓自交或塌缩，请检查原图。")
        elif shape.bounds[:2] != (0, 0):
            errors.append(f"{label}：轮廓的外接框左下角应为 (0, 0)。")
        if part.holes:
            if part.asset or any(len(r)<3 or any(len(p)!=2 or not all(_on_grid(v) for v in p)
                                                 for p in r) for r in part.holes):
                errors.append(f"{label}：孔轮廓坐标无效或位图中存在孔。")
                continue
            if any(max(abs(p[0]), abs(p[1])) > MAX_DIM_MM for r in part.holes for p in r):
                errors.append(f"{label}：内孔坐标超出允许范围（最大 {int(MAX_DIM_MM)} mm）。")
                continue
            holes = [_polygon(r) for r in part.holes]
            if (any(not h.is_valid or h.area<=0 or not shape.contains_properly(h) for h in holes)
                    or any(h.intersects(k) for i,h in enumerate(holes) for k in holes[:i])):
                errors.append(f"{label}：内孔越界、塌缩、相交或接触其他边界。")
    return errors


def _holes_valid_at_angle(part, item) -> bool:
    outer_poly = _polygon(world(part, item))
    if not outer_poly.is_valid or outer_poly.area <= 0:
        return False
    hole_polys = [_polygon(ring) for ring in world_holes(part, item)]
    for hp in hole_polys:
        if not hp.is_valid or hp.area <= 0 or not outer_poly.contains_properly(hp):
            return False
    if len(hole_polys) > 16:
        tree = STRtree(hole_polys)
        for i, hp in enumerate(hole_polys):
            if any(j > i for j in tree.query(hp, predicate="intersects")):
                return False
    else:
        for i in range(len(hole_polys)):
            for j in range(i + 1, len(hole_polys)):
                if hole_polys[i].intersects(hole_polys[j]):
                    return False
    return True


def _pair_errors(sheet, entries, gap):
    """Check candidate neighbours by true contour, including containment."""
    if len(entries) < 2:
        return
    shapes = [shape for _, shape in entries]
    tree = STRtree(shapes)
    limit = round(gap * _SCALE)
    for i, (label, shape) in enumerate(entries):
        for j in tree.query(shape, predicate="dwithin", distance=limit):
            if j <= i:
                continue
            other, polygon = entries[j]
            distance = shape.distance(polygon)
            pair = f"板 {sheet}：{label} 与 {other}"
            if distance == 0 and shape.relate_pattern(polygon, "T********"):
                yield f"{pair} 内部重叠。"
            elif distance < limit - 1e-9:  # GEOS round-off only, in 0.01 mm units.
                actual = distance / _SCALE
                value = f"{actual:.2f}" if round(actual, 2) < gap else f"{actual:.10g}"
                yield f"{pair} 净距不足：{value} < {gap:g} mm。"


def validate(project: Project, plan: Plan) -> list[str]:
    """Rebuild geometry from the original parts; never trust solver metrics."""
    errors = validate_input(project)
    if plan.revision != project.revision:
        errors.append("参数已变更，原方案已过期，请重新排样。")
    if errors:
        return errors

    parts = project.by_id()
    recorded = defaultdict(set)
    boards = defaultdict(list)
    margin = round(project.margin * _SCALE)
    right = round(project.width * _SCALE) - margin
    top = round(project.height * _SCALE) - margin
    for placed, records in ((True, plan.placements), (False, plan.unplaced)):
        for item in records:
            key = f"{item.uid}#{item.copy}"
            part = parts.get(item.uid)
            if part is None or not _positive_count(item.copy) or item.copy > part.qty:
                errors.append(f"{key}：零件或实例编号无效。")
                continue
            label = f"{part.name}（{key}）"
            if item.copy in recorded[item.uid]:
                errors.append(f"{label}：实例重复。")
                continue
            recorded[item.uid].add(item.copy)
            if not placed:
                if not isinstance(item.reason, str) or not item.reason.strip():
                    errors.append(f"{label}：缺少未排原因。")
                continue
            if not _positive_count(item.sheet) or item.sheet > project.sheets:
                errors.append(f"{label}：板号 {item.sheet} 无效。")
                continue
            if type(item.angle) is not int or item.angle not in part.angles:
                errors.append(f"{label}：不允许旋转到 {item.angle}°。")
                continue
            if not _on_grid(item.x) or not _on_grid(item.y):
                errors.append(f"{label}：摆放坐标无效或不在 0.01 mm 网格上。")
                continue
            if max(abs(item.x), abs(item.y)) > MAX_DIM_MM:
                errors.append(f"{label}：摆放坐标超出允许范围（最大 {int(MAX_DIM_MM)} mm）。")
                continue
            try:
                full_shape = material_polygon(part, item, allow_holes=True, scale=_SCALE)
            except ValueError as exc:
                errors.append(f"{label}：{exc}")
                continue
            if not full_shape.is_valid or full_shape.area <= 0:
                errors.append(f"{label}：旋转 {item.angle}° 后轮廓在 0.01 mm 网格上无效或塌缩。")
                continue
            if part.holes and item.angle % 90 != 0 and not _holes_valid_at_angle(part, item):
                errors.append(f"{label}：旋转 {item.angle}° 后轮廓在 0.01 mm 网格上无效或塌缩。")
                continue
            shape = full_shape if project.allow_hole_nesting else material_polygon(
                part, item, allow_holes=False, scale=_SCALE)
            if not shape.is_valid or shape.area <= 0:
                errors.append(f"{label}：旋转 {item.angle}° 后轮廓在 0.01 mm 网格上无效或塌缩。")
                continue
            x0, y0, x1, y1 = shape.bounds
            if min(x0, y0) < margin or x1 > right or y1 > top:
                errors.append(f"板 {item.sheet}：{label} 越界或未满足 {project.margin:g} mm 边距。")
            boards[item.sheet].append((label, shape))

    for part in project.parts:
        copies = recorded[part.uid]
        if len(copies) != part.qty:
            first = next(i for i in range(1, part.qty + 1) if i not in copies)
            errors.append(f"{part.name}（{part.uid}#{first}）：缺少实例记录，"
                          f"已记录 {len(copies)} / {part.qty} 件。")
    for sheet, entries in boards.items():
        errors.extend(_pair_errors(sheet, entries, project.gap))
    return errors


def _shapes(project, plan, sheet):
    parts = project.by_id()
    for item in plan.placements:
        if sheet is None or item.sheet == sheet:
            yield item.sheet, material_polygon(parts[item.uid], item,
                                               allow_holes=project.allow_hole_nesting, scale=_SCALE)


def metrics(project: Project, plan: Plan, sheet: int | None = None) -> dict:
    """Sum each occupied sheet's enclosing rectangle, not the stock boundary."""
    area = 0.0
    bounds = {}
    for index, shape in _shapes(project, plan, sheet):
        area += shape.area
        x0, y0, x1, y1 = shape.bounds
        if index in bounds:
            a, b, c, d = bounds[index]
            x0, y0, x1, y1 = min(a, x0), min(b, y0), max(c, x1), max(d, y1)
        bounds[index] = (x0, y0, x1, y1)
    # Material billing excludes holes regardless of the collision setting.
    if any(p.holes for p in project.parts):
        net = {p.uid: round(p.area*_SCALE**2*2)/2 for p in project.parts}
        area = sum(net[pl.uid] for pl in plan.placements if sheet is None or pl.sheet==sheet)
    box = sum((c - a) * (d - b) for a, b, c, d in bounds.values())
    total = len(bounds) * round(project.width * _SCALE) * round(project.height * _SCALE)
    return {
        "area": area / _SCALE**2, "box": box / _SCALE**2,
        "waste": (box - area) / _SCALE**2,
        "density": area / box if box else 0.0,
        "usage": area / total if total else 0.0,
        "sheets": len(bounds),
    }


def min_distance(project: Project, plan: Plan, sheet: int) -> float | None:
    """Return edge clearance in millimetres, undefined for fewer than two parts."""
    shapes = [shape for _, shape in _shapes(project, plan, sheet)]
    if len(shapes) < 2:
        return None
    tree = STRtree(shapes)
    # Exclusive nearest queries omit geometrically identical instances.
    if any(len(tree.query(s, predicate="intersects")) > 1 for s in shapes):
        return 0.0
    _, distances = tree.query_nearest(shapes, exclusive=True, all_matches=False,
                                      return_distance=True)
    raw = float(distances.min())
    limit = round(project.gap * _SCALE)
    if limit and abs(raw - limit) <= 1e-9:
        return float(project.gap)
    return raw / _SCALE
