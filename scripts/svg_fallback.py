#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
svg_fallback.py — 没有 matplotlib 时的纯 Python 出图兜底。

为什么要有这个：评测机器上装了什么，我们控制不了。matplotlib 一旦缺失，
主流做法是直接报错退出、交付为零；而本题最怕的就是「环境一变就交不出图」。
所以这里用标准库自己写 SVG：文字是 <text> 而不是转曲路径，
Illustrator / Inkscape / Figma 打开就能改，正好满足「可编辑源文件」这一条。

约定：输入仍是 plan + marks + style，与 render.py 完全一致，只管画。
精度上它比 matplotlib 朴素（没做刻度自适应重叠、没做复杂图例排布），
所以只要 matplotlib 在，优先用 matplotlib；这个文件是保险，不是主力。
"""
from __future__ import annotations

import math

PX_PER_IN = 96.0
MARGIN = {"left": 78, "right": 24, "top": 44, "bottom": 62}


def _num(m: dict) -> float:
    if m.get("numeric") is False:
        return float("nan")
    try:
        return float(str(m.get("value", "")).replace(",", ""))
    except (TypeError, ValueError):
        return float("nan")


def _esc(s: object) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    """把 [lo, hi] 摊成好看的整刻度（1/2/5×10^k）。"""
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return [0.0, 1.0]
    if hi == lo:
        hi = lo + 1.0
    raw = (hi - lo) / max(1, n)
    exp = math.floor(math.log10(raw)) if raw > 0 else 0
    base = raw / (10 ** exp)
    step = (1 if base <= 1 else 2 if base <= 2 else 5 if base <= 5 else 10) * (10 ** exp)
    start = math.floor(lo / step) * step
    ticks: list[float] = []
    v = start
    while v <= hi + step * 0.5 and len(ticks) < 24:
        ticks.append(round(v, 10))
        v += step
    return ticks


def _fmt_tick(v: float) -> str:
    if v == 0:
        return "0"
    a = abs(v)
    if a >= 1e5 or a < 1e-3:
        return f"{v:.2e}"
    return f"{v:g}"


def _blend(c1: str, c2: str, t: float) -> str:
    def rgb(h: str) -> tuple[int, int, int]:
        h = h.lstrip("#")
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    a, b = rgb(c1), rgb(c2)
    m = [round(a[i] + (b[i] - a[i]) * t) for i in range(3)]
    return "#%02X%02X%02X" % tuple(m)


def _heat_color(t: float) -> str:
    """viridis 的近似：深紫 → 蓝绿 → 亮黄，避免引入 colormap 依赖。"""
    stops = ["#440154", "#3B528B", "#21918C", "#5EC962", "#FDE725"]
    t = min(max(t, 0.0), 1.0) * (len(stops) - 1)
    i = min(int(t), len(stops) - 2)
    return _blend(stops[i], stops[i + 1], t - i)


class Handle:
    """没有 matplotlib 时的「图」。它只是一段 SVG 文本，接口与 Figure 对齐到够用。"""

    engine = "svg-fallback"

    def __init__(self, plan: dict, marks: list[dict], style: dict):
        self.svg_text = render(plan, marks, style)


def render(plan: dict, marks: list[dict], style: dict) -> str:
    """返回一段完整 SVG 文本。"""
    W = style["fig_width_in"] * PX_PER_IN
    H = style["fig_height_in"] * PX_PER_IN
    fs = style.get("font_size", 9)
    lw = style.get("line_width", 1.0)
    pal = style.get("palette") or ["#0072B2"]
    cat = style.get("category_colors") or pal
    kind = plan.get("kind", "bar")
    font = "SimHei, 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif"

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.0f}" height="{H:.0f}" '
        f'viewBox="0 0 {W:.0f} {H:.0f}">',
        '<rect width="100%" height="100%" fill="#FFFFFF"/>',
        f'<g font-family="{font}" font-size="{fs}" fill="#1A1A1A">',
    ]
    if plan.get("title"):
        parts.append(f'<text x="{W / 2:.0f}" y="26" text-anchor="middle" '
                     f'font-size="{fs + 2}">{_esc(plan["title"])}</text>')

    art = _Art(parts, W, H, fs, lw, pal, cat)
    if kind == "pie":
        art.pie(plan, marks)
    elif kind == "heatmap":
        art.heatmap(plan, marks)
    else:
        art.axes_chart(plan, marks, kind)
    parts.append("</g></svg>")
    return "\n".join(parts)


class _Art:
    """把图元画到画布上。所有坐标都在这里算清楚，别处不再碰几何。"""

    def __init__(self, parts, W, H, fs, lw, pal, cat):
        self.p, self.W, self.H = parts, W, H
        self.fs, self.lw = fs, lw
        self.pal, self.cat = pal, cat
        self.x0 = MARGIN["left"]
        self.y0 = MARGIN["top"]
        self.x1 = W - MARGIN["right"]
        self.y1 = H - MARGIN["bottom"]

    # ---------- 坐标轴类图 ----------
    def axes_chart(self, plan, marks, kind):
        horiz = kind == "barh"
        vals = [v for v in (_num(m) for m in marks) if v == v]
        errs = [abs(float(m["error"])) for m in marks if m.get("error") is not None]
        lo = min(vals + [0.0])
        hi = max(vals + [0.0])
        pad = (hi - lo) * 0.08 or 1.0
        if errs and not horiz:
            hi += max(errs)
        lo, hi = (lo - pad if lo < 0 else min(0.0, lo)), hi + pad

        ticks = _nice_ticks(lo, hi)
        tmin, tmax = ticks[0], ticks[-1]
        span = (tmax - tmin) or 1.0
        # 每个数据单位对应多少像素；误差线长度靠它换算
        self._scale = ((self.x1 - self.x0) if horiz else (self.y1 - self.y0)) / span

        if horiz:
            def vx(v):
                return self.x0 + (v - tmin) / span * (self.x1 - self.x0)
            axis_lo, axis_hi = self.x0, self.x1
        else:
            def vy(v):
                return self.y1 - (v - tmin) / span * (self.y1 - self.y0)
            axis_lo, axis_hi = self.y1, self.y0

        # 轴与刻度
        self.p.append(f'<line x1="{self.x0}" y1="{self.y1}" x2="{self.x1}" y2="{self.y1}" '
                      f'stroke="#1A1A1A" stroke-width="{self.lw}"/>')
        self.p.append(f'<line x1="{self.x0}" y1="{self.y0}" x2="{self.x0}" y2="{self.y1}" '
                      f'stroke="#1A1A1A" stroke-width="{self.lw}"/>')
        for t in ticks:
            if horiz:
                x = vx(t)
                self.p.append(f'<line x1="{x:.1f}" y1="{self.y1}" x2="{x:.1f}" '
                              f'y2="{self.y1 + 4}" stroke="#1A1A1A" stroke-width="{self.lw}"/>')
                self.p.append(f'<text x="{x:.1f}" y="{self.y1 + 16}" text-anchor="middle" '
                              f'font-size="{self.fs - 1}">{_fmt_tick(t)}</text>')
            else:
                y = vy(t)
                self.p.append(f'<line x1="{self.x0 - 4}" y1="{y:.1f}" x2="{self.x0}" '
                              f'y2="{y:.1f}" stroke="#1A1A1A" stroke-width="{self.lw}"/>')
                self.p.append(f'<text x="{self.x0 - 7}" y="{y + 3:.1f}" text-anchor="end" '
                              f'font-size="{self.fs - 1}">{_fmt_tick(t)}</text>')

        groups: dict[str, list[dict]] = {}
        for m in marks:
            groups.setdefault(m.get("series") or "", []).append(m)
        base = list(groups.values())[0]
        n_cat = len(base)
        ylabel = _y_label(plan)

        if kind in ("bar", "grouped_bar"):
            n_ser = max(1, len(groups))
            slot = (self.y1 - self.y0) / max(1, n_cat) if horiz else \
                   (self.x1 - self.x0) / max(1, n_cat)
            bw = slot * 0.72 / n_ser
            for si, (sname, ms) in enumerate(groups.items()):
                for i, m in enumerate(ms):
                    v = _num(m)
                    if v != v:
                        continue
                    color = self.cat[(i + si) % len(self.cat)] if n_ser == 1 else \
                            self.pal[si % len(self.pal)]
                    if horiz:
                        c = self.y0 + slot * (i + 0.5) + (si - (n_ser - 1) / 2) * bw
                        x = vx(min(0.0, v))
                        w = abs(vx(v) - vx(0.0))
                        self.p.append(f'<rect x="{x:.1f}" y="{c - bw / 2:.1f}" width="{w:.1f}" '
                                      f'height="{bw:.1f}" fill="{color}"/>')
                        self._xerr(m, vx(v), c, color)
                    else:
                        c = self.x0 + slot * (i + 0.5) + (si - (n_ser - 1) / 2) * bw
                        y = vy(max(0.0, v))
                        h = abs(vy(v) - vy(0.0))
                        self.p.append(f'<rect x="{c - bw / 2:.1f}" y="{y:.1f}" width="{bw:.1f}" '
                                      f'height="{h:.1f}" fill="{color}"/>')
                        self._yerr(m, c, vy(v), color)
            for i, m in enumerate(base):
                self._cat_label(i, m, horiz, slot, base)
            self._axis_titles(plan, horiz, ylabel)

        elif kind in ("line", "scatter"):
            slot = (self.x1 - self.x0) / max(1, n_cat)
            for si, (sname, ms) in enumerate(groups.items()):
                color = self.pal[si % len(self.pal)]
                pts = [(self.x0 + slot * (i + 0.5), vy(_num(m)))
                       for i, m in enumerate(ms) if _num(m) == _num(m)]
                if kind == "line" and len(pts) > 1:
                    d = " ".join(f"{'M' if i == 0 else 'L'}{x:.1f},{y:.1f}"
                                 for i, (x, y) in enumerate(pts))
                    self.p.append(f'<path d="{d}" fill="none" stroke="{color}" '
                                  f'stroke-width="{self.lw + 0.4}"/>')
                for i, m in enumerate(ms):
                    v = _num(m)
                    if v != v:
                        continue
                    x = self.x0 + slot * (i + 0.5)
                    r = max(2.0, self.lw + 1.5)
                    self.p.append(f'<circle cx="{x:.1f}" cy="{vy(v):.1f}" r="{r:.1f}" '
                                  f'fill="{color}"/>')
                    self._yerr(m, x, vy(v), color)
            for i, m in enumerate(base):
                self._cat_label(i, m, False, slot, base)
            self._axis_titles(plan, False, ylabel)

        else:                                   # box：直接算五数概括
            v = sorted(x for x in (_num(m) for m in marks) if x == x)
            if v:
                q1, med, q3 = _quantile(v, .25), _quantile(v, .5), _quantile(v, .75)
                cx = (self.x0 + self.x1) / 2
                bw = (self.x1 - self.x0) * 0.18
                self.p.append(f'<rect x="{cx - bw:.1f}" y="{vy(q3):.1f}" width="{2 * bw:.1f}" '
                              f'height="{max(1, vy(q1) - vy(q3)):.1f}" fill="none" '
                              f'stroke="{self.pal[0]}" stroke-width="{self.lw}"/>')
                self.p.append(f'<line x1="{cx - bw:.1f}" y1="{vy(med):.1f}" x2="{cx + bw:.1f}" '
                              f'y2="{vy(med):.1f}" stroke="{self.pal[0]}" '
                              f'stroke-width="{self.lw + 0.4}"/>')
                for q in (min(v), max(v)):
                    self.p.append(f'<line x1="{cx:.1f}" y1="{vy(q):.1f}" x2="{cx:.1f}" '
                                  f'y2="{vy(med):.1f}" stroke="{self.pal[0]}" '
                                  f'stroke-width="{self.lw * 0.8}" stroke-dasharray="3 3"/>')
                self.p.append(f'<text x="{cx:.1f}" y="{self.y1 + 16}" text-anchor="middle" '
                              f'font-size="{self.fs - 1}">{_esc(plan.get("xlabel") or "")}</text>')
            self._axis_titles(plan, False, ylabel)

    def _cat_label(self, i, m, horiz, slot, base):
        lbl = str(m.get("x_label") or "")
        rot = " rotate(-30 %d,%d)" % (0, 0) if len(lbl) > 10 else ""
        if horiz:
            y = self.y0 + slot * (i + 0.5) + 3
            self.p.append(f'<text x="{self.x0 - 7}" y="{y:.1f}" text-anchor="end" '
                          f'font-size="{self.fs - 1}">{_esc(lbl)}</text>')
        else:
            x = self.x0 + slot * (i + 0.5)
            if rot:
                self.p.append(f'<text x="{x:.1f}" y="{self.y1 + 16}" text-anchor="end" '
                              f'font-size="{self.fs - 1}" transform="rotate(-30 {x:.1f} '
                              f'{self.y1 + 16})">{_esc(lbl)}</text>')
            else:
                self.p.append(f'<text x="{x:.1f}" y="{self.y1 + 16}" text-anchor="middle" '
                              f'font-size="{self.fs - 1}">{_esc(lbl)}</text>')

    def _yerr(self, m, x, y, color):
        e = m.get("error")
        if e is None:
            return
        e = abs(float(e))
        if e == 0:
            return
        px = self._scale * e          # 误差长度按同一比例尺换算成像素
        self.p.append(f'<line x1="{x:.1f}" y1="{y - px:.1f}" x2="{x:.1f}" y2="{y + px:.1f}" '
                      f'stroke="{color}" stroke-width="{self.lw * 0.8}"/>')
        for s in (-1, 1):
            self.p.append(f'<line x1="{x - 3:.1f}" y1="{y + s * px:.1f}" x2="{x + 3:.1f}" '
                          f'y2="{y + s * px:.1f}" stroke="{color}" '
                          f'stroke-width="{self.lw * 0.8}"/>')

    def _xerr(self, m, x, y, color):
        e = m.get("error")
        if e is None:
            return
        px = self._scale * abs(float(e))
        self.p.append(f'<line x1="{x - px:.1f}" y1="{y:.1f}" x2="{x + px:.1f}" y2="{y:.1f}" '
                      f'stroke="{color}" stroke-width="{self.lw * 0.8}"/>')
        for s in (-1, 1):
            self.p.append(f'<line x1="{x + s * px:.1f}" y1="{y - 3:.1f}" '
                          f'x2="{x + s * px:.1f}" y2="{y + 3:.1f}" stroke="{color}" '
                          f'stroke-width="{self.lw * 0.8}"/>')

    def _axis_titles(self, plan, horiz, ylabel):
        if horiz:
            self.p.append(f'<text x="{(self.x0 + self.x1) / 2:.0f}" y="{self.H - 22}" '
                          f'text-anchor="middle">{_esc(ylabel)}</text>')
            self.p.append(f'<text x="16" y="{(self.y0 + self.y1) / 2:.0f}" text-anchor="middle" '
                          f'transform="rotate(-90 16 {(self.y0 + self.y1) / 2:.0f})">'
                          f'{_esc(plan.get("xlabel") or "")}</text>')
        else:
            self.p.append(f'<text x="{(self.x0 + self.x1) / 2:.0f}" y="{self.H - 22}" '
                          f'text-anchor="middle">{_esc(plan.get("xlabel") or "")}</text>')
            self.p.append(f'<text x="16" y="{(self.y0 + self.y1) / 2:.0f}" text-anchor="middle" '
                          f'transform="rotate(-90 16 {(self.y0 + self.y1) / 2:.0f})">'
                          f'{_esc(ylabel)}</text>')

    # ---------- 饼图 ----------
    def pie(self, plan, marks):
        keep = [(m, _num(m)) for m in marks if _num(m) == _num(m)]
        total = sum(max(0.0, v) for _, v in keep) or 1.0
        cx, cy = (self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2
        r = min(self.x1 - self.x0, self.y1 - self.y0) * 0.38
        ang = -math.pi / 2
        for i, (m, v) in enumerate(keep):
            frac = max(0.0, v) / total
            d = frac * 2 * math.pi
            x2, y2 = cx + r * math.cos(ang + d), cy + r * math.sin(ang + d)
            large = 1 if d > math.pi else 0
            self.p.append(
                f'<path d="M{cx:.1f},{cy:.1f} L{cx + r * math.cos(ang):.1f},'
                f'{cy + r * math.sin(ang):.1f} A{r:.1f},{r:.1f} 0 {large} 1 '
                f'{x2:.1f},{y2:.1f} Z" fill="{self.cat[i % len(self.cat)]}" '
                f'stroke="#FFFFFF" stroke-width="1"/>')
            mid = ang + d / 2
            lx = cx + r * 0.62 * math.cos(mid)
            ly = cy + r * 0.62 * math.sin(mid)
            self.p.append(f'<text x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle" '
                          f'font-size="{self.fs - 1}" fill="#FFFFFF">'
                          f'{frac * 100:.0f}%</text>')
            ang += d
        # 图例放右侧，避免长标签压在图面上
        for i, (m, v) in enumerate(keep):
            y = self.y0 + i * (self.fs + 6)
            self.p.append(f'<rect x="{self.x1 - 96}" y="{y - self.fs + 2}" width="9" height="9" '
                          f'fill="{self.cat[i % len(self.cat)]}"/>')
            self.p.append(f'<text x="{self.x1 - 83}" y="{y}" font-size="{self.fs - 1}">'
                          f'{_esc(m.get("x_label"))}</text>')

    # ---------- 热图 ----------
    def heatmap(self, plan, marks):
        rows = sorted({str(m.get("row_label")) for m in marks})
        cols = sorted({str(m.get("col_label")) for m in marks})
        vals = [v for v in (_num(m) for m in marks) if v == v]
        lo, hi = (min(vals), max(vals)) if vals else (0.0, 1.0)
        cw = (self.x1 - self.x0) / max(1, len(cols))
        ch = (self.y1 - self.y0) / max(1, len(rows))
        for m in marks:
            v = _num(m)
            if v != v:
                continue
            t = 0.5 if hi == lo else (v - lo) / (hi - lo)
            x = self.x0 + cols.index(str(m.get("col_label"))) * cw
            y = self.y0 + rows.index(str(m.get("row_label"))) * ch
            self.p.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{cw:.1f}" height="{ch:.1f}" '
                          f'fill="{_heat_color(t)}" stroke="#FFFFFF" stroke-width="0.6"/>')
            ink = "#1A1A1A" if t > 0.6 else "#FFFFFF"
            self.p.append(f'<text x="{x + cw / 2:.1f}" y="{y + ch / 2 + 3:.1f}" '
                          f'text-anchor="middle" font-size="{self.fs - 2}" '
                          f'fill="{ink}">{_fmt_tick(v)}</text>')
        for i, c in enumerate(cols):
            x = self.x0 + (i + 0.5) * cw
            self.p.append(f'<text x="{x:.1f}" y="{self.y1 + 16}" text-anchor="end" '
                          f'font-size="{self.fs - 1}" transform="rotate(-30 {x:.1f} '
                          f'{self.y1 + 16})">{_esc(c)}</text>')
        for i, r in enumerate(rows):
            y = self.y0 + (i + 0.5) * ch + 3
            self.p.append(f'<text x="{self.x0 - 7}" y="{y:.1f}" text-anchor="end" '
                          f'font-size="{self.fs - 1}">{_esc(r)}</text>')


def _y_label(plan: dict) -> str:
    label = plan.get("ylabel") or ""
    unit = (plan.get("unit") or "").strip()
    if unit and unit not in label:
        return f"{label} ({unit})" if label else unit
    return label


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return float("nan")
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)
