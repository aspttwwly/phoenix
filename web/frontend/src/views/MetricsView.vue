<template>
  <div class="p-6 space-y-6">
    <h2 class="text-2xl font-bold">Metrics</h2>

    <!-- Summary cards -->
    <div class="grid grid-cols-2 md:grid-cols-5 gap-4">
      <div v-for="card in cards" :key="card.label" class="bg-gray-900 rounded-lg border border-gray-800 p-4 text-center">
        <div class="text-2xl font-bold" :class="card.color">{{ card.value }}</div>
        <div class="text-xs text-gray-500 mt-1">{{ card.label }}</div>
      </div>
    </div>

    <!-- Mode breakdown -->
    <div class="bg-gray-900 rounded-lg border border-gray-800 overflow-hidden">
      <div class="px-4 py-3 border-b border-gray-800 font-semibold">Mode Breakdown</div>
      <div class="grid grid-cols-1 md:grid-cols-3 gap-0 divide-x divide-gray-800">
        <div v-for="m in modes" :key="m.mode" class="p-4">
          <div class="text-lg font-bold text-orange-400 capitalize">{{ m.mode }}</div>
          <div class="mt-2 space-y-1 text-sm text-gray-400">
            <div>{{ m.run_count }} runs</div>
            <div>Avg {{ m.avg_elapsed_seconds.toFixed(1) }}s</div>
            <div>Avg {{ m.avg_tokens.toLocaleString() }} tokens</div>
            <div>Avg {{ m.avg_cost_usd ? `$${m.avg_cost_usd.toFixed(4)}` : '$0.00' }}</div>
          </div>
        </div>
        <div v-if="!modes.length" class="col-span-3 p-8 text-center text-gray-500 text-sm">No mode data yet.</div>
      </div>
    </div>

    <!-- Model table -->
    <div class="bg-gray-900 rounded-lg border border-gray-800 overflow-hidden">
      <div class="px-4 py-3 border-b border-gray-800 font-semibold">Model Metrics</div>
      <table class="w-full text-sm">
        <thead class="text-gray-400 text-xs uppercase">
          <tr>
            <th class="text-left px-4 py-2">Alias</th>
            <th class="text-left px-4 py-2">Model</th>
            <th class="text-left px-4 py-2">Provider</th>
            <th class="text-right px-4 py-2">Calls</th>
            <th class="text-right px-4 py-2">Success</th>
            <th class="text-right px-4 py-2">Avg Time</th>
            <th class="text-right px-4 py-2">Tokens</th>
            <th class="text-right px-4 py-2">Cost</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="m in models" :key="m.alias" class="border-t border-gray-800/50 hover:bg-gray-800/30">
            <td class="px-4 py-2 font-medium text-orange-400">{{ m.alias }}</td>
            <td class="px-4 py-2 text-gray-400">{{ m.model }}</td>
            <td class="px-4 py-2 text-gray-500">{{ m.provider }}</td>
            <td class="px-4 py-2 text-right">{{ m.call_count }}</td>
            <td class="px-4 py-2 text-right">
              <span :class="m.success_rate >= 0.9 ? 'text-green-400' : m.success_rate >= 0.5 ? 'text-yellow-400' : 'text-red-400'">
                {{ (m.success_rate * 100).toFixed(0) }}%
              </span>
            </td>
            <td class="px-4 py-2 text-right">{{ m.avg_elapsed_seconds.toFixed(1) }}s</td>
            <td class="px-4 py-2 text-right">{{ m.total_tokens.toLocaleString() }}</td>
            <td class="px-4 py-2 text-right">{{ m.total_cost_usd ? `$${m.total_cost_usd.toFixed(4)}` : '—' }}</td>
          </tr>
          <tr v-if="!models.length"><td colspan="8" class="px-4 py-8 text-center text-gray-500">No model data yet.</td></tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import api from '../api.js'

const summary = ref({})
const models = ref([])
const modes = ref([])

const runs = computed(() => summary.value.runs || {})
const cards = computed(() => [
  { label: 'Total Runs', value: runs.value.total_runs ?? 0, color: 'text-gray-100' },
  { label: 'Success Rate', value: runs.value.success_rate != null ? `${(runs.value.success_rate * 100).toFixed(1)}%` : '—', color: 'text-green-400' },
  { label: 'Total Cost', value: runs.value.total_cost_usd ? `$${runs.value.total_cost_usd.toFixed(4)}` : '$0', color: 'text-yellow-400' },
  { label: 'Total Tokens', value: (runs.value.total_tokens ?? 0).toLocaleString(), color: 'text-blue-400' },
  { label: 'Avg Latency', value: runs.value.avg_elapsed_seconds ? `${runs.value.avg_elapsed_seconds.toFixed(1)}s` : '—', color: 'text-purple-400' },
])

onMounted(async () => {
  const [s, mm, md] = await Promise.all([api.getSummary(), api.getModelMetrics(), api.getModeMetrics()])
  summary.value = s.data
  models.value = mm.data
  modes.value = md.data
})
</script>
