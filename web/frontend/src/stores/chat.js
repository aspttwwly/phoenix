import { defineStore } from 'pinia'
import api from '../api.js'

export const useChatStore = defineStore('chat', {
  state: () => ({
    task: '',
    mode: 'review',
    selectedModels: [],
    attachments: [],
    results: [],
    loading: false,
    error: null,
  }),
  actions: {
    async run() {
      this.loading = true
      this.error = null
      this.results = []
      try {
        const { data } = await api.startRun({
          task: this.task,
          mode: this.mode,
          model_aliases: this.selectedModels.length ? this.selectedModels : null,
          files: this.attachments.length ? this.attachments : null,
        })
        this.results = data.results || []
        return data
      } catch (e) {
        this.error = e.response?.data?.detail || e.message
        throw e
      } finally {
        this.loading = false
      }
    },
    clear() {
      this.task = ''
      this.results = []
      this.attachments = []
      this.error = null
    },
  },
})
