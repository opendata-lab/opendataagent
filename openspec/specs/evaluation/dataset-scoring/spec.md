# evaluation/dataset-scoring Specification

## Purpose

为内网维护者提供可迁移的评测题契约，用工具证据和题目预期评分，并保留不同评分口径下已保存的历史运行供管理员追溯。

## Requirements

### Requirement: 数据集迁移提示

评测数据集入口 MUST 拒绝包含 `expected_result.reference_query` 的用例。错误 MUST 标识用例并说明如何迁移。

#### Scenario: 读取旧题

- **WHEN** 三个 runner、数据集验证工具或管理端数据集验证收到含旧字段的 V2 用例，即使字段值为空
- **THEN** 返回包含用例 ID 的错误，提示移除旧字段并使用答案要点和否决规则迁移

### Requirement: 按题目标准和查询证据评分

三个 runner MUST 使用 10 分量表，回答与 Agent 查询结果的一致性占 2 分。固定数字题 MUST 由裁判核对题目指定的数字和单位，按否决规则处理错报和漏报。空行策略 MUST 取自用例。

#### Scenario: 固定数字正确

- **WHEN** runner 评分固定时间段的题，工具证据满足区间条件，回答给出正确的数字和单位，其他评分项也满足
- **THEN** 用例得 10 分并通过

#### Scenario: 回答与工具一致但数字违背题目标准

- **WHEN** runner 评分固定数字题，工具及回答给出同一个错数，裁判按题目规则返回否决
- **THEN** 一致性仍可得 2 分，用例因否决失败

#### Scenario: 实时题数字随证据变化

- **WHEN** runner 两次评分同一道实时题，查询数字不同，每次回答符合当次证据且满足题目口径
- **THEN** 两次均可通过且一致性均为 2 分

#### Scenario: 显式设置空结果策略

- **WHEN** runner 收到真实成功的空查询，分别以 `allow_empty` 为真和为假的用例进行评分
- **THEN** 结果门禁在允许时通过，在禁止时失败

### Requirement: 评测报告口径

新运行 MUST 使用更新的评分口径和裁判提示版本，报告 MUST 省略参考查询指标。历史趋势 MUST 保留已有的旧指标值，并将新运行缺失的旧指标返回为空值。

#### Scenario: 导出新运行

- **WHEN** 三个 runner 输出新运行报告，Opik 同时导出评分
- **THEN** 新运行的报告没有参考查询指标，Opik 对每题仅导出一条 0–2 分的 `v2.result_consistency`

#### Scenario: 读取历史和新运行

- **WHEN** 历史报告导入旧版及新版运行，后台趋势读取带旧指标和缺少旧指标的记录
- **THEN** 历史报告按口径区分，趋势分别返回已有的准确率和空值
