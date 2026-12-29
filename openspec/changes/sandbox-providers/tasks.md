# Tasks

实施前评审[提案](proposal.md)、[话题沙箱场景](specs/conversation/topic-sandbox/spec.md)和[面板场景](specs/conversation/file-deliverables/spec.md)，再执行 `openspec instructions apply --change sandbox-providers`。按[设计](design.md)把 PR1 分成 1a 和 1b 顺序评审，两部分一起满足 PR1，随后评审 PR2。按合计估算核对增量，超过约两倍时停下报告。

以下均为未来实施时的命令，新增测试随相应任务编写。从仓库根运行，先设 `PY=dataagent-backend/.venv-py313/bin/python`、`T=dataagent-backend/tests`、`export SKILLS_ROOT_DIR="$PWD/.claude/skills"`。涉及 Pi 或前端的终端先运行 `. "$HOME/.nvm/nvm.sh" && nvm use`。使用隔离的本地 MySQL 测试库（`SESSION_MYSQL_DATABASE` 与 `DATAAGENT_SMOKE_SCHEMA` 相同）、临时 Redis、预置镜像和离线 wheel。仅用脚本化模型 `runtime_smoke_provider.py`、本地 MCP 夹具、静态报表及模拟的外部服务。清除真实模型配置，禁止调用任何真实模型或执行 `real_model_smoke.py`。默认 E2B 用模拟 SDK，唯一可选的 E2B 实连接目标见 2.4。T1.3 以本地隔离的模拟 pip 索引提供预制测试 wheel，禁止访问公网或真实内网镜像。

## 1. PR1a 共用协议、Docker、租约、同步与释放（E1、E3、E4、E5）

- [ ] 1.1 （E1.2、E1.3、E3.5、E5.1）实现共用助手和客户端，覆盖版本及摘要握手、拆包、二进制往返、坏帧、受限流、七工具语义和组取消。用两个 `sleep 600`、先退出的 shell、重复取消、断流和本地截止时间验证无残留。运行 `"$PY" -m pytest -q "$T/test_sandbox_helper.py"`。
- [ ] 1.2 （E4.1–E4.3、E5.2、E5.3）新增租约迁移与短事务占用、续期、代次校验、待核实和删除状态。用两个独立数据库连接争抢首次创建、模拟接管和迟到回传，核查每能力一个 ID、两能力串行写、删除后仍有清理依据。运行 `(cd dataagent-backend && .venv-py313/bin/alembic upgrade head)` 和 `DATAAGENT_TEST_MYSQL=1 "$PY" -m pytest -q "$T/test_sandbox_lease.py"`。
- [ ] 1.3 （E1.2、E1.3、T1.1–T1.3、E4.1–E4.3）在 `Dockerfile.sandbox` 内置助手，实现 Python Docker 适配、私有目录与受保护输入，移除按段 sleep。验证默认隔离、资源与显式网络配置、无宿主挂载、助手零上传、断网原始导入错误、显式安装使用本地模拟索引、离线包复用、外部移除重建和空闲回收。更新 Docker 操作说明。运行 `docker build --network=none -f dataagent-backend/Dockerfile.sandbox -t oda-sandbox:test .`（使用本机预缓存构建层或离线依赖）和 `DATAAGENT_SANDBOX_TEST_IMAGE=oda-sandbox:test "$PY" -m pytest -q "$T/test_sandbox_config.py" "$T/test_sandbox_docker.py"`。
- [ ] 1.4 （E3.1–E3.5、E4.2）实现基于宿主的批量推送、上传通知、技能按摘要复用与注入更新、每次调用后增量拉取。覆盖改名、删除、保留时间的同大小修改、并发上传、断点后对账、只读输入、链接替换、越界、超限、私有包排除和失败命令产物。运行 `"$PY" -m pytest -q "$T/test_sandbox_sync.py" "$T/test_topic_files.py" "$T/test_experience_injection.py"`。
- [ ] 1.5 （E1.2、E1.3、E3.1–E3.4、E5.1）接入后端服务和 Pi 协议第 3 版，替换 Docker 管理器、挂载翻译、预热、内嵌文件工具和段末销毁。接通普通、审批恢复、折叠及终端大结果保留通知。验证无工具零创建、白名单、计划模式、分流预览、心跳、取消不中断读帧及协议不匹配。更新 `docs/handbook/architecture.md`。运行 `npm --prefix dataagent-runtime-pi run build && node --test dataagent-runtime-pi/dist/test/sandbox_client.test.js dataagent-runtime-pi/dist/test/interaction.test.js` 和 `"$PY" -m pytest -q "$T/test_pi_runtime_contract.py" "$T/test_pi_runtime_dispatch.py" "$T/test_task_executor.py"`。
- [ ] 1.6 （E4.3、E5.1–E5.3）接通停止、各层超时、Pi 丢失、卡片断开、Docker 空闲扫描、显式及预览删除与清理重试。验证 5 秒内无 sleep、停止与失败终态、原 ID 再用、活动不被扫、删时迟到创建被清理。替换旧冒烟中“段后容器全部消失”的断言，按本次话题核验。运行 `"$PY" -m pytest -q "$T/test_sandbox_lifecycle.py" "$T/test_agent_drafts.py"`。在仅连接本地测试库的后端运行时执行 `DATAAGENT_NODE_BIN="$(command -v node)" "$PY" "$T/runtime_cancel_smoke.py"`，完成后释放后端端口供 1.8 使用。
- [ ] 1.7 （E3.6）在主站工具完成事件后刷新已打开的文件面板。保持流未结束，验证 CSV 可下载、临时脚本隐藏、切换话题不串入旧结果。运行 `npm --prefix dataagent-frontend test -- --cache=false NL2SqlChatV2.spec.js nl2sqlTransport.spec.js deliverableFiles.spec.js`。
- [ ] 1.8 （E1.2、E3.1–E3.4、E3.6、E4.1、E4.2、E5.1）扩展 `runtime_http_smoke.py` 及本地模型夹具。走登录、建话题、`tasks/deliver-message`、接单、`sdk-events/stream`、状态与最终消息持久化，覆盖 1+1、月度销售图表、`MCP_READ` 千行与元数据、同段新结果、上传、段内 CSV、跨段脚本、一分钟后导入离线包、外部移除重建与取消后复用。清理仅限本次话题。运行 `DATAAGENT_NODE_BIN="$(command -v node)" "$PY" "$T/runtime_http_smoke.py"`，用本地主站打开文件面板实查 E3.6。

## 2. PR1b 自建 E2B、部署设置与手册（E1、E3、E4、E5、T1）

- [ ] 2.1 （E1.1、E1.3）贯通管理员设置、归一化存储与前端表单。验证默认 Docker、E2B 地址及模板校验、非管理员拒绝、密钥省略保留、端点变更保护、无明文回显或环境泄漏。更新 `docs/handbook/api.md`。运行 `"$PY" -m pytest -q "$T/test_admin_routes.py" "$T/test_sandbox_config.py"` 与 `npm --prefix dataagent-frontend test -- --cache=false DataAgentConfig.spec.js`。
- [ ] 2.2 （E1.2、E1.3、T1.1–T1.3）固定异步 SDK，使用已有模板，按实例和摘要上传并复用助手。接通两端通用的网络策略、包源和运行时提示。用脚本化模型验证无预检、无自动安装，缺包时先保留原始错误，再按明确的工具调用从本地模拟源安装，复用时可导入。模拟异步标准流、断流、用户或解释器不可用，验证不建模板、不访问公有云。运行 `"$PY" -m pytest -q "$T/test_sandbox_e2b.py" -k 'template or helper or pip or isolation'`。
- [ ] 2.3 （E3.1–E3.6、E4.1–E4.3、E5.1–E5.3）以模拟 E2B 重跑共用场景。模拟 SDK 重试、已创建但丢响应、列表延迟与分页、暂停恢复、404、指定 409、其他错误、并发续租和删除。断言只发一次创建，无应用侧 E2B 空闲销毁。运行 `DATAAGENT_TEST_MYSQL=1 "$PY" -m pytest -q "$T/test_sandbox_e2b.py" "$T/test_sandbox_lease.py" "$T/test_sandbox_lifecycle.py" "$T/test_sandbox_sync.py"`。用新增本地模拟适配夹具运行 `DATAAGENT_SMOKE_SANDBOX=e2b_mock DATAAGENT_NODE_BIN="$(command -v node)" "$PY" "$T/runtime_http_smoke.py"`，复核 1.8 同一组场景和面板。
- [ ] 2.4 （T1.1、T1.2、E1.2、E3.1–E3.3、E4.1–E4.3、E5.1）新增默认跳过的本地 Embed 集成测试。运行 `"$PY" -m pytest -q "$T/test_sandbox_embed.py"` 确认未启用时没有请求。选择实测时只连接已运行的 Lima `oda-e2b`，API 与代理限定 `127.0.0.1:3000/3002`，密钥只从实验目录中被 Git 忽略的 `spike/e2b/.secrets/sdk.env` 注入，不打印、不提交。指定已存在、未由 `oda-sandbox` 制作的模板 ID，运行 `ODA_TEST_EMBED=1 ODA_TEST_TEMPLATE_ID="${EXISTING_TEMPLATE_ID:?}" "$PY" -m pytest -q "$T/test_sandbox_embed.py"`。优先使用已有 `base`，核对来源、逐实例上传、无预检、1+1 和缺包时的原始错误。缺包不应阻止其他命令，用离线 wheel 验证安装复用。若图表技能所需包不可用且无离线依赖，单列该项未跑原因，禁止临时构建、换用自制模板或运行原实验脚本。不要启停 VM 或服务。
- [ ] 2.5 （E1.1、E1.3、T1.1–T1.3、E4.3）更新入口脚本、Compose、`deploy/README.md`、双语 README、运行手册及 AGENTS.md 中过时的按段规则。列出已有模板最小条件（python3、pip、具名非特权用户、可写 HOME 和工作区、包源可达性）、可选自制模板、路由、版本、限额、密钥、包寿命、升级与回退。让 `runtime_container_smoke.py` 使用隔离的密钥和本地登录，替换挂载发现断言，加入无 socket 启动和模拟 E2B。用预置本地测试镜像运行 `"$PY" "$T/runtime_container_smoke.py"` 及 `docker compose -f deploy/docker-compose.yml config --quiet`，核查文档链接和配置字段。

## 3. PR2 独立浏览器（E2）

- [ ] 3.1 （E2.1–E2.3）接入浏览器配置、模板或镜像选择、五个工具、白名单和计划限制。验证未配置、未授权时不启动，浏览器首调终端创建数为零。更新管理与 API 手册。运行 `"$PY" -m pytest -q "$T/test_agent_profile_service.py" "$T/test_sandbox_browser.py"`、`npm --prefix dataagent-runtime-pi run build && node --test dataagent-runtime-pi/dist/test/browser_tools.test.js` 和 `npm --prefix dataagent-frontend test -- --cache=false AgentDetailView.spec.js DataAgentConfig.spec.js`。
- [ ] 3.2 （E2.1–E2.3、E5.3）加入浏览器镜像与已有模板接入、回环 CDP、受限代理和截图回传。用本地静态报表及模拟 E2B 核验渲染标题、输入点击、正文、截图、两类 ID 独立复用与删除。验证跳转及子资源受限、外部 CDP 不可达、越界路径拒绝。更新部署手册。运行 `"$PY" -m pytest -q "$T/test_sandbox_browser.py" "$T/test_sandbox_lifecycle.py"`。
- [ ] 3.3 （E2.1、E2.2）在本地 HTTP 夹具加入截图提示原文与交互，检查只建浏览器、面板能打开有效截图、随后终端可读及删除双实例。用预置的离线浏览器镜像，分别运行 `DATAAGENT_SMOKE_SANDBOX=docker "$PY" "$T/runtime_http_smoke.py"` 和 `DATAAGENT_SMOKE_SANDBOX=e2b_mock "$PY" "$T/runtime_http_smoke.py"`，在本地主站确认截图内容。

## 4. 联合验证

- [ ] 4.1 （E1–E5、T1）在上述隔离环境运行一次相关全量套件与构建，Pi 的测试已含构建。对照两份场景逐项记录结果、命令、运行环境、两端实例 ID 和未跑原因，区分模拟 E2B 与可选 Embed 实测。运行以下命令。
  - `npm --prefix dataagent-runtime-pi test`
  - `DATAAGENT_TEST_MYSQL=1 DATAAGENT_SANDBOX_TEST_IMAGE=oda-sandbox:test "$PY" -m pytest -q`
  - `npm --prefix dataagent-frontend test -- --cache=false && npm --prefix dataagent-frontend run test:sdk-types && npm --prefix dataagent-frontend run build && npm --prefix dataagent-frontend run build:sdk && npm --prefix dataagent-frontend run build:widget`
  - `openspec validate sandbox-providers --strict`

## Workflow follow-up

- 每个 PR 说明列出各场景的测试和通过、失败或未运行状态，附实际生产及测试增量。截图留在仓库外。模拟通过不代表已有模板、内网或真实模型实测通过。
- 共同交付完整变更的 PR 在标记可评审前执行 `openspec validate sandbox-providers --strict`、`openspec archive sandbox-providers --yes`，再执行 `openspec validate --all --strict`。
