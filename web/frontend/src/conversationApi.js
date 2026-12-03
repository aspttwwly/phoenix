import taskApi, { createTaskApi } from './taskApi.js'

export function createConversationApi(options = {}) {
  const transport = options.transport || createTaskApi(options)
  const id = (value) => encodeURIComponent(value)
  const read = (path, options) => transport.request(`/conversations${path}`, options)
  const write = (path, data, options) => transport.request(`/conversations${path}`, {
    ...options, method: 'POST', data,
  })
  return {
    profiles: (options) => read('/profiles', options),
    task: (taskId, options) => read(`/tasks/${id(taskId)}`, options),
    job: (jobId, options) => read(`/jobs/${id(jobId)}`, options),
    handoff: (taskId, options) => read(`/tasks/${id(taskId)}/handoff`, options),
    events: (taskId, afterSeq = 0, options) => read(`/tasks/${id(taskId)}/events?after_seq=${id(afterSeq)}`, options),
    createSession: (taskId, data, options) => write(`/tasks/${id(taskId)}/sessions`, data, options),
    send: (taskId, data, options) => write(`/tasks/${id(taskId)}/messages`, data, options),
    recover: (taskId, sessionId, data, options) => write(`/tasks/${id(taskId)}/sessions/${id(sessionId)}/recover`, data, options),
    cancel: (jobId, data, options) => write(`/jobs/${id(jobId)}/cancel`, data, options),
    resolve: (jobId, data, options) => write(`/jobs/${id(jobId)}/resolve`, data, options),
  }
}

export default createConversationApi({ transport: taskApi })
