#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_audit.py — 回源审计、数值解析、纯标准库读取器的回归。

这一层守的是「图上的数确实是源表里的数」这条底线。它最容易出假阳性：
写错一个解析规则、算错一个行号，图照样出得来、看着也正常，
所以每条规则都配一个反例（必须被拦下）和一个正例（不能误报）。

分四组：
  G. values   —— 六种真实数值写法各归各位；
  H. audit    —— 篡改源值必被抓、缺失不冒充不一致；
  I. readers  —— 手搓 xlsx 与 pdf 文本，验证行号与选表策略；
  J. lint     —— 证据清单变成检查码，分级正确。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "scripts"))

import audit           # noqa: E402
import dataio          # noqa: E402
import lint_fig        # noqa: E402
import mapping         # noqa: E402
import readers         # noqa: E402
import run_case        # noqa: E402
import values          # noqa: E402

FIX = HERE / "fixtures"
OK = FIX / "ok"
TRAP = FIX / "trap"


def _table(text: str, name: str = "t.csv", root: Path | None = None):
    d = root or Path(tempfile.mkdtemp(prefix="audit-"))
    p = d / name
    p.write_text(text, encoding="utf-8")
    return dataio.read_table(p)


class GValues(unittest.TestCase):
    """一个单元格里的数到底是什么 —— 六种写法不能混。"""

    def test_percent_and_thousands(self):
        self.assertEqual(values.parse_num("45.2%"), 45.2)
        self.assertEqual(values.parse_num("1,234.5"), 1234.5)

    def test_pm_extracts_principal_and_error(self):
        self.assertEqual(values.parse_num("12.4±0.8"), 12.4)
        self.assertEqual(values.embedded_uncertainty("12.4±0.8"), 0.8)
        self.assertEqual(values.embedded_uncertainty("12.4 (0.8)"), 0.8)
        self.assertIsNone(values.embedded_uncertainty("12.4"))

    def test_censored_is_boundary_not_missing(self):
        """`<0.01` 要能解析出 0.01（边界），但性质必须是 censored。"""
        self.assertEqual(values.parse_num("<0.01"), 0.01)
        self.assertEqual(values.value_kind("<0.01"), "censored")
        self.assertEqual(values.value_kind(">100"), "censored")

    def test_range_takes_lower_bound(self):
        self.assertEqual(values.parse_num("12–15"), 12.0)
        self.assertEqual(values.value_kind("12–15"), "range")

    def test_missing_never_becomes_zero(self):
        for text in ("", "ND", "n.a.", "NaN", "缺失", "-", None):
            self.assertIsNone(values.parse_num(text), f"{text!r} 必须判为缺失")
            self.assertEqual(values.value_kind(text), "missing")

    def test_fullwidth_minus(self):
        self.assertEqual(values.parse_num("−3.2"), -3.2)

    def test_fmt_keeps_precision(self):
        """%g 只给 6 位有效数字会把 1234567.8 写成 1.23457e+06 —— 就对不上了。"""
        self.assertEqual(values.fmt(1234567.8), "1234567.8")
        self.assertEqual(values.fmt(0.0000123), "1.23e-05")
        self.assertEqual(values.fmt(0.63), "0.63")
        self.assertEqual(values.fmt(3.0), "3")


class HAudit(unittest.TestCase):
    """图元 → 源文件单元格的往返必须闭合。"""

    def _plan_marks(self, table, case):
        plan = mapping.build_plan(case, table)
        return plan, mapping.build_marks(plan, table)

    def test_clean_case_all_hit(self):
        t = dataio.load(OK)
        case = json.loads((OK / "case.json").read_text(encoding="utf-8"))
        _, marks = self._plan_marks(t, case)
        res = audit.trace(marks, OK)
        self.assertTrue(res["pass"], res["mismatches"])
        self.assertEqual(res["n_hit"], 3)
        self.assertEqual(res["n_mismatch"], 0)
        self.assertIn("3/3", res["measured"])

    def test_tampered_value_is_caught(self):
        """把图元的值改掉（模拟"图面和源数据不一致"），必须被抓出来。"""
        t = dataio.load(OK)
        case = json.loads((OK / "case.json").read_text(encoding="utf-8"))
        _, marks = self._plan_marks(t, case)
        marks[0]["value"] = "0.99"
        marks[0]["value_num"] = 0.99
        res = audit.trace(marks, OK)
        self.assertFalse(res["pass"])
        self.assertEqual(res["n_mismatch"], 1)
        self.assertIn("0.63", json.dumps(res["mismatches"], ensure_ascii=False))

    def test_wrong_line_is_caught(self):
        """行号错位（最容易犯的错）也要能被抓出来。"""
        t = dataio.load(OK)
        case = json.loads((OK / "case.json").read_text(encoding="utf-8"))
        _, marks = self._plan_marks(t, case)
        marks[0]["source"] = dict(marks[0]["source"], row_index=99)
        res = audit.trace(marks, OK)
        self.assertFalse(res["pass"])
        self.assertTrue(res["mismatch:"] if False else res["mismatches"])

    def test_missing_point_not_reported_as_mismatch(self):
        """ND 是"没有值"，不是"值不对"。两者混起来会淹没真问题。"""
        t = dataio.load(TRAP)
        case = json.loads((TRAP / "case.json").read_text(encoding="utf-8"))
        _, marks = self._plan_marks(t, case)
        res = audit.trace(marks, TRAP)
        self.assertEqual(res["n_mismatch"], 0, res["mismatches"])
        self.assertEqual(res["n_missing_skipped"], 1)
        self.assertEqual(res["n_hit"], 3)
        self.assertIn("missing_values", res["measured"])

    def test_embedded_error_recorded(self):
        """12.4±0.8 写在主值格里：主值照画，但误差要留下证据。"""
        t = _table("group,score\nA,12.4±0.8\nB,9.1±0.3\n")
        case = {"figure": {"x": "group", "y": "score", "xlabel": "组", "ylabel": "分"}}
        plan = mapping.build_plan(case, t)
        ev = audit.evidence(plan, t)
        self.assertEqual(ev["counts"]["embedded_uncertainty_values"], 2)
        self.assertEqual(ev["n_plotted"], 2, "主值仍应绘制，不能被当成缺失")

    def test_evidence_lists_carry_locators(self):
        t = _table("group,score,score_std\nA,0.63,0.02\nB,<0.01,\nC,12–15,0.5\nD,ND,0.1\n")
        case = {"figure": {"x": "group", "y": "score", "yerr": "score_std",
                           "xlabel": "组", "ylabel": "分"}}
        plan = mapping.build_plan(case, t)
        ev = audit.evidence(plan, t)
        self.assertEqual(ev["counts"]["censored_values"], 1)
        self.assertEqual(ev["counts"]["range_values"], 1)
        self.assertEqual(ev["counts"]["missing_values"], 1)
        self.assertEqual(ev["counts"]["missing_error_values"], 1)
        self.assertEqual(ev["n_expected"], 4)
        self.assertEqual(ev["n_plotted"], 3)
        self.assertFalse(ev["complete"])
        for key in ("missing_values", "censored_values", "range_values"):
            self.assertRegex(ev[key][0]["source"], r"^t\.csv!\d+!\w+$")

    def test_clean_evidence_complete(self):
        t = dataio.load(OK)
        case = json.loads((OK / "case.json").read_text(encoding="utf-8"))
        plan = mapping.build_plan(case, t)
        ev = audit.evidence(plan, t)
        self.assertTrue(ev["complete"])
        self.assertFalse(ev["has_any_gap"])
        self.assertEqual(ev["n_expected"], ev["n_plotted"])

    def test_short_row_is_structural_issue(self):
        """列数不足的残行必须单独报出来，它的后半列数据是静默消失的。"""
        t = _table("cat,v1,v2\nA,1,2\nB,3\nC,4,5\n")
        self.assertEqual(len(t.row_width_issues()), 1)
        self.assertEqual(t.row_width_issues()[0]["line"], 3)


class IReaders(unittest.TestCase):
    """手搓一个最小 xlsx，验证纯标准库路径与真实行号。"""

    WORKBOOK = (
        '<?xml version="1.0"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="结果表" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    RELS = (
        '<?xml version="1.0"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
    )
    SHEET = (
        '<?xml version="1.0"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>0.63</v></c></row>'
        '<row r="3"><c r="A3" t="inlineStr"><is><t>B1</t></is></c>'
        '<c r="B3"><v>0.77</v></c></row>'
        '<row r="5"><c r="A5" t="s"><v>3</v></c><c r="B5"><v>0.81</v></c></row>'
        '</sheetData></worksheet>'
    )
    SHARED = (
        '<?xml version="1.0"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<si><t>method</t></si><si><t>f1</t></si><si><t>B0</t></si>'
        '<si><t>SNAP</t></si></sst>'
    )

    def _make(self, root: Path) -> Path:
        p = root / "results.xlsx"
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("xl/workbook.xml", self.WORKBOOK)
            zf.writestr("xl/_rels/workbook.xml.rels", self.RELS)
            zf.writestr("xl/worksheets/sheet1.xml", self.SHEET)
            zf.writestr("xl/sharedStrings.xml", self.SHARED)
        return p

    def test_xlsx_without_openpyxl(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._make(Path(d))
            sheet, header, rows = readers.load_xlsx(p)
        self.assertEqual(sheet, "结果表")
        self.assertEqual(header, ["method", "f1"])
        self.assertEqual([r[0] for r in rows], [2, 3, 5], "工作表行号要保留，第 4 行是空的")
        self.assertEqual(rows[1][1], ["B1", "0.77"], "inlineStr 要能读")

    def test_xlsx_table_keeps_line_numbers(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._make(Path(d))
            t = dataio.read_table(p)
            self.assertEqual(len(t), 3)
            self.assertEqual(t.cell(1, "f1")["row_index"], 2)
            # 第 3 条数据在物理第 5 行（第 4 行是空行）—— 行号不能靠数数
            self.assertEqual(t.cell(3, "f1")["row_index"], 5)
            self.assertEqual(t.sheet, "结果表")

    def test_cell_at_line_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = self._make(Path(d))
            t = dataio.read_table(p)
            self.assertEqual(t.cell_at_line(5, "f1")["value"], "0.81")
            self.assertIsNone(t.cell_at_line(4, "f1"), "空行不该被凑出一格")
            self.assertIsNone(t.cell_at_line(99, "f1"))

    def test_missing_openpyxl_does_not_break_csv(self):
        """没有 openpyxl 也不影响 csv —— 这条是「不硬依赖第三方」的底线。"""
        t = dataio.load(OK)
        self.assertEqual(len(t), 3)

    def test_pdf_table_prefers_numeric_block(self):
        lines = [
            "This is a paragraph of ordinary prose that has no numbers in it at all.",
            "Table 1: Results on three datasets",
            "Method  F1  Pref",
            "B0  0.63  58.4",
            "B1  0.77  64.0",
            "SNAP  0.81  71.5",
        ]
        header, rows = readers.pdf_table(lines)
        self.assertEqual(header, ["Method", "F1", "Pref"])
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0][1], ["B0", "0.63", "58.4"])

    def test_pdf_table_refuses_prose(self):
        """正文不能被当成表 —— 宁可说读不出，也不要输出一张假表。"""
        lines = ["the quick brown fox jumps over the lazy dog again and again",
                 "a second line of prose with no tabular structure whatsoever",
                 "a third line that also has nothing that looks like a column"]
        self.assertEqual(readers.pdf_table(lines), ([], []))

    def test_pdf_table_keeps_line_numbers(self):
        lines = ["x", "Method  F1", "B0  0.63", "B1  0.77", "SNAP  0.81"]
        _, rows = readers.pdf_table(lines)
        self.assertEqual([ln for ln, _ in rows], [3, 4, 5])


class JLint(unittest.TestCase):
    """证据清单 → 检查码，分级要对：错数值是 F，信息不全是 W。"""

    def codes(self, issues):
        return {(i["code"], i["level"]) for i in issues}

    def test_trace_mismatch_is_fatal(self):
        tr = {"n_mismatch": 1, "n_checked": 3, "n_marks": 3,
              "mismatches": [{"mark_id": "m1", "locator": "t.csv!2!f1",
                              "reason": "源值 0.6 ≠ 图上 0.9"}]}
        got = self.codes(lint_fig.lint_trace(tr, None))
        self.assertIn(("TRACE_MISMATCH", "F"), got)

    def test_missing_value_is_warning_not_fatal(self):
        ev = {"n_expected": 4, "n_plotted": 3, "missing_values": [
            {"series": "s", "category": "B", "source": "t.csv!3!s", "text": "ND"}],
            "censored_values": [], "range_values": [],
            "missing_error_values": [], "embedded_uncertainty_values": [],
            "structure_issues": []}
        issues = lint_fig.lint_trace({"n_mismatch": 0, "n_checked": 3, "n_marks": 4}, ev)
        self.assertIn(("VALUE_MISSING", "W"), self.codes(issues))
        self.assertEqual(lint_fig.summarize(issues)["n_fatal"], 0)

    def test_short_row_is_fatal(self):
        ev = {"n_expected": 3, "n_plotted": 3,
              "missing_values": [], "censored_values": [], "range_values": [],
              "missing_error_values": [], "embedded_uncertainty_values": [],
              "structure_issues": [{"row": 2, "line": 3, "expected_columns": 3,
                                    "actual_columns": 2}]}
        issues = lint_fig.lint_trace({"n_mismatch": 0, "n_checked": 3, "n_marks": 3}, ev)
        self.assertIn(("ROW_WIDTH", "F"), self.codes(issues))

    def test_no_evidence_is_flagged(self):
        got = self.codes(lint_fig.lint_trace({"n_mismatch": 0, "n_checked": 0}, None))
        self.assertIn(("TRACE_UNAVAILABLE", "W"), got)

    def test_every_issue_has_code_level_msg_fix(self):
        """任何一条 issue 都必须四段齐全，否则前端/报告没法直接给人改。"""
        ev = {"n_expected": 4, "n_plotted": 2,
              "missing_values": [{"source": "t.csv!2!s", "category": "A", "text": "ND"}],
              "censored_values": [{"source": "t.csv!3!s", "category": "B", "text": "<0.01"}],
              "range_values": [{"source": "t.csv!4!s", "category": "C", "text": "12–15"}],
              "embedded_uncertainty_values": [{"source": "t.csv!5!s", "category": "D",
                                               "text": "1±0.2"}],
              "missing_error_values": [{"source": "t.csv!5!e", "category": "D", "text": ""}],
              "structure_issues": [{"row": 2, "line": 3, "expected_columns": 3,
                                    "actual_columns": 2}]}
        for i in lint_fig.lint_trace({"n_mismatch": 0, "n_checked": 2, "n_marks": 4}, ev):
            for k in ("code", "level", "msg", "fix"):
                self.assertTrue(i.get(k), f"{i.get('code')} 缺 {k}")


class G2TrickyNumbers(unittest.TestCase):
    """真实表里会遇到的刁钻写法。判错任何一个，图上的数就差一个量级。"""

    def test_european_decimal_comma(self):
        self.assertEqual(values.parse_num("0,63"), 0.63)
        self.assertEqual(values.parse_num("-3,2"), -3.2)

    def test_thousands_beats_decimal_comma(self):
        self.assertEqual(values.parse_num("1,234.5"), 1234.5)
        self.assertEqual(values.parse_num("1,234,567.8"), 1234567.8)

    def test_space_thousands(self):
        self.assertEqual(values.parse_num("1 234"), 1234.0)

    def test_scientific_notation(self):
        self.assertEqual(values.parse_num("1.2e3"), 1200.0)
        self.assertEqual(values.parse_num("1.5×10^3"), 1500.0)
        self.assertAlmostEqual(values.parse_num("1.5×10⁻³"), 0.0015)

    def test_accounting_parentheses_is_negative(self):
        """`(1.2)` 是会计记法的负数；但 `12.4 (0.8)` 是"值(误差)"，不能混。"""
        self.assertEqual(values.parse_num("(1.2)"), -1.2)
        self.assertEqual(values.parse_num("12.4 (0.8)"), 12.4)

    def test_censored_without_bound_is_not_a_number(self):
        """`<DL`（低于检出限但没给边界）取不到数，不能编一个 0.001 出来。"""
        self.assertIsNone(values.parse_num("<DL"))

    def test_error_notation_percent(self):
        self.assertEqual(values.parse_num("1.2 ± 0.3 %"), 1.2)
        self.assertAlmostEqual(values.embedded_uncertainty("1.2 ± 0.3 %"), 0.3)


class L2RobustConfig(unittest.TestCase):
    """配置写错时该降级就降级，该失败就失败，但绝不能崩。"""

    def _run(self, case, csv, **kw):
        d = Path(tempfile.mkdtemp(prefix="robust-"))
        (d / "data.csv").write_text(csv, encoding="utf-8")
        (d / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
        out = d / "out"
        return run_case.run(d, out), out

    def test_multi_y_list_becomes_series(self):
        """`y: ["v1","v2"]` 是常见写法，不能因为不是字符串就整张图失败。"""
        res, _ = self._run(
            {"figure": {"kind": "grouped_bar", "x": "cat", "y": ["v1", "v2"],
                        "xlabel": "组", "ylabel": "值"}},
            "cat,v1,v2\nA,1,4\nB,2,5\n")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(len(res["marks"]), 4)
        self.assertEqual({m["series"] for m in res["marks"]}, {"v1", "v2"})

    def test_bad_yerr_column_degrades_not_fails(self):
        """误差列写错名只该丢掉误差线，不该把整张图判死。"""
        res, _ = self._run(
            {"figure": {"x": "cat", "y": "v", "yerr": "不存在的列",
                        "xlabel": "组", "ylabel": "值"}},
            "cat,v\nA,1\nB,2\n")
        self.assertNotEqual(res["status"], "failed")
        self.assertIsNone(res["figure"]["plan"]["yerr"])
        self.assertTrue(all(m["error"] is None for m in res["marks"]))

    def test_bad_x_column_fails_with_column_list(self):
        res, _ = self._run(
            {"figure": {"x": "不存在", "y": "v", "xlabel": "x", "ylabel": "y"}},
            "cat,v\nA,1\n")
        self.assertEqual(res["status"], "failed")
        self.assertIn("可选列", res["error"])

    def test_pie_with_negative_does_not_crash(self):
        """饼图负值会让 matplotlib 抛 ValueError；必须落成 result.json 而不是打出栈。"""
        res, out = self._run(
            {"case_id": "pie-neg", "figure": {"kind": "pie", "x": "cat", "y": "v",
                                              "xlabel": "组", "ylabel": "值"}},
            "cat,v\nA,1\nB,-2\n")
        self.assertEqual(res["status"], "failed")
        self.assertIn("负值", res["error"])
        self.assertTrue((out / "result.json").exists(), "失败也要有 result.json")
        self.assertIn("evidence", res, "失败时证据仍要保留，供复核")

    def test_empty_numeric_marks_fails_gracefully(self):
        res, out = self._run(
            {"figure": {"x": "cat", "y": "note", "xlabel": "组", "ylabel": "值"}},
            "cat,note\nA,甲\nB,乙\n")
        self.assertEqual(res["status"], "failed")
        self.assertTrue((out / "result.json").exists())


class MReviewFixes(unittest.TestCase):
    """逐条锁住验收轮揪出的缺陷：每条都是一个"曾经会悄悄出错"的场景。"""

    def _run(self, case, files: dict, tree: str = ""):
        d = Path(tempfile.mkdtemp(prefix="rev-"))
        root = d / tree if tree else d
        root.mkdir(parents=True, exist_ok=True)
        for name, body in files.items():
            p = root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")
        (root / "case.json").write_text(json.dumps(case, ensure_ascii=False),
                                        encoding="utf-8")
        out = d / "out"
        return run_case.run(root, out), out

    # --- 指名的数据文件不存在时不许换一张表顶替 -------------------------
    def test_missing_data_file_does_not_fall_back(self):
        res, out = self._run(
            {"case_id": "f2", "data_file": "missing.csv",
             "figure": {"x": "cat", "y": "v", "xlabel": "x", "ylabel": "y"}},
            {"a.csv": "cat,v\nA,1\nB,2\n", "b.csv": "cat,v\nA,9\nB,9\n"})
        self.assertEqual(res["status"], "failed")
        self.assertIn("不存在", res["error"])
        self.assertNotIn("marks", res.get("figure") or {})

    # --- 行号错位到数值相同的另一行，必须被抓 ---------------------------
    def test_row_misalignment_with_equal_values_is_caught(self):
        t = _table("group,score\nA,1\nB,1\n")
        case = {"figure": {"x": "group", "y": "score", "xlabel": "组", "ylabel": "分"}}
        plan = mapping.build_plan(case, t)
        marks = mapping.build_marks(plan, t)
        # B 的图元被错指到 A 那一行：数值相同，只有类目不同
        marks[1]["source"] = dict(marks[1]["source"],
                                  row_index=marks[0]["source"]["row_index"])
        res = audit.trace(marks, t.path.parent)
        self.assertFalse(res["pass"], "数值相同但行错位，必须算不通过")
        self.assertIn("行号错位", json.dumps(res["mismatches"], ensure_ascii=False))

    # --- 源格有数值却留空 = 漏画，不能当成"缺失"放过 ---------------------
    def test_blank_mark_with_numeric_source_is_caught(self):
        t = _table("group,score\nA,2\nB,3\n")
        case = {"figure": {"x": "group", "y": "score", "xlabel": "组", "ylabel": "分"}}
        plan = mapping.build_plan(case, t)
        marks = mapping.build_marks(plan, t)
        marks[0]["numeric"] = False        # 假装这格没数
        res = audit.trace(marks, t.path.parent)
        self.assertFalse(res["pass"])
        self.assertIn("漏画", json.dumps(res["mismatches"], ensure_ascii=False))

    # --- 整列全缺失的数据列也要计入应绘点 -------------------------------
    def test_heatmap_counts_all_missing_column(self):
        t = _table("row,a,b\nr1,1,ND\nr2,2,ND\n")
        plan = {"kind": "heatmap", "x": "row", "y": "a", "ys": ["a"],
                "xlabel": "行", "ylabel": "列"}
        ev = audit.evidence(plan, t)
        self.assertEqual(ev["n_expected"], 4, "整列 ND 也是应绘点")
        self.assertEqual(ev["n_plotted"], 2)
        self.assertTrue(ev["has_any_gap"])

    # --- 失败结果也要带齐 output_contract 字段 ---------------------------
    def test_failed_result_fills_contract(self):
        res, out = self._run(
            {"case_id": "f7", "output_contract": ["figure", "value_trace", "evidence"],
             "data_file": "nope.csv"},
            {"a.csv": "cat,v\nA,1\n"})
        self.assertEqual(res["status"], "failed")
        for key in ("figure", "value_trace", "evidence"):
            self.assertIn(key, res, f"失败时也必须有 {key}")
            self.assertIsNone(res[key])
        self.assertTrue((out / "result.json").exists())

    # --- 源表在子目录时回源仍要命中 -------------------------------------
    def test_nested_table_still_traces(self):
        res, _ = self._run(
            {"case_id": "i2", "figure": {"x": "cat", "y": "v",
                                         "xlabel": "x", "ylabel": "y"}},
            {"data/t.csv": "cat,v\nA,1\nB,2\n"})
        self.assertEqual(res["sources"][0]["file"], "data/t.csv")
        self.assertTrue(res["value_trace"]["pass"], res["value_trace"]["mismatches"])

    # --- 指定不存在的工作表要报错，不能静默读第一张 ---------------------
    def test_explicit_missing_sheet_raises(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.xlsx"
            with zipfile.ZipFile(p, "w") as zf:
                zf.writestr("xl/workbook.xml", IReaders.WORKBOOK)
                zf.writestr("xl/_rels/workbook.xml.rels", IReaders.RELS)
                zf.writestr("xl/worksheets/sheet1.xml", IReaders.SHEET)
                zf.writestr("xl/sharedStrings.xml", IReaders.SHARED)
            with self.assertRaises(ValueError) as ctx:
                readers.load_xlsx(p, "DoesNotExist")
            self.assertIn("没有名为", str(ctx.exception))

    # --- 拼错的图型名不能静默画成柱状图 ---------------------------------
    def test_unknown_kind_is_rejected(self):
        res, _ = self._run(
            {"figure": {"kind": "area", "x": "cat", "y": "v",
                        "xlabel": "x", "ylabel": "y"}},
            {"t.csv": "cat,v\nA,1\nB,2\n"})
        self.assertEqual(res["status"], "failed")
        self.assertIn("不支持的图型", res["error"])
        self.assertIn("barh", res["error"])

    # --- task.md 写明的图型要能读进来 -----------------------------------
    def test_task_md_kind_hint(self):
        res, _ = self._run(
            {"case_id": "i9", "figure": {"x": "cat", "y": "v"}},
            {"t.csv": "cat,v\nA,1\nB,2\n",
             "task.md": "# 任务\n\n请根据数据表绘制一张折线图，说明趋势。\n"})
        self.assertEqual(res["figure"]["kind"], "line")
        self.assertTrue(any("task.md" in u for u in res["uncertainty"]))

    def test_case_kind_wins_over_task_md(self):
        res, _ = self._run(
            {"case_id": "i9b", "figure": {"kind": "scatter", "x": "cat", "y": "v"}},
            {"t.csv": "cat,v\nA,1\nB,2\n", "task.md": "请画折线图。"})
        self.assertEqual(res["figure"]["kind"], "scatter")

    # --- 报告状态必须与 result.json 一致 --------------------------------
    def test_report_status_matches_result(self):
        res, out = self._run(
            {"figure": {"x": "cat", "y": "v", "xlabel": "组", "ylabel": "值",
                        "caption": "误差线 ±1 SD，n=2。"}},
            {"t.csv": "cat,v\nA,1\nB,2\n"})
        report = (out / "figure_report.md").read_text(encoding="utf-8")
        self.assertIn(f"状态：`{res['status']}`", report,
                      "报告里的状态与 result.json 不一致")

    # --- artifacts 只能列真实存在的文件 ---------------------------------
    def test_artifacts_exist_on_disk(self):
        res, out = self._run(
            {"case_id": "art", "figure": {"x": "cat", "y": "v",
                                          "xlabel": "组", "ylabel": "值"}},
            {"t.csv": "cat,v\nA,1\nB,2\n"})
        self.assertTrue(res["artifacts"])
        for name in res["artifacts"]:
            self.assertTrue((out / name).exists(), f"artifacts 里列了不存在的 {name}")
        # 图文件必须与实际导出结果一致，不能写死 png/svg/pdf
        made = set((res["figure"]["export"].get("files") or {}).values())
        self.assertTrue(made.issubset(set(res["artifacts"])))


class KEndToEnd(unittest.TestCase):
    """整条链路：带缺失与断限的源表 → result.json 三块证据自洽。"""

    def test_result_carries_trace_and_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "in"
            root.mkdir()
            (root / "data.csv").write_text(
                "group,score,score_std\nA,0.63,0.02\nB,n/a,\nC,<0.01,0.1\nD,12–15,0.3\n",
                encoding="utf-8")
            (root / "case.json").write_text(json.dumps(
                {"case_id": "evidence-1",
                 "figure": {"x": "group", "y": "score", "yerr": "score_std",
                            "xlabel": "组别", "ylabel": "得分", "unit": "a.u."}},
                ensure_ascii=False), encoding="utf-8")
            out = Path(d) / "out"
            res = run_case.run(root, out)
            self.assertTrue((out / "figure_report.md").exists())
            self.assertTrue((out / "result.json").exists())
            report = (out / "figure_report.md").read_text(encoding="utf-8")

        self.assertEqual(res["status"], "partial", "有缺失/断限就不是完全干净")
        self.assertEqual(res["case_id"], "evidence-1")
        self.assertEqual(res["value_trace"]["n_mismatch"], 0, "缺失不该被算成对不上")
        self.assertEqual(res["evidence"]["counts"]["missing_values"], 1)
        self.assertEqual(res["evidence"]["counts"]["censored_values"], 1)
        self.assertEqual(res["evidence"]["counts"]["range_values"], 1)
        self.assertEqual(res["evidence"]["counts"]["missing_error_values"], 1)
        self.assertFalse(res["verdict"]["clean"])
        codes = set(res["validation"]["codes"])
        for want in ("VALUE_MISSING", "VALUE_CENSORED", "VALUE_RANGE", "ERR_CELL_MISSING"):
            self.assertIn(want, codes)
        self.assertIn("数据完整性与缺失证据", report)
        self.assertIn("回源核对", report)

    def test_ok_case_still_clean(self):
        """加了审计之后，原本干净的案例不能变成 partial。"""
        with tempfile.TemporaryDirectory() as d:
            res = run_case.run(OK, Path(d))
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["value_trace"]["pass"])
        self.assertTrue(res["evidence"]["complete"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
