#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tests/test_datafig.py — 数据图表 Skill 的回归测试。

分三层：
  A. 数据层：读表、空值不补 0、行列坐标精确；
  B. 映射层：每个图元能回指源单元格，源单元格能反查图元；
  C. 校验层：伪造/缺失数据必须被 lint 拦下，且不能误报（热图、饼图）。

含两组夹具：ok（规范）与 trap（故意埋错）。trap 的每一条都要能被点名报出，
否则这套校验就是摆设。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                    # data-fig/
sys.path.insert(0, str(ROOT / "scripts"))

import dataio          # noqa: E402
import lint_fig        # noqa: E402
import mapping         # noqa: E402
import run_case        # noqa: E402
import spec            # noqa: E402

FIX = HERE / "fixtures"
OK = FIX / "ok"
TRAP = FIX / "trap"


def _tmpdir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="datafig-"))
    return d


def _case(dirpath: Path, case: dict, rows: str, name: str = "t.csv") -> Path:
    (dirpath / name).write_text(rows, encoding="utf-8")
    (dirpath / "case.json").write_text(json.dumps(case, ensure_ascii=False),
                                       encoding="utf-8")
    return dirpath


class ADataLayer(unittest.TestCase):
    def test_ok_table_shape(self):
        t = dataio.load(OK)
        self.assertEqual(t.path.name, "metrics.csv")
        self.assertEqual(len(t), 3)
        self.assertEqual(t.headers, ["method", "f1", "f1_std", "pref", "pref_std"])

    def test_nan_not_zero(self):
        """空值必须是 None，绝不能被读成 0 —— 这是「不伪造数据」的底线。"""
        t = dataio.load(TRAP)
        vals = dict((r, v) for r, v, _ in t.numeric_column("score"))
        self.assertIsNone(vals[3], "数据行 3（B 行 n/a）应保持 None")

    def test_cell_carries_coordinates(self):
        t = dataio.load(OK)
        c = t.cell(2, "f1")
        self.assertEqual(c["row_index"], 3, "数据行 2 在文件里是第 3 行（表头占 1 行）")
        self.assertEqual(c["col_header"], "f1")
        self.assertIn("file", c)


class BMappingLayer(unittest.TestCase):
    def test_every_mark_points_to_a_cell(self):
        t = dataio.load(OK)
        case = json.loads((OK / "case.json").read_text(encoding="utf-8"))
        plan = mapping.build_plan(case, t)
        marks = mapping.build_marks(plan, t)
        self.assertEqual(len(marks), 3)
        for m in marks:
            s = m["source"]
            self.assertTrue(s["file"] and s["row_index"] and s["col_header"])

    def test_reverse_lookup(self):
        """给源表某格，要能报出它在图上是哪个图元。"""
        t = dataio.load(OK)
        case = json.loads((OK / "case.json").read_text(encoding="utf-8"))
        plan = mapping.build_plan(case, t)
        marks = mapping.build_marks(plan, t)
        idx = mapping.build_index(marks)
        hit = mapping.from_cell(idx, "metrics.csv", 2, "f1")
        self.assertEqual(hit, ["m1"])
        # 换成列序号也能查
        self.assertEqual(mapping.from_cell(idx, "metrics.csv", 2, 2), ["m1"])
        # 不存在的格返回空，不报错
        self.assertEqual(mapping.from_cell(idx, "metrics.csv", 99, "f1"), [])

    def test_error_column_detected_by_name(self):
        t = dataio.load(TRAP)
        case = json.loads((TRAP / "case.json").read_text(encoding="utf-8"))
        plan = mapping.build_plan(case, t)
        self.assertEqual(plan["yerr"], "score_std")
        marks = mapping.build_marks(plan, t)
        self.assertTrue(all("error_source" in m for m in marks))


class CLintLayer(unittest.TestCase):
    def _lint(self, plan, marks, caption="", font_ok=True, palette=None):
        style = dict(spec.PRESETS["journal-single"])
        if palette:
            style["palette"] = palette
        return lint_fig.lint(plan, marks, None, style, caption=caption, font_ok=font_ok)

    def codes(self, issues):
        return {i["code"] for i in issues}

    def test_missing_axis_label_flagged(self):
        plan = {"kind": "bar", "xlabel": "", "ylabel": ""}
        marks = [{"x_label": "a", "value": "1", "numeric": True}]
        self.assertIn("AXIS_LABEL_MISSING", self.codes(self._lint(plan, marks)))

    def test_barh_checks_swapped_axes(self):
        """横向柱状图数值在横轴：xlabel 有、ylabel 空时也要报缺标签。"""
        plan = {"kind": "barh", "xlabel": "值", "ylabel": ""}
        marks = [{"x_label": "a", "value": "1", "numeric": True}]
        issues = self._lint(plan, marks)
        msgs = " ".join(i["msg"] for i in issues if i["code"] == "AXIS_LABEL_MISSING")
        self.assertIn("纵轴（类目）", msgs)

    def test_pie_and_heatmap_not_axis_flagged(self):
        """饼图/热图不靠两轴表达，不能误报缺轴标签。"""
        for kind in ("pie", "heatmap"):
            plan = {"kind": kind, "xlabel": "", "ylabel": ""}
            marks = [{"x_label": "a", "value": "1", "numeric": True}]
            self.assertNotIn("AXIS_LABEL_MISSING", self.codes(self._lint(plan, marks)))

    def test_heatmap_marks_not_non_numeric(self):
        """热图 mark 只有 value 没有 numeric 键，不能被当成「全是非数值」。"""
        plan = {"kind": "heatmap", "xlabel": "x", "ylabel": "y"}
        marks = [{"row_label": "r1", "col_label": "c1", "value": "0.5"}]
        self.assertNotIn("NON_NUMERIC", self.codes(self._lint(plan, marks)))

    def test_magnitude_span(self):
        plan = {"kind": "bar", "xlabel": "x", "ylabel": "y"}
        marks = [{"x_label": "a", "value": "0.01", "numeric": True},
                 {"x_label": "b", "value": "500", "numeric": True}]
        self.assertIn("MAGNITUDE_SPAN", self.codes(self._lint(plan, marks)))

    def test_sign_mixed(self):
        plan = {"kind": "bar", "xlabel": "x", "ylabel": "y"}
        marks = [{"x_label": "a", "value": "-2", "numeric": True},
                 {"x_label": "b", "value": "3", "numeric": True}]
        self.assertIn("SIGN_MIXED", self.codes(self._lint(plan, marks)))

    def test_unit_missing(self):
        plan = {"kind": "bar", "xlabel": "x", "ylabel": "耗时", "unit": "ms"}
        marks = [{"x_label": "a", "value": "120", "numeric": True}]
        self.assertIn("UNIT_MISSING", self.codes(self._lint(plan, marks)))

    def test_palette_exhausted(self):
        plan = {"kind": "grouped_bar", "xlabel": "x", "ylabel": "y"}
        marks = [{"x_label": "a", "value": "1", "numeric": True, "series": f"s{i}"}
                 for i in range(4)]
        self.assertIn("PALETTE_EXHAUSTED",
                      self.codes(self._lint(plan, marks, palette=["#000", "#111"])))

    def test_cjk_font_flagged(self):
        plan = {"kind": "bar", "xlabel": "x", "ylabel": "y"}
        marks = [{"x_label": "a", "value": "1", "numeric": True}]
        self.assertIn("CJK_FONT", self.codes(self._lint(plan, marks, font_ok=False)))

    def test_long_label(self):
        plan = {"kind": "bar", "xlabel": "x", "ylabel": "y"}
        marks = [{"x_label": "这是一个超过了十八个字的很长的类目名称用来测试", "value": "1",
                  "numeric": True}]
        self.assertIn("LONG_LABEL", self.codes(self._lint(plan, marks)))

    def test_trap_pins_the_fake_data(self):
        """trap 夹具里埋的错，必须一条不落地被点名。"""
        with tempfile.TemporaryDirectory() as d:
            res = run_case.run(TRAP, Path(d))
        self.assertEqual(res["status"], "partial")
        got = set(res["validation"]["codes"])
        for want in ("ERR_NEGATIVE", "NON_NUMERIC", "DUP_CATEGORY",
                     "ERR_UNDOCUMENTED", "N_UNSTATED"):
            self.assertIn(want, got, f"lint 没报出 {want}")


class DRunEndToEnd(unittest.TestCase):
    def test_ok_case_clean(self):
        with tempfile.TemporaryDirectory() as d:
            res = run_case.run(OK, Path(d))
            out = Path(d)
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["validation"]["n_fatal"], 0)
            for f in ("figure.png", "figure.svg", "figure.pdf",
                      "marks.json", "figure_spec.json", "figure_report.md",
                      "result.json"):
                self.assertTrue((out / f).exists(), f"缺产物 {f}")
            self.assertGreater((out / "figure.png").stat().st_size, 3000)

    def test_idempotent(self):
        """同输入跑两次，图元与坐标必须完全一致（不允许随机/顺序漂移）。"""
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            r1 = run_case.run(OK, Path(a))
            r2 = run_case.run(OK, Path(b))
        self.assertEqual(json.dumps(r1["marks"], sort_keys=True),
                         json.dumps(r2["marks"], sort_keys=True))

    def test_all_kinds_render(self):
        """八种图型都要能出图，不能有一条路径崩。"""
        rows = "cat,v1,v2\nA,1,4\nB,2,5\nC,3,6\n"
        kinds = ["bar", "barh", "line", "scatter", "grouped_bar",
                 "pie", "heatmap", "box"]
        for kind in kinds:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as d:
                inp = _tmpdir()
                fig = {"kind": kind, "x": "cat", "y": "v1",
                       "xlabel": "类目", "ylabel": "值"}
                if kind == "grouped_bar":
                    fig["series"] = "v2"
                _case(inp, {"case_id": f"k-{kind}", "figure": fig}, rows)
                res = run_case.run(inp, Path(d))
                self.assertNotEqual(res["status"], "failed", f"{kind} 崩了")
                self.assertTrue((Path(d) / "figure.png").exists(), kind)

    def test_value_not_confused_with_flag(self):
        """柱高必须是真值，不能取 numeric 那个布尔标记（否则每根柱都变 1）。"""
        import render
        ms = [{"x_label": "a", "value": "0.63", "numeric": True},
              {"x_label": "b", "value": "0.77", "numeric": True},
              {"x_label": "c", "value": "n/a", "numeric": False}]
        self.assertEqual([render._num(m) for m in ms[:2]], [0.63, 0.77])
        self.assertNotEqual(render._num(ms[2]), render._num(ms[2]), "缺值应为 NaN")
        self.assertNotEqual(render._num(ms[2]), 0.0, "缺值不能补成 0")

    def test_no_table_fails_honestly(self):
        """没有源表时不许凭空画图，要如实报 failed。"""
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as e:
            res = run_case.run(Path(d), Path(e))
            self.assertEqual(res["status"], "failed")
            self.assertIn("error", res)
            self.assertTrue(any("不凭猜测" in u for u in res["uncertainty"]))

    def test_contract_aliases(self):
        case = {"case_id": "c", "output_contract": ["figure", "marks", "validation",
                                                    "source_files", "weird_field"],
                "figure": {"x": "cat", "y": "v1", "xlabel": "x", "ylabel": "y"}}
        inp = _tmpdir()
        _case(inp, case, "cat,v1\nA,1\nB,2\n")
        with tempfile.TemporaryDirectory() as d:
            res = run_case.run(inp, Path(d))
        self.assertIsNotNone(res["figure"])
        self.assertIsNotNone(res["marks"])
        self.assertIsNotNone(res["source_files"], "别名 source_files 应映射到 sources")
        self.assertIsNone(res["weird_field"])
        self.assertTrue(any("weird_field" in u for u in res["uncertainty"]))


class EStyle(unittest.TestCase):
    def test_preset_and_override(self):
        style = spec.load({"figure_style": "journal-double"}, ROOT)
        self.assertEqual(style["dpi"], 300)
        self.assertEqual(style["fig_width_in"], 7.0)
        self.assertEqual(style["_preset"], "journal-double")

    def test_case_override_wins(self):
        style = spec.load({"figure": {"style": {"dpi": 150}}}, ROOT)
        self.assertEqual(style["dpi"], 150)

    def test_bad_field_not_accepted(self):
        style = spec.load({"figure_style": {"dpi": 150, "evil": 1}}, ROOT)
        self.assertNotIn("evil", style)


class FFallback(unittest.TestCase):
    """matplotlib 缺失时的纯 SVG 兜底：几何必须与数值成比例，文字必须是文本。"""

    def _svg(self, fixture="ok"):
        import svg_fallback
        d = FIX / fixture
        case = json.loads((d / "case.json").read_text(encoding="utf-8"))
        t = dataio.load(d)
        plan = mapping.build_plan(case, t)
        marks = mapping.build_marks(plan, t)
        return svg_fallback.render(plan, marks, spec.load(case, d)), marks

    def test_heights_proportional_to_values(self):
        import re
        svg, marks = self._svg("ok")
        rects = [tuple(map(float, m)) for m in
                 re.findall(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" '
                            r'height="([\d.]+)"', svg)]
        self.assertEqual(len(rects), 3)
        hs = [r[3] for r in rects]
        vals = [float(m["value"]) for m in marks]
        for h, v in zip(hs, vals):
            self.assertAlmostEqual(h / hs[2], v / vals[2], places=2)

    def test_text_stays_text(self):
        """矢量里文字必须是 <text>，不能转曲——否则「可编辑」这条就没了。"""
        svg, _ = self._svg("ok")
        self.assertIn("<text", svg)
        self.assertIn("Section boundary F1", svg)
        self.assertNotIn("<path", svg.lower())

    def test_xml_escaped(self):
        import svg_fallback
        d = FIX / "ok"
        case = json.loads((d / "case.json").read_text(encoding="utf-8"))
        case["figure"]["title"] = "A < B & C"
        t = dataio.load(d)
        plan = mapping.build_plan(case, t)
        marks = mapping.build_marks(plan, t)
        svg = svg_fallback.render(plan, marks, spec.load(case, d))
        self.assertIn("A &lt; B &amp; C", svg)

    def test_export_without_matplotlib_reports_missing(self):
        """兜底导出要如实说「没有 PNG/PDF」，不能假装齐全。"""
        import render
        import svg_fallback
        style = dict(spec.PRESETS["journal-single"])
        h = svg_fallback.Handle({"kind": "bar", "xlabel": "x", "ylabel": "y"},
                                [{"x_label": "a", "value": "1", "numeric": True}], style)
        with tempfile.TemporaryDirectory() as d:
            exp = render.export(h, Path(d), "figure", style)
            self.assertEqual(exp["engine"], "svg-fallback")
            self.assertTrue((Path(d) / "figure.svg").exists())
            self.assertIn("png", exp["missing"])
            self.assertFalse(exp["editable"]["pdf"])


class A2OtherFormats(unittest.TestCase):
    """源表不一定是 csv：Markdown 表格和 JSON 记录也常见，且行号必须对得上。"""

    def test_markdown_table_with_true_line_numbers(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "data.md").write_text(
                "# Table 1\n\n| group | value |\n| --- | --- |\n| A | 1.2 |\n| B | 2.4 |\n",
                encoding="utf-8")
            t = dataio.read_table(root / "data.md")
            self.assertEqual(t.headers, ["group", "value"])
            self.assertEqual(len(t), 2)
            # 数据第 1 行在文件的第 5 行（前面有标题、空行、表头、分隔行）
            self.assertEqual(t.cell(1, "value")["row_index"], 5)

    def test_json_records(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "data.json").write_text(
                '[{"group": "A", "value": 1.2}, {"group": "B", "value": 2.4}]',
                encoding="utf-8")
            t = dataio.read_table(root / "data.json")
            self.assertEqual(t.headers, ["group", "value"])
            self.assertEqual(len(t), 2)

    def test_case_json_is_not_mistaken_for_data(self):
        """case.json 是题面元信息，绝不能被当成数据表。"""
        names = [p.name for p in dataio.find_tables(OK)]
        self.assertNotIn("case.json", names)
        self.assertIn("metrics.csv", names)


if __name__ == "__main__":
    unittest.main(verbosity=2)
