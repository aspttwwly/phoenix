<template>
  <section class="sdiary" :class="{ 'is-dark': isDark }">
    <!-- Header Bar -->
    <header class="sd-head">
      <div>
        <div class="sd-kicker">PHOENIX LIVING RESEARCH DIARY · 每日研发全流程日志</div>
        <h2 class="sd-title">{{ diary?.project_title || quest?.title || '研发全流程日记' }}</h2>
        <div class="sd-meta-row">
          <span class="sd-pill is-accent">已记录 {{ diary?.stats?.recorded_days || 0 }} 天</span>
          <span class="sd-pill">∑ {{ diary?.stats?.equation_blocks || 0 }} 公式</span>
          <span class="sd-mono" :title="diary?.rel_path">📄 {{ diary?.rel_path || 'docs/research_diaries/' }}</span>
          <span v-if="diary?.updated_at" class="sd-mono">· 更新 {{ fmtTime(diary.updated_at) }}</span>
        </div>
      </div>

      <div class="sd-actions">
        <button
          type="button"
          class="sd-btn sd-btn--primary"
          :disabled="busy"
          @click="toggleAppendForm"
        >
          {{ appendOpen ? '收起续写面板' : '+ 续写当日日记' }}
        </button>
        <button
          type="button"
          class="sd-btn"
          :class="{ 'is-active': editMode }"
          :disabled="busy"
          @click="toggleEditMode"
        >
          {{ editMode ? '👁 返回图文阅读' : '✎ 编辑原文 MD' }}
        </button>
        <button type="button" class="sd-btn" :disabled="busy || !diary?.markdown" @click="downloadMarkdown">
          ⬇ 下载 .md
        </button>
        <button type="button" class="sd-btn" :disabled="busy" title="同步磁盘与定时任务写入的最新日记" @click="loadDiary">
          ↻ 刷新同步
        </button>
      </div>
    </header>

    <p v-if="errorMsg" class="sd-alert is-err" role="alert">{{ errorMsg }}</p>
    <p v-if="noticeMsg" class="sd-alert is-ok" role="status">{{ noticeMsg }}</p>

    <!-- Structured Quick-Append Day Entry Drawer -->
    <section v-if="appendOpen" class="sd-append-box">
      <div class="sd-append-head">
        <div>
          <h3>续写新一日研发记录（支持数据表格、LaTeX 公式与新想法）</h3>
          <p class="sd-mini">可点右侧按钮直接从当前 Phoenix 画布、互证台账与 SymPy 公式库一键抓取草稿，补充修改后写入日记。</p>
        </div>
        <button type="button" class="sd-btn sd-btn--ex" :disabled="busy" @click="autoDraftFromCanvas">
          {{ busy ? '采集中…' : '⚡ 从当前画布一键采集草稿' }}
        </button>
      </div>

      <div class="sd-form-row">
        <label class="sd-field">
          <span>日程编号与日期</span>
          <input v-model="appendForm.day_label" type="text" placeholder="例如：Day 3｜2026-12-08" />
        </label>
        <label class="sd-field">
          <span>当日主题标题</span>
          <input v-model="appendForm.title" type="text" placeholder="例如：M2 多级最优级数 N* 与 15mm 实测可行域" />
        </label>
      </div>

      <div class="sd-form-grid">
        <label class="sd-field">
          <span>1. Bermuda 做了什么</span>
          <textarea v-model="appendForm.bermuda_done" rows="3" placeholder="记录当日 Bermuda 推进节点、新入池共识、验证脚本与结论…"></textarea>
        </label>
        <label class="sd-field">
          <span>2. 我们（你 + Phoenix）做了什么</span>
          <textarea v-model="appendForm.we_done" rows="3" placeholder="记录契约红线修订、画布主干开辟/证伪剪枝、跨平台复核与定靶…"></textarea>
        </label>
        <label class="sd-field">
          <span>3. 核心数据与数学表达式（支持 $...$ / $$...$$ 及 Markdown 表格）</span>
          <textarea v-model="appendForm.data_and_math" rows="3" placeholder="列核心数据表、仿真指标或 $$F = \sqrt{2\dot{m}P}$$ 数学表达式…"></textarea>
        </label>
        <label class="sd-field">
          <span>4. 当日想法与核心结论</span>
          <textarea v-model="appendForm.ideas_and_conclusions" rows="3" placeholder="记录灵感火花、已证实/已证伪结论、开放分歧与跨界构想…"></textarea>
        </label>
      </div>

      <label class="sd-field">
        <span>5. 研发进展与次日接力靶点</span>
        <textarea v-model="appendForm.next_targets" rows="2" placeholder="明确下一轮（明天）最核心的攻坚目标与剪枝指令…"></textarea>
      </label>

      <div class="sd-append-foot">
        <button type="button" class="sd-btn" @click="appendOpen = false">取消</button>
        <button
          type="button"
          class="sd-btn sd-btn--primary"
          :disabled="busy || !hasAppendContent"
          @click="submitAppend"
        >
          {{ busy ? '写入中…' : '✓ 写入研发日记' }}
        </button>
      </div>
    </section>

    <!-- Main 2-Column Reading / Editing Split -->
    <div class="sd-body">
      <!-- Left Day Timeline Rail -->
      <aside class="sd-outline">
        <div class="sd-outline-head">日程时间轴</div>
        <button
          type="button"
          class="sd-day-card"
          :class="{ 'is-active': selectedSectionId === 'ALL' }"
          @click="selectedSectionId = 'ALL'"
        >
          <div class="sd-dc-top">
            <strong>◈ 全流程总览</strong>
            <span class="sd-mono">{{ diary?.stats?.recorded_days || 0 }} 天</span>
          </div>
          <span class="sd-dc-prev">完整阅读从 Day 1 至今的演进脉络、公式与结论</span>
        </button>

        <button
          v-for="sec in (diary?.sections || [])"
          :key="sec.id"
          type="button"
          class="sd-day-card"
          :class="{ 'is-active': selectedSectionId === sec.id, 'is-placeholder': sec.is_placeholder }"
          @click="selectedSectionId = sec.id"
        >
          <div class="sd-dc-top">
            <strong>{{ sec.day_number ? `Day ${sec.day_number}` : '章节' }}</strong>
            <span class="sd-mono">{{ sec.is_placeholder ? '待续写' : `${sec.line_count} 行` }}</span>
          </div>
          <div class="sd-dc-title">{{ sec.heading }}</div>
          <span v-if="sec.preview" class="sd-dc-prev">{{ sec.preview }}</span>
        </button>
      </aside>

      <!-- Right Canvas: Full Markdown Editor OR Rich Rendered KaTeX Article -->
      <article class="sd-reader">
        <div v-if="editMode" class="sd-editor-wrap">
          <div class="sd-editor-bar">
            <span class="sd-mono">正在直接编辑 {{ diary?.filename }}（保存后与定时任务文件实时同步）</span>
            <div class="sd-editor-btns">
              <button type="button" class="sd-btn" @click="editMode = false">取消</button>
              <button type="button" class="sd-btn sd-btn--primary" :disabled="busy" @click="saveFullMarkdown">
                {{ busy ? '保存中…' : '✓ 保存全文' }}
              </button>
            </div>
          </div>
          <textarea v-model="editDraft" class="sd-textarea" spellcheck="false"></textarea>
        </div>

        <div v-else-if="loading && !diary" class="sd-loading">正在加载研发全流程日记…</div>

        <div v-else class="sd-article" v-html="renderedHtml"></div>
      </article>
    </div>
  </section>
</template>

<script setup>
import { computed, inject, ref, watch } from 'vue'
import katex from 'katex'
import 'katex/dist/katex.min.css'
import studioApi from '../studioApi.js'

const workspaceTheme = inject('workspaceTheme', ref('light'))
const isDark = computed(() => workspaceTheme?.value === 'dark')

const props = defineProps({
  quest: { type: Object, default: null },
})

const emit = defineEmits(['days-loaded'])

const diary = ref(null)
const loading = ref(false)
const busy = ref(false)
const errorMsg = ref('')
const noticeMsg = ref('')

const selectedSectionId = ref('ALL')
const editMode = ref(false)
const editDraft = ref('')

const appendOpen = ref(false)
const appendForm = ref({
  day_label: '',
  title: '',
  bermuda_done: '',
  we_done: '',
  data_and_math: '',
  ideas_and_conclusions: '',
  next_targets: '',
})

const hasAppendContent = computed(() =>
  Boolean(
    appendForm.value.bermuda_done.trim()
      || appendForm.value.we_done.trim()
      || appendForm.value.data_and_math.trim()
      || appendForm.value.ideas_and_conclusions.trim()
      || appendForm.value.next_targets.trim(),
  ),
)

function escapeHtml(raw) {
  return String(raw || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function renderTeX(tex, displayMode = false) {
  const clean = String(tex || '').trim()
  if (!clean) return ''
  try {
    return katex.renderToString(clean, {
      displayMode,
      throwOnError: false,
      strict: 'ignore',
      trust: false,
    })
  } catch {
    return `<code class="sd-code-inline">${escapeHtml(clean)}</code>`
  }
}

function renderInline(raw) {
  const tokens = []
  const stash = (html) => {
    const idx = tokens.length
    tokens.push(html)
    return `@@SD_TOK_${idx}@@`
  }
  let s = String(raw || '')
  // Inline code first so $ inside backticks renders literally
  s = s.replace(/`([^`\r\n]+)`/g, (_, code) => stash(`<code class="sd-code-inline">${escapeHtml(code)}</code>`))
  // Inline display $$...$$ inside list lines
  s = s.replace(/\$\$([^$\r\n]+?)\$\$/g, (_, expr) => stash(`<span class="sd-math-inline">${renderTeX(expr, false)}</span>`))
  // Inline \(...\)
  s = s.replace(/\\\((.+?)\\\)/g, (_, expr) => stash(`<span class="sd-math-inline">${renderTeX(expr, false)}</span>`))
  // Inline $...$ (skip bare prices like $100)
  s = s.replace(/(?<!\\)\$([^$\r\n]{1,220}?)(?<!\\)\$/g, (full, expr) => {
    if (/^\d+(?:[.,]\d+)?(?:\s*[kKmMbB%])?$/.test(expr.trim())) return full
    return stash(`<span class="sd-math-inline">${renderTeX(expr, false)}</span>`)
  })
  // Markdown links [label](url) -> show clean label pill (safe, no raw javascript:)
  s = s.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, url) => {
    const cleanUrl = String(url || '').trim()
    if (/^(https?:|file:)/i.test(cleanUrl)) {
      return stash(`<a class="sd-link" href="${escapeHtml(cleanUrl)}" target="_blank" rel="noopener">${escapeHtml(label)}</a>`)
    }
    return stash(`<span class="sd-ref">${escapeHtml(label)}</span>`)
  })

  let safe = escapeHtml(s)
  safe = safe.replace(/\*\*([^*\r\n]+)\*\*/g, '<strong>$1</strong>')
  safe = safe.replace(/\*([^*\r\n]+)\*/g, '<em>$1</em>')
  safe = safe.replace(/@@SD_TOK_(\d+)@@/g, (_, idx) => tokens[Number(idx)] || '')
  return safe
}

function renderMarkdownWithKatex(mdText) {
  const text = String(mdText || '').replace(/\r\n/g, '\n')
  if (!text.trim()) return '<p class="sd-empty">暂无日记内容。</p>'

  const lines = text.split('\n')
  const out = []
  let i = 0

  while (i < lines.length) {
    const line = lines[i]
    const trimmed = line.trim()

    if (!trimmed) {
      i += 1
      continue
    }

    // Horizontal rule
    if (/^---+$/.test(trimmed)) {
      out.push('<hr class="sd-hr" />')
      i += 1
      continue
    }

    // Display Math Block $$ ... $$
    if (trimmed.startsWith('$$')) {
      if (trimmed.length > 4 && trimmed.endsWith('$$')) {
        const expr = trimmed.slice(2, -2)
        out.push(`<div class="sd-math-block">${renderTeX(expr, true)}</div>`)
        i += 1
        continue
      }
      const mathLines = [trimmed.slice(2)]
      i += 1
      while (i < lines.length && !lines[i].trim().endsWith('$$')) {
        mathLines.push(lines[i])
        i += 1
      }
      if (i < lines.length) {
        mathLines.push(lines[i].trim().slice(0, -2))
        i += 1
      }
      out.push(`<div class="sd-math-block">${renderTeX(mathLines.join('\n'), true)}</div>`)
      continue
    }

    // Fenced code / mermaid block
    if (trimmed.startsWith('```')) {
      const lang = trimmed.slice(3).trim().toLowerCase()
      const codeLines = []
      i += 1
      while (i < lines.length && !lines[i].trim().startsWith('```')) {
        codeLines.push(lines[i])
        i += 1
      }
      if (i < lines.length) i += 1
      if (lang === 'mermaid') {
        // Render mermaid flowchart nodes as a sleek visual milestone stepper strip!
        const steps = []
        const rawCode = codeLines.join('\n')
        const reNode = /\w+\["([^"]+)"\]/g
        let m
        while ((m = reNode.exec(rawCode)) !== null) {
          steps.push(m[1].replace(/\\n/g, ' · '))
        }
        if (steps.length) {
          const itemsHtml = steps
            .map((st, idx) => `<div class="sd-flow-step"><span class="sd-flow-idx">${idx + 1}</span><span>${escapeHtml(st)}</span></div>`)
            .join('<span class="sd-flow-arr">→</span>')
          out.push(`<div class="sd-flow-strip">${itemsHtml}</div>`)
        } else {
          out.push(`<pre class="sd-pre"><code>${escapeHtml(rawCode)}</code></pre>`)
        }
      } else {
        out.push(`<pre class="sd-pre"><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`)
      }
      continue
    }

    // Headings
    const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/)
    if (hMatch) {
      const lvl = hMatch[1].length
      out.push(`<h${lvl} class="sd-h${lvl}">${renderInline(hMatch[2])}</h${lvl}>`)
      i += 1
      continue
    }

    // Blockquote
    if (trimmed.startsWith('>')) {
      const qLines = []
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        qLines.push(renderInline(lines[i].trim().replace(/^>\s?/, '')))
        i += 1
      }
      out.push(`<blockquote class="sd-quote">${qLines.join('<br/>')}</blockquote>`)
      continue
    }

    // GFM Table
    if (trimmed.includes('|') && i + 1 < lines.length && /^\|?[\s:-]+\|[\s|:-]+$/.test(lines[i + 1].trim())) {
      const headers = trimmed.replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim())
      const rows = []
      i += 2
      while (i < lines.length && lines[i].trim().includes('|')) {
        rows.push(lines[i].trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim()))
        i += 1
      }
      const thHtml = headers.map((h) => `<th>${renderInline(h)}</th>`).join('')
      const tbHtml = rows
        .map((r) => `<tr>${r.map((c) => `<td>${renderInline(c)}</td>`).join('')}</tr>`)
        .join('')
      out.push(`<div class="sd-tbl-wrap"><table class="sd-tbl"><thead><tr>${thHtml}</tr></thead><tbody>${tbHtml}</tbody></table></div>`)
      continue
    }

    // Unordered list
    if (/^[-*•]\s+/.test(trimmed)) {
      const items = []
      while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
        const indent = lines[i].search(/\S/)
        const content = lines[i].trim().replace(/^[-*•]\s+/, '')
        items.push(`<li class="${indent >= 2 ? 'is-sub' : ''}">${renderInline(content)}</li>`)
        i += 1
      }
      out.push(`<ul class="sd-ul">${items.join('')}</ul>`)
      continue
    }

    // Ordered list
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = []
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        const content = lines[i].trim().replace(/^\d+\.\s+/, '')
        items.push(`<li>${renderInline(content)}</li>`)
        i += 1
      }
      out.push(`<ol class="sd-ol">${items.join('')}</ol>`)
      continue
    }

    // Plain paragraph
    const pLines = [renderInline(trimmed)]
    i += 1
    while (
      i < lines.length
      && lines[i].trim()
      && !/^(#{1,4}\s|>|```|\$\$|---+|[-*•]\s|\d+\.\s)/.test(lines[i].trim())
    ) {
      pLines.push(renderInline(lines[i].trim()))
      i += 1
    }
    out.push(`<p class="sd-p">${pLines.join('<br/>')}</p>`)
  }
  return out.join('\n')
}

const activeMarkdown = computed(() => {
  if (!diary.value) return ''
  if (selectedSectionId.value === 'ALL') return diary.value.markdown || ''
  const sec = (diary.value.sections || []).find((s) => s.id === selectedSectionId.value)
  return sec ? sec.markdown : diary.value.markdown || ''
})

const renderedHtml = computed(() => renderMarkdownWithKatex(activeMarkdown.value))

function fmtTime(iso) {
  try {
    return new Date(iso).toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
  } catch {
    return String(iso || '')
  }
}

async function loadDiary() {
  if (!props.quest?.quest_id) return
  loading.value = true
  errorMsg.value = ''
  try {
    const res = await studioApi.diary(props.quest.quest_id)
    diary.value = res
    emit('days-loaded', res?.stats?.recorded_days || 0)
    if (selectedSectionId.value !== 'ALL' && !(res.sections || []).some((s) => s.id === selectedSectionId.value)) {
      selectedSectionId.value = 'ALL'
    }
  } catch (err) {
    errorMsg.value = err?.message || '读取研发日记失败'
  } finally {
    loading.value = false
  }
}

function toggleEditMode() {
  if (!editMode.value) {
    editDraft.value = diary.value?.markdown || ''
    editMode.value = true
    appendOpen.value = false
  } else {
    editMode.value = false
  }
}

function toggleAppendForm() {
  appendOpen.value = !appendOpen.value
  if (appendOpen.value) {
    editMode.value = false
    if (!appendForm.value.day_label) {
      const days = diary.value?.stats?.recorded_days || 0
      const d = new Date()
      const ds = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
      appendForm.value.day_label = `Day ${days + 1}｜${ds}`
    }
  }
}

async function autoDraftFromCanvas() {
  if (!props.quest?.quest_id) return
  busy.value = true
  errorMsg.value = ''
  noticeMsg.value = ''
  try {
    const res = await studioApi.appendDiary(props.quest.quest_id, { auto_draft: true, persist: false })
    if (res?.draft) {
      appendForm.value = { ...res.draft }
      noticeMsg.value = '已从当前画布、互证公式与契约修订自动采集草稿，你可直接补充想法和数据后点击写入。'
    }
  } catch (err) {
    errorMsg.value = err?.message || '采集画布草稿失败'
  } finally {
    busy.value = false
  }
}

async function submitAppend() {
  if (!props.quest?.quest_id || !hasAppendContent.value) return
  busy.value = true
  errorMsg.value = ''
  noticeMsg.value = ''
  try {
    const res = await studioApi.appendDiary(props.quest.quest_id, {
      ...appendForm.value,
      auto_draft: false,
      persist: true,
    })
    diary.value = res.diary
    emit('days-loaded', res.diary?.stats?.recorded_days || 0)
    appendOpen.value = false
    appendForm.value = { day_label: '', title: '', bermuda_done: '', we_done: '', data_and_math: '', ideas_and_conclusions: '', next_targets: '' }
    selectedSectionId.value = 'ALL'
    noticeMsg.value = '已将当日研发日记写入文件并刷新展示。'
  } catch (err) {
    errorMsg.value = err?.message || '写入研发日记失败'
  } finally {
    busy.value = false
  }
}

async function saveFullMarkdown() {
  if (!props.quest?.quest_id || !editDraft.value.trim()) return
  busy.value = true
  errorMsg.value = ''
  noticeMsg.value = ''
  try {
    const res = await studioApi.saveDiary(props.quest.quest_id, { markdown: editDraft.value })
    diary.value = res
    emit('days-loaded', res?.stats?.recorded_days || 0)
    editMode.value = false
    noticeMsg.value = `已保存 ${res.filename}（SHA ${res.sha256}）。`
  } catch (err) {
    errorMsg.value = err?.message || '保存日记全文失败'
  } finally {
    busy.value = false
  }
}

function downloadMarkdown() {
  if (!diary.value?.markdown) return
  const blob = new Blob([diary.value.markdown], { type: 'text/markdown; charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = diary.value.filename || 'research_diary.md'
  a.click()
  URL.revokeObjectURL(url)
}

watch(
  () => props.quest?.quest_id,
  () => {
    editMode.value = false
    appendOpen.value = false
    selectedSectionId.value = 'ALL'
    loadDiary()
  },
  { immediate: true },
)
</script>

<style scoped>
.sdiary {
  --sd-bg: #f6f8fb;
  --sd-surface: #ffffff;
  --sd-surface-alt: #f8fafc;
  --sd-border: #e2e8f0;
  --sd-border-strong: #cbd5e1;
  --sd-ink: #0f172a;
  --sd-muted: #475569;
  --sd-subtle: #64748b;
  --sd-accent: #0284c7;
  --sd-accent-soft: rgba(2, 132, 199, 0.1);
  --sd-ex: #7c3aed;
  --sd-ex-soft: rgba(124, 58, 237, 0.1);
  --sd-go: #059669;
  --sd-go-soft: rgba(5, 150, 105, 0.12);
  --sd-bad: #e11d48;
  --sd-bad-soft: rgba(225, 29, 72, 0.1);
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 20px 24px 32px;
  background: var(--sd-bg);
  color: var(--sd-ink);
  min-height: 100%;
}

.sdiary.is-dark {
  --sd-bg: #0b0e14;
  --sd-surface: #131823;
  --sd-surface-alt: #182030;
  --sd-border: #232d40;
  --sd-border-strong: #32405a;
  --sd-ink: #e8eef7;
  --sd-muted: #9aa7bd;
  --sd-subtle: #7888a3;
  --sd-accent: #38bdf8;
  --sd-accent-soft: rgba(56, 189, 248, 0.14);
  --sd-ex: #a78bfa;
  --sd-ex-soft: rgba(167, 139, 250, 0.16);
  --sd-go: #34d399;
  --sd-go-soft: rgba(52, 211, 153, 0.14);
  --sd-bad: #fb7185;
  --sd-bad-soft: rgba(251, 113, 133, 0.14);
}

.sd-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.sd-kicker {
  font-size: 11px;
  font-weight: 750;
  letter-spacing: 0.08em;
  color: var(--sd-accent);
}

.sd-title {
  margin: 4px 0 8px;
  font-size: 21px;
  font-weight: 800;
}

.sd-meta-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sd-pill {
  font-size: 11.5px;
  font-weight: 700;
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--sd-surface);
  border: 1px solid var(--sd-border-strong);
  color: var(--sd-muted);
}

.sd-pill.is-accent {
  background: var(--sd-accent-soft);
  border-color: var(--sd-accent);
  color: var(--sd-accent);
}

.sd-mono {
  font-family: var(--mono);
  font-size: 12px;
  color: var(--sd-subtle);
}

.sd-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.sd-btn {
  padding: 7px 13px;
  border-radius: 9px;
  border: 1px solid var(--sd-border-strong);
  background: var(--sd-surface);
  color: var(--sd-ink);
  font-size: 12.5px;
  font-weight: 650;
  transition: all 0.14s ease;
}

.sd-btn:hover:not(:disabled) {
  border-color: var(--sd-accent);
  color: var(--sd-accent);
}

.sd-btn.is-active {
  background: var(--sd-accent-soft);
  border-color: var(--sd-accent);
  color: var(--sd-accent);
}

.sd-btn--primary {
  background: var(--sd-accent);
  border-color: var(--sd-accent);
  color: #ffffff;
}

.sdiary.is-dark .sd-btn--primary {
  color: #06101c;
}

.sd-btn--ex {
  background: var(--sd-ex-soft);
  border-color: var(--sd-ex);
  color: var(--sd-ex);
}

.sd-alert {
  margin: 0;
  padding: 9px 13px;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 600;
}

.sd-alert.is-err {
  background: var(--sd-bad-soft);
  border: 1px solid var(--sd-bad);
  color: var(--sd-bad);
}

.sd-alert.is-ok {
  background: var(--sd-go-soft);
  border: 1px solid var(--sd-go);
  color: var(--sd-go);
}

.sd-append-box {
  background: var(--sd-surface);
  border: 1px solid var(--sd-border-strong);
  border-radius: 14px;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sd-append-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}

.sd-append-head h3 {
  margin: 0;
  font-size: 15.5px;
}

.sd-mini {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--sd-muted);
}

.sd-form-row,
.sd-form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 11px;
}

.sd-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 650;
  color: var(--sd-muted);
}

.sd-field input,
.sd-field textarea {
  border-radius: 9px !important;
  border: 1px solid var(--sd-border-strong) !important;
  background: var(--sd-surface-alt) !important;
  color: var(--sd-ink) !important;
  padding: 8px 10px !important;
  font-size: 13px !important;
  line-height: 1.5;
}

.sd-append-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.sd-body {
  display: grid;
  grid-template-columns: 248px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.sd-outline {
  display: flex;
  flex-direction: column;
  gap: 8px;
  position: sticky;
  top: 12px;
}

.sd-outline-head {
  font-size: 11.5px;
  font-weight: 750;
  color: var(--sd-subtle);
  letter-spacing: 0.05em;
  padding: 0 4px;
}

.sd-day-card {
  text-align: left;
  padding: 10px 12px;
  border-radius: 11px;
  border: 1px solid var(--sd-border);
  background: var(--sd-surface);
  color: var(--sd-ink);
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: all 0.14s ease;
}

.sd-day-card:hover {
  border-color: var(--sd-accent);
}

.sd-day-card.is-active {
  background: var(--sd-accent-soft);
  border-color: var(--sd-accent);
}

.sd-day-card.is-placeholder {
  border-style: dashed;
  opacity: 0.72;
}

.sd-dc-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
}

.sd-dc-title {
  font-size: 12.5px;
  font-weight: 650;
  line-height: 1.35;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.sd-dc-prev {
  font-size: 11.5px;
  color: var(--sd-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.sd-reader {
  background: var(--sd-surface);
  border: 1px solid var(--sd-border);
  border-radius: 14px;
  padding: 22px 26px;
  min-height: 520px;
}

.sd-editor-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sd-editor-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.sd-editor-btns {
  display: flex;
  gap: 8px;
}

.sd-textarea {
  width: 100%;
  min-height: 560px;
  border-radius: 10px !important;
  border: 1px solid var(--sd-border-strong) !important;
  background: var(--sd-surface-alt) !important;
  color: var(--sd-ink) !important;
  font-family: var(--mono) !important;
  font-size: 13px !important;
  line-height: 1.65 !important;
  padding: 14px !important;
}

.sd-loading {
  padding: 40px;
  text-align: center;
  color: var(--sd-muted);
}

/* Rich Rendered Diary Typography + KaTeX */
.sd-article {
  line-height: 1.75;
  font-size: 14.5px;
  color: var(--sd-ink);
}

.sd-article :deep(.sd-h1) {
  margin: 0 0 14px;
  font-size: 22px;
  font-weight: 800;
  border-bottom: 1px solid var(--sd-border);
  padding-bottom: 10px;
}

.sd-article :deep(.sd-h2) {
  margin: 22px 0 12px;
  font-size: 18px;
  font-weight: 800;
  color: var(--sd-accent);
}

.sd-article :deep(.sd-h3) {
  margin: 16px 0 8px;
  font-size: 15px;
  font-weight: 750;
}

.sd-article :deep(.sd-h4) {
  margin: 12px 0 6px;
  font-size: 14px;
  font-weight: 700;
  color: var(--sd-muted);
}

.sd-article :deep(.sd-p) {
  margin: 8px 0;
}

.sd-article :deep(.sd-hr) {
  border: none;
  border-top: 1px dashed var(--sd-border-strong);
  margin: 20px 0;
}

.sd-article :deep(.sd-quote) {
  margin: 12px 0;
  padding: 10px 14px;
  border-left: 3.5px solid var(--sd-accent);
  background: var(--sd-surface-alt);
  border-radius: 0 10px 10px 0;
  font-size: 13.5px;
  color: var(--sd-muted);
}

.sd-article :deep(.sd-ul),
.sd-article :deep(.sd-ol) {
  margin: 8px 0 12px;
  padding-left: 22px;
}

.sd-article :deep(.sd-ul li),
.sd-article :deep(.sd-ol li) {
  margin: 5px 0;
}

.sd-article :deep(.sd-ul li.is-sub) {
  margin-left: 18px;
  list-style-type: circle;
}

.sd-article :deep(.sd-code-inline) {
  font-family: var(--mono);
  font-size: 12.5px;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--sd-surface-alt);
  border: 1px solid var(--sd-border);
}

.sd-article :deep(.sd-pre) {
  margin: 12px 0;
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--sd-surface-alt);
  border: 1px solid var(--sd-border);
  overflow-x: auto;
  font-family: var(--mono);
  font-size: 12.5px;
  line-height: 1.55;
}

.sd-article :deep(.sd-math-block) {
  margin: 12px 0;
  padding: 10px 14px;
  border-radius: 10px;
  background: var(--sd-surface-alt);
  border: 1px solid var(--sd-border);
  overflow-x: auto;
  text-align: center;
}

.sd-article :deep(.sd-math-inline) {
  display: inline-block;
  vertical-align: middle;
}

.sd-article :deep(.sd-tbl-wrap) {
  margin: 12px 0;
  overflow-x: auto;
}

.sd-article :deep(.sd-tbl) {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.sd-article :deep(.sd-tbl th),
.sd-article :deep(.sd-tbl td) {
  border: 1px solid var(--sd-border);
  padding: 7px 10px;
  text-align: left;
}

.sd-article :deep(.sd-tbl th) {
  background: var(--sd-surface-alt);
  font-weight: 700;
}

.sd-article :deep(.sd-flow-strip) {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin: 12px 0;
  padding: 12px 14px;
  border-radius: 12px;
  background: var(--sd-surface-alt);
  border: 1px solid var(--sd-border-strong);
}

.sd-article :deep(.sd-flow-step) {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 11px;
  border-radius: 9px;
  background: var(--sd-surface);
  border: 1px solid var(--sd-accent);
  font-size: 12.5px;
  font-weight: 600;
}

.sd-article :deep(.sd-flow-idx) {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: var(--sd-accent);
  color: #ffffff;
  font-family: var(--mono);
  font-size: 11px;
  font-weight: 800;
  flex: none;
}

.sdiary.is-dark .sd-article :deep(.sd-flow-idx) {
  color: #06101c;
}

.sd-article :deep(.sd-flow-arr) {
  color: var(--sd-accent);
  font-weight: 800;
}

.sd-article :deep(.sd-link) {
  color: var(--sd-accent);
  text-decoration: underline;
}

@media (max-width: 960px) {
  .sd-body {
    grid-template-columns: 1fr;
  }
  .sd-outline {
    position: static;
  }
  .sd-form-row,
  .sd-form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
