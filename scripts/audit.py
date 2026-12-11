#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
audit.py — 图元 → 源文件单元格的回源审计，以及「没做到的事」的证据清单。

题面点名的第一种失败是「图面很漂亮，却没人能说清每根柱子的数字来自哪一列」。
mapping.py 已经让每个图元带着坐标，但**带着坐标不等于对得上**：坐标可能是错的，
源文件可能改过，解析规则可能和作图时不一致。所以这里做两件事：

1. `trace()`：对每个图元，用**同一个 loader 把源文件重新读一遍**，按记下的
   行号列名取出那一格，重新解析，与图上画的数逐一对齐（容差 1e-9）。
   为什么必须重读：xlsx 的行号是工作表行号、pdf 的行号是抽取文本的行序号，
   只有走 loader 才对得上；按文本行切字符串只能算"弱证据"。

2. `evidence()`：把"应该画出来、但没画出来"的点分门别类列清楚——
   缺失（ND/空）、断限（<0.01）、区间（12–15）、误差列缺值、单元格里自带的误差、
   以及列数不足的残行。这些正是会被"看起来正常"的图掩盖掉的问题。

两条原则贯穿全文件：
  · 拿不准就标成"弱证据"，不冒充确定；
  · 找不到就如实报出处，不静默跳过。
"""
from __future__ import annotations

import re
from pathlib import Path

import dataio
import values

#: 源值 vs 图上值的容差。数值走的是 float 二次解析，不该有累积误差，
#: 这里只留浮点表示层的余量。
TOL = 1e-9


# ------------------------------------------------------------ 回源审计

def _relocate(src: Path, cache: dict[Path, object]):
    """重读源文件；读不出返回 None（调用方退到弱证据）。结果按路径缓存。"""
    if src not in cache:
        try:
            cache[src] = dataio.read_table(src)
        except (ValueError, RuntimeError, OSError):
            cache[src] = None
    return cache[src]


def _split_physical_line(src: Path, line: int) -> list[str]:
    """弱证据退路：把文本文件按物理行切开取列。

    不认引号内换行、不认 xlsx/pdf，所以只能给出"疑似一致"，不能当强证据。
    """
    try:
        text = src.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    if not (1 <= line <= len(text)):
        return []
    raw = text[line - 1]
    if raw.strip().startswith("|"):
        return [p.strip() for p in raw.strip().strip("|").split("|")]
    delim = "\t" if "\t" in raw else ","
    return [p.strip() for p in raw.split(delim)]


def _mark_number(m: dict) -> float | None:
    """图元上画的数。优先用 mapping 记下的精确 float，退到解析显示字符串。"""
    if m.get("numeric") is False:
        return None
    if isinstance(m.get("value_num"), (int, float)):
        return float(m["value_num"])
    return values.parse_num(m.get("value"))


def trace(marks: list[dict], base_dir: Path) -> dict:
    """逐图元回源核对，返回命中数、弱证据数与全部不一致项。

    三处不算"通过"：
      · 值对不上；
      · **类目标签对不上** —— 行号错位到数值恰好相同的另一行时，只比数值会漏过去，
        所以连 x 轴那一格也一起比；
      · 只能按文本行切分的弱证据 —— 它读不出 xlsx/pdf 的真实结构，不能当强证据用。
    """
    cache: dict[Path, object] = {}
    hits = weak = skipped = 0
    mismatch: list[dict] = []
    no_source = 0

    for m in marks:
        s = m.get("source") or {}
        fname, line, col = s.get("file"), s.get("row_index"), s.get("col_header")
        if not fname or not line or not col:
            no_source += 1
            mismatch.append({"mark_id": m.get("mark_id"), "reason": "图元没有完整源坐标",
                             "locator": "", "source_value": None, "plotted": m.get("value")})
            continue
        locator = f"{fname}!{line}!{col}"
        src = base_dir / fname
        table2 = _relocate(src, cache)

        raw = None
        if table2 is not None:
            cell = table2.cell_at_line(int(line), col)
            raw = cell["value"] if cell is not None else None
        if raw is None:
            # 退路：loader 读不出时按物理行切列。列号用图元自己记下的 col_index，
            # 不再问 loader 要 —— 它这时候本来就不可用。
            idx = s.get("col_index")
            parts = _split_physical_line(src, int(line))
            if not idx or idx > len(parts):
                mismatch.append({"mark_id": m.get("mark_id"), "locator": locator,
                                 "reason": "源文件里定位不到这一格（loader 与文本切分都失败）",
                                 "source_value": None, "plotted": m.get("value")})
                continue
            raw = parts[idx - 1]
            weak += 1

        src_num = values.parse_num(raw)
        drawn = _mark_number(m)

        # 图上留空的点：源格必须确实没有数值。源格有数却留空 = 漏画，要报出来。
        if m.get("numeric") is False:
            if src_num is not None:
                mismatch.append({"mark_id": m.get("mark_id"), "locator": locator,
                                 "reason": f"图上留空，但源格有数值 {src_num!r}（漏画）",
                                 "source_value": raw, "plotted": m.get("value")})
            else:
                skipped += 1
            continue

        if src_num is None:
            mismatch.append({"mark_id": m.get("mark_id"), "locator": locator,
                             "reason": f"源单元格不是数值：{raw!r}",
                             "source_value": raw, "plotted": m.get("value")})
            continue
        if drawn is None:
            mismatch.append({"mark_id": m.get("mark_id"), "locator": locator,
                             "reason": "图元数值无法解析（画不出真实高度）",
                             "source_value": raw, "plotted": m.get("value")})
            continue
        if abs(src_num - drawn) > TOL:
            mismatch.append({"mark_id": m.get("mark_id"), "locator": locator,
                             "reason": f"源值 {src_num!r} ≠ 图上 {drawn!r}",
                             "source_value": raw, "plotted": m.get("value")})
            continue

        # 类目核对：防"行号错位到数值相同的另一行"这种最隐蔽的错。
        # 热图的类目记在 row_label 上，普通图元记在 x_label 上，这里统一取。
        xcol = m.get("x_col")
        label = m.get("x_label")
        if label is None:
            label = m.get("row_label")
        if xcol and table2 is not None:
            xcell = table2.cell_at_line(int(line), xcol)
            want = str(label or "").strip()
            if xcell is None or xcell["value"].strip() != want:
                got = "（该行没有这一列）" if xcell is None else repr(xcell["value"])
                mismatch.append({
                    "mark_id": m.get("mark_id"), "locator": locator,
                    "reason": f"行号错位：图上类目是 {want!r}，"
                              f"而源文件该行的 {xcol} 列是 {got}",
                    "source_value": raw, "plotted": m.get("value")})
                continue
        hits += 1

    total = len(marks)
    checked = total - skipped
    measured = f"{hits}/{checked} 命中"
    if weak:
        measured += f"（弱证据 {weak}）"
    if skipped:
        measured += f"；另有 {skipped} 个应绘点无数值，见 evidence.missing_values"
    return {
        "check": "value_trace",
        "item": "图元数值可回溯到源单元格",
        "required": "全部有数值的图元命中，且类目标签与源行一致（无弱证据）",
        "measured": measured,
        # 弱证据不给硬通过：文本行切分读不出 xlsx/pdf 的真实结构，结论弱一档
        "pass": bool(checked) and not mismatch and weak == 0,
        "n_marks": total, "n_checked": checked, "n_hit": hits,
        "n_weak": weak, "n_no_source": no_source, "n_missing_skipped": skipped,
        "mismatches": mismatch[:20],
        "n_mismatch": len(mismatch),
        "method": "用同一 loader 重读源文件，按 (行号, 列名) 取回数值与类目两格并重解析，容差 1e-9",
    }


# ------------------------------------------------------------ 证据清单

_EMPTY = ("missing_values", "censored_values", "range_values",
          "missing_error_values", "embedded_uncertainty_values")


def _item(series: str, category: str, row: int, line: int, fname: str,
          header: str, raw: str, kind: str, note: str) -> dict:
    return {
        "series": series, "category": category, "row": row,
        "source": f"{fname}!{line}!{header}",
        "line": line, "column": header, "text": raw, "kind": kind, "note": note,
    }


def _cell_raw(table, row: list[str], header: str) -> str:
    try:
        i = table.col_index(header)
    except KeyError:
        return ""
    return row[i].strip() if i < len(row) else ""


def evidence(plan: dict, table) -> dict:
    """把「应绘点数」与「为什么没画出来」逐条列出。

    分母用**应绘点数**（源表里本该校对的格子数），不是已画点数——
    只数已画的，缺一格也会显示 100%，那就等于把失败藏起来。
    """
    kind = str(plan.get("kind") or "bar")
    xcol = plan.get("x")
    ycol = plan.get("y")
    errcol = plan.get("yerr")
    fname = table.source_name
    out: dict = {k: [] for k in _EMPTY}
    out["structure_issues"] = table.row_width_issues()
    n_expected = 0
    n_plotted = 0

    def take(raw: str, series: str, label: str, row_no: int, line: int,
             header: str) -> bool:
        """登记一格：返回它是否算「画出来了」。"""
        nonlocal n_expected, n_plotted
        n_expected += 1
        vk = values.value_kind(raw)
        eu = values.embedded_uncertainty(raw)
        num = values.parse_num(raw)
        if eu is not None and num is not None:
            out["embedded_uncertainty_values"].append(
                _item(series, label, row_no, line, fname, header, raw, vk,
                      f"单元格自带误差 ±{eu:g}，图上未画误差线；若需呈现应拆成单独的误差列"))
        if num is None:
            # 缺失与"断限但没给边界"要分开写：`ND` 是没测，`<DL` 是测到了但低于检出限
            note = ("断限标记但没有具体边界值，图上留空；需在图注说明检出限"
                    if values.is_censored(raw) else "没有数值，图上留空（未按 0 处理）")
            out["missing_values"].append(
                _item(series, label, row_no, line, fname, header, raw,
                      "censored-unknown" if values.is_censored(raw) else vk, note))
            return False
        n_plotted += 1
        if vk == "censored":
            out["censored_values"].append(
                _item(series, label, row_no, line, fname, header, raw, vk,
                      f"断限值，图上按边界 {num:g} 画，图注需说明「低于检出限」"))
        elif vk == "range":
            out["range_values"].append(
                _item(series, label, row_no, line, fname, header, raw, vk,
                      f"区间值，图上取了下界 {num:g}，图注需说明取法"))
        return True

    ycols = plan.get("ys") or ([ycol] if ycol else [])
    if kind == "heatmap":
        # 热图的"应绘点"是 行 × 有数值的列。只数已画的 mark 会把空格子判成完整，
        # 所以这里独立遍历源表，不依赖 marks。
        xidx = table.col_index(xcol) if xcol else 0
        data_cols = []
        for h in table.headers:
            if h == xcol:
                continue
            col_raw = [_cell_raw(table, row, h) for row in table.rows]
            non_empty = [v for v in col_raw if v.strip()]
            # 有数值的列当然是数据列；整列都是 ND/空 的列**也是**数据列
            #（只是没测到），否则"整列缺失"会被静默当成不存在，应绘点数就少算。
            # 纯文字列（备注/标签）不算。
            if any(values.parse_num(v) is not None for v in non_empty) or (
                non_empty and all(values.is_null(v) or values.is_censored(v) for v in non_empty)
            ):
                data_cols.append(h)
        for r, row in enumerate(table.rows, start=1):
            label = row[xidx].strip() if xidx < len(row) else ""
            for h in data_cols:
                take(_cell_raw(table, row, h), h, f"{label}/{h}", r,
                     table.row_line(r), h)
        return _finish(out, n_expected, n_plotted, kind)

    if not ycols:
        return _finish(out, 0, 0, kind)
    for col in ycols:
        series = col if len(ycols) > 1 else ycol
        for r, row in enumerate(table.rows, start=1):
            label = _cell_raw(table, row, xcol) if xcol else str(r)
            raw = _cell_raw(table, row, col)
            take(raw, series, label, r, table.row_line(r), col)
            if errcol:
                eraw = _cell_raw(table, row, errcol)
                if values.parse_num(eraw) is None:
                    out["missing_error_values"].append(
                        _item(errcol, label, r, table.row_line(r), fname, errcol, eraw,
                              values.value_kind(eraw),
                              "指定了误差列但这一格没有数值，该图元不带误差线"))
    return _finish(out, n_expected, n_plotted, kind)


def _finish(out: dict, n_expected: int, n_plotted: int, kind: str) -> dict:
    out["n_expected"] = n_expected
    out["n_plotted"] = n_plotted
    out["n_not_plotted"] = max(0, n_expected - n_plotted)
    out["complete"] = bool(n_expected) and n_plotted == n_expected
    out["kind"] = kind
    out["counts"] = {k: len(out[k]) for k in _EMPTY + ("structure_issues",)}
    out["has_any_gap"] = any(out["counts"].values())
    return out


# ------------------------------------------------------------ 汇总口径

def verdict(trace_res: dict, ev: dict) -> dict:
    """把两条证据合成一句可写进 SKILL/报告的话，避免调用方各写一套口径。"""
    gap = ev["n_not_plotted"]
    parts = []
    if trace_res["n_mismatch"]:
        parts.append(f"{trace_res['n_mismatch']} 个图元与源数据对不上")
    if gap:
        parts.append(f"应绘 {ev['n_expected']} 点、实绘 {ev['n_plotted']} 点")
    if ev["counts"]["missing_error_values"]:
        parts.append(f"{ev['counts']['missing_error_values']} 处误差列缺值")
    if ev["counts"]["embedded_uncertainty_values"]:
        parts.append(f"{ev['counts']['embedded_uncertainty_values']} 处单元格自带误差未呈现")
    if ev["counts"]["structure_issues"]:
        parts.append(f"{ev['counts']['structure_issues']} 行列数不足")
    return {
        "clean": not parts,
        "trace_ok": bool(trace_res["pass"]),
        "data_complete": bool(ev["complete"]),
        "summary": "；".join(parts) if parts else "图元全部回源命中，应绘点数与实绘点数一致",
    }
