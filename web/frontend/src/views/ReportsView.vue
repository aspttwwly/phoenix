<template>
  <div class="workspace-page reports-page">
    <header class="page-heading"><div><p class="page-kicker">/ execution archive</p><h1 class="page-title">{{ $t('执行报告') }}</h1><p class="page-description">{{ $t('检索运行记录，回看任务、模型回复与执行开销。') }}</p></div><span class="mono-label">{{ reports.length }} RECORDS</span></header>
    <section class="panel report-filter" :aria-label="$t('筛选执行报告')"><label class="search-field"><span class="mono-label">SEARCH</span><input v-model="query" @input="search" :placeholder="$t('搜索任务或报告…')" :aria-label="$t('搜索报告')" /></label><label class="filter-select"><span class="mono-label">MODE</span><select v-model="modeFilter" @change="search"><option value="">{{ $t('全部模式') }}</option><option value="review">{{ $t('复核 / Review') }}</option><option value="plan">{{ $t('规划 / Plan') }}</option><option value="debug">{{ $t('调试 / Debug') }}</option></select></label><label class="dry-filter"><input type="checkbox" v-model="excludeDry" @change="search" /> {{ $t('隐藏试运行') }}</label></section>
    <section class="panel report-table-panel"><div class="table-scroll"><table><thead><tr><th scope="col">{{ $t('运行编号') }}</th><th scope="col">{{ $t('任务') }}</th><th scope="col">{{ $t('模式') }}</th><th scope="col" class="numeric">{{ $t('模型') }}</th><th scope="col" class="numeric">{{ $t('成功 / 失败') }}</th><th scope="col" class="numeric">Tokens</th><th scope="col" class="numeric">{{ $t('费用') }}</th><th scope="col" class="numeric">{{ $t('耗时') }}</th></tr></thead>
      <tbody><tr v-for="r in reports" :key="r.run_id" class="report-row" @click="selectReport(r)" tabindex="0" role="button" @keydown.enter="selectReport(r)" @keydown.space.prevent="selectReport(r)" :aria-label="$t('查看报告 {id}', { id: r.run_id })"><td class="identifier">{{ r.run_id }}</td><td class="task-cell" :title="r.task">{{ r.task }}</td><td><span class="mode-tag">{{ { review: $t('复核'), plan: $t('规划'), debug: $t('调试') }[r.mode] || r.mode }}</span></td><td class="numeric">{{ r.models.length }}</td><td class="numeric"><span class="success-value">{{ r.success_count }}</span><span class="separator"> / </span><span class="failure-value">{{ r.failure_count }}</span></td><td class="numeric">{{ r.total_tokens.toLocaleString() }}</td><td class="numeric">{{ r.total_cost_usd ? '$'+r.total_cost_usd.toFixed(4) : '—' }}</td><td class="numeric">{{ r.elapsed_seconds.toFixed(1) }}s</td></tr>
      <tr v-if="!reports.length"><td colspan="8" class="empty-cell"><span class="mono-label">NO MATCHING REPORTS</span><h3>{{ $t('没有找到报告') }}</h3><p>{{ $t('试试其他关键词或筛选条件，新的运行记录也会显示在这里。') }}</p></td></tr></tbody></table></div><footer class="table-note">{{ $t('点击任意记录，查看完整报告。') }}</footer></section>
    <transition name="report-modal"><WorkspaceDialog v-if="selected" class="modal-backdrop" labelledby="report-dialog-title" @close="selected = null"><section class="report-modal panel"><header class="modal-heading"><div><span class="mono-label">RUN REPORT</span><h2 id="report-dialog-title">{{ selected.run_id }}</h2><p>{{ selected.task }}</p></div><button type="button" @click="selected = null" class="close-button" :aria-label="$t('关闭报告')">×</button></header><div class="report-content"><pre>{{ reportUnavailable ? $t('报告暂时无法读取。') : reportContent || $t('正在载入报告…') }}</pre></div></section></WorkspaceDialog></transition>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import api from '../api.js'

const reports = ref([])
const query = ref('')
const modeFilter = ref('')
const excludeDry = ref(false)
const selected = ref(null)
const reportContent = ref('')
const reportUnavailable = ref(false)

const search = async () => {
  const params = { query: query.value, mode: modeFilter.value, limit: 200 }
  if (excludeDry.value) params.dry_run = false
  const { data } = await api.searchReports(params)
  reports.value = data
}
const selectReport = async (r) => {
  selected.value = r; reportContent.value = ''; reportUnavailable.value = false
  try { const { data } = await api.getRunReport(r.run_id); reportContent.value = data.report }
  catch { reportUnavailable.value = true }
}
onMounted(search)
</script>

<style scoped>
.report-filter{display:flex;align-items:flex-end;gap:24px;padding:22px 26px;margin-bottom:24px}.search-field{display:flex;flex-direction:column;gap:9px;flex:1;min-width:180px}.search-field input{border-bottom:1px solid #a8aba0;background:transparent;padding:9px 0;font-size:16px;outline-offset:5px;width:100%;color:#1e1e1e}.filter-select{display:flex;flex-direction:column;gap:9px;min-width:150px}.filter-select select{padding:10px 24px 10px 0;border-bottom:1px solid #a8aba0;background:transparent;color:#1e1e1e;font-size:15px}.dry-filter{font-size:15px;color:#595b56;display:flex;align-items:center;gap:8px;padding-bottom:11px;white-space:nowrap}.dry-filter input{accent-color:#1e1e1e;width:14px;height:14px}.table-scroll{overflow-x:auto}table{width:100%;min-width:880px;border-collapse:collapse;text-align:left}thead{background:#eeeFE8}th{font:13px Consolas,monospace;color:#62645e;font-weight:400;padding:16px;border-bottom:1px solid #c2c4bc;white-space:nowrap}td{font-size:15px;padding:18px 16px;border-bottom:1px solid #d5d7d0;color:#595b56}.numeric{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}.report-row{cursor:pointer;transition:background 160ms}.report-row:hover,.report-row:focus-visible{background:#e9edda}.identifier{font:13px Consolas,monospace;max-width:155px;overflow:hidden;text-overflow:ellipsis;color:#1e1e1e}.task-cell{font-weight:500;color:#1e1e1e;max-width:250px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.mode-tag{font-size:13px;border:1px solid #c2c4bc;padding:3px 6px}.success-value{color:#397148}.failure-value{color:#a33a2b}.separator{color:#93988b}.table-note{padding:14px 16px;font:13px Consolas,monospace;color:#62645e}.empty-cell{text-align:center;padding:64px 24px;color:#62645e}.empty-cell h3{font-size:20px;font-weight:500;color:#1e1e1e;margin:15px 0 10px}.empty-cell p{font-size:15px;line-height:1.8}.modal-backdrop{position:fixed;inset:0;z-index:60;display:flex;align-items:center;justify-content:center;padding:28px;background:#1e1e1e77}.report-modal{width:min(100%,1000px);max-height:86vh;display:flex;flex-direction:column;overflow:hidden;box-shadow:0 20px 80px #0002}.modal-heading{display:flex;justify-content:space-between;align-items:flex-start;gap:24px;border-bottom:1px solid #c2c4bc;padding:26px 30px}.modal-heading h2{font:15px Consolas,monospace;margin:12px 0 8px;overflow-wrap:anywhere}.modal-heading p{font-size:15px;line-height:1.7;color:#62645e}.close-button{font-size:28px;line-height:1;width:30px;height:30px}.report-content{padding:26px 30px;overflow:auto}.report-content pre{font:15px/1.9 Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;color:#1e1e1e}.report-modal-enter-active,.report-modal-leave-active{transition:opacity 180ms}.report-modal-enter-active .report-modal,.report-modal-leave-active .report-modal{transition:transform 180ms}.report-modal-enter-from,.report-modal-leave-to{opacity:0}.report-modal-enter-from .report-modal,.report-modal-leave-to .report-modal{transform:translateY(10px)}@media(max-width:700px){.report-filter{flex-wrap:wrap;padding:20px;gap:18px}.search-field{flex-basis:100%}.dry-filter{margin-left:auto}.modal-backdrop{padding:12px}.modal-heading,.report-content{padding:22px}.filter-select{flex:1}}@media(prefers-reduced-motion:reduce){*{transition:none!important}}
.report-table-panel,.report-filter>*,.report-modal{min-width:0}
</style>
