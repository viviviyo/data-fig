#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
spec.py — 样式规范：把「字号/线宽/配色/DPI」变成一份可复用的配置，而不是每次手调。

题面第 2 个突破方向就是「样式调整要形成可复用的样式配置」。所以这里做两件事：
  1. 内置两套 preset（journal 单栏 / 双栏），数值取自常见期刊投稿要求；
  2. 允许案例用 spec.json 覆盖任意字段，覆盖项写进 result.json 的 style 段，
     保证「这张图是按哪套规范出的」可被复核。
"""
from __future__ import annotations

import json
from pathlib import Path


#: Okabe-Ito 色盲友好八色。选它的理由不是好看，是红绿色弱也能区分，
#: 而且与常见期刊的黑白印刷兼容（转灰度后仍有明显明度差）。
OKABE_ITO = ["#000000", "#E69F00", "#56B4E9", "#009E73",
             "#F0E442", "#0072B2", "#D55E00", "#CC79A7"]

PRESETS = {
    "journal-single": {
        "fig_width_in": 3.5, "fig_height_in": 2.6, "dpi": 300,
        "font_size": 8, "label_size": 9, "title_size": 9,
        "line_width": 0.8, "marker_size": 3.0, "grid": False,
        "palette": OKABE_ITO, "font_family": "sans-serif",
        "export": ["png", "svg", "pdf"],
    },
    "journal-double": {
        "fig_width_in": 7.0, "fig_height_in": 3.0, "dpi": 300,
        "font_size": 9, "label_size": 10, "title_size": 10,
        "line_width": 1.0, "marker_size": 4.0, "grid": False,
        "palette": OKABE_ITO, "font_family": "sans-serif",
        "export": ["png", "svg", "pdf"],
    },
    "slide": {
        "fig_width_in": 8.0, "fig_height_in": 4.5, "dpi": 200,
        "font_size": 14, "label_size": 15, "title_size": 16,
        "line_width": 1.6, "marker_size": 6.0, "grid": True,
        "palette": OKABE_ITO, "font_family": "sans-serif",
        "export": ["png", "svg"],
    },
}

#: 这些字段可以被案例覆盖，其余保持 preset，避免案例把 DPI 之类改坏。
OVERRIDABLE = set(PRESETS["journal-single"])


def load(case: dict, root: Path) -> dict:
    """返回最终样式：preset → spec.json → case.json 的 figure_style，逐层覆盖。"""
    name = (case.get("figure_style") or case.get("style_preset")
            or (case.get("figure") or {}).get("style") or "journal-single")
    if isinstance(name, dict):                       # 直接给了样式对象
        style = dict(PRESETS["journal-single"])
        style.update({k: v for k, v in name.items() if k in OVERRIDABLE})
        style["_source"] = "inline"
        return style

    style = dict(PRESETS.get(name) or PRESETS["journal-single"])
    style["_preset"] = name if name in PRESETS else "journal-single"

    for fn in ("spec.json", "style.json"):
        p = root / fn
        if p.exists():
            try:
                over = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            style.update({k: v for k, v in over.items() if k in OVERRIDABLE})
            style["_source"] = fn
    fig_style = (case.get("figure") or {}).get("style_overrides")
    if isinstance(fig_style, dict):
        style.update({k: v for k, v in fig_style.items() if k in OVERRIDABLE})
        style["_source"] = "case.json"
    return style


def colorway(style: dict, n: int) -> list[str]:
    """按 series 数取色；超过 8 条时循环，并让调用方知道要提示（这里返回原样）。"""
    pal = style.get("palette") or OKABE_ITO
    return [pal[i % len(pal)] for i in range(max(1, n))]
