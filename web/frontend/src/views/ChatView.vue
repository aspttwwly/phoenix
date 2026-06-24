<template>
  <div class="p-6 space-y-6">
    <h2 class="text-2xl font-bold">Command Chat</h2>

    <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">
      <!-- Left: Task input -->
      <div class="lg:col-span-2 space-y-4">
        <div class="bg-gray-900 rounded-lg border border-gray-800 p-4 space-y-3">
          <div>
            <label class="text-sm text-gray-400">Task / Prompt</label>
            <textarea
              v-model="chat.task"
              rows="6"
              class="mt-1 w-full bg-gray-800 border border-gray-700 rounded-md p-3 text-sm text-gray-100 focus:outline-none focus:border-orange-500 resize-y"
              placeholder="Describe the task for the committee..."
            ></textarea>
          </div>
          <div class="flex items-center gap-3">
            <select v-model="chat.mode" class="bg-gray-800 border border-gray-700 rounded-md px-3 py-1.5 text-sm">
              <option value="review">Review</option>
              <option value="plan">Plan</option>
              <option value="debug">Debug</option>
            </select>
            <button
              @click="runCommittee"
              :disabled="chat.loading || !chat.task"
              class="px-4 py-1.5 bg-orange-600 hover:bg-orange-500 disabled:opacity-40 disabled:cursor-not-allowed rounded-md text-sm font-medium transition-colors"
            >
              {{ chat.loading ? 'Running...' : 'Run Committee' }}
            </button>
            <button @click="chat.clear()" class="px-3 py-1.5 text-sm text-gray-400 hover:text-gray-200">Clear</button>
          </div>
        </div>

        <!-- Results -->
        <div v-if="chat.results.length" class="space-y-3">
          <h3 class="font-semibold text-lg">Results ({{ chat.results.length }})</h3>
          <div v-for="r in chat.results" :key="r.alias" class="bg-gray-900 rounded-lg border border-gray-800 overflow-hidden">
            <div class="px-4 py-2 border-b border-gray-800 flex items-center justify-between">
              <div class="flex items-center gap-2">
                <span :class="r.ok ? 'text-green-400' : 'text-red-400'">{{ r.ok ? '✓' : '✗' }}</span>
                <span class="font-medium text-orange-400">{{ r.alias }}</span>
                <span class="text-xs text-gray-500">{{ r.role_name }}</span>
              </div>
              <div class="flex gap-3 text-xs text-gray-500">
                <span v-if="r.total_tokens">{{ r.total_tokens }} tokens</span>
                <span v-if="r.cost_usd">${{ r.cost_usd.toFixed(4) }}</span>
                <span>{{ r.elapsed_seconds?.toFixed(1) }}s</span>
              </div>
            </div>
            <div class="px-4 py-3">
              <pre class="text-sm text-gray-300 whitespace-pre-wrap font-mono max-h-96 overflow-y-auto">{{ r.output || r.error }}</pre>
            </div>
          </div>
        </div>

        <div v-if="chat.error" class="bg-red-900/30 border border-red-800 rounded-lg p-4 text-sm text-red-300">
          {{ chat.error }}
        </div>
      </div>

      <!-- Right: Model selection + attachments -->
      <div class="space-y-4">
        <div class="bg-gray-900 rounded-lg border border-gray-800 p-4">
          <h3 class="text-sm font-semibold text-gray-400 mb-3">Models</h3>
          <div class="space-y-1.5">
            <label v-for="(model, name) in config.models" :key="name" class="flex items-center gap-2 text-sm cursor-pointer hover:bg-gray-800 rounded px-2 py-1">
              <input type="checkbox" :value="name" v-model="chat.selectedModels" class="accent-orange-500" />
              <span>{{ name }}</span>
              <span class="text-xs text-gray-500 ml-auto">{{ model.model }}</span>
            </label>
          </div>
          <p v-if="!Object.keys(config.models).length" class="text-xs text-gray-500">No models configured.</p>
        </div>

        <div class="bg-gray-900 rounded-lg border border-gray-800 p-4">
          <h3 class="text-sm font-semibold text-gray-400 mb-3">Attachments</h3>
          <div class="space-y-1">
            <div v-for="(file, i) in chat.attachments" :key="i" class="flex items-center justify-between text-sm bg-gray-800 rounded px-2 py-1">
              <span class="truncate">{{ file }}</span>
              <button @click="chat.attachments.splice(i, 1)" class="text-gray-500 hover:text-red-400 ml-2">×</button>
            </div>
          </div>
          <input
            v-model="newFile"
            @keydown.enter="addFile"
            placeholder="File path..."
            class="mt-2 w-full bg-gray-800 border border-gray-700 rounded px-2 py-1 text-sm"
          />
          <button @click="addFile" class="mt-1 text-xs text-orange-400 hover:text-orange-300">+ Add file</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useChatStore } from '../stores/chat.js'
import { useConfigStore } from '../stores/config.js'

const chat = useChatStore()
const config = useConfigStore()
const newFile = ref('')

const addFile = () => {
  if (newFile.value.trim()) {
    chat.attachments.push(newFile.value.trim())
    newFile.value = ''
  }
}

const runCommittee = () => chat.run()

onMounted(() => config.fetch())
</script>
