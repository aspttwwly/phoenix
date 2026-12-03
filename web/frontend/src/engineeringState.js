import { t } from './i18n.js'

export const engineeringActions = {
  get prepare_workspace() { return t("准备隔离区") }, get request_model_proposal() { return t("请求模型提议（不应用）") }, get create_proposal() { return t("登记补丁提议") },
  get approve_proposal() { return t("批准当前提议") }, get reject_proposal() { return t("否决当前提议") }, get apply_proposal() { return t("应用已批准提议") },
  get register_experiment() { return t("登记固定回测方法") }, get run_tests() { return t("运行测试") }, get run_backtest() { return t("运行回测") },
  get request_review() { return t("请求独立复核") }, get request_rework() { return t("登记逐项返工") }, get request_acceptance() { return t("请求工程验收") },
  get rollback() { return t("请求恢复已登记交付") },
}

export const engineeringActionLabel = (action) => engineeringActions[action] || t("未知工程动作")
export const engineeringStatusLabel = (status) => ({
  get queued() { return t("已排队，尚未执行") }, get claimed() { return t("已领取，尚未确认执行") }, get running() { return t("正在执行此单项动作") },
  get dispatching() { return t("正在派发，结果待确认") }, get completed() { return t("此单项作业结束（不代表工程验收）") }, get succeeded() { return t("此单项作业成功（不代表工程验收）") },
  get failed() { return t("此单项作业失败") }, get blocked() { return t("此单项作业被阻断") }, get dispatch_unknown() { return t("执行结果未知，需核查") }, get state_unknown() { return t("执行结果未知，需核查") },
  get cancel_requested() { return t("已请求停止，尚未确认结束") }, get cancelled() { return t("已取消") },
})[status] || t("状态未知，需核查")

export function validEngineeringSnapshot(snapshot, taskId) {
  return snapshot?.task_id === taskId && Number.isSafeInteger(snapshot.version) && snapshot.version >= 0
    && ['proposals', 'deliveries', 'experiments', 'validations', 'reviews', 'findings', 'acceptances', 'jobs', 'allowed_actions', 'blocked_reasons']
      .every((field) => Array.isArray(snapshot[field]))
}

export function engineeringHasPendingJob(snapshot) {
  return (snapshot?.jobs || []).some((job) => ['queued', 'claimed', 'dispatching', 'running', 'cancel_requested'].includes(job.status)
    || canResolveEngineeringUnknown(job))
}

export const canResolveEngineeringUnknown = (job) => ['dispatch_unknown', 'state_unknown'].includes(job?.status) && !job.resolved_at

export function engineeringCanAction(snapshot, action) {
  return Object.hasOwn(engineeringActions, action) && snapshot?.allowed_actions?.includes(action)
    && engineeringAdapterId(snapshot) !== null
    && !engineeringHasPendingJob(snapshot)
}

export function engineeringResultLabel(snapshot) {
  return snapshot?.engineering_result === 'passed' ? t("工程验收已通过（以固定交付为准）") : t("工程尚未验证通过")
}

export const engineeringResearchLabel = (value) => ({
  get supported() { return t("研究假设获得支持") }, get positive() { return t("研究假设获得支持") }, get not_supported() { return t("研究假设未获支持") }, get negative() { return t("否定性研究结果") },
  get unverified() { return t("研究结果未验证") }, get not_applicable() { return t("研究回测不适用（纯工程任务）") },
})[value] || t("研究结果未知或尚未登记")

export function engineeringAdapterId(snapshot) {
  if (snapshot && Object.hasOwn(snapshot, 'adapter_status') && snapshot.adapter_status !== 'registered') return null
  if (snapshot && Object.hasOwn(snapshot, 'selected_adapter_id')) {
    return ['recoverable_sample_v1', 'research_integrity_pilot_v1', 'mr_ex01_v1', 'mr_ex02_v1', 'mr_ex03_v1'].includes(snapshot.selected_adapter_id)
      ? snapshot.selected_adapter_id : null
  }
  const identifier = snapshot?.selected_adapter_id || snapshot?.workspace?.adapter_id || 'recoverable_sample_v1'
  return ['recoverable_sample_v1', 'research_integrity_pilot_v1', 'mr_ex01_v1', 'mr_ex02_v1', 'mr_ex03_v1'].includes(identifier) ? identifier : null
}

export function engineeringCanSupplementEvidence(snapshot, reviewId) {
  const review = snapshot?.reviews?.find((item) => item.review_id === reviewId)
  return Boolean(review && !review.stale && typeof snapshot.current_delivery_id === 'string'
    && snapshot.current_delivery_id.length > 0 && review.delivery_id === snapshot.current_delivery_id
    && ['unverified', 'needs_decision'].includes(review.verdict))
}

export function engineeringBlockerLabel(reason) {
  if (reason === 'approval_binding_changed') {
    return t("批准的目标或计划已改变，旧副本和证据继续保留。请先核查在途执行，再新建任务绑定新目标和计划；当前版本尚不支持在原任务重建。")
  }
  return typeof reason === 'string' ? reason : JSON.stringify(reason)
}

export function engineeringEvidenceLabel(record) {
  if (record?.stale === true) return t("已过期，必须重新验证")
  return ({ get passed() { return t("服务记录通过") }, get failed() { return t("服务记录失败") }, get pass() { return t("结论通过") }, get rework() { return t("要求返工") },
    get needs_decision() { return t("存在待决策事项") }, get unverified() { return t("未验证") } })[record?.verdict || record?.status] || t("结论未核实")
}

export const findingStatusLabel = (status) => ({
  get open() { return t("待处理") }, get fixed_reported() { return t("已报告修复，待独立核验") }, get disputed() { return t("存在争议") },
  get needs_decision() { return t("需要决策") }, get resolved() { return t("已由后续复核闭合") },
})[status] || t("问题状态未知")

export function publicEngineeringProfiles(profiles, role) {
  return (Array.isArray(profiles) ? profiles : []).filter((profile) => Array.isArray(profile.roles) && profile.roles.includes(role))
}
