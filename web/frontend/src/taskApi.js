import { publishWorkspaceRead, markWorkspaceReadFailed } from './workspaceReadFeed.js'

export class TaskApiError extends Error {
  constructor(message, { status = 0, code = 'request_failed', blockers = [], currentVersion = null, uncertain = false, detail = null } = {}) {
    super(message)
    this.name = 'TaskApiError'
    this.status = status
    this.code = code
    this.blockers = Array.isArray(blockers) ? blockers : []
    this.currentVersion = currentVersion
    this.uncertain = uncertain
    this.detail = detail
  }
}

const defaultApiKey = () => {
  try { return globalThis.localStorage?.getItem('phoenix_api_key') || '' }
  catch { return '' }
}

export function createTaskApi({ fetchImpl = (...args) => globalThis.fetch(...args), getApiKey = defaultApiKey,
  makeId = () => globalThis.crypto.randomUUID() } = {}) {
  let csrfToken = ''
  let sessionPromise = null
  const uncertainWrites = new Map()

  const request = async (path, { method = 'GET', data, idempotencyKey, signal, timeoutMs = 30000 } = {}) => {
    const mutating = method !== 'GET'
    if (mutating && !csrfToken) await session()
    const headers = { Accept: 'application/json' }
    const apiKey = getApiKey()
    if (apiKey) headers.Authorization = `Bearer ${apiKey}`
    const body = data === undefined ? undefined : JSON.stringify(data)
    const signature = `${method}:${path}:${body || ''}`
    if (mutating) {
      headers['Content-Type'] = 'application/json'
      headers['X-Phoenix-CSRF'] = csrfToken
      headers['Idempotency-Key'] = idempotencyKey || uncertainWrites.get(signature) || makeId()
    }
    let response
    try {
      const effectiveTimeout = Number.isFinite(Number(timeoutMs)) && Number(timeoutMs) > 0 ? Number(timeoutMs) : 30000
      const timeout = globalThis.AbortSignal?.timeout?.(effectiveTimeout)
      const requestSignal = signal && timeout && globalThis.AbortSignal?.any
        ? globalThis.AbortSignal.any([signal, timeout]) : signal || timeout
      response = await fetchImpl(`/api/collaboration${path}`, {
        method, headers, body, credentials: 'same-origin', cache: 'no-store',
        signal: requestSignal,
      })
    } catch {
      if (!mutating) markWorkspaceReadFailed(path)
      if (mutating) uncertainWrites.set(signature, headers['Idempotency-Key'])
      throw new TaskApiError(mutating
        ? '连接中断，操作是否已保存尚不确定。请先刷新核对；原样重试会沿用同一操作编号。'
        : '无法连接协作服务，请检查服务后刷新。', { code: 'network_error', uncertain: mutating })
    }
    let payload
    try { payload = await response.json() }
    catch {
      if (!mutating) markWorkspaceReadFailed(path)
      if (mutating) uncertainWrites.set(signature, headers['Idempotency-Key'])
      throw new TaskApiError('服务返回了无法读取的结果，请刷新核对记录。', {
        status: response.status, code: 'invalid_response', uncertain: mutating,
      })
    }
    if (!response.ok) {
      if (!mutating) markWorkspaceReadFailed(path)
      if (mutating && response.status >= 500) uncertainWrites.set(signature, headers['Idempotency-Key'])
      else uncertainWrites.delete(signature)
      const detail = payload?.detail
      const message = typeof detail === 'string' ? detail
        : typeof detail?.message === 'string' ? detail.message
          : Array.isArray(detail) ? detail.map((item) => item.msg).filter(Boolean).join('；')
            : '操作未完成，请检查输入或刷新记录。'
      if (response.status === 403) csrfToken = ''
      throw new TaskApiError(message, {
        status: response.status, code: detail?.code || 'request_failed',
        blockers: detail?.blockers, currentVersion: detail?.current_version ?? null,
        uncertain: mutating && response.status >= 500,
        detail: detail && typeof detail === 'object' ? detail : null,
      })
    }
    uncertainWrites.delete(signature)
    if (!mutating) publishWorkspaceRead(path, payload)
    return payload
  }

  const session = async () => {
    if (!sessionPromise) {
      sessionPromise = request('/session').then((payload) => {
        if (typeof payload?.csrf_token !== 'string' || !payload.csrf_token) {
          throw new TaskApiError('会话校验信息缺失，写入操作保持关闭。', { code: 'invalid_session' })
        }
        csrfToken = payload.csrf_token
        return payload
      }).finally(() => { sessionPromise = null })
    }
    return sessionPromise
  }
  const id = (value) => encodeURIComponent(value)
  const post = (path, data, options = {}) => request(path, { method: 'POST', data, ...options })
  return {
    request,
    session,
    board: (projectId) => request(`/board${projectId ? `?project_id=${id(projectId)}` : ''}`),
    projects: () => request('/projects'),
    createProject: (data, options) => post('/projects', data, options),
    createGoal: (projectId, data, options) => post(`/projects/${id(projectId)}/goals`, data, options),
    createTask: (data, options) => post('/tasks', data, options),
    task: (taskId) => request(`/tasks/${id(taskId)}`),
    createPlan: (taskId, data, options) => post(`/tasks/${id(taskId)}/plans`, data, options),
    approve: (data, options) => post('/approvals', data, options),
    message: (taskId, data, options) => post(`/tasks/${id(taskId)}/messages`, data, options),
    importReport: (taskId, data, options) => post(`/tasks/${id(taskId)}/reports/import`, data, options),
    action: (taskId, data, options) => post(`/tasks/${id(taskId)}/actions`, data, options),
    events: (taskId, afterSeq = 0) => request(`/tasks/${id(taskId)}/events?after_seq=${id(afterSeq)}`),
    handoff: (taskId) => request(`/tasks/${id(taskId)}/handoff`),
    createIdea: (data, options) => post('/inbox', data, options),
    promoteIdea: (ideaId, data, options) => post(`/inbox/${id(ideaId)}/promote`, data, options),
  }
}

export default createTaskApi()
