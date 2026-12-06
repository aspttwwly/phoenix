<template>
  <div class="workspace-shell" :class="{ 'motion-reduced': reduceMotion, 'has-ticker': tickerEnabled }" @keydown.esc="menuOpen && closeMenu(true)">
    <a class="skip-link" href="#main-content">{{ $t('跳到主要内容') }}</a>
    <WorkspaceTicker v-if="tickerEnabled" :preferred-task-id="focusedTaskId" :connected="connected" />
    <header class="masthead">
      <RouterLink to="/studio" class="brand" :aria-label="$t('Phoenix 工作台首页')"><span class="brand-mark" aria-hidden="true"><img :src="brandMark" alt=""></span><span class="brand-name">Phoenix<span class="brand-period">.</span></span></RouterLink>
      <div class="masthead-context"><span class="mono-label">RESEARCH STUDIO</span></div>
      <div class="masthead-controls"><span class="connection-status" :class="{ online: connected }"><i aria-hidden="true"></i>{{ $t(connected ? '服务已连接' : '连接待确认') }}</span><button type="button" class="theme-toggle" data-testid="theme-toggle" :aria-pressed="workspaceTheme === 'dark'" :aria-label="$t(workspaceTheme === 'dark' ? '切换到浅色主题' : '切换到深色主题')" :title="$t(workspaceTheme === 'dark' ? '切换到浅色主题' : '切换到深色主题')" @click="toggleTheme">{{ $t(workspaceTheme === 'dark' ? '🌙 深色' : '☀ 浅色') }}</button><button type="button" class="ticker-toggle" data-testid="ticker-toggle" :aria-pressed="tickerEnabled" :aria-label="$t('切换顶部滚动字幕')" :title="$t('切换顶部滚动字幕')" @click="toggleTicker">{{ $t(tickerEnabled ? '字幕：开' : '字幕：关') }}</button><button type="button" class="motion-toggle" :aria-label="$t('减少视觉动效')" :aria-pressed="reduceMotion" :disabled="systemReduceMotion" :title="$t(systemReduceMotion ? '已遵循系统的减少动画设置' : '切换工作台视觉动效')" @click="toggleMotion">{{ $t(systemReduceMotion ? '系统静态' : reduceMotion ? '动态：关' : '动态：开') }}</button><button type="button" class="language-toggle" data-testid="locale-toggle" :aria-label="$t(locale === 'en' ? '切换到中文' : '切换到英文')" :title="$t(locale === 'en' ? '切换到中文' : '切换到英文')" :aria-pressed="locale === 'en'" @click="toggleLocale">{{ locale === 'en' ? '中文' : 'EN' }}</button><button type="button" ref="menuButton" class="menu-toggle" aria-controls="workspace-navigation" :aria-expanded="menuOpen" @click="menuOpen = !menuOpen">{{ $t(menuOpen ? '关闭 −' : '导航 +') }}</button></div>
    </header>
    <nav id="workspace-navigation" class="workspace-navigation workspace-navigation--studio" :class="{ 'is-open': menuOpen }" :aria-label="$t('工作台导航')" @keydown.esc="closeMenu(true)">
      <RouterLink v-for="(item, index) in primaryNavigation" :key="item.path" :to="item.path" :class="{ 'is-current': route.path === item.path }" :aria-current="route.path === item.path ? 'page' : undefined" @click="closeMenu()"><span class="nav-index">{{ String(index + 1).padStart(2, '0') }}</span><span class="nav-label">{{ $t(item.meta.label) }}</span><span class="nav-arrow" aria-hidden="true">↗</span></RouterLink>
      <div class="legacy-nav-group">
        <button type="button" class="legacy-nav-trigger" :class="{ 'is-current': isLegacyRoute }" :aria-expanded="legacyMenuOpen" @click="legacyMenuOpen = !legacyMenuOpen"><span class="nav-index">03</span><span class="nav-label">{{ $t('经典工程') }}</span><span class="legacy-nav-caret" aria-hidden="true">{{ legacyMenuOpen ? '▴' : '▾' }}</span></button>
        <div v-if="legacyMenuOpen" class="legacy-nav-dropdown">
          <RouterLink v-for="item in legacyNavigation" :key="item.path" :to="item.path" :class="{ 'is-current': route.path === item.path }" @click="closeMenu()"><span>{{ $t(item.meta.label) }}</span><span aria-hidden="true">↗</span></RouterLink>
        </div>
      </div>
    </nav>
    <div class="workspace-content" :class="{ 'with-route-geometry': showRouteGeometry }" :data-geometry-layout="geometryPresentation.layout" :style="geometryStyle">
      <main id="main-content" ref="mainContent" tabindex="-1" class="workspace-main" @click.capture="previewOptionGeometry" @change.capture="previewOptionGeometry"><RouterView /></main>
      <RouteGeometry v-if="showRouteGeometry" :route-path="route.path" :option-key="geometryOptionKey" :presentation="geometryPresentation" />
    </div>
    <footer class="workspace-footer"><span>PHOENIX / AI RESEARCH WORKSPACE</span><span>{{ $t('人工触发 · 决策留痕 · 持续协作') }}</span><span>LOCAL-FIRST ↗</span></footer>
  </div>
</template>
<script setup>
import { ref, computed, onMounted, onUnmounted, watch, nextTick, provide, readonly } from 'vue'
import { useRoute } from 'vue-router'
import { routes } from './router.js'
import api from './api.js'
import { locale, t, toggleLocale } from './i18n.js'
import WorkspaceTicker from './components/WorkspaceTicker.vue'
import RouteGeometry from './components/RouteGeometry.vue'
import { geometryOptionFromEvent } from './workspaceChrome.js'
import { routeGeometryPresentation, geometryPresentationStyle } from './geometryPresentation.js'
import { markWorkspaceReadFailed } from './workspaceReadFeed.js'
import brandMark from './assets/brand-phoenix.svg'
const route = useRoute()
const showRouteGeometry = computed(() => !['/', '/studio', '/tasks', '/autopilot', '/settings'].includes(route.path.replace(/\/$/, '') || '/'))
const focusedTaskId = ref('')
watch(() => route.query?.task_id, value => {
  if (typeof value === 'string' && /^task_[a-f0-9]{32}$/.test(value)) focusedTaskId.value = value
}, { immediate: true })
const primaryNavigation = computed(() => routes.filter(item => item?.meta?.primary))
const legacyNavigation = computed(() => routes.filter(item => item?.meta?.legacy))
const isLegacyRoute = computed(() => legacyNavigation.value.some(item => item.path === route.path))
const connected = ref(false), menuOpen = ref(false), legacyMenuOpen = ref(false), menuButton = ref(null), reduceMotion = ref(true)
const systemReduceMotion = ref(false)
const tickerEnabled = ref(false)
const workspaceTheme = ref('light')
provide('workspaceReduceMotion', readonly(reduceMotion))
provide('workspaceTheme', readonly(workspaceTheme))
const mainContent = ref(null)
const geometryOptionKey = ref('')
const geometryPresentation = computed(() => routeGeometryPresentation(route.path, geometryOptionKey.value))
const geometryStyle = computed(() => geometryPresentationStyle(geometryPresentation.value))
provide('workspaceGeometrySelection', readonly(geometryOptionKey))
const previewOptionGeometry = event => {
  const selection = geometryOptionFromEvent(event)
  if (selection !== null) geometryOptionKey.value = selection
}
let motionQuery, ws, disposed = false, motionOverride = null
const closeMenu = (returnFocus = false) => { menuOpen.value = false; legacyMenuOpen.value = false; if (returnFocus) menuButton.value?.focus() }
const syncMotion = () => { systemReduceMotion.value = motionQuery?.matches === true; reduceMotion.value = systemReduceMotion.value || (motionOverride ?? false) }
const toggleMotion = () => {
  if (systemReduceMotion.value) return
  motionOverride = !reduceMotion.value; reduceMotion.value = motionOverride
  try { localStorage.setItem('phoenix_reduce_motion', String(motionOverride)) } catch { /* Preference is optional. */ }
}
const applyWorkspaceTheme = (mode, broadcast = false) => {
  const next = mode === 'dark' ? 'dark' : 'light'
  workspaceTheme.value = next
  try { document?.documentElement?.setAttribute?.('data-theme', next) } catch { /* Optional in non-DOM test harness. */ }
  try { globalThis.localStorage?.setItem('phoenix_workspace_theme', next) } catch { /* Preference is optional. */ }
  if (broadcast) {
    const subMode = next === 'dark' ? 'obsidian' : 'linear'
    try {
      globalThis.localStorage?.setItem('phoenix_factory_theme', subMode)
      globalThis.localStorage?.setItem('phoenix_deepinfer_theme', subMode)
    } catch { /* ignore */ }
    try { globalThis.window?.dispatchEvent?.(new CustomEvent('phoenix-theme-change', { detail: { theme: next } })) } catch { /* ignore */ }
  }
}
const toggleTheme = () => {
  applyWorkspaceTheme(workspaceTheme.value === 'dark' ? 'light' : 'dark', true)
}
const toggleTicker = () => {
  tickerEnabled.value = !tickerEnabled.value
  try { localStorage.setItem('phoenix_ticker_enabled', String(tickerEnabled.value)) } catch { /* Preference is optional. */ }
}
const checkConnection = async () => {
  try { await api.health(); if (!disposed) connected.value = window.navigator?.onLine !== false }
  catch { if (!disposed) connected.value = false }
}
const markOffline = () => { connected.value = false; markWorkspaceReadFailed('/tasks') }
watch(() => route.path, async () => { geometryOptionKey.value = ''; closeMenu(); await nextTick(); mainContent.value?.focus({ preventScroll: true }) })
watch([() => route.meta.label, locale], () => { document.title = `Phoenix · ${t(route.meta.label || 'AI 研发协作工作台')}` }, { immediate: true })
onMounted(() => {
  motionQuery = window.matchMedia('(prefers-reduced-motion: reduce)')
  try { const stored = localStorage.getItem('phoenix_reduce_motion'); if (stored === 'true' || stored === 'false') motionOverride = stored === 'true' } catch { /* Use system preference. */ }
  try { tickerEnabled.value = localStorage.getItem('phoenix_ticker_enabled') === 'true' } catch { /* Default ticker off. */ }
  try {
    const savedTheme = localStorage.getItem('phoenix_workspace_theme')
    if (savedTheme === 'dark' || savedTheme === 'light') applyWorkspaceTheme(savedTheme, false)
    else applyWorkspaceTheme('light', false)
  } catch { /* Default light theme. */ }
  syncMotion(); motionQuery.addEventListener('change', syncMotion); checkConnection()
  window.addEventListener?.('offline', markOffline)
  window.addEventListener?.('online', checkConnection)
  try {
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    ws = new WebSocket(`${protocol}//${location.host}/ws`)
    ws.onopen = () => { if (!disposed) connected.value = window.navigator?.onLine !== false }
    ws.onclose = () => { if (!disposed) checkConnection() }
    ws.onerror = () => { if (!disposed) checkConnection() }
  } catch { /* HTTP health remains available without the event connection. */ }
})
onUnmounted(() => { disposed = true; motionQuery?.removeEventListener('change', syncMotion); window.removeEventListener?.('offline', markOffline); window.removeEventListener?.('online', checkConnection); if (ws) { ws.onopen = null; ws.onclose = null; ws.onerror = null; ws.close() } })
</script>
