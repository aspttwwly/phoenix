import { t } from './i18n.js'

export const conversationRoles = [
  { value: 'planner', get label() { return t("规划讨论") } },
  { value: 'implementer', get label() { return t("实施方案讨论") } },
  { value: 'reviewer', get label() { return t("独立复核讨论") } },
  { value: 'acceptor', get label() { return t("验收意见讨论") } },
]

const statuses = {
  get queued() { return t("已排队，尚未派发") }, get claimed() { return t("已领取，尚未确认派发") }, get dispatching() { return t("正在派发，原生接收待确认") },
  get dispatched() { return t("已派发，原生接收待确认") }, get running() { return t("执行中（仅只读讨论）") }, get native_accepted() { return t("原生工具已确认接收") },
  get responded() { return t("已收到本轮回复") }, get completed() { return t("本轮讨论结束（非工程验收）") }, get failed() { return t("本轮失败") },
  get cancel_requested() { return t("已请求停止，尚未确认结束") }, get cancelled() { return t("本轮本地执行已取消") }, get interrupted() { return t("本轮已中断") },
  get dispatch_unknown() { return t("派发结果未知，需核查") }, get needs_confirmation() { return t("需要核对当前版本后再决定") },
  get blocked() { return t("本轮已阻塞") }, get not_dispatched() { return t("尚未投递") },
}

export const conversationStatusLabel = (status) => statuses[status] || t("状态未知，需核查")
export const conversationRoleLabel = (role) => conversationRoles.find((item) => item.value === role)?.label || t("角色未知")
export const sessionStateLabel = (state) => ({
  get active() { return t("可继续讨论") }, get blocked() { return t("会话已阻塞") }, get replaced() { return t("历史会话（已替代）") }, get requires_replacement() { return t("需依据交接包新建会话") },
})[state] || t("会话状态未知")

export function canCancelConversationJob(job) {
  return ['queued', 'claimed', 'dispatching', 'running'].includes(job?.status)
}

export function unresolvedUnknown(job) {
  return job?.status === 'dispatch_unknown' && !job.resolved_at && !job.resolution && !job.unknown_resolution
}

export function conversationCanSend(snapshot, session) {
  if (snapshot?.execution_scope !== 'discussion_only' || session?.state !== 'active') return false
  return !(snapshot.jobs || []).some((job) => job.session_id === session.session_id
    && (unresolvedUnknown(job) || job.status === 'needs_confirmation'))
}

export function mergeConversationEvents(existing, incoming, maximum = 100) {
  const events = new Map()
  for (const event of [...(Array.isArray(existing) ? existing : []), ...(Array.isArray(incoming) ? incoming : [])]) {
    if (Number.isSafeInteger(event?.seq) && event.seq > 0) events.set(event.seq, event)
  }
  return [...events.values()].sort((a, b) => a.seq - b.seq).slice(-maximum)
}

export function validConversationSnapshot(snapshot, taskId) {
  return snapshot?.task_id === taskId && Number.isSafeInteger(snapshot.task_version) && snapshot.task_version > 0
    && snapshot.execution_scope === 'discussion_only' && Array.isArray(snapshot.sessions)
    && Array.isArray(snapshot.messages) && Array.isArray(snapshot.jobs)
}

export function profileLabel(profile) {
  return t(profile?.label || profile?.name || profile?.profile_id || "未配置执行方案")
}

export function modelIdentity(session) {
  return session?.actual_model ? t("实际模型：{p0}", { p0: session.actual_model }) : t("实际模型尚未确认")
}

export function nativeSessionLabel(session) {
  return session?.native_session_id ? t("原生会话：{p0}", { p0: session.native_session_id }) : t("尚无原生会话标识")
}
