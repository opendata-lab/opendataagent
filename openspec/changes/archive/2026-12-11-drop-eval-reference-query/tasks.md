# 任务

## 1. 数据集

- [x] 1.1 更新数据集 schema、五个校验入口、示例和迁移文档，运行 `pytest -q tests/test_dataagent_eval_engine_contract.py dataagent-backend/tests/test_eval_contract.py`。

## 2. 评分与报告

- [x] 2.1 移除三个 runner 的参考查询路径，更新裁判提示和 runner 文档，用三引擎契约测试覆盖固定数字、实时、空结果与得分。
- [x] 2.2 校验新报告、Opik 导出及历史趋势，运行 `pytest -q tests/test_dataagent_opik_evals.py tests/test_dataagent_eval_history.py dataagent-backend/tests/test_eval_contract.py`。

## 3. 验证

- [x] 3.1 运行受影响范围的完整离线测试套件并记录结果。
- [x] 3.2 运行 `openspec validate drop-eval-reference-query --strict`。

## 验证结果

- 三引擎契约、Opik、历史和后台定向测试 53 项通过。
- 受影响套件 111 项在离线环境通过。沙箱禁止绑定回环端口，8 项使用临时内存传输运行原有模拟 HTTP 处理器。
- 三个 runner 的固定题 `--dry-run` 通过。数据集 CLI 接受迁移后的示例，并对旧字段返回退出码 2。
