"""图纸导入与 1:1 图纸导出。

本模块只负责文件格式适配。所有几何坐标都使用毫米，原点在板材左下角，
轮廓点按逆时针（或文件本身提供的顺序）保存；界面和排样引擎可直接复用
``Part``、``Placement`` 和 ``Plan``。
"""
from __future__ import annotations

import io
import math
import re
import uuid
import base64
from collections import defaultdict
from pathlib import Path
from typing import Mapping, NamedTuple, Sequence

from defusedxml import ElementTree as ET
from PIL import Image, ImageOps
from shapely import Polygon, STRtree

from .model import Part, Project, Plan, Placement, normalize, world, world_holes
from .validation import MAX_DIM_MM


class NeedSize(ValueError):
    """位图或无单位矢量需要用户确认实际尺寸。"""

    def __init__(self, message: str = "请输入图纸的实际尺寸", ratio: float | None = None):
        super().__init__(message)
        self.ratio = ratio


class DrawingImportError(ValueError):
    """文件能够读取，但不包含首版支持的有效二维轮廓。"""


_UNIT_TO_MM = {
    "mm": 1.0,
    "millimeter": 1.0,
    "millimeters": 1.0,
    "cm": 10.0,
    "centimeter": 10.0,
    "centimeters": 10.0,
    "in": 25.4,
    "inch": 25.4,
    "inches": 25.4,
    "pt": 25.4 / 72.0,
    "pc": 25.4 / 6.0,
    "px": 25.4 / 96.0,
}


_MAX_RAW_COORD = 1e12
_MAX_SVG_DEPTH = 128


def _check_finite_point(x: float, y: float, message: str = "轮廓坐标无效或超出允许范围") -> None:
    if not (math.isfinite(x) and math.isfinite(y)) or max(abs(x), abs(y)) > _MAX_RAW_COORD:
        raise DrawingImportError(message)


def _asset_key(path: Path) -> str:
    """每次导入产生独立键，避免同名文件合并工程时互相覆盖。"""
    return f"{path.stem}-{uuid.uuid4().hex[:8]}{path.suffix.lower()}"


def _new_part(name: str, points: Sequence[tuple[float, float]], *, qty: int = 1,
              angles: Sequence[int] = (0, 90, 180, 270), asset: str = "", fit: str = "contain") -> Part:
    raw = [(float(x), float(y)) for x, y in points]
    for x, y in raw:
        _check_finite_point(x, y, f"轮廓“{name}”坐标无效或超出允许范围")
    pts = normalize(raw)
    if pts and (max(x for x, _ in pts) > MAX_DIM_MM or max(y for _, y in pts) > MAX_DIM_MM):
        raise DrawingImportError(f"轮廓“{name}”尺寸超过允许上限（{int(MAX_DIM_MM)} mm），请核对图纸单位。")
    if len(pts) < 3 or not Polygon(pts).is_valid or len(set(pts)) != len(pts):
        raise DrawingImportError(f"轮廓“{name}”自交、重复或在 0.01 mm 网格上塌缩")
    return Part(uuid.uuid4().hex[:10], name, pts, qty, tuple(angles), asset, fit)


def _group_rings(shapes, allow_holes=False):
    """Assign each inner contour to its unique outer ring using world coordinates."""
    polygons = []
    for index,(_,points) in enumerate(shapes,1):
        if len(points)<3 or not (polygon := Polygon(points)).is_valid:
            raise DrawingImportError(f"轮廓 {index} 自交、重复或在 0.01 mm 网格上塌缩")
        polygons.append(polygon)
    tree = STRtree(polygons)
    parents = {}
    holes = defaultdict(list)
    touching = []
    for i,poly in enumerate(polygons):
        for j in tree.query(poly,predicate="intersects"):
            if i>=j:
                continue
            other = polygons[j]
            if poly.contains_properly(other) or other.contains_properly(poly):
                if not allow_holes:
                    raise DrawingImportError(f"SVG 轮廓 {i+1} 与 {j+1} 嵌套。内孔和外轮廓须写在同一个 evenodd 路径内。")
                parent,child = (i,int(j)) if poly.area>other.area else (int(j),i)
                if child in parents or parent in parents or child in holes:
                    raise DrawingImportError(f"轮廓 {i+1} 与 {j+1} 存在多层嵌套，请拆分图纸。")
                parents[child] = parent
                holes[parent].append(child)
                continue
            if poly.relate_pattern(other,"T********"):
                raise DrawingImportError(f"轮廓 {i+1} 与 {j+1} 交叠、重合或内孔接触外边界，请检查原始图纸。")
            touching.append((i,int(j)))
    for i,j in touching:
        if i in parents or j in parents:
            raise DrawingImportError(f"轮廓 {i+1} 与 {j+1} 的内孔边界接触，无法确定下料轮廓。")
    groups = []
    for i,(_,points) in enumerate(shapes):
        if i in parents:
            continue
        rings = [shapes[j][1] for j in sorted(holes[i])]
        if rings and not Polygon(points,rings).is_valid:
            raise DrawingImportError(f"轮廓 {i+1} 的内孔相交，无法确定下料轮廓。")
        groups.append((points,rings))
    return groups


def _checked_ring(points, index):
    if len(points) < 3 or len(set(points)) != len(points) or not (poly := Polygon(points)).is_valid:
        raise DrawingImportError(f"轮廓 {index} 自交、重复或在 0.01 mm 网格上塌缩")
    return poly


def _validate_materials(groups, *, svg=False):
    outers, materials = [], []
    for i, (points, holes) in enumerate(groups, 1):
        outer = _checked_ring(points, i)
        material = Polygon(points, holes) if holes else outer
        if not material.is_valid:
            raise DrawingImportError(f"轮廓 {i} 的内孔无效。")
        outers.append(outer)
        materials.append(material)
    tree = STRtree(materials)
    for i, material in enumerate(materials):
        for j in tree.query(material, predicate="intersects"):
            if i >= j:
                continue
            if svg:
                for parent, child in ((i, j), (j, i)):
                    if (outers[parent].contains_properly(outers[child])
                            and not any(Polygon(h).covers(outers[child])
                                        for h in groups[parent][1])):
                        raise DrawingImportError(f"SVG 轮廓 {i+1} 与 {j+1} 嵌套。内孔和外轮廓须写在同一个 evenodd 路径内。")
            if material.relate_pattern(materials[j], "T********"):
                raise DrawingImportError(f"轮廓 {i+1} 与 {j+1} 交叠或重合。")


def _sheet_groups(outlines, layers):
    polygons = [_checked_ring(points, index) for index, points in outlines]
    outer_ids = [i for i, layer in enumerate(layers) if layer.startswith("SHEET_")]
    tree = STRtree([polygons[i] for i in outer_ids])
    assigned = defaultdict(list)
    for i, layer in enumerate(layers):
        if not layer.startswith("HOLES_"):
            continue
        sheet = "SHEET_" + layer[6:]
        parents = [outer_ids[k] for k in tree.query(polygons[i])
                   if layers[outer_ids[k]] == sheet
                   and polygons[outer_ids[k]].contains_properly(polygons[i])]
        if not parents:
            raise DrawingImportError(f"DXF 内孔 {i+1} 未严格位于同板外轮廓内部。")
        parent = min(parents, key=lambda j: polygons[j].area)
        if any(polygons[i].intersects(polygons[j]) for j in assigned[parent]):
            raise DrawingImportError(f"DXF 内孔 {i+1} 与同一零件的其他内孔相交或接触。")
        assigned[parent].append(i)
    groups = [(outlines[i][1], [outlines[j][1] for j in assigned[i]]) for i in outer_ids]
    _validate_materials(groups)
    return groups


def _parse_length(value: str | None, *, default_unit: str | None = None) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    m = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)", text)
    if not m:
        raise DrawingImportError(f"无法解析尺寸“{value}”")
    number = float(m.group(1))
    unit = (m.group(2) or default_unit or "px").lower()
    if unit == "%":
        raise NeedSize("SVG 使用百分比尺寸，请补充实际尺寸")
    factor = _UNIT_TO_MM.get(unit)
    if factor is None:
        raise DrawingImportError(f"不支持的尺寸单位“{unit}”")
    result = number * factor
    if not math.isfinite(result) or abs(result) > MAX_DIM_MM:
        raise DrawingImportError(f"尺寸“{value}”超出允许范围")
    return result


def _parse_viewbox(value: str | None) -> tuple[float, float, float, float] | None:
    if not value:
        return None
    try:
        nums = [float(v) for v in re.split(r"[ ,]+", value.strip()) if v]
    except ValueError as exc:
        raise DrawingImportError("SVG viewBox 无法解析") from exc
    if (len(nums) != 4 or not all(math.isfinite(v) for v in nums)
            or max(abs(v) for v in nums) > _MAX_RAW_COORD or nums[2] <= 0 or nums[3] <= 0):
        raise DrawingImportError("SVG viewBox 必须包含有限且为正的宽度和高度")
    return tuple(nums)  # type: ignore[return-value]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _matrix_mul(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
    a0, a1, a2, a3, a4, a5 = a
    b0, b1, b2, b3, b4, b5 = b
    result = (
        a0 * b0 + a2 * b1,
        a1 * b0 + a3 * b1,
        a0 * b2 + a2 * b3,
        a1 * b2 + a3 * b3,
        a0 * b4 + a2 * b5 + a4,
        a1 * b4 + a3 * b5 + a5,
    )
    if not all(math.isfinite(v) for v in result):
        raise DrawingImportError("SVG 变换矩阵数值溢出")
    return result


def _transform(text: str | None) -> tuple[float, ...]:
    result = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if not text:
        return result
    # SVG 按书写顺序应用变换；左乘矩阵等价于在点上依次执行。
    for name, args_text in re.findall(r"([A-Za-z]+)\s*\(([^)]*)\)", text):
        try:
            args = [float(v) for v in re.split(r"[ ,]+", args_text.strip()) if v]
        except ValueError as exc:
            raise DrawingImportError(f"SVG 变换“{name}”参数错误") from exc
        if not all(math.isfinite(v) for v in args):
            raise DrawingImportError(f"SVG 变换“{name}”参数无效")
        lname = name.lower()
        if lname == "translate" and len(args) in (1, 2):
            t = (1, 0, 0, 1, args[0], args[1] if len(args) == 2 else 0)
        elif lname == "scale" and len(args) in (1, 2):
            t = (args[0], 0, 0, args[1] if len(args) == 2 else args[0], 0, 0)
        elif lname == "rotate" and len(args) in (1, 3):
            rad = math.radians(args[0]); c, s = math.cos(rad), math.sin(rad)
            t = (c, s, -s, c, 0, 0)
            if len(args) == 3:
                cx, cy = args[1], args[2]
                t = _matrix_mul(_matrix_mul((1, 0, 0, 1, cx, cy), t), (1, 0, 0, 1, -cx, -cy))
        elif lname == "matrix" and len(args) == 6:
            t = tuple(args)  # type: ignore[assignment]
        else:
            raise DrawingImportError(f"SVG 不支持或无法解析变换“{name}”")
        result = _matrix_mul(result, t)
    return result


def _apply(p: tuple[float, float], matrix: tuple[float, ...]) -> tuple[float, float]:
    a, b, c, d, e, f = matrix
    return (a * p[0] + c * p[1] + e, b * p[0] + d * p[1] + f)


_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"


def _path_points(data: str, cursor=(0.,0.)) -> list[tuple[float, float]]:
    # 首版只接受直线命令。解析器允许逗号、空格、负号紧邻数字。
    tokens = re.findall(rf"{_NUM}|[A-Za-z]", data or "")
    if not tokens:
        raise DrawingImportError("SVG path 没有有效路径")
    if tokens[0] not in ("m","M") or sum(t in ("m","M") for t in tokens)!=1:
        raise DrawingImportError("一个 SVG path 只接受一个独立的闭合轮廓，请先拆分复合路径。")
    if tokens[-1] not in ("z","Z") or any(t in ("z","Z") for t in tokens[:-1]):
        raise DrawingImportError("SVG 路径必须以 Z 闭合")
    i = 0; cmd = None; cur = cursor; start = None; out: list[tuple[float, float]] = []
    while i < len(tokens):
        if re.fullmatch(r"[A-Za-z]", tokens[i]):
            cmd = tokens[i]; i += 1
            if cmd not in "MmLlHhVvZz":
                raise DrawingImportError(f"SVG path 暂不支持曲线命令“{cmd}”")
            if cmd in "Zz":
                if start is None or len(out) < 3:
                    raise DrawingImportError("SVG path 未形成闭合轮廓")
                cur = start
                # 将闭合点写入输出，末尾统一去除重复点。
                out.append(start)
                continue
        if cmd is None:
            raise DrawingImportError("SVG path 缺少起始命令")
        lower = cmd.lower(); relative = cmd.islower()
        if lower in "ml":
            if i + 1 >= len(tokens) or re.fullmatch(r"[A-Za-z]", tokens[i]) or re.fullmatch(r"[A-Za-z]", tokens[i + 1]):
                raise DrawingImportError("SVG path 坐标不完整")
            x, y = float(tokens[i]), float(tokens[i + 1]); i += 2
            _check_finite_point(x, y, "SVG path 坐标无效或超出允许范围")
            if relative: x += cur[0]; y += cur[1]
            _check_finite_point(x, y, "SVG path 坐标无效或超出允许范围")
            cur = (x, y)
            if lower == "m" and start is None:
                start = cur; out.append(cur); cmd = "l" if relative else "L"
            else:
                out.append(cur)
        elif lower == "h":
            if i >= len(tokens) or re.fullmatch(r"[A-Za-z]", tokens[i]): raise DrawingImportError("SVG H 坐标不完整")
            x = float(tokens[i]); i += 1
            _check_finite_point(x, cur[1], "SVG path 坐标无效或超出允许范围")
            x += cur[0] if relative else 0
            _check_finite_point(x, cur[1], "SVG path 坐标无效或超出允许范围")
            cur = (x, cur[1]); out.append(cur)
        elif lower == "v":
            if i >= len(tokens) or re.fullmatch(r"[A-Za-z]", tokens[i]): raise DrawingImportError("SVG V 坐标不完整")
            y = float(tokens[i]); i += 1
            _check_finite_point(cur[0], y, "SVG path 坐标无效或超出允许范围")
            y += cur[1] if relative else 0
            _check_finite_point(cur[0], y, "SVG path 坐标无效或超出允许范围")
            cur = (cur[0], y); out.append(cur)
        elif lower == "z":
            # Z 在上方处理并仅在下一个命令出现前保持闭合状态。
            if start is not None: cur = start
            cmd = None
        else:
            raise DrawingImportError("SVG path 中存在不支持的命令")
    if start is None or len(out) < 3 or math.dist(out[0], out[-1]) > 1e-8:
        raise DrawingImportError("SVG 路径必须以 Z 闭合")
    return out[:-1]


def _svg_path(node):
    """One path is one part. Only explicit evenodd may describe inner rings."""
    data = node.get("d","").strip()
    if node.get("fill-rule")!="evenodd" or len(re.findall("[Mm]",data))<2:
        return _path_points(data),[]
    if re.search(r"[^\d\s+.,eEMmLlHhVvZz-]",data) or re.search(r"fill-rule\s*:",node.get("style",""),re.I):
        raise DrawingImportError("SVG 复合路径只支持明确的 evenodd 填充和直线闭合子路径。")
    rings = []
    cursor = (0.,0.)
    for text in re.split(r"(?=[Mm])",data):
        if not text.strip():
            continue
        points = _path_points(text,cursor)
        # A relative moveto following Z starts at the previous subpath's
        # initial vertex, not the document origin.
        cursor = points[0]
        if points[-1]==points[0]:
            points.pop()
        rings.append(points)
    groups = _group_rings(list(enumerate(rings)),allow_holes=True)
    if len(groups)!=1:
        raise DrawingImportError("SVG 复合路径只能包含一个外轮廓和其内部的独立孔。")
    return groups[0]


def _svg_shapes(root: ET.Element, scale: float):
    shapes = []
    def walk(node: ET.Element, parent_matrix: tuple[float, ...], depth: int = 0):
        if depth > _MAX_SVG_DEPTH:
            raise DrawingImportError("SVG 元素嵌套层级过深，请先拍平分组。")
        matrix = _matrix_mul(parent_matrix, _transform(node.get("transform")))
        tag = _local(node.tag)
        if tag in {"defs","title","desc","metadata","style","namedview"}:
            return
        pts: list[tuple[float, float]] | None = None
        holes = []
        if tag == "rect":
            if node.get("rx") is not None or node.get("ry") is not None:
                raise DrawingImportError("SVG 圆角矩形暂不支持，请改为直边闭合路径")
            def user_length(value: str | None, default: float = 0.0) -> float:
                if value is None or not str(value).strip():
                    return default
                text = str(value).strip()
                match = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)", text)
                if not match:
                    raise DrawingImportError(f"无法解析 SVG 矩形尺寸“{value}”")
                if match.group(2) == "%":
                    raise NeedSize("SVG 矩形使用百分比尺寸，请补充实际尺寸")
                if not match.group(2):
                    num = float(match.group(1))
                    if not math.isfinite(num) or abs(num) > _MAX_RAW_COORD:
                        raise DrawingImportError(f"SVG 矩形尺寸“{value}”超出允许范围")
                    return num
                val = float(_parse_length(text, default_unit="px") or 0.0) / scale
                if not math.isfinite(val) or abs(val) > _MAX_RAW_COORD:
                    raise DrawingImportError(f"SVG 矩形尺寸“{value}”超出允许范围")
                return val
            x = user_length(node.get("x")); y = user_length(node.get("y"))
            w = user_length(node.get("width")); h = user_length(node.get("height"))
            if not w or not h or w <= 0 or h <= 0: raise DrawingImportError("SVG 矩形尺寸必须为正")
            _check_finite_point(x + w, y + h, "SVG 矩形坐标超出允许范围")
            pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        elif tag in ("polygon", "polyline"):
            values = re.findall(rf"{_NUM}", node.get("points", ""))
            if len(values) < 6 or len(values) % 2: raise DrawingImportError("SVG 多边形点列不完整")
            pts = [(float(values[i]), float(values[i + 1])) for i in range(0, len(values), 2)]
            for px, py in pts:
                _check_finite_point(px, py, "SVG 多边形坐标无效或超出允许范围")
            if tag == "polyline" and math.dist(pts[0], pts[-1]) > 1e-8: raise DrawingImportError("SVG 折线必须首尾闭合")
            if tag == "polyline": pts = pts[:-1]
        elif tag == "path":
            pts,holes = _svg_path(node)
        elif tag in {"circle", "ellipse", "line", "image", "text", "use", "foreignobject"}:
            raise DrawingImportError(f"SVG 元素“{tag}”暂不支持")
        if pts is not None:
            # Transform in SVG user space first, including translations. A
            # group at x=10 in a 2 mm/unit document is translated by 20 mm.
            def transform(points):
                out = []
                for pt in points:
                    tx, ty = _apply(pt, matrix)
                    tx, ty = tx * scale, ty * scale
                    _check_finite_point(tx, ty, "SVG 轮廓坐标无效或超出允许范围")
                    out.append((tx, ty))
                return out
            shapes.append((node.get("id") or tag,transform(pts),[transform(ring) for ring in holes]))
        for child in list(node): walk(child, matrix, depth + 1)
    walk(root, (1, 0, 0, 1, 0, 0))
    return shapes


def _svg_import(path: Path, size: tuple[float, float] | None, fit: str):
    try:
        root = ET.fromstring(path.read_bytes())
    except Exception as exc:
        raise DrawingImportError(f"SVG 文件无法解析：{exc}") from exc
    view = _parse_viewbox(root.get("viewBox"))
    def actual(value):
        if value is None or not re.search(r"[a-zA-Z]\s*$",value) or value.strip().lower().endswith("px"):
            return None
        result = _parse_length(value)
        if result<=0:
            raise DrawingImportError("SVG 的实际尺寸必须为正。")
        return result
    width,height = actual(root.get("width")),actual(root.get("height"))
    shapes = None
    if view and (width is None or height is None):
        # viewBox 没有物理单位时，需要用户指定整体尺寸。
        if size is None:
            raise NeedSize("SVG 没有实际尺寸，请补充宽度和高度", view[2] / view[3])
        scale_x, scale_y = size[0] / view[2], size[1] / view[3]
        # 非等比例的图纸通常意味着用户要求裁切/留白，轮廓本身不能拉伸。
        if abs(scale_x - scale_y) > 1e-6:
            scale = min(scale_x, scale_y) if fit == "contain" else max(scale_x, scale_y)
        else: scale = scale_x
    elif width is not None and height is not None and view:
        scale = min(width / view[2], height / view[3]) if fit == "contain" else max(width / view[2], height / view[3])
    elif width is not None and height is not None:
        # 没有 viewBox 时，SVG 用户坐标默认是 CSS px。
        scale = _UNIT_TO_MM["px"]
    else:
        # 没有 viewBox 与 viewport 时，先读取用户坐标，再按用户给的
        # 成品尺寸整体标定；不能把原始数字误当作毫米。
        base_shapes = _svg_shapes(root, 1.0)
        if not base_shapes:
            raise DrawingImportError("SVG 中没有支持的矩形、多边形或闭合直线路径")
        all_pts = [p for _,pts,_ in base_shapes for p in pts]
        bw = max(x for x, _ in all_pts) - min(x for x, _ in all_pts)
        bh = max(y for _, y in all_pts) - min(y for _, y in all_pts)
        if not math.isfinite(bw) or not math.isfinite(bh) or bw <= 0 or bh <= 0:
            raise DrawingImportError("SVG 轮廓尺寸无效")
        if size is None:
            raise NeedSize("SVG 没有实际尺寸，请补充宽度和高度", bw / bh)
        scale = min(size[0] / bw, size[1] / bh) if fit == "contain" else max(size[0] / bw, size[1] / bh)
        if not math.isfinite(scale) or scale <= 0:
            raise DrawingImportError("SVG 缩放比例无效")
        def resize(points):
            out = []
            for x, y in points:
                sx, sy = x * scale, y * scale
                _check_finite_point(sx, sy, "SVG 轮廓坐标无效或超出允许范围")
                out.append((sx, sy))
            return out
        shapes = [(name,resize(pts),[resize(r) for r in holes]) for name,pts,holes in base_shapes]
    if not math.isfinite(scale) or scale <= 0:
        raise DrawingImportError("SVG 缩放比例无效")
    if shapes is None:
        shapes = _svg_shapes(root, scale)
    if not shapes: raise DrawingImportError("SVG 中没有支持的矩形、多边形或闭合直线路径")
    _validate_materials([(pts,holes) for _,pts,holes in shapes], svg=True)
    assets = {_asset_key(path): path.read_bytes()}
    # SVG 屏幕坐标 Y 向下，工程坐标 Y 向上；整体翻转后归零，避免零件上下镜像。
    parts = []
    for i,(_,pts,holes) in enumerate(shapes,1):
        name = f"{path.stem}-{i:03d}" if len(shapes)>1 else path.stem
        part = _new_part(name,[(x,-y) for x,y in pts])
        if holes:
            x0,y0 = min(x for x,_ in pts),max(y for _,y in pts)
            part.holes = [[(round(x-x0,2),round(y0-y,2)) for x,y in ring] for ring in holes]
            # Unit conversion and snapping can collapse thin webs, even if
            # the original SVG had non-intersecting subpaths.
            rings = [part.points,*part.holes]
            groups = _group_rings(list(enumerate(rings)),allow_holes=True)
            if len(groups)!=1 or groups[0][0] is not part.points or any(len(set(r))!=len(r) for r in part.holes):
                raise DrawingImportError(f"SVG 轮廓“{name}”的内孔在 0.01 mm 网格上无效。")
        parts.append(part)
    return parts, assets


def _dxf_scale(doc) -> float | None:
    try:
        code = int(doc.header.get("$INSUNITS", 0))
    except Exception:
        code = 0
    from ezdxf import units
    if not 1<=code<=24:
        return None
    try:
        return units.conversion_factor(code,units.MM)
    except (ValueError,TypeError,IndexError):
        return None


# All chord tolerances are in millimetres, independent of the source DXF unit.
_CHORD_MM = 0.04
_CURVED_DXF = ".arc04.dxf"


def import_warnings(parts: Sequence[Part], assets: Mapping[str, bytes]) -> list[str]:
    """The source asset's suffix survives a save/reopen without changing Part."""
    if parts and any(name.endswith(_CURVED_DXF) for name in assets):
        return ["DXF 圆或圆弧已离散为折线（弦高 ≤ 0.04 mm，再按 0.01 mm 网格取整）。"
                "原图已嵌入工程；排样和导出使用折线，不保留原弧加工精度。"]
    return []


class _Edge(NamedTuple):
    start: tuple[float, float]
    end: tuple[float, float]
    center: tuple[float, float] | None = None
    sweep: float = 0.0  # signed radians; negative for clockwise bulges


def _bulge_edge(a, b, bulge):
    if not bulge:
        return _Edge(a,b)
    # DXF bulge = tan(signed central angle / 4). Unlike swapping arc
    # endpoints, the signed sweep preserves the polyline's original winding.
    x,y = a
    u,v = b
    k = (1/bulge-bulge)/4
    center = ((x+u)/2-(v-y)*k, (y+v)/2+(u-x)*k)
    return _Edge(a,b,center,4*math.atan(bulge))


def _arc_points(edge, scale):
    """Yield native coordinates, split at extrema for accurate width/height.

    With scale=None only the extrema are needed for a unitless drawing's
    physical-size prompt. Apply the chord limit only after calibration.
    """
    yield edge.start
    if edge.center is not None:
        cx,cy = edge.center
        radius = math.dist(edge.start,edge.center)
        if not math.isfinite(radius) or radius<=0:
            raise DrawingImportError("DXF 圆弧半径无效。")
        a = math.atan2(edge.start[1]-cy,edge.start[0]-cx)
        sign = 1 if edge.sweep>0 else -1
        span = abs(edge.sweep)
        stops = [sign*(i*math.pi/2-a) % math.tau for i in range(4)]
        stops = sorted(s for s in stops if 1e-12<s<span-1e-12)+[span]
        # Sagitta = 2*r*sin(step/4)^2. The arcsin form remains accurate for
        # very small bulges (large radii).
        step = math.tau if scale is None else 4*math.asin(
            math.sqrt(min(0.5,_CHORD_MM/(2*radius*scale))))
        if not step or span/step>50_000:
            raise DrawingImportError("DXF 圆弧离散点过多，请核对图纸单位和尺寸。")
        prev = 0.
        for stop in stops:
            count = max(1,math.ceil((stop-prev)/step))
            for i in range(1,count+1):
                if i==count and stop==span:
                    break
                t = a+sign*(prev+(stop-prev)*i/count)
                yield cx+radius*math.cos(t),cy+radius*math.sin(t)
            prev = stop
    yield edge.end


def _read_dxf_entity(entity,index):
    """Return (is_closed, edges). Reject geometry we cannot flatten faithfully."""
    typ = entity.dxftype()
    label = f"DXF 第 {index} 个实体（{typ}）"
    if typ not in {"LWPOLYLINE","POLYLINE","LINE","CIRCLE","ARC"}:
        raise DrawingImportError(f"{label} 暂不支持。请先展开块并移除标注和辅助线。")
    attrs = entity.dxf
    nx,ny,nz = attrs.get("extrusion",(0,0,1))
    thickness = attrs.get("thickness",0)
    if (not all(math.isfinite(v) for v in (nx,ny,nz,thickness))
            or max(abs(nx),abs(ny),abs(abs(nz)-1))>1e-9 or abs(thickness)>1e-9):
        raise DrawingImportError(f"{label} 带有非标准法向或挤出厚度，请先转换为二维图。")
    # For the two planar OCS bases, -Z reverses X and the sense of an arc.
    # LINE endpoints, unlike OCS vertices, are already in world coordinates.
    sign = -1 if nz<0 and typ!="LINE" else 1
    def xy(point):
        if not all(math.isfinite(float(v)) for v in point):
            raise DrawingImportError(f"{label} 坐标无效。")
        if len(point)>2 and abs(point[2])>1e-9:
            raise DrawingImportError(f"{label} 不在标准 XY 平面上，请先转换为二维图。")
        x, y = sign*float(point[0]), float(point[1])
        _check_finite_point(x, y, f"{label} 坐标超出允许范围。")
        return x, y
    if typ=="LINE":
        return False,[_Edge(xy(attrs.start),xy(attrs.end))]
    if typ in ("ARC","CIRCLE"):
        c = xy(attrs.center)
        r = float(attrs.radius)
        if not math.isfinite(r) or r<=0 or r>_MAX_RAW_COORD:
            raise DrawingImportError(f"{label} 半径无效或超出允许范围。")
        if typ=="CIRCLE":
            point = c[0]+r,c[1]
            return True,[_Edge(point,point,c,math.tau)]
        if not (math.isfinite(attrs.start_angle) and math.isfinite(attrs.end_angle)):
            raise DrawingImportError(f"{label} 的圆弧角度无效。")
        angle = attrs.end_angle-attrs.start_angle
        if abs(angle)<1e-12 or abs(angle)>360+1e-9:
            raise DrawingImportError(f"{label} 的圆弧角度无效。")
        sweep = math.radians(angle % 360 or 360)
        def arc_point(degrees):
            a = math.radians(degrees)
            return c[0]+sign*r*math.cos(a),c[1]+r*math.sin(a)
        return sweep==math.tau,[_Edge(arc_point(attrs.start_angle),arc_point(attrs.end_angle),c,sign*sweep)]
    if typ=="LWPOLYLINE":
        elevation = attrs.get("elevation",0)
        if not math.isfinite(elevation) or abs(elevation)>1e-9:
            raise DrawingImportError(f"{label} 不在标准 XY 平面上。")
        if not entity.closed:
            raise DrawingImportError(f"{label} 多段线未闭合。")
        vertices = []
        for x,y,b in entity.get_points("xyb"):
            px, py = xy((x, y))
            bulge = float(b)
            if not math.isfinite(bulge) or abs(bulge)>_MAX_RAW_COORD:
                raise DrawingImportError(f"{label} 圆弧凸度无效或超出允许范围。")
            vertices.append(((px, py), sign*bulge))
    else:
        if not entity.is_2d_polyline or attrs.flags & 6:
            raise DrawingImportError(f"{label} 并非标准二维多段线。")
        xy(attrs.get("elevation",(0,0,0)))
        if not entity.is_closed:
            raise DrawingImportError(f"{label} 多段线未闭合。")
        vertices = []
        for v in entity.vertices:
            bulge = float(v.dxf.get("bulge",0.))
            if not math.isfinite(bulge) or abs(bulge)>_MAX_RAW_COORD:
                raise DrawingImportError(f"{label} 圆弧凸度无效或超出允许范围。")
            vertices.append((xy(v.dxf.location), sign*bulge))
    if len(vertices)>1 and vertices[0][0]==vertices[-1][0]:
        vertices.pop()
    if len(vertices)<2:
        raise DrawingImportError(f"{label} 多段线顶点不足。")
    return True,[_bulge_edge(a,b,bulge)
                 for (a,bulge),(b,_) in zip(vertices,vertices[1:]+vertices[:1])]


def _snap_chain(index,edges,scale):
    points = []
    for edge in edges:
        before = len(points)
        for x,y in _arc_points(edge,scale):
            if not (math.isfinite(x) and math.isfinite(y)):
                raise DrawingImportError("DXF 轮廓坐标无效或超出允许范围，请核对图纸单位和尺寸。")
            sx, sy = x * scale, y * scale
            _check_finite_point(sx, sy, "DXF 轮廓坐标无效或超出允许范围，请核对图纸单位和尺寸。")
            # Snap connected LINE/ARC endpoints in the same world grid before
            # joining them. The inner rounding removes only binary round-off.
            pt = (round(round(sx*100,8))/100,round(round(sy*100,8))/100)
            if not points or points[-1]!=pt:
                points.append(pt)
        if len(points)<=max(1,before):
            raise DrawingImportError(f"DXF 第 {index} 个实体存在长度为零或在 0.01 mm 网格上塌缩的边。")
    return points


def _join_chains(chains, layers):
    """Trace degree-two components in O(edges); drawing order is irrelevant."""
    links = defaultdict(list)
    for index,points in chains.items():
        if points[0]==points[-1]:
            raise DrawingImportError(f"DXF 第 {index} 个实体的两端在 0.01 mm 网格上重合。")
        links[points[0]].append(index)
        links[points[-1]].append(index)
    for pt,indices in links.items():
        if len(indices)>2:
            raise DrawingImportError(f"DXF 第 {indices[0]} 个实体在 {pt} mm 有分叉，无法确定轮廓。")
    for pt,indices in links.items():
        if len(indices)<2:
            raise DrawingImportError(f"DXF 第 {indices[0]} 个实体在 {pt} mm 开口，线段或圆弧未闭合。")
    visited = set()
    for index,first in chains.items():
        if index in visited:
            continue
        visited.add(index)
        ring = first.copy()
        while ring[-1]!=ring[0]:
            a,b = links[ring[-1]]
            nxt = b if a in visited else a
            visited.add(nxt)
            if layers[nxt] != layers[index]:
                layers[index] = ""  # Mixed-layer loop: use generic CAD rules.
            edge = chains[nxt]
            ring.extend(edge[1:] if edge[0]==ring[-1] else edge[-2::-1])
        yield index,ring[:-1]


def _dxf_import(path: Path, size: tuple[float, float] | None, fit: str):
    try:
        import ezdxf
        doc = ezdxf.readfile(path)
    except Exception as exc:
        raise DrawingImportError(f"DXF 文件无法解析：{exc}") from exc
    traces, layers = [], {}
    for i, entity in enumerate(doc.modelspace(), 1):
        traces.append(_read_dxf_entity(entity, i))
        layers[i] = entity.dxf.layer.upper()
    if not traces:
        raise DrawingImportError("DXF 模型空间内没有轮廓。")
    scale = _dxf_scale(doc)
    if size is not None or scale is None:
        pts = [p for _,edges in traces for edge in edges for p in _arc_points(edge,None)]
        w = max(x for x,_ in pts)-min(x for x,_ in pts)
        h = max(y for _,y in pts)-min(y for _,y in pts)
        if not (math.isfinite(w) and math.isfinite(h)) or min(w,h)<=0:
            raise DrawingImportError("DXF 轮廓宽度或高度为零，请检查是否闭合。")
        if size is None:
            raise NeedSize("DXF 未指定可识别单位，请补充图纸实际宽度和高度",w/h)
        scale = (min if fit=="contain" else max)(size[0]/w,size[1]/h)
    if not math.isfinite(scale) or scale<=0:
        raise DrawingImportError("DXF 缩放比例无效，请核对实际尺寸。")
    outlines = []
    chains = {}
    curved = False
    for index,(closed,edges) in enumerate(traces,1):
        curved |= any(edge.center is not None for edge in edges)
        points = _snap_chain(index,edges,scale)
        if closed:
            if points[0]!=points[-1]:
                raise DrawingImportError(f"DXF 第 {index} 个实体未闭合。")
            outlines.append((index,points[:-1]))
        else:
            chains[index] = points
    outlines.extend(_join_chains(chains, layers))
    outlines.sort(key=lambda pair:pair[0])
    loop_layers = [layers[i] for i, _ in outlines]
    if (all(re.fullmatch(r"(?:SHEET|HOLES)_\d+", layer) for layer in loop_layers)
            and any(layer.startswith("SHEET_") for layer in loop_layers)):
        groups = _sheet_groups(outlines, loop_layers)
    else:
        groups = _group_rings(outlines,allow_holes=True)
    key = _asset_key(path)
    if curved:
        key = key[:-4]+_CURVED_DXF
    parts = []
    for i,(pts,rings) in enumerate(groups,1):
        part = _new_part(f"{path.stem}-{i:03d}" if len(groups)>1 else path.stem,pts)
        x0 = min(x for x,_ in pts)
        y0 = min(y for _,y in pts)
        part.holes = [[(round(x-x0,2),round(y-y0,2)) for x,y in ring] for ring in rings]
        parts.append(part)
    return parts,{key:path.read_bytes()}


def _image_size_mm(image: Image.Image) -> tuple[float, float] | None:
    dpi = image.info.get("dpi")
    if isinstance(dpi, tuple) and dpi[0] and dpi[1] and dpi[0] > 0 and dpi[1] > 0:
        return (image.width / float(dpi[0]) * 25.4, image.height / float(dpi[1]) * 25.4)
    return None


def _image_import(path: Path, size: tuple[float, float] | None, fit: str):
    try:
        with Image.open(path) as im:
            image = ImageOps.exif_transpose(im)
            physical = _image_size_mm(image)
            ratio = image.width / image.height if image.height else None
    except Exception as exc:
        raise DrawingImportError(f"图片无法读取：{exc}") from exc
    if size is None:
        if physical is None: raise NeedSize("图片缺少 DPI，请补充成品宽度和高度", ratio)
        size = physical
    if (len(size) != 2 or not all(math.isfinite(v) for v in size)
            or size[0] <= 0 or size[1] <= 0 or max(size) > MAX_DIM_MM):
        raise DrawingImportError(f"图片实际尺寸必须大于 0 且不超过 {int(MAX_DIM_MM)} mm")
    key = _asset_key(path)
    assets = {key: path.read_bytes()}
    part = _new_part(path.stem, [(0, 0), (size[0], 0), (size[0], size[1]), (0, size[1])], angles=(0,), asset=key, fit=fit)
    return [part], assets


def import_file(path: str | Path, size: tuple[float, float] | None = None, fit: str = "contain") -> tuple[list[Part], dict[str, bytes]]:
    """导入 PNG/JPEG/SVG/DXF，返回零件和嵌入工程的素材字节。"""
    path = Path(path)
    if not path.is_file(): raise FileNotFoundError(path)
    fit = fit.lower()
    if fit not in ("contain", "cover"): raise ValueError("fit 只能是 contain 或 cover")
    ext = path.suffix.lower()
    if ext in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"): return _image_import(path, size, fit)
    if ext == ".svg": return _svg_import(path, size, fit)
    if ext == ".dxf": return _dxf_import(path, size, fit)
    raise DrawingImportError(f"暂不支持文件格式“{path.suffix}”")


def image_for(part: Part, assets: Mapping[str, bytes]) -> Image.Image:
    """读取位图零件，完成 EXIF 方向与 contain/cover 适配，返回未旋转图像。"""
    asset = getattr(part, "asset", "")
    if not asset or asset not in assets: raise ValueError("该零件没有可预览的位图素材")
    with Image.open(io.BytesIO(assets[asset])) as im:
        image = ImageOps.exif_transpose(im).convert("RGBA")
        target_ratio = float(part.width) / float(part.height)
        current = image.width / image.height
        if abs(target_ratio - current) < 1e-9: return image.copy()
        if getattr(part, "fit", "contain") == "cover":
            # ImageOps.fit 居中裁切，尺寸保持原图分辨率规模。
            if current > target_ratio: out_size = (max(1, round(image.height * target_ratio)), image.height)
            else: out_size = (image.width, max(1, round(image.width / target_ratio)))
            return ImageOps.fit(image, out_size, method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
        # contain：白色画布，不拉伸原图。
        if current > target_ratio: out_size = (image.width, max(1, round(image.width / target_ratio)))
        else: out_size = (max(1, round(image.height * target_ratio)), image.height)
        if out_size[0]*out_size[1]>max(32_000_000,image.width*image.height*2):
            # Keep extremely wide or tall white margins from exhausting memory.
            shrink = (32_000_000/(out_size[0]*out_size[1]))**0.5
            out_size = tuple(max(1,round(v*shrink)) for v in out_size)
            image.thumbnail(out_size,Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", out_size, (255, 255, 255, 255))
        x = (out_size[0] - image.width) // 2; y = (out_size[1] - image.height) // 2
        canvas.alpha_composite(image, (x, y))
        return canvas


def _image_for_placement(part: Part, assets: Mapping[str, bytes], angle: int) -> tuple[Image.Image, float, float]:
    """返回用于导出的位图以及旋转后毫米外接框尺寸。"""
    image = image_for(part, assets)
    angle = int(angle) % 360
    if angle not in (0, 90, 180, 270):
        raise DrawingImportError(f"位图零件 {part.name} 只支持 0/90/180/270 度旋转")
    if angle:
        image = image.rotate(angle, expand=True)
    if angle in (90, 270):
        return image, float(part.height), float(part.width)
    return image, float(part.width), float(part.height)


def _by_sheet(plan: Plan):
    groups = defaultdict(list)
    for placement in plan.placements:
        groups[placement.sheet].append(placement)
    return dict(sorted(groups.items()))


def _fmt(value: float) -> str:
    return f"{float(value):.6f}".rstrip("0").rstrip(".") or "0"


def _ordered(entries, pmap, *, cutting=False):
    outers = [Polygon(world(pmap[p.uid], p)) for p in entries]
    tree = STRtree(outers)
    depths = [0] * len(entries)
    for outer in outers:
        for child in tree.query(outer, predicate="contains_properly"):
            depths[child] += 1
    # Stable sorting preserves placement order within each depth.
    return [entries[i] for i in sorted(range(len(entries)), key=depths.__getitem__, reverse=cutting)]


def _svg_content(project, entries, sheet_no, pmap, image_cache):
    width,height = project.width,project.height
    body = [f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" width="{_fmt(width)}mm" height="{_fmt(height)}mm" viewBox="0 0 {_fmt(width)} {_fmt(height)}">',
            f'<title>二维排样 - 板 {sheet_no}</title>', '<g transform="translate(0,{0}) scale(1,-1)">'.format(_fmt(height))]
    image_body: list[str] = []
    first_image = {}
    paint = 'fill="#70b7a8" fill-opacity="0.72" stroke="#134e4a" stroke-width="0.2"'
    for serial,placement in enumerate(_ordered(entries, pmap),1):
        part = pmap[placement.uid]
        # Valid XML names even if a custom UID starts with a digit or contains
        # quotes; the serial keeps sanitised UIDs distinct.
        uid = re.sub(r"[^A-Za-z0-9_.-]","_",part.uid)
        ident = f"p{serial:04d}-{uid}-{placement.copy}"
        if part.asset:
            if part.asset not in project.assets:
                raise DrawingImportError(f"零件 {part.name} 的位图素材不存在，不能导出")
            cache_key = (part.uid,placement.angle)
            if cache_key not in image_cache:
                image,w,h = _image_for_placement(part,project.assets,placement.angle)
                stream = io.BytesIO(); image.save(stream, format="PNG")
                encoded = base64.b64encode(stream.getvalue()).decode("ascii")
                image_cache[cache_key] = (f"data:image/png;base64,{encoded}",w,h)
            data_uri,w,h = image_cache[cache_key]
            x,y = placement.x,height-placement.y-h
            if cache_key in first_image:
                ref,x0,y0 = first_image[cache_key]
                image_body.append(f'<use id="{ident}" x="{_fmt(x-x0)}" y="{_fmt(y-y0)}" '
                                  f'href="#{ref}" xlink:href="#{ref}"/>')
            else:
                first_image[cache_key] = ident,x,y
                image_body.append(f'<image id="{ident}" x="{_fmt(x)}" y="{_fmt(y)}" '
                                  f'width="{_fmt(w)}" height="{_fmt(h)}" href="{data_uri}" '
                                  f'xlink:href="{data_uri}" preserveAspectRatio="none"/>')
            continue
        outer = world(part,placement)
        if part.holes:
            rings = [outer,*world_holes(part,placement)]
            d = " ".join("M "+" ".join(f"{_fmt(x)},{_fmt(y)}" for x,y in ring)+" Z"
                         for ring in rings)
            body.append(f'<path id="{ident}" d="{d}" fill-rule="evenodd" {paint}/>')
        else:
            coords = " ".join(f"{_fmt(x)},{_fmt(y)}" for x,y in outer)
            body.append(f'<polygon id="{ident}" points="{coords}" {paint}/>')
    body.append('</g>'); body.extend(image_body); body.append('</svg>')
    return "\n".join(body)


def export_svg(project: Project, plan: Plan, path: str | Path) -> list[Path]:
    """按板输出 1:1 SVG，返回实际生成的路径列表。"""
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    used = _by_sheet(plan)
    pmap = project.by_id()
    outputs,image_cache = [],{}
    for sheet_no,entries in used.items():
        if len(used) == 1: out = path
        else: out = path.with_name(f"{path.stem}-{sheet_no:02d}{path.suffix or '.svg'}")
        if out.suffix.lower() != ".svg": out = out.with_suffix(".svg")
        out.write_text(_svg_content(project,entries,sheet_no,pmap,image_cache), encoding="utf-8", newline="\n")
        outputs.append(out)
    return outputs


def export_pdf(project: Project, plan: Plan, path: str | Path) -> None:
    """按已使用板材输出多页、物理尺寸为 mm 的 PDF。"""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from reportlab.lib.utils import ImageReader
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    pmap = project.by_id()
    c = canvas.Canvas(str(path),pagesize=(project.width*mm,project.height*mm),pageCompression=1)
    image_cache = {}
    for entries in _by_sheet(plan).values():
        c.setFillColor(HexColor("#70B7A8")); c.setStrokeColor(HexColor("#134E4A")); c.setLineWidth(0.2 * mm)
        for placement in _ordered(entries, pmap):
            part = pmap[placement.uid]
            if part.asset:
                key = part.uid,placement.angle
                if key not in image_cache:
                    image,w,h = _image_for_placement(part,project.assets,placement.angle)
                    image_cache[key] = ImageReader(image),w,h
                reader,out_w,out_h = image_cache[key]
                c.drawImage(reader, placement.x * mm, placement.y * mm,
                            width=out_w * mm, height=out_h * mm, mask="auto", preserveAspectRatio=False)
                continue
            p = c.beginPath()
            for pts in [world(part,placement),*world_holes(part,placement)]:
                p.moveTo(pts[0][0]*mm,pts[0][1]*mm)
                for x,y in pts[1:]:
                    p.lineTo(x*mm,y*mm)
                p.close()
            c.drawPath(p,stroke=1,fill=1,fillMode=canvas.FILL_EVEN_ODD)
        c.showPage()
    c.save()


def export_dxf(project: Project, plan: Plan, path: str | Path) -> list[Path]:
    """按板导出直线轮廓 DXF（R2010，单位 mm）。位图零件拒绝导出。"""
    import ezdxf
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    used,pmap,outputs = _by_sheet(plan),project.by_id(),[]
    for sheet_no,entries in used.items():
        out = path if len(used) == 1 else path.with_name(f"{path.stem}-{sheet_no:02d}{path.suffix or '.dxf'}")
        if out.suffix.lower() != ".dxf": out = out.with_suffix(".dxf")
        doc = ezdxf.new("R2010"); doc.header["$INSUNITS"] = 4; msp = doc.modelspace()
        outer_layer,hole_layer = f"SHEET_{sheet_no}",f"HOLES_{sheet_no}"
        doc.layers.add(outer_layer)
        if any(pmap[p.uid].holes for p in entries):
            doc.layers.add(hole_layer,color=3)
        for placement in _ordered(entries, pmap, cutting=True):
            part = pmap[placement.uid]
            if part.asset:
                raise DrawingImportError(f"位图零件 {part.name} 不能导出 DXF")
            for hole in world_holes(part,placement):
                msp.add_lwpolyline(hole,close=True,dxfattribs={"layer":hole_layer})
            msp.add_lwpolyline(world(part,placement),close=True,dxfattribs={"layer":outer_layer})
        doc.saveas(out); outputs.append(out)
    return outputs


__all__ = ["NeedSize", "DrawingImportError", "import_file", "import_warnings", "image_for", "export_svg", "export_pdf", "export_dxf"]

