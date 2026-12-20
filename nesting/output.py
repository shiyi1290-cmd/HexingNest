"""One gate for all production exports, including explicit partial delivery."""
import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from .drawings import export_pdf, export_svg, export_dxf
from .validation import validate


def report(project, plan, path):
    parts = project.by_id()
    with Path(path).open("w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        out.writerow(["零件", "实例号", "状态", "板号", "X (mm)", "Y (mm)", "逆时针 (°)", "未排原因"])
        for group, placed in ((plan.placements,True), (plan.unplaced,False)):
            for item in group:
                name = parts[item.uid].name
                if name.lstrip().startswith(("=", "+", "-", "@")):
                    name = "'"+name
                out.writerow([name, f"{item.uid}#{item.copy}"] + (
                    ["已排",item.sheet,round(item.x,2),round(item.y,2),item.angle,""] if placed
                    else ["未排","","","","",item.reason]))


def export_files(project, plan, path, *, partial=False, replace_existing=False):
    path = Path(path)
    errors = validate(project,plan)
    if errors:
        raise ValueError("、".join(errors[:3]))
    if not plan.placements:
        raise ValueError("当前没有已排零件。")
    if plan.unplaced and not partial:
        raise ValueError("尚有未排件，请先确认是否导出部分方案。")
    path.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=path.parent, prefix=".hx-") as tmp:
        dest = Path(tmp)/path.name
        suffix = dest.suffix.lower()
        if suffix == ".pdf":
            export_pdf(project,plan,dest)
            files = [dest]
        elif suffix == ".svg":
            files = export_svg(project,plan,dest)
        elif suffix == ".dxf":
            if any(p.asset for p in project.parts):
                raise ValueError("DXF 仅支持矢量零件。含位图的工程请导出 PDF 或 SVG。")
            files = export_dxf(project,plan,dest)
            if isinstance(files,Path):
                files = [files]
        elif suffix == ".csv":
            report(project,plan,dest)
            files = [dest]
        else:
            raise ValueError("请选择 PDF、SVG、DXF 或 CSV。")
        if plan.unplaced and suffix != ".csv":
            listing = dest.with_name(dest.stem + "-含未排件清单.csv")
            report(project,plan,listing)
            files.append(listing)
        targets = [path.parent/f.name for f in files]
        conflicts = [p.name for p in targets if p.exists()]
        if conflicts and not replace_existing:
            raise FileExistsError("同名文件已存在："+"、".join(conflicts[:5]))
        for src,dst in zip(files,targets):
            os.replace(src,dst)
    return targets
