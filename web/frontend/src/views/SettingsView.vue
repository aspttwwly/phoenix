<template>
  <div class="p-6 space-y-6">
    <h2 class="text-2xl font-bold">Settings</h2>

    <!-- Tab bar -->
    <div class="flex gap-1 bg-gray-900 rounded-lg p-1 border border-gray-800 w-fit">
      <button v-for="tab in tabs" :key="tab.key" @click="activeTab = tab.key"
        class="px-4 py-1.5 text-sm rounded-md transition-colors"
        :class="activeTab === tab.key ? 'bg-gray-700 text-white font-medium' : 'text-gray-400 hover:text-gray-200'"
      >{{ tab.label }} ({{ Object.entries(tab.data).length }})</button>
    </div>

    <!-- Providers -->
    <div v-if="activeTab === 'providers'" class="space-y-3">
      <div v-for="[name, p] in Object.entries(config.providers)" :key="name" class="bg-gray-900 rounded-lg border border-gray-800 p-4">
        <div class="flex items-center justify-between mb-2">
          <span class="font-medium text-orange-400">{{ name }}</span>
          <div class="flex gap-2">
            <button @click="testProvider(name)" class="text-xs text-blue-400 hover:text-blue-300">Test</button>
            <button @click="deleteItem('providers', name)" class="text-xs text-red-400 hover:text-red-300">Delete</button>
          </div>
        </div>
        <div class="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs text-gray-400">
          <div><span class="text-gray-500">Type:</span> {{ p.type }}</div>
          <div><span class="text-gray-500">URL:</span> {{ p.base_url || '—' }}</div>
          <div><span class="text-gray-500">Local:</span> {{ p.local ? 'Yes' : 'No' }}</div>
          <div><span class="text-gray-500">Timeout:</span> {{ p.timeout_seconds }}s</div>
        </div>
      </div>
    </div>

    <!-- Models -->
    <div v-if="activeTab === 'models'" class="space-y-3">
      <div v-for="[name, m] in Object.entries(config.models)" :key="name" class="bg-gray-900 rounded-lg border border-gray-800 p-4">
        <div class="flex items-center justify-between mb-2">
          <span class="font-medium text-orange-400">{{ name }}</span>
          <button @click="deleteItem('models', name)" class="text-xs text-red-400 hover:text-red-300">Delete</button>
        </div>
        <div class="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs text-gray-400">
          <div><span class="text-gray-500">Provider:</span> {{ m.provider }}</div>
          <div><span class="text-gray-500">Model:</span> {{ m.model }}</div>
          <div><span class="text-gray-500">Roles:</span> {{ (m.roles || []).join(', ') }}</div>
          <div><span class="text-gray-500">Temp:</span> {{ m.temperature }}</div>
        </div>
      </div>
    </div>

    <!-- Roles -->
    <div v-if="activeTab === 'roles'" class="space-y-3">
      <div v-for="[id, r] in Object.entries(config.roles)" :key="id" class="bg-gray-900 rounded-lg border border-gray-800 p-4">
        <div class="flex items-center justify-between mb-2">
          <span class="font-medium text-orange-400">{{ id }}</span>
          <button @click="deleteItem('roles', id)" class="text-xs text-red-400 hover:text-red-300">Delete</button>
        </div>
        <p class="text-xs text-gray-400 line-clamp-2">{{ r.prompt || r.name || 'No prompt' }}</p>
      </div>
    </div>

    <div v-if="!Object.entries(activeData).length" class="bg-gray-900 rounded-lg border border-gray-800 p-8 text-center text-gray-500 text-sm">
      No {{ activeTab }} configured.
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useConfigStore } from '../stores/config.js'

const config = useConfigStore()
const activeTab = ref('providers')

const tabs = computed(() => [
  { key: 'providers', label: 'Providers', data: config.providers },
  { key: 'models', label: 'Models', data: config.models },
  { key: 'roles', label: 'Roles', data: config.roles },
])

const activeData = computed(() => {
  if (activeTab.value === 'providers') return config.providers
  if (activeTab.value === 'models') return config.models
  return config.roles
})

const deleteItem = async (type, name) => {
  if (!confirm(`Delete ${type}/${name}?`)) return
  if (type === 'providers') await config.removeProvider(name)
  else if (type === 'models') await config.removeModel(name)
}

const testProvider = async (name) => {
  alert(`Provider test for ${name} — use the API: POST /api/config/providers/${name}/test`)
}

onMounted(() => config.fetch())
</script>
