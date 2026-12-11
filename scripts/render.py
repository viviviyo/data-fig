#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
render.py — 出图与导出。输入只有 plan + marks + style，不碰原始表。

这样安排是为了让「图」和「数据」解耦：图上的每个图元都由某条 mark 驱动，
而每条 mark 都写着它来自哪个文件的哪一行哪一列。想让图变，改 mark；
想查数据，看 mark。render 本身不做任何数据推断。
"""
from __future__ import annotations

from pathlib import Path


def _setup_matplotlib(style: dict) -> tuple[object, bool]:
    """配好 matplotlib，并回答一个问题：这台机器能不能渲染中文。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    names = {f.name for f in font_manager.fontManager.ttflist}
    cjk = [n for n in ("SimHei", "Microsoft YaHei", "Noto Sans CJK SC",
                       "Source Han Sans SC", "WenQuanYi Zen Hei", "SimSun")
           if n in names]
    font_ok = bool(cjk)
    if cjk:
        plt.rcParams["font.sans-serif"] = cjk + ["DejaVu Sans"]
        plt.rcParams["font.family"] = "sans-serif"
    else:
        # 没有中文字体：退回 DejaVu 并把缺字如实报出去，不允许出现一屏方框
        plt.rcParams["font.family"] = "sans-serif"
        plt.rcParams["font.sans-serif"] = ["DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["figure.dpi"] = style["dpi"]
    plt.rcParams["savefig.dpi"] = style["dpi"]
    plt.rcParams["font.size"] = style["font_size"]
    plt.rcParams["axes.labelsize"] = style["label_size"]
    plt.rcParams["axes.titlesize"] = style["title_size"]
    plt.rcParams["lines.linewidth"] = style["line_width"]
    plt.rcParams["axes.linewidth"] = style["line_width"]
    plt.rcParams["svg.fonttype"] = "none"      # SVG 里保留文字，便于二次编辑
    plt.rcParams["pdf.fonttype"] = 42          # PDF 内嵌 TrueType，投稿常用
    return plt, font_ok


def _num(m: dict) -> float:
    """图元的数值。取不到就返回 NaN —— 图上留空，绝不补 0。

    注意不能直接用 m["numeric"]：那是「这格是不是数值」的布尔标记，
    拿它当高度会让每根柱都变成 1。
    """
    if m.get("numeric") is False:
        return float("nan")
    try:
        return float(str(m.get("value", "")).replace(",", ""))
    except (TypeError, ValueError):
        return float("nan")


def _errs(marks: list[dict]) -> list[float] | None:
    """误差线画在图上用绝对值。

    原始误差如果 < 0（数据错误或录入时把减号带进来了），画图不能崩，
    所以这里取绝对值先画出来，同时由 lint 报 ERR_NEGATIVE，
    report 里会写明「图上按 |e| 绘制，源数据待核」。

    某一条缺误差时补 NaN：matplotlib 会跳过该点不画误差线，
    既不会崩，也不会把它当成 0 误差（那等于宣称"测量无误差"）。
    """
    present = [m for m in marks if m.get("error") is not None]
    if not present:
        return None
    out: list[float] = []
    for m in marks:
        e = m.get("error")
        out.append(abs(float(e)) if e is not None else float("nan"))
    return out


def _series_groups(marks: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for m in marks:
        groups.setdefault(m.get("series") or "", []).append(m)
    return groups


def draw(plan: dict, marks: list[dict], style: dict):
    """按图型作图，返回 (fig, font_ok)。

    matplotlib 不在时退回 svg_fallback：fig 变成 svg_fallback.Handle，
    调用方式不变，engine 字段会说明这一轮用的是哪条腿。
    """
    try:
        import matplotlib  # noqa: F401
    except ImportError:
        import svg_fallback
        return svg_fallback.Handle(plan, marks, style), True

    plt, font_ok = _setup_matplotlib(style)
    kind = plan["kind"]
    fig, ax = plt.subplots(figsize=(style["fig_width_in"], style["fig_height_in"]))

    groups = _series_groups(marks)
    palette = style.get("palette") or ["#333333"]
    errs = [m.get("error") for m in marks]

    if kind in ("bar", "grouped_bar"):
        n_series = max(1, len(groups))
        width = 0.8 / n_series
        for si, (sname, ms) in enumerate(groups.items()):
            xs = list(range(len(ms)))
            offset = (si - (n_series - 1) / 2) * width
            yerr = _errs(ms)
            ax.bar([x + offset for x in xs], [_num(m) for m in ms],
                   width=width, label=sname or plan["ylabel"],
                   color=palette[si % len(palette)],
                   yerr=yerr, capsize=2.0, error_kw={"elinewidth": style["line_width"]})
        base = list(groups.values())[0]
        ax.set_xticks(range(len(base)))
        ax.set_xticklabels([m["x_label"] for m in base], rotation=0)

    elif kind == "barh":
        ms = marks
        ax.barh(range(len(ms)), [_num(m) for m in ms],
                color=palette[0], height=0.6, xerr=_errs(ms),
                error_kw={"elinewidth": style["line_width"]})
        ax.set_yticks(range(len(ms)))
        ax.set_yticklabels([m["x_label"] for m in ms])
        ax.invert_yaxis()

    elif kind in ("line", "scatter"):
        for si, (sname, ms) in enumerate(groups.items()):
            xs = list(range(len(ms)))
            ys = [_num(m) for m in ms]
            color = palette[si % len(palette)]
            if kind == "line":
                ax.plot(xs, ys, marker="o", markersize=style["marker_size"],
                        color=color, label=sname)
            else:
                ax.scatter(xs, ys, s=style["marker_size"] ** 2 * 4, color=color, label=sname)
            if any(m.get("error") is not None for m in ms):
                ax.errorbar(xs, ys, yerr=_errs(ms),
                            fmt="none", ecolor=color, capsize=2.0)
        base = list(groups.values())[0]
        ax.set_xticks(range(len(base)))
        ax.set_xticklabels([m["x_label"] for m in base])

    elif kind == "pie":
        # 饼图的每一块必须是真值；缺失格不画扇区，也不并进去凑 100%
        keep = [(m, _num(m)) for m in marks if _num(m) == _num(m)]
        neg = [m for m, v in keep if v < 0]
        if neg:
            # 不取绝对值硬画：负的份额没有"占比"含义，画出来就是错图
            raise ValueError(
                f"饼图不能有负值：{len(neg)} 个图元为负（如 {neg[0].get('x_label')!r}"
                f"={neg[0].get('value')}）；请改用柱状图，或先核对源数据")
        positive = [(m, v) for m, v in keep if v > 0]
        if not positive:
            raise ValueError("饼图没有可用的正值数据（全为 0 或缺失），无法表达占比")
        ax.pie([v for _, v in positive],
               labels=[m["x_label"] for m, _ in positive],
               colors=[palette[i % len(palette)] for i in range(len(positive))],
               textprops={"fontsize": style["font_size"]})
        ax.axis("equal")

    elif kind == "heatmap":
        rows = sorted({m["row_label"] for m in marks})
        cols = sorted({m["col_label"] for m in marks})
        # 缺失格子留 NaN（不显示颜色），不填 0 —— 0 会让人以为那里真的测到 0
        grid = [[float("nan")] * len(cols) for _ in rows]
        for m in marks:
            try:
                grid[rows.index(m["row_label"])][cols.index(m["col_label"])] = float(m["value"])
            except (ValueError, KeyError):
                pass
        im = ax.imshow(grid, cmap="viridis", aspect="auto")
        ax.set_xticks(range(len(cols)))
        ax.set_xticklabels(cols, rotation=30, ha="right")
        ax.set_yticks(range(len(rows)))
        ax.set_yticklabels(rows)
        fig.colorbar(im, ax=ax, shrink=0.8)

    else:                                   # box：直接画原始点，不捏造统计量
        values = [v for v in (_num(m) for m in marks) if v == v]
        if values:
            ax.boxplot([values])
            ax.set_xticks([1])
            ax.set_xticklabels([plan.get("xlabel") or ""])
        ax.set_ylabel(plan["ylabel"] or "")

    if kind not in ("pie",):
        if kind == "barh":
            # 横向柱状：数值在横轴、类目在纵轴，标签要跟着换位
            ax.set_xlabel(_with_unit(plan))
            ax.set_ylabel(plan.get("xlabel") or "")
        else:
            ax.set_xlabel(plan.get("xlabel") or "")
            ax.set_ylabel(_with_unit(plan))
    if plan.get("title"):
        ax.set_title(plan["title"])
    handles, labels = ax.get_legend_handles_labels()
    if len(groups) > 1 and handles:          # 单系列不挂图例，省地方
        ax.legend(frameon=False, fontsize=style["font_size"] - 1)
    if style.get("grid"):
        ax.grid(True, axis="y", linewidth=0.4, alpha=0.4)
    if style.get("yscale") == "log":
        ax.set_yscale("log")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    return fig, font_ok


def _with_unit(plan: dict) -> str:
    label = plan.get("ylabel") or ""
    unit = (plan.get("unit") or "").strip()
    if unit and unit not in label:
        return f"{label} ({unit})" if label else unit
    return label


def export(fig, outdir: Path, stem: str, style: dict) -> dict:
    """导出 PNG（预览/投稿）+ SVG + PDF（可编辑矢量）。返回导出参数，供复核。"""
    outdir.mkdir(parents=True, exist_ok=True)
    made: dict[str, str] = {}

    # 兜底路径：只有 SVG。不假装有 PNG/PDF，如实写进 missing。
    svg_text = getattr(fig, "svg_text", None)
    if svg_text is not None:
        (outdir / f"{stem}.svg").write_text(svg_text, encoding="utf-8")
        made["svg"] = f"{stem}.svg"
        return {
            "files": made, "engine": getattr(fig, "engine", "svg-fallback"),
            "dpi": None, "size_in": [style["fig_width_in"], style["fig_height_in"]],
            "color_space": "sRGB", "editable": {"svg": True, "pdf": False, "pptx": False},
            "missing": [f for f in (style.get("export") or []) if f not in made],
            "note": "环境缺 matplotlib，已用纯 Python SVG 兜底：矢量可编辑，"
                    "但未生成 PNG/PDF 栅格预览。",
        }

    fmt_list = style.get("export") or ["png", "svg", "pdf"]
    for fmt in fmt_list:
        path = outdir / f"{stem}.{fmt}"
        fig.savefig(path, format=fmt, dpi=style["dpi"],
                    bbox_inches="tight", facecolor="white")
        made[fmt] = path.name
    return {
        "files": made, "engine": "matplotlib",
        "dpi": style["dpi"],
        "size_in": [style["fig_width_in"], style["fig_height_in"]],
        "color_space": "RGB",
        "font_type": "TrueType 内嵌（PDF fonttype=42；SVG 保留可编辑文字）",
        "editable": {"svg": True, "pdf": True, "pptx": False},
    }
