"""Column-major bitmap search with exact polygon contact checks."""

from copy import deepcopy
from dataclasses import dataclass, field
from math import ceil, floor, isqrt
from weakref import ref

import numpy as np
from shapely import (Polygon, box, get_coordinates, get_rings, intersects_xy,
                     polygons as make_polygon, prepare, unary_union)

from .model import Placement

PROFILE_SOLID = dict(W=0.45, S=0.20, I=0.20, D=0.09, C=0.12, F=0.65, radius=5)
PROFILE_HOLED = dict(W=0.60, S=0.03, I=0.04, D=0.04, C=0.06, F=0.50, radius=4)


@dataclass
class Mask:
    uid: str
    angle: int
    w: int
    h: int
    xy: np.ndarray
    runs: list[tuple[int, int, int]]
    hruns: list[tuple[int, int, int, int]]
    hole_xys: tuple[np.ndarray, ...] = ()
    _hcache: dict[int, list[tuple[int, int, int, int]]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _last_stamp: tuple | None = field(default=None, init=False, repr=False, compare=False)


def build_mask(uid: str, orientation, step: int, allow_holes: bool = False) -> Mask:
    # Internal map coordinates have Y pointing down from top-left.
    w, h = orientation.w, orientation.h
    xy = np.asarray([(x, h - y) for x, y in orientation.pts], dtype=np.float64)
    hole_xys = ()
    if allow_holes and getattr(orientation, "holes", ()):
        hole_xys = tuple(np.asarray([(x, h - y) for x, y in ring], dtype=np.float64)
                         for ring in orientation.holes)
    poly = Polygon(xy, list(hole_xys)) if hole_xys else Polygon(xy)
    runs, hruns = _raster_runs(poly, w, h, step)
    return Mask(uid, orientation.angle, w, h, xy, runs, hruns, hole_xys)


def _raster_runs(poly: Polygon, w: int, h: int, step: int):
    prepare(poly)
    xx = np.arange(step / 2, w, step)
    yy = np.arange(step / 2, h, step)
    bits = intersects_xy(poly, xx[:, None], yy[None, :])
    edges = np.diff(bits, axis=1, prepend=False, append=False)
    cols, stops = np.nonzero(edges)
    runs = [(int(x), int(a), int(b - a)) for x, a, b in zip(cols[::2], stops[::2], stops[1::2])]
    if not runs:
        mid = poly.representative_point()
        runs = [(int(mid.x // step), int(mid.y // step), 1)]
    hruns = []
    for dx, dy, length in sorted(runs, key=lambda r: (r[1], r[2], r[0])):
        if hruns:
            start, top, size, span = hruns[-1]
            if top == dy and size == length and start + span == dx:
                hruns[-1] = (start, dy, length, span + 1)
                continue
        hruns.append((dx, dy, length, 1))
    hruns.sort(key=lambda r: (-r[2] * r[3], -r[3], -r[2], r[0], r[1]))
    return runs, hruns


def _conflicts_v(dv, length: int) -> int:
    current = dv.get(length)
    if current is None:
        half = (length + 1) // 2
        lower = _conflicts_v(dv, half)
        current = dv[length] = lower | (lower >> (length - half))
    return current


def _conflicts_vh(dv, dvh, stride, length: int, span: int) -> int:
    if span == 1:
        return _conflicts_v(dv, length)
    current = dvh.get((length, span))
    if current is None:
        half = (span + 1) // 2
        lower = _conflicts_vh(dv, dvh, stride, length, half)
        current = dvh[length, span] = lower | (
            lower >> ((span - half) * stride)
        )
    return current


def _pack_columns(pixels, stride):
    packed = np.packbits(pixels, axis=1, bitorder="little")
    buf = np.zeros((len(pixels), stride // 8), dtype=np.uint8)
    buf[:, :packed.shape[1]] = packed
    return int.from_bytes(buf.tobytes(), "little")


def _shift(bits, offset):
    return bits << offset if offset >= 0 else bits >> -offset


def _raster_stamp(poly, xx, yy):
    """Sample buffered material, including boundary points, in column order."""
    if len(xx) * len(yy) < 1536 or not isinstance(poly, Polygon) or poly.is_empty:
        prepare(poly)
        return intersects_xy(poly, xx[:, None], yy[None, :])

    xy, ring = get_coordinates(get_rings(poly), return_index=True)
    x, y = xy.T
    # Half-open X intervals exclude verticals and count each crossing once.
    # Never connect the end of a ring to the beginning of the next one.
    tol = max(1e-9, np.abs(xy).max() * 1e-12)
    start = xx.searchsorted(x - tol)
    stop = xx.searchsorted(x + tol, side="right")
    uncertain = np.zeros(len(xx), dtype=bool)
    uncertain[start[start != stop]] = True
    spans = np.abs(np.diff(start))
    spans[ring[1:] != ring[:-1]] = 0
    edges = np.repeat(np.arange(len(spans)), spans)
    first = np.minimum(start[1:], start[:-1])
    cols = np.arange(len(edges)) + (first + spans - np.cumsum(spans))[edges]
    dx = np.diff(x)[edges]
    cross = y[edges] + (xx[cols] - x[edges]) * np.diff(y)[edges] / dx
    rows = yy.searchsorted(cross - tol)
    uncertain[cols[(rows != yy.searchsorted(cross + tol, side="right"))
                   | (np.abs(dx) <= tol)]] = True

    # Multiple crossings can land in one cell. XOR.at preserves their parity;
    # the extra row captures crossings below the stamp and detects odd spans.
    toggles = np.zeros((len(xx), len(yy) + 1), dtype=np.uint8)
    np.bitwise_xor.at(toggles, (cols, rows), 1)
    np.bitwise_xor.accumulate(toggles, axis=1, out=toggles)
    pixels = toggles[:, :-1].view(bool)
    uncertain |= toggles[:, -1] != 0
    if uncertain.any():
        prepare(poly)
        pixels[uncertain] = intersects_xy(poly, xx[uncertain, None], yy[None, :])
    return pixels


class FastBoard:
    def __init__(self, width, height, gap, step, margin, index, pad_factor=0.32,
                 allow_holes=False, halo_radius: int = 0, footprint_halo_mm: float = 0.0):
        self.allow_holes = allow_holes
        self.records: list[tuple[int, int, int, int, Polygon]] = []
        self.open_holes: list[dict] = []
        self.w, self.h, self.gap, self.step = width, height, gap, step
        self.margin, self.index = margin, index
        self.pad_factor = pad_factor
        self.halo_radius = int(halo_radius)
        self.footprint_halo_mm = float(footprint_halo_mm)
        self.cols = ceil(width / step) + 1
        self.rows = ceil(height / step)
        # Guard rows prevent the top/bottom of a shifted silhouette from
        # wrapping into an adjacent column, even on a full-height mask.
        radius = max(0, self.halo_radius)
        self.stride = (self.rows + 9 + 2 * radius) // 8 * 8
        self.repeated = ((1 << (self.cols * self.stride)) - 1) // ((1 << self.stride) - 1)
        self._halo_pixels = self._fp_pixels = 0
        if radius:
            self._skyline: list[int] = [0] * self.rows
            self._halo_cache = {}
            self._contact_cache = {}
            self._edges = box(0, 0, width, height).boundary.buffer(245)
            self._halo_valid_mask = (self.repeated >> self.stride) * ((1 << self.rows) - 1)
        if self.footprint_halo_mm > 0:
            self._fp_step = 300
            self._fp_pad = gap / 2 + self.footprint_halo_mm * 100
            self._fp_radius = ceil(self._fp_pad / self._fp_step)
            self._fp_cols = ceil(width / self._fp_step)
            rows = ceil(height / self._fp_step)
            self._fp_stride = (rows + 2 * self._fp_radius + 7) // 8 * 8
            rep = ((1 << (self._fp_cols * self._fp_stride)) - 1) // ((1 << self._fp_stride) - 1)
            self._fp_valid_mask = rep * ((1 << rows) - 1)
            self._fp_cache = {}
            self._fp_geoms = {}
        self.pixels = 0
        self.entries = []
        self.neighbors = {}
        self.bin = max(step * 12, round((width * height) ** 0.5 / 23))
        self.x_end = self.y_end = 0
        self.version = 0
        self.dilation_v = {1: 0}
        self.dilation_vh = {}
        self._fail_ver: dict[tuple[str, int], int] = {}
        self._fail_budget: dict[tuple[str, int], tuple[int, int, bool, int, bool, bool]] = {}
        self._dead_masks: set[tuple[str, int]] = set()

    def clone(self) -> "FastBoard":
        """Share immutable geometry and bitsets, not the live indexes or caches."""
        other = FastBoard.__new__(FastBoard)
        other.__dict__.update(self.__dict__)
        if self.halo_radius > 0:
            other._skyline = list(self._skyline)
            other._halo_cache = dict(self._halo_cache)
            other._contact_cache = dict(self._contact_cache)
        if self.footprint_halo_mm > 0:
            other._fp_cache = dict(self._fp_cache)
            other._fp_geoms = dict(self._fp_geoms)
        other.entries = list(self.entries)
        other.records = list(self.records)
        other.neighbors = {k: dict(v) for k, v in self.neighbors.items()}
        other.open_holes = []
        for hole in self.open_holes:
            h = dict(hole)
            h["children"] = list(hole["children"])
            if "_failed" in hole:
                h["_failed"] = dict(hole["_failed"])
            bm = hole.get("_bm")
            if isinstance(bm, dict):
                h["_bm"] = dict(bm)
                for key in ("dv", "dvh"):
                    if key in bm:
                        h["_bm"][key] = dict(bm[key])
            elif isinstance(bm, (tuple, list)):
                h["_bm"] = deepcopy(bm)
            other.open_holes.append(h)
        other.dilation_v = dict(self.dilation_v)
        other.dilation_vh = dict(self.dilation_vh)
        other._fail_ver = dict(self._fail_ver)
        other._fail_budget = dict(self._fail_budget)
        other._dead_masks = set(self._dead_masks)
        return other

    def buckets(self, l, t, r, b):
        for x in range(floor(l / self.bin), floor(r / self.bin) + 1):
            for y in range(floor(t / self.bin), floor(b / self.bin) + 1):
                yield x, y

    def _poly(self, mask, x, y):
        if self.allow_holes and mask.hole_xys:
            return Polygon(mask.xy + (x, y), [h + (x, y) for h in mask.hole_xys])
        return make_polygon(mask.xy + (x, y))

    def _track_holes(self, parent, mask, x, y, geom):
        enclosing = []
        for hole in self.open_holes:
            l, t, r, b = hole["raw_bounds"]
            if l <= x and t <= y and x + mask.w <= r and y + mask.h <= b:
                enclosing.append(hole)
        for hole in sorted(enclosing, key=lambda h: h["raw"].area):
            if hole["raw"].contains(geom):
                hole["children"].append(geom)
                hole["free_area"] = max(0., hole["free_area"] - geom.area)
                break
        min_area = getattr(self, "_min_hole_area", 12000)
        min_dim = getattr(self, "_min_part_dim", 300)
        for ring in mask.hole_xys:
            raw = Polygon(ring + (x, y))
            eroded = raw.buffer(-self.gap, quad_segs=4) if self.gap else raw
            if eroded.is_empty or eroded.area < min_area:
                continue
            eb = eroded.bounds
            w, h = eb[2] - eb[0], eb[3] - eb[1]
            if min(w, h) >= min_dim:
                rb = raw.bounds
                children = []
                free_area = float(eroded.area)
                if self.neighbors:
                    seen = {}
                    for key in self.buckets(*rb):
                        if key in self.neighbors:
                            seen.update(self.neighbors[key])
                    for idx in sorted(seen):
                        rl, rt, rr, rbot, other = seen[idx]
                        if other is geom:
                            continue
                        if (rl + self.gap >= rb[0] - 1 and rt + self.gap >= rb[1] - 1
                                and rr - self.gap <= rb[2] + 1 and rbot - self.gap <= rb[3] + 1
                                and raw.contains(other)):
                            children.append(other)
                            free_area = max(0., free_area - other.area)
                self.open_holes.append(dict(raw=raw, raw_bounds=rb, eroded=eroded,
                                            bounds=eb, w=w, h=h, area=float(eroded.area),
                                            free_area=free_area, parent=parent, children=children))

    def commit(self, part, copy, mask, x, y):
        s, g = self.step, self.gap
        self.entries.append(
            Placement(
                part.uid,
                copy,
                self.index,
                (x + self.margin) / 100,
                (self.h + self.margin - y - mask.h) / 100,
                mask.angle,
            )
        )
        self.x_end = max(self.x_end, x + mask.w)
        self.y_end = max(self.y_end, y + mask.h)
        geom = self._poly(mask, x, y)
        record = (x - g, y - g, x + mask.w + g, y + mask.h + g, geom)
        self.records.append(record)
        if self.allow_holes:
            self._track_holes((part.uid, copy), mask, x, y, geom)
        for key in self.buckets(*record[:4]):
            self.neighbors.setdefault(key, {})[len(self.entries)] = record
        # Pad the raster only; a final fit always uses the user's actual gap.
        pad = g + self.pad_factor * s
        a = max(0, int((x - pad) // s))
        b = max(0, int((y - pad) // s))
        c = min(self.cols, ceil((x + mask.w + pad) / s))
        d = min(self.stride, ceil((y + mask.h + pad) / s))
        # Rebuilds reuse the orientation mask, not the board. Keep just one
        # immutable local stamp per mask, including clipping and stride in its key.
        key = (part.uid, mask.angle, x, y, s, self.pad_factor, g,
               self.allow_holes, self.stride, a, b, c, d)
        cached = mask._last_stamp
        if cached is not None and cached[0] == key:
            stamp = cached[1]
        else:
            obstacle = geom.buffer(pad, quad_segs=3)
            xx = (np.arange(a, c) + 0.5) * s
            yy = (np.arange(b, d) + 0.5) * s
            stamp = _pack_columns(_raster_stamp(obstacle, xx, yy), self.stride)
            if stamp.bit_length() <= 32 * 1024 * 8:
                mask._last_stamp = key, stamp
        self.pixels |= stamp << (a * self.stride + b)
        if self.halo_radius > 0:
            col, row = x // s, y // s
            _, _, contour, _, bits = self._halo_profile(mask)
            for r, _, end in contour:
                self._skyline[row + r] = max(self._skyline[row + r], col + end)
            shift = (col - self.halo_radius) * self.stride + row - self.halo_radius
            self._halo_pixels |= _shift(bits, shift) & self._halo_valid_mask
        if self.footprint_halo_mm > 0:
            self._fp_pixels |= self._footprint(mask, x, y)
        self.dilation_v = {1: self.pixels}
        self.dilation_vh = {}
        self.version += 1

    def conflicts_v(self, length: int) -> int:
        return _conflicts_v(self.dilation_v, length)

    def conflicts_vh(self, length: int, span: int) -> int:
        return _conflicts_vh(self.dilation_v, self.dilation_vh, self.stride, length, span)

    def _halo_profile(self, mask):
        key = mask.uid, mask.angle
        cached = self._halo_cache.get(key)
        if cached is not None and cached[0]() is mask:
            return cached[1]
        w, h = ceil(mask.w / self.step), ceil(mask.h / self.step)
        occupied = np.zeros((w, h), dtype=bool)
        for x, y, length, span in mask.hruns:
            occupied[x:x + span, y:y + length] = True
        left = occupied.argmax(axis=0)
        ends = w - occupied[::-1].argmax(axis=0)
        contour = tuple((int(r), int(left[r]), int(ends[r]))
                        for r in np.flatnonzero(occupied.any(axis=0)))
        # Dilate by a disk on the integer lattice. The packed origin is
        # (-radius, -radius), so no shift here can drop a contour pixel.
        radius = self.halo_radius
        vertical = [_pack_columns(occupied, self.stride)]
        for _ in range(radius):
            prev = vertical[-1]
            vertical.append(prev | (prev << 1) | (prev << 2))
        bits = 0
        for dx in range(-radius, radius + 1):
            dy = isqrt(radius * radius - dx * dx)
            bits |= vertical[dy] << ((radius + dx) * self.stride + radius - dy)
        result = w, h, contour, int(occupied.sum()), bits
        self._halo_cache[key] = ref(mask), result
        return result

    def _footprint_stamp(self, mask, x, y):
        # A refined anchor need not lie on the 3 mm lattice. Cache its
        # sub-cell phase, not just the orientation, to match a world raster.
        s, radius = self._fp_step, self._fp_radius
        col, dx = divmod(x, s)
        row, dy = divmod(y, s)
        key = mask.uid, mask.angle, dx, dy
        cached = self._fp_cache.get(key)
        if cached is None or cached[0]() is not mask:
            orientation = mask.uid, mask.angle
            buffered = self._fp_geoms.get(orientation)
            if buffered is None or buffered[0]() is not mask:
                poly = self._poly(mask, 0, 0).buffer(self._fp_pad)
                prepare(poly)
                self._fp_geoms[orientation] = ref(mask), poly
            else:
                poly = buffered[1]
            xx = (np.arange(-radius, ceil((mask.w + dx) / s) + radius) + .5) * s - dx
            yy = (np.arange(-radius, ceil((mask.h + dy) / s) + radius) + .5) * s - dy
            bits = _pack_columns(intersects_xy(poly, xx[:, None], yy[None, :]), self._fp_stride)
            self._fp_cache[key] = ref(mask), bits, len(xx), len(yy)
        else:
            bits = cached[1]
        shift = (col - radius) * self._fp_stride + row - radius
        return bits, shift

    def _footprint(self, mask, x, y):
        bits, shift = self._footprint_stamp(mask, x, y)
        return _shift(bits, shift) & self._fp_valid_mask

    def anchors(self, mask, max_cols=None, use_hruns=True) -> int:
        cols = (self.w - mask.w) // self.step + 1
        rows = (self.h - mask.h) // self.step + 1
        if max_cols is not None:
            cols = min(cols, max_cols)
        if cols <= 0 or rows <= 0:
            return 0
        stride = self.stride
        allowed = ((self.repeated << rows) - self.repeated) & ((1 << (cols * stride)) - 1)
        if not self.pixels:
            return allowed
        if use_hruns:
            for dx, dy, length, span in mask.hruns:
                allowed -= allowed & (self.conflicts_vh(length, span) >> (dx * stride + dy))
                if not allowed:
                    return 0
        else:
            for dx, dy, length in mask.runs:
                allowed -= allowed & (self.conflicts_v(length) >> (dx * stride + dy))
                if not allowed:
                    return 0
        return allowed

    def local(self, mask, x, y, pad):
        selected = {}
        for key in self.buckets(x - pad, y - pad, x + mask.w + pad, y + mask.h + pad):
            if key in self.neighbors:
                selected.update(self.neighbors[key])
        return [
            item
            for item in selected.values()
            if x - pad < item[2]
            and y - pad < item[3]
            and x + mask.w + pad > item[0]
            and y + mask.h + pad > item[1]
        ]

    def legal(self, mask, x, y, neighbors) -> bool:
        g = self.gap
        xmw = x + mask.w
        ymh = y + mask.h
        geom = None
        for a, b, c, d, other in neighbors:
            if x >= c or y >= d or xmw <= a or ymh <= b:
                continue
            if g > 0:
                dx = max(0, a + g - xmw, x - (c - g))
                dy = max(0, b + g - ymh, y - (d - g))
                if dx * dx + dy * dy >= g * g:
                    continue
            if geom is None:
                geom = self._poly(mask, x, y)
            if g:
                if geom.distance(other) < g - 1e-9:
                    return False
            elif geom.relate_pattern(other, "T********"):
                return False
        return True

    def slide_direction(self, mask, x, y, dx_dir, dy_dir, span=None, near=None) -> tuple[int, int]:
        span = self.step * 3 if span is None else int(span)
        lo, hi = 0, span
        for pos, delta, end in ((x, dx_dir, self.w - mask.w), (y, dy_dir, self.h - mask.h)):
            if delta:
                hi = min(hi, (end - pos if delta > 0 else pos) // abs(delta))
        if near is None:
            near = self.local(mask, x, y, hi * max(abs(dx_dir), abs(dy_dir)))
        while lo < hi:
            d = (lo + hi + 1) // 2
            if self.legal(mask, x + dx_dir * d, y + dy_dir * d, near):
                lo = d
            else:
                hi = d - 1
        return x + dx_dir * lo, y + dy_dir * lo

    def _contact(self, mask, x, y):
        s = self.step
        a, b = x // s, y // s
        w, h = ceil(mask.w / s), ceil(mask.h / s)
        edge = (1 << h) - 1
        strip = self.repeated & ((1 << (w * self.stride)) - 1)
        def hits(col, row, bits):
            return ((self.pixels >> (col * self.stride + row)) & bits).bit_count()
        return ((h if not a else hits(a - 1, b, edge))
                + (h if x + mask.w == self.w else hits(a + w, b, edge))
                + (w if not b else hits(a, b - 1, strip))
                + (w if y + mask.h == self.h else hits(a, b + h, strip)))

    def refine(self, mask, x, y, enhanced=True) -> tuple[int, int]:
        span = self.step * 3
        near = self.local(mask, x, y, span)
        xmin, ymin = max(0, x - span), max(0, y - span)

        checked = {}

        def feasible(px, py):
            key = px, py
            if key not in checked:
                checked[key] = self.legal(mask, px, py, near)
            return checked[key]

        def slide(point, dx, dy):
            rx, ry = point
            lo = 0
            hi = min(rx - xmin if dx else span, ry - ymin if dy else span)
            if not hi or not feasible(rx - dx, ry - dy):
                return point
            lo = 1
            while lo < hi:
                d = (lo + hi + 1) // 2
                if feasible(rx - dx * d, ry - dy * d):
                    lo = d
                else:
                    hi = d - 1
            return rx - dx * lo, ry - dy * lo

        origin = (x, y)
        a = slide(slide(origin, 1, 0), 0, 1)
        if not enhanced:
            return a
        a = slide(a, 1, 0)
        b = slide(slide(slide(origin, 0, 1), 1, 0), 0, 1)
        return min(slide(min(a, b), 1, 1), slide(origin, 1, 1))

    def refine_wedge(self, mask, x, y) -> tuple[int, int]:
        """Allow downward detours only if they improve the left edge."""
        span = self.step * 3
        near = self.local(mask, x, y, span)
        extended = None
        xmax, ymax = self.w - mask.w, self.h - mask.h
        checked = {}

        def ok(px, py):
            nonlocal extended
            if not (0 <= px <= xmax and 0 <= py <= ymax):
                return False
            key = px, py
            if key not in checked:
                # A chain can travel farther than the initial single-ray query.
                if extended is None and (abs(px - x) > span or abs(py - y) > span):
                    extended = self.local(mask, x, y, 6 * span)
                checked[key] = self.legal(mask, px, py, near if extended is None else extended)
            return checked[key]

        def chain(directions):
            px, py = x, y
            for dx, dy in directions:
                hi = span
                if dx:
                    hi = min(hi, (px if dx < 0 else xmax - px) // abs(dx))
                if dy:
                    hi = min(hi, (py if dy < 0 else ymax - py) // abs(dy))
                if hi <= 0 or not ok(px + dx, py + dy):
                    continue
                lo = 1
                while lo < hi:
                    d = (lo + hi + 1) // 2
                    if ok(px + dx * d, py + dy * d):
                        lo = d
                    else:
                        hi = d - 1
                px += dx * lo
                py += dy * lo
            return px, py

        c1 = chain(((-1, 0), (0, -1), (-1, 0), (-1, -1), (-2, -1), (-1, 0)))
        c2 = chain(((0, -1), (-1, 0), (0, -1), (-1, -1), (-1, 0)))
        c3 = chain(((-1, 0), (0, 1), (-1, 0), (-1, 1), (-2, 1), (-1, 0)))
        c4 = chain(((-1, -1), (-1, 0), (-1, 1), (-1, 0)))
        top_best = min(c1, c2)
        all_best = min(top_best, c3, c4)
        return all_best if all_best[0] < top_best[0] else top_best

    def _spaced_anchors(self, mask, top_k, max_skips, per_col_skips):
        if top_k <= 0:
            return
        w, h = ceil(mask.w / self.step), ceil(mask.h / self.step)
        suppress = max(3, int(.22 * min(w, h)))
        window = max(10, int(.75 * w))
        allowed = self.anchors(mask, use_hruns=True)
        stride = self.stride
        column = (1 << stride) - 1
        col = blocked = count = skipped = 0
        while allowed and skipped < max_skips:
            if not allowed & column:
                skip = ((allowed & -allowed).bit_length() - 1) // stride
                allowed >>= skip * stride
                col += skip
            rows = allowed & column & ~blocked
            col_skips = 0
            while rows and skipped < max_skips and col_skips < per_col_skips:
                row = (rows & -rows).bit_length() - 1
                x, y = col * self.step, row * self.step
                if self.legal(mask, x, y, self.local(mask, x, y, 0)):
                    yield col, row
                    count += 1
                    if count >= top_k or not self.records:
                        return
                    if count == 1:
                        allowed &= (1 << ((window + 1) * stride)) - 1
                    # Suppress exactly abs(previous_row - row) < suppress.
                    blocked |= (1 << (row + suppress)) - (1 << max(0, row - suppress + 1))
                    rows &= ~blocked
                else:
                    skipped += 1
                    col_skips += 1
                    rows &= rows - 1
            allowed >>= stride
            col += 1

    def _polygon_contact(self, mask, x, y):
        geom = self._poly(mask, x, y)
        clip = geom.envelope.buffer(245)
        nearby = []
        if min(x, y, self.w - x - mask.w, self.h - y - mask.h) <= 245:
            nearby.append(self._edges.intersection(clip))
        for *_, other in self.local(mask, x, y, 245):
            key = id(other)
            if key not in self._contact_cache:
                self._contact_cache[key] = other.buffer(self.gap + 245)
            nearby.append(self._contact_cache[key].intersection(clip))
        if not nearby:
            return 0.
        env = nearby[0] if len(nearby) == 1 else unary_union(nearby)
        return geom.boundary.intersection(env).length

    def _refine_winner(self, result, wedge):
        if result is None:
            return None
        mask, x, y = result
        rx, ry = (self.refine_wedge(mask, x, y) if wedge
                  else self.refine(mask, x, y, enhanced=True))
        if (0 <= rx <= self.w - mask.w and 0 <= ry <= self.h - mask.h
                and self.legal(mask, rx, ry, self.local(mask, rx, ry, 0))):
            return mask, rx, ry
        return result

    def find_scored(self, options, profile, *, max_skips=128,
                    per_col_skips=16) -> tuple[Mask, int, int] | None:
        radius = self.halo_radius
        if radius <= 0 or radius != profile["radius"]:
            raise ValueError("halo_radius must be positive and match profile['radius']")
        best = result = None
        frontier = ceil(self.x_end / self.step)
        for mask in options:
            contact_bound = None
            for col, row in self._spaced_anchors(mask, 3, max_skips, per_col_skips):
                w, h, contour, area, bits = self._halo_profile(mask)
                shadow = covered = 0
                for r, left, end in contour:
                    line = self._skyline[row + r]
                    shadow += max(0, min(30, col + left - line))
                    covered += max(0, col + end - line)
                shadow /= max(1, len(contour))
                inc = (covered - area) / max(1, h)
                ext = max(0, col + w - frontier) if self.records else 0
                x, y = col * self.step, row * self.step
                shift = (col - radius) * self.stride + row - radius
                overlap = (_shift(self._halo_pixels, -shift) & bits).bit_count()
                base = (col + profile["W"] * w + profile["S"] * shadow
                        + profile["I"] * inc + profile["D"] * ext)
                bonus = profile["F"] * overlap / (2 * radius)
                if best is not None:
                    # Even full contact cannot exceed the perimeter (including
                    # holes). Leave slack for GEOS length summation at split edges.
                    if contact_bound is None:
                        contact_bound = (self._poly(mask, 0, 0).length * (1 + 1e-9)
                                         if profile["C"] > 0 else 0.)
                    lower = base - profile["C"] * contact_bound / self.step - bonus
                    if lower > best[0]:
                        continue
                contact = self._polygon_contact(mask, x, y)
                score = base - profile["C"] * contact / self.step - bonus
                key = score, col, row, mask.angle
                if best is None or key < best:
                    best, result = key, (mask, x, y)
        return self._refine_winner(result, True)

    def find_halo_footprint(self, options, *, top_k=2, max_skips=128, per_col_skips=16,
                            wedge_refine=True) -> tuple[Mask, int, int] | None:
        if self.footprint_halo_mm <= 0:
            raise ValueError("footprint_halo_mm must be positive")
        best = result = None
        free = self._fp_valid_mask & ~self._fp_pixels
        for mask in options:
            if best is not None and mask.w > best[0]:
                continue
            for col, row in self._spaced_anchors(mask, top_k, max_skips, per_col_skips):
                x, y = col * self.step, row * self.step
                right = max(self.x_end, x + mask.w)
                if best is not None and right > best[0]:
                    break  # Subsequent anchors are no farther left.
                bits, shift = self._footprint_stamp(mask, x, y)
                local = bits & (free >> shift) if shift >= 0 else (bits >> -shift) & free
                key = right, local.bit_count(), x, y, mask.angle
                if best is None or key < best:
                    best, result = key, (mask, x, y)
        return self._refine_winner(result, wedge_refine)

    def find(
        self,
        options,
        strategy,
        *,
        max_skips=48,
        per_col_skips=8,
        post_refine=True,
        enhanced_refine=True,
        use_cache=True,
        legacy_skip=False,
        top_k=1,
        contact_score=False,
        wedge_refine: bool = False,
    ):
        best = result = None
        # The longest wedge chains move left by six spans of three steps.
        margin = (18 if wedge_refine else 3) * self.step if post_refine else 0
        budget = (max_skips, per_col_skips, legacy_skip, top_k, contact_score,
                  post_refine and wedge_refine)
        width_weight = 85 if strategy == 5 else 58
        multi = top_k > 1 or contact_score
        for mask in options:
            ident = (mask.uid, mask.angle)
            if use_cache and (
                ident in self._dead_masks
                or (
                    self._fail_ver.get(ident) == self.version
                    and self._fail_budget.get(ident) == budget
                )
            ):
                continue
            full_cols = (self.w - mask.w) // self.step + 1
            if full_cols <= 0:
                if use_cache:
                    self._dead_masks.add(ident)
                continue
            max_cols = None
            if best is not None and not multi:
                if strategy in (0, 2, 5):
                    num = best[0] - width_weight * mask.w + 100 * margin
                    if num < 0:
                        continue
                    max_cols = min(full_cols, num // (100 * self.step) + 1)
                else:
                    x_limit = best[0] - mask.w + margin if strategy in (1, 4) else best[0] + margin
                    if x_limit < 0:
                        continue
                    max_cols = min(full_cols, x_limit // self.step + 1)
            pruned = max_cols is not None and max_cols < full_cols
            allowed = self.anchors(mask, max_cols=max_cols, use_hruns=True)
            raw_empty = allowed == 0
            found_for_mask = truncated = False
            skipped = col_skips = 0
            last_col = -1
            if multi:
                chosen = []
                spacing = max(self.step * 2, min(mask.w, mask.h) // 4)
                window = max(8, mask.w // self.step + 6)
            while allowed and skipped < max_skips:
                index = (allowed & -allowed).bit_length() - 1
                col, row = divmod(index, self.stride)
                x, y = col * self.step, row * self.step
                if multi and chosen:
                    if col > chosen[0][0] // self.step + window:
                        break
                    until = max((py + spacing - abs(x - px) for px, py in chosen
                                 if abs(x - px) + abs(y - py) < spacing), default=y)
                    if until > y:
                        allowed &= -1 << (col * self.stride + min(self.stride, ceil(until / self.step)))
                        continue
                if self.legal(mask, x, y, self.local(mask, x, y, 0)):
                    found_for_mask = True
                    if not post_refine:
                        rx, ry = x, y
                    elif wedge_refine:
                        rx, ry = self.refine_wedge(mask, x, y)
                    else:
                        rx, ry = self.refine(mask, x, y, enhanced=enhanced_refine)
                    if strategy in (0, 2, 5):
                        key = (100 * rx + width_weight * mask.w, ry, rx, mask.angle)
                    elif strategy == 4:
                        key = (rx + mask.w, rx, ry, mask.angle)
                    elif strategy == 1:
                        key = (max(self.x_end, rx + mask.w), rx, ry, mask.angle)
                    else:
                        key = (rx, ry, rx + mask.w, mask.angle)
                    if contact_score:
                        bonus = min(50, self._contact(mask, rx, ry)) * self.step
                        scale = 1 if strategy in (0, 2, 5) else 100
                        key = (scale * key[0] - bonus, *key[1:])
                    if best is None or key < best:
                        best, result = key, (mask, rx, ry)
                    if multi:
                        chosen.append((x, y))
                        if len(chosen) < top_k:
                            allowed &= allowed - 1
                            continue
                    break
                skipped += 1
                allowed &= allowed - 1
                if legacy_skip:
                    skip_column = skipped % 8 == 0
                else:
                    if col != last_col:
                        last_col, col_skips = col, 0
                    col_skips += 1
                    skip_column = col_skips >= per_col_skips
                if skip_column:
                    next_col_mask = -1 << ((col + 1) * self.stride)
                    if allowed & ~next_col_mask:
                        truncated = True
                    allowed &= next_col_mask
                    col_skips = 0
            if not found_for_mask and allowed:
                truncated = True
            # Only exhaustive failures survive a board change.
            if use_cache and not found_for_mask and not pruned:
                self._fail_ver[ident] = self.version
                self._fail_budget[ident] = budget
                if raw_empty or not truncated:
                    self._dead_masks.add(ident)
        if result is None or post_refine:
            return result
        mask, x, y = result
        if wedge_refine:
            return mask, *self.refine_wedge(mask, x, y)
        return mask, *self.refine(mask, x, y, enhanced=enhanced_refine)
