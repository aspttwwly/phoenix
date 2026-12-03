import taskApi, { createTaskApi } from './taskApi.js'

export function createQuantApi(options = {}) {
  const transport = options.transport || createTaskApi(options)
  const id = (value) => encodeURIComponent(value)
  const read = (path, reqOptions) => transport.request(`/quant${path}`, reqOptions)
  const post = (path, data, reqOptions) => transport.request(`/quant${path}`, {
    ...reqOptions,
    method: 'POST',
    data,
  })
  return {
    routes: (reqOptions) => read('/routes', reqOptions),
    project: (projectId, reqOptions) => read(`/projects/${id(projectId)}`, reqOptions),
    bind: (projectId, data, reqOptions) => post(`/projects/${id(projectId)}/bind`, data, reqOptions),
    createCard: (projectId, data, reqOptions) => post(`/projects/${id(projectId)}/cards`, data, reqOptions),
    card: (projectId, externalTaskId, revision = null, reqOptions = {}) => read(
      `/projects/${id(projectId)}/tasks/${id(externalTaskId)}${revision ? `?revision=${id(revision)}` : ''}`,
      reqOptions,
    ),
    dispatch: (projectId, externalTaskId, data, reqOptions) => post(
      `/projects/${id(projectId)}/tasks/${id(externalTaskId)}/dispatch`,
      data,
      reqOptions,
    ),
    handoff: (projectId, externalTaskId, data, reqOptions) => post(
      `/projects/${id(projectId)}/tasks/${id(externalTaskId)}/handoff`,
      data,
      reqOptions,
    ),
    retryDispatch: (projectId, handoffId, data, reqOptions) => post(
      `/projects/${id(projectId)}/handoffs/${id(handoffId)}/retry-dispatch`,
      data,
      reqOptions,
    ),
  }
}

export default createQuantApi({ transport: taskApi })
