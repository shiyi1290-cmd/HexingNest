"""Reproducible, *non-production* variants of real plate-z DXF parts.

Reference designs: minilogique/plate-z, GPL-3.0, Git tree
75221da43333062acf844cedb5279af57833e4c4. Original DXF and license:
references/plate-z/. The derived sample designs are GPL-3.0 as well.

Every extension joins a selected physical mounting edge of the source. Its
profile and extra through-holes are new. The original hole pattern and the
original outline away from that joint are retained at a common scale.
"""
from dataclasses import replace
from math import hypot
from pathlib import Path
from random import Random

from shapely import LineString, Point, Polygon

from .drawings import import_file
from .model import Part, Project


ROOT = Path(__file__).resolve().parents[1] / "references" / "plate-z"
SOURCES = (
    ("2x front carrier.dxf", "前托臂"),
    ("2x spherical bearing brace.dxf", "球面轴承压环"),
    ("FBR2 bigplate X-plate.dxf", "横向跨梁"),
    ("front left stepper plate.dxf", "左前电机板"),
    ("front right stepper plate.dxf", "右前电机板"),
    ("rear carrier plate.dxf", "后托座"),
    ("rear stepper plate.dxf", "后电机板"),
)

# Mounting datums in each original DXF's local millimetres. Each tuple is
# (point A, point B, outward normal, depth of overlap with the parent).
_DATUM = {
    1: [((0,13.5),(0,28.5),(-1,0),1), ((1.1,29.72),(23,29.72),(0,1),1)],
    2: [((4,26),(22,26),(0,1),6)],
    3: [((90,0),(168,0),(0,-1),16), ((348,0),(426,0),(0,-1),16),
        ((200,0),(318,0),(0,-1),16)],
    4: [((2,0),(67,0),(0,-1),1), ((0,2),(0,68),(-1,0),1),
        ((2,70.4),(38.5,70.4),(0,1),1)],
    5: [((2,0),(67,0),(0,-1),1), ((69.5,2),(69.5,68),(1,0),1),
        ((31,70.4),(67,70.4),(0,1),1)],
    6: [((1,0),(34.4,0),(0,-1),1), ((0,1),(0,47),(-1,0),1),
        ((35.4,1),(35.4,47),(1,0),1)],
    7: [((12,70),(57,70),(0,1),1), ((10,31),(10,68),(-1,0),1),
        ((59,31),(59,68),(1,0),1)],
}

# Local profiles start at the left shoulder and return via the right one.
# Coordinates are relative to the independently varied shoulder span and
# projection. A bore is (start_u, start_v, end_u, end_v, radius fraction).
_FEATURES = (
    ("斜肩长槽", [(0,0),(.09,.72),(.22,1),(.78,1),(.91,.72),(1,0)],
     [(.32,.58,.68,.58,.09)]),
    ("双叉耳", [(0,0),(0,.88),(.08,1),(.28,1),(.33,.91),(.33,.41),
             (.41,.31),(.59,.31),(.67,.41),(.67,.91),(.72,1),(.92,1),(1,.88),(1,0)],
     [(.16,.73,.16,.73,.075),(.84,.73,.84,.73,.075)]),
    ("燕尾双孔", [(0,0),(.14,.25),(.14,.43),(-.11,.78),(-.11,.91),
              (-.03,1),(1.03,1),(1.11,.91),(1.11,.78),(.86,.43),(.86,.25),(1,0)],
     [(.15,.8,.15,.8,.08),(.85,.8,.85,.8,.08)]),
    ("偏心吊耳", [(0,0),(.16,.38),(.54,.94),(.67,1),(.84,.96),
              (1.05,.85),(1.13,.7),(1.13,.52),(1,.22),(1,0)],
     [(.79,.67,.79,.67,.15)]),
    ("台阶翼板", [(0,0),(0,.4),(.22,.4),(.22,.89),(.31,1),(.91,1),
              (1,.9),(1,0)], [(.42,.71,.78,.71,.085)]),
    ("宽头耳座", [(0,0),(.16,.15),(.16,.5),(-.18,.5),(-.18,.88),
              (-.08,1),(1.08,1),(1.18,.88),(1.18,.5),(.84,.5),(.84,.15),(1,0)],
     [(.02,.75,.18,.75,.08),(.82,.75,.98,.75,.08)]),
    ("侧开口板", [(0,0),(0,.31),(.44,.31),(.52,.4),(.52,.55),(.44,.64),
               (0,.64),(0,.9),(.09,1),(.84,1),(1,.77),(1,0)],
     [(.76,.28,.76,.72,.09)]),
    ("双斜撑", [(0,0),(0,.62),(.12,.93),(.25,1),(.34,.88),(.5,.61),
             (.66,.88),(.75,1),(.88,.93),(1,.62),(1,0)],
     [(.23,.43,.23,.65,.08),(.77,.43,.77,.65,.08)]),
)
_ANGLES = (0,90,180,270)
_SEQUENCE = (1,4,6,7,2,5,4,1,2,6,5,4,7,1,5,2,6,7,3)


def _feature(family, serial):
    return _FEATURES[(family + serial*5) % len(_FEATURES)]


def source_info(p: Part) -> dict:
    """Recover provenance from stable IDs, including after .nest round-trip."""
    key, serial = p.uid.split("-")
    family, serial = int(key[1:]), int(serial)
    original, label = SOURCES[family-1]
    change = "原尺寸；弧与圆按导入精度离散，保留原孔位"
    if serial:
        name, _, bores = _feature(family,serial)
        change = (f"{label}安装边增设{name}，增加{len(bores)}个孔/槽；"
                  f"保留原有孔组并整体调至 {p.width:g} × {p.height:g} mm")
    return dict(source=original, kind="衍生" if serial else "原图", change=change)


def _variant(part, family, serial, rng):
    """Draw a shoulder extension at a real edge; slots and ears are not scales of the DXF."""
    name, outline, bores = _feature(family, serial)
    a,b,normal,overlap = rng.choice(_DATUM[family])
    tx,ty = b[0]-a[0],b[1]-a[1]
    length = hypot(tx,ty)
    tx,ty = tx/length,ty/length
    span = length*rng.uniform(.57,.99)
    offset = (length-span)*rng.random()
    depth = span*rng.uniform(.42,1.4)
    if family == 3:
        depth = rng.uniform(14,34)
    if family == 2:
        depth *= .68

    def xy(u,v):
        s = offset+u*span
        return a[0]+tx*s+normal[0]*v*depth, a[1]+ty*s+normal[1]*v*depth

    shoulder = Polygon([xy(0,-overlap/depth),*[xy(*p) for p in outline],xy(1,-overlap/depth)])
    contour = Polygon(part.points).union(shoulder)
    if contour.geom_type!="Polygon" or contour.interiors:
        raise ValueError(f"{part.uid}/{serial}: attachment failed")
    holes = list(part.holes)
    for u,v,x,y,r in bores:
        start,end = xy(u,v),xy(x,y)
        axis = Point(start) if start==end else LineString([start,end])
        cut = axis.buffer(r*min(span,depth),quad_segs=5)
        holes.append(list(cut.exterior.coords)[:-1])
    uid = f"Z{family:02d}-{serial:03d}"
    label = f"{SOURCES[family-1][1]}·{name} {serial:02d}"
    return Part(uid,label,list(contour.exterior.coords)[:-1],angles=_ANGLES,holes=holes)


def _scaled(p, scale):
    ox = min(x for x,_ in p.points)
    oy = min(y for _,y in p.points)

    def ring(points):
        result = []
        for x,y in points:
            pt = round((x-ox)*scale,2),round((y-oy)*scale,2)
            if not result or result[-1]!=pt:
                result.append(pt)
        if result[-1]==result[0]:
            result.pop()
        return result

    return replace(p,points=ring(p.points),holes=[ring(r) for r in p.holes])


def make_reference_order(n=300) -> Project:
    """Use seven unscaled real outlines and n-7 individually constructed variants."""
    if n not in (200,256,300):
        raise ValueError("可选订单：200、256、300 件")
    project = Project(2440,1220,1,8,2)
    for i,(file,label) in enumerate(SOURCES,1):
        parts,assets = import_file(ROOT/file)
        original, = parts
        key = f"Z{i:02d}-000"
        project.parts.append(replace(original,uid=key,name=f"原图·{label}",angles=_ANGLES))
        # The original import ID contains a UUID. Give the embedded original a
        # stable key, retaining the curve-warning suffix from the CAD adapter.
        project.assets[f"{key}.arc04.dxf"] = next(iter(assets.values()))

    rng = Random(755921+n)
    counts = [0]*len(SOURCES)
    variants = []
    for i in range(n-len(SOURCES)):
        family = _SEQUENCE[i%len(_SEQUENCE)]
        counts[family-1] += 1
        p = _variant(project.parts[family-1],family,counts[family-1],rng)
        t = rng.random()
        scale = .62 + .50*t + 1.19*t**4
        if family==2:
            scale = .50 + 1.30*t**2
        elif family==3:
            scale = .40 + .52*t
        variants.append((p,scale))

    # Fix comparable loading across the three batches. Only the new designs
    # change size; the original drawings retain their measured dimensions.
    target = project.width*project.height*.79-sum(p.width*p.height for p in project.parts)
    def size(p,s,k):
        return min(s*k,505/max(p.width,p.height))
    lo,hi = .1,3.
    for _ in range(22):
        k = (lo+hi)/2
        if sum(p.width*p.height*size(p,s,k)**2 for p,s in variants)<target:
            lo = k
        else:
            hi = k
    project.parts.extend(_scaled(p,size(p,s,hi)) for p,s in variants)
    return project
