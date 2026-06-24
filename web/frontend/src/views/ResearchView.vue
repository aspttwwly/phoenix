<template>
  <div class="p-6 space-y-6">
    <h2 class="text-2xl font-bold">Research Memory</h2>

    <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">
      <!-- Project list -->
      <div class="bg-gray-900 rounded-lg border border-gray-800 overflow-hidden">
        <div class="px-4 py-3 border-b border-gray-800 flex items-center justify-between">
          <span class="font-semibold">Projects</span>
          <button @click="showCreate = true" class="text-xs text-orange-400 hover:text-orange-300">+ New</button>
        </div>
        <div class="divide-y divide-gray-800/50 max-h-96 overflow-y-auto">
          <div v-for="p in projects" :key="p.project_id" @click="selectProject(p)" class="px-4 py-3 cursor-pointer hover:bg-gray-800/30" :class="selected?.project_id === p.project_id ? 'bg-gray-800' : ''">
            <div class="font-medium text-sm">{{ p.name }}</div>
            <div class="text-xs text-gray-500 mt-0.5">{{ p.description || 'No description' }}</div>
          </div>
          <div v-if="!projects.length" class="px-4 py-8 text-center text-gray-500 text-sm">No projects yet.</div>
        </div>
      </div>

      <!-- Project detail -->
      <div class="lg:col-span-2 space-y-4">
        <div v-if="detail" class="bg-gray-900 rounded-lg border border-gray-800 p-4">
          <h3 class="font-bold text-lg">{{ detail.name }}</h3>
          <p class="text-sm text-gray-400 mt-1">{{ detail.description }}</p>

          <div class="grid grid-cols-2 md:grid-cols-4 gap-3 mt-4">
            <div v-for="(items, key) in sections" :key="key" class="bg-gray-800/50 rounded-md p-3">
              <div class="text-xs text-gray-400 capitalize mb-2">{{ key }}</div>
              <div class="space-y-1 max-h-48 overflow-y-auto">
                <div v-for="(item, i) in items" :key="i" class="text-xs text-gray-300 bg-gray-800 rounded px-2 py-1 truncate">
                  {{ item.claim || item.finding || item.description || item.reason || JSON.stringify(item) }}
                </div>
                <div v-if="!items.length" class="text-xs text-gray-600">None</div>
              </div>
            </div>
          </div>
        </div>

        <div v-else class="bg-gray-900 rounded-lg border border-gray-800 p-8 text-center text-gray-500">
          Select a project to view details.
        </div>

        <!-- Add records -->
        <div v-if="detail" class="grid grid-cols-2 gap-4">
          <div class="bg-gray-900 rounded-lg border border-gray-800 p-4">
            <h4 class="text-sm font-semibold mb-2">Add Hypothesis</h4>
            <textarea v-model="newHypothesis" rows="2" class="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1 text-sm" placeholder="Claim..."></textarea>
            <button @click="addHypothesis" :disabled="!newHypothesis" class="mt-2 px-3 py-1 bg-orange-600 hover:bg-orange-500 disabled:opacity-40 rounded text-xs font-medium">Add</button>
          </div>
          <div class="bg-gray-900 rounded-lg border border-gray-800 p-4">
            <h4 class="text-sm font-semibold mb-2">Add Evidence</h4>
            <textarea v-model="newEvidence" rows="2" class="w-full bg-gray-800 border border-gray-700 rounded px-2 py-1 text-sm" placeholder="Finding..."></textarea>
            <button @click="addEvidence" :disabled="!newEvidence" class="mt-2 px-3 py-1 bg-blue-600 hover:bg-blue-500 disabled:opacity-40 rounded text-xs font-medium">Add</button>
          </div>
        </div>
      </div>
    </div>

    <!-- Create project modal -->
    <div v-if="showCreate" class="fixed inset-0 bg-black/60 flex items-center justify-center z-50" @click.self="showCreate = false">
      <div class="bg-gray-900 border border-gray-700 rounded-lg p-6 w-96">
        <h3 class="font-bold mb-4">New Research Project</h3>
        <input v-model="createName" placeholder="Project name" class="w-full bg-gray-800 border border-gray-700 rounded px-3 py-2 text-sm mb-3" />
        <textarea v-model="createDesc" rows="3" placeholder="Description" class="w-full bg-gray-800 border border-gray-700 rounded px-3 py-2 text-sm mb-4"></textarea>
        <div class="flex gap-2 justify-end">
          <button @click="showCreate = false" class="px-3 py-1.5 text-sm text-gray-400">Cancel</button>
          <button @click="createProject" :disabled="!createName" class="px-4 py-1.5 bg-orange-600 hover:bg-orange-500 disabled:opacity-40 rounded text-sm font-medium">Create</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import api from '../api.js'

const projects = ref([])
const selected = ref(null)
const detail = ref(null)
const showCreate = ref(false)
const createName = ref('')
const createDesc = ref('')
const newHypothesis = ref('')
const newEvidence = ref('')

const sections = computed(() => {
  if (!detail.value) return {}
  return {
    hypotheses: detail.value.hypotheses || [],
    evidence: detail.value.evidence || [],
    decisions: detail.value.decisions || [],
    failures: detail.value.failures || [],
  }
})

const loadProjects = async () => {
  const { data } = await api.listProjects()
  projects.value = data
}

const selectProject = async (p) => {
  selected.value = p
  const { data } = await api.getProject(p.project_id)
  detail.value = data
}

const createProject = async () => {
  await api.createProject({ name: createName.value, description: createDesc.value })
  showCreate.value = false
  createName.value = ''
  createDesc.value = ''
  await loadProjects()
}

const addHypothesis = async () => {
  await api.addHypothesis(selected.value.project_id, { claim: newHypothesis.value })
  newHypothesis.value = ''
  await selectProject(selected.value)
}

const addEvidence = async () => {
  await api.addEvidence(selected.value.project_id, { finding: newEvidence.value })
  newEvidence.value = ''
  await selectProject(selected.value)
}

onMounted(loadProjects)
</script>
