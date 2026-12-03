import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/studio', name: 'studio', component: () => import('./views/StudioView.vue'), meta: { icon: '✦', label: '研究工作室', primary: true } },
  { path: '/tasks', name: 'tasks', component: () => import('./views/TaskBoardView.vue'), meta: { icon: '📋', label: '量化任务卡', primary: true } },
  { path: '/', name: 'home', component: () => import('./views/HomeView.vue'), meta: { icon: '🏠', label: '工作台', legacy: true } },
  { path: '/chat', name: 'chat', component: () => import('./views/ChatView.vue'), meta: { icon: '💬', label: '模型讨论', legacy: true } },
  { path: '/patch', name: 'patch', component: () => import('./views/PatchLabView.vue'), meta: { icon: '🔧', label: '补丁实验室', legacy: true } },
  { path: '/autopilot', name: 'autopilot', component: () => import('./views/AutopilotView.vue'), meta: { icon: '🤖', label: '阶段执行', legacy: true } },
  { path: '/reports', name: 'reports', component: () => import('./views/ReportsView.vue'), meta: { icon: '📋', label: '讨论报告', legacy: true } },
  { path: '/metrics', name: 'metrics', component: () => import('./views/MetricsView.vue'), meta: { icon: '📊', label: '调用指标', legacy: true } },
  { path: '/research', name: 'research', component: () => import('./views/ResearchView.vue'), meta: { icon: '🔬', label: '研究空间', legacy: true } },
  { path: '/operations', name: 'operations', component: () => import('./views/OperationsView.vue'), meta: { label: '运行与恢复', navigation: false, legacy: true } },
  { path: '/settings', name: 'settings', component: () => import('./views/SettingsView.vue'), meta: { icon: '⚙️', label: '设置', legacy: true } },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior(_to, _from, savedPosition) { return savedPosition || { top: 0 } },
})

export default router
export { routes }
