<template>
  <div class="p-6 space-y-6">
    <h2 class="text-2xl font-bold">Patch Lab</h2>

    <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
      <!-- Target files + requirement -->
      <div class="space-y-4">
        <div class="bg-gray-900 rounded-lg border border-gray-800 p-4 space-y-3">
          <label class="text-sm text-gray-400">Target Files</label>
          <textarea v-model="targetFiles" rows="3" class="w-full bg-gray-800 border border-gray-700 rounded-md p-2 text-sm font-mono" placeholder="One file path per line..."></textarea>

          <label class="text-sm text-gray-400">Requirement</label>
          <textarea v-model="requirement" rows="4" class="w-full bg-gray-800 border border-gray-700 rounded-md p-2 text-sm" placeholder="Describe the changes needed..."></textarea>

          <div class="flex gap-2">
            <button @click="propose" :disabled="loading || !targetFiles || !requirement" class="px-4 py-1.5 bg-orange-600 hover:bg-orange-500 disabled:opacity-40 rounded-md text-sm font-medium">
              {{ loading ? 'Generating...' : 'Generate Patch' }}
            </button>
            <button v-if="proposal" @click="review" :disabled="reviewing" class="px-4 py-1.5 bg-blue-600 hover:bg-blue-500 disabled:opacity-40 rounded-md text-sm font-medium">
              {{ reviewing ? 'Reviewing...' : 'Review' }}
            </button>
          </div>
        </div>
      </div>

      <!-- Results -->
      <div class="space-y-4">
        <div v-if="proposal" class="bg-gray-900 rounded-lg border border-gray-800 overflow-hidden">
          <div class="px-4 py-2 border-b border-gray-800 flex items-center justify-between">
            <span class="font-semibold text-sm">Proposal</span>
            <span class="text-xs text-gray-500">{{ proposal.run_id }}</span>
          </div>
          <div class="divide-y divide-gray-800/50">
            <div v-for="r in proposal.results" :key="r.alias" class="px-4 py-2">
              <div class="flex items-center gap-2 text-sm">
                <span :class="r.ok ? 'text-green-400' : 'text-red-400'">{{ r.ok ? '✓' : '✗' }}</span>
                <span class="font-medium">{{ r.alias }}</span>
              </div>
              <pre class="mt-1 text-xs text-gray-400 whitespace-pre-wrap font-mono max-h-48 overflow-y-auto">{{ r.output }}</pre>
            </div>
          </div>
        </div>

        <div v-if="reviews" class="bg-gray-900 rounded-lg border border-gray-800 overflow-hidden">
          <div class="px-4 py-2 border-b border-gray-800 font-semibold text-sm">Reviews</div>
          <div class="divide-y divide-gray-800/50">
            <div v-for="r in reviews" :key="r.alias" class="px-4 py-2">
              <div class="flex items-center gap-2 text-sm">
                <span :class="r.verdict === 'APPROVE' ? 'text-green-400' : 'text-yellow-400'">{{ r.verdict }}</span>
                <span class="font-medium">{{ r.alias }}</span>
              </div>
              <pre class="mt-1 text-xs text-gray-400 whitespace-pre-wrap font-mono max-h-32 overflow-y-auto">{{ r.output }}</pre>
            </div>
          </div>
        </div>

        <div v-if="error" class="bg-red-900/30 border border-red-800 rounded-lg p-4 text-sm text-red-300">{{ error }}</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import api from '../api.js'

const targetFiles = ref('')
const requirement = ref('')
const loading = ref(false)
const reviewing = ref(false)
const proposal = ref(null)
const reviews = ref(null)
const error = ref(null)

const parseFiles = () => targetFiles.value.split('\n').map((f) => f.trim()).filter(Boolean)

const propose = async () => {
  loading.value = true
  error.value = null
  try {
    const { data } = await api.proposePatch({ target_files: parseFiles(), requirement: requirement.value })
    proposal.value = data
  } catch (e) {
    error.value = e.response?.data?.detail || e.message
  } finally {
    loading.value = false
  }
}

const review = async () => {
  reviewing.value = true
  error.value = null
  try {
    const outputs = proposal.value.results.filter((r) => r.output).map((r) => r.output).join('\n---\n')
    const { data } = await api.reviewPatch({ diff: outputs })
    reviews.value = data.reviews
  } catch (e) {
    error.value = e.response?.data?.detail || e.message
  } finally {
    reviewing.value = false
  }
}
</script>
