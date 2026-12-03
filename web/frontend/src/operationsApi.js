import taskApi, { createTaskApi } from './taskApi.js'

// Reuse the collaboration owner, CSRF and idempotency transport. There is
// intentionally no execution/start/stop method for the external research owner.
export function createOperationsApi(options = {}) {
  const transport = options.transport || createTaskApi(options)
  const id = value => encodeURIComponent(value)
  const request = (path, options) => transport.request(`/operations${path}`, options)
  const post = (path, data, options = {}) => request(path, { ...options, method: 'POST', data })
  return {
    status: (taskId, options) => request(`/status${taskId ? `?task_id=${id(taskId)}` : ''}`, options),
    backups: options => request('/backups', options),
    createBackup: (reason, options) => post('/backups', { reason }, options),
    verifyBackup: (packageId, options) => request(`/backups/${id(packageId)}/verification`, options),
    restoreBackup: (packageId, data, options) => post(`/backups/${id(packageId)}/restore`, data, options),
    activateRecovery: (data, options) => post('/recovery/activate', data, options),
    projectCatalog: options => request('/projects/catalog', options),
    connections: (projectId, options) => request(`/projects/connections${projectId ? `?project_id=${id(projectId)}` : ''}`, options),
    connectProject: (data, options) => post('/projects/connections', data, options),
    refreshConnection: (connectionId, data, options) => post(`/projects/connections/${id(connectionId)}/refresh`, data, options),
    observeConnection: (connectionId, options) => request(`/projects/connections/${id(connectionId)}/observation`, options),
    attachRun: (connectionId, data, options) => post(`/projects/connections/${id(connectionId)}/runs`, data, options),
    taskLinks: (taskId, options) => request(`/projects/tasks/${id(taskId)}/links`, options),
    verifyLink: (linkId, options) => request(`/projects/links/${id(linkId)}/verification`, options),
  }
}

export default createOperationsApi({ transport: taskApi })
