import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import WorkspaceDialog from './components/WorkspaceDialog.vue'
import router from './router.js'
import './style.css'
import { initializeI18n, registerMessages, t } from './i18n.js'
import coreMessages from './locales/core.js'
import collaborationMessages from './locales/collaboration.js'
import operationsMessages from './locales/operations.js'
import workspaceMessages from './locales/workspace.js'
import chromeMessages from './locales/chrome.js'

registerMessages(workspaceMessages, collaborationMessages, operationsMessages, chromeMessages, coreMessages)
const disposeLocale = initializeI18n()
const app = createApp(App)
app.config.globalProperties.$t = t
app.component('WorkspaceDialog', WorkspaceDialog)
app.use(createPinia())
app.use(router)
app.mount('#app')
if (import.meta.hot) import.meta.hot.dispose(disposeLocale)
