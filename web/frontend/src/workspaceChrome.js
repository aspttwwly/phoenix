import { t } from './i18n.js'
import { GEOMETRY_SCENES } from './geometryScenes.js'

const ROUTES = ['/', '/tasks', '/chat', '/patch', '/autopilot', '/reports', '/metrics', '/research', '/settings', '/operations']
const taskStages = { planning: '待规划', ready: '待执行', implementing: '实施中', review_pending: '待复核', acceptance_pending: '待验收' }
const nextActions = {
  request_acceptance: '人工请求逐项工程验收', request_review: '人工请求独立复核',
  apply_proposal: '单独应用已批准补丁，再运行检查', approve_proposal: '核对准确补丁并决定是否批准',
  run_tests: '为当前交付运行固定检查', request_model_proposal: '人工请求实施提议', prepare_workspace: '审批后准备独立副本',
}
const hash = text => [...String(text).slice(0, 256)].reduce((value, letter) => ((value * 31) + letter.codePointAt(0)) >>> 0, 0)
const briefText = (value, limit = 100) => {
  const text = typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : ''
  return text.length > limit ? text.slice(0, limit - 1) + '…' : text
}

export function routeGeometryScene(path, optionKey = '') {
  const index = Math.max(0, ROUTES.indexOf(path))
  const offset = optionKey ? 1 + hash(optionKey) % (GEOMETRY_SCENES.length - 1) : 0
  return GEOMETRY_SCENES[(index + offset) % GEOMETRY_SCENES.length].id
}

// Read only known choice controls. Never inspect text entry, drafts or submit buttons.
export function geometryOptionFromEvent(event) {
  const target = event?.target
  if (!target?.closest) return null
  if (event.type === 'change') {
    const control = target.closest('select, input[type="checkbox"], input[type="radio"]')
    if (!control || control.disabled) return null
    const page = control.closest('.workspace-page')
    const index = page ? [...page.querySelectorAll('select, input[type="checkbox"], input[type="radio"]')].indexOf(control) : 0
    const field = control.tagName === 'SELECT' ? String(control.value).slice(0, 128) : String(control.checked)
    return `${control.tagName}:${control.name || control.className || control.id || 'choice'}:${index}:${field}`
  }
  const button = target.closest('.settings-tabs button, .mode-switch button, .conversation-roles button, .project-list button')
  if (!button || button.disabled) return null
  const group = button.parentElement
  const index = [...group.querySelectorAll('button')].indexOf(button)
  return `${String(group.className).slice(0, 80)}:${index}`
}

function currentTask(records, preferred) {
  if (preferred) return records.find(item => item.task_id === preferred)
  return records.slice().sort((left, right) => {
    const verified = Number(right.record_verified === true) - Number(left.record_verified === true)
    const ongoing = Number(left.status === 'completed') - Number(right.status === 'completed')
    return verified || ongoing || String(right.updated_at || '').localeCompare(String(left.updated_at || ''))
  })[0]
}

export function buildWorkspaceTicker(snapshot, preferredTaskId = '', connected = true) {
  const tasks = Array.isArray(snapshot?.tasks) ? snapshot.tasks : []
  const task = currentTask(tasks, preferredTaskId)
  const engine = snapshot?.engineering?.find(item => item.task_id === task?.task_id)
  const verified = connected && task?.record_verified === true && engine?.record_verified !== false
  const items = []
  if (!task) {
    const empty = snapshot?.status === 'ready' && connected && !preferredTaskId
    items.push({ id: 'task', text: t(empty ? '尚无任务记录，可在研发协作登记新任务。' : '任务摘要待核验，请查看当前页面的连接与读取状态。') })
  } else if (!verified) {
    items.push({ id: 'task', text: t('上次任务：{title} · 状态待核验', { title: briefText(task.title) }) })
    items.push({ id: 'next', text: t('下一步：核对服务连接并刷新当前任务，保留原记录。') })
  } else {
    const accepted = task.status === 'completed' && task.completion_kind === 'engineering_delivery' && task.engineering_result === 'passed'
      && (!engine || (engine.state === 'completed' && engine.engineering_result === 'passed'
        && !engine.has_unknown_job && !engine.has_active_job && engine.open_findings === 0))
    const status = accepted ? t('工程验收通过，已归档') : task.status === 'completed'
      ? t('已归档，工程结果以任务证据为准') : t(taskStages[task.status] || '任务状态待核验')
    items.push({ id: 'task', text: t('当前任务：{title} · {status}', { title: briefText(task.title), status }) })
    let next = briefText(task.next_step, 120) || (task.status === 'completed' ? t('查看归档证据；继续工作请新建任务') : t('查看批准范围，再人工选择下一阶段'))
    if (engine?.has_unknown_job) next = t('先人工核查结果未知的作业，再决定如何接续')
    else if (engine?.has_active_job) next = t('等待当前单项作业结果，再核对对应证据')
    else if (engine?.open_findings > 0) next = t('逐项回应复核问题，返工后重新测试')
    else if (task.status !== 'completed' && engine?.record_verified) {
      const action = Object.keys(nextActions).find(key => engine.allowed_actions.includes(key))
      if (action) next = t(nextActions[action])
    }
    items.push({ id: 'next', text: t('下一步：{step}', { step: next }) })
    const focus = engine?.has_unknown_job ? t('有执行结果未知的作业，需人工核查')
      : engine?.open_findings > 0 ? t('{count} 项复核问题仍待处理', { count: engine.open_findings })
        : task.blocked_reasons?.length ? t('任务存在阻塞，请在任务页核对具体原因')
          : accepted ? t('工程通过范围以固定交付为准，发布权限另行核对') : t('审批、补丁与测试需绑定同一交付')
    items.push({ id: 'focus', text: t('关注：{focus}', { focus }) })
  }
  items.push({ id: 'lesson', text: t('经验提示：应用补丁后，对当前交付重新测试，再独立验收。') })
  return items
}
