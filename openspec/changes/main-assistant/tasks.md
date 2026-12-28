# Tasks

按 A → B → C 依赖顺序评审，一次交付。实现前完成[提案](proposal.md)和[场景](specs/conversation/main-assistant/spec.md)评审，再执行 `openspec instructions apply --change main-assistant`。按[估算](design.md)核对实际增量，超出范围先复核，超过原估算约两倍须停下报告。

所有验证均离线。只用脚本化模型和本地模拟的 MCP、ODW 与数据库查询服务，禁用外部网络和真实模型凭据，不运行真实模型脚本。命令从仓库根目录运行。每个涉及 Pi 或前端的终端先执行 `. "$HOME/.nvm/nvm.sh" && nvm use`。MySQL 用隔离的本地测试库，`SESSION_MYSQL_DATABASE` 与 `DATAAGENT_SMOKE_SCHEMA` 指向同一测试库，使用本地 Redis 和已构建的 `oda-sandbox:test`。设好 `SKILLS_ROOT_DIR="$PWD/.claude/skills"` 及本地数据库连接参数。以下含新增测试的命令用于对应实现完成后。

## 1. PR A — 后端与 Pi 委派、等待、唤醒、卡片和权限

- [ ] 1.1 （P1、P3、P5、P7）以当前 Alembic 最新版本为基线，一次性增加父子、序号、路由及引用的可空列和索引。验证旧默认助手会话和旧专家直聊的 ID、绑定、快照及消息不变且父子列为空，验证同一父轮序号唯一和事务回滚。运行 `(cd dataagent-backend && .venv-py313/bin/alembic upgrade head)` 和 `DATAAGENT_TEST_MYSQL=1 dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_main_assistant_store.py -k schema`。
- [ ] 1.2 （P1、P2、P6）沿用 `agent_default` 与现有授权目录，在本人 Web 主话题的投递路径校验并保存本轮委派资格。覆盖旧默认会话、用户与角色授权、管理员排除项、手输及结构化指定、伪造目标与撤权。验证 Widget 打开 Web 话题、远程 MCP、定时执行 Web 话题和预览都无法打开委派。更新 `docs/handbook/api.md`。运行 `dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_main_assistant.py dataagent-backend/tests/test_agent_visibility.py dataagent-backend/tests/test_scheduled_tasks.py dataagent-backend/tests/test_remote_mcp.py dataagent-backend/tests/test_widget_topic_isolation.py`。
- [ ] 1.3 （P1、P2、P3、P6）在 Pi 原有工具装配中按可信资格追加 `delegate_agent` 和提示词说明。脚本化验证通用问答、图表和报告、实际工具声明、无专家时仍能直接回答、获准的自配数据技能可直接使用、首个委派挂起、同批后续调用拒绝，以及恢复后的正常工具和原有卡片。验证非 Web 任务及专家子任务无委派工具。更新 `docs/handbook/architecture.md`，说明管理员添加数据能力后可直接执行。运行 `npm --prefix dataagent-runtime-pi run build && node --test dataagent-runtime-pi/dist/test/main_assistant.test.js dataagent-runtime-pi/dist/test/interaction.test.js` 及 `dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_pi_runtime_contract.py dataagent-backend/tests/test_task_executor.py dataagent-backend/tests/test_agent_profile_service.py`。
- [ ] 1.4 （P1、P2、P3、P6）共用自动和指定委派事务，保存父段、专家快照、子话题与任务消息、开始记录及 `waiting_child`。验证失败回滚、重复提交仅一份、仅指定一次、专家身份和权限模式隔离、不得直接向子话题投递。运行 `DATAAGENT_TEST_MYSQL=1 dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_main_assistant_store.py -k delegate` 及 `dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_mcp_identity.py`。
- [ ] 1.5 （P1、P3）协调器释放父槽及租约，子任务在 `finish_task` 事务内按当前关联回交，恢复原父任务。覆盖单槽双专家、两处交接后重启、漏投补送、迟到结果、末轮文本截断、单次计费与预算耗尽。运行 `DATAAGENT_TEST_MYSQL=1 dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_main_assistant_store.py -k wake` 及 `dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_task_coordinator.py dataagent-backend/tests/test_task_status_contract.py`。
- [ ] 1.6 （P3、P4、P6）同步投影子审批、问题及决定，答卡复核并只恢复子任务。实现双向取消和异常收尾。覆盖两页并发批准、澄清、拒绝、等待不计时、撤权、取消与完成竞态、已确认结果复用和未知写入不重放。运行 `DATAAGENT_TEST_MYSQL=1 dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_session_checkpoint.py dataagent-backend/tests/test_main_assistant_store.py -k 'card or cancel or operation or answer or revoke'`。
- [ ] 1.7 （P1–P4、P6）补齐父端委派记录、卡片、状态与 SSE 重连，更新 API 手册。扩展本地 HTTP 冒烟，按场景原文走登录、建话题、投递、单槽执行、重启答卡、任务状态、父流和最终消息。核对默认助手直接问答无子任务、模拟查询历史的销售账号、两专家先后顺序、ODW 一次写入，以及财务无权和非 Web 入口均无委派。运行 `dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_sdk_events_live_stream.py dataagent-backend/tests/test_sdk_block_projection_contract.py` 和 `DATAAGENT_NODE_BIN="$(command -v node)" dataagent-backend/.venv-py313/bin/python dataagent-backend/tests/runtime_http_smoke.py`。

## 2. PR B — 引用续聊、统一历史与搜索 API

- [ ] 2.1 （P5、P6）在主投递及消息分页支持 `quoted_topic_id`，复用原专家快照与检查点。覆盖 P1 后「按品类拆」、重新发布后仍用原快照、跨父或跨用户、与指定互斥、忙碌 409、撤权和直接投递被拒。核对任务 ID 更新、子话题数量不变、父引用及新汇总落库。更新 `docs/handbook/api.md`。运行 `DATAAGENT_TEST_MYSQL=1 dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_main_assistant_store.py -k quote`。
- [ ] 2.2 （P5、P7）在列表和详情返回父关系。用 `include_children=true` 且无 `agent_id` 查询本人全部 Web 主子会话和旧直聊，覆盖无子项的旧默认助手会话、本人范围、来源、P3 后两条子项及 P5 后无重复。验证专家直聊继续使用原绑定，以及管理端已有 `agent_id` 筛选和管理员鉴权。更新 `docs/handbook/api.md`。运行 `DATAAGENT_TEST_MYSQL=1 dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_main_assistant_history.py dataagent-backend/tests/test_admin_routes.py`。
- [ ] 2.3 （P7）把 #225 的主站查询扩大至本人的各助手、可见来源和非预览会话，保留 Widget 的助手、身份与站点校验。覆盖主子会话、旧直聊和远程命中、两种凭证、他人和预览排除、标题优先、分页及原有高亮。更新搜索接口文档。运行 `DATAAGENT_TEST_MYSQL=1 dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_topic_search.py dataagent-backend/tests/test_widget_topic_isolation.py`。
- [ ] 2.4 （P5、P7）扩展 A 的本地 HTTP 冒烟，串接 P1 → P5 和 P3 → P7，通过消息、历史、搜索和详情接口比对原子话题、引用、专家上下文、SQL 与结果。验证旧专家直聊在原话题完成新任务，旧默认助手会话可在同一话题发起新子会话。运行 `DATAAGENT_NODE_BIN="$(command -v node)" dataagent-backend/.venv-py313/bin/python dataagent-backend/tests/runtime_http_smoke.py`。

## 3. PR C — 主站入口、分组、卡片、引用和 @

- [ ] 3.1 （P1、P7）在 `NL2SqlChatV2.vue` 将侧栏收为「新对话」、搜索和历史，移除 `AgentSelector`、助手下拉框、按助手命名的栏头和欢迎语。新对话绑定 `agent_default`。验证普通与管理员本人历史，旧默认会话作为无标签顶层主项，子项缩进，子项和旧专家直聊显示小标签。按话题 ID 打开、查看 SQL 和返回父项，按实际绑定投递。验证旧深链及 P5 后排序更新，更新 `README.md`。运行 `npm --prefix dataagent-frontend test -- --cache=false NL2SqlChatV2.spec.js chatMessage.spec.js agentContext.spec.js`。
- [ ] 3.2 （P1、P3、P4）贯通 `waiting_child` 的活跃状态、重连和取消，在回答中显示实际专家来源。更新 SDK 类型及 `contracts/sdk-block-projection/cases.json`，对照实时与刷新后的委派卡、审批和提问，断言父页提交真实子任务 ID、决定同步、父流不提前关闭。运行 `npm --prefix dataagent-frontend test -- --cache=false topicStatus.spec.js sdkBlockProjection.contract.spec.js messageProjection.spec.js approvalUx.spec.js questionCard.spec.js` 和 `dataagent-backend/.venv-py313/bin/python -m pytest -q dataagent-backend/tests/test_sdk_block_projection_contract.py`。
- [ ] 3.3 （P2、P5、P6）在子页点「回复」回主会话并带可移除引用。实现授权 `@` 列表、拒绝提示、队列编辑与当轮选项透传。仅本人 Web 主会话提供 `@`。覆盖财务后自动选销售、P1 后引用「按品类拆」并刷新、清除引用和无权指定。同步 SDK 使用说明。运行 `npm --prefix dataagent-frontend test -- --cache=false NL2SqlChatV2.spec.js composerConfig.spec.js messageQueue.spec.js useConversation.spec.js nl2sqlTransport.spec.js`。
- [ ] 3.4 （P7）让主站搜索弹窗展示本人最近会话并跨助手查询，按话题 ID 和消息 ID 复用跳转、高亮及跨页加载。验证空查询、关键词与翻页竞态、不同助手的结果、快捷键与 Widget 路径。运行 `npm --prefix dataagent-frontend test -- --cache=false NL2SqlChatV2.spec.js TopicSearchModal.spec.js messageActions.spec.js WidgetChat.spec.js`。
- [ ] 3.5 （P7）将管理员列表和按助手筛选移到设置的「会话记录」，复用既有分页 API 与只读查看。总结跳转直接打开目标话题，不依赖助手选择。验证过滤参数、普通用户路由拒绝、跨用户只读、手工总结与知识页深链。运行 `npm --prefix dataagent-frontend test -- --cache=false AdminTopicsView.spec.js SettingsLayout.spec.js authGuard.spec.js NL2SqlChatV2.spec.js KnowledgeMemoryView.spec.js FeedbackView.spec.js`，其中 `AdminTopicsView.spec.js` 随此任务新增。
- [ ] 3.6 （P1–P7）在本地模拟环境执行一次完整相关套件与构建，核对全部场景和三个 PR 的增量。Pi 的 `test` 已含构建。运行下列命令，逐项记录通过、失败或未运行及原因，明确模拟下游与真实账号的差别。
  - `DATAAGENT_SANDBOX_TEST_IMAGE=oda-sandbox:test npm --prefix dataagent-runtime-pi test`
  - `DATAAGENT_TEST_MYSQL=1 dataagent-backend/.venv-py313/bin/python -m pytest -q`
  - `DATAAGENT_NODE_BIN="$(command -v node)" dataagent-backend/.venv-py313/bin/python dataagent-backend/tests/runtime_http_smoke.py`
  - `npm --prefix dataagent-frontend test -- --cache=false && npm --prefix dataagent-frontend run test:sdk-types && npm --prefix dataagent-frontend run build && npm --prefix dataagent-frontend run build:sdk && npm --prefix dataagent-frontend run build:widget`
  - `openspec validate main-assistant --strict`

## Workflow follow-up

- 各 PR 说明逐场景列出覆盖测试及通过或未运行情况，失败如实列出。保留未完成项，不能用模拟结果声称已验证真实模型或数据源。
- 三个 PR 共用本变更，最后一项实现完成后，在交付完整变更的 PR 内、标记可评审前执行 `openspec validate main-assistant --strict` 与 `openspec archive main-assistant --yes`。归档后更新 `openspec/specs/conversation/topic-search/spec.md` 的 Purpose，使其涵盖主站本人搜索和 Widget 助手范围，再执行 `openspec validate --all --strict`。
