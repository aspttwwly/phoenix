import { t, getLocale } from './i18n.js'

export const taskColumns = [
  { status: 'planning', get label() { return t("待规划") } },
  { status: 'ready', get label() { return t("待执行") } },
  { status: 'implementing', get label() { return t("人工实施中") } },
  { status: 'review_pending', get label() { return t("待人工复核") } },
  { status: 'acceptance_pending', get label() { return t("待验收记录") } },
  { status: 'completed', get label() { return t("已归档") } },
]

export const manualActionLabels = {
  get begin_manual_work() { return t("登记开始人工实施") },
  get submit_for_review() { return t("移交人工复核") },
  get request_rework() { return t("登记返工") },
  get submit_for_acceptance() { return t("移交验收记录") },
  get archive() { return t("归档记录") },
  get adopt_current_goal() { return t("采用最新目标并重新规划") },
}

export const completionLabels = {
  get engineering_delivery() { return t("工程交付归档") },
  get manual_record() { return t("人工记录归档") },
  get negative_research() { return t("否定性研究归档") },
  get stopped() { return t("停止归档") },
}

export function parseTaskBoardDeepLink(query = {}) {
  const projectId = typeof query?.project_id === 'string' && /^prj_[a-f0-9]{32}$/.test(query.project_id) ? query.project_id : ''
  const taskId = typeof query?.task_id === 'string' && /^task_[a-f0-9]{32}$/.test(query.task_id) ? query.task_id : ''
  return { projectId, taskId }
}

export function groupTasks(tasks) {
  const columns = taskColumns.map((column) => ({ ...column, tasks: [] }))
  const unknown = { status: 'unknown', get label() { return t("状态未知，需核查") }, tasks: [] }
  for (const task of Array.isArray(tasks) ? tasks : []) {
    const column = columns.find((item) => item.status === task?.status) || unknown
    column.tasks.push(task)
  }
  return unknown.tasks.length ? [...columns, unknown] : columns
}

export function taskStatusLabel(task) {
  if (task?.status === 'completed') return completionLabels[task.completion_kind] || t("已归档（类别未知）")
  return taskColumns.find((column) => column.status === task?.status)?.label || t("状态未知，需核查")
}

export function taskGoalVersionLabel(task) {
  const revision = task?.goal_revision?.revision
  return Number.isInteger(revision) && revision > 0 ? t("目标版本 {p0}", { p0: revision }) : t("目标版本未知")
}

export function taskRoleLabel(task) {
  if (typeof task?.current_role === 'string' && task.current_role.trim()) {
    const role = ({ get planner() { return t("规划") }, get implementer() { return t("实施") }, get reviewer() { return t("复核") }, get acceptor() { return t("验收") } })[task.current_role] || task.current_role
    return t("已登记责任角色：{p0}", { p0: role })
  }
  if (task?.status === 'completed') return t("归档只读，无下一执行角色")
  const role = ({ get planning() { return t("规划") }, get ready() { return t("实施") }, get implementing() { return t("实施") }, get review_pending() { return t("复核") }, get acceptance_pending() { return t("验收") } })[task?.status]
  return role ? t("下一角色：{p0}（人工，按阶段推导）", { p0: role }) : t("下一角色未知，需核查阶段")
}

export function nextStepLabel(task) {
  if (typeof task?.next_step === 'string' && task.next_step.trim()) return task.next_step
  if (task?.blocked_reasons?.includes('goal_changed')) return t("先明确采用最新目标，再重新规划")
  if (task?.status === 'planning') {
    const proposed = (Array.isArray(task.plan_revisions) ? task.plan_revisions : [])
      .find((revision) => revision.plan_revision_id === task.proposed_plan_revision_id)
    if (proposed?.decision === 'pending') return t("核对已提交的计划并明确审批；批准不会自动执行")
    if (proposed?.decision === 'rejected') return t("根据驳回理由修改计划，再重新提交审批")
    if (task.proposed_plan_revision_id && task.proposed_plan_revision_id !== task.plan_revision_id && !proposed) {
      return t("进入任务核对已提交计划的审批状态")
    }
  }
  return ({
    get planning() { return t("形成计划并提交明确审批") }, get ready() { return t("登记人工实施或导入实施材料") },
    get implementing() { return t("登记实施报告后移交人工复核") }, get review_pending() { return t("登记针对当前材料的复核意见") },
    get acceptance_pending() { return t("登记验收意见；工程结果仍未验证") }, get completed() { return t("归档只读；继续工作请新建任务") },
  })[task?.status] || t("核查服务端状态后再决定下一步")
}

export function manualReportLabel(report) {
  if (report?.executed === true || report?.verification_status !== 'unverified') return t("核验状态不符合人工记录约定，需核查")
  return t("人工导入 · 工程未验证")
}

export function availableManualActions(task) {
  return (Array.isArray(task?.allowed_actions) ? task.allowed_actions : [])
    .filter((action) => Object.hasOwn(manualActionLabels, action))
}

export function approvedGoalFromBoard(board) {
  const goal = board?.approved_goal
  const pointer = board?.current_project?.current_goal_revision_id
  return pointer && goal?.goal_revision_id === pointer && goal?.decision === 'approved' ? goal : null
}

export function revisionLabel(revision) {
  return ({ get pending() { return t("待批准") }, get approved() { return t("已批准") }, get rejected() { return t("已驳回") } })[revision?.decision] || t("审批状态未知")
}

export function declaredVerdictLabel(value) {
  return ({ get pass() { return t("原报告自述通过（未验证）") }, get rework() { return t("原报告要求返工") }, get needs_decision() { return t("原报告要求决策") }, get unverified() { return t("未验证") } })[value] || t("原报告结论未知")
}

export function blockerLabel(value) {
  return ({
    get goal_changed() { return t("项目目标已更新，需明确采用新目标并重新规划") },
    get legacy_unverified() { return t("旧记录尚未核实，需重新建立批准范围") },
    get administrative_archive_not_engineering_acceptance() { return t("行政归档，不代表工程验收通过") },
    get manual_work_not_executed_by_phoenix() { return t("人工实施登记，Phoenix 未执行改码或测试") },
    get evidence_unverified() { return t("证据尚未核验，不能宣称工程通过") },
  })[value] || (typeof value === 'string' ? value : t("阻塞原因未知"))
}

export function eventLabel(value) {
  const labels = {
    get 'project.created'() { return t("创建项目") }, get 'goal.proposed'() { return t("提出目标版本") }, get 'goal.approved'() { return t("批准目标") }, get 'goal.rejected'() { return t("驳回目标") },
    get 'plan.proposed'() { return t("提出计划版本") }, get 'plan.approved'() { return t("批准计划") }, get 'plan.rejected'() { return t("驳回计划") },
    get 'task.created'() { return t("创建任务") }, get 'task.created_from_inbox'() { return t("从想法创建任务") }, get 'task.goal_changed'() { return t("目标变更，任务需要重新规划") },
    get 'inbox.created'() { return t("保存想法") }, get 'inbox.promoted'() { return t("明确将想法转为任务") }, get 'message.recorded'() { return t("保存人工消息（未投递）") },
    get 'report.imported'() { return t("导入人工报告（未验证）") }, get 'legacy.imported'() { return t("导入旧记录（未验证）") },
    get 'conversation.session_created'() { return t("建立独立角色会话") }, get 'conversation.message_queued'() { return t("讨论消息已排队") },
    get 'conversation.job_claimed'() { return t("后台领取讨论轮次") }, get 'conversation.context_prepared'() { return t("准备版本化讨论工作包") },
    get 'conversation.dispatch_intent'() { return t("登记讨论派发意图") }, get 'conversation.runner_event'() { return t("记录模型工具状态") },
    get 'conversation.output_progress'() { return t("讨论输出进度") }, get 'conversation.run_finished'() { return t("记录本轮讨论结果") },
    get 'conversation.dispatch_blocked'() { return t("输入变化，阻止讨论派发") }, get 'conversation.cancel_requested'() { return t("请求停止讨论轮次") },
    get 'conversation.unknown_abandoned'() { return t("人工核查后弃置未知轮次") },
    get 'conversation.dispatch_unknown'() { return t("讨论派发状态未知，等待核查") }, get 'conversation.late_runner_event'() { return t("保留迟到的模型工具记录") },
  }
  if (Object.hasOwn(labels, value)) return labels[value]
  const action = typeof value === 'string' && value.startsWith('task.') ? value.slice(5) : ''
  return manualActionLabels[action] || value || t("事件类型未知")
}

export const splitLines = (value) => typeof value === 'string' ? value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean) : []

export function taskErrorText(error) {
  const message = typeof error?.message === 'string' ? error.message : t("操作未完成，请刷新核对。")
  const blockers = (Array.isArray(error?.blockers) ? error.blockers : []).filter((item) => typeof item === 'string')
  const action = ({
    get version_conflict() { return t("记录版本已改变，请核对刷新后的内容再决定；未自动重试。") },
    get pilot_scope_required() { return t("当前任务可继续讨论和人工交接；工程执行前需登记匹配的项目适配。") },
    get sample_scope_required() { return t("当前任务可继续讨论和人工交接；工程执行前需登记匹配的项目适配。") },
    get adapter_not_registered() { return t("当前任务可继续讨论和人工交接；工程执行前需登记匹配的项目适配。") },
    get adapter_unavailable() { return t("工程适配尚不可用，请核对已登记的项目范围。") },
    get backtest_not_applicable() { return t("这是纯工程任务，请使用已登记的工程检查。") },
    get engineering_budget_exhausted() { return t("本任务累计预算已用尽，需人工决定是否调整限额或停止。") },
    get discussion_budget_exhausted() { return t("本任务累计预算已用尽，需人工决定是否调整限额或停止。") },
    get approval_binding_changed() { return t("旧副本和证据继续保留。核查在途执行后，新建任务绑定新目标和计划；当前版本不支持在原任务重建。") },
    get engineering_binding_changed() { return t("旧副本和证据继续保留。核查在途执行后，新建任务绑定新目标和计划；当前版本不支持在原任务重建。") },
    get process_still_alive() { return t("先核查原执行进程与日志；核实前不能重派或接管。") },
  })[error?.code] || ''
  return [t(message), ...blockers, action].filter(Boolean).join(' ')
}

export function displayTime(value) {
  if (!value) return t("时间未知")
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return t("时间未知")
  return new Intl.DateTimeFormat(getLocale() === 'en' ? 'en-US' : 'zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  }).format(date)
}

// UI-only deferred formatting; never use this for payloads, drafts or history.
export const uiText = value => typeof value === 'function' ? value() : t(value)
