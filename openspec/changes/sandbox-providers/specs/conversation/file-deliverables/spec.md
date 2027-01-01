# Spec Delta

## ADDED Requirements

### Requirement: 从宿主文件展示交付物并在段内刷新

主站已打开的「文件」面板 MUST 在工具完成后、当前段结束前自动刷新，段末 MUST 刷新本段助手回答链接的交付物。面板继续只展示 `output/`、`uploads/` 及助手回答中有效工作区相对 Markdown 链接指向的文件，沿用既有过滤和预览规则。列表、预览、下载、分享快照及管理页 MUST 只使用宿主文件，浏览或分享文件不得连接或创建沙箱。

#### Scenario: E3.6 工具完成后立即查看 CSV
- **WHEN** 在两端的 `NL2SqlChatV2` 打开「文件」面板，一条命令写出 `output/a.csv` 和未被引用的 `work/tmp.py`，命令结束后让同段任务继续运行，段末回答链接 `work/report.md`（已写入工作区）
- **THEN** 无需手动刷新即可从宿主看到、预览和下载完整的 `a.csv`，看不到 `tmp.py`。段末消息可见后面板显示 `report.md`。切换话题后旧话题的刷新结果不会串入

#### Scenario: E3.7 文件读取独立于实例状态
- **WHEN** 在 E2B 话题通过 `GET /api/v1/nl2sql/topics/{topic_id}/files` 和下载入口访问上传文件或工作区中的 CSV，分别覆盖尚未创建实例、实例存在或不可达、实例已移除
- **THEN** 接口直接返回宿主挂载目录中的文件，列表与下载均无 E2B 请求。分享快照和管理页沿用同一宿主来源
