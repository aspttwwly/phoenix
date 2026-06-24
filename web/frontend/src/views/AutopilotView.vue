<template>
  <div class="p-6 space-y-6">
    <h2 class="text-2xl font-bold">Autopilot</h2>

    <!-- Controls -->
    <div class="bg-gray-900 rounded-lg border border-gray-800 p-4 flex items-center gap-4">
      <button v-if="!status.running" @click="start" class="px-4 py-2 bg-green-600 hover:bg-green-500 rounded-md text-sm font-medium">▶ Start Loop</button>
      <button v-else @click="stop" class="px-4 py-2 bg-red-600 hover:bg-red-500 rounded-md text-sm font-medium">■ Stop</button>
      <input v-model.number="maxCycles" type="number" min="1" max="100" class="w-20 bg-gray-800 border border-gray-700 rounded px-2 py-1 text-sm" />
      <span class="text-sm text-gray-400">max cycles</span>
      <div class="ml-auto text-sm">
        <span :class="status.running ? 'text-green-400' : 'text-gray-500'">{{ status.running ? 'Running' : 'Idle' }}</span>
        <span v-if="status.running" class="ml-2 text-gray-400">cycle {{ status.current_cycle }}/{{ status.max_cycles }}</span>
      </div>
    </div>

    <!-- Status details -->
    <div class="grid grid-cols-2 md:grid-cols-4 gap-4">
      <div class="bg-gray-900 rounded-lg border border-gray-800 p-3 text-center">
        <div class="text-2xl font-bold">{{ status.current_cycle }}</div>
        <div class="text-xs text-gray-500">Current Cycle</div>
      </div>
      <div class="bg-gray-900 rounded-lg border border-gray-800 p-3 text-center">
        <div class="text-2xl font-bold">{{ status.max_cycles }}</div>
        <div class="text-xs text-gray-500">Max Cycles</div>
      </div>
      <div class="bg-gray-900 rounded-lg border border-gray-800 p-3 text-center">
        <div class="text-sm font-medium mt-1 truncate">{{ status.stage_plan_id || '—' }}</div>
        <div class="text-xs text-gray-500">Stage Plan</div>
      </div>
      <div class="bg-gray-900 rounded-lg border border-gray-800 p-3 text-center">
        <div class="text-sm font-medium mt-1 truncate">{{ status.last_action }}</div>
        <div class="text-xs text-gray-500">Last Action</div>
      </div>
    </div>

    <!-- Stage plans -->
    <div class="bg-gray-900 rounded-lg border border-gray-800 overflow-hidden">
      <div class="px-4 py-3 border-b border-gray-800 font-semibold">Stage Plans</div>
      <div class="divide-y divide-gray-800/50">
        <div v-for="plan in stagePlans" :key="plan.plan_id" class="px-4 py-3 flex items-center justify-between hover:bg-gray-800/30">
          <div>
            <span class="text-sm font-medium">{{ plan.plan_id }}</span>
            <span class="ml-2 text-xs text-gray-500">{{ plan.title }}</span>
          </div>
          <span class="text-xs text-gray-400">{{ plan.stages }} stages</span>
        </div>
        <div v-if="!stagePlans.length" class="px-4 py-8 text-center text-gray-500 text-sm">No stage plans found.</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { useAutopilotStore } from '../stores/autopilot.js'

const store = useAutopilotStore()
const status = ref({ running: false, current_cycle: 0, max_cycles: 0, stage_plan_id: '', last_action: 'idle' })
const stagePlans = ref([])
const maxCycles = ref(5)

const start = async () => {
  await store.start({ max_cycles: maxCycles.value })
  status.value = store.status
}
const stop = async () => {
  await store.stop()
  status.value = store.status
}

onMounted(async () => {
  await store.fetchStatus()
  status.value = store.status
  await store.fetchStagePlans()
  stagePlans.value = store.stagePlans
})
</script>
