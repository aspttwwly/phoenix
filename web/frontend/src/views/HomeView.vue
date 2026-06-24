<template>
  <div class="p-6 space-y-6">
    <h2 class="text-2xl font-bold">Dashboard</h2>

    <!-- Metric cards -->
    <div class="grid grid-cols-2 md:grid-cols-4 gap-4">
      <MetricCard label="Total Runs" :value="summary.runs?.total_runs ?? 0" />
      <MetricCard label="Success Rate" :value="formatPct(summary.runs?.success_rate)" />
      <MetricCard label="Total Cost" :value="formatUsd(summary.runs?.total_cost_usd)" />
      <MetricCard label="Avg Latency" :value="formatSec(summary.runs?.avg_elapsed_seconds)" />
    </div>

    <!-- Model performance table -->
    <div class="bg-gray-900 rounded-lg border border-gray-800 overflow-hidden">
      <div class="px-4 py-3 border-b border-gray-800">
        <h3 class="font-semibold">Model Performance</h3>
      </div>
      <table class="w-full text-sm">
        <thead class="text-gray-400 text-xs uppercase">
          <tr>
            <th class="text-left px-4 py-2">Alias</th>
            <th class="text-left px-4 py-2">Model</th>
            <th class="text-right px-4 py-2">Calls</th>
            <th class="text-right px-4 py-2">Success</th>
            <th class="text-right px-4 py-2">Avg Latency</th>
            <th class="text-right px-4 py-2">Cost</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="m in summary.models" :key="m.alias" class="border-t border-gray-800/50 hover:bg-gray-800/30">
            <td class="px-4 py-2 font-medium text-orange-400">{{ m.alias }}</td>
            <td class="px-4 py-2 text-gray-400">{{ m.model }}</td>
            <td class="px-4 py-2 text-right">{{ m.call_count }}</td>
            <td class="px-4 py-2 text-right">
              <span :class="m.success_rate >= 0.9 ? 'text-green-400' : m.success_rate >= 0.5 ? 'text-yellow-400' : 'text-red-400'">
                {{ formatPct(m.success_rate) }}
              </span>
            </td>
            <td class="px-4 py-2 text-right">{{ formatSec(m.avg_elapsed_seconds) }}</td>
            <td class="px-4 py-2 text-right">{{ formatUsd(m.total_cost_usd) }}</td>
          </tr>
          <tr v-if="!summary.models?.length">
            <td colspan="6" class="px-4 py-8 text-center text-gray-500">No model data yet. Run a committee task to see metrics.</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- Recent runs -->
    <div class="bg-gray-900 rounded-lg border border-gray-800 overflow-hidden">
      <div class="px-4 py-3 border-b border-gray-800">
        <h3 class="font-semibold">Recent Runs</h3>
      </div>
      <div class="divide-y divide-gray-800/50">
        <div v-for="run in recentRuns" :key="run.run_id" class="px-4 py-3 hover:bg-gray-800/30 flex items-center justify-between">
          <div>
            <span class="text-sm font-medium">{{ run.task || '(no task)' }}</span>
            <span class="ml-2 text-xs px-1.5 py-0.5 rounded bg-gray-800 text-gray-400">{{ run.mode }}</span>
            <span v-if="run.dry_run" class="ml-1 text-xs px-1.5 py-0.5 rounded bg-blue-900/50 text-blue-400">dry</span>
          </div>
          <div class="flex items-center gap-3 text-xs text-gray-500">
            <span>{{ run.success_count }}/{{ run.success_count + run.failure_count }} ok</span>
            <span>{{ formatSec(run.elapsed_seconds) }}</span>
            <span>{{ formatUsd(run.total_cost_usd) }}</span>
          </div>
        </div>
        <div v-if="!recentRuns.length" class="px-4 py-8 text-center text-gray-500 text-sm">No runs yet.</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import api from '../api.js'
import MetricCard from '../components/MetricCard.vue'

const summary = ref({})
const recentRuns = ref([])

const formatPct = (v) => (v != null ? `${(v * 100).toFixed(1)}%` : '—')
const formatUsd = (v) => (v ? `$${v.toFixed(4)}` : '$0.00')
const formatSec = (v) => (v ? `${v.toFixed(1)}s` : '—')

onMounted(async () => {
  try {
    const [s, r] = await Promise.all([api.getSummary(), api.listRuns({ limit: 10 })])
    summary.value = s.data
    recentRuns.value = r.data
  } catch (e) {
    console.error('Failed to load dashboard:', e)
  }
})
</script>
