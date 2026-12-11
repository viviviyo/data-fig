#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dataio.py — 把源数据表读成带行列坐标的表，坐标全程保留。

为什么不用 pandas：这里要的是「每个单元格在原始文件里的位置」，pandas 读完只剩
DataFrame，行号列号一旦丢了，"图元能否回到源数据"就无从谈起。所以自己读，
每格都带 (file, sheet, row, col_header) 四元定位。

支持的源表：.csv / .tsv / .md（管道表）/ .json（记录或 columns+rows）/
.xlsx（先用标准库 readers.py 读，缺 openpyxl 也能读）/ .pdf（尽力抽取，
读不出就如实报，不猜内容）。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import values


class Table:
    """一张表：headers 是列名，rows 是原始字符串行，loc 记录每格在文件里的位置。"""

    def __init__(self, path: Path, headers: list[str], rows: list[list[str]],
                 sheet: str | None = None, header_row: int = 1,
                 line_map: list[int] | None = None,
                 line_semantics: str = "physical"):
        self.path = path
        self.headers = headers
        self.rows = rows
        self.sheet = sheet
        self.header_row = header_row
        #: 每行在文件里的真实行号。Markdown 表格中间隔着分隔行，
        #: 光靠「表头行 + 序号」会算错，所以允许显式给出行号表。
        self.line_map = line_map
        #: `physical` = 行号是源文件真实行/工作表行；`record` = 行号是第 N 条记录
        #: （json 这种单行文件没有"第几行"的概念，如实标出来，不冒充物理行）。
        self.line_semantics = line_semantics
        #: 相对输入根的路径。源表可能放在子目录里，只记文件名会让回源审计找不到文件。
        self._source_name: str | None = None

    @property
    def source_name(self) -> str:
        return self._source_name or self.path.name

    @source_name.setter
    def source_name(self, value: str) -> None:
        self._source_name = value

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
            "file": self.source_name,
            "sheet": self.sheet,
            "row_index": self.row_line(row_no),
            "col_header": self.headers[i],
            "col_index": i + 1,
        }

    def numeric_column(self, col: str) -> list[tuple[int, float | None, str]]:
        """取一列的数值，附行号；空值与非数值如实标 None，不静默补 0。

        解析走 `values.parse_num` 而不是裸 `float()`：`45.2%`、`1,234.5`、
        `12.4±0.8`、`<0.01`、`12–15` 这些真实写法都要能认出来，
        否则它们会集体被当成缺失，图就少一半柱子。
        """
        i = self.col_index(col)
        out = []
        for r, row in enumerate(self.rows, start=1):
            raw = row[i].strip() if i < len(row) else ""
            out.append((r, values.parse_num(raw), raw))
        return out

    # ---------------------------------------------------------- 回源定位

    def row_no_of_line(self, line: int) -> int | None:
        """文件真实行号 → 数据行序号（1 起）。对不上返回 None。

        这条是「图元 → 源单元格」回源审计的唯一入口：审计拿到的是
        marks 里记的**文件行号**，要把它换回本对象的行序号才能取格。
        """
        if self.line_map:
            for i, ln in enumerate(self.line_map, start=1):
                if ln == line:
                    return i
            return None
        guess = line - self.header_row
        return guess if 1 <= guess <= len(self.rows) else None

    def cell_at_line(self, line: int, col: str):
        """按「文件真实行号 + 列名」取一格；定位不到返回 None（不抛异常）。"""
        row_no = self.row_no_of_line(line)
        if row_no is None:
            return None
        try:
            return self.cell(row_no, col)
        except KeyError:
            return None

    def row_width_issues(self) -> list[dict]:
        """找出列数少于表头的行 —— 这类行会让后半列的数据静默消失。"""
        expected = len(self.headers)
        out: list[dict] = []
        for i, row in enumerate(self.rows, start=1):
            if len(row) == expected:
                continue
            out.append({
                "row": i,
                "line": self.row_line(i),
                "expected_columns": expected,
                "actual_columns": len(row),
                "first_cell": (row[0].strip() if row else ""),
            })
        return out

    def to_dict(self) -> dict:
        return {"file": self.source_name, "sheet": self.sheet,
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
    """读 JSON 表：支持 [{...}, ...] 或 {"columns": [...], "rows": [[...]]}。

    行号语义如实标成 `record`：一个 JSON 文件可能整个压在一行里，
    这时没有"第 3 行"可言，只能说"第 2 条记录"。不标的话，
    报告里的行号会看起来像物理行号，而对照原文永远找不到。
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        for key in ("columns", "headers"):
            if key in data:
                cols = data[key]
                body = data.get("rows") or data.get("data") or []
                if cols and body and not isinstance(body[0], dict):
                    return Table(path, [str(c) for c in cols],
                                 [[("" if c is None else str(c)) for c in r] for r in body],
                                 header_row=0, line_semantics="record")
        for key in ("rows", "data", "records"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list) or not data:
        raise ValueError(f"{path.name} 不是可识别的表格 JSON")
    if isinstance(data[0], dict):
        header = list(data[0].keys())
        body = [[("" if r.get(h) is None else str(r.get(h))) for h in header] for r in data]
        return Table(path, header, body, header_row=0, line_semantics="record")
    return Table(path, [f"col{i + 1}" for i in range(len(data[0]))],
                 [[str(c) for c in r] for r in data],
                 header_row=0, line_semantics="record")


def _read_xlsx(path: Path, sheet: str | int | None = None) -> Table:
    """读 xlsx：先用标准库 readers 直接解 zip，失败才退到 openpyxl。

    评测镜像不保证装了 openpyxl，所以标准库这条路是主路，openpyxl 只是兜底。
    两条路都保留工作表真实行号，图元仍可回溯。
    """
    import readers
    name, header, rows = readers.load_xlsx(path, sheet)
    if header and rows:
        return Table(path, [str(h) for h in header],
                     [[("" if c is None else str(c)) for c in r] for _, r in rows],
                     sheet=name or None, header_row=1,
                     line_map=[rno for rno, _ in rows])
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError(
            f"{path.name} 用标准库读取器读不出表（可能不是标准 xlsx，或首表为空）；"
            "环境里也没有 openpyxl。不猜内容。")
    wb = load_workbook(path, data_only=True, read_only=True)
    ws = wb.worksheets[0]
    grid = [[("" if c is None else str(c)) for c in row]
            for row in ws.iter_rows(values_only=True)]
    if len(grid) < 2:
        raise ValueError(f"{path.name} 的工作表 {ws.title!r} 里没有数据行")
    return Table(path, [str(h) for h in grid[0]], grid[1:],
                 sheet=ws.title, header_row=1,
                 line_map=list(range(2, len(grid) + 1)))


def _read_pdf(path: Path) -> Table:
    """读 pdf 里的一张表。抽不出稳定表格就抛 ValueError，绝不返回空表。"""
    import readers
    _, header, rows = readers.load_pdf(path)
    if not header or not rows:
        raise ValueError(
            f"{path.name} 里没抽出可用的表格：可能是扫描件，或字体缺少 ToUnicode 映射。"
            "请改用 csv/xlsx，或手工把表贴成 Markdown 表格。")
    return Table(path, [str(h) for h in header],
                 [[("" if c is None else str(c)) for c in r] for _, r in rows],
                 header_row=1, line_map=[ln for ln, _ in rows])


def read_table(path: Path, sheet: str | int | None = None) -> Table:
    """读一张表。读不了就抛，不返回空表。"""
    suffix = path.suffix.lower()
    if suffix in (".md", ".markdown", ".txt"):
        return _read_md_table(path)
    if suffix == ".json":
        return _read_json_table(path)
    if suffix in (".xlsx", ".xlsm"):
        return _read_xlsx(path, sheet)
    if suffix == ".pdf":
        return _read_pdf(path)

    delim = _sniff_delim(path)
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        grid = [row for row in csv.reader(f, delimiter=delim)]
    if not grid:
        raise ValueError(f"{path.name} 是空表")
    return Table(path, [h.strip() for h in grid[0]], grid[1:], header_row=1)


#: 认表的优先顺序：同目录多个表时，先找和 case.json 里 data_file 同名的，
#: 否则按扩展名取第一个。
TABLE_SUFFIX = (".csv", ".tsv", ".xlsx", ".xlsm", ".pdf", ".json", ".md", ".markdown")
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
    """读案例目录里的数据表；prefer 给文件名时优先用它。

    两处要小心：
      · 案例点名了 `data_file` 就该用它；点名的文件不存在时**直接失败**，
        不能悄悄换一张无关的表顶上 —— 那样产出的图与案例根本不是一回事；
      · 源表可能在子目录里，source 记相对路径，否则回源审计按文件名拼不出位置。
    """
    tables = find_tables(root)
    if not tables:
        raise FileNotFoundError(f"{root} 下没有数据表（{'/'.join(TABLE_SUFFIX)}）")
    if prefer:
        want = Path(prefer).name.lower()
        hit = [t for t in tables if t.name.lower() == want]
        if not hit:
            found = "、".join(t.name for t in tables[:8]) or "无"
            raise FileNotFoundError(
                f"case.json 指定的 data_file={prefer!r} 不存在；"
                f"目录里有：{found}。不会改用别的表顶替。")
        tables = hit

    last: Exception | None = None
    for t in tables:
        try:
            table = read_table(t)
        except (ValueError, RuntimeError, OSError) as e:
            last = e
            continue
        try:
            table.source_name = t.relative_to(root).as_posix()
        except ValueError:                       # 不在 root 下（显式传了绝对路径）
            table.source_name = t.name
        return table
    raise ValueError(str(last) if last else f"{root} 下的数据表都读不出来")


def preview(table: Table, n: int = 5) -> str:
    head = " | ".join(table.headers)
    body = "\n".join(" | ".join(r[:len(table.headers)]) for r in table.rows[:n])
    return f"{head}\n{body}"


if __name__ == "__main__":                            # pragma: no cover
    import sys
    t = read_table(Path(sys.argv[1]))
    print(json.dumps(t.to_dict(), ensure_ascii=False))
    print(preview(t))
