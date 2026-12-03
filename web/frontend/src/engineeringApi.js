import taskApi, { createTaskApi } from './taskApi.js'

export function createEngineeringApi(options = {}) {
  const transport = options.transport || createTaskApi(options)
  const id = (value) => encodeURIComponent(value)
  const request = (path, options) => transport.request(`/engineering${path}`, options)
  return {
    profiles: (options) => request('/profiles', options),
    task: (taskId, options) => request(`/tasks/${id(taskId)}`, options),
    job: (jobId, options) => request(`/jobs/${id(jobId)}`, options),
    events: (taskId, afterSeq = 0, options) => request(`/tasks/${id(taskId)}/events?after_seq=${id(afterSeq)}`, options),
    handoff: (taskId, options) => request(`/tasks/${id(taskId)}/handoff`, options),
    command: (taskId, data, options = {}) => request(`/tasks/${id(taskId)}/commands`, { method: 'POST', data, ...options }),
    resolve: (jobId, data, options = {}) => request(`/jobs/${id(jobId)}/resolve`, { method: 'POST', data, ...options }),
  }
}

export default createEngineeringApi({ transport: taskApi })
