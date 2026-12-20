"""Offline release verification, driven through the same Qt window and subprocess."""
from pathlib import Path
from time import monotonic, sleep
from collections import Counter
from dataclasses import replace
import json
import traceback
import sys

from .style import BASE
from .validation import metrics, validate, min_distance
from .output import export_files
from .storage import load_project
from .drawings import import_file


def smoke(app,window,out:Path):
    out.mkdir(exist_ok=True,parents=True)
    results = {"frozen":bool(getattr(sys,"frozen",False)), "platform":app.platformName()}
    def record():
        (out/"smoke.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")

    def fail(message):
        raise RuntimeError(message)

    errors = []
    window.fail = errors.append
    def ready():
        end = monotonic()+45
        while window.job and monotonic()<end:
            app.processEvents()
            sleep(.015)
        app.processEvents()
        if errors or window.job or not window.current:
            fail(str(errors or "Solver failed to return a current plan"))
        issues = validate(window.project,window.plan)
        if issues:
            fail(str(issues))

    def capture(name):
        app.processEvents()
        if not window.grab().save(str(out/name)):
            fail("Failed to capture "+name)

    try:
        window.show()
        window.resize(1360,850)
        capture("主界面.png")
        if len(window.plan.placements)!=13 or validate(window.project,window.plan):
            fail("Invalid startup example")
        results["example"]=metrics(window.project,window.plan)
        window.new()
        for field,value in dict(width=100,height=90,margin=4,gap=2).items():
            window.fields[field].setValue(value)
        window.import_paths([BASE/"examples"/"直角件.svg"])
        if errors:
            fail(str(errors))
        part = window.project.parts[0]
        window.card_map[part.uid].qty.setValue(2)
        window.run_btn.click()
        ready()
        p,plan = window.project,window.plan
        info = metrics(p,plan)
        if info["waste"]!=344 or len(plan.placements)!=2 or min_distance(p,plan,1)!=2:
            fail(f"Bad L pair: {info}, {plan}")
        results["L"]=info
        capture("双L形校验.png")
        first = plan.placements[0]
        key = first.uid,first.copy
        if window.move_item(key,-200,0) or window.plan!=plan:
            fail("Illegal manual move was not rejected")
        window.item_action("lock",key)
        if key not in window.locks:
            fail("Lock failed")
        window.run_btn.click()
        ready()
        if first not in window.plan.placements:
            fail("A locked part moved")
        window.path = out/"移动后可重开.nest"
        if not window.save():
            fail("Project save failed")
        window.open_file(window.path)
        if window.plan!=load_project(window.path)[1] or key not in window.locks:
            fail("Project mismatch after reopen")
        results["manual_lock_reopen"]=True
        for ext in ("pdf","svg","dxf","csv"):
            export_files(window.project,window.plan,out/("排样图."+ext),replace_existing=True)
        vectors,_ = import_file(out/"排样图.dxf")
        if len(vectors)!=2 or any(abs(p.area-3600)>.001 for p in vectors):
            fail("DXF dimensions changed during roundtrip")
        results["dxf_roundtrip"]=[p.area for p in vectors]
        good = window.plan
        window.start_solve()
        window.cancel()
        app.processEvents()
        if good!=window.plan or window.job:
            fail("Cancel replaced the previous good plan")
        window.start_solve()
        window.fields["gap"].setValue(3)
        app.processEvents()
        if window.current or window.export_btn.isEnabled() or window.job is not None:
            fail("Outdated plan remained exportable")
        window.undo()
        if not window.current or good!=window.plan:
            fail("Cannot undo parameter change")
        results["cancel_stale_undo"]=True
        window.reset(*load_project(BASE/"examples"/"A4照片拼版.nest"),name="A4 照片拼版")
        window.start_solve()
        ready()
        p,plan = window.project,window.plan
        counts = Counter(x.sheet for x in plan.placements)
        if counts!={1:25,2:1}:
            fail(f"Unexpected photo count: {counts}")
        results["A4"]=dict(counts)
        capture("照片拼版.png")
        for ext in ("pdf","svg"):
            export_files(p,plan,out/("拼版."+ext),replace_existing=True)
        window.pages.setCurrentIndex(1)
        if window.sheet!=2 or len(window.canvas.entries)!=1:
            fail("Cannot switch to the second sheet")
        window.fields["sheets"].setValue(1)
        window.start_solve()
        ready()
        if len(window.plan.unplaced)!=1:
            fail("Expected one missing image")
        export_files(window.project,window.plan,out/"缺件版.pdf",partial=True,replace_existing=True)
        results["missing_report"]=(out/"缺件版-含未排件清单.csv").is_file()
        if not results["missing_report"]:
            fail("No shortage report")
        window.dirty = False
        window.example("实图衍生-300件")
        if not window.batch_panel.isVisible() or len(window.project.parts)!=300:
            fail("Batch list was not restored")
        window.resize(1480,890)
        capture("300件排样.png")
        window.select_part("Z04-001")
        capture("300件局部.png")
        window.canvas.fit()
        # Drop the saved plan and re-solve, so a comparison with that plan
        # cannot mask a failed or incomplete result from the frozen worker.
        original = window.plan
        window.reset(window.project,name="300 件重新求解")
        started=monotonic()
        window.run_btn.click()
        ready()
        p,plan = window.project,window.plan
        elapsed=monotonic()-started
        if len(plan.placements)!=300 or plan.unplaced or plan!=original:
            fail("Plan differs from deterministic source run")
        stats=metrics(p,plan)
        stats.update(placed=len(plan.placements),holes=sum(len(t.holes) for t in p.parts),
                     clearance=round(min_distance(p,plan,1),6),desktop_seconds=round(elapsed,3))
        if stats["holes"]!=3046 or stats["clearance"]<2:
            fail("Missing pockets or clearance problem")
        for ext in ("dxf","svg"):
            target,=export_files(p,plan,out/("300件."+ext),replace_existing=True)
            parts,_=import_file(target)
            if len(parts)!=300 or sum(len(t.holes) for t in parts)!=3046:
                fail("Bad batch round-trip: "+ext)
        results["batch"]=stats
        results["status"]="PASS"
        return 0
    except Exception:
        results["status"]="FAIL"
        results["traceback"]=traceback.format_exc()
        return 1
    finally:
        record()
        window.dirty = False
        window.close()
        app.processEvents()
