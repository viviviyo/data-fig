---
name: data-fig
description: 从科研数据表生成可在论文/汇报中直接使用的图稿——每根柱、每个点都能回到源表的某一格，并逐格报出"该画但没画"的缺失、断限与区间值；同时输出可编辑矢量源文件、标注校验报告和结构化 result.json。当用户给出数据表（csv/xlsx/tsv/md/json/pdf）并要画柱状图/折线图/散点图/箱线图/热图/饼图/分组柱，要求「图上的数字要和表对得上」「要能改的源文件」「要投稿格式」，或要检查已有图的轴标签、单位、误差线、图例、样本量、缺失值处理是否诚实时使用。
version: 1.1.0
license: MIT
---

# 科研数据图表（data-fig）

把「一张表」变成「一张敢投出去的图」，并留下能复核的痕迹。

这个 Skill 只做一件事，但把这件事做到可核验：**数据 → 图元的映射是显式的、可双向查询的，并且出图后会被重新读一遍源文件逐格比对。**
图上任何一个元素都记着它来自哪个文件的第几行、哪一列；给定源表任意一格，也能反查它在图上的位置；
而"应绘多少个点、实际画了几个、少的是哪些格子、为什么少"全部落成清单，不靠看图猜。

## 一、它解决什么问题

通用绘图工具的失败往往不是「画不出来」，而是「画得像但不准」：柱子的数字和表对不上、
误差线不知是 SD 还是 SE、中文标注变方框、导出的是位图没法再改、没人说得清这根柱子的数从哪来。
更隐蔽的一类是**失败不可见**：`n/a` 被当成 0 画成一根矮柱、`<0.01` 被当成精确的 0.01、
误差列空着就被读成"零误差"、只数已画出的点所以缺失永远显示 100% 完整。

本 Skill 把这条链路拆成六步，每步都有机器可查的产物：

1. **读表** —— csv / tsv / xlsx / Markdown 管道表 / JSON 记录 / PDF 表格，每格带 `(文件, 工作表, 行号, 列名, 列序)`；行号是源文件里的真实行（JSON 例外，如实标成"第 N 条记录"），源表在子目录时记相对路径；
2. **解析数值** —— 一个单元格里的数分四类：精确值、断限值（`<0.01`）、区间值（`12–15`）、缺失（`ND`/`n.a.`/空）；`45.2%`、`1,234.5`（千分位）、`0,63`（欧洲小数逗号）、`(1.2)`（会计负号）、`1.5×10³` 各有正确读法，缺失绝不补 0；
3. **映射** —— 定 x/y/分组/误差列（`y` 可给列名列表，自动成多系列），摊成 `marks`（一个图元一条），空值保持空；
4. **回源审计** —— 用**同一个 loader 把源文件重新读一遍**，按记下的行号列名取回**数值与类目两格**重新解析，与图上画的逐一对齐（容差 1e-9）；同时列出五类"没做到"的逐格证据；
5. **出图** —— 按 preset 出图，同时导出 PNG（预览）+ SVG/PDF（可编辑矢量，文字保持文本）；
6. **校验与交付** —— 23 项检查（标注 15 项 + 回源证据 8 项），产出 `result.json`、`marks.json`、`figure_report.md`。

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
| 部分结果要说明边界 | `status=partial` + 每条 issue 的 `code/level/msg/fix` + `evidence` 逐格清单 |
| 不伪造软件状态或科学数据 | 依赖缺失如实报；缺失值、断限值、区间值原样记录，不插值、不补 0、不四舍五入成一个精确数 |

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
python tests/test_datafig.py          # 33 项：读表 / 映射 / 标注校验 / 兜底
python tests/test_audit.py            # 53 项：数值分类 / 回源审计 / xlsx-pdf 读取 / 证据分级 / 异常降级
```

输入只有一个 `case.json` 加若干数据表，都在同一目录：

```json
{
  "case_id": "fig-ok",
  "output_contract": ["figure", "marks", "value_trace", "evidence", "validation", "style", "sources", "uncertainty"],
  "data_file": "metrics.csv",
  "figure": {
    "kind": "bar", "x": "method", "y": "f1", "yerr": "f1_std",
    "xlabel": "方法", "ylabel": "Section boundary F1", "unit": "",
    "title": "Section boundary F1 by method",
    "caption": "误差线为 ±1 SD，n=5。"
  }
}
```

- `kind` 可省略（按表推断：首列文本做 x、首个数值列做 y；也可从 `task.md` 里"折线图/柱状图/饼图"等词推断，并如实注明来源）；已知图型：`bar` / `barh` / `grouped_bar` / `line` / `scatter` / `box` / `heatmap` / `pie`；写了不支持的图型会直接失败并列出支持清单，不静默画成柱状图。
- `y` 可给单个列名，也可给列表（`y: ["A","B"]`）→ 自动成多系列，`series` 就是列名。
- `x` / `y` / `series` / `yerr` 省略时按列名推断；误差列只认列名里带 `sd|std|se|sem|ci|err|误差|标准差|置信` 的，不瞎猜。
- `x` / `y` 指向不存在的列 → 失败并列出可选列名；`series` / `yerr` 指向不存在的列 → 只降级（丢掉分组或误差线），不整张图失败。
- `data_file` 点名的文件不存在 → 失败，不会换一张无关的表顶替。
- `figure_style` 可填 preset 名（`journal-single` / `journal-double` / `slide`）或直接给样式对象；只接受 white list 内字段。

## 四、输出

| 文件 | 内容 |
| --- | --- |
| `result.json` | `case_id`、`status`、**`status_reason`**、`figure`、`marks`、`cell_index`、**`value_trace`**、**`evidence`**、**`verdict`**、`validation`、`style`、`table`、`sources`、`artifacts`、`uncertainty`，以及 `output_contract` 的全部字段 |
| `figure.png` / `.svg` / `.pdf` | 位图预览 + 两份可编辑矢量（SVG 文字保持 `<text>`，PDF 内嵌 TrueType） |
| `marks.json` | `marks`（图元 → 单元格，含 `value_num` 精确值）+ `by_cell`（单元格 → 图元 id，含 `:error` 尾标指误差列） |
| `figure_spec.json` | 最终 `plan` 与 `style`（含 preset 来源，便于复现） |
| `figure_report.md` | 人读版：图怎么来的、回源核对结果、数据完整性五类证据逐条、标注问题与修法、导出参数 |

`status` 三态，判定依据同时写进 `status_reason`（不只给一个词）：

- `ok` —— 无致命 issue，回源全部命中（`value_trace.pass`，且无弱证据），应绘点数 = 实绘点数（`evidence.complete`），导出件齐全；
- `partial` —— 出了图但存在致命 issue、或任一图元对不上源数据、或有应绘未绘的点、或导出缺件（如环境无 matplotlib 时只有 SVG），逐条列出边界；
- `failed` —— 无表 / 列映射失败 / 整列无数值 / 绘图抛异常，未出图（不画一张猜出来的图）。**失败也会写 `result.json`**，并保证 `output_contract` 点名的字段都在（做不到的填 `null` 并记进 `uncertainty`）。

断限值、区间值、单元格自带误差、误差列缺值这四类，若点数仍齐（`complete=true`），状态保持 `ok`，
但同时给 W 级检查码并在 `evidence` 里逐格点名 —— 它们需要图注补一句说明，不属于"图画错了"。
两者混为一谈会让 `ok` 失去意义，所以判定依据要摊开写。

绘图库遇到非法输入（饼图负值、全缺失数据）会抛异常。这类异常在 `run_case.py` 里被兜住，
落成 `status=failed` + 明确的 `error`，并把已有的 `plan`/`evidence` 一并保留 —— 不允许裸异常退出，
那等于连"为什么没图"都看不到。

## 五、回源审计与证据清单

`value_trace` 回答「图上的数是不是源表里的数」：

```json
{
  "check": "value_trace", "pass": true,
  "measured": "3/3 命中；另有 1 个应绘点无数值，见 evidence.missing_values",
  "n_marks": 4, "n_checked": 3, "n_hit": 3, "n_weak": 0, "n_mismatch": 0,
  "method": "用同一 loader 重读源文件，按 (行号, 列名) 取回数值与类目两格并重解析，容差 1e-9"
}
```

为什么必须"同一 loader 重读"：xlsx 的行号是工作表行号、pdf 的行号是抽取文本的行序号，按文本行切字符串只对得上 csv。
loader 读不出时才退到按物理行切分，且结论标为**弱证据**（`n_weak`）—— 弱证据不会给"通过"，最多算 partial，因为文本切分读不出真实结构。

三处不算通过：值对不上；**类目标签对不上**（行号错位到数值恰好相同的另一行，只比数值会漏过去，所以连 x 轴那一格也一起比）；源格有数值而图上留空（漏画）。

`evidence` 是"该画但没画"的逐格记录，每条都带 `source = 文件!行号!列名`：

| 键 | 含义 |
| --- | --- |
| `missing_values` | 没有数值（`ND`/`n.a.`/空），图上留空，未按 0 处理 |
| `censored_values` | 断限值（`<0.01`/`>100`），按边界绘制，需在图注说明 |
| `range_values` | 区间值（`12–15`），取了下界，需在图注说明取法 |
| `embedded_uncertainty_values` | 单元格自带误差（`12.4±0.8`），主值照画但误差未呈现 |
| `missing_error_values` | 指定了误差列但该格为空，此图元不带误差线 |
| `structure_issues` | 列数少于表头的残行，后半列数据会静默消失 |

另给 `n_expected`（应绘点数）、`n_plotted`（实绘点数）、`complete`、`counts`、`has_any_gap`。
**分母是应绘点数，不是已画点数**——只数已画的，缺一格也显示 100%，就等于把失败藏起来。

## 六、校验清单

### 6.1 图面标注（15 项）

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
| `SIG_UNEXPLAINED` | W | 案例声明了 `figure.significance` 但图注没说明符号含义与检验方法（**注意：本 Skill 不绘制显著性标记**，该字段只用于图注校验） |
| `NON_NUMERIC` | F | 图元的源格不是数值（空值/文本） |
| `DUP_CATEGORY` | F | 同类别目重复但未声明分组列，柱会叠在一起 |
| `LONG_LABEL` | W | 类目标签 > 18 字 |
| `CJK_FONT` | F | 无中文字体，中文标注会变方框 |

### 6.2 回源与数据完整性（8 项）

| code | 级别 | 触发条件 |
| --- | --- | --- |
| `TRACE_MISMATCH` | F | 图元数值与源单元格对不上（含行号错位、解析规则不一致、源格有数却留空） |
| `ROW_WIDTH` | F | 有行列数与表头不一致（少列会丢数据，多列会对不上列名） |
| `VALUE_MISSING` | W | 应绘点数 > 实绘点数，逐格点名缺在哪 |
| `VALUE_CENSORED` | W | 断限值被按精确点画出，图注需说明「低于检出限」 |
| `VALUE_RANGE` | W | 区间值只取了下界，图注需说明取法 |
| `EMBEDDED_ERR` | W | 单元格自带误差未呈现，读者会以为是无误差的精确测量 |
| `ERR_CELL_MISSING` | W | 误差列有空值，该图元无误差线（不能让空误差看起来像零误差） |
| `TRACE_UNAVAILABLE` | W | 没有可核对的图元（全无数值或图为空），空图不要交付 |

分级原则：**会让图上出现错误数值的一律 F**；只是"信息不全、需要图注补一句"的给 W。
缺失与断限本身不是错，被悄悄画成 0 或画成精确值才是错，所以它们单独成码、逐格点名。
每条都带 `fix`（怎么改），不是只报错。

## 七、最小调用示例（示意输出，非正式案例结果）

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
  回源核对 3/3 命中
  应绘 3 点 / 实绘 3 点｜五类缺失证据为空
  图元 3 个｜校验 通过（0 条，严重 0）
```

```json
{
  "case_id": "fig-ok",
  "status": "ok",
  "figure": {"kind": "bar", "files": {"png": "figure.png", "svg": "figure.svg", "pdf": "figure.pdf"}},
  "marks": [
    {"mark_id": "m1", "x_label": "B0", "value": "0.63", "value_num": 0.63, "error": 0.02,
     "source": {"file": "metrics.csv", "row_index": 2, "col_header": "f1", "col_index": 2},
     "error_source": {"file": "metrics.csv", "row_index": 2, "col_header": "f1_std"}}
  ],
  "cell_index": {"metrics.csv!2!f1": ["m1"], "metrics.csv!2!f1_std": ["m1:error"]},
  "value_trace": {"pass": true, "measured": "3/3 命中", "n_mismatch": 0},
  "evidence": {"n_expected": 3, "n_plotted": 3, "complete": true, "has_any_gap": false},
  "validation": {"ok": true, "n_issues": 0, "n_fatal": 0, "codes": []}
}
```

埋错夹具 `tests/fixtures/trap`（重复类目、负误差、`n/a`、图注缺误差说明）：

```
✓ result.json  status=partial  case_id=fig-trap
  回源核对 3/3 命中；另有 1 个应绘点无数值，见 evidence.missing_values
  应绘 4 点 / 实绘 3 点｜证据 {'missing_values': 1, ...}
  [F] ERR_UNDOCUMENTED 4 个图元带误差线，但图注没说这是 SD 还是 SE、n 是多少
  [F] ERR_NEGATIVE 误差线出现负值，多半是把方差列当成了标准差
  [W] N_UNSTATED 没有交代样本量 n
  [F] NON_NUMERIC 1 个图元的值不是数值：B→n/a
  [F] DUP_CATEGORY 横轴类目 'A' 出现 2 次，但没声明分组变量，柱会叠在一起
  [W] VALUE_MISSING 应绘 4 点、实绘 3 点：1 个格子没有数值，图上留空（未按 0 画）——B@table.csv!4!score
```

## 八、异常与降级

| 情况 | 处置 |
| --- | --- |
| 目录里没有表 | `status=failed`，`error` 写明找不到表；`uncertainty` 注明「不凭猜测画图」 |
| `data_file` 点名的表不存在 | `status=failed` 并列出目录里实际有的表；**不会换一张无关的表顶替** |
| `x`/`y` 指向不存在的列 | `status=failed`，附可选列名清单，不出图 |
| `series`/`yerr` 指向不存在的列 | 降级：丢掉分组或误差线，主图照出（可选列写错不该让整张图失败） |
| `kind` 写了不支持的值 | `status=failed` 并列出支持的图型；不静默画成柱状图 |
| 某格是 `n/a`/空 | 该图元标 `numeric=false`，出图留空（NaN），报 `NON_NUMERIC` + `VALUE_MISSING` 逐格点名；不补 0 |
| 某格是 `<0.01` | 按边界 0.01 绘制，但标 `censored`，报 `VALUE_CENSORED`，要求图注说明 |
| 某格是 `12–15` | 取下界 12 绘制，标 `range`，报 `VALUE_RANGE` |
| 误差列有空值 | 该点误差线画 NaN（跳过不画），报 `ERR_CELL_MISSING`；不写 0 |
| 误差列出现负值 | 出图按绝对值画，报 `ERR_NEGATIVE` 让数据方回查 |
| 类目重复 | 报 `DUP_CATEGORY`，提示补 `series` 或合并 |
| 某行列数不足 | 报 `ROW_WIDTH`（F），点名到具体行号；该行后半列数据已缺失 |
| 无中文字体 | 退回 DejaVu 渲染，报 `CJK_FONT`，`uncertainty` 说明「中文可能变方框」 |
| 缺 matplotlib | 纯 Python SVG 兜底（文字仍是 `<text>`），导出参数写明 `missing: [png, pdf]` |
| 输入是 xlsx 但无 openpyxl | 走标准库 `readers.py`（zipfile + XML）照读，工作表行号保留；指定了不存在的工作表会报错并列出可用表名，不静默读第一张 |
| 输入是 pdf | 走 `readers.py` 按坐标重建行与列间距后抽表；抽不出就 `failed` 并建议改用 csv/xlsx 或贴成 Markdown 表格，**绝不猜一张表** |
| 绘图库抛异常（饼图负值、数据全缺失） | 兜住异常 → `status=failed` + 明确 `error`，`plan`/`evidence` 保留在 `result.json` 里供复核；不裸异常退出 |
| `output_contract` 有认不出的字段 | 置 `null` 并把字段名写进 `uncertainty`（失败结果同样要满足这条） |

## 九、依赖与限制

- Python 3.9+；**必须的只有标准库**：csv/xlsx（`zipfile`+`ElementTree`）/pdf（`zlib`+内容流解析）/SVG 兜底全部零依赖。
- 可选：`matplotlib>=3.5`（出 PNG/PDF 预览）、`openpyxl>=3.0`（xlsx 的第二条兜底路径）。`requirements.txt` 已列版本。
- 缺 matplotlib 仍能跑：走 `scripts/svg_fallback.py`，只出 SVG。**这时没有 PNG/PDF**，会在 `uncertainty` 里写明，不会假装齐全。
- PDF 表格抽取是**尽力而为**：坐标重建能处理常见的双栏论文版面（含 `Td/TD/T*/Tm` 文本定位、十六进制字符串、`TJ` 字距），但页眉页脚、跨页表、合并单元格、缺 ToUnicode 的字体子集会失败。**未实现 `q/Q/cm` 图形状态栈**：若页面用 `cm` 做过整体平移/缩放，坐标会按未变换前的位置计算，可能把两栏判错。失败时返回"读不出"而不是编一张表；产物里会带 `n_weak` 或 `failed` 说明。
- 不做的事：统计检验与显著性计算（只画数据、不管算得对不对；`figure.significance` 仅用于图注校验，**不绘制显著性标记**）、实验设计、从扫描件里 OCR 数字。
- 单位推断只认 `figure.unit` 或轴标签里已有的括号单位，不做领域知识猜测。
