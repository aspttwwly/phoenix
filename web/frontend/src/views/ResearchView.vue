<template>
  <div class="workspace-page research-page">
    <header class="page-heading"><div><p class="page-kicker">/ research memory</p><h1 class="page-title">{{ $t("研究记录") }}</h1><p class="page-description">{{ $t("把假设、证据与经验留在项目中，为下一次讨论提供依据。") }}</p></div><button type="button" @click="showCreate = true" :disabled="!!saving" class="btn-ignition">{{ $t("新建研究项目") }} <span aria-hidden="true">＋</span></button></header>
    <p v-if="error" role="alert" class="read-warning">{{ $t(error) }}</p>
    <p v-if="listLoading || detailLoading || saving" role="status" class="metrics-note">{{ saving ? $t("正在保存，请等待本次操作结束…") : detailLoading ? $t("正在读取 {v0}，录入暂时关闭…", { v0: selected?.name || $t("当前项目") }) : $t("正在读取研究项目…") }}</p>
    <div class="research-layout">
      <aside class="panel project-panel"><header class="section-heading"><div><span class="mono-label">01 / PROJECTS</span><h2>{{ $t("研究项目") }}</h2></div><span class="mono-label">{{ projects.length }}</span></header><div class="project-list"><button v-for="p in projects" :key="p.project_id" type="button" @click="selectProject(p)" :disabled="!!saving" :class="{ selected: selected?.project_id === p.project_id }" :aria-pressed="selected?.project_id === p.project_id"><span class="project-name">{{ p.name }}</span><span class="project-description">{{ p.description || $t("暂无项目说明") }}</span><span class="project-arrow" aria-hidden="true">↗</span></button><div v-if="!projects.length" class="project-empty"><span class="mono-label">RESEARCH PROJECTS</span><p>{{ listLoading ? $t("正在读取研究项目…") : listFailed ? $t("项目列表读取失败，请刷新页面重试。") : $t("新建项目后，研究记录会集中显示在这里。") }}</p></div></div></aside>
      <div class="research-main">
        <section v-if="detail" class="panel memory-panel"><header class="memory-heading"><span class="mono-label">02 / PROJECT MEMORY</span><h2>{{ detail.name }}</h2><p v-if="detail.description">{{ detail.description }}</p></header><div class="memory-grid"><article v-for="(items, key) in sections" :key="key" class="memory-section"><header><h3>{{ { hypotheses: $t("研究假设"), evidence: $t("证据记录"), decisions: $t("讨论决定"), failures: $t("失败与经验") }[key] || key }}</h3><span class="mono-label">{{ String(items.length).padStart(2, '0') }}</span></header><ul><li v-for="(item, i) in items" :key="i">{{ item.claim || item.finding || item.description || item.reason || '·' }}</li><li v-if="!items.length" class="memory-empty">{{ $t("暂无记录") }}</li></ul></article></div></section>
        <section v-else class="panel research-empty"><span class="mono-label">PROJECT MEMORY</span><div class="memory-symbol" aria-hidden="true">[ &nbsp; ]</div><h2>{{ detailLoading ? $t("正在读取项目记录…") : selected ? $t("项目记录尚未核清") : $t("选择一个研究项目") }}</h2><p>{{ selected ? $t("记录未读取完成前不能录入。可重新选择项目核查；不会沿用其他项目的内容。") : $t("在左侧选择项目，查看已保留的研究假设、证据、决定与失败经验。") }}</p></section>
        <div v-if="detail" class="research-forms"><section class="panel-accent entry-form"><span class="mono-label">ADD HYPOTHESIS</span><h3>{{ $t("新增研究假设") }}</h3><label class="sr-only" for="research-hypothesis">{{ $t("研究假设内容") }}</label><textarea id="research-hypothesis" v-model="newHypothesis" :disabled="!canRecord" rows="4" :placeholder="$t(&quot;写下想要验证的判断及依据…&quot;)"></textarea><button type="button" @click="addHypothesis" :disabled="!canRecord || !newHypothesis.trim()" class="btn-ignition">{{ $t("添加假设") }} <span aria-hidden="true">→</span></button></section>
          <section class="panel entry-form"><span class="mono-label">ADD EVIDENCE</span><h3>{{ $t("新增证据记录") }}</h3><label class="sr-only" for="research-evidence">{{ $t("证据记录内容") }}</label><textarea id="research-evidence" v-model="newEvidence" :disabled="!canRecord" rows="4" :placeholder="$t(&quot;记录观察到的结果或找到的证据…&quot;)"></textarea><button type="button" @click="addEvidence" :disabled="!canRecord || !newEvidence.trim()" class="btn-tech">{{ $t("添加证据") }} <span aria-hidden="true">→</span></button></section></div>
      </div>
    </div>
    <transition name="research-modal"><WorkspaceDialog v-if="showCreate" class="modal-backdrop" labelledby="research-create-title" @close="showCreate = false"><section class="create-modal panel"><header><span class="mono-label">NEW RESEARCH PROJECT</span><button type="button" @click="showCreate = false" class="close-button" :aria-label="$t(&quot;关闭新建项目&quot;)">×</button></header><h2 id="research-create-title">{{ $t("建立新的研究记录") }}</h2><p>{{ $t("用一个清晰的名称，区分这次研究的目标。") }}</p><p v-if="error" role="alert" class="text-red-600">{{ $t(error) }}</p><label for="research-name">{{ $t("项目名称") }}</label><input id="research-name" v-model="createName" :disabled="!!saving" :placeholder="$t(&quot;例如：延迟信号验证&quot;)" /><label for="research-description">{{ $t("项目说明") }}</label><textarea id="research-description" v-model="createDesc" :disabled="!!saving" rows="4" :placeholder="$t(&quot;描述研究范围、目标与背景…&quot;)"></textarea><footer><button type="button" @click="showCreate = false" class="btn-tech">{{ $t("取消") }}</button><button type="button" @click="createProject" :disabled="!!saving || !createName.trim()" class="btn-ignition">{{ $t("创建项目") }} <span aria-hidden="true">↗</span></button></footer></section></WorkspaceDialog></transition>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import api from '../api.js'

const projects = ref([])
const selected = ref(null)
const detail = ref(null)
const showCreate = ref(false)
const createName = ref('')
const createDesc = ref('')
const newHypothesis = ref('')
const newEvidence = ref('')
const detailLoading = ref(false)
const listLoading = ref(true)
const listFailed = ref(false)
const saving = ref('')
const error = ref('')
let readGeneration = 0
let live = true
const canRecord = computed(() => !detailLoading.value && !saving.value && !!selected.value?.project_id && detail.value?.project_id === selected.value.project_id)

const sections = computed(() => detail.value ? {
  hypotheses: detail.value.hypotheses || [],
  evidence: detail.value.evidence || [],
  decisions: detail.value.decisions || [],
  failures: detail.value.failures || [],
} : {})

const loadProjects = async () => {
  listLoading.value = true
  try {
    const { data } = await api.listProjects()
    if (!Array.isArray(data)) throw new Error('invalid_projects')
    if (live) { projects.value = data; listFailed.value = false }
  } catch {
    if (live) { listFailed.value = true; error.value = '研究项目列表读取失败，请刷新页面核查。' }
  } finally { if (live) listLoading.value = false }
}
const selectProject = async (p) => {
  if (saving.value || !p?.project_id) return
  const projectId = p.project_id
  const generation = ++readGeneration
  if (selected.value?.project_id !== projectId) { newHypothesis.value = ''; newEvidence.value = '' }
  selected.value = p
  detail.value = null
  detailLoading.value = true
  error.value = ''
  try {
    const { data } = await api.getProject(projectId)
    if (!live || generation !== readGeneration || selected.value?.project_id !== projectId) return
    if (!data || data.project_id !== projectId) throw new Error('project_mismatch')
    detail.value = data
  } catch {
    if (live && generation === readGeneration) error.value = '当前项目记录读取失败，录入保持关闭。请重新选择该项目核查。'
  } finally {
    if (live && generation === readGeneration) detailLoading.value = false
  }
}
const createProject = async () => {
  if (saving.value || !createName.value.trim()) return
  saving.value = 'create'
  error.value = ''
  try {
    await api.createProject({ name: createName.value.trim(), description: createDesc.value.trim() })
    if (!live) return
    showCreate.value = false; createName.value = ''; createDesc.value = ''
    await loadProjects()
  } catch {
    if (live) error.value = '创建结果未确认。请先刷新项目列表核查，不要重复创建；系统不会自动重试。'
  } finally { if (live) saving.value = '' }
}
const addRecord = async (kind) => {
  const field = kind === 'hypothesis' ? newHypothesis : newEvidence
  if (!canRecord.value || !field.value.trim()) return
  const project = selected.value
  const projectId = project.project_id
  const text = field.value.trim()
  saving.value = kind
  error.value = ''
  try {
    if (kind === 'hypothesis') await api.addHypothesis(projectId, { claim: text })
    else await api.addEvidence(projectId, { finding: text })
    if (!live) return
    field.value = ''
    saving.value = ''
    if (selected.value?.project_id === projectId) await selectProject(project)
  } catch {
    if (live) error.value = '保存结果未确认。请先重新读取当前项目核查，不要重复录入；系统不会自动重试。'
  } finally { if (live) saving.value = '' }
}
const addHypothesis = () => addRecord('hypothesis')
const addEvidence = () => addRecord('evidence')

onMounted(loadProjects)
onUnmounted(() => { live = false; readGeneration += 1 })
</script>

<style scoped>
.research-layout{display:grid;grid-template-columns:minmax(230px,.72fr) minmax(0,1.8fr);gap:28px;align-items:start}.section-heading{display:flex;align-items:center;justify-content:space-between;gap:14px;padding:24px;border-bottom:1px solid #c2c4bc}.section-heading h2{font-size:18px;font-weight:550;letter-spacing:-.3px;margin-top:8px}.project-list{max-height:620px;overflow:auto}.project-list>button{position:relative;display:flex;flex-direction:column;gap:8px;width:100%;padding:22px 42px 22px 24px;text-align:left;border-bottom:1px solid #d5d7d0;transition:background .16s}.project-list>button:last-child{border-bottom:0}.project-list>button:hover{background:#efefe8}.project-list>button.selected{background:#c4e817}.project-name{font-size:16px;font-weight:550;overflow-wrap:anywhere}.project-description{font-size:14px;line-height:1.8;color:#62645e;overflow-wrap:anywhere}.project-arrow{position:absolute;right:20px;top:23px;font-size:15px}.project-empty{padding:32px 24px;color:#62645e}.project-empty p{font-size:15px;line-height:1.9;margin-top:14px}.research-main{display:grid;gap:24px}.memory-heading{padding:28px;border-bottom:1px solid #c2c4bc}.memory-heading h2{font-size:25px;font-weight:500;letter-spacing:-.6px;margin-top:13px;overflow-wrap:anywhere}.memory-heading p{font-size:15px;line-height:1.8;color:#62645e;margin-top:10px}.memory-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}.memory-section{padding:24px 28px;border-bottom:1px solid #c2c4bc;min-height:160px}.memory-section:nth-child(odd){border-right:1px solid #c2c4bc}.memory-section:nth-last-child(-n+2){border-bottom:0}.memory-section>header{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:18px}.memory-section h3{font-size:16px;font-weight:550}.memory-section ul{padding:0;list-style:none;max-height:300px;overflow:auto}.memory-section li{font-size:15px;line-height:1.9;color:#595b56;padding:10px 0;border-bottom:1px solid #d5d7d0;overflow-wrap:anywhere}.memory-section li:last-child{border-bottom:0}.memory-section .memory-empty{font:13px Consolas,monospace;color:#969b8e;border-bottom:0;padding-top:7px}.research-empty{text-align:center;padding:48px 24px 60px;min-height:350px;display:flex;flex-direction:column;justify-content:center;align-items:center}.memory-symbol{font:40px Consolas,monospace;color:#b8beaa;margin:26px 0 15px;letter-spacing:8px}.research-empty h2{font-size:22px;font-weight:500;letter-spacing:-.5px;margin-bottom:12px}.research-empty p{font-size:15px;line-height:1.9;color:#62645e}.research-forms{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.entry-form{padding:24px}.entry-form h3{font-size:18px;font-weight:500;letter-spacing:-.3px;margin:11px 0 18px}.entry-form textarea,.create-modal input,.create-modal textarea{width:100%;padding:12px;border:1px solid #c2c4bc;background:#f8f8f4;font-size:15px;line-height:1.9;color:#1e1e1e;resize:vertical}.entry-form button{margin-top:16px}.modal-backdrop{position:fixed;inset:0;z-index:60;display:flex;justify-content:center;align-items:center;background:#1e1e1e77;padding:24px}.create-modal{width:min(100%,500px);padding:30px;max-height:90vh;overflow:auto;box-shadow:0 20px 80px #0002}.create-modal>header{display:flex;align-items:center;justify-content:space-between;gap:16px}.close-button{font-size:27px;line-height:1;width:28px;height:28px}.create-modal h2{font-size:25px;letter-spacing:-.7px;font-weight:500;margin:20px 0 10px}.create-modal p{font-size:15px;color:#62645e;line-height:1.8;margin-bottom:24px}.create-modal label{display:block;font-size:15px;color:#595b56;margin:18px 0 9px}.create-modal footer{display:flex;justify-content:flex-end;gap:10px;margin-top:26px}.research-modal-enter-active,.research-modal-leave-active{transition:opacity 180ms}.research-modal-enter-active .create-modal,.research-modal-leave-active .create-modal{transition:transform 180ms}.research-modal-enter-from,.research-modal-leave-to{opacity:0}.research-modal-enter-from .create-modal,.research-modal-leave-to .create-modal{transform:translateY(10px)}@media(max-width:900px){.research-layout{grid-template-columns:1fr}.project-list{display:flex;max-height:220px}.project-list>button{min-width:220px;flex:1;border-bottom:0;border-right:1px solid #c2c4bc}.research-empty{min-height:280px}}@media(max-width:580px){.memory-grid,.research-forms{grid-template-columns:1fr}.memory-section:nth-child(odd){border-right:0}.memory-section:nth-last-child(2){border-bottom:1px solid #c2c4bc}.memory-heading,.memory-section{padding:22px}.create-modal{padding:24px}.modal-backdrop{padding:12px}}@media(prefers-reduced-motion:reduce){*{transition:none!important}}
.section-heading{margin-bottom:0}.research-layout>*,.research-main>*,.research-forms>*,.memory-grid>*{min-width:0}
</style>
