"""Compact nesting on an integer 0.01 mm grid.

Rectangular batches use maximal free rectangles. Orthogonal concave parts
are decomposed into vertical slabs; for each candidate X, blocked Y intervals
give feasible positions without constructing a polygon at every trial.
Other polygons use vertex and edge contacts with exact GEOS collision checks.
The search is deterministic, not a proof of global optimality.
"""
from dataclasses import dataclass, field, replace
from math import ceil, hypot, isqrt, isfinite
from shapely import Polygon, STRtree

from .model import Part, Project, Plan, Placement, Missing, oriented, world, oriented_contours, material_polygon


def grid(value):
    return round(value * 100)


def area(b):
    return (b[2]-b[0])*(b[3]-b[1]) if b else 0


def union(a, b):
    if not a:
        return b
    return min(a[0],b[0]),min(a[1],b[1]),max(a[2],b[2]),max(a[3],b[3])


def slabs(pts):
    """Disjoint interior rectangles for a simple orthogonal contour."""
    edges = list(zip(pts,pts[1:]+pts[:1]))
    if any(a!=x and b!=y for (a,b),(x,y) in edges):
        return None
    xs = sorted({x for x,_ in pts})
    strips = []
    for left,right in zip(xs,xs[1:]):
        ys = sorted(b for (a,b),(x,y) in edges if b==y and min(a,x)<=left and max(a,x)>=right)
        strips.extend((left,low,right,high) for low,high in zip(ys[::2],ys[1::2]))
    return strips


@dataclass
class Orientation:
    angle: int
    pts: tuple
    w: int
    h: int
    strips: list | None
    holes: tuple[tuple[tuple[int, int], ...], ...] = ()


def _valid_oriented_geometry(pts, holes) -> bool:
    outer_poly = Polygon(pts)
    if not outer_poly.is_valid or outer_poly.area <= 0:
        return False
    if not holes:
        return True
    material = Polygon(pts, holes)
    if not material.is_valid or material.area <= 0:
        return False
    hole_polys = [Polygon(h) for h in holes]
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


def poses(part):
    def canonical(ring):
        i = ring.index(min(ring))
        return ring[i:] + ring[:i]

    seen = set()
    result = []
    for angle in part.angles:
        try:
            outer_mm, holes_mm = oriented_contours(part, angle)
        except ValueError:
            if angle % 90 != 0:
                continue
            raise
        pts = tuple((grid(x), grid(y)) for x, y in outer_mm)
        holes = tuple(tuple((grid(x), grid(y)) for x, y in ring) for ring in holes_mm)
        if angle % 90 != 0 and not _valid_oriented_geometry(pts, holes):
            continue
        key = canonical(pts), tuple(sorted(map(canonical, holes)))
        if key in seen:
            continue
        seen.add(key)
        strips = slabs(pts) if not holes and angle % 90 == 0 else None
        w, h = max(x for x, _ in pts), max(y for _, y in pts)
        result.append(Orientation(angle, pts, w, h, strips, holes))
    return result


@dataclass
class Stock:
    bounds: tuple
    gap: int
    box: tuple | None = None
    strips: list = field(default_factory=list)
    geometry: list = field(default_factory=list)
    free: list = field(default_factory=list)
    entries: list = field(default_factory=list)
    pinned: bool = False
    only_orthogonal: bool = True

    def push(self, part, copy, i, pose, x, y, rectangles, locked=False):
        b = x,y,x+pose.w,y+pose.h
        self.box = union(self.box,b)
        self.pinned |= locked
        self.entries.append(Placement(part.uid,copy,i,x/100,y/100,pose.angle))
        if rectangles:
            self.cut(b)
            return
        pts = tuple((x+u,y+v) for u,v in pose.pts)
        self.geometry.append((b,Polygon(pts),pts))
        if pose.strips is not None:
            self.strips.extend((x+a,y+b,x+c,y+d) for a,b,c,d in pose.strips)
        else:
            self.only_orthogonal = False

    def cut(self, box):
        """Split the maximal free rectangles and prune covered ones."""
        x,y,u,v = box
        g = self.gap
        x,y,u,v = x-g,y-g,u+g,v+g
        result = set()
        for l,b,r,t in self.free:
            if x>=r or y>=t or u<=l or v<=b:
                result.add((l,b,r,t))
                continue
            if x>l:
                result.add((l,b,x,t))
            if u<r:
                result.add((u,b,r,t))
            if y>b:
                result.add((l,b,r,y))
            if v<t:
                result.add((l,v,r,t))
        self.free = []
        for rect in sorted(result,key=lambda b:(-area(b),b)):
            l,b,r,t = rect
            if not any(a<=l and k<=b and c>=r and d>=t for a,k,c,d in self.free):
                self.free.append(rect)

    def orthogonal(self, pose):
        """Sweep contact columns. Exact squared clearances include corner-to-corner distances."""
        left,bottom,right,top = self.bounds
        g = self.gap
        w,h = pose.w,pose.h
        xs = {left,right-w,self.box[0],self.box[2]-w}
        for l,b,r,t in self.strips:
            for a,_,c,_ in pose.strips:
                xs.update((r+g-a,l-g-c,l-a,r-c))
        for x in sorted(xs):
            if not left<=x<=right-w:
                continue
            blocked = []
            for l,b,r,t in self.strips:
                for a,k,c,d in pose.strips:
                    dx = max(x+a-r,l-x-c)
                    if dx>=g:
                        continue
                    # Y positions strictly inside (lo, hi) are forbidden.
                    pad = g if dx<=0 else isqrt(g*g-dx*dx-1)+1
                    blocked.append((b-d-pad,t-k+pad))
            low = bottom
            high = top-h
            # For a legal interval, choose either its highest point or the
            # location that expands the current enclosing box the least.
            for start,end in sorted(blocked):
                if end<=low:
                    continue
                if start>=low:
                    limit = min(start,high)
                    yield x,limit
                    candidate = max(low,min(limit,max(self.box[1],self.box[3]-h)))
                    if candidate!=limit:
                        yield x,candidate
                low = max(low,end)
                if low>high:
                    break
            if low<=high:
                yield x,high
                candidate = max(low,min(high,max(self.box[1],self.box[3]-h)))
                if candidate!=high:
                    yield x,candidate

    def polygon_candidates(self, pose, column_first):
        left,bottom,right,top = self.bounds
        high,right = top-pose.h,right-pose.w
        g = self.gap
        anchors = {(left,high),(left,bottom),(right,high),(right,bottom)}
        xs = {left,right}
        ys = {bottom,high}
        def normals(pts):
            for (x,y),(u,v) in zip(pts,pts[1:]+pts[:1]):
                length = hypot(u-x,v-y)
                if length and x!=u and y!=v:
                    yield (round((v-y)*g/length),round((x-u)*g/length))
        own = pose.pts[::max(1,ceil(len(pose.pts)/60))]
        offsets = {(0,0),(g,0),(-g,0),(0,g),(0,-g)}
        for b,shape,pts in self.geometry:
            x0,y0,x1,y1 = b
            xs.update((x0,x1+g,x0-g-pose.w,x1-pose.w))
            ys.update((y0,y1+g,y0-g-pose.h,y1-pose.h))
            dirs = offsets.copy()
            for dx,dy in list(normals(own))[:8]+list(normals(pts))[:8]:
                dirs.update(((dx,dy),(-dx,-dy)))
            for a,k in pts[::max(1,ceil(len(pts)/60))]:
                for u,v in own:
                    tx,ty = a-u,k-v
                    for dx,dy in dirs:
                        x,y = tx+dx,ty+dy
                        if left<=x<=right and bottom<=y<=high:
                            anchors.add((x,y))
        anchors.update((x,y) for x in sorted(xs)[:100] if left<=x<=right
                       for y in sorted(ys,reverse=True)[:100] if bottom<=y<=high)
        # Only the highest scoring valid candidate for this orientation is needed.
        for x,y in sorted(anchors,key=lambda pt:self.rank(*pt,pose,column_first))[:12000]:
            obj = None
            for b,other,_ in self.geometry:
                if max(x-b[2],b[0]-x-pose.w,y-b[3],b[1]-y-pose.h)>=g:
                    continue
                if obj is None:
                    obj = Polygon([(x+u,y+v) for u,v in pose.pts])
                if (g and obj.distance(other)<g-1e-9) or (not g and obj.relate_pattern(other,"T********")):
                    break
            else:
                yield x,y
                return

    def rank(self,x,y,pose,column_first):
        t = y+pose.h
        increment = area(union(self.box,(x,y,x+pose.w,t)))-area(self.box)
        return (x,-t,increment,pose.angle) if column_first else (increment,x,-t,pose.angle)

    def find(self, choices, rectangles, column_first, seed, bottom_first):
        left,bottom,right,top = self.bounds
        if not self.box:
            pose = choices[seed%len(choices)]
            return pose,left,bottom if bottom_first else top-pose.h
        best = None
        result = None
        for pose in choices:
            if rectangles:
                candidates = ((l,t-pose.h) for l,b,r,t in self.free
                              if l+pose.w<=r and b+pose.h<=t)
            elif self.only_orthogonal and pose.strips is not None:
                candidates = self.orthogonal(pose)
            else:
                candidates = self.polygon_candidates(pose,column_first)
            for x,y in candidates:
                key = self.rank(x,y,pose,column_first)
                if best is None or key<best:
                    best,result = key,(pose,x,y)
        return result

    def finish(self):
        if self.pinned or not self.box:
            return self.entries
        dx = self.bounds[0]-self.box[0]
        dy = self.bounds[3]-self.box[3]
        return [replace(p,x=(grid(p.x)+dx)/100,y=(grid(p.y)+dy)/100) for p in self.entries]


def score(project, plan):
    """Compare complete plans, counting each physical instance exactly once."""
    parts = project.by_id()
    boxes = {}
    dimensions = {}
    net = 0.
    for p in plan.placements:
        part = parts[p.uid]
        key = p.uid, p.angle
        if key not in dimensions:
            pts = oriented(part, p.angle)
            dimensions[key] = max(x for x, _ in pts), max(y for _, y in pts)
        w, h = dimensions[key]
        box = grid(p.x),grid(p.y),grid(p.x+w),grid(p.y+h)
        boxes[p.sheet] = union(boxes.get(p.sheet),box)
        net += part.area
    waste = sum(map(area,boxes.values()))/10000-net
    return len(plan.unplaced),len(boxes),round(waste,5)


def check_locks(project, fixed):
    parts = project.by_id()
    recorded = set()
    placed = {}
    for p in fixed:
        key = p.uid,p.copy
        label = f"{p.uid}#{p.copy}"
        part = parts.get(p.uid)
        if not part or type(p.copy) is not int or not 1<=p.copy<=part.qty or key in recorded:
            raise ValueError("锁定件不存在或重复："+label)
        if (type(p.angle) is not int or type(p.sheet) is not int
                or p.angle not in part.angles or not 1 <= p.sheet <= project.sheets):
            raise ValueError("锁定件角度或板号失效："+label)
        if not all(type(v) in (int, float) and isfinite(v) and abs(v-round(v, 2)) < 1e-10
                   for v in (p.x, p.y)):
            raise ValueError(f"Invalid lock coordinates: {label}")
        full_poly = material_polygon(part, p, allow_holes=True, scale=100)
        if full_poly.is_empty or not full_poly.is_valid or full_poly.area <= 0:
            raise ValueError(f"Invalid lock geometry: {label}")
        if p.angle % 90 != 0 and part.holes:
            outer_mm, holes_mm = oriented_contours(part, p.angle)
            pts = tuple((grid(x), grid(y)) for x, y in outer_mm)
            holes = tuple(tuple((grid(x), grid(y)) for x, y in ring) for ring in holes_mm)
            if not _valid_oriented_geometry(pts, holes):
                raise ValueError(f"Invalid lock geometry: {label}")
        poly = full_poly if project.allow_hole_nesting else material_polygon(
            part, p, allow_holes=False, scale=100)
        if poly.is_empty or not poly.is_valid or poly.area <= 0:
            raise ValueError(f"Invalid lock geometry: {label}")
        a,b,c,d = poly.bounds
        if min(a,b,grid(project.width)-c,grid(project.height)-d)<grid(project.margin):
            raise ValueError("锁定件越界或未满足边距："+label)
        for other in placed.setdefault(p.sheet,[]):
            if poly.relate_pattern(other,"T********") or poly.distance(other)<grid(project.gap)-1e-9:
                raise ValueError("锁定件冲突："+label)
        placed[p.sheet].append(poly)
        recorded.add(key)
    return recorded


def solve(project: Project, fixed=None, progress=None) -> Plan:
    # Full vertex cross-products grow too quickly for industrial batches.
    # Keep the specialized rectangle path for homogeneous photo orders.
    dense_batch = (project.count >= 18 or any(len(p.points)>35 for p in project.parts)) and (
            any(len(p.points)!=4 or abs(p.width*p.height-p.area)>1e-7 for p in project.parts))
    if (dense_batch or (project.allow_hole_nesting and any(p.holes for p in project.parts))
            or any(a % 90 for p in project.parts for a in p.angles)):
        from .dense import solve_dense
        return solve_dense(project,fixed,progress)
    fixed = tuple(fixed or ())
    pinned = check_locks(project,fixed)
    g,m = grid(project.gap),grid(project.margin)
    bounds = m,m,grid(project.width)-m,grid(project.height)-m
    by_id = project.by_id()
    choices = {}
    rectangles = True
    instances = []
    invalid = []
    for part in sorted(project.parts,key=lambda p:(-p.area,-max(p.width,p.height))):
        all_poses = poses(part)
        rectangles &= all(len(p.strips or [])==1 for p in all_poses)
        options = [p for p in all_poses if p.w<=bounds[2]-m and p.h<=bounds[3]-m]
        choices[part.uid] = options
        for copy in range(1,part.qty+1):
            if (part.uid,copy) in pinned:
                continue
            if options:
                instances.append((part,copy))
            else:
                invalid.append(Missing(part.uid,copy,"单件尺寸超限"))
    def pack(order, column_first, seed, bottom_first):
        stocks = {}
        def add(i):
            stocks[i] = Stock(bounds,g,free=[bounds])
            return stocks[i]
        for p in fixed:
            board = stocks.get(p.sheet) or add(p.sheet)
            part = by_id[p.uid]
            # A symmetric lock may intentionally use a different angle.
            pose = poses(replace(part,angles=(p.angle,)))[0]
            board.push(part,p.copy,p.sheet,pose,grid(p.x),grid(p.y),rectangles,True)
        missing = list(invalid)
        for part,copy in order:
            options = choices[part.uid]
            for i,board in stocks.items():
                result = board.find(options,rectangles,column_first,seed,bottom_first)
                if result:
                    break
            else:
                if len(stocks)==project.sheets:
                    missing.append(Missing(part.uid,copy,"搜索范围内未找到可用位置"))
                    continue
                i = next(n for n in range(1,project.sheets+1) if n not in stocks)
                board = add(i)
                result = board.find(options,rectangles,column_first,seed,bottom_first)
            pose,x,y = result
            board.push(part,copy,i,pose,x,y,rectangles)
        placed = [p for i in sorted(stocks) for p in stocks[i].finish()]
        return Plan(project.revision,placed,missing)

    if not instances:
        return Plan(project.revision,list(fixed),invalid)
    # Initial placement is largest-first, scanning down each column. Retest
    # orientations and concavity seeds before comparing whole-layout waste.
    trials = [(instances,True,0,False),(instances,False,0,False)]
    seed_count = len(choices[instances[0][0].uid])
    large = len(instances)>60
    for seed in range(seed_count):
        if seed:
            trials.append((instances,False,seed,False))
        if not rectangles and (not large or seed==0):
            trials.append((instances,False,seed,True))
    if len(project.parts)>1 and not large:
        by_span = sorted(instances,key=lambda item:-max(item[0].width,item[0].height))
        if by_span!=instances:
            trials.append((by_span,False,0,False))
        if not rectangles:
            trials.append((instances,True,0,True))
    # Try moving a whole part family earlier or later. Re-evaluate only
    # small orthogonal orders, where this is cheap and often frees a notch.
    if (len(project.parts)>1 and len(instances)<=32 and
            all(p.strips for variants in choices.values() for p in variants)):
        ids = list(dict.fromkeys(p.uid for p,_ in instances))
        for uid in ids[:6]:
            order = sorted(instances,key=lambda pair:pair[0].uid==uid)
            if order!=instances:
                trials.append((order,False,0,False))
                if not rectangles:
                    trials.append((order,False,0,True))
            front = sorted(instances,key=lambda pair:pair[0].uid!=uid)
            if front!=instances:
                trials.append((front,False,0,False))
    best = None
    for trial in trials:
        plan = pack(*trial)
        rank = score(project,plan)
        if best is None or rank<best[0]:
            best = (rank,plan)
        if rank==(0,1,0.0):
            break
    return best[1]
