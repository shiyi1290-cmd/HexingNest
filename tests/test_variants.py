"""Real source material, generated geometry and provenance must stay in sync."""
import pytest
from shapely import Polygon

from nesting.drawings import import_file
from nesting.storage import load_project, save_project
from nesting.validation import validate_input
from nesting.variants import ROOT, SOURCES, make_reference_order, source_info


@pytest.mark.parametrize("n", [200, 256, 300])
def test_real_references_and_new_features(n):
    project = make_reference_order(n)
    assert not validate_input(project)
    assert (project.width,project.height,project.sheets,project.margin,project.gap)==(2440,1220,1,8,2)
    assert len(project.by_id())==len(project.parts)==project.count==n
    assert len({tuple(p.points) for p in project.parts})==n
    assert len(project.assets)==7
    assert {p.angles for p in project.parts}=={(0,90,180,270)}
    # The physical scope is comparable across all three batches.
    span = [max(p.width,p.height) for p in project.parts]
    assert min(span)<25 and max(span)>517
    area = sum(p.width*p.height for p in project.parts)
    assert area/(project.width*project.height)==pytest.approx(.79, abs=.0001)
    original = {}
    for (filename,_),p in zip(SOURCES,project.parts[:7]):
        info = source_info(p)
        assert info["kind"]=="原图" and info["source"]==filename
        (ref,),assets=import_file(ROOT/filename)
        assert p.points==ref.points and p.holes==ref.holes
        assert next(iter(assets.values())) in project.assets.values()
        original[filename] = p
    assert [len(p.holes) for p in original.values()]==[6,1,15,12,12,10,9]
    families = set()
    for p in project.parts[7:]:
        info = source_info(p)
        assert info["kind"]=="衍生" and "增设" in info["change"]
        source = original[info["source"]]
        assert len(p.holes) > len(source.holes)
        assert Polygon(p.points,p.holes).is_valid
        families.add(info["source"])
    assert families==set(original)


def test_replay_and_reopen_keep_source_mapping(tmp_path):
    batch = make_reference_order(300)
    assert make_reference_order(300)==batch
    path = tmp_path/"300件带孔订单.nest"
    save_project(path,batch)
    reopened,plan,locks = load_project(path)
    assert batch==reopened and plan is None and not locks
    assert [source_info(p) for p in batch.parts]==[source_info(p) for p in reopened.parts]
