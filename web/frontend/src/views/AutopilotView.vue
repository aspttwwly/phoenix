<template>
  <div class="workspace-page flow-page">
    <header class="page-heading"><div><p class="page-kicker">/ workflow</p><h1 class="page-title">{{ $t("流程管理") }}</h1><p class="page-description">{{ $t("查看阶段计划与执行能力，让每一步都保持可见。") }}</p></div><span class="capability-tag" :class="{ available: canExecute }">{{ !canExecute ? $t("执行入口尚未接通") : status.running ? $t("运行中") : $t("已就绪") }}</span></header>
    <section class="panel-accent control-panel">
      <div class="control-heading"><span class="mono-label">01 / EXECUTION CONTROL</span><h2>{{ !canExecute ? $t("网页自动执行暂不可用") : status.running ? $t("流程正在运行") : $t("等待人工启动") }}</h2><p>{{ $t(status.message) || $t("该网页不能启动或停止自动执行，也未核验桌面 GUI 的运行状态。") }}</p></div>
      <div class="control-actions"><button v-if="!canExecute || !status.running" type="button" @click="start" :disabled="!canExecute" :title="$t(&quot;网页尚未连接执行器，不会启动任务&quot;)" class="btn-ignition">{{ $t("启动流程") }} <span aria-hidden="true">↗</span></button><button v-else type="button" @click="stop" :disabled="!canExecute" class="btn-tech stop-button">{{ $t("停止流程") }} <span aria-hidden="true">■</span></button><label class="cycle-input"><span>{{ $t("最大轮次") }}</span><input v-model.number="maxCycles" :disabled="!canExecute" type="number" min="1" max="100" /></label>
        <div class="execution-status" role="status"><span class="status-dot" :class="{ running: canExecute && status.running }"></span><span>{{ !canExecute ? $t("尚未接通") : status.running ? $t("运行中") : $t("空闲") }}</span><span v-if="canExecute && status.running" class="mono-label">{{ status.current_cycle }} / {{ status.max_cycles }}</span></div>
      </div>
    </section>
    <p v-if="error" role="alert" class="error-notice">{{ error }}</p>
    <div class="flow-metrics"><article v-for="card in cards" :key="card.label" class="panel"><span>{{ { 'Current Cycle': $t("当前轮次"), 'Max Cycles': $t("最大轮次"), 'Stage Plan': $t("阶段计划"), 'Last Action': $t("最近动作") }[card.label] || card.label }}</span><strong>{{ $t(card.value) }}</strong></article></div>
    <section class="panel plans-panel"><header class="section-heading"><div><span class="mono-label">02 / STAGE PLANS</span><h2>{{ $t("阶段计划") }}</h2></div><span class="mono-label">{{ stagePlans.length }} PLANS</span></header>
      <div v-for="(plan, index) in stagePlans" :key="plan.plan_id" class="plan-row"><span class="row-number">{{ String(index + 1).padStart(2, '0') }}</span><div><strong>{{ plan.title || plan.plan_id }}</strong><span class="plan-id">{{ plan.plan_id }}</span></div><span class="plan-stages">{{ $t("{count} 个阶段", { count: plan.stages }) }}</span></div>
      <div v-if="!stagePlans.length" class="empty-state"><span class="mono-label">NO STAGE PLANS</span><h3>{{ $t("还没有阶段计划") }}</h3><p>{{ $t("已登记的计划会显示在这里，供你查看各阶段安排。") }}</p></div>
    </section>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { t } from '../i18n.js'
import { useAutopilotStore } from '../stores/autopilot.js'

const store = useAutopilotStore()
const status = ref({ running: false, current_cycle: 0, max_cycles: 0, stage_plan_id: '', last_action: 'not_implemented', execution_available: false })
const canExecute = computed(() => status.value.execution_available === true)
const errorParts = ref([])
const error = computed(() => errorParts.value.map(message => t(message)).join(' '))
const stagePlans = ref([])
const maxCycles = ref(5)

const cards = computed(() => [
  { label: 'Current Cycle', value: canExecute.value ? status.value.current_cycle : '—', color: '#0066ff' },
  { label: 'Max Cycles', value: canExecute.value ? status.value.max_cycles : '—', color: '#4d7cff' },
  { label: 'Stage Plan', value: status.value.stage_plan_id ? '✓' : '—', color: '#00b8d4' },
  { label: 'Last Action', value: canExecute.value ? status.value.last_action?.slice(0, 8) || 'idle' : '尚未接通', color: '#00b894' },
])

const start = async () => { if (canExecute.value) { await store.start({ max_cycles: maxCycles.value }); status.value = store.status } }
const stop = async () => { if (canExecute.value) { await store.stop(); status.value = store.status } }

onMounted(async () => {
  try { await store.fetchStatus(); status.value = store.status }
  catch { errorParts.value.push('无法核验网页执行状态，操作保持禁用。') }
  try { await store.fetchStagePlans(); stagePlans.value = store.stagePlans }
  catch { errorParts.value.push('阶段计划读取失败，请检查服务。') }
})
</script>

<style scoped>
.capability-tag{max-width:100%;overflow-wrap:anywhere;font:13px Consolas,monospace;border:1px solid #a8aba0;padding:8px 11px;color:#62645e;white-space:normal}.capability-tag.available{background:#c4e817;color:#1e1e1e;border-color:#a1ba32}.control-panel{padding:28px}.control-heading h2{font-size:23px;font-weight:500;letter-spacing:-.6px;margin:12px 0}.control-heading p{max-width:680px;font-size:15px;line-height:1.9;color:#62645e}.control-actions{display:flex;align-items:center;flex-wrap:wrap;gap:24px;margin-top:28px;border-top:1px solid #c2c4bc;padding-top:24px}.cycle-input{display:flex;align-items:center;gap:12px;font-size:15px;color:#62645e}.cycle-input input{width:74px;padding:9px;border:1px solid #c2c4bc;background:#f8f8f4;color:#1e1e1e;font:15px Consolas,monospace}.cycle-input input:disabled{opacity:.5;cursor:not-allowed}.execution-status{display:flex;gap:9px;align-items:center;margin-left:auto;font-size:15px;color:#62645e}.status-dot{width:6px;height:6px;background:#a2a69a}.status-dot.running{background:#668b31}.stop-button{border-color:#b66958!important;color:#963c2a!important}.flow-metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin:26px 0}.flow-metrics article{min-height:125px;padding:22px 24px;display:flex;flex-direction:column;justify-content:space-between;gap:18px}.flow-metrics article>span{font-size:15px;color:#62645e}.flow-metrics strong{font-size:28px;font-weight:500;letter-spacing:-1px;overflow-wrap:anywhere}.section-heading{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:24px 26px;border-bottom:1px solid #c2c4bc}.section-heading h2{font-size:19px;font-weight:550;letter-spacing:-.4px;margin-top:8px}.plan-row{display:flex;align-items:center;gap:20px;padding:22px 26px;border-bottom:1px solid #d5d7d0;transition:background .16s}.plan-row:last-child{border-bottom:0}.plan-row:hover{background:#f0f2e7}.row-number{font:14px Consolas,monospace;color:#62645e;min-width:24px}.plan-row>div{display:grid;gap:6px;min-width:0}.plan-row strong{font-size:16px;font-weight:550}.plan-id{font:13px Consolas,monospace;color:#62645e;overflow-wrap:anywhere}.plan-stages{margin-left:auto;font-size:14px;white-space:nowrap;color:#595b56}.plan-stages>span{margin-left:14px}.empty-state{padding:56px 24px;text-align:center;color:#62645e}.empty-state h3{font-size:19px;font-weight:500;color:#1e1e1e;margin:16px 0 9px}.empty-state p{font-size:15px;line-height:1.9}.error-notice{padding:18px 22px;margin-top:20px;font-size:15px;border:1px solid #c57f70;background:#f8eeea;color:#963c2a}@media(max-width:760px){.flow-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.control-panel{padding:22px}.execution-status{margin-left:0}.capability-tag{white-space:normal}.plan-row{gap:12px;padding:20px}.plan-stages>span{display:none}}@media(prefers-reduced-motion:reduce){*{transition:none!important}}
.section-heading{margin-bottom:0}.plan-row>div,.flow-metrics>article{min-width:0}.plan-row strong{overflow-wrap:anywhere}
</style>
