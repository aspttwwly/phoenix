import { defineStore } from 'pinia'
import api from '../api.js'

export const useAutopilotStore = defineStore('autopilot', {
  state: () => ({
    status: { running: false, current_cycle: 0, max_cycles: 0, last_action: 'idle' },
    stagePlans: [],
    loading: false,
  }),
  actions: {
    async fetchStatus() {
      const { data } = await api.getAutopilotStatus()
      this.status = data
    },
    async start(params) {
      const { data } = await api.startAutopilot(params)
      this.status = data
    },
    async stop() {
      const { data } = await api.stopAutopilot()
      this.status = data
    },
    async fetchStagePlans() {
      const { data } = await api.listStagePlans()
      this.stagePlans = data
    },
  },
})
