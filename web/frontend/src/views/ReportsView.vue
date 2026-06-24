<template>
  <div class="p-6 space-y-6">
    <h2 class="text-2xl font-bold">Reports</h2>

    <!-- Search bar -->
    <div class="flex items-center gap-3">
      <input v-model="query" @input="search" placeholder="Search reports..." class="flex-1 bg-gray-900 border border-gray-800 rounded-md px-3 py-2 text-sm" />
      <select v-model="modeFilter" @change="search" class="bg-gray-900 border border-gray-800 rounded-md px-3 py-2 text-sm">
        <option value="">All modes</option>
        <option value="review">Review</option>
        <option value="plan">Plan</option>
        <option value="debug">Debug</option>
      </select>
      <label class="flex items-center gap-1 text-sm text-gray-400">
        <input type="checkbox" v-model="excludeDry" @change="search" class="accent-orange-500" /> Hide dry runs
      </label>
    </div>

    <!-- Report table -->
    <div class="bg-gray-900 rounded-lg border border-gray-800 overflow-hidden">
      <table class="w-full text-sm">
        <thead class="text-gray-400 text-xs uppercase bg-gray-900/80">
          <tr>
            <th class="text-left px-4 py-2">Run ID</th>
            <th class="text-left px-4 py-2">Task</th>
            <th class="text-left px-4 py-2">Mode</th>
            <th class="text-right px-4 py-2">Models</th>
            <th class="text-right px-4 py-2">OK/Fail</th>
            <th class="text-right px-4 py-2">Tokens</th>
            <th class="text-right px-4 py-2">Cost</th>
            <th class="text-right px-4 py-2">Time</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in reports" :key="r.run_id" class="border-t border-gray-800/50 hover:bg-gray-800/30 cursor-pointer" @click="selectReport(r)">
            <td class="px-4 py-2 font-mono text-xs text-orange-400">{{ r.run_id }}</td>
            <td class="px-4 py-2 max-w-xs truncate">{{ r.task }}</td>
            <td class="px-4 py-2"><span class="px-1.5 py-0.5 rounded bg-gray-800 text-xs">{{ r.mode }}</span></td>
            <td class="px-4 py-2 text-right">{{ r.models.length }}</td>
            <td class="px-4 py-2 text-right">
              <span class="text-green-400">{{ r.success_count }}</span>/<span class="text-red-400">{{ r.failure_count }}</span>
            </td>
            <td class="px-4 py-2 text-right">{{ r.total_tokens.toLocaleString() }}</td>
            <td class="px-4 py-2 text-right">{{ r.total_cost_usd ? `$${r.total_cost_usd.toFixed(4)}` : '—' }}</td>
            <td class="px-4 py-2 text-right">{{ r.elapsed_seconds.toFixed(1) }}s</td>
          </tr>
          <tr v-if="!reports.length">
            <td colspan="8" class="px-4 py-8 text-center text-gray-500">No reports found.</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Report detail modal -->
    <div v-if="selected" class="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-8" @click.self="selected = null">
      <div class="bg-gray-900 border border-gray-700 rounded-lg max-w-4xl w-full max-h-[80vh] overflow-hidden flex flex-col">
        <div class="px-6 py-4 border-b border-gray-800 flex items-center justify-between">
          <div>
            <h3 class="font-bold">{{ selected.run_id }}</h3>
            <p class="text-sm text-gray-400">{{ selected.task }}</p>
          </div>
          <button @click="selected = null" class="text-gray-500 hover:text-gray-200 text-xl">✕</button>
        </div>
        <div class="p-6 overflow-y-auto flex-1">
          <pre class="text-sm text-gray-300 whitespace-pre-wrap font-mono">{{ reportContent || 'Loading...' }}</pre>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import api from '../api.js'

const reports = ref([])
const query = ref('')
const modeFilter = ref('')
const excludeDry = ref(false)
const selected = ref(null)
const reportContent = ref('')

const search = async () => {
  const params = { query: query.value, mode: modeFilter.value, limit: 200 }
  if (excludeDry.value) params.dry_run = false
  const { data } = await api.searchReports(params)
  reports.value = data
}

const selectReport = async (r) => {
  selected.value = r
  reportContent.value = ''
  try {
    const { data } = await api.getRunReport(r.run_id)
    reportContent.value = data.report
  } catch {
    reportContent.value = 'Report not available.'
  }
}

onMounted(search)
</script>
