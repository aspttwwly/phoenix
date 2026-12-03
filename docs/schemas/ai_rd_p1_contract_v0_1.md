# Phoenix P1 人工协作契约 V0.1

日期：2026-10-27（Asia/Shanghai）。对应当前 P1 实现；P0 约定继续有效。

## 1 权威数据和版本

- 正常启动的数据文件为 `D:\AI_APP\model_committee_v291\collaboration_data\phoenix.sqlite3`。数据库版本为 1，使用 WAL 和外键检查。
- 项目、任务、想法有动态 `version`；目标、计划有不可变 revision 和 `approved_content_hash`。讨论、报告和时间线不改变批准内容哈希。
- 审批绑定 `subject_type`、确切 `revision_id`、批准内容哈希、服务端 actor、决定、理由和时间。一个 revision 只能决定一次；驳回后修改需要提出新版本。
- 项目的当前批准目标与任务绑定的目标分别保存。批准新目标不会悄悄替换旧任务目标；任务需明确改用新目标，再形成、批准新计划。
- 目标、计划、审批、事件、原始人工报告和附件索引设置数据库不可更新/删除触发器。动态投影与事件、幂等结果同事务提交。
- `task_id` 在追问和返工中保持不变。归档任务只读，继续工作要建立新任务。

## 2 身份、并发和重试

当前为本机单 owner。默认服务只绑定 `127.0.0.1`，不信任转发头改变访问者身份。

1. `GET /api/collaboration/session` 获取会话 cookie 和 `csrf_token`。
2. 每个写请求带 `X-Phoenix-CSRF` 和 `Idempotency-Key`；浏览器来源需符合当前服务来源。
3. 修改已有对象时带整数 `expected_version`。版本冲突返回 HTTP 409，附当前版本；前端展示冲突，不自动覆盖或重试。
4. 相同 actor、幂等键和请求重试返回原结果及 `replayed=true`；换内容复用同一键返回 409。
5. 请求体禁止未知字段，不能自报审批 actor。当前 actor 为 `local_owner`。

若配置 `PHOENIX_API_KEY`，协作接口要求匹配的 Bearer 凭据，不能回退到无密钥本机模式。未配置时，要求访问者及 Host 都为回环地址。服务重启后 CSRF 会话需刷新；业务记录保存在 SQLite，不依赖该会话存活。P1 不提供多用户权限管理或远程部署验收。

写响应基本结构为：

~~~json
{"data": {"task": {}}, "event_seq": 1, "replayed": false}
~~~

读取接口返回实际对象、列表或相应读取投影；不是所有 GET 都包装在 `data` 中。

## 3 已实现 API

以下路径均以前缀 `/api/collaboration` 开始。

| 方法与路径 | 用途 |
| --- | --- |
| GET `/session`、`/board` | 会话及看板；`execution_available=false` |
| GET/POST `/projects`，GET `/projects/{id}` | 项目列表、创建及详情 |
| POST `/projects/{id}/goals` | 提出目标新版本：objective、success_criteria、constraints |
| GET/POST `/tasks`，GET `/tasks/{id}` | 任务列表、创建及完整任务投影 |
| POST `/tasks/{id}/plans` | 提出计划新版本：objective、allowed_paths、forbidden_paths、acceptance_criteria、steps |
| POST `/approvals` | approve/reject 确切目标或计划版本 |
| POST `/tasks/{id}/messages` | 保存绑定任务和角色的人工消息 |
| POST `/tasks/{id}/reports/import` | 导入实施、复核、验收意见或研究报告 |
| POST `/tasks/{id}/actions` | 受关卡约束的人工状态动作 |
| GET `/tasks/{id}/events` | 按 after_seq/limit 查询任务时间线 |
| GET `/tasks/{id}/handoff` | 从同一数据库读事务生成交接快照 |
| GET `/jobs/{id}` | 独立查询人工 job 及 run 记录 |
| GET/POST `/inbox` | 独立保存想法，不启动模型 |
| POST `/inbox/{id}/promote` | 明确转为有批准目标的项目任务 |
| POST `/imports/legacy-plans` | 按项目与旧任务 ID 显式导入固定旧文件 |

消息、角色会话、报告、审批和 job/run 也可从任务详情查询。P1 没有启动代理、执行命令或派发模型消息的协作路由。

## 4 人工流转与结果语义

~~~text
planning → ready → implementing → review_pending → acceptance_pending
                            ↑           │
                            └─ request_rework
以上人工记录可按关卡行政归档为 completed
~~~

动作名称为 `begin_manual_work`、`submit_for_review`、`request_rework`、`submit_for_acceptance`、`adopt_current_goal`、`archive`。服务检查批准版本、报告绑定、报告新旧及所处阶段，返回 `allowed_actions` 和 `blocked_reasons`。

- 未批准计划不能登记开始实施。改用新目标会清空当前计划指针，要求重新规划。
- 复核报告关联当前任务的实施报告；验收意见关联复核报告。不接受跨任务引用、错误报告种类或过期上游材料。
- 返工、目标或计划变化会使依赖报告失效；上游报告过期也会传播到复核及验收意见。
- 原报告的 `declared_verdict=pass` 只是作者自述；服务仍保存 `verification_status=unverified`、人工来源及 `executed=false`。
- 逻辑角色为 planner、implementer、reviewer、acceptor。原生会话 ID、实际模型和主执行机为空；消息为 `not_dispatched`，页面明确标示没有投递模型。
- job/run 是保存人工消息或报告的可查询记录，不是已接通的执行队列；均为 `executed=false`。
- `engineering_accept` 在 P1 被拒绝。行政归档类型仅有 `manual_record`、`negative_research`、`stopped`，始终保留 `engineering_result=unverified`、`release_authorized=false`。

人工附件只保存 reference 和可选 sha256；哈希为用户声明，服务不读取附件、不核验其内容，也不执行引用中的命令。可信文件证据采集及逐项工程验收属于 P3。

## 5 旧任务迁移

API 接受 `project_id` 和 `legacy_task_id`，只读取本项目规范的 `task_plans/<id>/task_plan.json`，不接受任意外部文件路径。

同一任务迁移过程持有旧入口共用的迁移锁：冻结旧入口、读取和校验源文件、记录来源路径及 SHA-256、提交 SQLite 导入、完成权威标记。旧文件字节保持原样。重复来源和哈希可识别；更改来源或归属冲突会阻断。数据库提交后的标记收尾失败可重试修复，旧写入口仍检查数据库；提交前失败保留冻结现场，不自动解冻。

受保护入口包括旧 Store 保存/确认/决定、阶段领取与结果、补丁结果记录，以及绑定该旧任务的 GUI 应用/验证/回滚与旧执行关卡；规范文件和 `latest.json` 指针都会检查。迁移后旧记录只能读取，新任务需明确绑定批准目标、形成新计划；历史批准或“通过”不会继承。

这是受管入口的软件关卡，不能代替操作系统文件权限，也不能约束旧版程序或人在程序外直接改文件。不得在仍有未核清外部写入进程时进行真实任务切换；进程与执行租约核验在后续阶段完成。

## 6 导出、脱敏与持久性

交接快照包含 schema、生成时间、task_id、任务版本、数据库事件序号、当前批准目标、任务绑定目标/计划、审批、报告、消息、未决事项、下一步及未验证项。生成时同一读事务固定数据视图；提供 JSON、Markdown 和 snapshot_sha256，标为 `authoritative=false`，没有导出文件覆盖数据库的入口。

常见 API key、Authorization、token、secret、password 在入库及导出时脱敏。脱敏不替代凭据存储，不应向人工记录粘贴密钥。运行数据目录已忽略，不纳入源码提交。

P1 已验证 SQLite 重开、API 合约、刷新、两次服务重启及新页面读取；具体证据和未验证边界见 [P1 验证记录](../verification/P1_20261027.md)。真实模型持续对话在 P2，代码修改与真实测试/回测闭环在 P3。
