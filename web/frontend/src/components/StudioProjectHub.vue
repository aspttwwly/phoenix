<template>
  <section class="phub" :class="{ 'is-dark': isDark }">
    <!-- Hero Bar -->
    <header class="phub-head">
      <div>
        <div class="phub-kicker">PHOENIX INVERSE DESIGN PLATFORM · PROJECT HUB</div>
        <h2 class="phub-title">逆向设计项目大厅</h2>
        <p class="phub-sub">
          先锁定不可妥协的现实硬边界，再驱动多模型发散、确定性验真证伪与跨平台正向推导互证（阿里百慕大 / Gemini / 本地引擎）。
        </p>
      </div>
      <div class="phub-head-actions">
        <button
          type="button"
          class="phub-btn phub-btn--primary"
          :disabled="!!busy"
          @click="createOpen = !createOpen"
        >
          {{ createOpen ? '收起新建面板' : '+ 新建逆向设计项目' }}
        </button>
      </div>
    </header>

    <!-- Domain Filter Strip -->
    <div class="phub-filters" role="tablist" aria-label="按研究领域筛选项目">
      <button
        v-for="tab in domainTabs"
        :key="tab.key"
        type="button"
        role="tab"
        class="phub-filter-pill"
        :class="{ 'is-active': activeDomain === tab.key }"
        :aria-selected="activeDomain === tab.key"
        @click="activeDomain = tab.key"
      >
        <span>{{ tab.label }}</span>
        <span class="phub-filter-count">{{ tab.count }}</span>
      </button>
    </div>

    <!-- Collapsible New Project Drawer -->
    <section v-if="createOpen" class="phub-create-drawer">
      <div class="phub-drawer-head">
        <div>
          <h3 class="phub-h3">选择领域模板快速建项（支持自定义目标与硬约束）</h3>
          <p class="phub-mini">策略研发自动启用月度滚动寻优协议；物理/工程包络模板天然支持与阿里百慕大正向推导互证。</p>
        </div>
        <button type="button" class="phub-link-btn" @click="createOpen = false">关闭 ×</button>
      </div>

      <div class="phub-tpl-grid">
        <button
          v-for="tpl in templates"
          :key="tpl.template_id"
          type="button"
          class="phub-tpl-card"
          :class="{ 'is-selected': selectedTemplateId === tpl.template_id }"
          @click="pickTemplate(tpl)"
        >
          <div class="phub-tpl-top">
            <span class="phub-domain-chip" :class="`is-${tpl.domain}`">{{ domainLabel(tpl.domain) }}</span>
            <span class="phub-mono">{{ tpl.verifier_id }}</span>
          </div>
          <strong class="phub-tpl-title">{{ tpl.label }}</strong>
          <p class="phub-tpl-desc">{{ tpl.short_desc }}</p>
        </button>
      </div>

      <div v-if="selectedTemplate" class="phub-custom-form">
        <div class="phub-form-row">
          <label class="phub-field">
            <span>项目标题</span>
            <input v-model="draftTitle" type="text" placeholder="输入逆向设计项目标题" />
          </label>
          <label class="phub-field">
            <span>验真引擎（只读绑定模板）</span>
            <input :value="`${domainLabel(selectedTemplate.domain)} · ${selectedTemplate.verifier_id}`" type="text" disabled />
          </label>
        </div>
        <label class="phub-field">
          <span>核心目标（Objective）</span>
          <textarea v-model="draftObjective" rows="2" placeholder="明确最终需要满足的目标"></textarea>
        </label>
        <label class="phub-field">
          <span>不可妥协硬边界（每行一条 Hard Constraint）</span>
          <textarea v-model="draftConstraints" rows="3" placeholder="每行一条硬约束"></textarea>
        </label>
        <div class="phub-form-actions">
          <button type="button" class="phub-btn phub-btn--ghost" @click="createOpen = false">取消</button>
          <button
            type="button"
            class="phub-btn phub-btn--primary"
            :disabled="!!busy || !draftTitle.trim()"
            @click="submitCreate"
          >
            {{ busy ? '创建中…' : '创建并进入逆向画布 →' }}
          </button>
        </div>
      </div>
    </section>

    <!-- Project Cards Grid -->
    <div v-if="filteredQuests.length" class="phub-grid">
      <article
        v-for="q in filteredQuests"
        :key="q.quest_id"
        class="phub-card"
        :class="{ 'is-current': q.quest_id === activeQuestId }"
        tabindex="0"
        @click="$emit('select-quest', q.quest_id)"
        @keydown.enter.prevent="$emit('select-quest', q.quest_id)"
      >
        <div class="phub-card-top">
          <span class="phub-domain-chip" :class="`is-${q.domain}`">{{ domainLabel(q.domain) }}</span>
          <div class="phub-card-badges">
            <span
              class="phub-status-pill"
              :class="q.status === 'frozen' ? 'is-frozen' : 'is-draft'"
            >
              <i aria-hidden="true"></i>
              {{ q.status === 'frozen' ? '契约已冻结' : '草稿' }}
            </span>
            <span v-if="q.quest_id === activeQuestId" class="phub-active-pill">当前项目</span>
          </div>
        </div>

        <h3 class="phub-card-title">{{ q.title }}</h3>
        <p class="phub-card-obj">{{ q.objective }}</p>

        <!-- Compact Health Pulse Bar -->
        <div class="phub-pulse-bar" :title="`放行 ${q.go_count || 0} / 证伪 ${q.falsified_count || 0} / 总候选 ${q.candidate_count || 0}`">
          <span class="phub-pulse-go" :style="{ width: pulsePct(q.go_count, q.candidate_count) }"></span>
          <span class="phub-pulse-bad" :style="{ width: pulsePct(q.falsified_count, q.candidate_count) }"></span>
        </div>

        <div class="phub-stats">
          <div class="phub-stat">
            <span>候选</span>
            <strong>{{ q.candidate_count || 0 }}</strong>
          </div>
          <div class="phub-stat is-go">
            <span>放行</span>
            <strong>{{ q.go_count || 0 }}</strong>
          </div>
          <div class="phub-stat is-bad">
            <span>证伪</span>
            <strong>{{ q.falsified_count || 0 }}</strong>
          </div>
          <div class="phub-stat is-ex">
            <span>互证</span>
            <strong>{{ q.exchange_count || 0 }}</strong>
          </div>
        </div>

        <footer class="phub-card-foot">
          <span class="phub-mono">{{ q.verifier_id }}</span>
          <span class="phub-enter-link">进入画布 →</span>
        </footer>
      </article>
    </div>

    <div v-else class="phub-empty">
      <p>当前筛选领域下暂无项目，可点击右上角「+ 新建逆向设计项目」立即创建。</p>
    </div>
  </section>
</template>

<script setup>
import { computed, inject, ref } from 'vue'

const workspaceTheme = inject('workspaceTheme', ref('light'))
const isDark = computed(() => workspaceTheme?.value === 'dark')

const props = defineProps({
  quests: { type: Array, default: () => [] },
  templates: { type: Array, default: () => [] },
  activeQuestId: { type: String, default: '' },
  busy: { type: String, default: '' },
})

const emit = defineEmits(['select-quest', 'create-quest'])

const activeDomain = ref('all')
const createOpen = ref(false)
const selectedTemplateId = ref('')
const draftTitle = ref('')
const draftObjective = ref('')
const draftConstraints = ref('')

const DOMAIN_MAP = {
  strategy: '量化策略逆向',
  physics: '物理与工程',
  network: '网络拓扑',
  math: '数学反例',
  learning: '跨界学习',
  custom: '自定义引擎',
  general: '通用逆向',
}

function domainLabel(domain) {
  return DOMAIN_MAP[domain] || domain || '通用逆向'
}

const domainTabs = computed(() => {
  const counts = { all: props.quests.length }
  for (const q of props.quests) {
    const d = q.domain || 'general'
    counts[d] = (counts[d] || 0) + 1
  }
  const order = ['all', 'strategy', 'physics', 'network', 'math', 'learning', 'custom']
  const tabs = []
  for (const key of order) {
    if (key === 'all' || counts[key] > 0) {
      tabs.push({
        key,
        label: key === 'all' ? '全部项目' : domainLabel(key),
        count: counts[key] || 0,
      })
    }
  }
  return tabs
})

const filteredQuests = computed(() => {
  if (activeDomain.value === 'all') return props.quests
  return props.quests.filter((q) => (q.domain || 'general') === activeDomain.value)
})

const selectedTemplate = computed(() =>
  props.templates.find((t) => t.template_id === selectedTemplateId.value) || null,
)

function pickTemplate(tpl) {
  selectedTemplateId.value = tpl.template_id
  draftTitle.value = tpl.title || tpl.label || ''
  draftObjective.value = tpl.objective || ''
  draftConstraints.value = (tpl.hard_constraints || []).join('\n')
}

function submitCreate() {
  if (!selectedTemplate.value) return
  const constraints = draftConstraints.value
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean)
  emit('create-quest', {
    template_id: selectedTemplate.value.template_id,
    title: draftTitle.value.trim(),
    objective: draftObjective.value.trim(),
    hard_constraints: constraints.length ? constraints : undefined,
  })
  createOpen.value = false
}

function pulsePct(part, total) {
  const t = Number(total) || 0
  if (t <= 0) return '0%'
  return `${Math.min(100, Math.round(((Number(part) || 0) / t) * 100))}%`
}
</script>

<style scoped>
.phub {
  --ph-surface: #ffffff;
  --ph-surface-alt: #f8fafc;
  --ph-border: #e2e8f0;
  --ph-border-strong: #cbd5e1;
  --ph-ink: #0f172a;
  --ph-muted: #475569;
  --ph-subtle: #64748b;
  --ph-accent: #0284c7;
  --ph-accent-soft: rgba(2, 132, 199, 0.1);
  --ph-go: #059669;
  --ph-go-soft: rgba(5, 150, 105, 0.12);
  --ph-bad: #e11d48;
  --ph-bad-soft: rgba(225, 29, 72, 0.1);
  --ph-ex: #7c3aed;
  --ph-ex-soft: rgba(124, 58, 237, 0.1);
  --ph-warn: #d97706;
  --ph-warn-soft: rgba(217, 119, 6, 0.12);
  padding: 28px 32px 48px;
  max-width: 1380px;
  margin: 0 auto;
  color: var(--ph-ink);
}

.phub.is-dark {
  --ph-surface: #0f1726;
  --ph-surface-alt: #131d31;
  --ph-border: rgba(148, 163, 184, 0.18);
  --ph-border-strong: rgba(148, 163, 184, 0.34);
  --ph-ink: #e8eef8;
  --ph-muted: #9fb0c8;
  --ph-subtle: #788ba6;
  --ph-accent: #38bdf8;
  --ph-accent-soft: rgba(56, 189, 248, 0.15);
  --ph-go: #10b981;
  --ph-go-soft: rgba(16, 185, 129, 0.16);
  --ph-bad: #f43f5e;
  --ph-bad-soft: rgba(244, 63, 94, 0.16);
  --ph-ex: #a78bfa;
  --ph-ex-soft: rgba(167, 139, 250, 0.16);
  --ph-warn: #f59e0b;
  --ph-warn-soft: rgba(245, 158, 11, 0.16);
}

.phub-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 20px;
  flex-wrap: wrap;
  margin-bottom: 20px;
}

.phub-kicker {
  font-family: var(--mono);
  font-size: 12px;
  letter-spacing: 0.08em;
  color: var(--ph-accent);
  font-weight: 700;
  margin-bottom: 6px;
}

.phub-title {
  margin: 0;
  font-size: 28px;
  font-weight: 750;
  letter-spacing: -0.02em;
  line-height: 1.25;
}

.phub-sub {
  margin: 8px 0 0;
  font-size: 14px;
  color: var(--ph-muted);
  max-width: 720px;
}

.phub-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 10px 18px;
  border-radius: 10px;
  font-size: 13.5px;
  font-weight: 600;
  border: 1px solid var(--ph-border-strong);
  transition: all 0.15s ease;
}

.phub-btn--primary {
  background: var(--ph-accent);
  color: #ffffff;
  border-color: var(--ph-accent);
}

.phub.is-dark .phub-btn--primary {
  color: #06101c;
}

.phub-btn--primary:hover:not(:disabled) {
  filter: brightness(1.08);
  transform: translateY(-1px);
}

.phub-btn--ghost {
  background: transparent;
  color: var(--ph-ink);
}

.phub-filters {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 22px;
}

.phub-filter-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 13px;
  border-radius: 999px;
  border: 1px solid var(--ph-border);
  background: var(--ph-surface);
  color: var(--ph-muted);
  font-size: 13px;
  font-weight: 600;
  transition: all 0.15s ease;
}

.phub-filter-pill:hover {
  border-color: var(--ph-accent);
  color: var(--ph-ink);
}

.phub-filter-pill.is-active {
  background: var(--ph-accent-soft);
  border-color: var(--ph-accent);
  color: var(--ph-accent);
}

.phub-filter-count {
  font-family: var(--mono);
  font-size: 12px;
  opacity: 0.85;
}

.phub-create-drawer {
  background: var(--ph-surface);
  border: 1px solid var(--ph-accent);
  border-radius: 14px;
  padding: 20px;
  margin-bottom: 24px;
}

.phub-drawer-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 14px;
}

.phub-h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
}

.phub-mini {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--ph-muted);
}

.phub-link-btn {
  background: transparent;
  border: none;
  color: var(--ph-muted);
  font-size: 13px;
  padding: 4px 8px;
}

.phub-link-btn:hover {
  color: var(--ph-ink);
}

.phub-tpl-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 12px;
}

.phub-tpl-card {
  text-align: left;
  padding: 14px;
  border-radius: 12px;
  border: 1px solid var(--ph-border);
  background: var(--ph-surface-alt);
  color: var(--ph-ink);
  display: flex;
  flex-direction: column;
  gap: 7px;
  transition: all 0.15s ease;
}

.phub-tpl-card:hover {
  border-color: var(--ph-accent);
}

.phub-tpl-card.is-selected {
  border-color: var(--ph-accent);
  background: var(--ph-accent-soft);
}

.phub-tpl-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.phub-tpl-title {
  font-size: 14px;
  line-height: 1.4;
}

.phub-tpl-desc {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--ph-muted);
}

.phub-custom-form {
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--ph-border);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.phub-form-row {
  display: grid;
  grid-template-columns: 1.5fr 1fr;
  gap: 12px;
}

.phub-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ph-muted);
}

.phub-field input,
.phub-field textarea {
  border-radius: 9px !important;
  border: 1px solid var(--ph-border-strong) !important;
  background: var(--ph-surface-alt) !important;
  color: var(--ph-ink) !important;
  padding: 8px 11px !important;
  font-size: 13.5px;
}

.phub-form-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

.phub-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
  gap: 16px;
}

.phub-card {
  background: var(--ph-surface);
  border: 1px solid var(--ph-border);
  border-radius: 14px;
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  cursor: pointer;
  transition: transform 0.16s ease, border-color 0.16s ease, box-shadow 0.16s ease;
}

.phub-card:hover {
  transform: translateY(-2px);
  border-color: var(--ph-accent);
  box-shadow: 0 10px 26px rgba(15, 23, 42, 0.08);
}

.phub.is-dark .phub-card:hover {
  box-shadow: 0 12px 30px rgba(0, 0, 0, 0.36);
}

.phub-card.is-current {
  border-color: var(--ph-accent);
  box-shadow: 0 0 0 1px var(--ph-accent);
}

.phub-card-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.phub-card-badges {
  display: flex;
  align-items: center;
  gap: 6px;
}

.phub-domain-chip {
  font-size: 12px;
  font-weight: 700;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--ph-accent-soft);
  color: var(--ph-accent);
}

.phub-domain-chip.is-physics {
  background: var(--ph-ex-soft);
  color: var(--ph-ex);
}

.phub-domain-chip.is-network {
  background: var(--ph-go-soft);
  color: var(--ph-go);
}

.phub-domain-chip.is-math,
.phub-domain-chip.is-learning {
  background: var(--ph-warn-soft);
  color: var(--ph-warn);
}

.phub-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
}

.phub-status-pill i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.phub-status-pill.is-frozen {
  background: var(--ph-go-soft);
  color: var(--ph-go);
}

.phub-status-pill.is-frozen i {
  background: var(--ph-go);
}

.phub-status-pill.is-draft {
  background: var(--ph-warn-soft);
  color: var(--ph-warn);
}

.phub-status-pill.is-draft i {
  background: var(--ph-warn);
}

.phub-active-pill {
  font-size: 12px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--ph-accent);
  color: #ffffff;
}

.phub.is-dark .phub-active-pill {
  color: #06101c;
}

.phub-card-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  line-height: 1.4;
}

.phub-card-obj {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--ph-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-height: 40px;
}

.phub-pulse-bar {
  height: 5px;
  border-radius: 999px;
  background: var(--ph-border);
  overflow: hidden;
  display: flex;
}

.phub-pulse-go {
  background: var(--ph-go);
  height: 100%;
}

.phub-pulse-bad {
  background: var(--ph-bad);
  height: 100%;
}

.phub-stats {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 8px;
}

.phub-stat {
  background: var(--ph-surface-alt);
  border: 1px solid var(--ph-border);
  border-radius: 10px;
  padding: 7px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.phub-stat span {
  font-size: 12px;
  color: var(--ph-subtle);
}

.phub-stat strong {
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
}

.phub-stat.is-go strong {
  color: var(--ph-go);
}

.phub-stat.is-bad strong {
  color: var(--ph-bad);
}

.phub-stat.is-ex strong {
  color: var(--ph-ex);
}

.phub-card-foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-top: 8px;
  border-top: 1px solid var(--ph-border);
  font-size: 12.5px;
}

.phub-mono {
  font-family: var(--mono);
  font-size: 12px;
  color: var(--ph-subtle);
}

.phub-enter-link {
  font-weight: 700;
  color: var(--ph-accent);
}

.phub-empty {
  text-align: center;
  padding: 48px 20px;
  border: 1px dashed var(--ph-border-strong);
  border-radius: 14px;
  color: var(--ph-muted);
}

@media (max-width: 780px) {
  .phub {
    padding: 18px 16px 36px;
  }
  .phub-form-row {
    grid-template-columns: 1fr;
  }
}
</style>
