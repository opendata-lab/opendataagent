# 按智能体配置沙箱工具

Pi 当前为每个智能体注册七个沙箱工具。OntoFoundry 建模需要读取 Skill 文件并调用建模 MCP，验收中模型还用 `bash` 拼装批量写入和写临时文件。Pi 迁移已将 `allowed_tools` 从配置接口、草稿和运行契约移除，旧数据库列和迁移前快照仍可能带有历史取值。直接启用历史值会改变现有智能体行为。

管理员可在 `POST /api/v1/dataagent/agents` 和 `PUT /api/v1/dataagent/agents/{agent_id}` 传入 `allowed_tools` 字符串数组，并在草稿详情查看设置。更新时省略该字段会保留当前设置，传 `[]` 恢复七个沙箱工具。发布前可通过草稿调试验证，普通对话在创建新话题时锁定已发布配置。管理界面现有表单提交可以省略该字段。

草稿、已发布草稿和话题快照以 `sandbox_allowed_tools` 保存非空设置。已发布智能体从同事务更新的 `da_agent_draft.published_json` 读取该设置，沿任务快照传入 Cell。历史列和历史 JSON 中的 `allowed_tools` 不参与运行。无需迁移表结构。

Cell 只注册选中的沙箱实现。工具名称忽略大小写，`Glob` 对应 `find`，`Skill` 对应技能文件读取所用的 `read`。其余名称为 `bash`、`read`、`write`、`edit`、`ls`、`find`、`grep`。挂载了 Skill 时始终保留 `read`，因为 Pi 给模型提供的是 Skill 路径，正文需要工具读取。需要运行 Skill 脚本的助手仍应显式选择 `bash` 或沿用默认工具集。MCP 和交互工具沿用各自的注册规则。

建模智能体建议设置 `{"allowed_tools":["Read","LS","Grep"]}`。对话附件由建模 MCP `read_material` 按附件 ID 读取。
