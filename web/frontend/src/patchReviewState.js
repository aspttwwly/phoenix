import { t, getLocale } from './i18n.js'

const VERDICTS = {
  APPROVE: { label: '模型复核意见：通过', className: 'text-green-600' },
  ISSUES: { label: '模型复核意见：有问题', className: 'text-amber-600' },
  NEEDS_DECISION: { label: '模型复核意见：待决定', className: 'text-amber-600' },
  UNVERIFIED: { label: '复核意见：未验证', className: 'text-faint' },
}

export const unavailablePatchActions = [
  { id: 'apply', label: 'Apply · 应用', reason: '网页尚未接通受控补丁应用流程。' },
  { id: 'verify', label: 'Verify · 验证', reason: '网页尚未接通实际测试与证据采集流程。' },
  { id: 'rollback', label: 'Rollback · 回滚', reason: '网页尚未接通补丁回滚流程。' },
]

// API-call success is separate from a qualified model review opinion.
export function patchReviewState(result) {
  const record = result && typeof result === 'object' ? result : {}
  const transportOk = record.transport_ok === false || record.ok === false
    ? false
    : record.transport_ok === true || record.ok === true ? true : null
  const requested = typeof record.verdict === 'string' ? record.verdict.trim().toUpperCase() : ''
  const qualified = record.transport_ok === true && record.ok !== false
    && record.report_valid === true && record.subject_match === true && record.evidence_valid === true
  const verdict = qualified && Object.hasOwn(VERDICTS, requested) ? requested : 'UNVERIFIED'
  const notes = []
  if (record.transport_ok !== true || record.ok === false) notes.push(t('模型调用尚未确认成功'))
  if (record.report_valid !== true) notes.push(t('复核报告尚未核验'))
  if (record.subject_match !== true) notes.push(t('复核对象尚未匹配'))
  if (record.evidence_valid !== true) notes.push(t('证据引用尚未核验'))
  if (!Object.hasOwn(VERDICTS, requested)) notes.push(t('未取得明确的复核结论'))
  if (typeof record.reason === 'string' && record.reason.trim()) notes.push(record.reason.trim())
  return {
    verdict,
    label: t(VERDICTS[verdict].label),
    className: VERDICTS[verdict].className,
    transportOk,
    callLabel: t(transportOk === true ? '模型调用成功' : transportOk === false ? '模型调用失败' : '模型调用状态未知'),
    callClass: transportOk === true ? 'text-blue-600' : transportOk === false ? 'text-red-500' : 'text-faint',
    reason: notes.join(getLocale() === 'en' ? '; ' : '；'),
  }
}

export function patchReviewPresentation(payload) {
  const response = payload && typeof payload === 'object' ? payload : {}
  const reviews = (Array.isArray(response.reviews) ? response.reviews : []).map((review) => ({
    alias: typeof review?.alias === 'string' ? review.alias : t('未知模型'),
    output: typeof review?.output === 'string' ? review.output : '',
    ...patchReviewState(review),
  }))
  let summary = patchReviewState(response)
  if (summary.verdict === 'APPROVE' && (!reviews.length || reviews.some((review) => review.verdict !== 'APPROVE'))) {
    summary = {
      ...summary,
      verdict: 'UNVERIFIED',
      label: t(VERDICTS.UNVERIFIED.label),
      className: VERDICTS.UNVERIFIED.className,
      reason: t('缺少逐项通过的有效复核报告，不能据汇总状态认定通过。'),
    }
  }
  return { summary, reviews }
}

export function patchErrorMessage(error) {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail.message === 'string' && detail.message.trim()) return detail.message
  if (detail?.code === 'not_implemented') return '该网页操作暂未接通，请使用已验证的受控流程。'
  if (Array.isArray(detail)) {
    const messages = detail.map((entry) => entry?.msg).filter((message) => typeof message === 'string')
    if (messages.length) return messages.join('；')
  }
  return typeof error?.message === 'string' ? error.message : '请求失败，请检查连接后重试。'
}
