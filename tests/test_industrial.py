"""The heavy demonstration orders are reproducible inputs, not solved fixtures."""
import pytest
from shapely import Polygon

from nesting.industrial import make_case
from nesting.validation import validate_input


@pytest.mark.parametrize("count,kinds", [(200,64), (256,144), (300,300)])
def test_industrial_order_geometry_and_distribution(count,kinds):
    project = make_case(count)
    assert project == make_case(count)
    assert not validate_input(project)
    assert (project.width,project.height,project.sheets,project.margin,project.gap)==(2440,1220,1,8,2)
    parts = project.parts
    assert project.count == count and len(parts)==kinds
    assert [p.uid for p in parts] == [f"P{i:03d}" for i in range(1,kinds+1)]
    assert len({tuple(p.points) for p in parts})==kinds
    assert len({p.name.split(" ",1)[1] for p in parts})>=28
    assert all(5<=len(p.points)<=55 and len(p.points)==len(set(p.points)) for p in parts)
    assert all(p.name.startswith(p.uid+" ") for p in parts)
    assert sum(p.qty for p in parts if Polygon(p.points).convex_hull.area-p.area>.01)>=count*.75
    assert sum(p.qty for p in parts if any(
        x!=u and y!=v for (x,y),(u,v) in zip(p.points,p.points[1:]+p.points[:1])
    ))>=count*.75
    assert max(p.area for p in parts) / min(p.area for p in parts) > 400
    assert sum(max(p.width,p.height)>=250 for p in parts)>=7
    assert sum(p.qty for p in parts if max(p.width,p.height)<36)>=15
    stock = project.width*project.height
    assert .74 < sum(p.qty*p.width*p.height for p in parts)/stock < .78
    assert .52 < sum(p.qty*p.area for p in parts)/stock < .64
    assert all(p.qty==1 for p in parts) if count==300 else any(p.qty>1 for p in parts)


def test_unsupported_industrial_order():
    with pytest.raises(ValueError,match="200"):
        make_case(250)
