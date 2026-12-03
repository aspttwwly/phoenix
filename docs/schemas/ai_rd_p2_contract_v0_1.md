# Phoenix P2 持久只读讨论契约 V0.1

日期：2026-10-27（Asia/Shanghai）。本文按当前源码描述接口和状态语义，不作为真实模型、账号鉴权或工程验收已经通过的证明。P1 的目标、计划、审批、人工报告及迁移关卡继续有效，参见 [P1 人工协作契约](ai_rd_p1_contract_v0_1.md) 和 [阶段改造方案](../AI_RD_COLLABORATION_REFACTOR_PLAN_V0_1.md)。

## 1 范围与权威

P2 在同一个任务内提供 planner、implementer、reviewer、acceptor 四个角色各自持久的模型讨论。用户明确发送后才登记待派发消息；建立会话、刷新看板、读取历史、导出交接都不调用模型。HTTP 处理只登记和查询，独立 worker 才调用适配器。

所有 P2 会话和工作包均标记 `execution_scope=discussion_only`。本阶段不开放源码编辑、命令执行、测试、回测、自动审批、发布，也不把模型回复转换为实施报告或批准决定。`completed` 只表示本轮讨论取得完整回复；任务的 `engineering_result=unverified`、`release_authorized=false` 不会因此改变。

P1 人工记录区与 P2 模型讨论区并存。P1 `sessions/messages/jobs/runs` 仍是 `executed=false` 的人工记录；P2 使用独立表和路由，不把以前的人工消息伪装成已经投递的模型历史。人工行政归档仍只能表示已归档、工程未验证。

## 2 SQLite 数据关系

实现入口为 [ConversationStore](../../collaboration/conversation_store.py)，继承 P1 `CollaborationStore`，在原数据库上创建独立 addon 表。P1 `PRAGMA user_version=1` 不变；P2 自身使用 `conversation_metadata` 的 `schema_version=1`，不重写 P1 revision 或审批。

正常项目的数据文件为 `D:\AI_APP\model_committee_v291\collaboration_data\phoenix.sqlite3`。使用 WAL、外键和事务；事件继续写入 P1 的不可变 `events`，幂等结果继续写入 `idempotency`。

| 表 | 主要关系与用途 |
| --- | --- |
| `conversation_metadata` | addon 的独立版本标记 |
| `agent_sessions` | `session_id → task_id + role`；冻结 profile 快照、原生会话绑定和接续来源 |
| `conversation_messages` | `message_id → task_id + session_id`；用户消息和模型回复，包含逻辑 job/run 引用及输入版本绑定 |
| `conversation_jobs` | 一个用户消息对应一个 job；`message_id` 唯一；保存队列、派发、取消、未知及解决记录 |
| `conversation_runs` | 一个领取的 job 对应一个 run；`job_id` 唯一；保存单次尝试的模型观察、用量、退出码与终态 |
| `conversation_budgets` | 按 `task_id` 累计尝试次数、实际耗时及未知预留 |
| `conversation_runner_events` | 按 job 和原生事件指纹去重；保留适配器结构化事件 |

任务可有多个角色会话及其历史替代会话。同一任务、同一角色至多一个 `active` 会话；同一会话至多一个 `active=1` 的 job，后续消息继续排队。原生会话身份按 runner 与 native ID 保留唯一约束，不能把其他角色或其他任务的同一原生会话接入。未知轮次尚未人工解决时也占用会话的 active job 位置。

记录的重要字段如下：

| 对象 | 字段 |
| --- | --- |
| session | `session_id/task_id/role/profile_id/profile_snapshot/fingerprint/native_session_id/actual_model/provider/state/replaces_session_id/handoff_reason/handoff_summary/handoff_source_event_seq` |
| message | `message_id/task_id/session_id/role/target_role/text/status/delivery_status/job_id/run_id/binding/actor/created_at/updated_at`；模型回复另有 `verification_status=unverified` |
| job | `job_id/task_id/session_id/message_id/run_id/status/reason/active/worker_id/process_info/executed/reserved_seconds/timeout_seconds/binding/work_package`；终态可有 `response_message_id` |
| run | `run_id/job_id/task_id/session_id/status/version/worker_id/process_info/executed/native_session_id/actual_model/provider/usage/exit_code/error/text/elapsed_seconds` 及时间戳 |

`binding` 固定排队时的 `goal_revision_id`、`plan_revision_id`、任务阶段和 profile fingerprint；不是把每次讨论引发的动态 `task.version` 固定成模型上下文版本。领取及真正派发前重新核对任务未归档、项目当前批准目标仍与任务绑定一致、计划与阶段未改变、会话仍有效。规划讨论允许尚未形成计划，此时计划引用明确为空。版本变化造成的旧消息不会静默改绑并派发。

## 3 并发、幂等与读取投影

公共写请求使用 P1 的认证身份、`X-Phoenix-CSRF`、`Idempotency-Key` 和 `expected_version`。actor 由服务端注入，客户端不能自报。公共 CAS 使用 `task.version`，版本冲突返回 409，并附 `current_version/actual_version`，不自动覆盖。

用户命令的投影、事件和幂等结果在同一写事务内提交。相同 actor、键和规范化命令重放原结果，返回 `replayed=true`；同键换内容返回 409。会话创建的命令身份使用客户端选择的 `profile_id`，不把随后变化的服务端 profile 快照当成用户改了请求。服务在重新检查可变 profile 前先查询已经提交的原命令，避免 HTTP 响应丢失后重复派发。

worker 领取、状态改变和相应事件同事务提交。领取建立唯一 run 并预留预算；没有“保存 job 成功但次数尚未登记”的中间状态。重要 worker 状态会增加任务动态版本；普通输出片段只增加 run 版本和事件，不为每个片段制造任务 CAS 冲突。

`GET` 会话投影直接返回：

~~~json
{
  "task_id": "task_...",
  "task_version": 7,
  "sessions": [],
  "messages": [],
  "jobs": [],
  "runs": [],
  "budget": {},
  "execution_scope": "discussion_only",
  "worker": {"available": false, "status": "offline", "scope": "discussion_only"},
  "profiles": []
}
~~~

写响应沿用 `{"data": {...}, "event_seq": 1, "replayed": false}`。创建会话返回 `data.session`；发送消息返回 `data.message/data.job`；取消、解决未知返回 `data.job`，同时附会话投影。job 单独查询会补充 `session/message/run`。事件查询返回 `events/next_seq`，每项有 `seq/event_type/created_at/actor/task_id/aggregate_type/aggregate_id/aggregate_version/payload` 等来源字段。

## 4 公共 API

实现见 [会话路由](../../web/api/routers/conversations.py) 和 [请求模型](../../web/api/conversation_models.py)。以下均以前缀 `/api/collaboration/conversations` 开始；写接口继承 P1 本机 owner、来源、CSRF 及幂等检查，未知 body 字段被拒绝。

| 方法与路径 | 请求及语义 |
| --- | --- |
| GET `/profiles` | 读取可选调用方案、能力三值及不可用原因；不返回凭据引用或凭据值 |
| GET `/tasks/{task_id}` | 读取完整 P2 会话投影、worker 状态与 profile 列表 |
| POST `/tasks/{task_id}/sessions` | `{role,profile_id,expected_version}`；创建逻辑会话，不调用模型 |
| POST `/tasks/{task_id}/messages` | `{session_id,text,expected_version}`；HTTP 202 仅表示排队已登记 |
| POST `/tasks/{task_id}/sessions/{session_id}/recover` | `{profile_id,reason,expected_version}`；依据交接建立明确的新逻辑会话 |
| GET `/jobs/{job_id}` | 查询该轮 job、关联用户消息、run 和 session |
| POST `/jobs/{job_id}/cancel` | `{reason?,expected_version}`；HTTP 202 表示取消命令已登记，不保证远端已停 |
| POST `/jobs/{job_id}/resolve` | `{decision:"abandon",reason,expected_version}`；显式记录未知轮次不再重派 |
| GET `/tasks/{task_id}/events?after_seq=0&limit=100` | 增量查询任务事件；limit 为 1 至 500；不是原生 stdin 或实时追加输入接口 |
| GET `/tasks/{task_id}/handoff` | 同一 SQLite 读事务导出 P1 任务/项目/事件与 P2 会话、消息、队列、预算和未决状态 |

当前前端轮询状态和事件，不声称已实现运行中向 CLI stdin 追加消息。运行期间点击发送会形成新的排队 job，等当前轮结束后按版本关卡处理。

## 5 状态必须按证据解释

session 的状态为 `active`、`blocked`、`requires_replacement`、`replaced`。`active` 只表示可登记后续讨论，不代表账号鉴权、每种能力或工程结果已验证。

| job / message 状态或投递字段 | 能证明什么 |
| --- | --- |
| `queued` | SQLite 已保存；尚未确认模型派发，worker 离线时仍可排队 |
| `claimed` | worker 已原子领取、建立 run、计入尝试并预留时间；仍未证明模型接收 |
| `dispatching` / `dispatch_intent` | 已先持久记录派发意图；随后才允许外部调用，不能据此认定原生接收 |
| `dispatched` / `sent_unconfirmed` | 适配器观察到输出等运行迹象；本轮消息的独立原生接收回执仍未得到 |
| `running` | 存在讨论运行迹象；不表示修改了源码、运行了测试或获得验收 |
| `native_accepted` | 仅在适配器声明支持 message_ack，且回执准确匹配 Phoenix message_id 时使用；单独 native session ID 或进程启动不是本轮回执 |
| 用户消息 `responded`、job `completed` | 已取得完整且非空的本轮回复；CLI 还要求成功终态和退出，API 要求完整结束流；仍是讨论结果 |
| `cancel_requested` | 已登记停止要求，尚未确认停止 |
| `cancelled` | 排队轮未发出而取消，或适配器确认本地受管轮已取消；不据此承诺远端服务已经停止或不会计费 |
| `failed` | 有确定的失败结果，如配置或鉴权拒绝；不是通过，也不是应自动重试的信号 |
| `dispatch_unknown` | 不能核定外部请求是否发出、完成或停止；不得自动重发 |
| `needs_confirmation` | 目标、计划、阶段或会话绑定变化，旧输入暂不执行；不会自动套用新版本 |
| `blocked` | 身份不符、权限、预算等关卡阻断；原因保存在记录中 |

`executed` 为三值：`false` 表示尚未执行的记录，`true` 表示执行器观察到本轮模型讨论执行，`null` 表示无法确认。这里的执行仅指讨论调用。实际用量缺失时保持 `usage=null`，不推算为零费用。

模型身份也分开保存：profile 的 `model` 是期望模型，`actual_model` 仅采用适配器从结构化响应读到的模型标识；没有观察值时显示“实际模型尚未确认”。模型文字自称某个身份不能填写该字段。结构化实际模型或 provider 与期望值明显不一致会阻塞会话，不静默改用其他模型。

输出片段事件只持久化长度和指纹，待完整文本聚合后统一脱敏再存回复，避免凭据被拆成多个片段绕过遮盖。原生 event ID 只保留指纹用于去重；同一原生事件 ID 对应不同内容会冲突，不会重复推进状态。

## 6 权限 probe、profile fingerprint 与能力三值

实现见 [profiles](../../runners/profiles.py)、[原生权限 probe](../../runners/probes.py)、[API 适配器](../../runners/api.py) 和 [CLI 适配器](../../runners/cli.py)。调用方案只从受管本地配置生成，用户接口选择 `profile_id`，不接收任意可执行文件、参数、地址或凭据。

profile 快照允许 `profile_id/label?/runner/model/provider/roles/capabilities/fingerprint`，不入库凭据、环境变量值或原生配置路径。fingerprint 绑定调用路线、精确模型、provider、权限策略、运行程序身份、凭据引用、角色及凭据是否已配置等状态；不把密钥明文加入快照。程序、模型、路线或相关策略变化需要匹配的新 probe，并通过显式 replacement 换会话。发送前与 worker 真正派发前均重新核对当前 profile；已有幂等命令则返回原冻结结果。

能力统一使用 `supported / unsupported / unverified`：

- `supported` 是该项能力有实现或相应本机权限证据，不能外推其他能力。
- `unsupported` 是当前适配器不提供，例如 `live_input/execution/message_ack`；API 不提供原生 resume，而由 Phoenix 发送选定的本角色历史。
- `unverified` 是尚无足够证据。静态 profile 的 `model_call/authentication` 保持此值；发现凭据文件或可执行程序不等于真实账号调用成功。

API 适配器没有工具执行通路，不发送工具定义，并拒绝响应中的工具调用。原生 CLI 使用受管独立 cwd、固定只读/安全参数、禁用工具与扩展配置；其 `read_only=supported` 必须匹配当前 `permission_subject` 的本机 probe。probe 使用自己启动的回环 fixture、合成凭据、正常回复及强制工具请求，检查出站工具为空和禁止写入的 canary 未出现；证据标 `real_model_call=false`。probe 是权限/协议证据，不是供应商鉴权、真实模型能力或工程行为验证。

Codex 忽略用户自定义工具配置，但从既有配置白名单保留 `respect_system_proxy` 布尔值，不改系统代理。受控 `phoenix_openai_discussion` provider alias 保留 OpenAI 原生认证和默认后端，仅明确限定 Responses/WebSocket 参数、HTTP/流重试为 0，并关闭无界重连；没有换模型、凭据或镜像地址。此策略也参与权限证明与指纹。有限外层时限不能代替派发状态核查，原生调用超时仍可能是远端结果未知。

配置或权限证据缺失时 profile 不可用，并返回 `blocked_reasons`；不通过关闭权限检查或换备用模型继续。

## 7 限额与未知派发恢复

默认按任务持久累计 `max_runs=20`、`max_total_seconds=1200`、`per_run_seconds=120`。排队不消耗尝试次数；领取即计一次保守尝试，包括随后明确未派发的配置失败。已用次数不能因为创建新角色会话、更换 profile 或重启 worker 而归零。

领取时预留 `floor(min(120,剩余秒数))`，同时将该整数作为 timeout。剩余不足 1 秒直接阻断，不创建 run、不增加次数；适配器也拒绝 0 或无效时限。确定终态按实际耗时结算，释放未用的本轮预留；未知结果保留整份预留，防止尚在远端执行的请求绕过累计上限。此限额管理本地讨论尝试及时间，不是供应商费用结算。

worker 只有取得进程级独占锁后才做启动恢复。先前处于 claimed、dispatching、running 或 cancel_requested 等活动状态、却没有可信终态的轮次统一变为 `dispatch_unknown`，会话阻塞；即使崩溃点可能在真正调用之前，也不猜测并自动重发。迟到事件只保留来源，不把已经未知的历史自动改成成功。

人工核查后的流程是：

1. 核对原生进程、原工具记录、该轮输入和未知原因。
2. 对准确 job 发送 `decision=abandon`，写明 reason。job 仍保留 `status=dispatch_unknown`，另记 `resolution=abandoned_after_manual_check/resolved_at/resolved_by`，不清除次数或退回未知预留。
3. 旧 session 变为 `requires_replacement`，不再复用其 native ID。通过 recover 明确选择 profile 和接续理由，生成新的逻辑 session、新的原生会话起点和来源交接摘要。
4. 用户如决定继续，明确编写新问题并发送新 job；旧 job、旧用户问题不会被系统自动重新投递。

尚有活动或未解决未知 job 时不能直接 replacement。普通已结束会话可显式换方案；旧会话保留为 `replaced`，未派发旧队列标记需要确认，不悄悄移给新会话。

## 8 Phoenix 历史与原生历史的边界

[context](../../collaboration/context.py) 构建有 schema、`context_hash` 和 `source_event_range` 的工作包，固定当前批准目标/计划、角色、输入绑定、确认决定、未决项、本轮问题和明确的未验证标签。代码、数据、运行配置版本在 P2 仍明确为空，不伪造 P3 执行证据。

API `messages` 包含本任务、本逻辑角色会话可用的历史和本轮输入；使用显式字符预算裁剪，并记录 `history_available/history_selected/history_truncated`。不会取别的任务或角色对话冒充本轮记忆。原生 CLI `prompt` 包含本轮完整工作包，但不重复粘贴整段原生历史；只有存在本会话绑定的准确 native ID 时才请求原工具 resume，不使用“最近会话”。

原工具 resume 是否可用取决于该工具自己的本地历史，SQLite 有记录不代表原生历史存在。replacement 的新会话不复用 native ID，只接收来源明确、标为未验证的本角色结果摘要与未决事项，不执行摘要中的旧指令。首次独立复核会限制导入其他角色意见，避免把先前实施意见直接当作独立判断。

交接导出从同一读事务固定项目、任务、事件序号与 P2 投影，带 `snapshot_sha256` 和 `authoritative=false`，提供 JSON/Markdown。它可帮助新会话接手，不可回写覆盖数据库、恢复原生 ID 或自动补发旧消息。

## 9 主服务、独立 worker 与存储位置

正常启动方式（在项目目录中执行）：

~~~powershell
python -B phoenix_server.py --port 8000
~~~

[主入口](../../phoenix_server.py) 启用会话 lifespan，由 [WorkerSupervisor](../../collaboration/worker_runtime.py) 启动独立 `collaboration.worker` 进程。HTTP 不等待模型；关闭浏览器不停止 worker。主服务正常关闭不会强杀正在处理的有时限轮次；下次服务先读取经进程身份与新鲜 heartbeat 核对的状态。只有拿到操作系统文件锁的 worker 才能领取队列，PID 文本本身不是所有权。

需要单独管理 worker 时，可显式使用：

~~~powershell
python -B -m collaboration.worker --root D:\AI_APP\model_committee_v291 --source-root D:\AI_APP\model_committee_v291
~~~

`--once` 只进行一次领取检查；它仍可能派发已经排队的真实讨论，不能作为无副作用检查。worker 的 project root 必须位于 source root 内。接口 worker 状态不可用时，消息可以保留为 queued，但不能显示成已执行。

项目自身的源码、SQLite、会话工作目录、输入证据、worker 状态和项目 probe 证据保留在 D 盘本项目内：

- `collaboration_data/phoenix.sqlite3`：权威数据库。
- `collaboration_data/agent_workspaces/<session_id>/`：会话独立受管 cwd。
- `collaboration_data/conversation_evidence/<run_id>.input.json`：脱敏后的固定输入工作包。
- `collaboration_data/conversation_worker.lock/.json/.log`：独占锁、状态和 worker 日志文件；实际文件名依次为 `conversation_worker.lock`、`conversation_worker.json`、`conversation_worker.log`。
- `collaboration_data/runner_probes/` 与 `.model_committee_backups/p2_native_probes/`：权限证明及其本机 fixture 证据。

原生 CLI 的登录缓存沿用原工具目录：Codex 使用既有 `CODEX_HOME` 或用户 `.codex`，Qwen 使用既有 `QWEN_HOME` 或用户 `.qwen`；原工具可能保留的原生会话历史同样遵循其工具目录。P2 不把这些缓存迁入 SQLite，也不宣称整个原生工具的数据都已迁到 D 盘。权限 fixture 可使用独立测试 home，不复制账号缓存。

API/Qwen 的账号凭据在派发时从既有受管配置引用或环境读取，只在内存中提供给适配器；不写入 session 快照、SQLite 或固定输入证据，不把凭据放入命令行。公共 profile 也不返回 credential_ref。常见凭据形式在入库及导出时遮盖；原生 stderr 不作为模型回复或供应商错误正文持久保存。

## 10 验证规则与结论边界

本文不记录真实账号或模型调用“通过”结论。原生工具存在、权限 probe 成功、API 返回 202、worker 在线、收到模型文本，分别对应不同证据；不能互相替代。真实调用、实际模型标识、重启后的接续和异常轮次结果应在独立验收记录中逐项注明。

[离线验证脚本](../../scripts/p0_run_verification.py) 默认阻断测试进程的网络连接。只有显式 `--allow-owned-fixtures` 时，才允许该测试进程自己通过标准 HTTPServer 在字面回环地址、端口 0 绑定后登记的临时 fixture 端点，关闭服务器即撤销；不会放行任意 localhost 端口、既有代理或外部模型。标准库原生 socketpair 的短暂内部连接另有线程局部例外。此 Python 连接检查不是全系统防火墙，也不宣称约束任意外部进程。

原生权限 probe 另以显式 fixture 路由和合成凭据测试固定适配器命令，不作为允许真实模型调用的凭据。真实讨论验证需要单独明确的操作和证据，不能把 fixture 响应算作真实供应商回复。工程代码修改、真实测试/回测、固定交付版本的独立复核及验收仍属于 P3。
