import { defineStore } from 'pinia'
import api from '../api.js'

export const useRunStore = defineStore('runs', {
  state: () => ({
    runs: [],
    currentRun: null,
    loading: false,
    running: false,
  }),
  actions: {
    async fetchList(limit = 50) {
      this.loading = true
      try {
        const { data } = await api.listRuns({ limit })
        this.runs = data
      } finally {
        this.loading = false
      }
    },
    async startRun(request) {
      this.running = true
      try {
        const { data } = await api.startRun(request)
        this.currentRun = data
        this.runs.unshift(data)
        return data
      } finally {
        this.running = false
      }
    },
    async fetchRun(runId) {
      const { data } = await api.getRun(runId)
      this.currentRun = data
      return data
    },
    async deleteRun(runId) {
      await api.deleteRun(runId)
      this.runs = this.runs.filter((r) => r.run_id !== runId)
    },
  },
})
