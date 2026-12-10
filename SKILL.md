---
name: data-fig
description: 从科研数据表生成可在论文/汇报中直接使用的图稿——每根柱、每个点都能回到源表的某一格；同时输出可编辑矢量源文件、标注校验报告和结构化 result.json。当用户给出数据表并要画柱状图/折线图/散点图/箱线图/热图/饼图/分组柱、要求「图上的数字要和表对得上」「要能改的源文件」「要投稿格式」，或要检查已有图的轴标签、单位、误差线、图例、样本量时使用。
version: 1.0.0
license: MIT
---

# 科研数据图表（data-fig）

把「一张表」变成「一张敢投出去的图」，并留下能复核的痕迹。

这个 Skill 只做一件事，但把这件事做到可核验：**数据 → 图元的映射是显式的、可双向查询的**。
图上任何一个元素都记着它来自哪个文件的第几行、哪一列；给定源表任意一格，也能反查它在图上的位置。

## 一、它解决什么问题

通用绘图工具的失败往往不是「画不出来」，而是「画得像但不准」：柱子的数字和表对不上、
误差线不知是 SD 还是 SE、中文标注变方框、导出的是位图没法再改、没人说得清这根柱子的数从哪来。

本 Skill 把这条链路拆成五步，每步都有机器可查的产物：

1. **读表** —— csv / tsv / xlsx / Markdown 管道表 / JSON 记录，每格带 `(文件, 工作表, 行号, 列名, 列序)`；
2. **映射** —— 定 x/y/分组/误差列，摊成 `marks`（一个图元一条），空值保持空，绝不补 0；
3. **出图** —— 按 preset 出图，同时导出 PNG（预览）+ SVG/PDF（可编辑矢量，文字保持文本）；
4. **校验** —— 15 项标注检查（轴标签、单位、量级、图例、误差线含义、样本量、显著性、重复类目、长标签、中文字体……）；
5. **交付** —— `result.json`（带 `case_id` 与 `output_contract` 全部字段）、`marks.json`、`figure_report.md`。

## 二、平台运行契约（逐字）

> This is a Skill authoring task. Create /app/submission/SKILL.md and any required text resources. Use valid name/description YAML frontmatter. Do not submit prepared answers or formal test outputs. The evaluator installs the actual Skill under `/skills/weekly-skill`, then runs official DeepSeek Harness on each fixed original case.
>
> At execution time original input is `/input/case.json` and `task.md`. … Read actual files instead of assuming source content from labels. Work under `/app/work`; final actual results and editable artifacts belong under `/app/output`, including `result.json` with all original `output_contract` fields and `case_id`. Include honest status, sources, uncertainty and change records. Editable Office/slide/diagram outputs should also have real rendered PDF/PNG previews for inspection. A partial result must identify its limits. Do not fabricate missing software state or scientific data.

对应到本 Skill 的行为：

| 契约 | 本 Skill 的做法 |
| --- | --- |
| 读实际文件，不按标签猜内容 | 只读磁盘上的表；读不到就 `status=failed` 并说明，不凭题面文字编数据 |
| 产物放 `/app/output` | `run_case.py` 依次探测 `/app/output`、`/app/outputs`、`/workspace/outputs`，取第一个可写的 |
| `result.json` 带 `case_id` 与全部 `output_contract` 字段 | 未识别的字段名走别名表；仍认不出的置 `null` 并写进 `uncertainty`，不静默丢 |
| 可编辑产物要有真实 PDF/PNG 预览 | matplotlib 在 → PNG+SVG+PDF；不在 → 纯 Python SVG 兜底，并在 `uncertainty` 写明缺 PNG/PDF |
| 部分结果要说明边界 | `status=partial` + 每条 issue 的 `code/level/msg/fix` |

## 三、调用方式

平台侧（评测/Agent 直接调用）：

```bash
python scripts/run_case.py            # 自动探测输入与可写输出根
python scripts/run_case.py --input /input --out /app/output
```

本地自测：

```bash
python scripts/run_case.py --input tests/fixtures/ok   --out _out/ok
python scripts/run_case.py --input tests/fixtures/trap --out _out/trap
python tests/test_datafig.py          # 33 项回归
```

输入只有一个 `case.json` 加若干数据表，都在同一目录：

```json
{
  "case_id": "fig-ok",
  "output_contract": ["figure", "marks", "validation", "style", "sources", "uncertainty"],
  "data_file": "metrics.csv",
  "figure": {
    "kind": "bar", "x": "method", "y": "f1", "yerr": "f1_std",
    "xlabel": "方法", "ylabel": "Section boundary F1", "unit": "",
    "title": "Section boundary F1 by method",
    "caption": "误差线为 ±1 SD，n=5。"
  }
}
```

- `kind` 可省略（按表推断：首列文本做 x、首个数值列做 y）；已知图型：`bar` / `barh` / `grouped_bar` / `line` / `scatter` / `box` / `heatmap` / `pie`。
- `x` / `y` / `series` / `yerr` 省略时按列名推断；误差列只认列名里带 `sd|std|se|sem|ci|err|误差|标准差|置信` 的，不瞎猜。
- `figure_style` 可填 preset 名（`journal-single` / `journal-double` / `slide`）或直接给样式对象；只接受 white list 内字段。

## 四、输出

| 文件 | 内容 |
| --- | --- |
| `result.json` | `case_id`、`status`、`figure`、`marks`、`cell_index`、`validation`、`style`、`table`、`sources`、`artifacts`、`uncertainty`，以及 `output_contract` 的全部字段 |
| `figure.png` / `.svg` / `.pdf` | 位图预览 + 两份可编辑矢量（SVG 文字保持 `<text>`，PDF 内嵌 TrueType） |
| `marks.json` | `marks`（图元 → 单元格）+ `by_cell`（单元格 → 图元 id，含 `:error` 尾标指误差列） |
| `figure_spec.json` | 最终 `plan` 与 `style`（含 preset 来源，便于复现） |
| `figure_report.md` | 人读版：图怎么来的、图元与源数据对照表（前 20 条）、逐条校验问题与修法、导出参数 |

`status` 三态：`ok`（无致命问题）/ `partial`（出了图但有致命 issue，逐条列出边界）/ `failed`（无表或无法映射，未出图）。

## 五、标注校验清单

| code | 级别 | 触发条件 |
| --- | --- | --- |
| `AXIS_LABEL_MISSING` | F | 轴缺标签（`barh` 按换位后的轴判；饼图/热图不适用） |
| `UNIT_MISSING` | W | 案例声明了 `unit` 但轴标签与图注都没写 |
| `SIGN_MIXED` | W | 同一轴有正有负，未说明基准 |
| `MAGNITUDE_SPAN` | W | 正数值跨 ≥100 倍且用线性轴 |
| `UNIT_AMBIGUOUS` | W | 数值 |v| < 0.01 却无单位 |
| `LEGEND_UNEXPLAINED` | W | 多系列但无标题也无图注 |
| `PALETTE_EXHAUSTED` | W | 系列数超过配色数 |
| `ERR_UNDOCUMENTED` | F | 有误差线，但图注未说明 SD/SE 与 n |
| `ERR_NEGATIVE` | F | 误差线出现负值（多半把方差当成了标准差） |
| `N_UNSTATED` | W | 未交代样本量 n |
| `SIG_UNEXPLAINED` | W | 有显著性标记但图注没说明符号与检验 |
| `NON_NUMERIC` | F | 图元的源格不是数值（空值/文本） |
| `DUP_CATEGORY` | F | 同类别目重复但未声明分组列，柱会叠在一起 |
| `LONG_LABEL` | W | 类目标签 > 18 字 |
| `CJK_FONT` | F | 无中文字体，中文标注会变方框 |

每条都带 `fix`（怎么改），不是只报错。

## 六、最小调用示例（示意输出，非正式案例结果）

输入 `tests/fixtures/ok/metrics.csv`：

```
method,f1,f1_std,pref,pref_std
B0,0.63,0.02,58.4,1.9
B1,0.77,0.03,64.0,1.5
SNAP,0.81,0.01,71.5,1.2
```

```bash
python scripts/run_case.py --input tests/fixtures/ok --out _out/ok
```

示意输出（截断）：

```
✓ result.json  status=ok  case_id=fig-ok
  图元 3 个｜校验 通过（0 条，严重 0）
```

```json
{
  "case_id": "fig-ok",
  "status": "ok",
  "figure": {"kind": "bar", "files": {"png": "figure.png", "svg": "figure.svg", "pdf": "figure.pdf"}},
  "marks": [
    {"mark_id": "m1", "x_label": "B0", "value": "0.63", "error": 0.02,
     "source": {"file": "metrics.csv", "row_index": 2, "col_header": "f1", "col_index": 2},
     "error_source": {"file": "metrics.csv", "row_index": 2, "col_header": "f1_std"}}
  ],
  "cell_index": {"metrics.csv!2!f1": ["m1"], "metrics.csv!2!f1_std": ["m1:error"]},
  "validation": {"ok": true, "n_issues": 0, "n_fatal": 0, "codes": []}
}
```

埋错夹具 `tests/fixtures/trap` 的示意输出（重复类目、负误差、`n/a`、图注缺误差说明）：

```
✓ result.json  status=partial  case_id=fig-trap
  图元 4 个｜校验 有问题（5 条，严重 4）
  [F] ERR_UNDOCUMENTED 4 个图元带误差线，但图注没说这是 SD 还是 SE、n 是多少
  [F] ERR_NEGATIVE 误差线出现负值，多半是把方差列当成了标准差
  [W] N_UNSTATED 没有交代样本量 n
  [F] NON_NUMERIC 1 个图元的值不是数值：B→n/a
  [F] DUP_CATEGORY 横轴类目 'A' 出现 2 次，但没声明分组变量，柱会叠在一起
```

## 七、异常与降级

| 情况 | 处置 |
| --- | --- |
| 目录里没有表 | `status=failed`，`error` 写明找不到表；`uncertainty` 注明「不凭猜测画图」 |
| `x`/`y` 指向不存在的列 | `status=failed`，附可选列名清单，不出图 |
| 某格是 `n/a`/空 | 该图元标 `numeric=false`，出图时留空（NaN），报 `NON_NUMERIC`；不补 0 |
| 误差列出现负值 | 出图按绝对值画，报 `ERR_NEGATIVE` 让数据方回查 |
| 类目重复 | 报 `DUP_CATEGORY`，提示补 `series` 或合并 |
| 无中文字体 | 退回 DejaVu 渲染，报 `CJK_FONT`，`uncertainty` 说明「中文可能变方框」 |
| 缺 matplotlib | 纯 Python SVG 兜底（文字仍是 `<text>`），导出参数写明 `missing: [png, pdf]` |
| 缺 openpyxl 且输入是 xlsx | 抛明确错误（提示 `pip install openpyxl`），不静默读空表 |
| `output_contract` 有认不出的字段 | 置 `null` 并把字段名写进 `uncertainty` |

## 八、依赖与限制

- Python 3.9+；必须：标准库。
- 建议：`matplotlib>=3.5`（出 PNG/PDF 预览）、`openpyxl>=3.0`（读 xlsx）。`requirements.txt` 已列版本。
- 缺 matplotlib 仍能跑：走 `scripts/svg_fallback.py`，只出 SVG。**这时没有 PNG/PDF**，会在 `uncertainty` 里写明，不会假装齐全。
- 不做的事：统计检验与显著性计算（只画标记、不管算得对不对）、实验设计、从 PDF 论文里凭空抠数据。
- 单位推断只认 `figure.unit` 或轴标签里已有的括号单位，不做领域知识猜测。
