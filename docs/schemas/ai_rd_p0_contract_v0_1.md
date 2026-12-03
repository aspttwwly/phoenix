# Phoenix P0 接口与复核结果约定 V0.1

日期：2026-10-27。此约定区分本轮接口行为与后续 P1 开发接口。

## 1 任务计划读取

TaskPlanStore 接受项目根目录，内部使用一次 task_plans 子目录。GUI、API 和直接 Store 写入必须指向同一位置。

| 请求 | 行为 |
| --- | --- |
| GET /api/task-plans?limit=20 | 返回每个任务的当前快照，按修改时间倒序；limit 为 1–100 |
| 空目录 | HTTP 200，返回空列表 |
| GET /api/task-plans/{task_id} | 返回对应当前快照，不把全局 latest 或 versions 当成不同任务 |
| 不存在 | HTTP 404 |
| 非法 ID 或越界路径 | 路由接收到非法 ID 时 HTTP 400；不匹配路由的 URL 由框架返回 404 |
| 非法 limit | HTTP 422 |
| JSON 损坏、非对象或内容与 ID 不一致 | HTTP 500，返回可读错误，不泄露文件内容或本机绝对路径 |

列表不静默跳过所返回范围内的损坏快照。读取和保存均拒绝目录逃逸；已有计划确认与版本存储不在 P0 重写。

## 2 调用状态与复核意见

| 字段 | 含义 |
| --- | --- |
| ok、transport_ok | 仅表示该模型调用是否成功；不表示模型同意 |
| report_valid | 结构化报告符合格式和必需字段 |
| subject_hash、subject_match | 报告绑定本轮审查材料，且适用的材料在审查期间未变化 |
| evidence_refs、evidence_valid | 引用属于本轮提供的材料，满足必需引用约束 |
| verdict | APPROVE、ISSUES、NEEDS_DECISION、UNVERIFIED |
| reason | 结论理由或未验证原因 |
| reviews | 各模型及角色的原始输出与核验结果 |

报告格式为一个 JSON 对象：

~~~json
{
  "schema": "phoenix_review_result_v1",
  "subject_hash": "由服务端生成并要求模型回显的64位SHA256",
  "verdict": "UNVERIFIED",
  "reason": "本轮结论、限制或需要修复的问题",
  "evidence_refs": ["服务端提供的材料ID"]
}
~~~

上例为字段说明，示意哈希不是真实报告。实际调用由服务端生成合法哈希和材料 ID。

空报告、模糊散文、冲突结论、多份 JSON、重复字段、错误对象、未知材料、dry-run 或缺失必需报告，均不能被判为通过。历史原文保留可查，但旧散文不会再因 API 调用成功而获得 APPROVE。

report_valid 和 evidence_valid 仅核验格式及材料引用。它们不证明模型分析正确，也不证明实际测试通过。网页 Patch Review 是补丁意见；应用、测试和任务验收仍是不同动作。

Autopilot 和发布入口还须核对程序产生的命令、退出码、日志字段及复核结论。仅有 ok、PASS 字符串或一组外部摘要布尔值不构成验收。

## 3 未实现能力的响应

合法的 Patch apply、verify、rollback 请求返回 HTTP 501，detail.code 为 not_implemented。缺参数等请求仍先经过框架校验。前端禁用对应操作并显示原因。

Web Autopilot start、stop 同样返回 HTTP 501，不再靠内存变量伪造启动或停止。status 中 execution_available 为 false；其 running 值仅用于兼容网页响应，不能解释为桌面 GUI 的真实进程状态。网页明确显示尚未接通。

## 4 P1 固定的设计约定

以下是下一阶段的实现约定，P0 不将这些 API 宣称为已接通：

- task_id 长期稳定；追问和返工不新建任务。
- goal_revision 和 plan_revision 保存不可变批准内容；动态进度、日志和消息分开存储。
- approval 绑定确切版本、approved_content_hash、用途、范围、已认证身份与时间。
- role_session_id 为 Phoenix 逻辑会话；native_session_id 为可为空的工具引用。
- job 表示持久动作请求；run 表示每次实际尝试，恢复不覆盖旧尝试。
- 写请求采用幂等键和 expected_version；冲突明确失败，不静默覆盖。
- 消息入队绑定接收角色、输入版本和预期阶段，派发前重新核验。
- 事件与状态投影同事务写入本机 SQLite；旧 JSON 迁移后只读或通过服务兼容访问。
- 目标建议、批准决定、模型报告和程序执行证据分别记录。

P1 的目标是持久任务、人工报告流转和交接；真实模型按会话持续讨论在 P2 接入，真实改码与回测在 P3 开放。
