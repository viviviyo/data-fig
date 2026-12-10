#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
lint_fig.py — 图面标注校验：把"看不见的错误"揪出来。

题面列了一串真实失败：数值与源数据对不上、图例与系列错配、量级或单位写错、
误差线含义不明、样本量没写、中文标注变方框。这些错了图还是很漂亮，
所以要机器逐条查，而不是靠人看图。

每条 issue 都带 code / level / msg / fix 四段：code 便于回归，fix 直接给人改。
"""
from __future__ import annotations

import re

#: 常见单位写法。单位不是猜出来的，是要么写在 ylabel 里，要么由案例声明。
UNIT_RE = re.compile(
    r"(\(\s*[%\wµμ/·\^\-\.]+\s*\)|（[^）]{1,12}）|\b(ms|s|min|h|mm|cm|m|km|g|kg|"
    r"mg|µg|mL|L|mol|mM|µM|K|°C|Hz|kHz|MHz|dB|px|dpi|%|pt)\b)")


def _issue(code: str, level: str, msg: str, fix: str) -> dict:
    return {"code": code, "level": level, "msg": msg, "fix": fix}


def _numeric(m: dict) -> float | None:
    """取图元的数值。mark 自带 numeric 布尔标记时以它为准，否则直接尝试解析 value。

    热图格子的 mark 只有 value（没有 numeric 键），这里统一处理，
    避免把热图当成「全是非数值」而误报。
    """
    if m.get("numeric") is False:
        return None
    try:
        return float(str(m.get("value", "")).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _label(m: dict) -> str:
    return str(m.get("x_label") or m.get("row_label") or m.get("col_label") or "")


def lint(plan: dict, marks: list[dict], table, style: dict,
         caption: str = "", font_ok: bool = True) -> list[dict]:
    out: list[dict] = []
    kind = plan.get("kind")

    # 1. 轴标签。饼图与热图的含义写在扇区/行列刻度上，不适用「两轴都要标签」这条。
    if kind not in ("pie", "heatmap"):
        # barh 把数值放到横轴、类目放到纵轴，所以要求正好反过来
        if kind == "barh":
            need = [("xlabel", "横轴（数值）"), ("ylabel", "纵轴（类目）")]
        else:
            need = [("xlabel", "横轴"), ("ylabel", "纵轴")]
        for key, name in need:
            if not str(plan.get(key) or "").strip():
                out.append(_issue("AXIS_LABEL_MISSING", "F",
                                  f"{name}没有标签，读者不知道这一维代表什么",
                                  f"在 case.json 的 figure.{key} 写明含义；有单位写成「名称 (单位)」"))

    # 2. 单位与量级
    value_axis = "xlabel" if kind == "barh" else "ylabel"
    ylabel = str(plan.get(value_axis) or "")
    unit = (plan.get("unit") or "").strip()
    if unit and unit not in ylabel and unit not in caption:
        out.append(_issue("UNIT_MISSING", "W",
                          f"案例声明了单位 {unit!r}，但轴标签与图注都没写",
                          f"把 {value_axis} 改成「{ylabel} ({unit})」"))
    vals = [v for v in (_numeric(m) for m in marks) if v is not None]
    neg = [v for v in vals if v < 0]
    pos = [v for v in vals if v > 0]
    if pos and neg:
        out.append(_issue("SIGN_MIXED", "W",
                          f"同一轴既有负值（最小 {min(neg):g}）又有正值，"
                          "若这是差值/变化量，轴标签要说明基准",
                          "在 ylabel 或图注写明「相对基线变化」并给出基线"))
    if pos:
        span = max(pos) / max(min(pos), 1e-12)
        if span >= 100 and style.get("yscale") != "log":
            out.append(_issue("MAGNITUDE_SPAN", "W",
                              f"数值跨 {span:.0f} 倍，线性轴会把小值压成一条线",
                              "改成对数轴（style.yscale=log），或在图注说明量级差"))
    if any(0 < abs(v) < 0.01 for v in vals) and not UNIT_RE.search(ylabel + caption):
        out.append(_issue("UNIT_AMBIGUOUS", "W",
                          "数值量级很小（<0.01）却没有单位，读者无法判断是比例还是绝对值",
                          "补单位（如 %、ms、a.u.）"))

    # 3. 图例与系列
    series = {m.get("series") for m in marks}
    if len(series) > 1 and not caption and not plan.get("title"):
        out.append(_issue("LEGEND_UNEXPLAINED", "W",
                          f"图上有 {len(series)} 个系列，但既无标题也无图注说明它们的分组依据",
                          "补图注写清系列含义，或加 legend"))
    if len(series) > len(style.get("palette") or []):
        out.append(_issue("PALETTE_EXHAUSTED", "W",
                          f"系列数 {len(series)} 超过配色数，颜色会重复导致无法区分",
                          "改用线型/标记区分，或扩展 palette"))

    # 4. 误差线
    err_marks = [m for m in marks if m.get("error") is not None]
    if err_marks and not re.search(r"(误差|标准差|标准误|置信|SD|SE|CI|error bar)",
                                   caption + plan.get("title", ""), re.I):
        out.append(_issue("ERR_UNDOCUMENTED", "F",
                          f"{len(err_marks)} 个图元带误差线，但图注没说这是 SD 还是 SE、n 是多少",
                          "在图注写明「误差线为 ±1 SD，n=…」，否则读者无法判断显著性"))
    if err_marks:
        bad = [m for m in err_marks if m.get("error") is not None and m["error"] < 0]
        if bad:
            out.append(_issue("ERR_NEGATIVE", "F",
                              "误差线出现负值，多半是把方差列当成了标准差",
                              "检查源列：SD 应为方差的平方根"))

    # 5. 样本量
    if not plan.get("n") and not re.search(r"\bn\s*=\s*\d+", caption, re.I):
        out.append(_issue("N_UNSTATED", "W",
                          "没有交代样本量 n",
                          "在图注写 n=…；若 n 随组不同，逐组标注"))

    # 6. 显著性
    if plan.get("sig") and not re.search(r"(\*|p\s*[<>=]|显著|significan)", caption, re.I):
        out.append(_issue("SIG_UNEXPLAINED", "W",
                          "图上有显著性标记，但图注没说明符号含义与检验方法",
                          "写明「* p<0.05, ** p<0.01（t 检验，双尾）」"))

    # 7. 数据本身的问题
    raw_bad = [m for m in marks if _numeric(m) is None]
    if raw_bad:
        cells = "、".join(f"{_label(m)}→{m.get('value')}" for m in raw_bad[:4])
        out.append(_issue("NON_NUMERIC", "F",
                          f"{len(raw_bad)} 个图元的值不是数值：{cells}",
                          "回源表核对这几格；空值不能当 0 画，缺失要单独标出"))
    seen: dict[str, int] = {}
    for m in marks:
        lbl = _label(m)
        if lbl:
            seen[lbl] = seen.get(lbl, 0) + 1
    dup = {k: v for k, v in seen.items() if v > 1}
    if dup and not plan.get("series"):
        k = list(dup)[0]
        out.append(_issue("DUP_CATEGORY", "F",
                          f"横轴类目 {k!r} 出现 {dup[k]} 次，但没声明分组变量，柱会叠在一起",
                          "指定 figure.series 作为分组列，或合并重复类目"))

    # 8. 版式
    long_lbl = [m for m in marks if len(_label(m)) > 18]
    if long_lbl:
        out.append(_issue("LONG_LABEL", "W",
                          f"{len(long_lbl)} 个类目标签超过 18 字，横轴会重叠",
                          "改横向柱状图（barh），或在标签里换行"))
    if not font_ok:
        out.append(_issue("CJK_FONT", "F",
                          "系统里找不到可渲染中文的字体，中文标注会变方框",
                          "安装 SimHei/微软雅黑，或把标注改为英文"))

    return out


def summarize(issues: list[dict]) -> dict:
    fatal = [i for i in issues if i["level"] == "F"]
    return {"n_issues": len(issues), "n_fatal": len(fatal),
            "ok": not fatal,
            "codes": sorted({i["code"] for i in issues})}
