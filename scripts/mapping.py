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

import values

KINDS = {"bar", "barh", "line", "scatter", "box", "heatmap", "pie", "grouped_bar"}

#: 列名里出现这些词，才允许当成「误差列」自动用；不猜别的。
ERR_HINT = re.compile(r"(std|sd|se|sem|ci|err|误差|标准差|置信)", re.I)


def _is_num_col(table, col: str) -> bool:
    vals = table.numeric_column(col)
    good = [v for _, v, _ in vals if v is not None]
    return len(good) >= max(1, len(vals) // 2)


def _has_col(table, name) -> bool:
    try:
        table.col_index(name)
        return True
    except KeyError:
        return False


def build_plan(case: dict, table) -> dict:
    """定图型与列映射。case.json 给了就照给；没给就按「首列文本做 x、首个数值列做 y」推。

    显式配置的列名要做真实性校验：
      · `x` / `y` 指向不存在的列 → 直接失败并列出可选列名（猜一个列去画才是更糟的）；
      · `series` / `yerr` 指向不存在的列 → 降级（丢掉分组或误差线），
        因为主图仍然成立，不该因为一个可选列写错就整张图不出。
    """
    fig = case.get("figure") or {}
    kind = str(fig.get("kind") or case.get("kind") or "").lower()
    x = fig.get("x") or case.get("x")

    raw_y = fig.get("y") or case.get("y")
    # 多列纵轴是常见写法（`y: ["A","B","C"]`），当成多系列，不要因为它不是字符串就整个失败
    if isinstance(raw_y, (list, tuple)):
        ys = [str(v).strip() for v in raw_y if str(v).strip()]
    else:
        ys = [str(raw_y).strip()] if raw_y else []

    headers = table.headers
    if not x:
        text_cols = [h for h in headers if not _is_num_col(table, h)]
        x = text_cols[0] if text_cols else headers[0]
    if not ys:
        num_cols = [h for h in headers if h != x and _is_num_col(table, h)]
        if not num_cols:
            raise ValueError("表里没有可作纵轴的数值列；列有：" + "、".join(headers))
        ys = [num_cols[0]]
    if kind and kind not in KINDS:
        # 拼错的图型名不能静默画成柱状图：那等于用一张错图回答了一个没被理解的需求
        raise ValueError(f"不支持的图型 {kind!r}；支持：{'、'.join(sorted(KINDS))}")
    if kind not in KINDS:
        kind = "grouped_bar" if (fig.get("series") or case.get("series") or len(ys) > 1) else "bar"

    if not _has_col(table, x):
        raise ValueError(f"figure.x={x!r} 在 {table.path.name} 里不存在；"
                         f"可选列：{'、'.join(headers)}")
    for name in ys:
        if not _has_col(table, name):
            raise ValueError(f"figure.y={name!r} 在 {table.path.name} 里不存在；"
                             f"可选列：{'、'.join(headers)}")

    series = fig.get("series") or case.get("series")
    if series and not _has_col(table, series):
        series = None                      # 可选列写错：降级，不整张图失败
    err = fig.get("yerr") or case.get("yerr")
    if err and not _has_col(table, err):
        err = None
    if not err:
        cand = [h for h in headers if h not in (x, *ys, series) and ERR_HINT.search(h)]
        err = cand[0] if cand else None

    return {
        "kind": kind, "x": x, "y": ys[0], "ys": ys, "series": series, "yerr": err,
        "title": fig.get("title") or case.get("title") or "",
        "xlabel": fig.get("xlabel") or x,
        "ylabel": fig.get("ylabel") or ys[0],
        "unit": fig.get("unit") or case.get("unit") or "",
        "caption": fig.get("caption") or case.get("caption") or "",
        "sig": fig.get("significance") or case.get("significance"),
        "n": fig.get("n") or case.get("n"),
    }


def _fmt(v) -> str:
    """显示用字符串。走 values.fmt 保留 12 位有效数字。

    不能直接用 `f"{f:g}"`：%g 默认只给 6 位，`1234567.8` 会被写成
    `1.23457e+06`，图上的数就和源表对不上了 —— 这正是题面点名的第一种失败。
    """
    return values.fmt(v)


def build_marks(plan: dict, table) -> list[dict]:
    """按 plan 把每个数据点摊成一条 mark，坐标精确到源表单元格。

    支持多列纵轴：`plan["ys"]` 有多列时按列摊开，每条 mark 的 `series` 就是列名。
    这样 `y: ["A","B"]` 这种常见写法不会因为"不是单个字符串"而整张图失败。
    """
    kind, xcol = plan["kind"], plan["x"]
    series_col, err_col = plan["series"], plan["yerr"]
    ycols = plan.get("ys") or [plan["y"]]
    xidx = table.col_index(xcol)
    marks: list[dict] = []
    seq = 0

    if kind == "heatmap":
        # 热图：一个格子一个 mark，行列都要能回指
        for r, row in enumerate(table.rows, start=1):
            for c, h in enumerate(table.headers, start=1):
                if h in (xcol,):
                    continue
                num = values.parse_num(row[c - 1] if c - 1 < len(row) else "")
                if num is None:
                    continue
                seq += 1
                marks.append({"mark_id": f"cell-{seq}", "kind": "heatmap-cell",
                              "row_label": row[xidx].strip() if xidx < len(row) else "",
                              "col_label": h,
                              "x_col": xcol,
                              "value": _fmt(num),
                              "value_num": num,
                              #: 源格原文（如 `<0.01`、`12.4±0.8`）。图上画的是解析后的数，
                              #: 报告与复核要看到原样写法，否则断限值会被读成精确测量。
                              "text": row[c - 1],
                              "source": {"file": table.source_name, "sheet": table.sheet,
                                         "row_index": table.row_line(r),
                                         "col_header": h, "col_index": c}})
        return marks

    for ycol in ycols:
        for r, yv, raw in table.numeric_column(ycol):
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
                    err = values.parse_num(e) if e else None
                except (KeyError, ValueError):
                    err = None
            seq += 1
            mark = {
                "mark_id": f"m{seq}",
                "kind": {"barh": "bar", "grouped_bar": "bar", "line": "point",
                         "scatter": "point", "box": "box", "pie": "sector"}.get(kind, "bar"),
                # 多列纵轴时用列名当系列名；单列时沿用分组列或列名
                "series": (ycol if len(ycols) > 1 else (series or ycol)),
                "x_label": xcell["value"].strip(),
                #: 类目所在的列名。回源审计用它核对"这一行的类目确实是图上标的那个"，
                #: 否则行号错位到数值相同的另一行时会被漏掉。
                "x_col": xcol,
                "value": _fmt(yv if yv is not None else raw),
                #: 精确数值。回源审计拿它与源单元格逐位比对，
                #: 不用显示字符串比 —— 那会把格式差异误判成数据不一致。
                "value_num": yv,
                #: 源格原文。图上画的是解析后的数，报告与复核要看到原样写法。
                "text": raw,
                "numeric": yv is not None,
                "error": err,
                "source": {"file": xcell["file"], "sheet": xcell["sheet"],
                           "row_index": xcell["row_index"],
                           "col_header": ycol, "col_index": ycell_col(table, ycol)},
            }
            if err_col:
                mark["error_source"] = {
                    "file": table.source_name, "row_index": table.row_line(r),
                    "col_header": err_col, "col_index": table.col_index(err_col) + 1}
            marks.append(mark)
    return marks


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
