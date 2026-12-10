#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_case.py — 科研数据图表：平台评测入口（题面写作08 那套契约）

题面 Runtime contract（逐字）：
  Skill 装到 /skills/weekly-skill，输入 /input/case.json 与 task.md，
  工作目录 /app/work，产物放 /app/output，其中 result.json 要带 case_id 与
  output_contract 的全部字段。

一条命令：
  python scripts/run_case.py                 # 自动探测输入与可写输出根
  python scripts/run_case.py --input <目录> --out <目录>

链路：读源表 → 定列映射 → 摊图元（带单元格坐标）→ 出图 → 标注校验 → 导出 + 预览
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import dataio          # noqa: E402
import lint_fig        # noqa: E402
import mapping         # noqa: E402
import render          # noqa: E402
import spec            # noqa: E402

OUTPUT_ROOTS = ("/app/output", "/app/outputs", "/workspace/outputs")
INPUT_ROOTS = ("/input", "/app/input", "/app/work", "/app/data",
               "/workspace/input", "/workspace", "/mnt/data", "/data", "/app", ".")
SKIP_DIRS = {"out", "output", "outputs", ".work", ".git", "__pycache__", ".venv", "venv"}


def _writable(p: Path) -> bool:
    if not p.parent.is_dir():
        return False
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def pick_output(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    for cand in OUTPUT_ROOTS:
        if _writable(Path(cand)):
            return Path(cand)
    return Path("out")


def discover_input(explicit: str | None) -> tuple[Path, str]:
    if explicit:
        return Path(explicit), "显式指定"
    for cand in INPUT_ROOTS:
        root = Path(cand)
        if not root.is_dir():
            continue
        for pat in ("case.json", "*/case.json"):
            hits = sorted(root.glob(pat))
            if hits:
                return hits[0].parent, f"{cand} 下找到 {hits[0].name}"
        for pat in ("*.csv", "*.tsv", "*.xlsx", "*/*.csv"):
            hits = [h for h in sorted(root.glob(pat))
                    if not (set(p.lower() for p in h.parts) & SKIP_DIRS)]
            if hits:
                return hits[0].parent, f"{cand} 下找到数据表 {hits[0].name}"
    for cand in INPUT_ROOTS:
        if Path(cand).is_dir():
            return Path(cand), "未找到 case.json 或数据表，退回首个候选根"
    return Path("."), "退回当前目录"


def _read_case(indir: Path) -> dict:
    for name in ("case.json", "input.json", "task.json"):
        p = indir / name
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return {}
    return {}


def run(indir: Path, outdir: Path) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    case = _read_case(indir)
    case_id = str(case.get("case_id") or case.get("id") or indir.name or "case-unknown")
    contract = case.get("output_contract") or {}
    if isinstance(contract, list):
        contract = {str(k): "" for k in contract}

    uncertainty: list[str] = []
    status = "ok"

    # 1. 源表
    try:
        table = dataio.load(indir, prefer=(case.get("figure") or {}).get("data_file")
                            or case.get("data_file"))
    except (FileNotFoundError, ValueError) as e:
        res = {"case_id": case_id, "status": "failed",
               "error": f"{type(e).__name__}: {e}",
               "uncertainty": ["没有可读的源数据表，未出图；不凭猜测画图。"]}
        (outdir / "result.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        return res

    # 2. 列映射与图元
    try:
        plan = mapping.build_plan(case, table)
        marks = mapping.build_marks(plan, table)
    except (KeyError, ValueError) as e:
        res = {"case_id": case_id, "status": "failed",
               "error": f"{type(e).__name__}: {e}",
               "table": table.to_dict(),
               "uncertainty": ["列映射失败，未出图。请检查 case.json 的 figure.x / figure.y 是否对应表头。"]}
        (outdir / "result.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        return res
    index = mapping.build_index(marks)

    # 3. 样式与作图
    style = spec.load(case, indir)
    fig, font_ok = render.draw(plan, marks, style)
    exports = render.export(fig, outdir, "figure", style)

    # 4. 标注校验
    issues = lint_fig.lint(plan, marks, table, style,
                           caption=plan.get("caption", ""), font_ok=font_ok)
    summary = lint_fig.summarize(issues)
    if not summary["ok"]:
        status = "partial"
    if not font_ok:
        uncertainty.append("系统缺少中文字体，中文标注可能显示为方框；已如实报出，未假装正常。")

    # 5. 交付
    (outdir / "marks.json").write_text(
        json.dumps({"marks": marks, "by_cell": index}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    (outdir / "figure_spec.json").write_text(
        json.dumps({"plan": plan, "style": style}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    (outdir / "figure_report.md").write_text(
        _report_md(plan, table, marks, issues, exports, style), encoding="utf-8")

    res = {
        "case_id": case_id,
        "status": status,
        "figure": {"files": exports["files"], "kind": plan["kind"],
                   "plan": plan, "export": exports},
        "marks": marks,
        "cell_index": index,
        "validation": {"ok": summary["ok"], "n_issues": summary["n_issues"],
                       "n_fatal": summary["n_fatal"], "codes": summary["codes"],
                       "issues": issues},
        "style": style,
        "table": table.to_dict(),
        "sources": [{"file": table.path.name, "sheet": table.sheet,
                     "rows": len(table), "headers": table.headers}],
        "artifacts": ["figure.png", "figure.svg", "figure.pdf", "marks.json",
                      "figure_spec.json", "figure_report.md"],
        "uncertainty": uncertainty + [
            "配色、字号、线宽等样式取自 spec.py 的 preset 与案例覆盖，未做主观美化。"
        ],
    }

    # 6. output_contract 对齐：名字不同也要填，绝不把已算出的结果置空
    alias = {
        "figure": "figure", "figures": "figure", "image": "figure", "plot": "figure",
        "source_files": "sources", "sources": "sources", "data_source": "sources",
        "marks": "marks", "elements": "marks", "mapping": "cell_index",
        "cell_index": "cell_index", "trace": "cell_index",
        "validation": "validation", "checks": "validation", "lint": "validation",
        "style": "style", "style_spec": "style", "table": "table",
        "uncertainty": "uncertainty", "limitations": "uncertainty",
        "artifacts": "artifacts", "files": "artifacts",
        "status": "status", "case_id": "case_id",
    }
    missing = []
    for k in contract:
        key = str(k)
        src = alias.get(key.lower())
        if src is None and key in res:
            src = key
        if src and res.get(src) is not None:
            res[key] = res[src]
        else:
            res[key] = None
            missing.append(key)
    if missing:
        res["uncertainty"].append("output_contract 字段未能自动填充：" + "、".join(missing))
    res["case_id"], res["status"] = case_id, status

    (outdir / "result.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return res


def _report_md(plan, table, marks, issues, exports, style) -> str:
    L = [f"# 图稿说明与校验报告 · {plan.get('title') or table.path.name}", "",
         "## 一、这张图怎么来的", "",
         f"- 源表：`{table.path.name}`（{len(table)} 行，{len(table.headers)} 列）",
         f"- 图型：`{plan['kind']}`；横轴 `{plan['x']}`，纵轴 `{plan['y']}`"
         + (f"，分组 `{plan['series']}`" if plan.get("series") else "")
         + (f"，误差 `{plan['yerr']}`" if plan.get("yerr") else ""),
         f"- 图元数：{len(marks)}；样式 preset：`{style.get('_preset', 'inline')}`"
         f"（来源 `{style.get('_source', 'preset')}`）", "",
         "## 二、图元 ↔ 源数据", "",
         "| 图元 | 类目 | 值 | 源文件 | 行号 | 列 |", "| --- | --- | --- | --- | --- | --- |"]
    for m in marks[:20]:
        s = m["source"]
        lbl = m.get("x_label") or m.get("row_label") or ""
        L.append(f"| `{m['mark_id']}` | {lbl} | {m.get('value')} | {s['file']} | "
                 f"{s['row_index']} | {s['col_header']} |")
    if len(marks) > 20:
        L.append(f"| … | 其余 {len(marks) - 20} 条见 `marks.json` | | | | |")
    L += ["", "## 三、标注校验", ""]
    if not issues:
        L.append("未发现标注问题。")
    for i in issues:
        L.append(f"- **[{i['level']}] {i['code']}** {i['msg']}  \n  修法：{i['fix']}")
    L += ["", "## 四、导出", "",
          "```json", json.dumps(exports, ensure_ascii=False, indent=2), "```", "",
          "`figure.png` 用于预览与投稿位图；`figure.svg` / `figure.pdf` 为可编辑矢量，"
          "文字保留为文本（`svg.fonttype=none`、`pdf.fonttype=42`），可在 Illustrator/Inkscape 里继续改。"]
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="科研数据图表：源表 → 图稿 + 校验 + result.json")
    ap.add_argument("--input", default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    indir, why = discover_input(a.input)
    outdir = pick_output(a.out)
    print(f"[探测] 输入 {indir}（{why}）→ 输出 {outdir}")
    res = run(indir, outdir)
    print(f"✓ result.json  status={res['status']}  case_id={res['case_id']}")
    v = res.get("validation") or {}
    if v:
        print(f"  图元 {len(res.get('marks') or [])} 个｜校验 "
              f"{'通过' if v['ok'] else '有问题'}（{v['n_issues']} 条，严重 {v['n_fatal']}）")
        for i in v.get("issues", [])[:6]:
            print(f"  [{i['level']}] {i['code']} {i['msg'][:60]}")
    for u in res.get("uncertainty", [])[:4]:
        print("  ! " + u)
    return 0 if res["status"] != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())
