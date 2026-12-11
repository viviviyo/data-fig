#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
readers.py — 只有标准库时，读 .xlsx 与 .pdf 里的表。

为什么要自己写：评测镜像不保证装了 openpyxl / pdfplumber / pandas，而「数据图表」
这道题拿到的源数据很可能是 xlsx，或是论文附录里的一张 pdf 表。读不到表，就只能
照着图注猜数字——那正是题面点名的失败形态（「图面很漂亮，却没人能说清每根柱子
的数字来自哪一列」）。

两个读取器都只做一件事：把文件变成 `(header, rows)` 的纯文本矩阵，并且
**行号一律用文件里的真实行/工作表行号**，这样图元还能回溯回去。

返回结构（与 dataio.Table 对齐）：

    load_xlsx(path) -> (sheet_name, header, rows)
        rows: [(worksheet_row_number, [cell_text, ...]), ...]
    load_pdf(path)  -> (None, header, rows)
        rows: [(extracted_line_number, [cell_text, ...]), ...]

读不出来就返回 `([], [], [])` 或 `(None, [], [])`，由调用方决定如实报失败，
绝不给一张猜出来的空表。
"""
from __future__ import annotations

import re
import zipfile
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

_NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
}
_COL_RE = re.compile(r"^([A-Za-z]{1,3})(\d+)$")


def col_letters_to_index(letters: str) -> int:
    """A→1，Z→26，AA→27（1 起，与 dataio 的 col_index 一致）。"""
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


# ---------------------------------------------------------------- XLSX

def _shared_strings(zf: zipfile.ZipFile) -> list[str]:
    """共享字符串池：xlsx 里重复出现的文本只存一次，单元格靠下标引用。"""
    try:
        raw = zf.read("xl/sharedStrings.xml")
    except KeyError:
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    out: list[str] = []
    for si in root.findall("m:si", _NS):
        # 一个 si 里可能有多段富文本 <r><t>，要拼起来，不能只取第一段
        out.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
    return out


def _sheet_targets(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    """按 workbook.xml 的 sheet 顺序返回 [(sheet 名, 对应 xml 路径), ...]。"""
    names = zf.namelist()
    try:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    except (KeyError, ET.ParseError):
        cands = sorted(n for n in names if n.startswith("xl/worksheets/sheet"))
        return [(Path(c).stem, c) for c in cands]
    target_of = {rel.get("Id"): rel.get("Target") for rel in rels}
    out: list[tuple[str, str]] = []
    for sheet in wb.findall("m:sheets/m:sheet", _NS):
        rid = sheet.get(f"{{{_NS['r']}}}id")
        target = (target_of.get(rid) or "").lstrip("/")
        if not target:
            continue
        if not target.startswith("xl/"):
            target = "xl/" + target
        if target in names:
            out.append((sheet.get("name") or Path(target).stem, target))
    if not out:
        cands = sorted(n for n in names if n.startswith("xl/worksheets/sheet"))
        out = [(Path(c).stem, c) for c in cands]
    return out


def _read_sheet(zf: zipfile.ZipFile, target: str, shared: list[str]):
    """读一张工作表，返回 [(worksheet_row, {col_index: text}), ...]。"""
    try:
        root = ET.fromstring(zf.read(target))
    except (KeyError, ET.ParseError):
        return []
    grid: list[tuple[int, dict[int, str]]] = []
    for row in root.iter(f"{{{_NS['m']}}}row"):
        try:
            rno = int(row.get("r") or 0)
        except ValueError:
            rno = len(grid) + 1
        if rno <= 0:
            rno = len(grid) + 1
        cells: dict[int, str] = {}
        for c in row.findall("m:c", _NS):
            m = _COL_RE.match(c.get("r") or "")
            col = col_letters_to_index(m.group(1)) if m else len(cells) + 1
            t = c.get("t") or ""
            if t == "s":                                    # 共享字符串
                v = c.find("m:v", _NS)
                try:
                    val = shared[int(v.text or 0)] if v is not None else ""
                except (ValueError, IndexError):
                    val = ""
            elif t == "inlineStr":                          # 内联字符串
                val = "".join(x.text or "" for x in c.iter(f"{{{_NS['m']}}}t"))
            elif t == "b":                                  # 布尔
                v = c.find("m:v", _NS)
                val = "TRUE" if (v is not None and (v.text or "").strip() == "1") else "FALSE"
            else:                                           # 数值 / 日期序列号
                v = c.find("m:v", _NS)
                val = (v.text or "").strip() if v is not None else ""
            if val != "":
                cells[col] = val
        if cells:                                           # 整行为空的跳过，不占行号
            grid.append((rno, cells))
    return grid


def load_xlsx(path: Path, sheet: str | int | None = None):
    """读 xlsx。`sheet` 给名字或 0 起序号；不给则用第一张非空工作表。"""
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        return None, [], []
    with zf:
        shared = _shared_strings(zf)
        targets = _sheet_targets(zf)
        if not targets:
            return None, [], []
        if isinstance(sheet, int):
            if not (0 <= sheet < len(targets)):
                raise ValueError(f"{path.name} 只有 {len(targets)} 张工作表，"
                                 f"请求的序号 {sheet} 越界；"
                                 f"可用：{('、'.join(t[0] for t in targets))}")
            targets = targets[sheet:sheet + 1]
        elif isinstance(sheet, str):
            hit = [t for t in targets if t[0] == sheet]
            if not hit:
                raise ValueError(f"{path.name} 里没有名为 {sheet!r} 的工作表；"
                                 f"可用：{('、'.join(t[0] for t in targets))}")
            targets = hit

        # 指定了表就只读那张；没指定就取第一张有 ≥2 行的表
        for name, target in targets[:1] if isinstance(sheet, (int, str)) else targets:
            grid = _read_sheet(zf, target, shared)
            if len(grid) >= 2:
                return _to_table(name, grid)
        grid = _read_sheet(zf, targets[0][1], shared)
        return _to_table(targets[0][0], grid)


def _to_table(sheet_name: str, grid: list[tuple[int, dict[int, str]]]):
    if len(grid) < 2:
        return sheet_name, [], []
    width = max(max(c) for _, c in grid)
    _, header_cells = grid[0]
    header = [header_cells.get(i, "") for i in range(1, width + 1)]
    rows = [(rno, [cells.get(i, "") for i in range(1, width + 1)])
            for rno, cells in grid[1:]]
    return sheet_name, header, rows


# ---------------------------------------------------------------- PDF

_ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
            b"(": b"(", b")": b")", b"\\": b"\\"}


def _unescape(body: bytes) -> str:
    """把 `(..)` 里的转义解开：\\n \\t \\( \\) \\\\ 与八进制 \\ooo。"""
    out = bytearray()
    i, n = 0, len(body)
    while i < n:
        ch = body[i:i + 1]
        if ch != b"\\":
            out += ch
            i += 1
            continue
        nxt = body[i + 1:i + 2]
        if nxt in _ESCAPES:
            out += _ESCAPES[nxt]
            i += 2
        elif nxt.isdigit():
            k = 0
            while k < 3 and body[i + 1 + k:i + 2 + k].isdigit():
                k += 1
            try:
                out.append(int(body[i + 1:i + 1 + k], 8) & 0xFF)
            except ValueError:
                pass
            i += 1 + k
        else:
            i += 1
    return out.decode("latin-1")


def _pdf_strings(blob: bytes) -> list[str]:
    """从一段内容流里抠出文本操作符的字符串：`(..) Tj` 与 `[..] TJ` 两种写法。"""
    out: list[str] = []
    i, n = 0, len(blob)
    while i < n:
        if blob[i:i + 1] != b"(":
            i += 1
            continue
        i += 1
        start = i
        depth = 1
        while i < n and depth:
            ch = blob[i:i + 1]
            if ch == b"\\":
                i += 2
                continue
            if ch == b"(":
                depth += 1
            elif ch == b")":
                depth -= 1
                if not depth:
                    break
            i += 1
        out.append(_unescape(blob[start:i]))
        i += 1
    return out


def _decode_pdf_text(raw: str) -> str:
    """PDF 里的中文常是 UTF-16BE 存进字符串；按零字节占比试一次解码。"""
    if len(raw) >= 2 and raw.count("\x00") > len(raw) // 3:
        try:
            return raw.encode("latin-1").decode("utf-16-be", errors="replace").strip("\x00")
        except (UnicodeDecodeError, UnicodeEncodeError):
            return raw
    return raw


#: 内容流里我们只关心这几类记号，其余跳过。
_TOK = re.compile(
    rb"(?P<str>\((?:\\.|[^\\()])*\))"
    rb"|(?P<hex><[0-9A-Fa-f\s]*>)"
    rb"|(?P<num>[-+]?(?:\d+\.?\d*|\.\d+))"
    rb"|(?P<name>/[^\s/\[\]<>(){}%]*)"
    rb"|(?P<op>[A-Za-z'\"*]+)"
    rb"|(?P<other>.)",
    re.S,
)


def _streams(data: bytes) -> list[bytes]:
    """解压出所有可解的流。"""
    out: list[bytes] = []
    for m in re.finditer(rb"(?<!end)stream\r?\n", data):
        start = m.end()
        end = data.find(b"endstream", start)
        if end < 0:
            continue
        try:
            out.append(zlib.decompress(data[start:end]))
        except zlib.error:
            continue
    return out


def _text_streams(data: bytes) -> list[bytes]:
    """只保留真正含文本算子的内容流。

    PDF 里的流不只有页面内容：图像、内嵌字体、ICC 配置也是流，解压出来是二进制。
    不过滤的话会把字节垃圾当成"文字行"输出（实测确实会），
    判断标准是同时出现 BT 与 Tj/TJ —— 这是文本对象的最小特征。
    """
    return [b for b in _streams(data)
            if b"BT" in b and (b"Tj" in b or b"TJ" in b)]


def _printable_ratio(text: str) -> float:
    if not text:
        return 0.0
    good = sum(1 for ch in text if ch.isprintable() or ch in "\t\r\n")
    return good / len(text)


def pdf_pages(path: Path) -> list[list[tuple[float, float, float, str]]]:
    """按内容流（≈页）分组抽取 (x, y, 字号, 文本)。

    为什么要按页分组：不同页的坐标原点相同，混在一起会让第 2 页的首行和
    第 1 页的末行被判成同一行，表格立刻变成垃圾。
    """
    try:
        data = path.read_bytes()
    except OSError:
        return []
    pages: list[list[tuple[float, float, float, str]]] = []
    for blob in _text_streams(data):
        words = _dedupe(_page_words(blob))
        if words:
            pages.append(words)
    return pages


def _dedupe(words: list[tuple[float, float, float, str]]) -> list[tuple[float, float, float, str]]:
    """去掉同一位置的重复层与不可读的碎片。

    PDF 常见两种毛病：
      · 伪粗体/投影把同一段字画两遍（坐标只差不到 1pt），不合并就会输出
        "pages 1 - 9, pages 1 - 9"；
      · 字体子集缺 ToUnicode 时解出的是控制字符，留着只会污染下游。
    """
    seen: list[tuple[str, float, float]] = []
    out: list[tuple[float, float, float, str]] = []
    for x, y, fs, text in words:
        if _printable_ratio(text) < 0.8:
            continue
        key = text.strip()
        # 容差 3pt/2pt：伪粗体与投影层的偏移就在这个量级，死抠整数坐标会漏
        if any(key == k and abs(x - sx) <= 3.0 and abs(y - sy) <= 2.0
               for k, sx, sy in seen[-400:]):
            continue
        seen.append((key, x, y))
        out.append((x, y, fs, text))
    return out


def _page_words(blob: bytes) -> list[tuple[float, float, float, str]]:
    """一个内容流 → 词序列。图形状态机只跟踪落笔点、字号与前距。"""
    words: list[tuple[float, float, float, str]] = []
    # 文本矩阵 (e, f) 就是当前落笔点；字号用于估算字宽与列间距
    x = y = 0.0
    line_x = line_y = 0.0
    font_size = 10.0
    leading = 0.0
    operands: list = []

    for m in _TOK.finditer(blob):
        kind = m.lastgroup
        tok = m.group(0)
        if kind == "num":
            try:
                operands.append(float(tok))
            except ValueError:
                operands.append(0.0)
            continue
        if kind in ("str", "hex", "name"):
            operands.append(tok)
            continue
        if kind in ("other", None):
            continue
        op = tok.decode("latin-1")

        if op == "BT":
            x = y = line_x = line_y = 0.0
        elif op == "Tm" and len(operands) >= 6:
            nums = [o for o in operands[-6:] if isinstance(o, float)]
            if len(nums) == 6:
                line_x, line_y = nums[4], nums[5]
                x, y = line_x, line_y
        elif op in ("Td", "TD") and len(operands) >= 2:
            nums = [o for o in operands[-2:] if isinstance(o, float)]
            if len(nums) == 2:
                if op == "TD":
                    leading = -nums[1]
                line_x += nums[0]
                line_y += nums[1]
                x, y = line_x, line_y
        elif op == "T*":
            line_y -= leading
            y, x = line_y, line_x
        elif op == "TL" and operands and isinstance(operands[-1], float):
            leading = abs(operands[-1])
        elif op == "Tf" and operands:
            nums = [o for o in operands[-2:] if isinstance(o, float)]
            if nums:
                font_size = abs(nums[-1]) or 10.0
        elif op in ("Tj", "'", '"'):
            if op != "Tj":
                line_y -= leading
                y, x = line_y, line_x
            text = ""
            if operands and isinstance(operands[-1], bytes):
                tok = operands[-1]
                text = (_decode_hex(tok) if tok[:1] == b"<"
                        else _decode_pdf_text(_unescape(_strip_paren(tok))))
            if text.strip():
                words.append((x, y, font_size, text))
            x += _est_width(text, font_size)
        elif op == "TJ":
            text = _join_tj_array(_last_array(blob, m.start()))
            if text.strip():
                words.append((x, y, font_size, text))
            x += _est_width(text, font_size)
        operands.clear()
    return words


def _strip_paren(tok: bytes) -> bytes:
    return tok[1:-1] if tok[:1] == b"(" and tok[-1:] == b")" else tok


def _decode_hex(tok: bytes) -> str:
    """`<00410042>` 这种十六进制字符串要真正解码，不能原样当文本输出。

    PDF 用十六进制写字符串很常见（尤其子集字体与 CID 字体）。不解码的话，
    表里会赫然出现一串 `<0041>`，而正文其实是一个普通的 "A"。
    """
    body = tok[1:-1] if tok[:1] == b"<" else tok
    body = re.sub(rb"\s", b"", body)
    if len(body) % 2:
        body += b"0"
    try:
        raw = bytes.fromhex(body.decode("ascii"))
    except (ValueError, UnicodeDecodeError):
        return ""
    return _decode_pdf_text(raw.decode("latin-1"))


def _est_width(text: str, font_size: float) -> float:
    """估一个词的横向宽度：西文按 0.5 em，CJK 按 1 em。够用来判断列间距。"""
    w = 0.0
    for ch in text:
        w += font_size * (1.0 if ord(ch) > 0x2E80 else 0.5)
    return w


def _last_array(blob: bytes, pos: int) -> list:
    """取出 `... ] TJ` 的数组内容（元素是 bytes 或 float）。

    必须**向前**找 `]`：TJ 的数组总在操作符之前。曾经写成向后找 `find(b"]", pos)`，
    结果把后面那个数组的内容也吞进来了，几行文字被拼成一个词 —— 这类错误
    不会报异常，只会让抽出来的表全错，所以这里用 rfind 定死方向。
    """
    end = blob.rfind(b"]", 0, pos)
    if end < 0:
        return []
    start = blob.rfind(b"[", 0, end)
    if start < 0:
        return []
    body = blob[start + 1:end]
    out: list = []
    for m in _TOK.finditer(body):
        if m.lastgroup == "str":
            out.append(_unescape(_strip_paren(m.group(0))).encode("latin-1"))
        elif m.lastgroup == "hex":
            out.append(_decode_hex(m.group(0)).encode("latin-1"))
        elif m.lastgroup == "num":
            try:
                out.append(float(m.group(0)))
            except ValueError:
                pass
    return out


def _join_tj_array(arr: list) -> str:
    """TJ 数组：字符串直接拼，数字是字距微调 —— 明显后退（>0.25 em）就补空格。"""
    parts: list[str] = []
    for el in arr:
        if isinstance(el, bytes):
            parts.append(_decode_pdf_text(el.decode("latin-1")))
        elif isinstance(el, float) and el < -180:      # 千分之一 em 为单位
            parts.append(" ")
    return "".join(parts)


def _panels(words: list[tuple[float, float, float, str]]) -> list[list]:
    """按「栏缝」把一页切成若干纵栏。

    双栏论文是本领域最常见的排版：左右两栏处在同一 y 上，若只按 y 聚行，
    会把两个不同表格的行缝在一起（左栏的 Method 和右栏的 Train size 变一行）。
    这里投影 x 轴找最宽的空白缝隙，位置又要落在页宽的中段，才认作栏缝。
    """
    if len(words) < 8:
        return [words]
    spans = sorted((w[0], w[0] + _est_width(w[3], w[2])) for w in words)
    merged: list[list[float]] = [list(spans[0])]
    for lo, hi in spans[1:]:
        if lo <= merged[-1][1] + 0.5:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    if len(merged) < 2:
        return [words]
    left, right = merged[0][0], merged[-1][1]
    width = max(right - left, 1.0)
    fs = sorted(w[2] for w in words)[len(words) // 2] or 10.0

    best = None
    for a, b in zip(merged, merged[1:]):
        gap = b[0] - a[1]
        mid = (a[1] + b[0]) / 2
        frac = (mid - left) / width
        if gap < max(2.5 * fs, 8.0):
            continue
        if not (0.30 <= frac <= 0.70):
            continue
        if best is None or gap > best[0]:
            best = (gap, mid)
    if best is None:
        return [words]
    cut = best[1]
    lw = [w for w in words if w[0] < cut]
    rw = [w for w in words if w[0] >= cut]
    if len(lw) < 3 or len(rw) < 3:
        return [words]
    # 真正的双栏排版：两边都纵向铺开（各有若干行）。
    # 一张单栏宽表也会在中间留出大空白，但它的词几乎都落在同一 y 上 ——
    # 这时把它劈成两栏，表头就被拆成两行了。
    def rows_of(ws: list) -> int:
        return len({round(w[1], 1) for w in ws})
    if rows_of(lw) < 3 or rows_of(rw) < 3:
        return [words]
    return [lw, rw]


def _rows(words: list[tuple[float, float, float, str]]) -> list[str]:
    """按 y 聚行、按 x 排序，用间距还原词界与列界。

    间距规则以字号为基准，省得为不同字号各调一次阈值：
      · 水平间隙 > 0.22 em → 一个空格（词界）
      · 水平间隙 > 1.10 em → 两个空格（列界，pdf_table 认这个）
    """
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (-round(w[1], 1), w[0]))
    lines: list[str] = []
    cur: list[tuple[float, float, str]] = []
    cur_y = ordered[0][1]

    def flush() -> None:
        if not cur:
            return
        cur.sort(key=lambda t: t[0])
        buf = [cur[0][2]]
        prev_x, prev_w = cur[0][0], _est_width(cur[0][2], cur[0][1])
        for wx, fs, txt in cur[1:]:
            gap = wx - (prev_x + prev_w)
            em = max(fs, 1.0)
            if gap > 1.10 * em:
                buf.append("  ")
            elif gap > 0.22 * em:
                buf.append(" ")
            buf.append(txt)
            prev_x, prev_w = wx, _est_width(txt, fs)
        text = "".join(buf).strip()
        if text:
            lines.append(text)

    for wx, wy, fs, txt in ordered:
        if abs(wy - cur_y) > max(1.0, fs * 0.5):
            flush()
            cur = []
            cur_y = wy
        cur.append((wx, fs, txt))
    flush()
    # 三个以上空白一律压成列界（两个空格），避免宽栏留下大量噪音空格
    return [re.sub(r"[ \t]{3,}", "  ", ln) for ln in lines]


def pdf_lines(path: Path) -> list[str]:
    """取 PDF 的文字行（按页、按栏，保持阅读顺序）。

    先走坐标重建（能还原词界与列界，双栏论文按栏分开）；重建不出来再退回
    按操作符切分的朴素路径。两者都取不到就返回空列表 —— 纯扫描件、
    缺 ToUnicode 的字体子集都会这样，这时调用方应如实报「读不了」，不猜。
    """
    pages = pdf_pages(path)
    lines: list[str] = []
    for words in pages:
        for panel in _panels(words):
            lines.extend(_rows(panel))
    if len(lines) >= 2:
        return lines

    try:
        data = path.read_bytes()
    except OSError:
        return lines
    for blob in _text_streams(data):
        for seg in re.split(rb"(?:T[dD*]|Tm)\b", blob):
            parts = _pdf_strings(seg)
            if not parts:
                continue
            text = "".join(_decode_pdf_text(p) for p in parts).replace("\x00", "").strip()
            if text:
                lines.append(text)
    return lines


_NUM_CELL = re.compile(r"^[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?$")

#: 一张数据表的列数上限。超过这个数基本是把整段正文按空格切碎了。
MAX_TABLE_WIDTH = 12
#: 某一列里数值的占比达到这个值，才认为它是「数据列」而不是文字列。
NUMERIC_COL_RATIO = 0.6


def _numeric_count(parts: list[str]) -> int:
    return sum(1 for p in parts if _NUM_CELL.match(p.replace(",", "").strip()))


def _runs(group: list[tuple[int, list[str]]], slack: int = 3) -> list[list[tuple[int, list[str]]]]:
    """把同列数的行按行号连续性切成块。表格总是连续的，散落各处的行不是表。"""
    out: list[list[tuple[int, list[str]]]] = []
    cur: list[tuple[int, list[str]]] = []
    for idx, parts in group:
        if cur and idx - cur[-1][0] > slack:
            out.append(cur)
            cur = []
        cur.append((idx, parts))
    if cur:
        out.append(cur)
    return out


def _score_block(block: list[tuple[int, list[str]]]) -> float:
    """给一个候选块打分：数据列数 × 行数。

    为什么要数字值列而不是数总列数：正文被按空格切开后能凑出十几"列"，
    但没有任何一列是稳定数值；真表格恰恰相反——少则两三列，每列从上到下都是数。
    这个判据把两者分开了。
    """
    body = [p for _, p in block[1:]]
    if len(body) < 2:
        return 0.0
    width = len(body[0])
    data_cols = 0
    for c in range(width):
        n = sum(1 for p in body if c < len(p) and _NUM_CELL.match(p[c].replace(",", "").strip()))
        if n / len(body) >= NUMERIC_COL_RATIO:
            data_cols += 1
    if data_cols < 1:
        return 0.0
    return data_cols * min(len(body), 30)


def pdf_table(lines: list[str]):
    """把文字行拼成表，返回 (header, [(行号, 各列), ...])。

    选择分三步：
      1. 按切分后的列数分组（列界由 `_rows` 还原成两个空格）；
      2. 同列数的行按行号连续性拆成块 —— 表格是连续的一段，不是散落的几行；
      3. 块内统计「每列有多少格是数值」，取数据列数 × 行数最高的一块。

    第 3 步是关键：只看"出现最多的列数"会挑中参考文献的两列，只看"列数最多"
    会挑中被空格切碎的正文。只有"每列都稳定是数"才像一张表。
    """
    if len(lines) < 2:
        return [], []

    by_width: dict[int, list[tuple[int, list[str]]]] = {}
    for idx, line in enumerate(lines, start=1):
        parts = [p.strip() for p in re.split(r"\s{2,}|\t", line) if p.strip()]
        if len(parts) < 2:
            parts = [p.strip() for p in re.split(r"\s+", line) if p.strip()]
        if len(parts) >= 2:
            by_width.setdefault(len(parts), []).append((idx, parts))

    best = None
    for width, group in by_width.items():
        if not (2 <= width <= MAX_TABLE_WIDTH):
            continue
        for block in _runs(group):
            if len(block) < 3:
                continue
            score = _score_block(block)
            if score <= 0:
                continue
            if best is None or score > best[0]:
                best = (score, block)
    if best is None:
        return [], []

    block = best[1]
    header = block[0][1]
    rows = block[1:]
    # 表头那一行如果本身几乎全是数，说明这张表没有表头，补占位列名而不是把首行数据吞掉
    if _numeric_count(header) >= max(1, len(header) - 1):
        rows = block
        header = [f"col{i + 1}" for i in range(len(block[0][1]))]
    return header, rows


def load_pdf(path: Path):
    """读 pdf 里的一张表；行号是抽取出来的文本行序号（不是页码）。"""
    header, rows = pdf_table(pdf_lines(path))
    return None, header, rows
