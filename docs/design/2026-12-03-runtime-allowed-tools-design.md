# 按智能体配置沙箱工具

Pi 当前为每个智能体注册全部七个沙箱工具（`bash`、`read`、`write`、`edit`、`ls`、`find`、`grep`）。OntoFoundry 建模智能体只需读取 Skill 文件并调用建模 MCP，但验收中模型用 `bash` 跑内联 Python 拼装批量写入、写临时文件，还把对话附件 ID 当作文件路径交给 `read`。需要按智能体收窄沙箱工具。

## 为什么用新字段 `sandbox_tools`

`da_agent_profile.allowed_tools_json` 是 Claude SDK 时代的工具列表，Pi 迁移后不再读取，但存量行仍保留旧值，例如内置智能体的 `["Read","LS","Glob","Grep"]`（没有 Bash）。话题和任务的 `agent_snapshot_json` 里也可能带旧的 `allowed_tools`。直接复用这个名字会让旧值重新生效、悄悄拿掉现有智能体的工具，要避免就得清洗多张表的历史 JSON。以后"智能体选择 MCP 工具"也容易与 `allowed_tools` 混淆。因此新配置叫 `sandbox_tools`，有自己的列，旧列删除，历史 JSON 中的 `allowed_tools` 不再被任何代码读取。

## 方案

- **接口**：管理员在 `POST /api/v1/dataagent/agents` 与 `PUT /api/v1/dataagent/agents/{agent_id}` 传 `sandbox_tools` 字符串数组，只接受上述七个 Pi 工具名，未知名称返回 400。更新时省略保留当前值，传 `[]` 恢复全部七个。草稿详情返回 `sandbox_tools`。管理端智能体配置页的「沙箱工具」分组按工具勾选，全部勾选即保存为 `[]`（不限制），至少保留一个。
- **存储**：草稿 JSON 带 `sandbox_tools`；发布时 `write_profile` 写入 `da_agent_profile.sandbox_tools_json`（迁移 `20261203_000049` 新增此列并删除 `allowed_tools_json`）；`NULL` 或 `[]` 表示全部工具，现有智能体行为不变。
- **运行**：话题快照带 `sandbox_tools`，任务执行时经 `PiRunContext` 写入 `cell.init.sandbox_tools`。Cell 只注册选中的沙箱工具；挂载了 Skill 时始终保留 `read`，因为 Pi 给模型的是 Skill 路径，正文要靠 `read` 读取。MCP 与交互工具不受影响。需要运行 Skill 脚本的智能体应选 `bash` 或保持默认。
- **回退**：迁移不可降级，回退需用升级前的备份（`scripts/restore-db.sh`）恢复，与 `20261127_000048` 一致。单个智能体回退只需发布 `sandbox_tools: []` 后新建话题。

建模智能体建议在配置页只勾选 `read`、`ls`、`grep`（即 `{"sandbox_tools":["read","ls","grep"]}`），对话附件由建模 MCP `read_material` 按附件 ID 读取。
