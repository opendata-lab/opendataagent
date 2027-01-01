# Tasks

先评审[提案](proposal.md)、[话题沙箱场景](specs/conversation/topic-sandbox/spec.md)与[面板场景](specs/conversation/file-deliverables/spec.md)，再执行 `openspec instructions apply --change sandbox-providers`。按[设计](design.md)顺序评审 PR1a、PR1b。PR1 合并后才启动低优先级 PR2。按 T8 由 Neon 实施、Claude 评审。实际新增量超过估算约两倍时停止并报告。

以下命令仅供实施阶段使用，新增测试和夹具随对应任务交付。从仓库根运行，先准备 Python 3.13 环境与离线依赖，设 `PY=dataagent-backend/.venv-py313/bin/python`、`T=dataagent-backend/tests`、`P=dataagent-runtime-pi`、`F=dataagent-frontend` 和 `export SKILLS_ROOT_DIR="$PWD/.claude/skills"`。涉及 Pi 或前端先执行 `. "$HOME/.nvm/nvm.sh" && nvm use`。使用隔离的本地 MySQL 测试库（`SESSION_MYSQL_DATABASE` 与 `DATAAGENT_SMOKE_SCHEMA` 一致）、临时 Redis、预置镜像、离线 wheel 和本地模拟包源。清除真实模型配置，仅用 `runtime_smoke_provider.py`、本地 MCP 夹具和静态报表，禁止真实模型调用和 `real_model_smoke.py`。E2B 默认模拟，仅 2.6 可选接入本机已运行的 Embed。

## 1. PR1a 保留 Pi 工具和 Docker 挂载（E1、E3、E4、E5、T1）

- [ ] 1.1 （E4.1–E4.3、E5.2、E5.3）增加租约表及占用、续租、释放、删除标记。用两个数据库连接竞争首次使用、模拟过期接管与迟到创建，验证每话题每能力一个 ID、旧拥有者不能提交、删除后仍可清理。运行 `(cd dataagent-backend && .venv-py313/bin/alembic upgrade head)` 及 `DATAAGENT_TEST_MYSQL=1 "$PY" -m pytest -q "$T/test_sandbox_lease.py"`。
- [ ] 1.2 （E1.2、E1.3、E3.1、E4.1、E5.2）为现有 Pi 管理器提取共用接口，接入 `cell.init`、申请及 ID 确认。沿用七项工具、`FILE_TOOL`、心跳和预览。覆盖协议不匹配、无工具不创建、白名单、计划审批、两个过时初始化快照竞争。运行 `npm --prefix "$P" run build && node --test "$P/dist/test/cell_run.test.js" "$P/dist/test/interaction.test.js"` 和 `"$PY" -m pytest -q "$T/test_pi_runtime_contract.py" "$T/test_pi_runtime_dispatch.py" "$T/test_task_executor.py"`。
- [ ] 1.3 （E1.2、E1.3、T1.2、T1.3、E3.1–E3.4、E4.1–E4.3）改造 Docker 管理器按话题重连，段末断开，保留工作区读写和结果、技能只读挂载。按段更新环境和经验，覆盖技能切换、默认隔离、挂载可见性、原始导入错误、本地模拟索引安装、离线包复用和外部移除重建。使用已有测试镜像运行 `npm --prefix "$P" run build && DATAAGENT_SANDBOX_TEST_IMAGE=oda-sandbox:test node --test "$P/dist/test/docker_sandbox.test.js"` 及 `"$PY" -m pytest -q "$T/test_sandbox_config.py" "$T/test_experience_injection.py" "$T/test_topic_files.py"`。
- [ ] 1.4 （E4.3、E5.1–E5.3）加入 `setsid` 和独立的进程组停止命令，覆盖停止、超时、组长先退、启动中取消、重复停止和 Pi 异常退出。替换段末强删，后端继续使用 Docker CLI 完成空闲扫描、话题及预览删除、清理重试和遗留组处置。核验两条 sleep 在 5 秒内消失、原 ID 可复用、活动实例不被扫。运行 `npm --prefix "$P" run build && node --test "$P/dist/test/sandbox_cancel.test.js"` 和 `"$PY" -m pytest -q "$T/test_sandbox_lifecycle.py" "$T/test_agent_drafts.py"`。更新 `runtime_cancel_smoke.py`，在隔离后端运行期间执行 `DATAAGENT_NODE_BIN="$(command -v node)" "$PY" "$T/runtime_cancel_smoke.py"`，结束后释放该端口。
- [ ] 1.5 （E3.6、E3.7）在主站当前话题工具完成及段末消息可见后刷新已打开面板，复用现有宿主文件接口、过滤、预览和下载。持续保持 SSE，核验 CSV 段内可见、段末显示回答所链接的文件、临时文件隐藏、切换话题不串数据。运行 `npm --prefix "$F" test -- --cache=false NL2SqlChatV2.spec.js nl2sqlTransport.spec.js deliverableFiles.spec.js`。
- [ ] 1.6 （E1.2、E3.1–E3.4、E3.6、E4.1–E4.3、E5.1）更新 Docker 部署与架构说明和 `runtime_http_smoke.py`。登录、建话题、`tasks/deliver-message`、接单、`sdk-events/stream`、终态与消息持久化逐项核对。覆盖 1+1、图表技能、`MCP_READ` 千行及元数据、上传、段内 CSV、跨段脚本、一分钟后导入离线包、等卡、外部移除和取消后复用。替换全局零容器断言，只检查和清理本次话题。运行 `DATAAGENT_NODE_BIN="$(command -v node)" "$PY" "$T/runtime_http_smoke.py"`，在本地主站核对面板。

## 2. PR1b 内网 E2B 与共享卷（E1、E3、E4、E5、T1、T10）

- [ ] 2.1 （E1.1、E1.3、T9）实现管理员配置和前端表单，覆盖旧配置默认值、缺模板或域名、非管理员拒绝、密钥省略保留、域名变更及日志脱敏。地址字段只提供 `domain`。更新 `docs/handbook/api.md`。运行 `"$PY" -m pytest -q "$T/test_admin_routes.py" "$T/test_skill_admin_service.py" "$T/test_skill_admin_store.py"` 和 `npm --prefix "$F" test -- --cache=false DataAgentConfig.spec.js`。
- [ ] 2.2 （E1.1–E1.3、T1.1–T1.3、T9、E4.1–E4.3、E5.1–E5.3）在 Pi 固定官方 npm `e2b` 并加入 E2B 管理器。模拟 SDK 和本地请求端核对 `X-API-KEY`、标准域名、现有模板、无助手和预检、七项工具的 stdin、分流、非零退出与组停止。验证 pip 原始错误及显式安装，模拟暂停、续期、实例 404、指定 409、其他错误和创建响应丢失后分页核查。验证 Pi 失联时保留租约、下一个正常执行段先核实旧进程组，且无重复创建及 E2B 空闲删除。后端接入按 ID 的 `httpx` REST 删除，覆盖指定域名与认证、204、404、其他错误和超时重试，以及暂停、迟到 ID 和未知 ID。断言段外清理不启动 Pi。运行 `npm --prefix "$P" run build && node --test "$P/dist/test/e2b_sandbox.test.js" "$P/dist/test/sandbox_cancel.test.js"` 和 `"$PY" -m pytest -q "$T/test_sandbox_lifecycle.py" "$T/test_pi_runtime_dispatch.py"`。
- [ ] 2.3 （T10、E1.3、E3.1、E3.5、E4.2）配置共享卷和话题根目录，在 Pi 的 E2B 管理器用一个函数适配内网创建参数。复用 PR1a 话题技能目录和租约内更新。模拟创建与重建，核对本话题 `workspace/` 读写、`skills/` 和 `results/` 只读、无存储凭据。验证两话题隔离、技能切换、挂载失败不执行命令。运行 `npm --prefix "$P" run build && node --test "$P/dist/test/e2b_sandbox.test.js"` 和 `"$PY" -m pytest -q "$T/test_sandbox_config.py" "$T/test_experience_injection.py"`。
- [ ] 2.4 （T10、E3.2–E3.4、E3.6、E3.7、E4.1、E4.2）沿用上传接口和 Pi 的 `results_dir`，直接写共享目录。验证无终端时保存输入不建实例，同段上传、MCP 大结果和审批恢复结果下一条命令可读，写入失败不返回成功路径。验证脚本跨段和重建后可读，实例不可达或已移除时面板、下载、分享和管理页仍只读宿主。运行 `npm --prefix "$P" run build && node --test "$P/dist/test/mcp_tools.test.js" "$P/dist/test/cell_run.test.js"` 和 `"$PY" -m pytest -q "$T/test_topic_files.py" "$T/test_topic_share.py" "$T/test_admin_routes.py"`。
- [ ] 2.5 （E1.1–E1.3、T1.1–T1.3、T9、T10、E3.1–E3.7、E4.1–E4.3、E5.1–E5.3）更新 `docker-entrypoint.sh`、启动预热、Compose 和 `runtime_container_smoke.py`。保留 Docker 挂载检查，用同一临时卷模拟 E2B 挂载，验证无 socket 启动和本地登录。用预置镜像运行 `"$PY" "$T/runtime_container_smoke.py"`、`docker compose -f deploy/docker-compose.yml config --quiet`。扩展 1.6 的夹具，运行 `DATAAGENT_SMOKE_SANDBOX=e2b_mock DATAAGENT_NODE_BIN="$(command -v node)" "$PY" "$T/runtime_http_smoke.py"`。核验两话题挂载隔离和只读权限。工具完成后保持执行段运行，核验主站立即预览、下载 CSV，段末按回答链接显示报告。移除模拟实例后再测试下载、分享、管理查看、重建读取脚本和段外按 ID 删除。
- [ ] 2.6 （T1.1、T1.2、T9、E4.1–E4.3 的实例行为、E5.1）编写默认跳过的 JS 集成测试。运行 `npm --prefix "$P" run build && node --test "$P/dist/test/sandbox_embed.test.js"`，确认未启用时零请求。可选实测只连已运行的 Lima `oda-e2b`，须已有解析到本机的 `api.<domain>` 和通配沙箱域名及可信 TLS，使用正确返回该沙箱域名的 Embed。仅从实验目录被 Git 忽略的 `spike/e2b/.secrets/sdk.env` 注入密钥，不输出或提交。核实已有模板来源（优先 `base`，不得基于 `oda-sandbox`），执行 `ODA_TEST_EMBED=1 ODA_TEST_DOMAIN="${EMBED_TEST_DOMAIN:?}" ODA_TEST_TEMPLATE_ID="${EXISTING_TEMPLATE_ID:?}" node --test "$P/dist/test/sandbox_embed.test.js"`。仅实查 SDK 和模板的命令输入输出、原始缺包错误、离线 wheel 与重连。开源 Embed 不验证内网子目录挂载，涉及挂载的场景单列实测状态。用独立命令验证实际 PGID、两条 sleep、组长先退、启动竞态、超时与断流，记录 5 秒目标及同 ID 再用。缺路由、模板等条件时逐项记录未运行。既有端口转发不等于标准域名路由，本任务不启停 VM 或服务。
- [ ] 2.7 （E1、T1、T9、T10、E3–E5）更新 `deploy/README.md`、双语 README、`docs/handbook/architecture.md`、操作手册和 AGENTS.md 中的段末规则。列出已有模板最低条件、pip 与网络、标准域名与 TLS、密钥、过期、共享卷挂载、宿主根目录与权限、可选自制模板、升级与回退。按 E3.1–E3.5 列出现场核对步骤。核对配置与链接，运行 `git diff --check` 和 `openspec validate sandbox-providers --strict`。

## 3. PR2 独立浏览器（E2，低优先级）

- [ ] 3.1 （E2.1–E2.3）在 PR1 合并后接入浏览器模板或镜像、五个工具、白名单和计划限制。核对 E2B 桌面控制的交互、正文读取与截图能力。未配置、未授权时不启动，浏览器首调不创建终端。更新管理与 API 手册。运行 `"$PY" -m pytest -q "$T/test_agent_profile_service.py" "$T/test_sandbox_browser.py"`、`npm --prefix "$P" run build && node --test "$P/dist/test/browser_tools.test.js"` 和 `npm --prefix "$F" test -- --cache=false AgentDetailView.spec.js DataAgentConfig.spec.js`。
- [ ] 3.2 （E2.1–E2.3、E5.3）实现本地浏览器和已有 E2B 桌面接入、受限访问与截图交付。用静态报表和模拟桌面验证输入点击、渲染正文、截图、已有及尚无终端两种路径、双实例复用与删除。拒绝未授权跳转、子资源和越界保存。更新部署手册。运行 `npm --prefix "$P" run build && node --test "$P/dist/test/browser_tools.test.js"` 和 `"$PY" -m pytest -q "$T/test_sandbox_browser.py" "$T/test_sandbox_lifecycle.py"`。
- [ ] 3.3 （E2.1、E2.2）在 HTTP 夹具投递截图提示并确认浏览器单独创建、主站能看到正确报表、随后终端能读截图。使用预置离线浏览器镜像，分别运行 `DATAAGENT_SMOKE_SANDBOX=docker "$PY" "$T/runtime_http_smoke.py"` 和 `DATAAGENT_SMOKE_SANDBOX=e2b_mock "$PY" "$T/runtime_http_smoke.py"`。

## 4. 验证与交付

每个 PR 列出所覆盖场景、对应测试、通过或未运行情况、失败详情、实际增量与验证环境。区分模拟、Embed 实测与内网挂载实测，截图留在仓库外。分 PR 交付前按上述边界拆出尚未实施的场景和任务，不能提前把 PR2 写入现行规范。各 PR 标记可评审前对当前变更依次执行 `openspec validate <id> --strict`、`openspec archive <id> --yes` 和 `openspec validate --all --strict`。

- [ ] 4.1 （E1–E5、T1、T9、T10）每个交付范围收尾时，在上述隔离环境各运行一次相关全量套件和构建，核对场景表及未跑原因。Pi 测试自带构建。
  - `npm --prefix "$P" test`
  - `DATAAGENT_TEST_MYSQL=1 DATAAGENT_SANDBOX_TEST_IMAGE=oda-sandbox:test "$PY" -m pytest -q`
  - `npm --prefix "$F" test -- --cache=false && npm --prefix "$F" run test:sdk-types && npm --prefix "$F" run build && npm --prefix "$F" run build:sdk && npm --prefix "$F" run build:widget`
  - `openspec validate <id> --strict`（拆分前 ID 为 `sandbox-providers`）
