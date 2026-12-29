# Design

## Context

基线 `3942a8d`。后端 `core/task_executor.py` 每段重建环境，`core/sandbox_config.py` 把本地路径翻译为 Docker 挂载源。Pi 的 `src/kernel/cell.ts` 在结束时关闭容器，异常退出由 `core/pi_runtime.py` 再清理。Redis 按任务 ID 分配执行权，无法串行化同话题的两个任务。用户上传和 Pi 保存的原始结果都先落宿主，面板也从宿主读取。

2026-12-27 本地验证给出了两个约束。原版 envd 0.14 在 UID 1000、丢弃全部能力时启动子进程报 `EPERM`，单独杀 shell 会留下两个 sleep。Lima 上的 Embed 0.32.0（envd 0.10.0、Python SDK 2.68.1）验证了标准流、进程组取消和暂停恢复，但助手实验用的是自制模板；已有模板满足 T1 仍须单独验证。见[提案](proposal.md)、[沙箱验收](specs/conversation/topic-sandbox/spec.md)和[面板验收](specs/conversation/file-deliverables/spec.md)。

## Goals / Non-Goals

让一个后端服务在两种提供方上执行同一套操作，独立于 Pi 进程寿命。两个工作进程共享 MySQL、同一宿主话题根、技能源及同一 Docker 守护进程或 E2B 项目。只处理单话题串行写入，不实现分布式文件系统、常驻通用执行服务或模板构建平台。

## Decisions

### 1. 调用边界（E1、E3、E5）

沿用 Pi 的工具定义、白名单、启用技能时的 `read`、计划审批、心跳、预览截断、结构化输出及结果折叠。将后端 `pi_runtime.py` 与 Pi `protocol/frames.ts` 的内部协议同时从 2 升到 3，版本不符立即失败。移除 `cell.init.sandbox` 中的 Docker 信息及挂载源，保留宿主 `results_dir` 供 Pi 落盘，传递已授权工具和技能的来宾路径。模型参数不能指定提供方、话题、宿主地址、进程号或身份。

- Pi 通过现有双向 NDJSON 通道发 `sandbox.call(request_id, tool, args)`、`sandbox.cancel(request_id)`、`sandbox.result_ready(request_id, result_ref, format)`。后端返回 `sandbox.chunk(request_id, source, data)` 和唯一的 `sandbox.done(request_id, exit_code, error)`。保存通知也等确认，凭引用在本话题结果目录解析文件，拒绝任意路径。
- 后端按当前段关联请求，复核工具权限和计划状态。用独立异步任务处理调用、串行发送响应，读循环继续处理取消、心跳及原有 `operation.result/saved`。分块写入有背压，错误或断开清掉待响应项。文件提交后才能返回工具完成。正常非零退出保留工具错误，协议、存储和同步错误标明失败阶段并阻止继续使用不完整结果。
- `SandboxService` 持有段上下文，提供 `execute/cancel/publishHostFile/endSegment`。它调用租约、同步器和同一个助手客户端。提供方只负责 `create(spec, creation_id)`、`connect(id)`、`lookup(creation_id)`、`renew(id, seconds)`、`destroy(id)` 和 `openHelper(handle, role, digest)`。最后一项返回可读写、可等待退出的标准流会话，含各自的助手准备动作。模型、MCP 以及 E2B 的 API 密钥和 envd 令牌均留在控制面，E2B 密钥也不传给 Pi。清理 Pi 默认继承的 `E2B_*` 环境，禁止智能体注入控制字段。

### 2. 助手协议与启动（E1、T1、E5）

每批操作启动一个短命 Python 助手，避免常驻监听端口。助手与 Pi 的协议独立演进。固定绝对路径、隔离导入（`python3 -I -u`），工作目录和角色由提供方决定。启动返回 `ready(v=1,digest,role)`，核对版本和内容摘要后才发送数据。每行一个 UTF-8 JSON 对象，含 `v,id,op`，行上限 64 KiB。文件、命令参数正文、标准输出和错误按序分块，原始块最多 32 KiB，Base64 编码，分流标记、序号、长度和结束摘要用于校验。按换行重组任意拆包，逐块读写，限制队列，拒绝超长行、错号、未知版本、提前 EOF 和缺尾帧。助手诊断走独立 stderr，不混入子进程结果。

| 操作 | 调用与响应 |
|---|---|
| `manifest / put / get / remove` | 指定固定根枚举和相对路径。清单分页，文件批量传输，校验后逐文件替换。删除只接受同步器确认的旧条目 |
| `exec` | `bash -o pipefail -c` 或七项工具中其余六项的固定文件操作，保留分页、唯一匹配编辑、查找与搜索语义。返回 `started`、零到多个 `chunk` 和一个 `done`，包含退出码或失败原因 |
| `cancel` | 只匹配本会话的活动操作 ID，重复请求无副作用。先登记已取消，防止启动竞态。确认组退出再回终帧 |
| `browser`（PR2） | 限浏览器角色的固定动作、文本和截图字节，共用分块、错误与取消 |

工具子进程 stdin 与协议隔离，显式传参或关闭。助手以 `start_new_session=True` 启动子进程，独立读取控制帧并排空两路输出。取消、控制流丢失或来宾本地单调时钟到期时，对记录的进程组发 TERM，最多等 1 秒，再向仍在的组发 KILL，回收并确认无存活成员，即便 shell 先退出。不得把 SDK 杀单一 PID、关闭管道或 Pi 退出视为成功。失联时由后端重连核实该操作的助手和组身份，无法确认则隔离租约，禁止执行下一条命令或回传未稳定数据。目标为正常可达环境下 5 秒内清零，覆盖后端轮询和升级信号。范围限该进程组，不承诺清除另建会话的进程。

**Docker。** 后端用参数数组执行 `docker run -d --rm --init --pull=never` 和 `docker exec -i -u`。保留默认 `--network=none`、`--user 1000:1000`、`--read-only`、`--cap-drop=ALL`、`no-new-privileges`、内存与交换上限、CPU、PID 和受限临时目录。使用受限、指定属主的实例私有 tmpfs 存工作区、结果、技能和包，不挂宿主目录。镜像内置同源助手，容器等待空闲回收，取消按段固定时长的 sleep。工具 UID 1000，技能和结果根由另一非特权发布身份持有，工具只读，父目录不可替换。发布身份仅能运行固定文件操作。无需本地 envd 或额外能力。

**E2B。** 后端固定 `e2b==2.68.1`，用 `AsyncSandbox.create(template=..., metadata=..., retries=0, ...)`。每个新实例通过 SDK `files.write` 上传同一助手至工具用户不可改写的专用目录，安全初始化目录和权限后按内容摘要命名。按实例 ID 与摘要复用，重连先核对，缺失或版本变化才重新上传。只允许受信的固定初始化操作设置目录属主，命令始终由指定非特权用户执行。使用 `commands.run` 的固定解释器参数、显式用户、`background=True, stdin=True, retain_output=False`，并发消费异步句柄并用 `send_stdin` 写帧。启动、流、清理分别设有限期限。SDK 文件接口仅引导助手，后续同步不另写一套。

### 3. 管理配置和已有模板（E1、T1、E2）

在现有管理员 `GET/PUT /api/v1/nl2sql-admin/settings` 和设置页添加独立的 `sandbox` 对象，贯通 `models/schemas.py`、`skill_admin_service.py`、`skill_admin_store.py` 对 `da_agent_settings.raw_json` 的归一化、合并和回读。与模型 `provider_id` 分离。工作进程按段从存储读取，读取失败不可静默改用 Docker。

| 字段 | 约束 |
|---|---|
| `provider`、`docker_idle_seconds` | 旧记录缺省 `docker`，也可选 `e2b`。Docker 空闲默认 900 秒。沿用部署的镜像、资源限制及显式网络开关，默认断网，保留既有显式 bridge/host 设置 |
| `api_url`、`domain`、`sandbox_url` | E2B 明确指定自建 API 和代理路由，域名用于通配 DNS，显式代理地址用于头路由。禁止隐式公有云默认值 |
| `api_key`、`api_key_set` | 密钥只写，后端受保护保存，省略时保留，响应仅给布尔标记。更换服务地址须重填密钥。日志、错误、任务快照、租约和来宾环境均不保存明文 |
| `terminal_template_id`、`timeout_seconds`、`auto_pause` | E2B 必填终端模板，正数超时，建议 900 秒。默认由服务到期结束，启用暂停时传 `lifecycle={on_timeout: "pause", auto_resume: false}`，按需 `connect` |
| `browser_template_id`（PR2） | E2B 浏览器单独指定已有模板，Docker 使用部署指定的浏览器镜像。未配浏览器或缺少受限出口时不注册该能力，不影响终端 |

部署文档给运维的核对清单如下。

- 已有 Linux 模板具备可用 `python3` 和 pip、可按名选择的非 root `user`（UID 1000）、可写 HOME、工作区、私有包目录和临时空间。允许后端初始化受保护助手、只读技能和结果目录，工具不能提权、改写这些目录或读取控制面密钥。无需预装助手或设置固定 sleep。
- 终端提供 Bash，`find` 和 `grep` 分别需要 `fd` 和 `rg`。浏览器模板提供 Chromium 与 Playwright。运维可另从 `oda-sandbox` 制作模板，DataAgent 不负责构建。Docker 保留 `requirements-sandbox.txt` 的镜像预装，已有 E2B 模板无需提前包含这些包。
- **运行时缺包。** 按 2026-12-28 更新后的 T1，两端均不做技能包预检，不在助手中自动 pip 或重试。助手仅依赖标准库，隔离导入只用于助手本身。工具使用实际的 `DATAAGENT_PYTHON_BIN`，允许读取实例私有用户包。导入失败把原始 stderr 和退出码返回给模型，属于普通命令失败。提示词说明当前网络策略及可用的 pip 安装方式，不暴露密钥。允许联网时模型可用 `"$DATAAGENT_PYTHON_BIN" -m pip install --user <包名>`，安装计入本次工具调用和任务预算。
- 核对后端可达 API 与 client-proxy。两端沿用 `DATAAGENT_SANDBOX_NETWORK_ENABLED`，默认断网（E2B 设 `allow_internet_access=False`），显式开启后 E2B 仍受现场出口策略限制，Docker 网络模式不传给 E2B。复用 `sandbox_config.pip_env`，将 `DATAAGENT_SANDBOX_PIP_INDEX_URL`、`DATAAGENT_SANDBOX_PIP_TRUSTED_HOST` 映射到工具环境，运维从模板实际出口确认内网源可达。头路由只适用于 IP、localhost 或 `sandbox.<domain>`，其他主机名需 `{port}-{id}.{domain}` 通配 DNS。Embed 单机需 Linux/KVM。现场确认版本、密钥范围、暂停与限额，默认最长 1 小时、并发 10，超限由运维按 Embed 手册调整并等待缓存生效。不得把本地调高后的数值当作内网保证。

### 4. 租约、重连和回收（E4、E5）

Alembic 新建 `da_topic_sandbox_lease`，主键 `(topic_id, capability)`，能力为 `terminal` 或 `browser`。保存提供方、无密钥配置指纹、`creation_id`、可空 `sandbox_id`、`generation`、状态、操作 ID、拥有者与续约期限、Docker 空闲到期时间及助手摘要。状态区分创建中、可用、待核实和删除中。删除话题时保留待清理行，不能通过外键级联抹掉唯一的外部实例线索。

1. **先占用再调用。** 短事务锁话题行，再按固定顺序读两类租约。检查话题存在、任务仍有效且没有其他工作区写者。持久化本次操作所有权、代次及首次创建 UUID，提交后才调用外部接口。竞争者在剩余预算内等候并重读。操作从推送到回传独占写权，跨进程续约；不跨网络调用持有数据库锁。每次提交实例、发布文件和释放时复核话题、代次与操作 ID。过期接管先增加代次并核实旧操作停止，旧拥有者失去续约立即取消，禁止仅凭租约过期再创建。
2. **处理创建结果不明。** Docker 以 UUID 确定唯一容器名并核查标签。E2B 创建元数据写入部署标识、能力和 UUID，禁用 SDK 自动重试。Embed 0.32 相同 `Idempotency-Key` 实测创建两个 ID。丢回复、进程重启或创建中被取消时，根据原 UUID 用 `AsyncSandbox.list` 按元数据查全分页，包括运行和暂停实例。唯一匹配则接管，若话题已删则清理；暂时零条、查询失败或多条均保持待核实，有限等待后显式报错。后续请求先复查，只有明确未创建或已消失才允许新建。暂停可能无限保留，不能靠本地超时推断不存在。
3. **按需重连。** 下一段第一次调用才连接已有 ID，E2B 的 `connect` 同时恢复暂停实例。仅实例级 404 或明确的 409 `is being killed` 视为已消失，Docker 需确认目标不存在。其他 409、鉴权、网络和服务错误原样分类返回。新建后先从宿主重建工作副本，执行中断不自动重放用户命令。配置指纹变动不把旧 ID 交给新服务；变更提供方、地址或模板前先核实并排空受影响的旧租约，未清理时拒绝切换并说明原因。密钥轮换须保持原项目可达。
4. **断开与空闲。** 工具执行期间后端独立续约，E2B 按配置在到期前刷新运行超时，完成后回到提供方超时策略。段退出和卡片等待释放操作权及句柄，保留 ID。只对 Docker 在后端启动和周期扫描时复核空闲到期、无活动操作及代次，抢占删除权后按 ID 移除。E2B 没有应用侧空闲删除、定时唤醒或空闲保活。
5. **话题删除。** `topic_task_store.delete_topic` 与 `agent_draft_service.delete` 的预览批删均在删除事务中标记两类租约删除中并递增代次。提交后停止活动操作、按原 ID 销毁，未返回的创建按 UUID 追查。迟到响应只用于清理。删除失败保留行，由同一后台扫描重试，确认消失再移除行。仅话题删除和 Docker 空闲回收主动销毁。禁止迟到操作重建宿主目录。

### 5. 文件与可见性（E3、E4）

| 数据 | 写入和同步规则 |
|---|---|
| `workspace/` ↔ `/mnt/workspace` | 宿主是基准。首次、重连及下一次调用前对比清单，先推宿主新增、修改及删除，清掉未提交的来宾差异。保存推送后基线，每次工具结束且进程组稳定后比较并回传，包括非零退出及已确认停止的调用 |
| `uploads/`、`results/` → `/mnt/workspace/uploads/`、`/mnt/results/` | 宿主单写。挂接 `save_upload`、Pi `saveResult`（含审批恢复和折叠）、终端输出关闭并确定保留之后的通知。先在宿主临时文件完成写入再原子发布，只推完整文件。已有运行终端立即推送，占用时排到写者之后，下一次执行前必须补齐。无实例或已暂停时不创建、不唤醒，依靠下次对账补齐 |
| 技能与经验 → `/opt/skills` | 按目录相对路径与内容摘要只推本段启用的根，按实例缓存，更新注入并撤掉停用目录。沿用 `SKILLS_ROOT_DIR`、`DATAAGENT_ENABLED_SKILL_ROOTS` 和原技能调用契约。每次重设问题、计划状态、时区、SQL 限制和允许的环境变量，过滤凭据和含认证的包索引 |
| 私有环境 | `PYTHONUSERBASE`、对应的 `PATH`、pip 缓存移至工作区外。排除旧 `.dataagent/python`、缓存、会话内部目录及临时文件。已有目录不删除、不迁移，也不从中加载包 |

清单用规范相对路径、字节数和纳秒修改时间，时间精度不足或同大小保留时间时用内容摘要消歧。只下载新增和变化的普通文件，删除仅限基线内可写且宿主未变化的条目。上传、新截图及较新的宿主版本优先。通知丢失时按实存清单恢复，不把上轮失败的来宾副本反向提升为基准。

两侧对根目录持有目录描述符，逐级禁止跟随链接，拒绝绝对路径、父目录、符号链接、特殊文件及跨根访问。来宾返回的路径始终视为不可信。建议每文件 32 MiB、每次同步合计 128 MiB、每份清单 4,096 项，按解码后实际字节和声明长度双重校验。保留现有上传限制（默认 20 MiB），与工具内联预览和分享配额分开。超限、中断或校验失败停止同步并报告路径与原因。先暂存，提交时短锁复核写权及宿主基线，逐文件原子替换，失败清除暂存，不承诺跨文件事务。

主站 `NL2SqlChatV2.vue` 在现有 `conversationTransportFactory` 包装 `streamEvents`，观察当前话题的 `tool.completed` 后合并触发已打开面板的 `refreshArtifacts()`。保持 `artifactListSequence` 和话题切换检查，继续用 `filterDeliverableFiles`。这复用既有 SSE 和文件列表，无需增加轮询或另一条事件流。

### 6. 超时链（E1、E4、E5）

保持 `config.py` 的任务总预算 1,800 秒、运行空闲 300 秒、命令 600 秒、SQL 读 300 秒与写 60 秒默认值。沿用 `task_executor.py` 扣除先前执行段和子任务耗时，等卡不计时。占用、创建、握手、同步、执行都消耗剩余预算。子进程截止时间取剩余额度与命令限制较小者，SQL 受自身及剩余预算约束。提供方请求超时和助手流期限显式传入，预留有限取消清理时间，不能误用 SDK 默认 60 秒截断长命令。实例空闲期、租约续期均不能延长任务。

Pi 工具心跳保持 15 秒，后端每秒轮询取消。总超时、空闲超时、用户停止和 Pi 丢失直接触发后端取消，不等 Pi 的 2 秒退出宽限结束。即使 Pi 先退出，后端仍完成进程组核实和必要的回传，再按原语义保存取消或超时终态。清理无法确认时明确报错并隔离，禁止伪报成功。Nginx 示例读写超时均为 1,860 秒，高于默认总预算，现场也须满足该关系。前端 `src/api/nl2sql.js` 用 `fetch` 和 `AbortSignal` 读取 `/sdk-events/stream`，停止走任务取消接口。无需改 axios、代理或预算档位。

### 7. 浏览器（E2）

PR2 在 Pi 和 `agent_profile_service.py`、`AgentDetailView.vue` 的工具选择中加入 `browser_open`、`browser_screenshot`、`browser_click`、`browser_type`、`browser_text`，沿用现有白名单和计划限制，计划未批准前禁止点击、输入和写截图。只申请 `browser` 租约。浏览器镜像或已有模板在独立实例内运行 Chromium，助手通过仅回环可用的 CDP 连接同一页面，动作结束保留页面。只传本次参数，禁止挂载或全量推送工作区、结果和技能。截图分块返回，后端分配或验证 `output/` 下路径，沿用写权、大小限制及原子发布，下次终端调用前可见。

浏览器单独接入运维限定的内网报表代理，Docker 使用只通代理的隔离网络，E2B 用受限出口，禁止直连、元数据地址及未批准的重定向和子资源。CDP 不发布端口。E2B 设 `network.allow_public_traffic=false` 并限制 client-proxy 访问范围。Embed 0.32 的 envd 0.10 拒绝 `expose_localhost_ports=false`，不得依赖此开关。验收从外部验证 CDP 不可达，无法保证隔离时不启用浏览器。

### 8. 评审与规模

| 评审范围 | 新增生产行 | 新增测试行 |
|---|---:|---:|
| PR1a 共用助手、Pi 通道、Docker 和镜像 | 500–650 | 150–210 |
| PR1a 租约、停止、回收、文件同步及面板 | 650–800 | 200–290 |
| PR1b E2B、已有模板、管理配置及部署接入 | 450–650 | 150–250 |
| **PR1 合计** | **1,600–2,100** | **500–750** |
| **PR2 浏览器工具、模板接入、出口和截图** | **450–700** | **150–250** |

估算不抵扣删除量，文档另计。建议 PR1 分为 1a、1b 顺序评审，先在默认路径验证同步、租约和取消，再独立核对 SDK、模板与密钥。两部分共用一个接口和测试矩阵，一次交付，无并存的 Docker 路径。

## Risks / Trade-offs

- 批次启动和清单比挂载慢 → 合并文件操作，记录两端重复调用的耗时和传输量。避免为小规模话题引入常驻服务。
- 创建结果长期不明会阻塞追问 → 优先防重复，给出可供运维按创建标识核对的脱敏错误，不能仅凭空列表重试。
- 已有模板的包和出口策略可能不同 → 分别验证缺包时仍能运行无关命令、断网原样报错和允许时显式安装。若用户、目录或权限导致助手无法运行，说明实际失败条件，不能换自制模板冒充通过。
- 本地测得的取消耗时不代表内网尾延迟 → 在两端记录从取消入口至最后一个子进程退出的时间，分别报告正常路径和断连路径。

## Migration Plan

1. 先停接新任务并排空旧执行段，备份设置和话题数据，执行 Alembic 迁移。保留后端的运行根和技能卷。同步发布新版后端、Pi、前端及带助手的 Docker 镜像。
2. 删除 Pi 的 `docker-sandbox-manager.ts`、内嵌 `FILE_TOOL`、按段关闭和出错移除。移除 `sandbox_config.py` 的挂载翻译、按 run 命名与清理、`main.py` 的挂载预热及 `pi_runtime.py` 的按段删容器兜底。后端入口仅在有 socket 时设置所属组，Docker 可用性在首次申请时检查。E2B 部署从 Compose 去掉 socket 挂载，不要求本地 Docker CLI 或镜像。
3. 既有话题首次使用时从原工作区同步，无需导入旧容器。回退时排空任务，核对租约并由运维在提供方清理本次部署实例，恢复匹配的旧版本、镜像、挂载和设置；保留已提交宿主文件，确认无待清理记录后才回退表结构。

## Open Questions

- 内网 Embed、envd 版本、API 和代理路由、密钥范围以及最大生命周期、并发和暂停策略分别是什么？
- 哪些已有终端与浏览器模板满足上述用户、目录及网络要求？内网 pip 源和获准报表目标分别是什么？
- 5 秒停止目标、Docker 空闲 900 秒和同步限额是否符合实际话题规模？以上为本次设计建议，尚无内网实测值。
