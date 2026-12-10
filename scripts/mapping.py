#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mapping.py — 数据列 → 图元 → 单元格坐标，双向可查。

题面把「结果正确性」押在一句话上：**每根柱子的数字来自源数据的哪一列、哪一行。**
所以这里不画图，只产出两张表：

  marks     每个图元（柱/点/扇区/格子）一条，带 (file, sheet, row_index, col_header)
  by_cell   「文件+行+列」→ 图元 id，从数据反查图面

render.py 只读这两张表作图，因此图上任何一个图元都能倒推回源表；
反过来，给定源表某格也能定位到它在图上是哪个元素。
"""
from __future__ import annotations

import re

KINDS = {"bar", "barh", "line", "scatter", "box", "heatmap", "pie", "grouped_bar"}

#: 列名里出现这些词，才允许当成「误差列」自动用；不猜别的。
ERR_HINT = re.compile(r"(std|sd|se|sem|ci|err|误差|标准差|置信)", re.I)


def _is_num_col(table, col: str) -> bool:
    vals = table.numeric_column(col)
    good = [v for _, v, _ in vals if v is not None]
    return len(good) >= max(1, len(vals) // 2)


def build_plan(case: dict, table) -> dict:
    """定图型与列映射。case.json 给了就照给；没给就按「首列文本做 x、首个数值列做 y」推。"""
    fig = case.get("figure") or {}
    kind = str(fig.get("kind") or case.get("kind") or "").lower()
    x = fig.get("x") or case.get("x")
    y = fig.get("y") or case.get("y")

    headers = table.headers
    if not x:
        text_cols = [h for h in headers if not _is_num_col(table, h)]
        x = text_cols[0] if text_cols else headers[0]
    if not y:
        num_cols = [h for h in headers if h != x and _is_num_col(table, h)]
        if not num_cols:
            raise ValueError("表里没有可作纵轴的数值列；列有：" + "、".join(headers))
        y = num_cols[0]
    if kind not in KINDS:
        kind = "grouped_bar" if fig.get("series") or case.get("series") else "bar"

    series = fig.get("series") or case.get("series")
    err = fig.get("yerr") or case.get("yerr")
    if not err:
        cand = [h for h in headers if h not in (x, y, series) and ERR_HINT.search(h)]
        err = cand[0] if cand else None

    return {
        "kind": kind, "x": x, "y": y, "series": series, "yerr": err,
        "title": fig.get("title") or case.get("title") or "",
        "xlabel": fig.get("xlabel") or x,
        "ylabel": fig.get("ylabel") or y,
        "unit": fig.get("unit") or case.get("unit") or "",
        "caption": fig.get("caption") or case.get("caption") or "",
        "sig": fig.get("significance") or case.get("significance"),
        "n": fig.get("n") or case.get("n"),
    }


def _fmt(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    return f"{f:g}"


def build_marks(plan: dict, table) -> list[dict]:
    """按 plan 把每个数据点摊成一条 mark，坐标精确到源表单元格。"""
    kind, xcol, ycol = plan["kind"], plan["x"], plan["y"]
    series_col, err_col = plan["series"], plan["yerr"]
    xidx = table.col_index(xcol)
    yvals = table.numeric_column(ycol)
    marks: list[dict] = []
    seq = 0

    if kind == "heatmap":
        # 热图：一个格子一个 mark，行列都要能回指
        for r, row in enumerate(table.rows, start=1):
            for c, h in enumerate(table.headers, start=1):
                if h in (xcol,) or not _looks_number(row[c - 1] if c - 1 < len(row) else ""):
                    continue
                seq += 1
                marks.append({"mark_id": f"cell-{seq}", "kind": "heatmap-cell",
                              "row_label": row[xidx].strip() if xidx < len(row) else "",
                              "col_label": h,
                              "value": _fmt(row[c - 1]),
                              "source": {"file": table.path.name, "sheet": table.sheet,
                                         "row_index": table.row_line(r),
                                         "col_header": h, "col_index": c}})
        return marks

    for r, yv, raw in yvals:
        xcell = table.cell(r, xcol)
        series = None
        if series_col:
            try:
                series = table.cell(r, series_col)["value"].strip()
            except KeyError:
                series = None
        err = None
        if err_col:
            try:
                e = table.cell(r, err_col)["value"].strip()
                err = float(e.replace(",", "")) if e else None
            except (KeyError, ValueError):
                err = None
        seq += 1
        mark = {
            "mark_id": f"m{seq}",
            "kind": {"barh": "bar", "grouped_bar": "bar", "line": "point",
                     "scatter": "point", "box": "box", "pie": "sector"}.get(kind, "bar"),
            "series": series or ycol,
            "x_label": xcell["value"].strip(),
            "value": _fmt(yv if yv is not None else raw),
            "numeric": yv is not None,
            "error": err,
            "source": {"file": xcell["file"], "sheet": xcell["sheet"],
                       "row_index": xcell["row_index"],
                       "col_header": ycol, "col_index": ycell_col(table, ycol)},
        }
        if err_col:
            mark["error_source"] = {
                "file": table.path.name, "row_index": table.row_line(r),
                "col_header": err_col, "col_index": table.col_index(err_col) + 1}
        marks.append(mark)
    return marks


def _looks_number(v: str) -> bool:
    try:
        float(str(v).replace(",", ""))
        return True
    except (TypeError, ValueError):
        return False


def ycell_col(table, col: str) -> int:
    return table.col_index(col) + 1


def build_index(marks: list[dict]) -> dict:
    """「文件!行!列」→ mark_id 列表。同一格被多个图元引用时全部列出，不丢。"""
    idx: dict[str, list[str]] = {}
    for m in marks:
        s = m["source"]
        for key in (f"{s['file']}!{s['row_index']}!{s['col_header']}",
                    f"{s['file']}!{s['row_index']}!{s['col_index']}"):
            idx.setdefault(key, []).append(m["mark_id"])
        if m.get("error_source"):
            es = m["error_source"]
            idx.setdefault(f"{es['file']}!{es['row_index']}!{es['col_header']}",
                           []).append(m["mark_id"] + ":error")
    return idx


def from_cell(index: dict, file: str, row_index: int, col) -> list[str]:
    """反查：源表某格出现在哪些图元上。列可用表头名或列序号。"""
    return list(dict.fromkeys(index.get(f"{file}!{row_index}!{col}", [])))
