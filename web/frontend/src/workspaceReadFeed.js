// A presentation-only feed of GET responses the application already reads.
// Never retain source reports, model replies, credentials or editable drafts.
const TASK_FIELDS = ['task_id', 'project_id', 'title', 'status', 'version', 'updated_at', 'engineering_result',
  'completion_kind', 'release_authorized', 'current_role', 'next_step']
const ACTIVE_JOBS = new Set(['queued', 'claimed', 'dispatching', 'running', 'cancel_requested'])
const UNKNOWN_JOBS = new Set(['dispatch_unknown', 'state_unknown'])
const scalar = value => value === null || ['string', 'number', 'boolean'].includes(typeof value)
const identity = value => typeof value === 'string' && value.length > 0 && value.length <= 128
const versioned = value => value && typeof value === 'object' && identity(value.task_id)
  && Number.isSafeInteger(value.version) && value.version >= 0

function readTarget(path) {
  if (typeof path !== 'string') return null
  const clean = path.split('?')[0]
  if (clean === '/tasks') return { kind: 'tasks' }
  const task = clean.match(/^\/tasks\/([^/]+)$/)
  if (task) return { kind: 'task', taskId: task[1] }
  const engineering = clean.match(/^\/engineering\/tasks\/([^/]+)$/)
  return engineering ? { kind: 'engineering', taskId: engineering[1] } : null
}

export function createWorkspaceReadFeed() {
  const tasks = new Map(), engineering = new Map(), listeners = new Set()
  let status = 'loading'
  const snapshot = () => Object.freeze({ status, tasks: Object.freeze([...tasks.values()]),
    engineering: Object.freeze([...engineering.values()]) })
  const notify = () => {
    const value = snapshot()
    for (const listener of listeners) { try { listener(value) } catch { /* UI observers must never change transport outcomes. */ } }
  }
  const merge = (target, incoming) => {
    const previous = target.get(incoming.task_id)
    if (previous && previous.version > incoming.version) return
    target.set(incoming.task_id, Object.freeze({ ...incoming, record_verified: true }))
    // Keep this decorative summary bounded, without changing application records.
    if (target.size > 300) target.delete(target.keys().next().value)
  }
  const fail = path => {
    const target = readTarget(path)
    if (!target) return false
    if (target.kind === 'engineering') {
      const previous = engineering.get(target.taskId)
      engineering.set(target.taskId, Object.freeze({ ...previous, task_id: target.taskId, record_verified: false }))
      if (engineering.size > 300) engineering.delete(engineering.keys().next().value)
    } else {
      status = 'unverified'
      for (const [id, previous] of tasks) {
        if (target.kind === 'tasks' || id === target.taskId) tasks.set(id, Object.freeze({ ...previous, record_verified: false }))
      }
    }
    notify()
    return true
  }
  const publish = (path, payload) => {
    const target = readTarget(path)
    if (!target) return false
    if (target.kind === 'engineering') {
      if (!versioned(payload) || payload.task_id !== target.taskId || typeof payload.state !== 'string'
        || typeof payload.engineering_result !== 'string' || !Array.isArray(payload.jobs)
        || !Array.isArray(payload.findings) || !Array.isArray(payload.allowed_actions)) return fail(path)
      merge(engineering, { task_id: payload.task_id, version: payload.version, state: payload.state,
        engineering_result: payload.engineering_result, current_delivery_id: payload.current_delivery_id,
        allowed_actions: Object.freeze(payload.allowed_actions.filter(value => typeof value === 'string')),
        open_findings: payload.findings.filter(item => item && item.status !== 'resolved').length,
        has_unknown_job: payload.jobs.some(item => UNKNOWN_JOBS.has(item?.status) && !item.resolved_at),
        has_active_job: payload.jobs.some(item => ACTIVE_JOBS.has(item?.status)),
      })
    } else {
      const values = target.kind === 'tasks' ? payload : [payload]
      if (!Array.isArray(values) || !values.every(item => versioned(item) && typeof item.title === 'string' && typeof item.status === 'string')
        || (target.kind === 'task' && payload?.task_id !== target.taskId)) return fail(path)
      if (target.kind === 'tasks') {
        const present = new Set(values.map(item => item.task_id))
        for (const [id, previous] of tasks) {
          if (!present.has(id)) tasks.set(id, Object.freeze({ ...previous, record_verified: false }))
        }
      }
      const observed = target.kind === 'tasks' ? values.slice().sort((left, right) =>
        Number(left.status === 'completed') - Number(right.status === 'completed')
          || String(right.updated_at || '').localeCompare(String(left.updated_at || ''))).slice(0, 300) : values
      for (const item of observed) {
        const projected = {}
        for (const key of TASK_FIELDS) if (Object.hasOwn(item, key) && scalar(item[key])) projected[key] = item[key]
        projected.blocked_reasons = Object.freeze((Array.isArray(item.blocked_reasons) ? item.blocked_reasons : []).filter(value => typeof value === 'string'))
        merge(tasks, projected)
      }
      status = 'ready'
    }
    notify()
    return true
  }
  return { snapshot, publish, fail, subscribe(listener) {
    if (typeof listener !== 'function') return () => {}
    listeners.add(listener)
    try { listener(snapshot()) } catch { /* Optional UI observer. */ }
    return () => listeners.delete(listener)
  } }
}

export const workspaceReads = createWorkspaceReadFeed()
export const publishWorkspaceRead = (path, payload) => workspaceReads.publish(path, payload)
export const markWorkspaceReadFailed = path => workspaceReads.fail(path)
