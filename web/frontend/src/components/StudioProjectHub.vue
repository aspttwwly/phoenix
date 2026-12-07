<template>
  <section class="phub" :class="{ 'is-dark': isDark }">
    <!-- Hero Bar -->
    <header class="phub-head">
      <div>
        <div class="phub-kicker">PHOENIX INVERSE DESIGN PLATFORM · PROJECT HUB</div>
        <h2 class="phub-title">逆向设计项目大厅</h2>
        <p class="phub-sub">
          按科研项目统筹多阶段演进（阶段 1 → 阶段 N），清晰留痕每次硬边界升级、基线引入与证伪沉淀；随时开启新的跨领域逆向项目或联手百慕大互证。
        </p>
      </div>
      <div class="phub-head-actions">
        <button
          type="button"
          class="phub-btn phub-btn--primary"
          :disabled="!!busy"
          @click="openNewProjectDrawer()"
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

    <!-- Collapsible New Project / Next Stage Drawer -->
    <section v-if="createOpen" class="phub-create-drawer">
      <div class="phub-drawer-head">
        <div>
          <h3 class="phub-h3">
            {{ targetProjectForStage ? `为「${targetProjectForStage.title}」推进下一演进阶段（Stage ${targetProjectForStage.latest_stage_index + 1}）` : '新建独立逆向设计项目' }}
          </h3>
          <p class="phub-mini">
            {{ targetProjectForStage
              ? '新阶段将自动归属同一项目演进时间线，并可在项目全景画布中连续呈现。'
              : '策略研发默认启用月度滚动寻优协议；物理/工程包络模板已内置分布式射流蒙皮参数，天然适配百慕大正向互证。' }}
          </p>
        </div>
        <button type="button" class="phub-link-btn" @click="closeCreateDrawer">关闭 ×</button>
      </div>

      <!-- Mode Toggle when existing projects exist -->
      <div v-if="normalizedProjects.length" class="phub-mode-row">
        <button
          type="button"
          class="phub-mode-pill"
          :class="{ 'is-active': !targetProjectId }"
          @click="targetProjectId = ''"
        >
          ✦ 新建独立科研项目
        </button>
        <button
          v-for="p in normalizedProjects"
          :key="p.project_id"
          type="button"
          class="phub-mode-pill"
          :class="{ 'is-active': targetProjectId === p.project_id }"
          @click="targetProjectId = p.project_id"
        >
          ↳ 续接「{{ p.title }}」Stage {{ p.latest_stage_index + 1 }}
        </button>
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
            <span>{{ targetProjectForStage ? '本阶段标题' : '项目名称（画布主标题）' }}</span>
            <input v-model="draftTitle" type="text" placeholder="例如：分布式射流蒙皮可控姿态力矩机理与工程逆向" />
          </label>
          <label class="phub-field">
            <span>本阶段演进补充 / 新增机制（可选）</span>
            <input v-model="draftMilestone" type="text" placeholder="例如：对接百慕大 Day 1-2 推导 / 引入在役基线对抗" />
          </label>
        </div>

        <!-- Dual-Anchor Configuration Grid: Left Origin vs Right Target Lock -->
        <div class="phub-anchor-grid">
          <div class="phub-anchor-box is-origin">
            <div class="phub-anchor-head">
              <span class="phub-anchor-dot is-origin">◉</span>
              <strong>左端 · 探索出发点（ORIGIN）</strong>
            </div>
            <label class="phub-field">
              <span>协作推导平台</span>
              <select v-model="draftOriginPlatform">
                <option value="alibaba_bermuda">百慕大科研平台 (Bermuda)</option>
                <option value="phoenix_local">Phoenix 本地逆向推演</option>
                <option value="external_lab">外部仿真 / 实验台</option>
              </select>
            </label>
            <label class="phub-field">
              <span>出发点标题</span>
              <input v-model="draftOriginTitle" type="text" placeholder="例如：百慕大出发点 · 分布式射流蒙皮初始命题" />
            </label>
            <label class="phub-field">
              <span>出发点说明（初始问题 / 已有基线）</span>
              <textarea v-model="draftOriginSummary" rows="3" placeholder="简述从何处出发（如百慕大的核心命题、初始模型假设或探索分支）"></textarea>
            </label>
          </div>

          <div class="phub-anchor-box is-target">
            <div class="phub-anchor-head">
              <span class="phub-anchor-dot is-target">◎</span>
              <strong>右端 · Phoenix 终极目标（TARGET LOCK）</strong>
            </div>
            <label class="phub-field">
              <span>终极目标（Objective）</span>
              <textarea v-model="draftObjective" rows="2" placeholder="明确整张画布所有主干共同冲向的终极工程/科研目标"></textarea>
            </label>
            <label class="phub-field">
              <span>不可妥协硬红线（每行一条 Hard Constraint）</span>
              <textarea v-model="draftConstraints" rows="3" placeholder="每行一条硬约束（厚度、功耗、可测推力、回撤等）"></textarea>
            </label>
            <label class="phub-field">
              <span>验收通过标准（每行一条 Acceptance Criteria，可选）</span>
              <textarea v-model="draftAcceptance" rows="2" placeholder="每行一条最终达成判据"></textarea>
            </label>
          </div>
        </div>

        <div class="phub-form-actions">
          <button type="button" class="phub-btn phub-btn--ghost" @click="closeCreateDrawer">取消</button>
          <button
            type="button"
            class="phub-btn phub-btn--primary"
            :disabled="!!busy || !draftTitle.trim()"
            @click="submitCreate"
          >
            {{ busy ? '创建中…' : '创建并进入双端生长画布 →' }}
          </button>
        </div>
      </div>
    </section>

    <!-- Project Evolution Cards List -->
    <div v-if="filteredProjects.length" class="phub-projects">
      <article
        v-for="proj in filteredProjects"
        :key="proj.project_id"
        class="phub-proj-card"
        :class="{ 'is-current': isCurrentProject(proj) }"
      >
        <!-- Project Top Summary Row (click to expand/collapse stage timeline) -->
        <div
          class="phub-proj-header is-toggleable"
          role="button"
          tabindex="0"
          :aria-expanded="isStagesExpanded(proj.project_id)"
          title="点击展开或折叠项目演进阶段轨迹"
          @click="toggleProjectStages(proj.project_id)"
          @keydown.enter.prevent="toggleProjectStages(proj.project_id)"
          @keydown.space.prevent="toggleProjectStages(proj.project_id)"
        >
          <div class="phub-proj-head-left">
            <div class="phub-proj-badges">
              <span class="phub-domain-chip" :class="`is-${proj.domain}`">{{ domainLabel(proj.domain) }}</span>
              <span class="phub-stage-count-chip">共 {{ proj.stage_count }} 个演进阶段</span>
              <span v-if="isCurrentProject(proj)" class="phub-active-pill">当前项目</span>
            </div>
            <h3 class="phub-proj-title">{{ proj.title }}</h3>
            <p class="phub-proj-obj">{{ proj.objective }}</p>
          </div>

          <div class="phub-proj-kpis">
            <div class="phub-kpi"><span>阶段</span><strong>{{ proj.stage_count }}</strong></div>
            <div class="phub-kpi"><span>总候选</span><strong>{{ proj.total_candidates }}</strong></div>
            <div class="phub-kpi is-go"><span>放行</span><strong>{{ proj.total_go }}</strong></div>
            <div class="phub-kpi is-bad"><span>证伪</span><strong>{{ proj.total_falsified }}</strong></div>
            <div class="phub-kpi is-ex"><span>互证</span><strong>{{ proj.total_exchange }}</strong></div>
          </div>
        </div>

        <!-- Aggregated Health Bar -->
        <div class="phub-pulse-bar" :title="`总放行 ${proj.total_go} / 总证伪 ${proj.total_falsified} / 总候选 ${proj.total_candidates}`">
          <span class="phub-pulse-go" :style="{ width: pulsePct(proj.total_go, proj.total_candidates) }"></span>
          <span class="phub-pulse-bad" :style="{ width: pulsePct(proj.total_falsified, proj.total_candidates) }"></span>
        </div>

        <!-- Collapsible Multi-Stage Evolution Timeline (Collapsed by Default) -->
        <div class="phub-timeline">
          <button
            type="button"
            class="phub-timeline-toggle"
            :class="{ 'is-open': isStagesExpanded(proj.project_id) }"
            :aria-expanded="isStagesExpanded(proj.project_id)"
            @click="toggleProjectStages(proj.project_id)"
          >
            <span class="phub-tl-left">
              <span class="phub-tl-caret" aria-hidden="true">{{ isStagesExpanded(proj.project_id) ? '▾' : '▸' }}</span>
              <span>{{ isStagesExpanded(proj.project_id) ? '收起演进阶段轨迹' : `展开演进阶段轨迹（共 ${proj.stage_count} 个阶段）` }}</span>
            </span>
            <span class="phub-tl-mini-pills">
              <span
                v-for="st in proj.stages"
                :key="`mini-${st.quest_id}`"
                class="phub-mini-s"
                :class="{ 'is-active': st.quest_id === activeQuestId }"
              >
                S{{ st.stage_index }}
              </span>
            </span>
          </button>
          <div v-if="isStagesExpanded(proj.project_id)" class="phub-stage-list">
            <button
              v-for="(st, idx) in proj.stages"
              :key="st.quest_id"
              type="button"
              class="phub-stage-row"
              :class="{ 'is-active-stage': st.quest_id === activeQuestId, 'is-latest': idx === proj.stages.length - 1 }"
              @click="$emit('select-quest', { questId: st.quest_id, scope: 'stage' })"
            >
              <div class="phub-stage-rail">
                <span class="phub-stage-dot">S{{ st.stage_index }}</span>
                <span v-if="idx < proj.stages.length - 1" class="phub-stage-line" aria-hidden="true"></span>
              </div>

              <div class="phub-stage-body">
                <div class="phub-stage-top">
                  <strong class="phub-stage-title">{{ st.title }}</strong>
                  <div class="phub-stage-tags">
                    <span class="phub-status-pill" :class="st.status === 'frozen' ? 'is-frozen' : 'is-draft'">
                      <i aria-hidden="true"></i>
                      {{ st.status === 'frozen' ? '已冻结' : '探索中' }}
                    </span>
                    <span class="phub-mono">{{ st.verifier_id }}</span>
                  </div>
                </div>

                <div v-if="st.stage_milestone" class="phub-stage-evo">
                  <span class="phub-evo-badge">✨ 演进新增</span>
                  <span>{{ st.stage_milestone }}</span>
                </div>

                <div class="phub-stage-metrics">
                  <span>候选 <b>{{ st.candidate_count }}</b></span>
                  <span class="is-go">放行 <b>{{ st.go_count }}</b></span>
                  <span class="is-bad">证伪 <b>{{ st.falsified_count }}</b></span>
                  <span v-if="st.exchange_count" class="is-ex">互证 <b>{{ st.exchange_count }}</b></span>
                  <span class="phub-stage-go">进入 S{{ st.stage_index }} 画布 →</span>
                </div>
              </div>
            </button>
          </div>
        </div>

        <!-- Project Card Footer Actions -->
        <footer class="phub-proj-foot">
          <button
            type="button"
            class="phub-btn phub-btn--primary"
            @click="$emit('select-quest', { questId: proj.latest_quest_id, scope: proj.stage_count > 1 ? 'project' : 'stage' })"
          >
            {{ proj.stage_count > 1 ? `◈ 打开项目全景画布（S1→S${proj.latest_stage_index}）` : '⬡ 进入逆向画布 →' }}
          </button>
          <button
            v-if="proj.stage_count > 1"
            type="button"
            class="phub-btn phub-btn--ghost"
            @click="$emit('select-quest', { questId: proj.latest_quest_id, scope: 'stage' })"
          >
            直达最新阶段 (S{{ proj.latest_stage_index }}) →
          </button>
          <button
            type="button"
            class="phub-btn phub-btn--stage"
            :disabled="!!busy"
            @click="openNextStageDrawer(proj)"
          >
            + 推进下一阶段 (S{{ proj.latest_stage_index + 1 }})
          </button>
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
  projects: { type: Array, default: () => [] },
  quests: { type: Array, default: () => [] },
  templates: { type: Array, default: () => [] },
  activeQuestId: { type: String, default: '' },
  busy: { type: String, default: '' },
})

const emit = defineEmits(['select-quest', 'create-quest'])

const activeDomain = ref('all')
const expandedProjectIds = ref([])
const createOpen = ref(false)

function isStagesExpanded(projectId) {
  return expandedProjectIds.value.includes(projectId)
}

function toggleProjectStages(projectId) {
  if (!projectId) return
  if (expandedProjectIds.value.includes(projectId)) {
    expandedProjectIds.value = expandedProjectIds.value.filter((id) => id !== projectId)
  } else {
    expandedProjectIds.value = [...expandedProjectIds.value, projectId]
  }
}
const targetProjectId = ref('')
const selectedTemplateId = ref('')
const draftTitle = ref('')
const draftMilestone = ref('')
const draftOriginPlatform = ref('alibaba_bermuda')
const draftOriginTitle = ref('')
const draftOriginSummary = ref('')
const draftObjective = ref('')
const draftConstraints = ref('')
const draftAcceptance = ref('')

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

// Fallback grouping if `projects` prop is empty while `quests` is present
const normalizedProjects = computed(() => {
  if (props.projects && props.projects.length) return props.projects
  const map = new Map()
  for (const q of props.quests || []) {
    const pid = q.project_id || `proj_${q.quest_id}`
    if (!map.has(pid)) {
      map.set(pid, {
        project_id: pid,
        title: q.project_title || q.title,
        domain: q.domain || 'general',
        latest_quest_id: q.quest_id,
        latest_stage_index: q.stage_index || 1,
        stage_count: 0,
        objective: q.objective || '',
        total_candidates: 0,
        total_go: 0,
        total_falsified: 0,
        total_exchange: 0,
        stages: [],
      })
    }
    const p = map.get(pid)
    p.stages.push(q)
    p.stage_count = p.stages.length
    p.total_candidates += Number(q.candidate_count || 0)
    p.total_go += Number(q.go_count || 0)
    p.total_falsified += Number(q.falsified_count || 0)
    p.total_exchange += Number(q.exchange_count || 0)
  }
  return Array.from(map.values())
})

const domainTabs = computed(() => {
  const counts = { all: normalizedProjects.value.length }
  for (const p of normalizedProjects.value) {
    const d = p.domain || 'general'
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

const filteredProjects = computed(() => {
  if (activeDomain.value === 'all') return normalizedProjects.value
  return normalizedProjects.value.filter((p) => (p.domain || 'general') === activeDomain.value)
})

const targetProjectForStage = computed(() =>
  normalizedProjects.value.find((p) => p.project_id === targetProjectId.value) || null,
)

const selectedTemplate = computed(() =>
  props.templates.find((t) => t.template_id === selectedTemplateId.value) || null,
)

function isCurrentProject(proj) {
  return (proj.stages || []).some((s) => s.quest_id === props.activeQuestId)
}

function openNewProjectDrawer() {
  if (createOpen.value) {
    closeCreateDrawer()
    return
  }
  targetProjectId.value = ''
  createOpen.value = true
}

function openNextStageDrawer(proj) {
  targetProjectId.value = proj.project_id
  createOpen.value = true
  const matchingTpl = props.templates.find((t) => t.domain === proj.domain) || props.templates[0]
  if (matchingTpl) {
    pickTemplate(matchingTpl)
    draftTitle.value = `阶段 ${proj.latest_stage_index + 1}：${proj.title}`
  }
}

function closeCreateDrawer() {
  createOpen.value = false
  targetProjectId.value = ''
}

function pickTemplate(tpl) {
  selectedTemplateId.value = tpl.template_id
  draftTitle.value = tpl.title || tpl.label || ''
  draftMilestone.value = targetProjectForStage.value
    ? `阶段 ${targetProjectForStage.value.latest_stage_index + 1} 演进深化`
    : '阶段 1 · 首轮双端锚定与多主干生长'
  draftOriginPlatform.value = tpl.origin_platform || (tpl.domain === 'physics' ? 'alibaba_bermuda' : 'phoenix_local')
  draftOriginTitle.value = tpl.origin_title || (tpl.domain === 'physics' ? '百慕大出发点 · 初始科学命题' : '探索出发点 · ORIGIN')
  draftOriginSummary.value = tpl.origin_summary || ''
  draftObjective.value = tpl.objective || ''
  draftConstraints.value = (tpl.hard_constraints || []).join('\n')
  draftAcceptance.value = (tpl.acceptance_criteria || []).join('\n')
}

function submitCreate() {
  if (!selectedTemplate.value) return
  const constraints = draftConstraints.value
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean)
  const acceptance = draftAcceptance.value
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean)
  const payload = {
    template_id: selectedTemplate.value.template_id,
    title: draftTitle.value.trim(),
    origin_platform: draftOriginPlatform.value,
    origin_title: draftOriginTitle.value.trim() || undefined,
    origin_summary: draftOriginSummary.value.trim() || undefined,
    objective: draftObjective.value.trim(),
    hard_constraints: constraints.length ? constraints : undefined,
    acceptance_criteria: acceptance.length ? acceptance : undefined,
    stage_milestone: draftMilestone.value.trim() || undefined,
  }
  if (targetProjectForStage.value) {
    payload.project_id = targetProjectForStage.value.project_id
    payload.project_title = targetProjectForStage.value.title
  } else {
    payload.project_title = draftTitle.value.trim()
  }
  emit('create-quest', payload)
  closeCreateDrawer()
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
  padding: 26px 32px 48px;
  max-width: 1320px;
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
  margin-bottom: 18px;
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
  font-size: 27px;
  font-weight: 750;
  letter-spacing: -0.02em;
}

.phub-sub {
  margin: 7px 0 0;
  font-size: 13.5px;
  color: var(--ph-muted);
  max-width: 760px;
}

.phub-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 9px 16px;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 650;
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
  background: var(--ph-surface-alt);
  color: var(--ph-ink);
}

.phub-btn--stage {
  background: var(--ph-ex-soft);
  border-color: var(--ph-ex);
  color: var(--ph-ex);
}

.phub-filters {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 20px;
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
}

.phub-filter-pill.is-active {
  background: var(--ph-accent-soft);
  border-color: var(--ph-accent);
  color: var(--ph-accent);
}

.phub-filter-count {
  font-family: var(--mono);
  font-size: 12px;
}

/* Creation Drawer */
.phub-create-drawer {
  background: var(--ph-surface);
  border: 1px solid var(--ph-accent);
  border-radius: 14px;
  padding: 20px;
  margin-bottom: 22px;
}

.phub-drawer-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 12px;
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
}

.phub-mode-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}

.phub-mode-pill {
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px solid var(--ph-border-strong);
  background: var(--ph-surface-alt);
  color: var(--ph-muted);
  font-size: 12.5px;
  font-weight: 600;
}

.phub-mode-pill.is-active {
  background: var(--ph-accent-soft);
  border-color: var(--ph-accent);
  color: var(--ph-accent);
}

.phub-tpl-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 11px;
}

.phub-tpl-card {
  text-align: left;
  padding: 13px;
  border-radius: 12px;
  border: 1px solid var(--ph-border);
  background: var(--ph-surface-alt);
  color: var(--ph-ink);
  display: flex;
  flex-direction: column;
  gap: 6px;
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
  font-size: 13.5px;
}

.phub-tpl-desc {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--ph-muted);
}

.phub-custom-form {
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--ph-border);
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.phub-form-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.phub-anchor-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}

@media (max-width: 860px) {
  .phub-anchor-grid {
    grid-template-columns: 1fr;
  }
}

.phub-anchor-box {
  border-radius: 12px;
  padding: 13px 14px;
  background: var(--ph-surface-alt);
  border: 1px solid var(--ph-border);
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.phub-anchor-box.is-origin {
  border-left: 3px solid #6366f1;
}

.phub-anchor-box.is-target {
  border-left: 3px solid var(--ph-accent);
}

.phub-anchor-head {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
}

.phub-anchor-dot.is-origin {
  color: #818cf8;
}

.phub-anchor-dot.is-target {
  color: var(--ph-accent);
}

.phub-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--ph-muted);
}

.phub-field input,
.phub-field select,
.phub-field textarea {
  border-radius: 9px !important;
  border: 1px solid var(--ph-border-strong) !important;
  background: var(--ph-surface-alt) !important;
  color: var(--ph-ink) !important;
  padding: 8px 11px !important;
  font-size: 13px;
}

.phub-form-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

/* Master Project Evolution Cards */
.phub-projects {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.phub-proj-card {
  background: var(--ph-surface);
  border: 1px solid var(--ph-border);
  border-radius: 16px;
  padding: 20px 22px;
  display: flex;
  flex-direction: column;
  gap: 15px;
}

.phub-proj-card.is-current {
  border-color: var(--ph-accent);
  box-shadow: 0 0 0 1px var(--ph-accent-soft);
}

.phub-proj-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 20px;
  flex-wrap: wrap;
}

.phub-proj-head-left {
  flex: 1 1 460px;
  min-width: 0;
}

.phub-proj-badges {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.phub-domain-chip {
  font-size: 12px;
  font-weight: 700;
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--ph-accent-soft);
  color: var(--ph-accent);
}

.phub-domain-chip.is-physics {
  background: var(--ph-ex-soft);
  color: var(--ph-ex);
}

.phub-stage-count-chip {
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 700;
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--ph-surface-alt);
  border: 1px solid var(--ph-border-strong);
  color: var(--ph-muted);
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

.phub-proj-title {
  margin: 0;
  font-size: 20px;
  font-weight: 750;
  line-height: 1.35;
}

.phub-proj-obj {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--ph-muted);
}

.phub-proj-kpis {
  display: grid;
  grid-template-columns: repeat(5, minmax(64px, 1fr));
  gap: 8px;
  flex: none;
}

.phub-kpi {
  background: var(--ph-surface-alt);
  border: 1px solid var(--ph-border);
  border-radius: 10px;
  padding: 8px 11px;
  text-align: center;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.phub-kpi span {
  font-size: 11.5px;
  color: var(--ph-subtle);
}

.phub-kpi strong {
  font-family: var(--mono);
  font-size: 16px;
  font-weight: 700;
}

.phub-kpi.is-go strong { color: var(--ph-go); }
.phub-kpi.is-bad strong { color: var(--ph-bad); }
.phub-kpi.is-ex strong { color: var(--ph-ex); }

.phub-pulse-bar {
  height: 5px;
  border-radius: 999px;
  background: var(--ph-border);
  overflow: hidden;
  display: flex;
}

.phub-pulse-go { background: var(--ph-go); height: 100%; }
.phub-pulse-bad { background: var(--ph-bad); height: 100%; }

/* Multi-Stage Evolution Timeline */
.phub-timeline {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.phub-timeline-label {
  font-size: 12px;
  font-weight: 700;
  color: var(--ph-subtle);
  letter-spacing: 0.03em;
}

.phub-stage-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.phub-stage-row {
  display: flex;
  align-items: stretch;
  gap: 13px;
  text-align: left;
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid var(--ph-border);
  background: var(--ph-surface-alt);
  color: var(--ph-ink);
  transition: all 0.14s ease;
}

.phub-stage-row:hover {
  border-color: var(--ph-accent);
  transform: translateX(2px);
}

.phub-stage-row.is-active-stage {
  border-color: var(--ph-accent);
  background: var(--ph-accent-soft);
}

.phub-stage-rail {
  display: flex;
  flex-direction: column;
  align-items: center;
  flex: none;
  width: 34px;
}

.phub-stage-dot {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 750;
  background: var(--ph-surface);
  border: 1.5px solid var(--ph-border-strong);
  color: var(--ph-muted);
}

.phub-stage-row.is-latest .phub-stage-dot,
.phub-stage-row.is-active-stage .phub-stage-dot {
  background: var(--ph-accent);
  border-color: var(--ph-accent);
  color: #ffffff;
}

.phub.is-dark .phub-stage-row.is-latest .phub-stage-dot,
.phub.is-dark .phub-stage-row.is-active-stage .phub-stage-dot {
  color: #06101c;
}

.phub-stage-line {
  width: 2px;
  flex: 1;
  min-height: 12px;
  margin-top: 4px;
  background: var(--ph-border-strong);
}

.phub-stage-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.phub-stage-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.phub-stage-title {
  font-size: 14.5px;
  font-weight: 700;
}

.phub-stage-tags {
  display: flex;
  align-items: center;
  gap: 8px;
}

.phub-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
}

.phub-status-pill i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.phub-status-pill.is-frozen { background: var(--ph-go-soft); color: var(--ph-go); }
.phub-status-pill.is-frozen i { background: var(--ph-go); }
.phub-status-pill.is-draft { background: var(--ph-warn-soft); color: var(--ph-warn); }
.phub-status-pill.is-draft i { background: var(--ph-warn); }

.phub-stage-evo {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--ph-muted);
}

.phub-evo-badge {
  font-size: 11.5px;
  font-weight: 700;
  padding: 1px 8px;
  border-radius: 6px;
  background: var(--ph-ex-soft);
  color: var(--ph-ex);
}

.phub-stage-metrics {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--ph-subtle);
}

.phub-stage-metrics b { font-family: var(--mono); color: var(--ph-ink); }
.phub-stage-metrics .is-go b { color: var(--ph-go); }
.phub-stage-metrics .is-bad b { color: var(--ph-bad); }
.phub-stage-metrics .is-ex b { color: var(--ph-ex); }

.phub-stage-go {
  margin-left: auto;
  font-weight: 700;
  color: var(--ph-accent);
}

.phub-proj-foot {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 10px;
  border-top: 1px solid var(--ph-border);
}

.phub-mono {
  font-family: var(--mono);
  font-size: 12px;
  color: var(--ph-subtle);
}

.phub-empty {
  text-align: center;
  padding: 48px 20px;
  border: 1px dashed var(--ph-border-strong);
  border-radius: 14px;
  color: var(--ph-muted);
}

@media (max-width: 820px) {
  .phub { padding: 18px 14px 36px; }
  .phub-form-row { grid-template-columns: 1fr; }
  .phub-proj-kpis { grid-template-columns: repeat(3, 1fr); width: 100%; }
}

.phub-proj-header.is-toggleable {
  cursor: pointer;
}

.phub-timeline-toggle {
  width: 100%;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border-radius: 10px;
  border: 1px solid var(--ph-border);
  background: var(--ph-surface-alt);
  color: var(--ph-muted);
  font-size: 12.5px;
  font-weight: 650;
  transition: border-color 0.14s ease, color 0.14s ease, background 0.14s ease;
}

.phub-timeline-toggle:hover,
.phub-timeline-toggle.is-open {
  border-color: var(--ph-accent);
  color: var(--ph-accent);
  background: var(--ph-accent-soft);
}

.phub-tl-left {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.phub-tl-caret {
  font-size: 12px;
  width: 14px;
  text-align: center;
}

.phub-tl-mini-pills {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.phub-mini-s {
  font-family: var(--mono);
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--ph-surface);
  border: 1px solid var(--ph-border-strong);
  color: var(--ph-muted);
}

.phub-mini-s.is-active {
  background: var(--ph-accent);
  border-color: var(--ph-accent);
  color: #ffffff;
}

.phub.is-dark .phub-mini-s.is-active {
  color: #06101c;
}
</style>
