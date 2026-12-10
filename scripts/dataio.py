#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dataio.py — 把源数据表读成带行列坐标的表，坐标全程保留。

为什么不用 pandas：这里要的是「每个单元格在原始文件里的位置」，pandas 读完只剩
DataFrame，行号列号一旦丢了，"图元能否回到源数据"就无从谈起。所以自己读，
每格都带 (file, sheet, row, col_header) 四元定位。

支持：.csv / .tsv / .xlsx（xlsx 需要 openpyxl，缺了就如实报，不猜内容）。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path


class Table:
    """一张表：headers 是列名，rows 是原始字符串行，loc 记录每格在文件里的位置。"""

    def __init__(self, path: Path, headers: list[str], rows: list[list[str]],
                 sheet: str | None = None, header_row: int = 1,
                 line_map: list[int] | None = None):
        self.path = path
        self.headers = headers
        self.rows = rows
        self.sheet = sheet
        self.header_row = header_row
        #: 每行在文件里的真实行号。Markdown 表格中间隔着分隔行，
        #: 光靠「表头行 + 序号」会算错，所以允许显式给出行号表。
        self.line_map = line_map

    def row_line(self, row_no: int) -> int:
        """数据行序号（1 起）→ 文件里的真实行号。"""
        if self.line_map and 1 <= row_no <= len(self.line_map):
            return self.line_map[row_no - 1]
        return self.header_row + row_no

    def __len__(self) -> int:
        return len(self.rows)

    def col_index(self, name: str) -> int:
        """列名 → 列下标；支持大小写不敏感与前后空格。找不到抛 KeyError。"""
        want = str(name).strip().lower()
        for i, h in enumerate(self.headers):
            if h.strip().lower() == want:
                return i
        raise KeyError(f"{self.path.name} 里没有列 {name!r}；现有列：{self.headers}")

    def cell(self, row_no: int, col: str):
        """取一格，连同它在源文件里的坐标一起返回。

        row_no 是 1 起的**数据行序号**（不含表头），col 是列名。
        返回的 row_index 是文件里的真实行号（表头占 1 行时，数据首行 = 2）。
        """
        i = self.col_index(col)
        raw = self.rows[row_no - 1][i] if i < len(self.rows[row_no - 1]) else ""
        return {
            "value": raw,
            "file": self.path.name,
            "sheet": self.sheet,
            "row_index": self.row_line(row_no),
            "col_header": self.headers[i],
            "col_index": i + 1,
        }

    def numeric_column(self, col: str) -> list[tuple[int, float | None, str]]:
        """取一列的数值，附行号；空值与非数值如实标 None，不静默补 0。"""
        i = self.col_index(col)
        out = []
        for r, row in enumerate(self.rows, start=1):
            raw = row[i].strip() if i < len(row) else ""
            try:
                out.append((r, float(raw.replace(",", "")), raw))
            except (ValueError, AttributeError):
                out.append((r, None, raw))
        return out

    def to_dict(self) -> dict:
        return {"file": self.path.name, "sheet": self.sheet,
                "headers": self.headers, "n_rows": len(self.rows)}


def _sniff_delim(path: Path) -> str:
    if path.suffix.lower() == ".tsv":
        return "\t"
    head = path.read_text(encoding="utf-8", errors="ignore")[:2000]
    for d, name in (("\t", "tsv"), (";", "semicolon"), (",", "comma")):
        if head.count(d) > head.count("\n") / 2:
            return d
    return ","


def _read_md_table(path: Path) -> Table:
    """读 Markdown 管道表。行号用文件真实行号，保证图元能回到原文第几行。"""
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    start = None
    for i in range(len(lines) - 1):
        nxt = lines[i + 1].strip().strip("|")
        if lines[i].strip().startswith("|") and nxt and \
                set(nxt.replace("|", "").replace(" ", "")) <= set("-:"):
            start = i
            break
    if start is None:
        raise ValueError(f"{path.name} 里没找到 Markdown 表格")
    rows: list[list[str]] = []
    lines_of: list[int] = []
    for no, ln in enumerate(lines[start:], start=start + 1):
        s = ln.strip()
        if not s.startswith("|"):
            if rows:
                break
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        rows.append(cells)
        lines_of.append(no)
    header = rows[0]
    body = [r for r in rows[1:] if not set("".join(r)) <= set("-: ")]
    keep = [no for r, no in zip(rows[1:], lines_of[1:])
            if not set("".join(r)) <= set("-: ")]
    return Table(path, header, body, header_row=start + 1, line_map=keep)


def _read_json_table(path: Path) -> Table:
    """读 JSON 表：支持 [{...}, ...] 或 {"columns": [...], "rows": [[...]]}。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        for key in ("columns", "headers"):
            if key in data:
                cols = data[key]
                body = data.get("rows") or data.get("data") or []
                if cols and body and not isinstance(body[0], dict):
                    return Table(path, [str(c) for c in cols],
                                 [[("" if c is None else str(c)) for c in r] for r in body])
        for key in ("rows", "data", "records"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list) or not data:
        raise ValueError(f"{path.name} 不是可识别的表格 JSON")
    if isinstance(data[0], dict):
        header = list(data[0].keys())
        body = [[("" if r.get(h) is None else str(r.get(h))) for h in header] for r in data]
        return Table(path, header, body)
    return Table(path, [f"col{i + 1}" for i in range(len(data[0]))],
                 [[str(c) for c in r] for r in data])


def read_table(path: Path) -> Table:
    """读一张表。csv/tsv/md 走标准库，xlsx 走 openpyxl；读不了就抛，不返回空表。"""
    suffix = path.suffix.lower()
    if suffix in (".md", ".markdown", ".txt"):
        return _read_md_table(path)
    if suffix == ".json":
        return _read_json_table(path)
    if suffix == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError as e:                     # pragma: no cover
            raise RuntimeError("读 .xlsx 需要 openpyxl：pip install openpyxl") from e
        wb = load_workbook(path, data_only=True, read_only=True)
        ws = wb.worksheets[0]
        grid = [[("" if c is None else str(c)) for c in row]
                for row in ws.iter_rows(values_only=True)]
        if not grid:
            raise ValueError(f"{path.name} 是空表")
        return Table(path, [str(h) for h in grid[0]], grid[1:],
                     sheet=ws.title, header_row=1)

    delim = _sniff_delim(path)
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        grid = [row for row in csv.reader(f, delimiter=delim)]
    if not grid:
        raise ValueError(f"{path.name} 是空表")
    return Table(path, [h.strip() for h in grid[0]], grid[1:], header_row=1)


#: 认表的优先顺序：同目录多个表时，先找和 case.json 里 data_file 同名的，
#: 否则按扩展名取第一个。
TABLE_SUFFIX = (".csv", ".tsv", ".xlsx", ".xls", ".json", ".md", ".markdown")
#: 这些文件是题目元信息，不是数据表，别当表读
NOT_TABLES = {"case.json", "input.json", "task.json", "config.json",
              "challenge.json", "readme.md", "skill.md"}


def find_tables(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*")
                  if p.is_file() and p.suffix.lower() in TABLE_SUFFIX
                  and p.name.lower() not in NOT_TABLES
                  and not (set(x.lower() for x in p.parts)
                           & {"out", "output", "outputs", "__pycache__", ".git"}))


def load(root: Path, prefer: str | None = None) -> Table:
    """读案例目录里的数据表；prefer 给文件名时优先用它。"""
    tables = find_tables(root)
    if not tables:
        raise FileNotFoundError(f"{root} 下没有数据表（{'/'.join(TABLE_SUFFIX)}）")
    if prefer:
        want = Path(prefer).name.lower()
        hit = [t for t in tables if t.name.lower() == want]
        if hit:
            tables = hit
    return read_table(tables[0])


def preview(table: Table, n: int = 5) -> str:
    head = " | ".join(table.headers)
    body = "\n".join(" | ".join(r[:len(table.headers)]) for r in table.rows[:n])
    return f"{head}\n{body}"


if __name__ == "__main__":                            # pragma: no cover
    import sys
    t = read_table(Path(sys.argv[1]))
    print(json.dumps(t.to_dict(), ensure_ascii=False))
    print(preview(t))
