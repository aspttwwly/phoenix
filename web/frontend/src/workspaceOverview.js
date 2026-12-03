import { t } from './i18n.js'

// Read-only presentation data. Each source fails independently and keeps unknowns explicit.
export async function loadWorkspaceOverview({ taskApi, api } = {}) {
  const sources = [
    { key: 'projects', label: '项目列表', read: () => taskApi.projects(), valid: Array.isArray },
    { key: 'tasks', label: '任务列表', read: () => taskApi.request('/tasks'), valid: Array.isArray },
    { key: 'summary', label: '运行统计', read: () => api.getSummary(), axios: true,
      valid: (value) => value !== null && typeof value === 'object' && !Array.isArray(value) },
    { key: 'runs', label: '最近运行', read: () => api.listRuns({ limit: 5 }), axios: true, valid: Array.isArray },
  ]
  const settled = await Promise.allSettled(sources.map((source) => Promise.resolve().then(source.read)))
  const result = { projects: null, tasks: null, summary: null, runs: null, errors: [] }
  settled.forEach((entry, index) => {
    const source = sources[index]
    if (entry.status !== 'fulfilled') {
      result.errors.push(`${source.label}读取失败`)
      return
    }
    const value = source.axios ? entry.value?.data : entry.value
    if (!source.valid(value)) {
      result.errors.push(`${source.label}返回格式无法识别`)
      return
    }
    result[source.key] = value
  })
  return result
}

export function taskLink(task) {
  const parameters = []
  for (const name of ['project_id', 'task_id']) {
    const value = task?.[name]
    if (typeof value === 'string' && value.trim()) parameters.push(`${name}=${encodeURIComponent(value.trim())}`)
  }
  return `/tasks${parameters.length ? `?${parameters.join('&')}` : ''}`
}

const taskStatuses = {
  planning: '待规划',
  ready: '待执行',
  implementing: '实施中',
  review_pending: '待复核',
  acceptance_pending: '待验收',
  completed: '已归档',
}

export function taskStatusLabel(status) {
  if (typeof status !== 'string' || !status.trim()) return t('状态未知')
  return Object.hasOwn(taskStatuses, status) ? t(taskStatuses[status]) : status
}
