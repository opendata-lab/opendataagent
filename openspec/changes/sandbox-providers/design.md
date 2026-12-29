# Design

## Context

基线 `3942a8d`。`dataagent-runtime-pi/src/sandbox/sandbox-tools.ts` 已实现七种工具的参数、文件操作、输出截断和结构化预览。`kernel/cell.ts` 还负责保存 MCP 大结果。后端 `core/task_executor.py` 每段启动新的 Pi 进程，`main.ts` 在该段结束后退出。文件面板、上传、删除话题和空闲清理都可能在没有 Pi 进程时发生。

本次按 2026-12-28 的第二次修订更新 E3、E5 和 T9。工具在实例中工作，用户侧文件入口统一读取宿主。参见[提案](proposal.md)、[话题沙箱](specs/conversation/topic-sandbox/spec.md)及[文件面板](specs/conversation/file-deliverables/spec.md)。

## Goals / Non-Goals

沿用现有 Pi 工具和 Docker 隔离，在两名后端工作进程共享 MySQL、话题目录和同一 Docker 守护进程或 E2B 项目的部署中复用实例。内网已有数百实例的并发能力，不建容量队列或限额调度器。沙箱的盘、暂停快照和包寿命归提供方管理。

## Decisions

### 1. 执行留在 Pi，使用官方 JavaScript SDK（E1、E3、E5）

| 方案 | 对现有调用路径的影响 |
|---|---|
| A，Pi 管理器，采用 | `docker-sandbox-manager.ts` 旁新增 `e2b-sandbox-manager.ts`。共享现有工具执行入口、命令输出处理、MCP 保存点和取消信号。执行段内完成文件复制，文件接口沿用宿主读取 |
| B，Python `SandboxService` | 搬迁执行路径需要跨 Pi 通道传递命令、标准输入、分流输出、背压与取消。段外按 ID 删除只需一个 HTTP 请求 |

保留 Docker 挂载可复用整个本地工具路径。Pi 已在可信后端运行，固定 npm `e2b` 版本，由执行段内的 Pi 使用唯一的 E2B SDK。FastAPI 文件请求不读取租约或启动 Node。段外删除由后端用现有 `httpx` 发标准 REST 请求。

- `cell.init.sandbox` 携带提供方、配置、已知 ID 和本段环境。内部协议两端一起升级至 v3。沿用已有请求确认模式，首次获准执行时 Pi 申请租约，后端回复最新 ID 或创建标识。已知 ID 消失时，先由后端在原租约中换发创建标识。Pi 将取得的 ID 报回并等确认才执行。初始化快照不授予创建权。心跳、`run.cancel` 和原有事件继续独立处理。控制帧、密钥及令牌不写入模型上下文、事件、诊断、任务快照或工具环境。
- 两个管理器共用 `execute(argv, {input, signal, timeoutMs, onData})` 和段末断开语义。保留白名单、技能所需 `read`、计划审批、现有 `FILE_TOOL` 与 JSON 标准输入。它是现有单次文件工具，直接以模板的 Python 运行，无需上传工具脚本、安装助手、握手或维护自定义来宾协议。
- E2B 使用 [commands.run](https://github.com/e2b-dev/E2B/blob/main/packages/js-sdk/src/sandbox/commands/index.ts) 的固定 `shell` 参数传递命令，模型数据不拼入控制脚本。后台句柄分流接收 stdout/stderr，`retainOutput: false`，有输入时发送并关闭 stdin，同时消费输出。普通非零退出保留退出码和错误。文件字节走 [SDK 文件接口](https://github.com/e2b-dev/E2B/blob/main/packages/js-sdk/src/sandbox/filesystem/index.ts)。七项工具不需要 PTY。

### 2. 部署设置和已有模板（E1、T1、E4）

沿用管理员 `GET/PUT /api/v1/nl2sql-admin/settings`、`da_agent_settings.raw_json` 和 `DataAgentConfig` 表单。独立的 `sandbox` 配置与模型 `provider_id` 分开，旧记录默认 `provider=docker`。缺配置或请求失败明确报错，绝不转到宿主或另一个提供方。

| 配置 | 用法 |
|---|---|
| `docker_idle_seconds` | 建议 900 秒。镜像、资源限制及网络开关沿用现有部署设置 |
| `provider=e2b`、`terminal_template_id` | 指定内网现有 Python 模板 ID，直接传给 `Sandbox.create` |
| `domain` | T9 唯一地址配置，必填内网域名，使用 `https://api.<domain>` 与 `https://<port>-<sandboxID>.<domain>`。设置页只接受域名。部署核对 DNS、TLS 和沙箱返回域名 |
| `api_key` | 由 [SDK 客户端](https://github.com/e2b-dev/E2B/blob/main/packages/js-sdk/src/api/index.ts) 和后端删除请求发送 `X-API-KEY`。只写，省略保留，响应只给 `api_key_set`。域名改变需重新输入，密钥不进命令行和租约 |
| `timeout_seconds`、`auto_pause` | 按现场设置到期行为，显式换算为 SDK 毫秒。运行期间按需 `setTimeout`，暂停后由 `connect` 恢复。空闲时不保活 |
| `browser_template_id`（PR2） | 独立桌面模板，未配时不注册浏览器工具，Docker 对应独立浏览器镜像 |

[JS 连接配置](https://github.com/e2b-dev/E2B/blob/main/packages/js-sdk/src/connectionConfig.ts) 从 `domain` 派生 API 地址，沙箱请求使用服务返回的沙箱域名构建主机名。锁版本时核对两条请求路径及重试参数，清除部署中的 `E2B_API_URL`、`E2B_SANDBOX_URL`、`E2B_DEBUG` 等会覆盖标准路由的环境配置。不提供 `apiUrl` 或 `sandboxUrl` 设置。

已有模板需 Linux、可按名指定的非 root 用户（在 Embed 验证 `user`、UID 1000）、可写 HOME 和工作区、Python 3、pip、Bash、`setsid`、`sha256sum`、`fd`、`rg`，并支持下述进程组核查。核对解释器实际位置，设置 `DATAAGENT_PYTHON_BIN`。确保 `/mnt/workspace`、`/mnt/results`、`/opt/skills` 可用，必要时在新实例中用模板允许的固定目录初始化操作准备路径。工具始终以非特权用户执行，不创建额外账号。手册列出核对命令和可选自制模板，不要求改造已有模板或预装全部技能依赖。

内网 E2B 已可达 pip 源。沿用 `sandbox_config.pip_env`，把 `DATAAGENT_SANDBOX_PIP_INDEX_URL` 和 `DATAAGENT_SANDBOX_PIP_TRUSTED_HOST` 映射给工具。Docker 默认断网，保留显式联网配置。两端缺包均原样返回导入错误，由模型决定是否调用 `"$DATAAGENT_PYTHON_BIN" -m pip install --user <包名>`，不自动安装或重试。Docker 保留现有用户包路径，E2B 使用模板用户环境。

### 3. 一条租约与两名工作进程（E4、E5）

Alembic 新增 `da_topic_sandbox_lease`，主键 `(topic_id, capability)`。保存提供方、`sandbox_id`（可空）、`creation_id`、`owner_run_id`、租期、最后使用时间和状态。一个执行段首次使用该能力时才申请，段内复用同一连接。无工具的段不创建实例。

1. 短事务锁定话题及对应租约，检查话题仍存在。用本段唯一 `run_id` 占用，按需生成并先提交创建 UUID。对手在剩余预算内重读，不能依据旧的 `cell.init` 新建。外部调用期间不持数据库锁。后端按活动段续租，写 ID、提交交付物及释放时核对所有者。过期接管前核实旧命令已停，无法确认时报告待核实。
2. 优先重连。Docker 用创建 UUID 派生现有格式的唯一容器名并核对实例，E2B 用 [Sandbox.connect](https://github.com/e2b-dev/E2B/blob/main/packages/js-sdk/src/sandbox/index.ts)。只有 Docker 确认不存在、实例级 404 或明确的 409 `is being killed` 才允许按新 UUID 重建。鉴权、其他冲突、文件 404 或超时不触发重建。不重放中断的用户命令。
3. Embed 0.32 实测相同 `Idempotency-Key` 可创建两次。创建设 `retries: 0`，元数据写创建 UUID 和能力。响应丢失时保留创建中记录，按原标识分页列出运行及暂停实例，唯一匹配才接管。结果暂空、查询失败或不唯一时明确报错并保留核查依据，不能盲目重发。Docker 用确定名称核对。
4. 段结束、等卡、取消或失败后释放占用，保留实例 ID。Docker 使用持续等待的主进程，去掉按段时长的 `sleep` 和 `close/remove_segment_sandbox` 强删。后端周期扫描仅认领到期且未占用的 Docker 行，复核后按 ID 移除。E2B 无应用侧空闲销毁。
5. 普通删除和调试预览批删在话题删除事务内标记所属租约删除中。提交后按 ID 销毁，包括暂停实例。Docker 沿用后端 Docker CLI 清理。E2B 由后端用 `httpx` 向 `DELETE https://api.<domain>/sandboxes/{id}` 发送 `X-API-KEY`，仅 204、404 视为完成，其余响应或请求超时保留删除标记供现有清理重试。不跟随重定向，不重连暂停实例。接口及 404 处理见 [SDK 控制面删除实现](https://github.com/e2b-dev/E2B/blob/main/packages/js-sdk/src/sandbox/sandboxApi.ts)。
6. Pi 返回迟到的 ID 时只交清理，拒绝迟到写入。创建响应不明时由仍在执行段内的 Pi 按创建 UUID 核查。若 Pi 已退出且 ID 未知，保留删除标记和脱敏创建 UUID 供运维核对，由提供方处理到期，记录为尚未确认清理。已知 ID 才能从段外发删除请求。切换部署前应清理旧项目的实例。

### 4. 文件读写与交付（E3、E4）

**Docker。** 保留 `sandbox_config.py` 挂载源翻译、`/mnt/workspace` 可写绑定、`/mnt/results` 和技能只读绑定。无需传文件或改用内存工作区。保持默认无网络、部署 UID/GID 1000、只读根、丢弃全部能力、`no-new-privileges`、资源限制及既有 `/tmp` 临时空间。本地开发继续使用当前非 root UID/GID。问题、计划和 SQL 限制按次传给 `docker exec`，避免沿用首次问题。容器挂载不能逐段更换，故将本话题启用的技能和本段经验放在宿主工作区外的稳定目录，整体只读绑定为 `/opt/skills`，在租约内更新目录内容。不得挂载所有未授权技能或继续引用已删除的 `injection-<run_id>`。

**E2B。** 终端工具直接操作实例。Pi 根据可信话题 ID 取得相应的宿主工作区和租约，在该执行段内使用 SDK 传送必要文件。

| 时机 | 行为 |
|---|---|
| 尚无终端 | 上传沿用 `save_upload` 命名和限额，成功时文件已在宿主。Pi 用 `saveResult` 保存大结果原件。这两项都不触发实例创建。首次创建终端带入用户上传、历史结果及宿主已有的可见文件，包括已交付结果和 Fork 带入的文件，排除隐藏内部目录 |
| 下一次用终端 | Pi 在命令执行前将本话题 `uploads/` 中实例缺少或字节不同的宿主上传写入实例，跳过已有的相同副本。这一步也覆盖创建期间完成的上传。仅检查启用的技能摘要，更新经验并移除停用根。保留 `SKILLS_ROOT_DIR`、`DATAAGENT_ENABLED_SKILL_ROOTS` 和技能执行约定。重连不覆盖实例其他工作目录 |
| 保存大结果 | Pi 将 MCP、折叠大输出及审批恢复结果写到已存在实例的 `/mnt/results/`，完成后才返回该实例可读的路径。尚无实例时暂存在宿主，在首次执行终端工具前带入。传输失败时报告错误，禁止带着缺失输入执行读取命令 |
| 每次工具调用后 | 在发出对应 `tool.completed` 之前复制 `output/` 新增或变化的文件。正常与错误结果均走这一检查，审批恢复显式发出的工具事件也走同一检查。段内将复制串行化 |
| 段末 | 从本段助手正文提取工作区相对 Markdown 链接，在发出段终态、断开、释放租约及 `task_coordinator.py` 汇总附件前保存这些文件。只检查链接命中的路径，不扫描其所在目录。使用本段实际生成的助手文本，排除历史回答、用户文本和工具输出 |

保存大结果或交付物时，Pi 优先使用本段已有连接。若本段还未用终端，则经现有租约流程仅接入已知实例，覆盖本段没有终端命令但回答引用之前生成文件的情况。没有实例或确认实例已消失时，仅保留宿主内容，此路径不创建实例。无工具、无有效文件引用的纯文本段无需连接。

逐工具保存和段末链接保存复用同一个有界复制函数。每次最多检查 200 个文件、复制 100 MiB，并受执行段剩余时间约束。数值参考 `topic_share.py`，独立于原上传与分享校验。比较宿主与实例内容摘要（实例用固定 `sha256sum` 命令），同名同大小修改也能识别。用 SDK 下载变化文件，实际字节超限即中止，核对摘要后逐文件原子替换。两侧拒绝隐藏、越界、任何路径组件含符号链接和特殊文件。提交前核对租约所有者及话题删除状态，临时文件清理不重建已删目录。超限或失败明确报告未保存项并保留旧文件。沿用已保存副本，不传播实例内删除。

段末链接与 `deliverableFiles.js` 的正文规则对齐。按 Markdown 语法识别实际链接，规范化 `./`、百分号编码、查询与片段，忽略代码、外部 URL、绝对路径、页内锚点及解码后越界或隐藏的路径。对链接去重，已保存且内容相同的文件跳过。合法链接指向的文件两侧均缺失或复制失败时报告。以前端相同的链接样例验证 Pi 解析。

面板在 `NL2SqlChatV2.vue` 的 `conversationTransportFactory` 包装 `streamEvents`，观察当前话题 `tool.completed` 后合并触发已打开面板的 `refreshArtifacts()`，在段状态及新消息可见后再刷新一次。保留 `artifactListSequence`、话题检查、交付物过滤、预览组件及原下载响应头。面板、下载和管理页继续走现有宿主文件接口。分享仍按现行规则从宿主工作区制作独立快照，继续使用相同交付物过滤。

### 5. 进程组停止与时间预算（E5）

不用自定义来宾助手。原 envd 实验中仅杀 shell PID 留下两个 sleep。Embed 上已验证的是助手调用 `killpg`，尚未验证下述两次原生命令方案。

1. 两端执行前生成操作标识，与本段关联。用 `setsid --wait` 启动固定 Bash 引导命令，在新会话内先输出带该标识的实际组长 PID，再 `exec` 原 argv。Pi 消费并剥离首行，保留工具 stdin 与输出。不能把 SDK 句柄 PID 当作 PGID。按标识登记活动组，启动中收到停止则禁止尚未发出的启动，已发出的等取得组号立即停止。
2. 取消或到期通过另一次独立 `docker exec` 或 `commands.run` 核对实例、操作标识和组身份，向整个负 PGID 发 TERM，最多等 1 秒，再向存活组发 KILL，核实无存活成员。用 `/proc` 核对运行标识与所属进程组，组长先退时仍检查子进程。重复停止无副作用。不能仅关闭输出流或调用单 PID 的 `kill`。不承诺处理故意脱离该组的新会话。
3. 后端发送 `run.cancel` 后给 Pi 有界的停止确认时间，5 秒停止目标包含信号及核实耗时，确认后才关闭执行段。Pi 意外退出或未确认时，Docker 仍可用后端 Docker CLI 按实例及 `run_id` 查找和停止遗留组。E2B 保留待核查租约并报告未确认停止。下一个正常 Pi 执行段在接管前先核实并停止旧组，或确认实例已消失再重建。执行命令继承唯一运行标识，恢复不依赖工作区 PID 文件。现有 Embed 模板须实测 `setsid`、信号权限、并行第二命令、父进程先退、启动竞态、断流及原 ID 再用。

保持 `config.py` 默认任务 1,800 秒、空闲 300 秒、命令 600 秒、SQL 读 300 秒和写 60 秒。`task_executor.py` 扣除已用段及子任务时间，等待卡片不计。申请、连接、执行和交付共用剩余预算，SDK 请求、流与命令显式设限，停止核实有独立短清理期限，不延长模型运行。沙箱到期和租约续期不改变任务预算。Nginx 示例读写 1,860 秒高于任务上限，前端 `fetch` 通过 `AbortSignal` 消费 `sdk-events/stream`，停止走任务取消接口，无需变更代理或 axios。

### 6. 独立浏览器（E2，PR1 合并后）

Pi 注册打开、截图、点击、输入和读正文五项工具，沿用白名单和计划限制。首调仅申请 `browser` 租约。E2B 优先使用已有桌面模板及桌面控制，先核实页面正文读取能力，不能把截图当正文。Docker 使用独立浏览器镜像和本地浏览器自动化。只允许批准的内网报表及其资源，限制重定向和出口，不向外发布控制端口。Embed 0.32 的 envd 0.10 拒绝 `expose_localhost_ports=false`，不得依赖该选项。

截图只写入话题 `output/`。已有 E2B 终端时，Pi 将截图写入该实例，在截图工具完成前按相同规则保存到宿主。没有终端时由浏览器返回截图直接写入宿主 `output/`，下一次新建终端带入。不因截图启动终端。两类 ID 独立复用，删除时一并清理。

### 7. 规模

| 范围 | 新增生产行 | 新增测试行 |
|---|---:|---:|
| PR1a，Pi 接口、Docker 复用、组停止 | 180–220 | 80–110 |
| PR1a，租约迁移、占用、回收与删除 | 200–240 | 80–110 |
| PR1b，E2B 管理器、创建核查和 REST 删除 | 215–255 | 90–120 |
| PR1b，输入、逐工具保存及段末链接交付 | 215–255 | 100–140 |
| PR1b，管理配置和部署 | 125–150 | 45–65 |
| **PR1 合计** | **935–1,120** | **395–545** |
| **PR2 浏览器** | **450–650** | **150–230** |

按新增行估算，文档与删除另计。PR1 按本地复用和远端接入两部分顺序评审。复用宿主文件接口省去段外 Node 启动、远程文件响应及分享文件接入。逐工具保存和段末链接保存共用复制逻辑。

## Risks / Trade-offs

- 实例意外丢失可能丢掉未交付内容。提示用户把长期需要的结果放入 `output/` 或在回答中链接，明确报告保存失败。临时脚本跨段读取以原实例尚在为前提。
- 逐工具复制增加有交付物的工具延迟。比较限定范围内的摘要，只传变化文件并计入任务预算。用实际锁定的 JS SDK 核对标准域名路由、错误分类、标准输入与停止。
- 创建响应长期不明可能阻塞该话题。给出脱敏创建标识供运维核查，优先避免重复创建。

## Migration Plan

1. 备份设置并执行 Alembic，匹配发布后端、Pi 和前端。旧记录沿用 Docker，无旧实例导入。保留挂载发现，延后到 Docker 路径，去掉 `main.py` 与入口脚本对纯 E2B 部署的强制 Docker 检查。E2B 部署无需 Docker socket。
2. 已有话题保留宿主目录。切回旧版本时停止接单、等待当前段收尾，按租约核对和清理本部署实例，恢复旧服务与设置，确认无待清理行再回退迁移。保留已保存的文件。

## Open Questions

- 现场 Python 模板的解释器、命令集、用户、目录权限及组信号行为能否满足以上要求？
- 内网 envd 版本、标准域名的 DNS/TLS、最长运行时长及暂停策略是什么？
- 单次保存 200 个文件、100 MiB，停止 5 秒和 Docker 空闲 900 秒是否适合现场数据？
- 桌面模板提供哪些页面控制和正文读取接口，允许访问哪些报表目标？
