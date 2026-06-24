import { defineStore } from 'pinia'
import api from '../api.js'

export const useConfigStore = defineStore('config', {
  state: () => ({
    config: {},
    providers: {},
    models: {},
    roles: {},
    loading: false,
  }),
  actions: {
    async fetch() {
      this.loading = true
      try {
        const { data } = await api.getConfig()
        this.config = data
        this.providers = data.providers || {}
        this.models = data.models || {}
        this.roles = data.roles || {}
      } finally {
        this.loading = false
      }
    },
    async saveProvider(name, provider) {
      await api.updateProvider(name, provider)
      this.providers[name] = provider
    },
    async removeProvider(name) {
      await api.deleteProvider(name)
      delete this.providers[name]
    },
    async saveModel(name, model) {
      await api.updateModel(name, model)
      this.models[name] = model
    },
    async removeModel(name) {
      await api.deleteModel(name)
      delete this.models[name]
    },
  },
})
