import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  { path: '/', name: 'home', component: () => import('./views/HomeView.vue'), meta: { icon: '🏠', label: 'Dashboard' } },
  { path: '/chat', name: 'chat', component: () => import('./views/ChatView.vue'), meta: { icon: '💬', label: 'Command Chat' } },
  { path: '/patch', name: 'patch', component: () => import('./views/PatchLabView.vue'), meta: { icon: '🔧', label: 'Patch Lab' } },
  { path: '/autopilot', name: 'autopilot', component: () => import('./views/AutopilotView.vue'), meta: { icon: '🤖', label: 'Autopilot' } },
  { path: '/reports', name: 'reports', component: () => import('./views/ReportsView.vue'), meta: { icon: '📋', label: 'Reports' } },
  { path: '/metrics', name: 'metrics', component: () => import('./views/MetricsView.vue'), meta: { icon: '📊', label: 'Metrics' } },
  { path: '/research', name: 'research', component: () => import('./views/ResearchView.vue'), meta: { icon: '🔬', label: 'Research' } },
  { path: '/settings', name: 'settings', component: () => import('./views/SettingsView.vue'), meta: { icon: '⚙️', label: 'Settings' } },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

export default router
export { routes }
