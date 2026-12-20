"""Build a strictly unique 500-part mixed pool (300 existing + 200 varying-size new)
and evaluate 5 randomized 300-type, random-quantity nesting trials.
"""
from collections import Counter
from dataclasses import replace
from functools import lru_cache
import json
import os
from pathlib import Path
from random import Random
import sys
import time

from PIL import Image, ImageDraw, ImageFont
from shapely import LineString, Point, Polygon, STRtree, box, set_precision
from shapely.affinity import translate

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nesting.industrial import _PROFILES
from nesting.model import Part, Placement, Project, normalize, oriented, rectangle, world, world_holes
from nesting.solver import solve
from nesting.storage import load_project, save_project
from nesting.validation import metrics, min_distance, validate, validate_input

OUT = ROOT / "qa" / "mixed_500"
SOURCE_NEST = ROOT / "examples" / "实图衍生-300件.nest"
STOCK_W, STOCK_H, STOCK_SHEETS, MARGIN, GAP = 2440.0, 1220.0, 8, 8.0, 2.0
TIERS = (
    (1, "微小型 (14–42 mm)", 35, 14.0, 42.0, False),
    (2, "中小型 (45–135 mm)", 65, 45.0, 135.0, True),
    (3, "中大型 (140–320 mm)", 65, 140.0, 320.0, True),
    (4, "超大件 (330–640 mm)", 35, 330.0, 640.0, True),
)
TRIAL_SEEDS = (101, 202, 303, 404, 505)


def canonical_sig(part: Part) -> bytes:
    """4-rotation-invariant canonical WKB signature on the 0.01 mm grid."""
    sigs = []
    for angle in (0, 90, 180, 270):
        outer = oriented(part, angle)
        holes = world_holes(part, Placement(part.uid, 1, 1, 0, 0, angle))
        geom = Polygon(outer, holes)
        x0, y0 = geom.bounds[:2]
        geom = set_precision(translate(geom, -x0, -y0), 0.01).normalize()
        sigs.append(geom.wkb)
    return min(sigs)


def _snap_ring(coords) -> list[tuple[float, float]]:
    ring = []
    for x, y in coords:
        pt = (round(float(x), 2), round(float(y), 2))
        if not ring or ring[-1] != pt:
            ring.append(pt)
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring.pop()
    return ring


def _make_holes(poly: Polygon, rng: Random, w: float, h: float) -> list[list[tuple[float, float]]]:
    wall = max(4.5, min(w, h) * 0.10)
    safe = poly.buffer(-wall)
    if safe.is_empty or safe.area < 80:
        return []
    min_x, min_y, max_x, max_y = safe.bounds
    target = rng.randint(1, 4)
    accepted_polys: list[Polygon] = []
    accepted_rings: list[list[tuple[float, float]]] = []
    max_r = max(2.2, min(w, h) * 0.14)
    for _ in range(45):
        if len(accepted_rings) >= target:
            break
        cx = rng.uniform(min_x, max_x)
        cy = rng.uniform(min_y, max_y)
        r = rng.uniform(max(2.0, max_r * 0.35), max_r)
        if rng.random() < 0.45:
            span = r * rng.uniform(0.8, 2.2)
            theta = 0.0 if rng.random() < 0.5 else 1.57079632679
            dx = (span / 2) * (1.0 if theta == 0.0 else 0.0)
            dy = (span / 2) * (0.0 if theta == 0.0 else 1.0)
            raw = LineString([(cx - dx, cy - dy), (cx + dx, cy + dy)]).buffer(r * 0.72, quad_segs=5)
        else:
            raw = Point(cx, cy).buffer(r, quad_segs=5)
        ring = _snap_ring(list(raw.exterior.coords)[:-1])
        if len(ring) < 3:
            continue
        hp = Polygon(ring)
        if not hp.is_valid or hp.area <= 4.0:
            continue
        if not poly.contains_properly(hp):
            continue
        if poly.exterior.distance(hp) < max(2.5, wall * 0.5):
            continue
        if any(hp.intersects(other) or hp.distance(other) < 3.0 for other in accepted_polys):
            continue
        accepted_polys.append(hp)
        accepted_rings.append(ring)
    return accepted_rings


def _build_pool() -> tuple[list[Part], dict]:
    base_proj, _, _ = load_project(SOURCE_NEST)
    existing = [replace(p, qty=1) for p in base_proj.parts]
    assert len(existing) == 300, len(existing)

    seen_uids = set()
    seen_sigs = set()
    for p in existing:
        assert p.uid not in seen_uids, f"Duplicate existing UID: {p.uid}"
        sig = canonical_sig(p)
        assert sig not in seen_sigs, f"Duplicate existing geometry: {p.uid}"
        seen_uids.add(p.uid)
        seen_sigs.add(sig)

    rng = Random(20261219)
    new_parts: list[Part] = []
    tier_meta: dict[str, int] = {}
    serial = 0
    for tier_id, tier_label, count, lo, hi, allow_holes in TIERS:
        built = 0
        attempts = 0
        while built < count:
            attempts += 1
            assert attempts < count * 80, f"Too many attempts in tier {tier_id}"
            fam_idx = rng.randrange(len(_PROFILES))
            name, base_aspect, sketch = _PROFILES[fam_idx]
            target_long = rng.uniform(lo, hi)
            aspect = max(1.05, base_aspect * rng.uniform(0.78, 1.25))
            # Keep extreme aspect beams feasible inside 2440 x 1220
            w, h = target_long, max(8.0, target_long / aspect)
            lift = rng.uniform(-0.14, 0.14)
            shift = rng.uniform(-0.14, 0.14)
            pts = [
                (w * x * (1.0 + shift * (1.0 - x / 100.0)) / 100.0,
                 h * y * (1.0 + lift * (1.0 - y / 100.0)) / 100.0)
                for x, y in sketch
            ]
            if rng.random() < 0.35:
                pts = [(-y, x) for x, y in pts]
            pts = normalize(pts)
            # Drop duplicate adjacent vertices after 0.01 mm rounding
            pts = _snap_ring(pts)
            if len(pts) < 3:
                continue
            pts = normalize(pts)
            poly = Polygon(pts)
            if not poly.is_valid or poly.area <= 15.0:
                continue
            if max(poly.bounds[2] - poly.bounds[0], poly.bounds[3] - poly.bounds[1]) > STOCK_W - 2 * MARGIN:
                continue
            pw = max(x for x, _ in pts)
            ph = max(y for _, y in pts)
            holes = _make_holes(poly, rng, pw, ph) if (allow_holes and rng.random() < 0.45) else []
            angles = (0, 180) if rng.random() < 0.12 else (0, 90, 180, 270)
            uid = f"M{serial + 1:03d}"
            cand = Part(uid, f"新件·{name} T{tier_id}-{built + 1:02d}", pts, 1, angles, holes=holes)
            if validate_input(Project(STOCK_W, STOCK_H, STOCK_SHEETS, MARGIN, GAP, [cand])):
                continue
            sig = canonical_sig(cand)
            if sig in seen_sigs or uid in seen_uids:
                continue
            seen_uids.add(uid)
            seen_sigs.add(sig)
            new_parts.append(cand)
            tier_meta[uid] = tier_id
            built += 1
            serial += 1

    pool = existing + new_parts
    assert len(pool) == 500
    assert len({p.uid for p in pool}) == 500
    assert len({canonical_sig(p) for p in pool}) == 500
    pool_errors = validate_input(Project(STOCK_W, STOCK_H, STOCK_SHEETS, MARGIN, GAP, pool))
    assert not pool_errors, pool_errors[:5]

    pool_proj = Project(STOCK_W, STOCK_H, STOCK_SHEETS, MARGIN, GAP, pool)
    save_project(OUT / "零件池-500种无重复.nest", pool_proj)
    long_sides_z = [max(p.width, p.height) for p in existing]
    long_sides_m = [max(p.width, p.height) for p in new_parts]
    summary = {
        "total_types": len(pool),
        "existing_types": len(existing),
        "new_types": len(new_parts),
        "unique_uids": len({p.uid for p in pool}),
        "unique_canonical_sigs": len({canonical_sig(p) for p in pool}),
        "existing_holes": sum(len(p.holes) for p in existing),
        "new_holes": sum(len(p.holes) for p in new_parts),
        "new_parts_with_holes": sum(1 for p in new_parts if p.holes),
        "existing_long_side_mm": [round(min(long_sides_z), 2), round(max(long_sides_z), 2)],
        "new_long_side_mm": [round(min(long_sides_m), 2), round(max(long_sides_m), 2)],
        "tiers": [
            {
                "tier": tid,
                "label": lbl,
                "count": sum(1 for p in new_parts if tier_meta[p.uid] == tid),
                "with_holes": sum(1 for p in new_parts if tier_meta[p.uid] == tid and p.holes),
                "long_side_range_mm": [
                    round(min(max(p.width, p.height) for p in new_parts if tier_meta[p.uid] == tid), 2),
                    round(max(max(p.width, p.height) for p in new_parts if tier_meta[p.uid] == tid), 2),
                ],
            }
            for tid, lbl, *_ in TIERS
        ],
    }
    print(
        f"POOL OK: {summary['total_types']} unique types "
        f"(Z={summary['existing_types']}, M={summary['new_types']}), "
        f"holes={summary['existing_holes'] + summary['new_holes']} "
        f"(M_with_holes={summary['new_parts_with_holes']})",
        flush=True,
    )
    return pool, {"summary": summary, "tier_meta": tier_meta}


def _as_boxes(p: Project) -> Project:
    return replace(p, parts=[replace(q, points=rectangle(q.width, q.height), holes=[]) for q in p.parts])


def _sheet_stats(proj: Project, plan) -> list[dict]:
    pmap = proj.by_id()
    used_sheets = sorted({x.sheet for x in plan.placements})
    rows = []
    for s in used_sheets:
        items = [x for x in plan.placements if x.sheet == s]
        m = metrics(proj, plan, s)
        d = min_distance(proj, plan, s)
        max_x = max(max(x for x, _ in world(pmap[pl.uid], pl)) for pl in items)
        rows.append({
            "sheet": s,
            "count": len(items),
            "density": round(m["density"], 6),
            "usage": round(m["usage"], 6),
            "waste": round(m["waste"], 2),
            "right_free_mm": round(proj.width - max_x, 2),
            "min_gap_mm": round(d, 4) if d is not None else None,
        })
    return rows


@lru_cache(None)
def _font(size: int, bold: bool = False):
    name = "msyhbd.ttc" if bold else "msyh.ttc"
    return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)


def _render_pool_overview(pool: list[Part], tier_meta: dict[str, int]):
    W, H = 1720, 1080
    S = 2
    img = Image.new("RGB", (W * S, H * S), "#f4f7fa")
    d = ImageDraw.Draw(img)

    # Header
    d.rectangle((0, 0, W * S, 96 * S), fill="#0e2233")
    d.rectangle((36 * S, 26 * S, 43 * S, 69 * S), fill="#54d7c4")
    d.text((58 * S, 36 * S), "500 种无重复混合零件池  ·  规格采样展示", fill="white", font=_font(28 * S, True), anchor="lm")
    d.text((58 * S, 68 * S), "原有 300 种（plate-z 实图与衍生，青绿色）  +  新增 200 种多尺寸异形件（T1–T4 四档，橙/蓝/紫/红）",
           fill="#cfe0eb", font=_font(15 * S), anchor="lm")

    new_parts = [p for p in pool if p.uid.startswith("M")]
    old_parts = [p for p in pool if p.uid.startswith("Z")]

    groups = [
        ("原有 Z 系列（抽取展示 8 种）", old_parts[:4] + old_parts[60:64], "#5cc4b5", "#0e6d65"),
        ("新增 T1 · 微小型 (14–42 mm)", [p for p in new_parts if tier_meta[p.uid] == 1][:8], "#a5cf88", "#4d7832"),
        ("新增 T2 · 中小型 (45–135 mm)", [p for p in new_parts if tier_meta[p.uid] == 2][:8], "#92bff0", "#315f98"),
        ("新增 T3 · 中大型 (140–320 mm)", [p for p in new_parts if tier_meta[p.uid] == 3][:8], "#f4bf80", "#995314"),
        ("新增 T4 · 超大件 (330–640 mm)", [p for p in new_parts if tier_meta[p.uid] == 4][:8], "#ee9f95", "#9d3c33"),
    ]
    top = 114
    row_h = 186
    for gi, (title, items, fill, edge) in enumerate(groups):
        y0 = top + gi * row_h
        d.rounded_rectangle((28 * S, y0 * S, (W - 28) * S, (y0 + row_h - 14) * S),
                            radius=10 * S, fill="white", outline="#dce5ec", width=S)
        d.text((46 * S, (y0 + 22) * S), title, fill="#1b3144", font=_font(15 * S, True), anchor="lm")
        d.text(((W - 46) * S, (y0 + 22) * S), "各自按框内自适应缩放展示（注意右上标注实际毫米尺寸）",
               fill="#788e9e", font=_font(12 * S), anchor="rm")
        cell_w = (W - 88) / 8
        for ci, p in enumerate(items):
            cx0 = 44 + ci * cell_w
            cy0 = y0 + 38
            cw, ch = cell_w - 10, 122
            d.rounded_rectangle((cx0 * S, cy0 * S, (cx0 + cw) * S, (cy0 + ch) * S),
                                radius=7 * S, fill="#f7fafc", outline="#e6eef3", width=S)
            pw, ph = p.width, p.height
            scale = min((cw - 18) / max(pw, 1e-3), (ch - 42) / max(ph, 1e-3))
            ox = cx0 + (cw - pw * scale) / 2
            oy = cy0 + 8 + (ch - 38 - ph * scale) / 2
            def tr(ring):
                return [(round((ox + x * scale) * S), round((oy + (ph - y) * scale) * S)) for x, y in ring]
            d.polygon(tr(p.points), fill=fill, outline=edge, width=max(1, round(1.2 * S)))
            for hole in p.holes:
                d.polygon(tr(hole), fill="#f7fafc", outline=edge, width=max(1, round(0.9 * S)))
            label = f"{p.uid} · {len(p.holes)}孔" if p.holes else p.uid
            dim = f"{pw:.0f}×{ph:.0f} mm"
            d.text(((cx0 + cw / 2) * S, (cy0 + ch - 23) * S), label, fill="#1b3144", font=_font(11 * S, True), anchor="mm")
            d.text(((cx0 + cw / 2) * S, (cy0 + ch - 9) * S), dim, fill="#5f7688", font=_font(10.5 * S), anchor="mm")

    img.resize((W, H), Image.Resampling.LANCZOS).save(OUT / "pool_500_overview.png")


def _sheet_geometry(proj, plan):
    pmap = proj.by_id()
    for sheet in sorted({p.sheet for p in plan.placements}):
        items = [p for p in plan.placements if p.sheet == sheet]
        outer = [Polygon(world(pmap[p.uid], p)) for p in items]
        holes = [[Polygon(h) for h in world_holes(pmap[p.uid], p)] for p in items]
        owners = [i for i, rings in enumerate(holes) for _ in rings]
        children = {}
        if owners:
            tree = STRtree([h for rings in holes for h in rings])
            # within(child, hole) is the inverse of contains(hole, child).
            for child, hid in tree.query(outer, predicate="within").T:
                parent = owners[hid]
                if child != parent:
                    children.setdefault(parent, set()).add(int(child))
        yield sheet, outer, holes, children


def count_hole_nested(proj: Project, plan) -> int:
    return sum(len(set().union(*children.values()))
               for _, _, _, children in _sheet_geometry(proj, plan))


def _render_hole_closeup(proj: Project, plan, out_path: Path, title: str = "孔内套料与紧贴细节放大"):
    sheets = list(_sheet_geometry(proj, plan))
    best = None
    has_children = any(children for _, _, _, children in sheets)
    for sheet, outer, holes, children in sheets:
        nested = set().union(*children.values())
        tree = STRtree(outer)
        for i in (children if has_children else range(len(outer))):
            left, bottom, right, top = outer[i].bounds
            w = min(proj.width, max(550, right - left + 40) if has_children else 550)
            h = min(proj.height, max(360, top - bottom + 40) if has_children else 360)
            x = min(proj.width - w, max(0, (left + right - w) / 2))
            y = min(proj.height - h, max(0, (bottom + top - h) / 2))
            region = box(x, y, x + w, y + h)
            visible = tree.query(region, predicate="intersects")
            inside = {j for j in nested if region.covers(outer[j])}
            score = (len(children.get(i, ())), len(inside), len(visible))
            if best is None or score > best[0]:
                best = score, sheet, outer, holes, children, inside, visible, x, y, w, h
    if best is None:
        raise ValueError("没有可放大的排样零件")
    _, sheet, outer, holes, children, inside, visible, x, y, w, h = best
    S = 2
    img = Image.new("RGB", (1440 * S, 960 * S), "#edf2f6")
    d = ImageDraw.Draw(img)
    gap = min_distance(proj, plan, sheet)
    clearance = "—" if gap is None else f"{gap:.2f} mm"
    d.rectangle((0, 0, 1440 * S, 100 * S), fill="#0e2233")
    d.text((36 * S, 32 * S), title, font=_font(28 * S, True), fill="white", anchor="lm")
    subtitle = (f"板 {sheet:02d}   ·   视窗 {w:.1f} × {h:.1f} mm   ·   孔内套料 {len(inside)} 件"
                f"   ·   全板最小净距 {clearance}   ·   橙色为孔内零件")
    d.text((36 * S, 73 * S), subtitle, font=_font(17 * S), fill="#cfe0eb", anchor="lm")
    scale = S * min(1392 / w, 812 / h)
    crop = Image.new("RGB", (round(w * scale), round(h * scale)), "#fff7e8")
    draw = ImageDraw.Draw(crop)

    def pixels(poly):
        return [(round((a - x) * scale), round((y + h - b) * scale))
                for a, b in poly.exterior.coords]

    for j in sorted(visible, key=lambda k: -outer[k].area):
        fill, edge = ("#f4ad60", "#944519") if j in inside else (
            ("#5cc4b5", "#0e6d65") if j in children else ("#abcded", "#396488"))
        draw.polygon(pixels(outer[j]), fill=fill, outline=edge, width=2 * S)
        for hole in holes[j]:
            draw.polygon(pixels(hole), fill="white", outline=edge, width=S)
    img.paste(crop, ((img.width - crop.width) // 2, (1060 * S - crop.height) // 2))
    img.resize((1440, 960), Image.Resampling.LANCZOS).save(out_path)


def _render_trial_sheets(proj: Project, plan, trial_idx: int, seed: int):
    pmap = proj.by_id()
    sheets = sorted({x.sheet for x in plan.placements})
    cols = 2 if len(sheets) > 1 else 1
    rows_n = (len(sheets) + cols - 1) // cols
    W = 1760
    sheet_w = 815 if cols == 2 else 1400
    sheet_h = round(sheet_w * proj.height / proj.width)
    card_h = sheet_h + 76
    H = 122 + rows_n * (card_h + 18) + 28
    S = 2
    img = Image.new("RGB", (W * S, H * S), "#f4f7fa")
    d = ImageDraw.Draw(img)

    m_all = metrics(proj, plan)
    nested_cnt = count_hole_nested(proj, plan)
    d.rectangle((0, 0, W * S, 96 * S), fill="#0e2233")
    d.rectangle((36 * S, 26 * S, 43 * S, 69 * S), fill="#f4bf80")
    d.text((58 * S, 36 * S), f"第 {trial_idx} 轮随机抽样排样结果（种子 {seed}）",
           fill="white", font=_font(28 * S, True), anchor="lm")
    d.text(
        (58 * S, 68 * S),
        f"300 种无重复零件 · 随机数量合计 {proj.count} 件 · 用板 {m_all['sheets']} 张 · "
        f"整体紧密度 {m_all['density']:.2%} · 整板利用率 {m_all['usage']:.2%} · 零缺件"
        + (f" · 孔内套料 {nested_cnt} 件" if nested_cnt else ""),
        fill="#cfe0eb", font=_font(15 * S), anchor="lm",
    )
    # Legend
    lx = W - 36
    for txt, color in (("新增 M 系列 (含异形/孔)", "#f4bf80"), ("原有 Z 系列 (plate-z)", "#5ec6b7")):
        d.text((lx * S, 48 * S), txt, fill="#e6f1f8", font=_font(13.5 * S), anchor="rm")
        tw = d.textlength(txt, font=_font(13.5 * S)) / S
        d.rounded_rectangle(((lx - tw - 24) * S, 40 * S, (lx - tw - 8) * S, 56 * S), radius=3 * S, fill=color)
        lx -= tw + 46

    z_colors = [("#5cc4b5", "#0e6d65"), ("#81c8da", "#24667d"), ("#a5cf88", "#4d7832")]
    m_colors = [("#f4bf80", "#995314"), ("#ee9f95", "#9d3c33"), ("#92bff0", "#315f98"), ("#baade9", "#614b9b")]

    for idx, s in enumerate(sheets):
        r, c = divmod(idx, cols)
        total_w = cols * sheet_w + (cols - 1) * 30
        x0 = (W - total_w) / 2 + c * (sheet_w + 30)
        y0 = 114 + r * (card_h + 18)
        d.rounded_rectangle((x0 * S, y0 * S, (x0 + sheet_w) * S, (y0 + card_h) * S),
                            radius=10 * S, fill="white", outline="#dce5ec", width=S)
        items = [x for x in plan.placements if x.sheet == s]
        items.sort(key=lambda pl: -Polygon(world(pmap[pl.uid], pl)).area)
        sm = metrics(proj, plan, s)
        sd = min_distance(proj, plan, s)
        d.text((x0 * S + 16 * S, (y0 + 24) * S), f"板 {s:02d}  ·  {len(items)} 件",
               fill="#1b3144", font=_font(16 * S, True), anchor="lm")
        stat_txt = f"紧密度 {sm['density']:.2%}  ·  整板利用 {sm['usage']:.2%}  ·  最小净距 {sd:.2f} mm" if sd is not None else f"紧密度 {sm['density']:.2%}"
        d.text(((x0 + sheet_w - 16) * S, (y0 + 24) * S), stat_txt,
               fill="#0a877a", font=_font(12.5 * S, True), anchor="rm")
        bx = x0 + 16
        by = y0 + 48
        bw = sheet_w - 32
        bh = bw * proj.height / proj.width
        scale = bw / proj.width
        d.rectangle((bx * S, by * S, (bx + bw) * S, (by + bh) * S), fill="#f3f6f8", outline="#95abb9", width=S)
        pts_all = [pt for pl in items for pt in world(pmap[pl.uid], pl)]
        l_x = min(a for a, _ in pts_all)
        r_x = max(a for a, _ in pts_all)
        b_y = min(b for _, b in pts_all)
        t_y = max(b for _, b in pts_all)
        d.rectangle(
            ((bx + l_x * scale) * S, (by + (proj.height - t_y) * scale) * S,
             (bx + r_x * scale) * S, (by + (proj.height - b_y) * scale) * S),
            fill="#fff4df", outline="#c99a49", width=max(1, round(0.8 * S)),
        )
        for pl in items:
            part = pmap[pl.uid]
            h_idx = sum(ord(ch) for ch in part.uid)
            fill, edge = z_colors[h_idx % len(z_colors)] if part.uid.startswith("Z") else m_colors[h_idx % len(m_colors)]
            def tr(ring):
                return [(round((bx + a * scale) * S), round((by + (proj.height - b) * scale) * S)) for a, b in ring]
            d.polygon(tr(world(part, pl)), fill=fill, outline=edge, width=max(1, round(0.7 * S)))
            for hole in world_holes(part, pl):
                d.polygon(tr(hole), fill="white", outline=edge, width=max(1, round(0.5 * S)))

    img.resize((W, H), Image.Resampling.LANCZOS).save(OUT / f"trial_{trial_idx:02d}_sheets.png")


def _capture_desktop(nest_path: Path, png_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from nesting.style import setup
    from nesting.window import Window
    app = QApplication.instance() or QApplication(["mixed-capture"])
    setup(app)
    win = Window()
    win.resize(1440, 860)
    win.open_file(nest_path)
    win.show()
    app.processEvents()
    assert win.batch_panel.isVisible() and win.batch_panel.model.rowCount() == 300
    assert win.grab().save(str(png_path))
    win.dirty = False
    win.close()
    app.processEvents()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pool, meta = _build_pool()
    tier_meta = meta["tier_meta"]
    _render_pool_overview(pool, tier_meta)

    trials = []
    for k, seed in enumerate(TRIAL_SEEDS, 1):
        rng = Random(seed)
        sampled = rng.sample(pool, 300)
        assert len({p.uid for p in sampled}) == 300
        assert len({canonical_sig(p) for p in sampled}) == 300
        parts = [
            replace(p, qty=rng.choices([1, 2, 3, 4, 5], weights=[45, 28, 15, 8, 4])[0])
            for p in sampled
        ]
        proj = Project(STOCK_W, STOCK_H, STOCK_SHEETS, MARGIN, GAP, parts)
        t0 = time.perf_counter()
        plan = solve(proj)
        elapsed = time.perf_counter() - t0
        errs = validate(proj, plan)
        assert not errs, f"Trial {k} validation failed: {errs[:3]}"
        assert len(plan.placements) == proj.count and not plan.unplaced, f"Trial {k} incomplete: {len(plan.unplaced)}"
        m = metrics(proj, plan)
        sheet_rows = _sheet_stats(proj, plan)
        for row in sheet_rows:
            assert row["min_gap_mm"] is None or row["min_gap_mm"] >= GAP - 1e-6, row
        min_gap_all = min(r["min_gap_mm"] for r in sheet_rows if r["min_gap_mm"] is not None)

        # Bounding-box baseline (evaluated on true contours)
        bt0 = time.perf_counter()
        box_plan = solve(_as_boxes(proj))
        b_elapsed = time.perf_counter() - bt0
        assert not validate(proj, box_plan), f"Trial {k} box baseline invalid"
        bm = metrics(proj, box_plan)
        b_unplaced = len(box_plan.unplaced)

        nest_path = OUT / f"trial_{k:02d}.nest"
        save_project(nest_path, proj, plan)
        assert load_project(nest_path) == (proj, plan, set())

        qty_hist = dict(sorted(Counter(p.qty for p in parts).items()))
        z_types = sum(1 for p in parts if p.uid.startswith("Z"))
        m_types = sum(1 for p in parts if p.uid.startswith("M"))
        z_inst = sum(p.qty for p in parts if p.uid.startswith("Z"))
        m_inst = sum(p.qty for p in parts if p.uid.startswith("M"))
        sides = [max(p.width, p.height) for p in parts]
        rec = {
            "trial": k,
            "seed": seed,
            "types": len(parts),
            "existing_Z_types": z_types,
            "new_M_types": m_types,
            "existing_Z_instances": z_inst,
            "new_M_instances": m_inst,
            "total_instances": proj.count,
            "qty_histogram": {str(a): b for a, b in qty_hist.items()},
            "total_holes": sum(len(p.holes) * p.qty for p in parts),
            "long_side_min_mm": round(min(sides), 2),
            "long_side_max_mm": round(max(sides), 2),
            "sheets_used": m["sheets"],
            "density": round(m["density"], 6),
            "usage": round(m["usage"], 6),
            "waste_mm2": round(m["waste"], 2),
            "min_clearance_mm": round(min_gap_all, 4),
            "solve_seconds": round(elapsed, 3),
            "box_sheets_used": bm["sheets"],
            "box_unplaced": b_unplaced,
            "box_density": round(bm["density"], 6),
            "box_usage": round(bm["usage"], 6),
            "box_waste_mm2": round(bm["waste"], 2),
            "box_solve_seconds": round(b_elapsed, 3),
            "sheets_saved": bm["sheets"] - m["sheets"] if not b_unplaced else None,
            "waste_reduction": round(1.0 - m["waste"] / bm["waste"], 6) if (not b_unplaced and bm["waste"] > 0) else None,
            "per_sheet": sheet_rows,
        }
        trials.append(rec)
        print(
            f"TRIAL {k} (seed={seed}): Z={z_types}({z_inst}) + M={m_types}({m_inst}) = {proj.count} pcs | "
            f"sheets={m['sheets']} (box={bm['sheets']}, unplaced={b_unplaced}) | "
            f"density={m['density']:.2%} vs box {bm['density']:.2%} | "
            f"usage={m['usage']:.2%} | min_gap={min_gap_all:.2f} mm | {elapsed:.2f}s",
            flush=True,
        )
        if k == 1:
            _render_trial_sheets(proj, plan, k, seed)
            _capture_desktop(nest_path, OUT / "desktop_trial_01.png")

    result = {
        "stock": {"width_mm": STOCK_W, "height_mm": STOCK_H, "max_sheets": STOCK_SHEETS, "margin_mm": MARGIN, "gap_mm": GAP},
        "pool": meta["summary"],
        "trials": trials,
    }
    (OUT / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("ALL 5 TRIALS VERIFIED AND SAVED TO", OUT, flush=True)


if __name__ == "__main__":
    main()
