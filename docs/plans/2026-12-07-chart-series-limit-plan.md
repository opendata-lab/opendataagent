# 图表系列上限与长表拆分系列：实施计划

设计见 [2026-12-07-chart-series-limit-design.md](../design/2026-12-07-chart-series-limit-design.md)。

## 任务

1. **脚本** `.claude/skills/chart-visualization/scripts/build_chart_spec.py`
   - `MAX_SERIES = 12`，去掉 `choose_chart()` 里所有的 `min(3, ...)`；超过上限时返回错误。
   - 新增 `--value-fields`：逗号分隔，校验字段存在且为数值列。
   - 新增 `--series-field`：长表透视，规则与报错见设计。
2. **模板**：`assets/chart-template/{line,area,scatter,radar}.json` 删除 `max_series`。
3. **技能文档**：`SKILL.md` 的调用方式和规则，以及 `reference/10-chart-spec-contract.md`。
4. **前端** `dataagent-frontend/packages/agent-conversation/src/core/chartSpec.js`
   - 调色板扩到 12 种颜色。
   - 轴类图表的图例改为可滚动，系列超过 3 个时移到底部。
   - `toNumeric` 保留空值。
5. **测试**
   - `dataagent-backend/tests/test_build_chart_spec_script.py`：5 个数值列全部画出；超过 12 个报错；`--value-fields` 的选择和报错；`--series-field` 的透视结果、缺失值为 null、重复组合报错、数值列不唯一报错、不支持的图表类型报错。
   - `dataagent-frontend/src/views/intelligence/__tests__/chartSpec.spec.js`：null 保留为 null；系列多时图例在底部并可滚动。
6. **Backlog**：`docs/TODO.md` 把该条移到「已完成」。

## 验证

- `pytest tests/test_build_chart_spec_script.py`。
- `vitest run` 跑 chartSpec 相关用例，并跑一遍前端全量测试。
- 在演示模式里用 Playwright 渲染一个 6 系列的折线图，看图例和颜色是否正常。

## 上线与回退

- 只改技能脚本、模板、文档和前端，没有数据库或接口变更。随下一个版本发布。
- 回退：还原本 PR。旧的 `chart_spec` 结构不变，已保存的图表都能照常渲染。
