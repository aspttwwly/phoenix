<template>
  <div class="flex h-screen overflow-hidden">
    <!-- Sidebar -->
    <nav class="w-56 shrink-0 bg-gray-900 border-r border-gray-800 flex flex-col">
      <div class="p-4 border-b border-gray-800">
        <h1 class="text-xl font-bold text-orange-400">🔥 Phoenix</h1>
        <p class="text-xs text-gray-500 mt-1">AI Command Center</p>
      </div>
      <div class="flex-1 py-2 overflow-y-auto">
        <router-link
          v-for="route in navRoutes"
          :key="route.path"
          :to="route.path"
          class="flex items-center gap-3 px-4 py-2.5 text-sm transition-colors"
          :class="route.path === $route.path ? 'bg-gray-800 text-orange-400 font-medium' : 'text-gray-400 hover:bg-gray-800/50 hover:text-gray-200'"
        >
          <span class="text-lg">{{ route.meta.icon }}</span>
          <span>{{ route.meta.label }}</span>
        </router-link>
      </div>
      <div class="p-3 border-t border-gray-800">
        <div class="flex items-center gap-2 text-xs text-gray-500">
          <span class="inline-block w-2 h-2 rounded-full" :class="connected ? 'bg-green-500' : 'bg-red-500'"></span>
          {{ connected ? 'Connected' : 'Disconnected' }}
        </div>
      </div>
    </nav>

    <!-- Main content -->
    <main class="flex-1 overflow-y-auto bg-gray-950">
      <router-view />
    </main>
  </div>
</template>

<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import { routes } from './router.js'
import api from './api.js'

const navRoutes = routes
const connected = ref(false)

let ws = null

onMounted(async () => {
  // Check API health
  try {
    await api.health()
    connected.value = true
  } catch {
    connected.value = false
  }

  // Connect WebSocket
  try {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
    ws = new WebSocket(`${proto}//${location.host}/ws`)
    ws.onopen = () => (connected.value = true)
    ws.onclose = () => (connected.value = false)
  } catch {
    // WebSocket not critical
  }
})

onUnmounted(() => {
  if (ws) ws.close()
})
</script>
