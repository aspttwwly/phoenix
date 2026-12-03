<template>
  <div class="workspace-page overview-page">
    <section class="overview-hero" @pointerleave="clearGeometryHover" @focusout="clearGeometryFocus">
      <div class="hero-copy"><p class="page-kicker">/01 PHOENIX WORKSPACE</p><h1>{{ $t('把复杂协作，') }}<br>{{ $t('变成') }}<span class="hero-emphasis">{{ $t('清晰进展') }}<span class="hero-cursor" aria-hidden="true">_</span></span></h1><p class="hero-description">{{ $t('从一个想法，到一份有据可查的结果。') }}<br>{{ $t('让目标、模型对话与每一次人工决策，在同一个工作台相遇。') }}</p><div class="hero-actions"><RouterLink to="/tasks" class="button-primary" data-geometry="beams" @pointerenter="previewGeometry('beams', $event)" @focus="focusGeometry('beams')">{{ $t('进入研发协作') }} <span aria-hidden="true">↗</span></RouterLink><RouterLink to="/chat" class="button-outline" data-geometry="rosette" @pointerenter="previewGeometry('rosette', $event)" @focus="focusGeometry('rosette')">{{ $t('发起模型讨论') }} <span aria-hidden="true">→</span></RouterLink></div><p class="hero-footnote">CODEX / DEEPSEEK / QWEN CODE<span>{{ $t('分工明确，过程留痕。') }}</span></p></div>
      <div class="hero-geometry"><WorkspaceArt :scene="activeGeometry" frame="full" variant="hero" /><p class="geometry-hint">{{ $t('移入流程标签，探索不同数学形态 ↗') }}</p></div>
    </section>
    <aside class="workspace-entry-note" :aria-label="$t('日常工作区与试点入口')">
      <p>{{ $t('新实例从研发协作登记需求；已准备的工程试点使用独立数据，两边的任务记录分别保存。') }}</p>
      <div><RouterLink to="/tasks" class="text-link">{{ $t('登记新实例 ↗') }}</RouterLink><a href="http://127.0.0.1:8782/tasks" class="text-link">{{ $t('打开已准备的工程试点 ↗') }}</a></div>
      <p>{{ $t('试点未启动时，使用根目录') }} <code>start_phoenix.bat --pilot</code>{{ $t('。新项目可先讨论和交接，改码执行需核对已登记范围。') }}</p>
    </aside>
    <div class="workflow-ribbon geometry-controls" role="group" :aria-label="$t('流程几何预览')" @pointerleave="clearGeometryHover" @focusout="clearGeometryFocus"><span>THE WORKFLOW<small>{{ $t('悬停 / 聚焦预览') }}</small></span><button v-for="step in GEOMETRY_SCENES" :key="step.id" type="button" :data-geometry="step.id" :class="{ 'is-previewing': activeGeometry === step.id }" :aria-label="$t('预览{name}几何图形', { name: flowLabel(step) })" :aria-pressed="activeGeometry === step.id" @pointerenter="previewGeometry(step.id, $event)" @focus="focusGeometry(step.id)" @click="pinnedGeometry = step.id"><b>{{ step.figure }}</b>{{ flowLabel(step) }}<i aria-hidden="true">↗</i></button></div>
    <section class="overview-section" aria-labelledby="overview-status"><div class="section-heading"><div><p class="mono-label">/ LIVE RECORDS</p><h2 id="overview-status">{{ $t('工作台，正在发生。') }}</h2></div><button class="text-link" :disabled="loading" :aria-busy="loading" @click="refresh">{{ loading ? $t('读取中…') : $t('刷新记录') }} <span class="refresh-symbol" :class="{ 'is-loading': loading }" aria-hidden="true">↻</span></button></div>
      <p v-if="overview.errors.length" class="read-warning" role="status">{{ overview.errors.map(error => $t(error)).join($t('；')) }}{{ $t('。未读到的数据以“—”显示。') }}</p>
      <div class="overview-stats"><div><span>{{ $t('项目 / PROJECTS') }}</span><strong>{{ overview.projects?.length ?? '—' }}</strong><small>{{ $t('当前工作空间') }}</small></div><div><span>{{ $t('任务 / TASKS') }}</span><strong>{{ overview.tasks?.length ?? '—' }}</strong><small>{{ $t('全部项目记录') }}</small></div><div><span>{{ $t('待推进 / IN PROGRESS') }}</span><strong>{{ activeCount }}</strong><small>{{ $t('尚未归档的任务') }}</small></div><div><span>{{ $t('已归档 / ARCHIVED') }}</span><strong>{{ archivedCount }}</strong><small>{{ $t('归档类型与工程结果独立记录') }}</small></div></div>
      <div class="activity-explorer" :class="{ 'has-records': recentTasks.length }" @pointerleave="clearRecordHover" @focusout="clearRecordFocus"><aside v-if="recentTasks.length" class="activity-geometry"><WorkspaceArt :scene="activeRecordGeometry" frame="lower-right" variant="record" compact /><p class="geometry-hint">{{ $t('HOVER A RECORD / 移动鼠标切换形态') }}</p></aside><div class="overview-task-list"><RouterLink v-for="(task, index) in recentTasks" :key="task.task_id" :to="taskLink(task)" class="overview-task" :data-record-geometry="geometryAt(index + 1)" @pointerenter="previewRecordGeometry(geometryAt(index + 1), $event)" @focus="focusRecordGeometry(geometryAt(index + 1))"><span class="task-list-index">{{ taskStatusLabel(task.status) }}</span><div><strong>{{ task.title }}</strong><p>{{ projectName(task.project_id) }} · {{ task.updated_at ? displayTime(task.updated_at) : $t('时间未记录') }}</p></div><span class="task-list-result">{{ engineeringResultLabel(task) }}</span><span class="task-list-arrow" aria-hidden="true">↗</span></RouterLink><div v-if="!loading && overview.tasks?.length === 0" class="editorial-empty"><span class="empty-cross" aria-hidden="true">+</span><div><h3>{{ $t('下一段协作，从这里开始。') }}</h3><p>{{ $t('进入研发协作，创建项目并提交第一个目标。') }}</p></div><RouterLink to="/tasks" class="text-link">{{ $t('打开协作看板 ↗') }}</RouterLink></div><p v-if="loading" class="editorial-empty" role="status">{{ $t('正在读取工作台记录…') }}</p><p v-else-if="overview.tasks === null" class="editorial-empty">{{ $t('任务记录暂时无法读取，请刷新重试。') }}</p><RouterLink v-if="recentTasks.length" to="/tasks" class="activity-footer text-link">{{ $t('查看全部任务') }} <span aria-hidden="true">↗</span></RouterLink></div></div>
    </section>
    <section class="workspace-shortcuts" :aria-label="$t('工作空间入口')" @pointerleave="clearRecordHover" @focusout="clearRecordFocus"><RouterLink v-for="(entry, index) in entries" :key="entry.path" :to="entry.path" :data-record-geometry="geometryAt(index + 3)" @pointerenter="previewRecordGeometry(geometryAt(index + 3), $event)" @focus="focusRecordGeometry(geometryAt(index + 3))"><span class="mono-label">{{ entry.code }} <i aria-hidden="true">↗</i></span><h2>{{ $t(entry.title) }}</h2><p>{{ $t(entry.description) }}</p><span class="shortcut-link">{{ $t('进入工作区 →') }}</span></RouterLink></section>
    <section class="overview-section recent-discussions"><div class="section-heading"><div><p class="mono-label">{{ $t('/ RECENT RUNS · 累计') }} {{ overview.summary?.runs?.total_runs ?? '—' }} {{ $t('次运行') }}</p><h2>{{ $t('讨论记录。') }}</h2></div><RouterLink to="/reports" class="text-link">{{ $t('查看报告 ↗') }}</RouterLink></div><div class="run-table-scroll"><table class="overview-runs"><thead><tr><th>{{ $t('讨论主题') }}</th><th>{{ $t('模式') }}</th><th>{{ $t('模型调用成功 / 失败') }}</th><th>{{ $t('用时') }}</th><th>{{ $t('费用') }}</th></tr></thead><tbody><tr v-for="run in overview.runs || []" :key="run.run_id"><td>{{ run.task || $t('未记录主题') }}</td><td class="mono-label">{{ run.mode || '—' }}</td><td>{{ run.success_count ?? '—' }} / {{ run.failure_count ?? '—' }}</td><td>{{ formatNumber(run.elapsed_seconds, 1, 's') }}</td><td>{{ formatNumber(run.total_cost_usd, 4, '', '$') }}</td></tr><tr v-if="!overview.runs?.length"><td colspan="5">{{ loading ? $t('正在读取…') : overview.runs === null ? $t('讨论记录暂时无法读取') : $t('暂无讨论记录。') }}</td></tr></tbody></table></div><p class="table-note">{{ $t('此处展示模型调用记录；调用成功不代表工程验证或策略结论通过。') }}</p></section>
  </div>
</template>
<script setup>
import { ref, computed, onMounted } from 'vue'
import { t, getLocale } from '../i18n.js'
import api from '../api.js'
import taskApi from '../taskApi.js'
import WorkspaceArt from '../components/WorkspaceArt.vue'
import { GEOMETRY_SCENES } from '../geometryScenes.js'
import { loadWorkspaceOverview, taskLink, taskStatusLabel } from '../workspaceOverview.js'
import { engineeringResultLabel } from '../engineeringState.js'
import { displayTime } from '../taskBoardState.js'
const pinnedGeometry = ref('ribbon'), hoveredGeometry = ref(null), focusedGeometry = ref(null)
const activeGeometry = computed(() => hoveredGeometry.value || focusedGeometry.value || pinnedGeometry.value)
const geometryAt = index => GEOMETRY_SCENES[index % GEOMETRY_SCENES.length].id
const recordPinnedGeometry = ref('rosette'), recordHoveredGeometry = ref(null), recordFocusedGeometry = ref(null)
const preferredRecordGeometry = computed(() => recordHoveredGeometry.value || recordFocusedGeometry.value || recordPinnedGeometry.value)
// Independent interaction state; resolve a same-family collision for display only.
const activeRecordGeometry = computed(() => preferredRecordGeometry.value === activeGeometry.value
  ? geometryAt(GEOMETRY_SCENES.findIndex(scene => scene.id === preferredRecordGeometry.value) + 1)
  : preferredRecordGeometry.value)
const previewRecordGeometry = (scene, event) => { if (event.pointerType !== 'touch') recordHoveredGeometry.value = scene }
const focusRecordGeometry = scene => { recordHoveredGeometry.value = null; recordFocusedGeometry.value = scene }
const clearRecordHover = () => { recordHoveredGeometry.value = null }
const clearRecordFocus = event => { if (!event.relatedTarget?.closest?.('[data-record-geometry]')) recordFocusedGeometry.value = null }

const flowLabels = Object.freeze({ ribbon: 'Goal', beams: 'Plan', rosette: 'Discuss', diamond: 'Approve', knot: 'Verify', wave: 'Accept' })
const flowLabel = step => getLocale() === 'en' ? flowLabels[step.id] || t(step.label) : step.label
const previewGeometry = (scene, event) => { if (event.pointerType !== 'touch') hoveredGeometry.value = scene }
const focusGeometry = scene => { hoveredGeometry.value = null; focusedGeometry.value = scene }
const clearGeometryHover = () => { hoveredGeometry.value = null }
const clearGeometryFocus = event => { if (!event.relatedTarget?.closest?.('[data-geometry]')) focusedGeometry.value = null }
const overview = ref({ projects: null, tasks: null, summary: null, runs: null, errors: [] }), loading = ref(false)
const activeCount = computed(() => overview.value.tasks?.filter(task => task.status !== 'completed').length ?? '—')
const archivedCount = computed(() => overview.value.tasks?.filter(task => task.status === 'completed').length ?? '—')
const recentTasks = computed(() => [...(overview.value.tasks || [])].sort((a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || ''))).slice(0, 5))
const projectName = id => overview.value.projects?.find(project => project.project_id === id)?.name || t('项目名称未读取')
const formatNumber = (value, digits, suffix = '', prefix = '') => typeof value === 'number' && Number.isFinite(value) ? `${prefix}${value.toFixed(digits)}${suffix}` : '—'
const entries = [
  { path: '/tasks', code: '01 / COLLABORATE', title: '让协作有方向。', description: '把目标、计划、角色对话和人工交接，连接成完整的任务过程。' },
  { path: '/research', code: '02 / EXPLORE', title: '让每个假设有依据。', description: '记录研究假设与证据，让下一步判断有迹可循。' },
  { path: '/reports', code: '03 / REVIEW', title: '让结果经得起回看。', description: '回到讨论与报告，查看每一次结论的来源。' },
]
const refresh = async () => { if (loading.value) return; loading.value = true; try { overview.value = await loadWorkspaceOverview({ taskApi, api }) } finally { loading.value = false } }
onMounted(refresh)
</script>

<style scoped>
.workspace-entry-note{margin:0 0 28px;padding:18px 22px;border:1px solid var(--panel-border);font-size:15px;line-height:1.8;color:var(--ink-soft)}.workspace-entry-note p{margin:0}.workspace-entry-note div{display:flex;flex-wrap:wrap;gap:14px 28px;margin:8px 0}.workspace-entry-note code{font:14px var(--mono)}
.hero-geometry{min-width:0}.geometry-hint{font:12px/1.8 var(--mono);color:var(--ink-soft);margin:12px 0 0;letter-spacing:.02em}.geometry-controls>span{flex-direction:column;align-items:flex-start;justify-content:center;gap:3px}.geometry-controls>span small{font-size:12px;font-family:'Segoe UI','Microsoft YaHei',sans-serif;letter-spacing:0}.geometry-controls>button{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:16px 14px;border-right:1px solid var(--panel-border);min-width:0;font:14px var(--mono);transition:background .16s}.geometry-controls>button:last-child{border-right:0}.geometry-controls>button b{font-size:12px;font-weight:400;color:var(--ink-soft)}.geometry-controls>button i{font-style:normal}.geometry-controls>button.is-previewing{background:var(--accent)}.geometry-controls>button:not(.is-previewing):hover{background:var(--paper)}
.activity-explorer{border:1px solid var(--panel-border);border-top:0}.activity-explorer.has-records{display:grid;grid-template-columns:minmax(220px,300px) minmax(0,1fr);gap:28px;padding:24px 0;border-inline:0}.activity-geometry{min-width:0}.overview-task-list{min-width:0}.activity-explorer .overview-task{grid-template-columns:65px minmax(0,1fr) 22px;gap:12px;min-height:106px;border-inline:0}.activity-explorer .overview-task:first-child{border-top:1px solid var(--panel-border)}.activity-explorer .task-list-result{grid-column:2;grid-row:2}.activity-explorer .task-list-arrow{grid-column:3;grid-row:1/3}.activity-explorer .overview-task:hover,.activity-explorer .overview-task:focus-visible{background:var(--accent);color:var(--ink)}.activity-explorer .overview-task:hover .task-list-result,.activity-explorer .overview-task:hover p{color:var(--ink)}.activity-explorer .editorial-empty{border:0}.activity-footer{margin:22px 0 0 12px}
@media(max-width:1000px){.activity-explorer.has-records{grid-template-columns:240px minmax(0,1fr);gap:20px}.geometry-controls>button{padding-inline:9px}}
@media(max-width:800px){.geometry-controls>button:nth-child(4){border-right:0}.geometry-controls>button:nth-child(n+5){border-top:1px solid var(--panel-border)}.activity-explorer.has-records{grid-template-columns:210px minmax(0,1fr);gap:18px}.activity-explorer .overview-task{grid-template-columns:55px minmax(0,1fr) 18px;gap:8px}.geometry-hint{font-size:11px}}
@media(max-width:600px){.activity-explorer.has-records{grid-template-columns:minmax(0,1fr);gap:22px}.activity-geometry{width:min(100%,300px);justify-self:center}.activity-geometry .geometry-hint{text-align:center}.geometry-controls>button{padding:15px 11px}.activity-explorer .overview-task{min-height:100px}.activity-explorer .task-list-result{font-size:13px}}
.activity-explorer .task-list-index{min-width:0;overflow-wrap:anywhere;line-height:1.6;letter-spacing:0}.geometry-controls>button{line-height:1.5}.geometry-controls>button b,.geometry-controls>button i{flex-shrink:0}.workspace-shortcuts h2,.workspace-shortcuts p{overflow-wrap:anywhere}
</style>
