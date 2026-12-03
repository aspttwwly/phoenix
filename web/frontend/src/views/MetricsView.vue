<template>
  <div class="workspace-page metrics-page" :aria-busy="loading">
    <header class="page-heading"><div><p class="page-kicker">/ observability</p><h1 class="page-title">{{ $t('运行指标') }}</h1><p class="page-description">{{ $t('从累计运行、费用与耗时中，了解各模型的表现。') }}</p></div><button type="button" class="text-link" :disabled="loading" @click="refresh">{{ loading ? $t('正在读取…') : $t('刷新指标') }}</button></header>
    <p v-if="loading" role="status" class="metrics-note">{{ $t('正在读取运行统计、模型和模式指标…') }}</p>
    <p v-if="errors.length" role="status" class="read-warning">{{ errors.map(error => $t(error)).join($t('；')) }}{{ $t('。未读取到的数据以“—”显示，请刷新重试。') }}</p>
    <div class="metrics-grid"><article v-for="(card, index) in cards" :key="card.label" class="panel metric-summary"><span class="metric-index">/ {{ String(index + 1).padStart(2, '0') }}</span><span class="metric-label">{{ { 'Total Runs': $t('累计运行'), 'Success Rate': $t('运行成功率'), 'Total Cost': $t('累计费用'), 'Total Tokens': $t('累计 Tokens'), 'Avg Latency': $t('平均耗时') }[card.label] || card.label }}</span><strong>{{ card.value }}</strong></article></div>
    <section class="panel modes-panel"><header class="section-heading"><div><span class="mono-label">01 / BY MODE</span><h2>{{ $t('按讨论模式查看') }}</h2></div></header><div class="mode-grid">
      <article v-for="m in modes || []" :key="m.mode" class="mode-card"><div class="mode-card-heading"><h3>{{ { review: $t('复核'), plan: $t('规划'), debug: $t('调试') }[m.mode] || m.mode || $t('模式未记录') }}</h3><span class="mono-label">{{ m.mode || '—' }}</span></div><dl><div><dt>{{ $t('运行次数') }}</dt><dd>{{ formatCount(m.run_count) }}</dd></div><div><dt>{{ $t('平均耗时') }}</dt><dd>{{ formatNumber(m.avg_elapsed_seconds, 1, 's') }}</dd></div><div><dt>{{ $t('平均 Tokens') }}</dt><dd>{{ formatCount(m.avg_tokens) }}</dd></div><div><dt>{{ $t('平均费用') }}</dt><dd>{{ formatNumber(m.avg_cost_usd, 4, '', '$') }}</dd></div></dl></article>
      <div v-if="!modes?.length" class="empty-state"><span class="mono-label">MODE METRICS</span><h3>{{ loading ? $t('正在读取模式指标…') : modes === null ? $t('模式指标暂时无法读取') : $t('等待第一份运行记录') }}</h3><p>{{ modes === null ? $t('暂时无法判断记录数量，请刷新重试。') : $t('运行数据产生后，不同模式的统计会显示在这里。') }}</p></div></div></section>
    <section class="panel model-metrics-panel"><header class="section-heading"><div><span class="mono-label">02 / BY MODEL</span><h2>{{ $t('模型表现') }}</h2></div><span class="mono-label">{{ models?.length ?? '—' }} MODELS</span></header><div class="table-scroll"><table><thead><tr><th scope="col">{{ $t('模型别名') }}</th><th scope="col">{{ $t('精确模型') }}</th><th scope="col">{{ $t('服务商') }}</th><th scope="col" class="numeric">{{ $t('调用') }}</th><th scope="col" class="numeric">{{ $t('成功率') }}</th><th scope="col" class="numeric">{{ $t('平均耗时') }}</th><th scope="col" class="numeric">Tokens</th><th scope="col" class="numeric">{{ $t('费用') }}</th></tr></thead><tbody>
      <tr v-for="m in models || []" :key="m.alias"><td class="model-alias">{{ m.alias || '—' }}</td><td class="model-id">{{ m.model || '—' }}</td><td>{{ m.provider || '—' }}</td><td class="numeric">{{ formatCount(m.call_count) }}</td><td class="numeric"><span :class="rateClass(m.success_rate, m.call_count)">{{ formatRate(m.success_rate, m.call_count) }}</span></td><td class="numeric">{{ formatNumber(m.avg_elapsed_seconds, 1, 's') }}</td><td class="numeric">{{ formatCount(m.total_tokens) }}</td><td class="numeric">{{ formatNumber(m.total_cost_usd, 4, '', '$') }}</td></tr>
      <tr v-if="!models?.length"><td colspan="8" class="empty-table">{{ loading ? $t('正在读取模型指标…') : models === null ? $t('模型指标暂时无法读取，请刷新重试。') : $t('还没有模型调用数据。') }}</td></tr></tbody></table></div><footer class="metrics-note">{{ $t('运行成功率按运行记录统计，模型成功率按调用统计；两者都不代表工程测试或任务验收结论。') }}</footer></section>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { t } from '../i18n.js'
import api from '../api.js'

const summary = ref(null)
const models = ref(null)
const modes = ref(null)
const loading = ref(true)
const errors = ref([])
let disposed = false
const isNumber = value => typeof value === 'number' && Number.isFinite(value)
const isRecord = value => value !== null && typeof value === 'object' && !Array.isArray(value)
const formatCount = value => isNumber(value) ? value.toLocaleString('zh-CN') : '—'
const formatNumber = (value, digits, suffix = '', prefix = '') => isNumber(value) ? `${prefix}${value.toFixed(digits)}${suffix}` : '—'
const formatRate = (value, count, digits = 0) => count === 0 ? t('—（无调用）') : isNumber(count) && count > 0 && isNumber(value) ? `${(value * 100).toFixed(digits)}%` : '—'
const rateClass = (value, count) => !isNumber(value) || !isNumber(count) || count <= 0 ? 'text-faint' : value >= 0.9 ? 'text-green-600' : value >= 0.5 ? 'text-amber-700' : 'text-red-500'
const runs = computed(() => summary.value?.runs || {})
const cards = computed(() => [
  { label: 'Total Runs', value: formatCount(runs.value.total_runs) },
  { label: 'Success Rate', value: formatRate(runs.value.success_rate, runs.value.total_runs, 1) },
  { label: 'Total Cost', value: formatNumber(runs.value.total_cost_usd, 4, '', '$') },
  { label: 'Total Tokens', value: formatCount(runs.value.total_tokens) },
  { label: 'Avg Latency', value: formatNumber(runs.value.avg_elapsed_seconds, 1, 's') },
])
const refresh = async () => {
  const sources = [
    { target: summary, label: '运行统计', read: () => api.getSummary(), valid: value => isRecord(value) && isRecord(value.runs) },
    { target: models, label: '模型指标', read: () => api.getModelMetrics(), valid: value => Array.isArray(value) && value.every(isRecord) },
    { target: modes, label: '模式指标', read: () => api.getModeMetrics(), valid: value => Array.isArray(value) && value.every(isRecord) },
  ]
  loading.value = true
  errors.value = []
  const settled = await Promise.allSettled(sources.map(source => Promise.resolve().then(source.read)))
  if (disposed) return
  settled.forEach((result, index) => {
    const source = sources[index]
    const value = result.status === 'fulfilled' ? result.value?.data : null
    if (result.status === 'fulfilled' && source.valid(value)) source.target.value = value
    else {
      source.target.value = null
      errors.value.push(`${source.label}${result.status === 'fulfilled' ? '返回格式无法识别' : '读取失败'}`)
    }
  })
  loading.value = false
}
onMounted(refresh)
onUnmounted(() => { disposed = true })
</script>

<style scoped>
.metrics-grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:14px;margin-bottom:30px}.metric-summary{display:flex;flex-direction:column;min-height:164px;padding:22px;transition:background .18s}.metric-summary:hover{background:#c4e817}.metric-index{font:12px Consolas,monospace;color:#7c8171;margin-bottom:22px}.metric-label{font-size:15px;color:#62645e}.metric-summary strong{font-size:29px;letter-spacing:-1.1px;font-weight:500;line-height:1.3;margin-top:10px;overflow-wrap:anywhere}.modes-panel{margin-bottom:28px}.section-heading{display:flex;justify-content:space-between;gap:16px;align-items:center;padding:24px 26px;border-bottom:1px solid #c2c4bc}.section-heading h2{font-size:19px;font-weight:550;letter-spacing:-.4px;margin-top:8px}.mode-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr))}.mode-card{padding:26px;border-right:1px solid #c2c4bc}.mode-card:last-child{border-right:0}.mode-card-heading{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:24px}.mode-card h3{font-size:19px;font-weight:500;letter-spacing:-.4px}.mode-card dl{display:grid;gap:14px}.mode-card dl>div{display:flex;justify-content:space-between;gap:12px;font-size:15px}.mode-card dt{color:#62645e}.mode-card dd{font:15px Consolas,monospace;color:#1e1e1e}.table-scroll{overflow-x:auto}table{width:100%;min-width:840px;border-collapse:collapse;text-align:left}th{font:13px Consolas,monospace;padding:16px;border-bottom:1px solid #c2c4bc;color:#62645e;background:#eeefe8;white-space:nowrap}td{padding:19px 16px;border-bottom:1px solid #d5d7d0;font-size:14px;color:#595b56}tbody tr{transition:background .16s}tbody tr:hover{background:#f0f2e7}.numeric{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}.model-alias{font-size:15px;font-weight:550;max-width:180px;overflow-wrap:anywhere;color:#1e1e1e}.model-id{font:13px Consolas,monospace;max-width:170px;overflow-wrap:anywhere}.metrics-note{padding:15px 16px;font-size:13px;color:#62645e;line-height:1.8}.empty-state{grid-column:1/-1;padding:54px 24px;text-align:center}.empty-state h3{font-size:19px;font-weight:500;letter-spacing:-.3px;margin:16px 0 10px}.empty-state p{font-size:15px;color:#62645e;line-height:1.8}.empty-table{padding:50px 24px;text-align:center;color:#62645e;font-size:15px}@media(max-width:1000px){.metrics-grid{grid-template-columns:repeat(3,minmax(0,1fr))}.metric-summary{min-height:145px}}@media(max-width:650px){.metrics-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.metric-summary{padding:20px}.metric-summary strong{font-size:25px}.mode-grid{grid-template-columns:1fr}.mode-card{border-right:0;border-bottom:1px solid #c2c4bc;padding:22px}.mode-card:last-child{border-bottom:0}.section-heading{padding:22px}}@media(prefers-reduced-motion:reduce){*{transition:none!important}}
.section-heading{margin-bottom:0}.metrics-grid>*,.mode-grid>*,.model-metrics-panel{min-width:0}
.metric-label{line-height:1.7;overflow-wrap:anywhere}.mode-card-heading{flex-wrap:wrap}.mode-card dt{min-width:0;overflow-wrap:anywhere;line-height:1.6}.mode-card dd{flex-shrink:0;line-height:1.6}
</style>
