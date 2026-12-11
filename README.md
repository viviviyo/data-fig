# data-fig · 科研数据图表生成与编辑

把「一张数据表」变成「一张敢投出去的图」：图元与源数据双向可查、**出图后重读源文件逐格比对**、标注过机器校验、交付可编辑矢量源文件。

> 参赛作品 · 玻尔 Playground 郑大分站赛 第二期 · 赛题「科研数据图表生成与编辑」

## 为什么不是又一个「画图脚本」

通用工具的失败不是画不出来，而是**画得像但不准**，而且错得看不见。四处最要命的地方，这里都用机器盯住：

1. **数值对不上源表** —— 每根柱、每个点都是一条 `mark`，带 `(文件, 行号, 列名, 列序)`；出图后**用同一个 loader 把源文件重读一遍**，取回那一格重新解析，与图上画的数逐一对齐（容差 1e-9）。对不上就报 `TRACE_MISMATCH`（F）。`by_cell` 索引还能反查「源表这格在图上是哪个元素」。
2. **失败不可见** —— `n/a` 被当 0 画成矮柱、`<0.01` 被当精确的 0.01、误差列空着被读成"零误差"、只数已画的点所以缺失永远 100% 完整。这里把"应绘 vs 实绘"和五类缺失证据逐格列出：`missing_values` / `censored_values` / `range_values` / `embedded_uncertainty_values` / `missing_error_values` + `structure_issues`。
3. **标注不完整** —— 23 项检查（标注 15 + 回源证据 8）：轴标签、单位、量级跳变、图例、误差线是 SD 还是 SE、样本量 n、显著性符号、重复类目、长标签、中文字体、数值溯源、残行。每条都给出修法。
4. **交付物没法再改** —— 同时出 PNG（预览）+ SVG + PDF；SVG 文字保持 `<text>`、PDF 内嵌 TrueType，Illustrator/Inkscape 打开就能改。

## 快速开始

```bash
pip install -r requirements.txt      # 可选：只依赖标准库也能跑
python scripts/run_case.py --input tests/fixtures/ok --out _out/ok
python tests/test_datafig.py         # 33 项：读表 / 映射 / 标注校验 / 兜底
python tests/test_audit.py           # 53 项：数值分类 / 回源审计 / xlsx-pdf 读取 / 证据分级 / 异常降级
```

输出：

```
_out/ok/
├── result.json          # case_id + output_contract 全字段 + marks + value_trace + evidence + 校验
├── figure.png/.svg/.pdf # 预览 + 两份可编辑矢量
├── marks.json           # 图元 → 单元格；单元格 → 图元
├── figure_spec.json     # 最终 plan 与 style（可复现）
└── figure_report.md     # 人读版：图怎么来的 + 回源核对 + 缺失证据 + 问题清单
```

## 输入

一个 `case.json` + 若干数据表（同目录）。数据表支持 `.csv` / `.tsv` / `.xlsx` / `.pdf` / Markdown 管道表 / JSON 记录。

```json
{
  "case_id": "fig-ok",
  "output_contract": ["figure", "marks", "value_trace", "evidence", "validation"],
  "figure": {"kind": "bar", "x": "method", "y": "f1", "yerr": "f1_std",
             "xlabel": "方法", "ylabel": "Section boundary F1",
             "caption": "误差线为 ±1 SD，n=5。"}
}
```

## 目录

```
scripts/
├── run_case.py     平台入口：探测输入/输出 → 全链路 → result.json
├── dataio.py       读表，每格保留文件/行/列坐标；按真实行号反查单元格
├── values.py       一个单元格里的数：精确 / 断限 / 区间 / 缺失 + 内嵌误差
├── readers.py      纯标准库读 xlsx（zipfile+XML）与 pdf（zlib+坐标重建行/列）
├── audit.py        回源审计（图元↔源格重读比对）+ 五类缺失证据
├── mapping.py      列 → 图元 → 单元格，双向索引
├── spec.py         样式规范：journal-single / journal-double / slide + white list 覆盖
├── render.py       作图与导出（matplotlib 优先）
├── svg_fallback.py 无 matplotlib 时的纯 Python SVG 兜底（文字仍是文本）
└── lint_fig.py     15 项标注校验 + 8 项回源/数据完整性校验
tests/
├── test_datafig.py 33 项回归
├── test_audit.py   53 项回归
└── fixtures/ok|trap  规范样例 / 故意埋错样例
```

## 已知限制

- 不做统计检验与显著性计算（只负责把标记画对、把含义写清）。
- PDF 表格抽取是**尽力而为**：坐标重建能处理常见的双栏论文版面，但页眉页脚、跨页表、合并单元格、缺 ToUnicode 的字体子集会失败。失败时返回"读不出"而不是编一张表。
- 单位只认 `figure.unit` 或轴标签里已有的括号单位。
- 无 matplotlib 时只出 SVG，`uncertainty` 会写明缺 PNG/PDF。

## 许可

MIT
