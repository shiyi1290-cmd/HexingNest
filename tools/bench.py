"""Small replayable benchmarks for the rectangular-stock release."""
from pathlib import Path
import sys
from dataclasses import replace
from statistics import median
from time import perf_counter
from json import dumps

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from nesting.examples import photos,elbow
from nesting.model import rectangle
from nesting.solver import solve
from nesting.validation import validate,metrics
from nesting.storage import load_project

paper,_,_ = load_project(root/"examples"/"A4照片拼版.nest")
paper = replace(paper,sheets=4,parts=[replace(paper.parts[0],qty=100)])
p,_ = elbow()
p = replace(p,width=500,height=260,sheets=2,parts=[replace(p.parts[0],qty=30)])
cases = {"100 cards":paper,"30 L":p}
results = []
for name,project in cases.items():
    for mode in ["box","contour"]:
        raw = replace(project,parts=[replace(t,points=rectangle(t.width,t.height)) for t in project.parts]) if mode=="box" else project
        timers = []
        for run in range(5):
            t=perf_counter()
            plan=solve(raw)
            timers.append(perf_counter()-t)
            assert not validate(project,plan) and not plan.unplaced
            assert timers[-1]<30
        m=metrics(project,plan)
        results.append({"case":name,"method":mode,"placed":len(plan.placements),
                        "sheets":m["sheets"],"waste_mm2":m["waste"],
                        "usage":round(m["usage"],6),"density":round(m["density"],6),
                        "median_ms":round(median(timers)*1000,2),"max_ms":round(max(timers)*1000,2)})
print(dumps(results,indent=2))
