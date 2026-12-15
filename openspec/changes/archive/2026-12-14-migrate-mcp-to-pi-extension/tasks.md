# Tasks

对应[提案](proposal.md)、[设计](design.md)、[工具选择与调用](specs/conversation/agent-mcp-tools/spec.md)和[命名与审批](specs/conversation/tool-call-display/spec.md)。预计 +515/−655 行，超过约 1,300 行时暂停并报告。

提案和规格评审通过后再实施。在仓库根目录运行 `. "$HOME/.nvm/nvm.sh" && nvm use`，激活 `dataagent-backend/.venv-py313`，设置 `export SKILLS_ROOT_DIR="$PWD/.claude/skills"`。使用独立依赖目录，不改写符号链接指向的共享安装。下文 `node --test` 在 `dataagent-runtime-pi/` 运行，每次修改 TypeScript 后先在该目录执行 `./node_modules/.bin/tsc`。只用本地假服务和模拟模型流。

## 1. 独立升级先行

- [x] 1.1 先以独立 PR #203 完成 Pi 1.4.0 → 1.10.0 升级。该提交已在 `origin/main`，迁移工作树纳入升级后用 `git merge-base --is-ancestor 838bbff HEAD` 和 `npm --prefix dataagent-runtime-pi ls @earendil-works/pi-coding-agent @earendil-works/pi-agent-core @earendil-works/pi-ai` 核对基线。升级不混入迁移 PR。

## 2. U1、U2、U4 服务开关与传输契约

- [x] 2.1 从当前 Alembic 头新增 `da_mcp_server.deferred` 列，更新注册表查询、写入、管理模型和服务解析。用独立测试库执行 `(cd dataagent-backend && alembic upgrade head)`，验证旧记录默认关闭。用 `python -m pytest -q dataagent-backend/tests/{test_mcp_admin_service,test_admin_routes,test_mcp_identity,test_task_executor}.py` 验证新增、显式取消、局部修改与同名导入保留值，拒绝旧式 SSE 及其类型别名，HTTP 身份头与 stdio 参数仍正确传入下一段。
- [x] 2.2 更新 `McpConfig.vue` 的创建、编辑、回读和两种导入处理，移除旧式 SSE 和对应默认值，补充 `docs/handbook/architecture.md` 的服务开关与传输说明。用 `npm --prefix dataagent-frontend test -- --cache=false McpConfig.spec.js` 检查分别保存、刷新、改名、取消、导入和拒绝不支持的类型，用 `git diff --check` 检查文档。

## 3. U5 检测与共用传输

- [x] 3.1 增加直接依赖 `@earendil-works/pi-mcp@1.10.0` 和锁文件记录，更新协议 v2 的可选字段与传输工厂。用 `npm --prefix dataagent-runtime-pi ls @earendil-works/pi-mcp` 核对版本。用 `node --test --test-name-pattern='U5|createMcpTransport' dist/test/mcp_tools.test.js` 检查原样传头、无空授权头、拒绝 SSE、stdio 缺命令和环境隔离。
- [x] 3.2 用 `McpClient` 替换检测客户端，保持 CLI 输入输出。用 `node --test --test-name-pattern='U5|probeMcpServer' dist/test/mcp_tools.test.js` 和 `python -m pytest -q dataagent-backend/tests/{test_mcp_admin_service,test_admin_routes}.py -k mcp` 验证分页总数、前 100 项、标题三种来源、描述、布尔注解、无业务调用、不按智能体过滤、超时关闭和失败响应。

## 4. U1–U4 会话与调用

- [x] 4.1 在 `sdk-session.ts` 装入内联工厂，绑定和关闭扩展，组合 Cell 与 SDK 钩子。接入按服务曝光和按原名选择，删除旧连接循环、注册与命名实现、静态工具副本、旧 SDK 依赖及测试引用。将依赖已删除接口的测试迁到真实会话入口。运行 `node --test dist/test/{mcp_tools,cell_run}.test.js`，验证无服务、不可达、3 项和 40 项默认首轮声明、零搜索、凭据隔离、401、进度、停卡及取消清理，确认无 Pi 配置、日志、认证文件、资源工具或 codemode。
- [x] 4.2 接入 Pi 按需搜索和服务摘要。运行 `node --test --test-name-pattern='U2|U4' dist/test/mcp_extension.test.js`，捕获混合服务首轮请求及中文搜索后的下一轮，检查单项按需、40 项一次搜索并执行、三选二、无键和显式全选、空名单、消失项、未选专有词无匹配、猜名调用失败、刷新撤销与新增。用 `python -m pytest -q dataagent-backend/tests/{test_agent_drafts,test_agent_profile_service,test_task_executor}.py` 复核发布快照及重置。
- [x] 4.3 关联 Pi 定义与原名、标题及指纹，按注册变更更新审批查询，完成批准后的单目标等待和循环外执行。用 `node --test dist/test/{interaction,review_regression,mcp_tools,mcp_extension}.test.js` 复核连字符、跨服务及内置同名、整组哈希、隐藏项参与消歧和超长名。验证批准后改名拒执行、切换开关仍匹配、权限模式和破坏性操作、实参脱敏、延迟写入在首轮前只执行一次、原调用 ID 与标题、已确认结果不重放。
- [x] 4.4 接入对象纠正、固定截止和结果处理，删除旧错误示例、独立计时与调用代码。用 `node --test --test-name-pattern='U3|prepareArguments|MCP' dist/test/{mcp_tools,mcp_extension,review_regression}.test.js` 覆盖两种曝光、引用对象、无效 JSON 路径、持续进度下的读写 300/60 秒、剩余时间和零预算、取消、过期后重连一次、瞬时错误和断流不重发、明确错误脱敏及未知写入。长时限用受控时钟验证。检查 32 KiB 多段文本中部标记、UI 原文、沙箱文件和模型摘要。
- [x] 4.5 后端为每段设置独立 `TMPDIR`，在 Pi 退出后清理。用 `python -m pytest -q dataagent-backend/tests/{test_pi_runtime_dispatch,test_pi_runtime_contract}.py` 验证正常、失败、取消和强制终止清理范围，不删除其他段或结果目录。同步更新手册中的命名、审批、预算和结果路径说明，运行 `git diff --check`。

## 5. 综合验证

已完成工作树规模检查和离线验证。运行时 129 项通过、6 项容器测试跳过，后端 668 项通过、15 项跳过，前端 982 项通过，应用和组件构建通过。冒烟脚本未修改。2.1 的迁移执行、5.1 的环境准备与 5.2 的容器及 HTTP 冒烟留给协调者验证。

- [ ] 5.1 按 `.github/workflows/ci.yml` 准备本地 MySQL、Redis、Docker 和测试库，运行 `docker build -f dataagent-backend/Dockerfile.sandbox -t oda-sandbox:test .`。用 `git diff --stat` 并计入新增文件核对增删规模，用 `git diff --exit-code -- dataagent-backend/tests/runtime_http_smoke.py` 确认冒烟脚本未变。
- [ ] 5.2 最后各运行一次 `DATAAGENT_SANDBOX_TEST_IMAGE=oda-sandbox:test npm --prefix dataagent-runtime-pi test`（含两个入口构建）、`python -m pytest -q`、`npm --prefix dataagent-frontend test -- --cache=false`、`npm --prefix dataagent-frontend run build`、`npm --prefix dataagent-frontend run build:widget` 和 `DATAAGENT_NODE_BIN="$(command -v node)" python dataagent-backend/tests/runtime_http_smoke.py`。用本地模拟提供方核对 U3 的 `MCP_READ/MCP_WRITE/MCP_DENY/MCP_ERROR/MCP_UNKNOWN`，U4 的 `MCP_SELECTED/MCP_READ_ONLY` 与 U5 检测。检查任务接收、终态 SSE、消息持久化、待批时发布后旧任务仅写一次、新话题只读及未知写入重启挂起。

## Workflow follow-up

- 归档前运行 `openspec validate migrate-mcp-to-pi-extension --strict`，同一 PR 内运行 `openspec archive migrate-mcp-to-pi-extension --yes` 和 `openspec validate --all --strict`。
- PR 关联 #185，按 U1–U5 逐场景列出通过或未运行、对应测试及失败原因。截图仅留本地，路径写入交接结果。
