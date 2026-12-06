<template>
  <section class="xch" :class="{ 'is-dark': isDark }">
    <header class="xch-head">
      <div>
        <div class="xch-kicker">PHOENIX-RESEARCH-EXCHANGE/V1 · BIDIRECTIONAL NODE VERIFICATION</div>
        <h2 class="xch-title">跨平台节点互证（阿里百慕大 shared/ · Gemini · 通用正向平台）</h2>
        <p class="xch-sub">
          正向科研平台擅长机理推演与文献检索，Phoenix 擅长冻结硬边界与确定性证伪。通过标准化简报双向导入导出，实现节点级四态互证闭环。
        </p>
      </div>
    </header>

    <p v-if="localError" class="xch-alert is-err" role="alert">{{ localError }}</p>
    <p v-if="localNotice" class="xch-alert is-ok" role="status">{{ localNotice }}</p>

    <!-- 2-Column Export <-> Import Workbench -->
    <div class="xch-grid">
      <!-- LEFT: OUTBOUND TO BERMUDA / EXTERNAL -->
      <article class="xch-card">
        <div class="xch-card-head">
          <span class="xch-dir-badge is-out">↗ 导出诊断简报</span>
          <h3>发往百慕大 <code>shared/</code> 或正向科研模型</h3>
        </div>

        <div class="xch-form">
          <label class="xch-field">
            <span>焦点节点</span>
            <select v-model="exportCandidateId">
              <option value="">整个项目（冻结硬约束 + 基线概览）</option>
              <option v-for="c in candidates" :key="c.candidate_id" :value="c.candidate_id">
                [{{ c.verdict || 'PENDING' }}] {{ c.name }}
              </option>
            </select>
          </label>

          <label class="xch-field">
            <span>目标平台</span>
            <select v-model="targetPlatform">
              <option value="alibaba_bermuda_shared">阿里百慕大（直接上传至 文件 → shared/ 目录）</option>
              <option value="gemini_antigravity">Gemini / Antigravity 正向推导</option>
              <option value="deepseek_reasoning">DeepSeek / 通用正向科研模型</option>
            </select>
          </label>

          <div class="xch-checks-inline">
            <label><input v-model="includePitfalls" type="checkbox" /> 附已证伪避坑红线</label>
            <label><input v-model="includeConsensus" type="checkbox" /> 附已证实共识机理</label>
          </div>

          <label class="xch-field">
            <span>希望上游正向平台求解/验证的问题（可选）</span>
            <textarea
              v-model="customQuestion"
              rows="2"
              placeholder="例如：请从第一性原理推导该节点在跨样本失效的机理原因，并给出满足硬边界的可量化改进参数 spec…"
            ></textarea>
          </label>

          <div class="xch-btn-row">
            <button
              type="button"
              class="xch-btn xch-btn--primary"
              :disabled="busyExport || !quest"
              @click="generateExport"
            >
              {{ busyExport ? '生成中…' : '生成标准互证简报 (.md + .json)' }}
            </button>
          </div>
        </div>

        <!-- Generated Preview -->
        <div v-if="exportResult" class="xch-preview">
          <div class="xch-preview-bar">
            <span class="xch-mono">{{ exportResult.filename_md }} · SHA {{ (exportResult.content_sha256 || '').slice(0, 10) }}</span>
            <div class="xch-preview-btns">
              <button type="button" class="xch-mini-btn" @click="copyMarkdown">📋 复制</button>
              <button type="button" class="xch-mini-btn is-accent" @click="downloadExportMd">⬇ 下载 .md</button>
              <button type="button" class="xch-mini-btn" @click="downloadExportJson">⬇ .json</button>
            </div>
          </div>
          <pre class="xch-code">{{ exportResult.markdown }}</pre>
        </div>
      </article>

      <!-- RIGHT: INBOUND FROM BERMUDA / EXTERNAL -->
      <article class="xch-card">
        <div class="xch-card-head">
          <span class="xch-dir-badge is-in">↙ 导回正向推导</span>
          <h3>导入百慕大状态报告 / 外部推导并自动逆向证伪</h3>
        </div>

        <div class="xch-form">
          <div class="xch-row-2">
            <label class="xch-field">
              <span>来源平台</span>
              <select v-model="sourcePlatform">
                <option value="alibaba_bermuda">阿里百慕大（状态报告 S1 / nodes）</option>
                <option value="gemini_antigravity">Gemini / Antigravity</option>
                <option value="deepseek_reasoning">DeepSeek / Qwen</option>
                <option value="external_research">其他科研平台</option>
              </select>
            </label>

            <label class="xch-field">
              <span>挂接父节点（可选）</span>
              <select v-model="parentCandidateId">
                <option value="">直接挂接至 Target Lock</option>
                <option v-for="c in candidates" :key="c.candidate_id" :value="c.candidate_id">
                  {{ c.name }}
                </option>
              </select>
            </label>
          </div>

          <div class="xch-upload-bar">
            <label class="xch-file-label">
              <span>📂 选择本地 .md / .json / .txt 报告文件</span>
              <input type="file" accept=".md,.markdown,.json,.txt" @change="onFilePicked" />
            </label>
            <span v-if="importFilename" class="xch-mono">{{ importFilename }}</span>
          </div>

          <label class="xch-field">
            <span>或直接粘贴百慕大报告 / 正向推导内容（支持嵌入 ```json spec 块）</span>
            <textarea
              v-model="importRawText"
              rows="5"
              placeholder="粘贴百慕大导出的状态报告 Markdown、结论片段，或包含可执行 spec 的 JSON…"
            ></textarea>
          </label>

          <div class="xch-checks-inline">
            <label>
              <input v-model="autoCreateCandidate" type="checkbox" />
              检测到可执行 Spec 时自动创建候选节点并运行领域验真
            </label>
          </div>

          <div class="xch-btn-row">
            <button
              type="button"
              class="xch-btn"
              :disabled="busyImport || !importRawText.trim()"
              @click="previewImport"
            >
              🔍 解析预览
            </button>
            <button
              type="button"
              class="xch-btn xch-btn--ex"
              :disabled="busyImport || !importRawText.trim()"
              @click="confirmImport"
            >
              {{ busyImport ? '入库与验真中…' : '✓ 确认入库并挂入画布' }}
            </button>
          </div>
        </div>

        <!-- Parsed Preview Box -->
        <div v-if="importPreview" class="xch-parsed">
          <div class="xch-parsed-title">
            <strong>解析预览：{{ importPreview.title }}</strong>
            <span class="xch-mono">
              提取主张 {{ (importPreview.claims || []).length }} 条 · 可执行 Spec {{ (importPreview.extracted_proposals || []).length }} 个
            </span>
          </div>
          <p class="xch-parsed-sum">{{ importPreview.summary }}</p>
          <ul v-if="importPreview.claims?.length" class="xch-parsed-list">
            <li v-for="(cl, idx) in importPreview.claims.slice(0, 4)" :key="idx">{{ cl }}</li>
          </ul>
        </div>
      </article>
    </div>

    <!-- Bottom: 4-State Cross-Verification Ledger -->
    <section class="xch-ledger">
      <div class="xch-ledger-head">
        <div>
          <h3>双向互证台账（{{ filteredCheckpoints.length }} 条检查点）</h3>
          <p class="xch-mini">每条导出与导回均带 SHA-256 指纹与四态裁决，可随时在画布中定位或沉淀至共识库。</p>
        </div>
        <div class="xch-ledger-filters">
          <button type="button" class="xch-fpill" :class="{ 'is-active': dirFilter === 'all' }" @click="dirFilter = 'all'">全部</button>
          <button type="button" class="xch-fpill" :class="{ 'is-active': dirFilter === 'REVERSE_DIAGNOSIS_OUT' }" @click="dirFilter = 'REVERSE_DIAGNOSIS_OUT'">↗ 导出</button>
          <button type="button" class="xch-fpill" :class="{ 'is-active': dirFilter === 'FORWARD_DERIVATION_IN' }" @click="dirFilter = 'FORWARD_DERIVATION_IN'">↙ 导回</button>
        </div>
      </div>

      <div v-if="filteredCheckpoints.length" class="xch-ledger-list">
        <article v-for="cp in filteredCheckpoints" :key="cp.checkpoint_id" class="xch-cp">
          <div class="xch-cp-top">
            <div class="xch-cp-left">
              <span class="xch-dir-badge" :class="cp.direction === 'REVERSE_DIAGNOSIS_OUT' ? 'is-out' : 'is-in'">
                {{ cp.direction === 'REVERSE_DIAGNOSIS_OUT' ? '↗ 导出诊断' : '↙ 外部导回' }}
              </span>
              <span class="xch-verdict-pill" :class="`is-${(cp.verdict_state || '').toLowerCase()}`">
                {{ verdictShortLabel(cp.verdict_state) }}
              </span>
              <strong>{{ cp.title }}</strong>
            </div>
            <span class="xch-mono">{{ cp.source_platform }} → {{ cp.target_platform }} · {{ (cp.content_sha256 || '').slice(0, 8) }}</span>
          </div>

          <p v-if="cp.summary" class="xch-cp-sum">{{ cp.summary }}</p>

          <div v-if="cp.created_candidate_verdicts?.length" class="xch-cp-cands">
            <button
              v-for="cv in cp.created_candidate_verdicts"
              :key="cv.candidate_id"
              type="button"
              class="xch-cand-link"
              @click="$emit('locate-candidate', cv.candidate_id)"
            >
              ⬡ 画布定位：{{ cv.name }}（{{ cv.verdict }}）
            </button>
          </div>

          <div class="xch-cp-foot">
            <label class="xch-verdict-picker">
              <span>四态互证裁决：</span>
              <select
                :value="cp.verdict_state"
                @change="changeVerdict(cp.checkpoint_id, $event.target.value)"
              >
                <option value="PENDING_VERIFICATION">待逆向实证</option>
                <option value="CONFIRMED">🟢 双证一致（理论与实证吻合）</option>
                <option value="THEORY_FALSIFIED">🔴 理论未过实证（硬边界证伪）</option>
                <option value="EMPIRICAL_UNEXPLAINED">🟡 经验缺机理（有效但缺解释）</option>
                <option value="DEFINITION_DRIFT">🟣 口径漂移（需人工仲裁）</option>
              </select>
            </label>
            <div class="xch-cp-actions">
              <button
                v-if="cp.candidate_id"
                type="button"
                class="xch-mini-btn"
                @click="$emit('locate-candidate', cp.candidate_id)"
              >
                ⬡ 在画布中查看
              </button>
              <button
                type="button"
                class="xch-mini-btn"
                @click="promoteToMemory(cp)"
              >
                ❖ 沉淀至共识/禁区
              </button>
            </div>
          </div>
        </article>
      </div>

      <div v-else class="xch-empty">
        暂无跨平台互证记录。点击上方「生成标准互证简报」导出 `.md` 拖入阿里百慕大 `shared/`，或粘贴外部正向推导报告即可建立第一条检查点。
      </div>
    </section>
  </section>
</template>

<script setup>
import { computed, inject, ref, watch } from 'vue'
import studioApi from '../studioApi.js'

const workspaceTheme = inject('workspaceTheme', ref('light'))
const isDark = computed(() => workspaceTheme?.value === 'dark')

const props = defineProps({
  quest: { type: Object, default: null },
  candidates: { type: Array, default: () => [] },
  checkpoints: { type: Array, default: () => [] },
  focusCandidateId: { type: String, default: '' },
})

const emit = defineEmits(['updated', 'locate-candidate', 'promote-memory'])

const exportCandidateId = ref('')
const targetPlatform = ref('alibaba_bermuda_shared')
const includePitfalls = ref(true)
const includeConsensus = ref(true)
const customQuestion = ref('')
const exportResult = ref(null)
const busyExport = ref(false)

const sourcePlatform = ref('alibaba_bermuda')
const parentCandidateId = ref('')
const importFilename = ref('')
const importRawText = ref('')
const autoCreateCandidate = ref(true)
const importPreview = ref(null)
const busyImport = ref(false)

const dirFilter = ref('all')
const localError = ref('')
const localNotice = ref('')

watch(
  () => props.focusCandidateId,
  (val) => {
    if (val) {
      exportCandidateId.value = val
      parentCandidateId.value = val
    }
  },
  { immediate: true },
)

watch(
  () => props.quest?.quest_id,
  () => {
    exportResult.value = null
    importPreview.value = null
    localError.value = ''
    localNotice.value = ''
  },
)

const filteredCheckpoints = computed(() => {
  if (dirFilter.value === 'all') return props.checkpoints
  return props.checkpoints.filter((c) => c.direction === dirFilter.value)
})

function verdictShortLabel(state) {
  const map = {
    CONFIRMED: '双证一致',
    THEORY_FALSIFIED: '理论未过实证',
    EMPIRICAL_UNEXPLAINED: '经验缺机理',
    DEFINITION_DRIFT: '口径漂移',
    PENDING_VERIFICATION: '待逆向实证',
  }
  return map[state] || state || '待互证'
}

async function generateExport() {
  if (!props.quest) return
  localError.value = ''
  localNotice.value = ''
  busyExport.value = true
  try {
    const res = await studioApi.exportExchange(props.quest.quest_id, {
      candidate_id: exportCandidateId.value || null,
      target_platform: targetPlatform.value,
      include_pitfalls: includePitfalls.value,
      include_consensus: includeConsensus.value,
      custom_question: customQuestion.value.trim(),
      persist: true,
    })
    exportResult.value = res
    localNotice.value = `已生成标准互证简报 ${res.filename_md}，可直接下载并上传至阿里百慕大 shared/ 目录。`
    emit('updated')
  } catch (err) {
    localError.value = err?.message || '生成导出简报失败'
  } finally {
    busyExport.value = false
  }
}

async function copyMarkdown() {
  if (!exportResult.value?.markdown) return
  try {
    await navigator.clipboard.writeText(exportResult.value.markdown)
    localNotice.value = 'Markdown 互证简报已复制到剪贴板。'
  } catch {
    localError.value = '浏览器剪贴板写入受限，请直接点击「下载 .md」。'
  }
}

function downloadBlob(content, filename, mime = 'text/markdown;charset=utf-8') {
  const blob = new Blob([content], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

function downloadExportMd() {
  if (!exportResult.value) return
  downloadBlob(exportResult.value.markdown, exportResult.value.filename_md || 'phoenix_to_bermuda.md')
}

function downloadExportJson() {
  if (!exportResult.value) return
  downloadBlob(
    JSON.stringify(exportResult.value.json_packet || {}, null, 2),
    exportResult.value.filename_json || 'phoenix_exchange.json',
    'application/json;charset=utf-8',
  )
}

function onFilePicked(ev) {
  const file = ev.target?.files?.[0]
  if (!file) return
  importFilename.value = file.name
  const reader = new FileReader()
  reader.onload = () => {
    importRawText.value = String(reader.result || '')
    importPreview.value = null
  }
  reader.readAsText(file, 'utf-8')
}

async function previewImport() {
  if (!props.quest || !importRawText.value.trim()) return
  localError.value = ''
  busyImport.value = true
  try {
    const res = await studioApi.previewExchangeImport(props.quest.quest_id, {
      raw_text: importRawText.value,
      source_platform: sourcePlatform.value,
      filename: importFilename.value,
    })
    importPreview.value = res.parsed || null
  } catch (err) {
    localError.value = err?.message || '解析外部报告失败'
  } finally {
    busyImport.value = false
  }
}

async function confirmImport() {
  if (!props.quest || !importRawText.value.trim()) return
  localError.value = ''
  localNotice.value = ''
  busyImport.value = true
  try {
    const res = await studioApi.importExchange(props.quest.quest_id, {
      raw_text: importRawText.value,
      source_platform: sourcePlatform.value,
      filename: importFilename.value,
      parent_candidate_id: parentCandidateId.value,
      auto_create_candidate: autoCreateCandidate.value,
      auto_verify: autoCreateCandidate.value,
    })
    const createdN = (res.created_candidates || []).length
    localNotice.value = createdN > 0
      ? `已入库互证检查点，并自动创建与验真 ${createdN} 个候选节点（可在逆向画布查看）。`
      : '已入库外部正向推导检查点并挂接至逆向画布。'
    importRawText.value = ''
    importFilename.value = ''
    importPreview.value = null
    emit('updated')
  } catch (err) {
    localError.value = err?.message || '导回入库失败'
  } finally {
    busyImport.value = false
  }
}

async function changeVerdict(checkpointId, verdictState) {
  if (!props.quest) return
  localError.value = ''
  try {
    await studioApi.updateExchangeVerdict(props.quest.quest_id, checkpointId, {
      verdict_state: verdictState,
    })
    localNotice.value = `互证状态已更新为「${verdictShortLabel(verdictState)}」。`
    emit('updated')
  } catch (err) {
    localError.value = err?.message || '更新互证状态失败'
  }
}

function promoteToMemory(cp) {
  const isPitfall = cp.verdict_state === 'THEORY_FALSIFIED' || cp.verdict_state === 'DEFINITION_DRIFT'
  emit('promote-memory', {
    kind: isPitfall ? 'pitfall' : 'confirmed',
    title: `[互证·${verdictShortLabel(cp.verdict_state)}] ${cp.title || '跨平台节点结论'}`,
    summary: cp.summary || (cp.claims || []).join('；') || '跨平台节点互证记录',
    conclusion: `来源：${cp.source_platform} → ${cp.target_platform}（SHA ${(cp.content_sha256 || '').slice(0, 10)}）`,
  })
}
</script>

<style scoped>
.xch {
  --x-surface: #ffffff;
  --x-surface-alt: #f8fafc;
  --x-border: #e2e8f0;
  --x-border-strong: #cbd5e1;
  --x-ink: #0f172a;
  --x-muted: #475569;
  --x-subtle: #64748b;
  --x-accent: #0284c7;
  --x-accent-soft: rgba(2, 132, 199, 0.1);
  --x-go: #059669;
  --x-go-soft: rgba(5, 150, 105, 0.12);
  --x-bad: #e11d48;
  --x-bad-soft: rgba(225, 29, 72, 0.1);
  --x-ex: #7c3aed;
  --x-ex-soft: rgba(124, 58, 237, 0.1);
  --x-warn: #d97706;
  --x-warn-soft: rgba(217, 119, 6, 0.12);
  padding: 24px 28px 44px;
  max-width: 1380px;
  margin: 0 auto;
  color: var(--x-ink);
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.xch.is-dark {
  --x-surface: #0f1726;
  --x-surface-alt: #131d31;
  --x-border: rgba(148, 163, 184, 0.18);
  --x-border-strong: rgba(148, 163, 184, 0.34);
  --x-ink: #e8eef8;
  --x-muted: #9fb0c8;
  --x-subtle: #788ba6;
  --x-accent: #38bdf8;
  --x-accent-soft: rgba(56, 189, 248, 0.16);
  --x-go: #10b981;
  --x-go-soft: rgba(16, 185, 129, 0.16);
  --x-bad: #f43f5e;
  --x-bad-soft: rgba(244, 63, 94, 0.16);
  --x-ex: #a78bfa;
  --x-ex-soft: rgba(167, 139, 250, 0.16);
  --x-warn: #f59e0b;
  --x-warn-soft: rgba(245, 158, 11, 0.16);
}

.xch-kicker {
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 700;
  color: var(--x-ex);
  letter-spacing: 0.06em;
  margin-bottom: 5px;
}

.xch-title {
  margin: 0;
  font-size: 23px;
  font-weight: 750;
}

.xch-sub {
  margin: 6px 0 0;
  font-size: 13.5px;
  color: var(--x-muted);
}

.xch-alert {
  margin: 0;
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 600;
}

.xch-alert.is-ok {
  background: var(--x-go-soft);
  border: 1px solid var(--x-go);
  color: var(--x-go);
}

.xch-alert.is-err {
  background: var(--x-bad-soft);
  border: 1px solid var(--x-bad);
  color: var(--x-bad);
}

.xch-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 18px;
}

.xch-card {
  background: var(--x-surface);
  border: 1px solid var(--x-border);
  border-radius: 14px;
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.xch-card-head h3 {
  margin: 8px 0 0;
  font-size: 16px;
  font-weight: 700;
}

.xch-dir-badge {
  display: inline-flex;
  align-items: center;
  font-size: 12px;
  font-weight: 700;
  padding: 2px 9px;
  border-radius: 999px;
}

.xch-dir-badge.is-out {
  background: var(--x-accent-soft);
  color: var(--x-accent);
}

.xch-dir-badge.is-in {
  background: var(--x-ex-soft);
  color: var(--x-ex);
}

.xch-form {
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.xch-row-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

.xch-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--x-muted);
}

.xch-field select,
.xch-field textarea {
  border-radius: 9px !important;
  border: 1px solid var(--x-border-strong) !important;
  background: var(--x-surface-alt) !important;
  color: var(--x-ink) !important;
  padding: 8px 10px !important;
  font-size: 13px !important;
}

.xch-checks-inline {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 13px;
  color: var(--x-ink);
}

.xch-checks-inline label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}

.xch-upload-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.xch-file-label {
  display: inline-flex;
  align-items: center;
  padding: 7px 12px;
  border-radius: 9px;
  border: 1px dashed var(--x-ex);
  background: var(--x-ex-soft);
  color: var(--x-ex);
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
}

.xch-file-label input {
  display: none;
}

.xch-btn-row {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.xch-btn {
  padding: 9px 15px;
  border-radius: 10px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface-alt);
  color: var(--x-ink);
  font-size: 13px;
  font-weight: 650;
}

.xch-btn--primary {
  background: var(--x-accent);
  border-color: var(--x-accent);
  color: #ffffff;
}

.xch.is-dark .xch-btn--primary {
  color: #06101c;
}

.xch-btn--ex {
  background: var(--x-ex);
  border-color: var(--x-ex);
  color: #ffffff;
}

.xch-preview,
.xch-parsed {
  border-top: 1px solid var(--x-border);
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.xch-preview-bar,
.xch-parsed-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.xch-preview-btns {
  display: flex;
  gap: 6px;
}

.xch-mini-btn {
  padding: 4px 10px;
  border-radius: 8px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface-alt);
  color: var(--x-ink);
  font-size: 12px;
  font-weight: 600;
}

.xch-mini-btn.is-accent {
  background: var(--x-accent-soft);
  border-color: var(--x-accent);
  color: var(--x-accent);
}

.xch-code {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--x-surface-alt);
  border: 1px solid var(--x-border);
  font-family: var(--mono);
  font-size: 12px;
  max-height: 220px;
  overflow: auto;
}

.xch-parsed-sum {
  margin: 0;
  font-size: 13px;
  color: var(--x-muted);
}

.xch-parsed-list {
  margin: 0;
  padding-left: 18px;
  font-size: 12.5px;
}

.xch-mono {
  font-family: var(--mono);
  font-size: 12px;
  color: var(--x-subtle);
}

/* Ledger */
.xch-ledger {
  background: var(--x-surface);
  border: 1px solid var(--x-border);
  border-radius: 14px;
  padding: 18px 20px;
}

.xch-ledger-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.xch-ledger-head h3 {
  margin: 0;
  font-size: 16px;
}

.xch-mini {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--x-muted);
}

.xch-ledger-filters {
  display: flex;
  gap: 6px;
}

.xch-fpill {
  padding: 4px 11px;
  border-radius: 999px;
  border: 1px solid var(--x-border);
  background: var(--x-surface-alt);
  color: var(--x-muted);
  font-size: 12px;
  font-weight: 600;
}

.xch-fpill.is-active {
  background: var(--x-accent-soft);
  border-color: var(--x-accent);
  color: var(--x-accent);
}

.xch-ledger-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.xch-cp {
  border: 1px solid var(--x-border);
  background: var(--x-surface-alt);
  border-radius: 12px;
  padding: 13px 15px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.xch-cp-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.xch-cp-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.xch-verdict-pill {
  font-size: 12px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--x-surface);
  border: 1px solid var(--x-border);
}

.xch-verdict-pill.is-confirmed {
  background: var(--x-go-soft);
  border-color: transparent;
  color: var(--x-go);
}

.xch-verdict-pill.is-theory_falsified {
  background: var(--x-bad-soft);
  border-color: transparent;
  color: var(--x-bad);
}

.xch-verdict-pill.is-empirical_unexplained {
  background: var(--x-warn-soft);
  border-color: transparent;
  color: var(--x-warn);
}

.xch-verdict-pill.is-definition_drift {
  background: var(--x-ex-soft);
  border-color: transparent;
  color: var(--x-ex);
}

.xch-cp-sum {
  margin: 0;
  font-size: 13px;
  color: var(--x-muted);
}

.xch-cp-cands {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.xch-cand-link {
  padding: 4px 10px;
  border-radius: 8px;
  border: 1px solid var(--x-accent);
  background: var(--x-accent-soft);
  color: var(--x-accent);
  font-size: 12px;
  font-weight: 600;
}

.xch-cp-foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 8px;
  border-top: 1px solid var(--x-border);
}

.xch-verdict-picker {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--x-muted);
}

.xch-verdict-picker select {
  border-radius: 8px !important;
  border: 1px solid var(--x-border-strong) !important;
  background: var(--x-surface) !important;
  color: var(--x-ink) !important;
  padding: 4px 8px !important;
  font-size: 12.5px !important;
}

.xch-cp-actions {
  display: flex;
  gap: 8px;
}

.xch-empty {
  padding: 28px;
  text-align: center;
  border: 1px dashed var(--x-border-strong);
  border-radius: 11px;
  color: var(--x-muted);
  font-size: 13.5px;
}

@media (max-width: 980px) {
  .xch-grid {
    grid-template-columns: 1fr;
  }
  .xch-row-2 {
    grid-template-columns: 1fr;
  }
}
</style>
