"""Data shared by the editor, the isolated solver and the output adapters.

Lengths are millimetres. World coordinates start at the lower left of a
sheet. Only the view/display transform converts to screen coordinates.
"""
import math
from dataclasses import dataclass, field
from typing import Iterable

from shapely import Polygon

Point = tuple[float, float]


def normalize(points: Iterable[Point]) -> list[Point]:
    pts = list(points)
    if not pts:
        return []
    min_x = min(x for x, _ in pts)
    min_y = min(y for _, y in pts)
    pts = [(round(x - min_x, 2), round(y - min_y, 2)) for x, y in pts]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    return pts


@dataclass
class Part:
    uid: str
    name: str
    points: list[Point]
    qty: int = 1
    angles: tuple[int, ...] = (0, 90, 180, 270)
    asset: str = ""
    fit: str = "contain"
    holes: list[list[Point]] = field(default_factory=list)

    @property
    def width(self) -> float:
        return max(x for x, _ in self.points) - min(x for x, _ in self.points)

    @property
    def height(self) -> float:
        return max(y for _, y in self.points) - min(y for _, y in self.points)

    @property
    def area(self) -> float:
        def area(ring):
            return abs(sum(x * b - y * a for (x, y), (a, b) in
                           zip(ring, ring[1:] + ring[:1]))) / 2
        return area(self.points) - sum(area(h) for h in self.holes)


@dataclass
class Project:
    width: float = 210
    height: float = 297
    sheets: int = 1
    margin: float = 5
    gap: float = 2
    parts: list[Part] = field(default_factory=list)
    revision: int = 0
    assets: dict[str, bytes] = field(default_factory=dict)
    allow_hole_nesting: bool = True

    def by_id(self) -> dict[str, Part]:
        return {part.uid: part for part in self.parts}

    @property
    def count(self) -> int:
        return sum(p.qty for p in self.parts)


@dataclass
class Placement:
    uid: str
    copy: int
    sheet: int
    x: float
    y: float
    angle: int


@dataclass
class Missing:
    uid: str
    copy: int
    reason: str


@dataclass
class Plan:
    revision: int
    placements: list[Placement] = field(default_factory=list)
    unplaced: list[Missing] = field(default_factory=list)


def oriented_contours(part: Part, angle: int) -> tuple[list[Point], list[list[Point]]]:
    if type(angle) is not int or not 0 <= angle < 360:
        raise ValueError(f"不支持的旋转角度：{angle}°")
    if angle == 0:
        return list(part.points), [list(r) for r in part.holes]
    if angle == 90:
        h = part.height
        return (normalize((-y, x) for x, y in part.points),
                [[(h - y, x) for x, y in r] for r in part.holes])
    if angle == 180:
        w, h = part.width, part.height
        return (normalize((-x, -y) for x, y in part.points),
                [[(w - x, h - y) for x, y in r] for r in part.holes])
    if angle == 270:
        w = part.width
        return (normalize((y, -x) for x, y in part.points),
                [[(y, w - x) for x, y in r] for r in part.holes])

    rad = math.radians(angle)
    c, s = math.cos(rad), math.sin(rad)

    def rotate(ring):
        return [(x * c - y * s, x * s + y * c) for x, y in ring]

    raw_outer = rotate(part.points)
    min_x = min(x for x, _ in raw_outer)
    min_y = min(y for _, y in raw_outer)

    def snap(raw):
        points = []
        for x, y in raw:
            point = (round(x - min_x, 2), round(y - min_y, 2))
            if not points or points[-1] != point:
                points.append(point)
        if len(points) > 1 and points[-1] == points[0]:
            points.pop()
        if len(points) < 3:
            raise ValueError(f"旋转 {angle}° 后轮廓在 0.01 mm 网格上不足三个顶点。")
        return points

    return snap(raw_outer), [snap(rotate(r)) for r in part.holes]


def oriented(part: Part, angle: int) -> list[Point]:
    return oriented_contours(part, angle)[0]


def world(part: Part, placement: Placement) -> list[Point]:
    return [(round(a + placement.x, 2), round(b + placement.y, 2))
            for a, b in oriented(part, placement.angle)]


def world_holes(part: Part, placement: Placement) -> list[list[Point]]:
    """Rotate the holes about the same datum as the outer ring, not their own boxes."""
    if not part.holes:
        return []
    _, local_holes = oriented_contours(part, placement.angle)
    return [[(round(a + placement.x, 2), round(b + placement.y, 2))
             for a, b in ring] for ring in local_holes]


def material_polygon(part: Part, placement: Placement, *, allow_holes: bool = True,
                     scale: int = 100) -> Polygon:
    outer = [(round(x * scale), round(y * scale)) for x, y in world(part, placement)]
    if allow_holes and part.holes:
        holes = [[(round(x * scale), round(y * scale)) for x, y in ring]
                 for ring in world_holes(part, placement)]
        return Polygon(outer, holes)
    return Polygon(outer)


def rectangle(w: float, h: float) -> list[Point]:
    return [(0, 0), (w, 0), (w, h), (0, h)]
