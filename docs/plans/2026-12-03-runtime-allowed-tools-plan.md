# 沙箱工具配置实施计划

设计见 [按智能体配置沙箱工具](../design/2026-12-03-runtime-allowed-tools-design.md)。

1. **迁移**：`alembic/versions/20261203_000049_agent_sandbox_tools.py` 为 `da_agent_profile` 新增 `sandbox_tools_json`、删除 `allowed_tools_json`，按现有列判断，可重复执行。
2. **后端**：`models/schemas.py` 接收 `sandbox_tools`；`core/agent_profile_service.py` 校验七个工具名、写入并读取新列、写入快照；`core/agent_draft_service.py` 的草稿配置带该字段；`core/pi_runtime.py` / `core/task_executor.py` 把快照值写入 `cell.init`。测试覆盖校验、保留与清空、旧快照不生效、`cell.init` 传递。
3. **Pi**：`src/protocol/frames.ts` 增加 `sandbox_tools`，`src/kernel/cell.ts` 按它过滤 `createSandboxTools`，挂载 Skill 时保留 `read`。`test/cell_run.test.ts` 覆盖缺省、空列表、筛选和 Skill 读取。
4. **冒烟**：`tests/runtime_http_smoke.py` 发布 `sandbox_tools: ["ls","grep"]` 后在真实沙箱读取 Skill，并核对模型可见的沙箱、MCP 与交互工具。
5. **发布**：先 `scripts/backup-db.sh`，升级后由管理员为目标智能体保存并发布配置，再新建话题。回退见设计。
