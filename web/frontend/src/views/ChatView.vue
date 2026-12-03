<template>
  <div class="workspace-page discussion-page">
    <header class="page-heading">
      <div><p class="page-kicker">/ discussions</p><h1 class="page-title">{{ $t('模型讨论') }}</h1><p class="page-description">{{ $t('选择参与模型，给出任务与材料，让每一份意见都清晰可读。') }}</p></div>
      <div class="heading-counter"><span class="mono-label">SELECTED MODELS</span><strong>{{ String(chat.selectedModels.length).padStart(2, '0') }}</strong><span>{{ $t('个模型已选择') }}</span></div>
    </header>

    <div class="discussion-grid">
      <section class="panel model-panel">
        <div class="section-heading"><div><span class="mono-label">01 / PARTICIPANTS</span><h2>{{ $t('选择讨论模型') }}</h2></div><span class="list-count">{{ modelItems.length }} {{ $t('可选') }}</span></div>
        <div class="model-list">
          <div v-for="m in modelItems" :key="m.label" class="model-row" :class="{ 'is-selected': chat.selectedModels.includes(m.label) }">
            <label class="model-choice">
              <input type="checkbox" :checked="chat.selectedModels.includes(m.label)" @change="toggleModel(m.label)" :aria-label="$t('选择模型 {name}', { name: m.label })" />
              <span class="model-copy"><strong>{{ m.label }}</strong><span class="model-id">{{ m.sub }}</span><span class="model-provider">{{ config.models[m.label]?.provider }}<template v-if="config.models[m.label]?.roles?.length"> · {{ config.models[m.label].roles.join(' / ') }}</template></span></span>
            </label>
            <button type="button" @click="onNodeSelect({ ...m, active: chat.selectedModels.includes(m.label) })" class="detail-button" :aria-label="$t('查看 {name} 的详情', { name: m.label })">{{ $t('详情') }} <span aria-hidden="true">↗</span></button>
          </div>
          <div v-if="!modelItems.length" class="empty-state"><span class="mono-label">NO MODELS</span><h3>{{ $t('还没有可选模型') }}</h3><p>{{ $t('模型配置载入后会显示在这里，也可以前往设置查看配置。') }}</p></div>
        </div>
        <transition name="detail">
          <aside v-if="selectedNode" class="model-detail">
            <div class="detail-heading"><span class="mono-label">MODEL DETAILS</span><button type="button" @click="selectedNode = null" class="close-button" :aria-label="$t('关闭模型详情')">×</button></div>
            <h3>{{ selectedNode.label }}</h3><p class="model-id">{{ selectedNode.sub }}</p><p>{{ selectedNode.detail }}</p>
            <button type="button" @click="addOrRemove" class="btn-tech">{{ chat.selectedModels.includes(selectedNode.label) ? $t('移出本次讨论') : $t('加入本次讨论') }} <span aria-hidden="true">→</span></button>
          </aside>
        </transition>
      </section>

      <div class="composer-stack">
        <section class="panel-accent composer-panel">
          <div class="section-heading"><div><span class="mono-label">02 / BRIEF</span><h2>{{ $t('这次讨论什么？') }}</h2></div></div>
          <div class="mode-switch" :aria-label="$t('讨论模式')">
            <button v-for="m in modes" :key="m.value" type="button" @click="chat.mode = m.value" :class="{ active: chat.mode === m.value }" :aria-pressed="chat.mode === m.value"><span>{{ m.value === 'review' ? $t('复核') : m.value === 'plan' ? $t('规划') : $t('调试') }}</span><small v-if="locale !== 'en'">{{ m.label }}</small></button>
          </div>
          <label class="field-label" for="discussion-task">{{ $t('任务说明') }}</label>
          <textarea id="discussion-task" v-model="chat.task" rows="8" :placeholder="$t('说明你的目标、当前问题，以及希望模型给出的结果…')" @keydown.ctrl.enter.prevent="ignite"></textarea>
          <div v-if="chat.selectedModels.length" class="selected-roster"><span class="mono-label">PARTICIPANTS</span><div><button v-for="name in chat.selectedModels" :key="name" type="button" @click="toggleModel(name)" :aria-label="$t('移除 {name}', { name })">{{ name }} <span aria-hidden="true">×</span></button></div></div>
          <div class="composer-footer"><span class="keyboard-hint">{{ $t('Ctrl + Enter 发送') }}</span><button type="button" @click="ignite" :disabled="chat.loading || !chat.task.trim()" class="btn-ignition"><span v-if="chat.loading" class="loading-mark" aria-hidden="true"></span>{{ chat.loading ? $t('正在讨论…') : $t('发送讨论') }}<span v-if="!chat.loading" aria-hidden="true">↗</span></button></div>
        </section>
        <section class="panel attachment-panel">
          <div class="section-heading"><div><span class="mono-label">03 / CONTEXT</span><h2>{{ $t('附加材料') }}</h2></div><span class="list-count">{{ chat.attachments.length }}</span></div>
          <p class="support-copy">{{ $t('填写文件路径，为讨论提供上下文。') }}</p>
          <ul v-if="chat.attachments.length" class="attachment-list"><li v-for="(file, i) in chat.attachments" :key="i"><span :title="file">{{ file }}</span><button type="button" @click="chat.attachments.splice(i, 1)" :aria-label="$t('移除附件 {file}', { file })">×</button></li></ul>
          <div class="attachment-input"><input v-model="newFile" @keydown.enter="addFile" :placeholder="$t('输入文件路径，回车添加')" :aria-label="$t('附件文件路径')" /><button type="button" @click="addFile" class="btn-tech" :disabled="!newFile.trim()">{{ $t('添加') }}</button></div>
        </section>
      </div>
    </div>

    <div v-if="chat.loading" class="discussion-progress" role="status"><span class="loading-mark" aria-hidden="true"></span><div><strong>{{ $t('讨论进行中') }}</strong><p>{{ $t('等待所选模型返回结果，回复会显示在下方。') }}</p></div><span class="mono-label">{{ activeOracles.length }} MODELS</span></div>
    <section v-if="chat.results.length" class="results-section">
      <div class="section-heading"><div><span class="mono-label">04 / RESPONSES</span><h2>{{ $t('讨论结果') }}</h2></div><span class="list-count">{{ chat.results.length }} {{ $t('份回复') }}</span></div>
      <article v-for="(r, i) in chat.results" :key="r.alias" class="panel response-card" :style="{ animationDelay: Math.min(i * 45, 180) + 'ms' }">
        <header class="response-header"><div><span class="mono-label">RESPONSE {{ String(i + 1).padStart(2, '0') }}</span><h3>{{ r.alias }}</h3><p>{{ r.role_name }}</p></div><div class="response-meta"><span class="status-badge" :class="r.ok ? 'response-ok' : 'response-error'">{{ r.ok ? $t('收到回复') : $t('调用失败') }}</span><span v-if="r.total_tokens">{{ r.total_tokens }} tokens</span><span v-if="r.cost_usd">${{ r.cost_usd.toFixed(4) }}</span><span>{{ r.elapsed_seconds?.toFixed(1) }}s</span></div></header>
        <pre>{{ r.output || r.error }}</pre>
      </article>
      <p class="support-copy">{{ $t('模型回复是讨论材料；调用成功不代表实际测试通过或任务已验收。') }}</p>
    </section>
    <div v-if="chat.error" class="error-notice" role="alert">{{ chat.error }}</div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, watch, nextTick } from 'vue'
import { locale } from '../i18n.js'
import { useChatStore } from '../stores/chat.js'
import { useConfigStore } from '../stores/config.js'
import { gearPath } from '../mechanics.js'
import AtomCluster from '../components/AtomCluster.vue'

const chat = useChatStore()
const config = useConfigStore()
const newFile = ref('')
const modes = [
  { value: 'review', label: 'Review' },
  { value: 'plan', label: 'Plan' },
  { value: 'debug', label: 'Debug' },
]
const drGearPath = gearPath(16, 28, 22)
const outGearPath = gearPath(12, 20, 15)

const modelItems = computed(() =>
  Object.entries(config.models).map(([name, m]) => ({
    label: name,
    sub: m.model,
    detail: `provider: ${m.provider}${m.roles?.length ? ' · roles: ' + m.roles.join(', ') : ''}`,
  }))
)

// Responsive cluster size via ResizeObserver
const stageRef = ref(null)
const stageW = ref(700), stageH = ref(560)
const clusterZoom = ref(1.5)
let ro = null
const clusterSize = computed(() => Math.max(200, Math.min(stageW.value, stageH.value - 60) * clusterZoom.value))

onMounted(() => {
  if (stageRef.value && typeof ResizeObserver !== 'undefined') {
    ro = new ResizeObserver((entries) => {
      const r = entries[0].contentRect
      stageW.value = r.width
      stageH.value = r.height
    })
    ro.observe(stageRef.value)
  }
})
onUnmounted(() => { if (ro) ro.disconnect() })

// Node click → show info in bottom bar (parent-controlled pause)
const selectedNode = ref(null)
const onNodeSelect = (node) => { selectedNode.value = node }
const addOrRemove = () => {
  if (!selectedNode.value) return
  toggleModel(selectedNode.value.label)
  selectedNode.value = null // resume rotation
}

const activeOracles = computed(() => {
  if (chat.loading) {
    const names = chat.selectedModels.length ? chat.selectedModels : Object.keys(config.models).slice(0, 4)
    return names.map((n) => ({ alias: n, ok: null }))
  }
  return chat.results
})
const toggleModel = (name) => {
  const idx = chat.selectedModels.indexOf(name)
  if (idx >= 0) chat.selectedModels.splice(idx, 1)
  else chat.selectedModels.push(name)
}
const addFile = () => { if (newFile.value.trim()) { chat.attachments.push(newFile.value.trim()); newFile.value = '' } }
const ignite = async () => {
  if (chat.loading || !chat.task.trim()) return
  try { await chat.run() }
  catch { /* The store keeps the call error for the visible error notice. */ }
}
onMounted(() => config.fetch())
</script>

<style scoped>
.discussion-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.05fr);gap:28px;align-items:start}.heading-counter{display:flex;flex-direction:column;min-width:140px;border-left:1px solid #c2c4bc;padding-left:28px;gap:6px;font-size:15px;color:#62645e}.heading-counter strong{font-size:48px;line-height:1;color:#1e1e1e;font-weight:500;letter-spacing:-3px}.model-panel{overflow:hidden}.section-heading{padding:24px 26px;display:flex;justify-content:space-between;align-items:center;gap:16px;border-bottom:1px solid #c2c4bc}.section-heading h2{font-size:19px;margin:8px 0 0;font-weight:550;letter-spacing:-.4px}.list-count{font:14px Consolas,monospace;color:#62645e}.model-row{display:flex;align-items:center;border-bottom:1px solid #d5d7d0;transition:background 160ms ease}.model-row:last-child{border-bottom:0}.model-row:hover{background:#efefe8}.model-row.is-selected{background:#f0f4d9}.model-choice{display:flex;align-items:flex-start;gap:14px;padding:20px 0 20px 24px;flex:1;min-width:0;cursor:pointer}.model-choice input{width:16px;height:16px;margin-top:3px;accent-color:#1e1e1e;flex-shrink:0}.model-copy{display:flex;flex-direction:column;gap:6px;min-width:0}.model-copy strong{font-size:16px;font-weight:600;overflow-wrap:anywhere}.model-id{font:14px Consolas,monospace;overflow-wrap:anywhere;color:#595b56}.model-provider{font-size:14px;color:#62645e;line-height:1.6;overflow-wrap:anywhere}.detail-button{align-self:stretch;padding:18px;font-size:14px;color:#595b56;white-space:nowrap}.detail-button:hover{background:#c4e817;color:#1e1e1e}.detail-button span{margin-left:5px}.model-detail{border-top:1px solid #c2c4bc;padding:22px 26px;background:#e9edda}.detail-heading{display:flex;justify-content:space-between;align-items:center}.model-detail h3{font-size:16px;font-weight:600;margin:12px 0 5px;overflow-wrap:anywhere}.model-detail p:not(.model-id){font-size:15px;line-height:1.8;color:#595b56;margin:12px 0}.close-button{font-size:24px;line-height:1;width:26px;height:26px}.composer-stack{display:grid;gap:24px}.composer-panel{padding:0 26px 22px}.composer-panel>.section-heading{padding-left:0;padding-right:0;margin-bottom:20px}.mode-switch{display:grid;grid-template-columns:repeat(3,1fr);margin-bottom:24px;border:1px solid #c2c4bc}.mode-switch button{padding:11px 8px;display:flex;align-items:center;justify-content:center;gap:8px;font-size:16px;border-right:1px solid #c2c4bc;transition:background 160ms ease}.mode-switch button:last-child{border-right:0}.mode-switch button.active{background:#1e1e1e;color:#f8f8f4}.mode-switch small{font:13px Consolas,monospace;opacity:.65}.field-label{display:block;font-size:15px;color:#595b56;margin-bottom:10px}.composer-panel textarea{width:100%;min-height:190px;resize:vertical;padding:14px;background:#f8f8f4;border:1px solid #c2c4bc;font-size:16px;line-height:1.9;color:#1e1e1e}.composer-footer{display:flex;justify-content:space-between;align-items:center;gap:16px;margin-top:20px}.keyboard-hint{font:13px Consolas,monospace;color:#62645e}.selected-roster{margin-top:18px;display:grid;gap:9px}.selected-roster>div{display:flex;flex-wrap:wrap;gap:6px}.selected-roster button{display:flex;gap:10px;align-items:center;border:1px solid #c2c4bc;padding:5px 7px;background:#f8f8f4;font:13px Consolas,monospace;max-width:100%;overflow-wrap:anywhere}.selected-roster button:hover{background:#c4e817}.attachment-panel{padding-bottom:22px}.attachment-panel>.support-copy,.attachment-input,.attachment-list{margin-left:26px;margin-right:26px}.support-copy{font-size:15px;line-height:1.8;color:#62645e;margin-top:16px}.attachment-input{display:flex;gap:8px;margin-top:14px}.attachment-input input{min-width:0;flex:1;border:1px solid #c2c4bc;background:#f8f8f4;padding:10px;font:14px Consolas,monospace;color:#1e1e1e}.attachment-list{list-style:none;padding:0;margin-top:12px}.attachment-list li{display:flex;gap:10px;align-items:center;border-bottom:1px solid #d5d7d0;padding:8px 0;font:14px Consolas,monospace}.attachment-list li span{flex:1;overflow-wrap:anywhere}.attachment-list button{font-size:18px;padding:0 4px}.discussion-progress{display:flex;align-items:center;gap:16px;margin-top:28px;padding:20px 24px;border:1px solid #c2c4bc;background:#f1f3e7}.discussion-progress>span:last-child{margin-left:auto}.discussion-progress strong{font-size:16px}.discussion-progress p{font-size:15px;color:#62645e;margin-top:4px}.loading-mark{display:inline-block;width:12px;height:12px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;animation:loading-turn .8s linear infinite;flex-shrink:0}.results-section{margin-top:44px}.results-section>.section-heading{padding-left:0;padding-right:0;border-bottom:0}.response-card{margin-bottom:18px;animation:response-in .35s both}.response-header{display:flex;justify-content:space-between;gap:20px;padding:22px 26px;border-bottom:1px solid #c2c4bc}.response-header h3{font-size:16px;margin-top:8px;font-weight:600;overflow-wrap:anywhere}.response-header p{font-size:15px;color:#62645e;margin-top:4px}.response-meta{display:flex;align-items:center;justify-content:flex-end;align-content:flex-start;gap:10px;flex-wrap:wrap;font:13px Consolas,monospace;color:#62645e}.status-badge{border:1px solid currentColor;padding:4px 7px;font-size:13px;white-space:nowrap}.response-ok{color:#397148}.response-error{color:#a33a2b}.response-card pre{font:15px/1.9 Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;max-height:480px;overflow:auto;padding:24px 26px;color:#1e1e1e}.error-notice{border:1px solid #c57f70;background:#f8eeea;color:#963c2a;font-size:16px;line-height:1.8;padding:18px 22px;margin-top:24px}.empty-state{padding:56px 28px;color:#62645e;text-align:center}.empty-state h3{font-size:17px;color:#1e1e1e;margin:15px 0 8px}.empty-state p{font-size:15px;line-height:1.8}.detail-enter-active,.detail-leave-active{transition:opacity .18s,transform .18s}.detail-enter-from,.detail-leave-to{opacity:0;transform:translateY(-5px)}@keyframes loading-turn{to{transform:rotate(360deg)}}@keyframes response-in{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}@media(max-width:900px){.discussion-grid{grid-template-columns:1fr}.heading-counter{min-width:100px}.response-header{flex-direction:column}.response-meta{justify-content:flex-start}}@media(max-width:550px){.heading-counter{display:none}.model-choice{padding-left:16px}.section-heading{padding:20px}.composer-panel{padding:0 20px 20px}.attachment-panel>.support-copy,.attachment-input,.attachment-list{margin-left:20px;margin-right:20px}.mode-switch button{gap:4px;flex-direction:column}.composer-footer{align-items:flex-start;flex-direction:column}.composer-footer>.btn-ignition{width:100%;justify-content:center}.discussion-progress>span:last-child{display:none}}@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
.section-heading{margin-bottom:0}.discussion-grid>*,.composer-stack>*,.response-header>div{min-width:0}
.mode-switch button{min-width:0;flex-wrap:wrap;overflow-wrap:anywhere}.composer-footer{flex-wrap:wrap}.keyboard-hint{line-height:1.6}.discussion-progress p{line-height:1.7}
</style>
