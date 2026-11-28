/**
 * Dynamic, vendor-agnostic model identity & color palette helpers for Studio canvases.
 * Supports arbitrary new/future models and gracefully preserves retired historical models.
 */

const KNOWN_FAMILIES = [
  { key: 'gemini', match: /gemini|antigravity/i, color: '#0e8562', border: '#66b99e', tint: '#e7f5ef', shortRole: '跨界发散' },
  { key: 'deepseek', match: /deepseek|dsh-/i, color: '#4c7e0a', border: '#8fb456', tint: '#eef6dc', shortRole: '高频证伪' },
  { key: 'gpt', match: /gpt|codex|astra|openai/i, color: '#1b5fb5', border: '#75a3da', tint: '#e8f1fc', shortRole: '定靶迭代' },
  { key: 'qwen', match: /qwen/i, color: '#b86d04', border: '#dbab60', tint: '#fcf3e1', shortRole: '长记忆核查' },
  { key: 'claude', match: /claude|opus|sonnet|anthropic/i, color: '#6d3fa8', border: '#a985d8', tint: '#f2ecfa', shortRole: '规划 / 审计' },
  { key: 'jev', match: /jev|typesafe|systemone/i, color: '#8c5d08', border: '#cfb272', tint: '#faf3e1', shortRole: '预检哨兵' },
]

const DYNAMIC_PALETTE = [
  { color: '#0f766e', border: '#5fb0a8', tint: '#e6f5f3' },
  { color: '#2563eb', border: '#7da5f4', tint: '#eaf1fe' },
  { color: '#9333ea', border: '#c084f5', tint: '#f4ebfe' },
  { color: '#b45309', border: '#d99a56', tint: '#fbf2e7' },
  { color: '#be123c', border: '#e27b94', tint: '#fdebf0' },
  { color: '#3f6212', border: '#8da868', tint: '#eff5e4' },
]

const hashString = (str) => {
  let h = 2166136261
  const s = String(str || '')
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return Math.abs(h)
}

export function resolveModelStyle(identityText) {
  const hay = String(identityText || '').trim()
  for (const fam of KNOWN_FAMILIES) {
    if (fam.match.test(hay)) return fam
  }
  const slug = hay.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'custom'
  const pick = DYNAMIC_PALETTE[hashString(slug) % DYNAMIC_PALETTE.length]
  return { key: slug, ...pick, shortRole: '外部模型' }
}

export function candidateModelHaystack(cand) {
  const p = cand?.provenance || {}
  return `${p.route_id || ''} ${p.route_label || ''} ${p.source_label || ''} ${p.actual_model || ''} ${p.requested_model || ''}`.trim()
}

export function candidateModelKey(cand) {
  const p = cand?.provenance || {}
  const rid = String(p.route_id || '').trim()
  if (rid && !['manual', 'external', 'unknown'].includes(rid)) return rid
  const raw = String(p.actual_model || p.requested_model || p.route_label || p.source_label || '').trim()
  if (raw && raw !== '未确认') {
    const slug = raw.toLowerCase().replace(/[^a-z0-9._-]+/g, '-').replace(/^-|-$/g, '').slice(0, 48)
    if (slug) return `ext:${slug}`
  }
  return 'ext:unknown'
}

export function statusLabelZh(status) {
  if (status === 'probation') return '观察中'
  if (status === 'retired') return '已退役'
  return '在役'
}

export function roleLabelZh(slot) {
  const map = {
    diverge: '跨界发散',
    refine: '高频迭代',
    audit: '规划/审计',
    sentinel: '预检哨兵',
    delivery: '工程落地',
  }
  return map[slot] || slot
}
