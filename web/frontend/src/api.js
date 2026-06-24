import axios from 'axios'

const api = axios.create({
  baseURL: '/api',
  timeout: 300000, // 5 min for long committee runs
  headers: { 'Content-Type': 'application/json' },
})

// Attach API key if set
api.interceptors.request.use((config) => {
  const key = localStorage.getItem('phoenix_api_key')
  if (key) {
    config.headers.Authorization = `Bearer ${key}`
  }
  return config
})

export default {
  // Runs
  startRun: (data) => api.post('/runs', data),
  listRuns: (params) => api.get('/runs', { params }),
  getRun: (id) => api.get(`/runs/${id}`),
  getRunReport: (id) => api.get(`/runs/${id}/report`),
  deleteRun: (id) => api.delete(`/runs/${id}`),

  // Reports
  searchReports: (params) => api.get('/reports', { params }),
  getLatestReport: () => api.get('/reports/latest'),

  // Metrics
  getSummary: () => api.get('/metrics/summary'),
  getModelMetrics: () => api.get('/metrics/models'),
  getModeMetrics: () => api.get('/metrics/modes'),
  getCostMetrics: () => api.get('/metrics/cost'),

  // Config
  getConfig: () => api.get('/config'),
  updateConfig: (data) => api.put('/config', data),
  listProviders: () => api.get('/config/providers'),
  createProvider: (name, data) => api.post(`/config/providers/${name}`, data),
  updateProvider: (name, data) => api.put(`/config/providers/${name}`, data),
  deleteProvider: (name) => api.delete(`/config/providers/${name}`),
  listModels: () => api.get('/config/models'),
  createModel: (name, data) => api.post(`/config/models/${name}`, data),
  updateModel: (name, data) => api.put(`/config/models/${name}`, data),
  deleteModel: (name) => api.delete(`/config/models/${name}`),
  listRoles: () => api.get('/config/roles'),
  createRole: (id, data) => api.post(`/config/roles/${id}`, data),
  updateRole: (id, data) => api.put(`/config/roles/${id}`, data),
  deleteRole: (id) => api.delete(`/config/roles/${id}`),

  // Patch
  proposePatch: (data) => api.post('/patch/propose', data),
  reviewPatch: (data) => api.post('/patch/review', data),

  // Autopilot
  startAutopilot: (data) => api.post('/autopilot/start', data),
  stopAutopilot: () => api.post('/autopilot/stop'),
  getAutopilotStatus: () => api.get('/autopilot/status'),
  listStagePlans: () => api.get('/autopilot/stage-plans'),

  // Research
  listProjects: () => api.get('/research/projects'),
  createProject: (data) => api.post('/research/projects', data),
  getProject: (id) => api.get(`/research/projects/${id}`),
  addHypothesis: (id, data) => api.post(`/research/projects/${id}/hypotheses`, data),
  addEvidence: (id, data) => api.post(`/research/projects/${id}/evidence`, data),

  // Health
  health: () => api.get('/health'),
}
