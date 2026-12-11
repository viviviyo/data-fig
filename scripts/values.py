#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
values.py — 一个单元格里的「数」到底是什么。

实验表里的数值很少是干净的 `12.4`。真实写法至少有六种，而它们在图上的含义
完全不同：

  `45.2%`        百分号只是单位，数是 45.2
  `1,234.5`      千分位是排版，数是 1234.5
  `12.4±0.8`     主值 12.4，误差 0.8（误差不该被丢掉，也不该被当成主值）
  `12.4 (0.8)`   同上，括号写法
  `<0.01`        断限值 —— 真实值未知，只能当边界画
  `12–15`        区间 —— 取的是下界，不是精确数
  `ND / n.a.`    缺失 —— **不是 0**，绝不能画成 0

把这几类分开，是「图上的数和源数据对得上」的前提。所以这里不返回一个裸 float，
而是同时回答两件事：数值是多少（`parse_num`）、这个数的性质是什么（`value_kind`）。
"""
from __future__ import annotations

import re

NUM_RE = re.compile(r"^[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?$")
_TOKEN = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
#: 区间判定要求「数字 - 数字」，避免把 `1-2` 这样的普通连字符误判；
#: 但切分只能用**分隔符本身**：用带数字的模式去 split 会把两侧的数字一起吃掉
#:（`12–15` 会切出 `1`，就是因为模式匹配到了 `2–1`）。
_RANGE = re.compile(r"\d\s*[–—~～]\s*\d")
_RANGE_SEP = re.compile(r"[–—~～]")

#: 千分位：1,234 / 1,234,567 / 1,234.5（每三位一组，逗号在数字中间）。
_THOUSANDS = re.compile(r"^[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
#: 欧洲小数逗号：0,63 / -3,2（只一个逗号且后接 1–3 位）。
_DECIMAL_COMMA = re.compile(r"^[-+]?\d+,\d{1,3}$")
#: 空格千分位：1 234 / 1 234 567（窄空格也算）。
_SPACE_THOUSANDS = re.compile(r"^[-+]?\d{1,3}(?:[  \u00a0]\d{3})+(?:[.,]\d+)?$")
#: 科学计数的期刊写法：1.5×10^3 / 1.5x10-3 / 1.5×10⁻³
_SCI = re.compile(r"^([-+]?\d+(?:[.,]\d+)?)\s*[×xX·*]\s*10\s*\^?\s*"
                  r"([-+]?\d+|[⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹]+)$")
_SUPERSCRIPT = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
                "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
                "⁻": "-", "⁺": "+"}

#: 这些写法一律视为缺失，不参与任何数值推断。
NULLISH = {"", "-", "--", "—", "–", "/", "nd", "n.d.", "n/a", "na", "nan",
           "null", "none", "缺失", "未测", "无"}


def normalize(text: str) -> str:
    """统一负号与全角逗号；**保留逗号本身**。

    逗号不能在这里删掉：`0,63` 是欧洲小数（=0.63），`1,234` 是千分位（=1234），
    两者的区别恰恰在逗号上。先删再猜必然差 100 倍，所以判断权交给 `parse_num`。
    """
    t = str(text if text is not None else "").strip()
    # 全角/数学负号统一成半角；全角括号也统一，才能识别会计负号
    for ch in ("\u2212", "−", "－"):
        t = t.replace(ch, "-")
    return t.replace("，", ",").replace("（", "(").replace("）", ")")


def is_null(text: str) -> bool:
    return normalize(text).casefold() in NULLISH


def parse_num(text: str) -> float | None:
    """把常见写法解析成 float；解析不出（含缺失）返回 None。

    覆盖的写法，每一条都是真实表里见过的：
      `12.4` / `1,234.5`（千分位）/ `0,63`（欧洲小数逗号）/ `1 234`（空格千分位）
      `45.2%` / `12.4±0.8` / `12.4 (0.8)` / `(1.2)`（会计负号）/ `<0.01` / `12–15`
      `1.2e3` / `1.5×10^3` / `1.5×10⁻³` / 全角负号

    注意 `<0.01` 会返回 0.01 而不是 None —— 断限值在图上有边界含义，
    它的「不精确」由 `value_kind` 单独标记，不能靠丢掉它来表达。
    """
    t = normalize(text)
    if t.casefold() in NULLISH:
        return None

    # 1) 整串被括号包住 = 会计记法的负数：(1.2) → -1.2
    #    注意与误差写法 `12.4 (0.8)` 区分：那个以数字开头，不是整串括号
    neg_paren = t.startswith("(") and t.endswith(")") and t.count("(") == 1
    if neg_paren:
        t = t[1:-1].strip()

    # 2) 科学计数的期刊写法
    m = _SCI.match(t)
    if m:
        base = float(m.group(1).replace(",", "."))
        exp = "".join(_SUPERSCRIPT.get(c, c) for c in m.group(2))
        try:
            val = base * (10.0 ** int(exp))
        except ValueError:
            val = base
        return -val if neg_paren else val

    # 3) 内嵌误差：只取主值（误差由 embedded_uncertainty 单独取）
    for sep in ("±", "+/-", "+-"):
        if sep in t:
            t = t.split(sep, 1)[0]
            break
    if "(" in t:
        t = t.split("(", 1)[0]

    t = t.replace("%", "").replace("％", "").strip()
    if t[:1] in ("<", ">", "≤", "≥"):
        t = t[1:].strip()
    if _RANGE.search(t):
        t = _RANGE_SEP.split(t, 1)[0]
    t = t.strip()

    # 4) 逗号到底是千分位还是小数点 —— 判错了会差 100 倍，必须分开处理
    if _THOUSANDS.match(t):
        t = t.replace(",", "")
    elif _DECIMAL_COMMA.match(t):
        t = t.replace(",", ".")
    elif _SPACE_THOUSANDS.match(t):
        t = re.sub(r"[  \u00a0]", "", t)
        t = t.replace(",", ".")
    else:
        t = t.replace(",", "")

    t = t.strip()
    if t.casefold() in NULLISH:
        return None
    if NUM_RE.match(t):
        try:
            val = float(t)
        except ValueError:
            return None
        return -val if neg_paren and val > 0 else val
    m = _TOKEN.search(t)
    if not m:
        return None
    try:
        val = float(m.group(0))
    except ValueError:
        return None
    return -val if neg_paren and val > 0 else val


def embedded_uncertainty(text: str) -> float | None:
    """单元格里「写在数值旁边」的误差：`12.4±0.8` 或 `12.4 (0.8)`。

    这类误差如果被静默丢掉，图上看不出不确定度，读者会以为每个点都是精确测量。
    尾随的 `%` 不影响误差本身（`12.4 (0.8) %` 的误差仍是 0.8），所以先剥掉。
    """
    t = normalize(text)
    for sep in ("±", "+/-", "+-"):
        if sep in t:
            right = t.split(sep, 1)[1].replace("%", "").replace("％", "")
            m = _TOKEN.search(right)
            return abs(float(m.group(0))) if m else None
    t = t.replace("%", "").replace("％", "").strip()
    m = re.fullmatch(r"\s*[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\s*\(\s*"
                     r"([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*\)\s*", t)
    return abs(float(m.group(1))) if m else None


def is_censored(text: str) -> bool:
    """`<0.01` / `>100` / `≤0.5` —— 断限值，真实值未知。"""
    t = normalize(text)
    return bool(t) and t[0] in "<>≤≥"


def is_range(text: str) -> bool:
    """`12–15` —— 区间，取到的是下界。"""
    return bool(_RANGE.search(normalize(text)))


def value_kind(text: str) -> str:
    """`exact` / `censored` / `range` / `missing`。

    这四个词会原样进 result.json 的 evidence 清单，好让复核的人知道
    「图上这个点为什么画成那样」，而不是只看到一个数。
    """
    if parse_num(text) is None:
        return "missing"
    if is_censored(text):
        return "censored"
    if is_range(text):
        return "range"
    return "exact"


def fmt(v) -> str:
    """数值 → 图上显示的字符串。保留 12 位有效数字，不做 6 位截断。

    `%g` 默认只给 6 位有效数字，`1234567.8` 会变成 `1.23457e+06` ——
    图上的数和源表对不上，恰恰是题面点名的第一种失败形态。
    """
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f != f:                                     # NaN
        return "nan"
    s = f"{f:.12g}"
    if "e" in s or "E" in s:
        return s
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"
