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
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import dataio          # noqa: E402
import audit           # noqa: E402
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


#: task.md 里出现这些词，才认为题目在要求某种图型。按长度优先匹配，
#: 否则 "横向柱状图" 会先命中 "柱状"。
_TASK_KIND = [
    ("横向柱状", "barh"), ("条形图", "barh"), ("分组柱状", "grouped_bar"),
    ("分组柱", "grouped_bar"), ("堆叠柱", "grouped_bar"),
    ("柱状图", "bar"), ("柱形图", "bar"), ("条形", "barh"),
    ("折线图", "line"), ("折线", "line"), ("散点图", "scatter"), ("散点", "scatter"),
    ("箱线图", "box"), ("箱线", "box"), ("盒须图", "box"),
    ("热力图", "heatmap"), ("热图", "heatmap"),
    ("饼图", "pie"), ("扇形图", "pie"),
]


def _task_hints(indir: Path) -> tuple[dict, list[str]]:
    """从 `task.md` 里取"题目明说了"的信息，只补 case.json 没写的部分。

    平台契约里输入就是 `case.json` **和** `task.md`；只读前者会漏掉题面写明的
    图型要求。但这里只做两件低风险的事：
      · 图型：题面说了"折线图"而 case.json 没写 kind 时，按题面来；
      · 样本量：题面写了 `n=…` 而案例没给时，填进 `n` 供图注校验用。
    绝不从题面里"抠"标题、图注或数据 —— 那些必须来自案例本身，编不得。
    """
    p = indir / "task.md"
    if not p.exists():
        return {}, []
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}, []
    hints: dict = {}
    notes: list[str] = []
    for word, kind in _TASK_KIND:
        if word in text:
            hints["kind"] = kind
            notes.append(f"图型按 task.md 的「{word}」推断为 {kind}（case.json 未指定 kind）。")
            break
    m = re.search(r"\bn\s*=\s*(\d+)", text, re.I)
    if m:
        hints["n"] = int(m.group(1))
        notes.append(f"样本量 n={m.group(1)} 取自 task.md（案例未声明）。")
    return hints, notes


def _write(outdir: Path, res: dict, contract: dict) -> dict:
    """落盘 result.json，并保证 `output_contract` 的字段一定出现在结果里。

    这条对**失败**结果同样成立：契约要的是"每个字段都在"，不是"成功的那些才有"。
    做不到的填 null 并写进 uncertainty —— 字段缺席会让下游误以为没跑过。
    """
    _apply_contract(res, contract)
    (outdir / "result.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return res


def run(indir: Path, outdir: Path) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    case = _read_case(indir)
    case_id = str(case.get("case_id") or case.get("id") or indir.name or "case-unknown")
    contract = case.get("output_contract") or {}
    if isinstance(contract, list):
        contract = {str(k): "" for k in contract}

    uncertainty: list[str] = []
    status = "ok"

    # 0. 题面提示：case.json 没写的图型/样本量，按 task.md 补（并如实记来源）
    hints, hint_notes = _task_hints(indir)
    if hints:
        fig = case.get("figure")
        if not isinstance(fig, dict):
            fig = {}
            case["figure"] = fig
        if hints.get("kind") and not fig.get("kind") and not case.get("kind"):
            fig["kind"] = hints["kind"]
        if hints.get("n") and not (fig.get("n") or case.get("n")):
            fig["n"] = hints["n"]
        uncertainty += hint_notes

    # 1. 源表
    try:
        table = dataio.load(indir, prefer=(case.get("figure") or {}).get("data_file")
                            or case.get("data_file"))
    except (FileNotFoundError, ValueError) as e:
        return _write(outdir, {
            "case_id": case_id, "status": "failed",
            "status_reason": f"源表不可用：{type(e).__name__}",
            "error": f"{type(e).__name__}: {e}",
            "figure": None, "marks": [], "value_trace": None, "evidence": None,
            "validation": None, "table": None, "sources": [], "artifacts": [],
            "uncertainty": ["没有可读的源数据表，未出图；不凭猜测画图。"],
        }, contract)

    # 2. 列映射与图元
    try:
        plan = mapping.build_plan(case, table)
        marks = mapping.build_marks(plan, table)
    except (KeyError, ValueError) as e:
        return _write(outdir, {
            "case_id": case_id, "status": "failed",
            "status_reason": f"列映射失败：{type(e).__name__}",
            "error": f"{type(e).__name__}: {e}",
            "figure": {"kind": None, "plan": None, "files": {}},
            "marks": [], "value_trace": None, "evidence": None, "validation": None,
            "table": table.to_dict(),
            "sources": [{"file": table.source_name, "sheet": table.sheet,
                         "line_semantics": table.line_semantics}],
            "artifacts": [],
            "uncertainty": ["列映射失败，未出图。请检查 case.json 的 figure.x / figure.y 是否对应表头。"],
        }, contract)
    index = mapping.build_index(marks)

    # 一个数值都没有时不要出一张空图：空图比失败更有欺骗性
    if not any(m.get("numeric", True) for m in marks):
        return _write(outdir, {
            "case_id": case_id, "status": "failed",
            "status_reason": "所有应绘点都不是数值",
            "error": f"纵轴列 {plan.get('y')!r} 里没有一个可解析的数值；"
                     f"已读到的原文示例：{[m.get('text') for m in marks[:3]]}",
            "figure": {"kind": plan.get("kind"), "plan": plan, "files": {}},
            "marks": marks, "cell_index": index, "value_trace": None, "evidence": None,
            "validation": None, "table": table.to_dict(), "artifacts": [],
            "sources": [{"file": table.source_name, "sheet": table.sheet,
                         "line_semantics": table.line_semantics}],
            "uncertainty": ["整列都不是数值，未出图；空图会让人以为'数据是空的'，"
                            "而这通常是选错了纵轴列或源表格式有问题。"],
        }, contract)

    # 2b. 回源审计与缺失证据
    #     这两步必须在出图之前做完：证据要描述"本该画什么"，
    #     而图只是"实际画了什么"。顺序反了就会拿图去解释图。
    trace_res = audit.trace(marks, indir)
    ev = audit.evidence(plan, table)
    judge = audit.verdict(trace_res, ev)

    # 3. 样式与作图
    #    出图这一步的任何异常都必须落成 result.json：绘图库遇到饼图负值之类会抛
    #    ValueError，若让它冒到顶层，连"失败的原因"都没人能看到，等于把失败藏起来。
    style = spec.load(case, indir)
    try:
        if not marks:
            raise ValueError("没有可绘制的图元：指定的列里一个数值都没有")
        fig, font_ok = render.draw(plan, marks, style)
        exports = render.export(fig, outdir, "figure", style)
    except Exception as e:                        # noqa: BLE001 —— 见上方注释
        res = {
            "case_id": case_id,
            "status": "failed",
            "status_reason": f"出图失败：{type(e).__name__}",
            "error": f"{type(e).__name__}: {e}",
            "figure": {"kind": plan.get("kind"), "plan": plan, "files": {}},
            "marks": marks,
            "cell_index": index,
            "value_trace": trace_res,
            "evidence": ev,
            "verdict": judge,
            "table": table.to_dict(),
            "style": style,
            "uncertainty": uncertainty + [
                f"出图阶段抛了 {type(e).__name__}，已如实记录，未改用别的画法硬凑一张图；"
                f"plan 与证据保留在 result.json 里供复核。",
            ],
        }
        (outdir / "result.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        return res

    # 4. 标注校验
    issues = lint_fig.lint(plan, marks, table, style,
                           caption=plan.get("caption", ""), font_ok=font_ok)
    issues += lint_fig.lint_trace(trace_res, ev)
    summary = lint_fig.summarize(issues)
    # 状态判定要把"为什么"写出来，否则 ok 旁边挂着一条 W 会让人以为自相矛盾
    reasons: list[str] = []
    if summary["n_fatal"]:
        fatal_codes = sorted({i["code"] for i in issues if i["level"] == "F"})
        reasons.append(f"{summary['n_fatal']} 项致命校验未过（{'、'.join(fatal_codes)}）")
    if trace_res["n_mismatch"]:
        reasons.append(f"{trace_res['n_mismatch']} 个图元与源数据对不上")
    if not ev["complete"]:
        reasons.append(f"应绘 {ev['n_expected']} 点、实绘 {ev['n_plotted']} 点")
    # 契约要求可编辑产物要有真实 PDF/PNG 预览；缺了就是能力缺口，不能记 ok
    if exports.get("missing"):
        reasons.append("导出缺 " + "、".join(exports["missing"]))
    status = "partial" if reasons else "ok"
    warns = summary["n_issues"] - summary["n_fatal"]
    if not reasons and warns:
        reasons.append(f"无致命项；另有 {warns} 条警告需在图注补充说明（见 validation.issues）")
    if not font_ok:
        uncertainty.append("系统缺少中文字体，中文标注可能显示为方框；已如实报出，未假装正常。")
    if plan.get("sig"):
        uncertainty.append("figure.significance 只用于图注校验：本 Skill 不绘制显著性标记，"
                           "也不判断统计结论是否成立（那需要检验方法与原始数据，不能凭标记推断）。")
    if not judge["clean"]:
        uncertainty.append("数据侧未完全干净：" + judge["summary"] + "。")
    if trace_res["n_weak"]:
        uncertainty.append(
            f"{trace_res['n_weak']} 个图元只能按文本行切分核对（弱证据）："
            "该格式的 loader 读不出源文件，结论不如强证据可靠。")
    if (exports.get("missing") or []):
        uncertainty.append("以下导出格式未生成（环境限制）："
                           + "、".join(exports["missing"]) + "；已在 figure.export.missing 标出。")

    # 5. 交付
    (outdir / "marks.json").write_text(
        json.dumps({"marks": marks, "by_cell": index}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    (outdir / "figure_spec.json").write_text(
        json.dumps({"plan": plan, "style": style}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    (outdir / "figure_report.md").write_text(
        _report_md(plan, table, marks, issues, exports, style, trace_res, ev,
                   judge, reasons, status),
        encoding="utf-8")

    res = {
        "case_id": case_id,
        "status": status,
        #: 状态判定依据。ok 与 partial 的差别要能一句话说清，不能只给一个词。
        "status_reason": "；".join(reasons) or "回源全部命中、应绘点数等于实绘点数、无致命项",
        "figure": {"files": exports["files"], "kind": plan["kind"],
                   "plan": plan, "export": exports},
        "marks": marks,
        "cell_index": index,
        #: 逐图元回源核对结果（用同一 loader 重读源文件比对，不是自我声明）
        "value_trace": trace_res,
        #: 五类"没做到"的逐格证据：缺失/断限/区间/误差缺值/自带误差 + 结构残行
        "evidence": ev,
        "verdict": judge,
        "validation": {"ok": summary["ok"], "n_issues": summary["n_issues"],
                       "n_fatal": summary["n_fatal"], "codes": summary["codes"],
                       "issues": issues},
        "style": style,
        "table": table.to_dict(),
        "sources": [{"file": table.source_name, "sheet": table.sheet,
                     "line_semantics": table.line_semantics,
                     "rows": len(table), "headers": table.headers}],
        "artifacts": _made_files(exports) + ["marks.json",
                                            "figure_spec.json", "figure_report.md"],
        "uncertainty": uncertainty + [
            "配色、字号、线宽等样式取自 spec.py 的 preset 与案例覆盖，未做主观美化。"
        ],
    }

    return _write(outdir, res, contract)


def _made_files(exports: dict) -> list[str]:
    """只列真实生成的图文件。缺 matplotlib 时不能仍然声称有 png/pdf。"""
    got = list((exports.get("files") or {}).values())
    return got or []


#: `output_contract` 里可能出现的字段名 → 本包内部的键名。
CONTRACT_ALIAS = {
    "figure": "figure", "figures": "figure", "image": "figure", "plot": "figure",
    "source_files": "sources", "sources": "sources", "data_source": "sources",
    "marks": "marks", "elements": "marks",
    "mapping": "cell_index", "cell_index": "cell_index",
    # `trace` 更常指"溯源"（图元→源格），所以指向 value_trace；纯索引请用 cell_index
    "trace": "value_trace", "traceability": "value_trace",
    "value_trace": "value_trace", "trace_report": "value_trace",
    "evidence": "evidence", "gaps": "evidence", "missing": "evidence",
    "verdict": "verdict", "status_reason": "status_reason",
    "validation": "validation", "checks": "validation", "lint": "validation",
    "style": "style", "style_spec": "style", "table": "table",
    "uncertainty": "uncertainty", "limitations": "uncertainty",
    "artifacts": "artifacts", "files": "artifacts",
    "status": "status", "case_id": "case_id",
}


def _apply_contract(res: dict, contract: dict) -> dict:
    """把 `output_contract` 点名的字段填进结果。

    定了名就要有：内部有值就填值，没有就填 `null` 并把字段名写进 uncertainty。
    静默缺字段比填 null 更糟 —— 下游无法区分"没做"和"没跑"。
    """
    if not contract:
        return res
    missing: list[str] = []
    for k in contract:
        key = str(k)
        src = CONTRACT_ALIAS.get(key.lower())
        if src is None and key in res:
            src = key
        if src and res.get(src) is not None:
            res[key] = res[src]
        else:
            res[key] = None
            missing.append(key)
    if missing:
        note = "output_contract 字段未能自动填充：" + "、".join(missing)
        res.setdefault("uncertainty", [])
        if isinstance(res["uncertainty"], list):
            res["uncertainty"].append(note)
        else:
            res["uncertainty"] = [note]
    res["case_id"] = res.get("case_id") or "case-unknown"
    return res


def _report_md(plan, table, marks, issues, exports, style,
               trace_res=None, ev=None, judge=None, reasons=None, status="") -> str:
    L = [f"# 图稿说明与校验报告 · {plan.get('title') or table.source_name}", "",
         "## 一、这张图怎么来的", "",
         f"- 源表：`{table.source_name}`（{len(table)} 行，{len(table.headers)} 列，"
         f"行号语义 `{table.line_semantics}`）",
         f"- 图型：`{plan['kind']}`；横轴 `{plan['x']}`，纵轴 `{plan['y']}`"
         + (f"，分组 `{plan['series']}`" if plan.get("series") else "")
         + (f"，误差 `{plan['yerr']}`" if plan.get("yerr") else ""),
         f"- 图元数：{len(marks)}；样式 preset：`{style.get('_preset', 'inline')}`"
         f"（来源 `{style.get('_source', 'preset')}`）", "",
         "## 二、图元 ↔ 源数据（回源核对）", ""]
    if trace_res:
        flag = "通过" if trace_res.get("pass") else "**未通过**"
        L += [f"- {flag}：{trace_res.get('measured')}"
              f"（共 {trace_res.get('n_marks')} 个图元）",
              f"- 核对方式：{trace_res.get('method')}", ""]
        if trace_res.get("n_mismatch"):
            L += ["| 图元 | 位置 | 问题 |", "| --- | --- | --- |"]
            for b in (trace_res.get("mismatches") or [])[:10]:
                L.append(f"| `{b.get('mark_id')}` | `{b.get('locator')}` | {b.get('reason')} |")
            L.append("")
    L += ["| 图元 | 类目 | 源格原文 | 图上画的 | 源文件 | 行号 | 列 |",
          "| --- | --- | --- | --- | --- | --- | --- |"]
    for m in marks[:20]:
        s = m["source"]
        lbl = m.get("x_label") or m.get("row_label") or ""
        # 原文与图上值分两列：`<0.01` 画成 0.01 这件事必须看得见，不能被一个数掩盖
        L.append(f"| `{m['mark_id']}` | {lbl} | {m.get('text') or ''} | {m.get('value')} | "
                 f"{s['file']} | {s['row_index']} | {s['col_header']} |")
    if len(marks) > 20:
        L.append(f"| … | 其余 {len(marks) - 20} 条见 `marks.json` | | | | |")

    if ev:
        L += ["", "## 三、数据完整性与缺失证据", "",
              f"应绘 {ev.get('n_expected')} 点，实绘 {ev.get('n_plotted')} 点，"
              f"未绘 {ev.get('n_not_plotted')} 点。", ""]
        labels = (("missing_values", "缺失（无值，图上留空，未按 0）"),
                  ("censored_values", "断限值（按边界绘制）"),
                  ("range_values", "区间值（取下界）"),
                  ("embedded_uncertainty_values", "单元格自带误差（图上未画）"),
                  ("missing_error_values", "误差列缺值（该点无误差线）"),
                  ("structure_issues", "列数不足的残行"))
        empty = True
        for key, title in labels:
            items = ev.get(key) or []
            if not items:
                continue
            empty = False
            L.append(f"**{title}** —— {len(items)} 处")
            for it in items[:8]:
                L.append(f"- `{it.get('source')}` = `{it.get('text')!r}`"
                         f"（{it.get('category')}）{it.get('note') or ''}")
            if len(items) > 8:
                L.append(f"- … 其余 {len(items) - 8} 处见 `result.json` 的 `evidence`")
            L.append("")
        if empty:
            L.append("五类缺失证据均为空：每个应绘点都有值，误差列也没有空洞。")
            L.append("")

    L += ["## 四、标注校验", ""]
    if not issues:
        L.append("未发现标注问题。")
    for i in issues:
        L.append(f"- **[{i['level']}] {i['code']}** {i['msg']}  \n  修法：{i['fix']}")
    L += ["", "## 五、结论", ""]
    L.append(f"- 状态：`{status}`（与 `result.json` 一致）" if status
             else "- 状态见 `result.json`")
    if judge:
        L.append(f"- 一句话：{judge['summary']}")
    if reasons:
        L.append("- 判定依据：" + "；".join(reasons))
    L += ["", "## 六、导出", "",
          "```json", json.dumps(exports, ensure_ascii=False, indent=2), "```", ""]
    note = _export_note(exports)
    if note:
        L.append(note)
    return "\n".join(L)


def _export_note(exports: dict) -> str:
    """按"实际生成了什么"写导出说明，而不是照背一份理想清单。"""
    made = (exports.get("files") or {})
    gap = exports.get("missing") or []
    parts = []
    if "png" in made:
        parts.append("`figure.png` 是位图预览（投稿位图也用这份）")
    if "svg" in made:
        parts.append("`figure.svg` 文字保留为 `<text>`，Illustrator/Inkscape 可直接改")
    if "pdf" in made:
        parts.append("`figure.pdf` 内嵌 TrueType（fonttype=42），不是 Type3 转曲")
    if gap:
        parts.append("本次**未生成**：" + "、".join(gap)
                     + "（环境缺 matplotlib，已用纯 Python SVG 兜底；这是能力缺口，不是画错了）")
    return "；".join(parts) + "。" if parts else ""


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
    tr = res.get("value_trace") or {}
    ev = res.get("evidence") or {}
    if tr:
        print(f"  回源核对 {tr.get('measured')}"
              + (f"｜不一致 {tr['n_mismatch']} 个" if tr.get("n_mismatch") else ""))
    if ev:
        print(f"  应绘 {ev.get('n_expected')} 点 / 实绘 {ev.get('n_plotted')} 点"
              + (f"｜证据 {ev.get('counts')}" if ev.get("has_any_gap") else "｜五类缺失证据为空"))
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
