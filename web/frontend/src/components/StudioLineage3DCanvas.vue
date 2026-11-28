<template>
  <section class="l3d-instrument" aria-label="3D 多层递进推演舱">
    <!-- Top Control Strip -->
    <div class="l3d-bar">
      <div class="l3d-title-wrap">
        <span class="l3d-tag">CHAMBER 3D // 多层递进推演舱</span>
        <span class="l3d-sub">拖拽 360° 旋转 · 滚轮缩放 · 点击单线或晶体聚焦历史推论 · 方向键切换节点</span>
      </div>

      <div class="l3d-controls">
        <div class="l3d-seg" role="group" aria-label="图谱范围">
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': scope === 'all' }" @click="$emit('change-scope', 'all')">
            跨课题全景
          </button>
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': scope === 'quest' }" @click="$emit('change-scope', 'quest')">
            仅当前课题
          </button>
        </div>

        <div class="l3d-seg" role="group" aria-label="布局模式">
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': layoutMode === 'topology' }" @click="setLayoutMode('topology')">
            血缘拓扑
          </button>
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': layoutMode === 'quadrant' }" @click="setLayoutMode('quadrant')">
            四象限截面 (B)
          </button>
        </div>

        <div class="l3d-seg" role="group" aria-label="视图模式">
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': viewMode === '3d' }" @click="viewMode = '3d'">
            3D 舱
          </button>
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': viewMode === 'list' }" @click="viewMode = 'list'">
            无障碍列表
          </button>
        </div>

        <div v-if="viewMode === '3d'" class="l3d-seg" role="group" aria-label="工程视角预设">
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': cameraPreset === 'iso' }" @click="setPreset('iso')">3D 透视</button>
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': cameraPreset === 'front' }" @click="setPreset('front')">正视 X-Y</button>
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': cameraPreset === 'top' }" @click="setPreset('top')">俯视 X-Z</button>
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': cameraPreset === 'side' }" @click="setPreset('side')">侧视 Y-Z</button>
        </div>

        <button
          v-if="advancementCount > 0"
          type="button"
          class="l3d-beacon-btn"
          :class="{ 'is-active': onlyAdvancement }"
          title="高亮并仅聚焦值得继续推进的现役主力(T1)与跨池重点攻关(T2/T3)方案"
          @click="toggleOnlyAdvancement"
        >
          ✦ 值得推进 ({{ advancementCount }})
        </button>

        <button v-if="focusedNodeId || quadrantFilter || stageFilter !== null || onlyAdvancement" type="button" class="l3d-clear-btn" @click="clearAllFilters">
          ✕ 清除聚焦/筛选
        </button>
      </div>
    </div>

    <!-- Plan B Four-Quadrant Telemetry, Stage Slicer & Split-Action Strip -->
    <div v-if="layoutMode === 'quadrant' && graph?.quadrant_stats" class="l3d-quad-bar">
      <div class="l3d-quad-row">
        <span class="l3d-quad-kicker">方案 B：Z=目标增量 × Y=安全/稳健裕度</span>
        <div class="l3d-seg" role="group" aria-label="L层截面切片">
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': stageFilter === null }" @click="selectStageSlice(null)">
            全部 L1-L4
          </button>
          <button
            v-for="stNum in [1, 2, 3, 4]"
            :key="`slice-${stNum}`"
            type="button"
            class="l3d-seg-btn"
            :class="{ 'is-active': stageFilter === stNum }"
            @click="selectStageSlice(stNum)"
          >
            L{{ stNum }} ({{ graph.quadrant_stats.by_stage?.[String(stNum)]?.total || 0 }})
          </button>
        </div>

        <div class="l3d-quad-chips">
          <button
            v-for="qd in quadrantDefs"
            :key="qd.id"
            type="button"
            class="l3d-qchip"
            :class="[`is-${qd.id.toLowerCase()}`, { 'is-active': quadrantFilter === qd.id }]"
            :title="`${qd.desc}｜建议动作：${qd.action}`"
            @click="toggleQuadrantFilter(qd.id)"
          >
            <i class="l3d-dot" :style="{ background: qd.color }"></i>
            <span>{{ qd.id }} {{ qd.short }}</span>
            <b>{{ activeQuadrantCounts[qd.id] || 0 }}</b>
          </button>
        </div>
      </div>

      <div class="l3d-quad-meta-row">
        <span v-if="activeQuadrantDef" class="l3d-quad-action">
          <strong>{{ activeQuadrantDef.label }} 拆分建议：</strong>{{ activeQuadrantDef.action }}
        </span>
        <span v-else class="l3d-quad-hint">
          点击任一象限可隔离粒子并查看拆分动作；点击单层 L1–L4 自动切至正交 Y-Z 四象限散点截面。
        </span>

        <div v-if="topTransitions.length" class="l3d-quad-trans">
          <span v-for="tr in topTransitions" :key="tr.key" class="l3d-tchip" :class="{ 'is-rescue': tr.key === 'Q4->Q1' || tr.key === 'Q3->Q1' }">
            {{ tr.key }} ×{{ tr.count }}
          </span>
        </div>

        <div v-if="(graph.quadrant_stats.by_family || []).length" class="l3d-quad-fam">
          <span
            v-for="fam in graph.quadrant_stats.by_family.slice(0, 5)"
            :key="fam.family"
            class="l3d-fchip"
            :title="`${fam.label}：Q1=${fam.Q1} · Q2=${fam.Q2} · Q4=${fam.Q4} · Q3=${fam.Q3}`"
          >
            <i class="l3d-dot" :style="{ background: fam.color }"></i>
            {{ fam.label.split(' ')[0] }} Q1:{{ fam.Q1 }}/Q4:{{ fam.Q4 }}
          </span>
        </div>
      </div>
    </div>

    <!-- Main Split Stage: 3D Interactive Canvas (or Accessible List) + 2D Reasoning Path Timeline -->
    <div class="l3d-body" :class="{ 'has-drawer': !!focusedNode }">
      <!-- Accessible List Alternative View (P2-6) -->
      <div v-if="viewMode === 'list'" class="l3d-list-wrap" role="region" aria-label="血缘演化分层列表">
        <div v-for="st in stages" :key="st.stage" class="l3d-list-stage">
          <h4 class="l3d-list-stage-head">{{ st.label }}（{{ st.count }}）</h4>
          <div class="l3d-list-items">
            <button
              v-for="n in filteredListNodes(st.stage)"
              :key="n.id"
              type="button"
              class="l3d-list-item"
              :class="{ 'is-selected': focusedNodeId === n.id }"
              @click="focusNode(n.id)"
            >
              <span class="l3d-dot" :style="{ background: nodeFill(n) }"></span>
              <strong>{{ n.name }}</strong>
              <span v-if="n.advancement_tier" class="l3d-adv-badge" :class="`is-${n.advancement_tier}`">
                {{ n.advancement_tier === 'active_go' ? '✦ 主力' : '✦ 攻关' }}
              </span>
              <span v-if="n.quadrant" class="l3d-qbadge" :class="`is-${n.quadrant.toLowerCase()}`">{{ n.quadrant }}</span>
              <span class="l3d-verdict-tag" :class="verdictClass(n)">{{ verdictText(n) }}</span>
              <span v-if="n.robustness && n.kind === 'candidate'" class="l3d-rob-tag" :class="`is-${String(n.robustness).toLowerCase()}`">
                {{ n.robustness }}
              </span>
              <span v-if="n.lineage_source === 'reconstructed'" class="l3d-src-tag">回填血缘</span>
              <span class="l3d-list-sub">{{ n.model_label }}</span>
            </button>
          </div>
        </div>
      </div>

      <!-- 3D Interactive Canvas View -->
      <div v-else class="l3d-canvas-wrap">
        <canvas
          ref="canvasRef"
          tabindex="0"
          role="img"
          aria-label="3D 多层递进血缘图谱，使用方向键切换节点，回车查看详情，Escape 清除聚焦"
          class="l3d-canvas"
          :class="{ 'is-dragging': dragging, 'is-hovering': !!hoveredId }"
          @pointerdown="onPointerDown"
          @pointermove="onPointerMove"
          @pointerup="onPointerUp"
          @pointerleave="onPointerLeave"
          @wheel.prevent="onWheel"
          @keydown="onCanvasKeydown"
        />

        <!-- Floating Stats HUD (Top-Left) -->
        <div v-if="graph?.counts" class="l3d-hud-tl">
          <span class="l3d-chip">{{ graph.counts.quests }} 课题</span>
          <span class="l3d-chip">{{ graph.counts.nodes }} 节点</span>
          <span class="l3d-chip">{{ graph.counts.edges }} 推论边</span>
          <span v-if="graph.counts.go" class="l3d-chip l3d-chip--go">{{ graph.counts.go }} GO</span>
          <span v-if="graph.counts.robust" class="l3d-chip l3d-chip--rob">{{ graph.counts.robust }} ROBUST</span>
          <span v-if="graph.counts.shadows" class="l3d-chip l3d-chip--shd">{{ graph.counts.shadows }} 影子</span>
        </div>

        <!-- Hover Micro-Tooltip -->
        <div
          v-if="hoveredTooltip && !dragging"
          class="l3d-tooltip"
          :style="{ left: `${hoveredTooltip.x}px`, top: `${hoveredTooltip.y}px` }"
        >
          <div class="l3d-tt-head">
            <span class="l3d-dot" :style="{ background: hoveredTooltip.color }"></span>
            <strong>{{ hoveredTooltip.title }}</strong>
          </div>
          <div class="l3d-tt-sub">{{ hoveredTooltip.subtitle }}</div>
          <div v-if="hoveredTooltip.extra" class="l3d-tt-extra">{{ hoveredTooltip.extra }}</div>
        </div>

        <!-- Bottom Axis & Edge Legend -->
        <div class="l3d-hud-bl">
          <span class="l3d-leg"><i style="background:#3e6e0a"></i>GO / ROBUST</span>
          <span class="l3d-leg"><i style="background:#b87409"></i>复估 / 样本内组合</span>
          <span class="l3d-leg"><i style="background:#6d7d90"></i>无增量 / 证伪</span>
          <span class="l3d-leg"><i style="background:#0e7490"></i>前向影子</span>
          <span class="l3d-leg"><i style="background:#7c3aed"></i>证伪转向 / 盲测组合</span>
          <span class="l3d-leg"><i class="l3d-leg-beacon"></i>呼吸光环=值得继续推进</span>
          <span class="l3d-leg-axis">
            {{ layoutMode === 'quadrant' ? '方案B · X:阶层 Z:目标增量 Y:安全裕度 · 十字虚线=(0,0)红线' : '实线=实录 · 短虚线=回填血缘 · X:阶层 Y:证据 Z:分支' }}
          </span>
        </div>
      </div>

      <!-- Right 2D Historical Reasoning Path Panel -->
      <aside v-if="focusedNode" class="l3d-drawer" aria-label="单线历史推论路径">
        <div class="l3d-drawer-head">
          <div>
            <span class="l3d-drawer-kicker">历史推论路径 · {{ pathNodes.length }} 个演化节点</span>
            <h4 class="l3d-drawer-title">{{ focusedNode.name }}</h4>
          </div>
          <button type="button" class="l3d-x" title="收起路径面板" @click="clearFocus">×</button>
        </div>

        <p v-if="focusedEdge" class="l3d-edge-note">
          <strong>当前选中推论边：</strong>
          {{ nodeById[focusedEdge.source]?.name || focusedEdge.source }} → {{ nodeById[focusedEdge.target]?.name || focusedEdge.target }}
          <span v-if="focusedEdge.label" class="l3d-edge-pill">{{ focusedEdge.label }}</span>
          <span v-if="focusedEdge.lineage_source === 'reconstructed'" class="l3d-src-tag">事后回填</span>
        </p>

        <div class="l3d-timeline">
          <div
            v-for="(step, idx) in pathNodes"
            :key="step.id"
            class="l3d-step"
            :class="{
              'is-current': step.id === focusedNode.id,
              'is-ancestor': ancestorSet.has(step.id) && step.id !== focusedNode.id,
              'is-descendant': descendantSet.has(step.id) && step.id !== focusedNode.id,
            }"
            @click="focusNode(step.id)"
          >
            <div class="l3d-step-top">
              <span class="l3d-stage-tag">{{ stageShort(step.stage) }}</span>
              <span v-if="step.advancement_tier" class="l3d-adv-badge" :class="`is-${step.advancement_tier}`">
                {{ step.advancement_tier === 'active_go' ? '✦ T1 主力' : '✦ 值得攻关' }}
              </span>
              <span v-if="step.quadrant" class="l3d-qbadge" :class="`is-${step.quadrant.toLowerCase()}`">{{ step.quadrant }}</span>
              <span class="l3d-verdict-tag" :class="verdictClass(step)">{{ verdictText(step) }}</span>
              <span v-if="step.robustness && step.kind === 'candidate'" class="l3d-rob-tag" :class="`is-${String(step.robustness).toLowerCase()}`">
                {{ step.robustness }}
              </span>
              <span v-if="step.lineage_source === 'reconstructed'" class="l3d-src-tag">回填</span>
              <span class="l3d-role-dir">
                {{ step.id === focusedNode.id ? '● 焦点' : ancestorSet.has(step.id) ? `↑ 溯源 #${idx + 1}` : '↓ 衍生' }}
              </span>
            </div>

            <div class="l3d-step-name">
              <i class="l3d-dot" :style="{ background: step.color }"></i>
              <span>{{ step.name }}</span>
            </div>
            <div class="l3d-step-meta">{{ step.model_snapshot || step.model_label }} · {{ step.quest_title }}</div>

            <p v-if="step.advancement_reason" class="l3d-step-adv">✦ 推进依据：{{ step.advancement_reason }}</p>
            <p v-if="step.q_detail" class="l3d-step-meta">方案 B 象限坐标：{{ step.q_detail }}</p>

            <p v-if="step.branch_reason || step.hypothesis" class="l3d-step-reason">
              {{ step.branch_reason || step.hypothesis }}
            </p>

            <div v-if="step.metrics?.summary || step.metrics?.full_6yr_net != null || step.metrics?.holdout_6yr_1_5x != null" class="l3d-step-metrics">
              <span v-if="step.metrics?.main_1_5x != null">主窗1.5x <b>{{ fmtSigned(step.metrics.main_1_5x) }}</b></span>
              <span v-if="step.metrics?.oos_1_5x != null">远期1.5x <b>{{ fmtSigned(step.metrics.oos_1_5x) }}</b></span>
              <span v-if="step.metrics?.holdout_6yr_1_5x != null">验证池6年 <b>{{ fmtSigned(step.metrics.holdout_6yr_1_5x) }}</b></span>
              <span v-if="step.metrics?.full_6yr_net != null">6年连续 <b>{{ fmtSigned(step.metrics.full_6yr_net) }}</b></span>
              <span v-if="step.metrics?.corr_co_invested != null">同持相关 <b>{{ step.metrics.corr_co_invested }}</b></span>
              <span v-if="step.metrics?.plateau_share != null">邻域 <b>{{ Math.round(step.metrics.plateau_share * 100) }}%</b></span>
              <span v-if="step.metrics?.jev_tag">JEV <b>{{ step.metrics.jev_tag }}</b></span>
            </div>

            <div v-if="step.kind === 'candidate'" class="l3d-step-actions">
              <button
                type="button"
                class="l3d-jump-btn"
                @click.stop="$emit('locate-candidate', { candidateId: step.id, questId: step.quest_id })"
              >
                定位到该候选详情 →
              </button>
            </div>
          </div>
        </div>
      </aside>
    </div>
  </section>
</template>

<script setup>
import { computed, inject, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  QUADRANT_META,
  computeLineageSpotlight,
  hitTestProjected,
  matchesQuadrantFilter,
  project3DPoint,
  sampleCubic3D,
  worldPosForNode,
} from '../studioLineage3d.js'

const props = defineProps({
  graph: { type: Object, default: null },
  scope: { type: String, default: 'all' },
  selectedCandidateId: { type: String, default: '' },
})

const emit = defineEmits(['change-scope', 'locate-candidate', 'select-node'])

const canvasRef = ref(null)
const reduceMotion = inject('workspaceReduceMotion', ref(false))
const viewMode = ref('3d')
const layoutMode = ref('topology')
const stageFilter = ref(null)
const quadrantFilter = ref('')
const onlyAdvancement = ref(false)

// Camera orbital angles & smooth interpolation target
const cameraPreset = ref('iso')
const cam = { yaw: -0.46, pitch: 0.30, zoom: 1.0 }
const targetCam = { yaw: -0.46, pitch: 0.30, zoom: 1.0 }
const dragging = ref(false)
let dragStart = null
let dragMoved = false

// Selection & hover state
const focusedNodeId = ref('')
const focusedEdgeId = ref('')
const hoveredId = ref('')
const hoveredTooltip = ref(null)

// Cached 2D screen projections & energy-saving RAF control (P2-3)
let projectedNodes = []
let projectedEdges = []
let rafId = null
let idleTimerId = null
let animTime = 0
let lastActivityAt = Date.now()
const IDLE_PAUSE_MS = 6000

const nodes = computed(() => props.graph?.nodes || [])
const edges = computed(() => props.graph?.edges || [])
const stages = computed(() => props.graph?.stages || [])

const quadrantDefs = computed(() => {
  const fromGraph = props.graph?.quadrant_meta?.quadrants
  if (Array.isArray(fromGraph) && fromGraph.length) return fromGraph
  return [QUADRANT_META.Q1, QUADRANT_META.Q2, QUADRANT_META.Q4, QUADRANT_META.Q3]
})

const activeQuadrantDef = computed(() =>
  quadrantFilter.value ? quadrantDefs.value.find((q) => q.id === quadrantFilter.value) || null : null,
)

const activeQuadrantCounts = computed(() => {
  const stats = props.graph?.quadrant_stats
  if (!stats) return { Q1: 0, Q2: 0, Q4: 0, Q3: 0, total: 0 }
  if (stageFilter.value !== null) {
    return stats.by_stage?.[String(stageFilter.value)] || { Q1: 0, Q2: 0, Q4: 0, Q3: 0, total: 0 }
  }
  return stats.overall || { Q1: 0, Q2: 0, Q4: 0, Q3: 0, total: 0 }
})

const topTransitions = computed(() => {
  const tr = props.graph?.quadrant_stats?.transitions || {}
  return Object.entries(tr)
    .map(([key, count]) => ({ key, count }))
    .sort((a, b) => b.count - a.count)
    .slice(0, 4)
})

const hasQuadrantFilter = computed(() => layoutMode.value === 'quadrant' && (stageFilter.value !== null || !!quadrantFilter.value))
const advancementCount = computed(() => nodes.value.filter((n) => !!n.advancement_tier).length)

const filteredListNodes = (stageNum) => {
  let list = nodesByStage.value[stageNum] || []
  if (onlyAdvancement.value) {
    list = list.filter((n) => !!n.advancement_tier)
  }
  if (!hasQuadrantFilter.value) return list
  return list.filter((n) => matchesQuadrantFilter(n, { stageFilter: stageFilter.value, quadrantFilter: quadrantFilter.value }))
}

const nodeById = computed(() => {
  const m = {}
  for (const n of nodes.value) m[n.id] = n
  return m
})

const nodesByStage = computed(() => {
  const m = {}
  for (const n of nodes.value) {
    ;(m[n.stage] ||= []).push(n)
  }
  return m
})

const focusedNode = computed(() => (focusedNodeId.value ? nodeById.value[focusedNodeId.value] || null : null))
const focusedEdge = computed(() => (focusedEdgeId.value ? edges.value.find((e) => e.id === focusedEdgeId.value) || null : null))

const lineageSets = computed(() => computeLineageSpotlight(focusedNodeId.value, nodeById.value, edges.value))
const ancestorSet = computed(() => lineageSets.value.anc)
const descendantSet = computed(() => lineageSets.value.desc)

const pathNodes = computed(() => {
  if (!focusedNode.value) return []
  return [...lineageSets.value.all]
    .map((id) => nodeById.value[id])
    .filter(Boolean)
    .sort((a, b) => (a.stage - b.stage) || String(a.created_at || '').localeCompare(String(b.created_at || '')) || (b.score - a.score))
})

const stageShort = (st) => stages.value.find((s) => s.stage === st)?.short || `L${st}`

const verdictText = (n) => {
  if (n.verdict === 'GO') return 'GO'
  if (n.verdict === 'RE_ESTIMATE') return '复估'
  if (n.verdict === 'NO_EFFECT') return '无增量'
  if (n.verdict === 'FAIL_CLOSED') return '红线淘汰'
  if (n.verdict === 'SHADOW') return '影子锁定'
  if (n.verdict === 'SYNERGY') return n.metrics?.sample_tag ? `组合·${n.metrics.sample_tag}` : '组合评估'
  if (n.verdict === 'ORIGIN') return '模型源'
  return n.verdict || '—'
}

const verdictClass = (n) => {
  if (n.verdict === 'GO') return 'is-go'
  if (n.verdict === 'SHADOW') return 'is-shadow'
  if (n.verdict === 'SYNERGY') return 'is-synergy'
  if (n.verdict === 'FAIL_CLOSED') return 'is-fail'
  if (n.verdict === 'NO_EFFECT') return 'is-no'
  return 'is-re'
}

const fmtSigned = (v) => {
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  return `${n >= 0 ? '+' : ''}${Math.round(n).toLocaleString('zh-CN')}`
}

const wakeRender = () => {
  lastActivityAt = Date.now()
  if (viewMode.value !== '3d' || globalThis.document?.visibilityState === 'hidden') return
  if (idleTimerId) {
    globalThis.clearTimeout(idleTimerId)
    idleTimerId = null
  }
  if (!rafId) {
    rafId = globalThis.requestAnimationFrame(renderFrame)
  }
}

const setPreset = (preset) => {
  cameraPreset.value = preset
  if (preset === 'iso') {
    targetCam.yaw = -0.46
    targetCam.pitch = 0.30
    targetCam.zoom = 1.0
  } else if (preset === 'front') {
    targetCam.yaw = 0.0
    targetCam.pitch = 0.0
    targetCam.zoom = 1.08
  } else if (preset === 'top') {
    targetCam.yaw = 0.0
    targetCam.pitch = 1.48
    targetCam.zoom = 1.04
  } else if (preset === 'side') {
    targetCam.yaw = 1.54
    targetCam.pitch = 0.06
    targetCam.zoom = 1.0
  }
  wakeRender()
}

const focusNode = (id, edgeId = '') => {
  focusedNodeId.value = id
  focusedEdgeId.value = edgeId
  emit('select-node', nodeById.value[id] || null)
  wakeRender()
}

const clearFocus = () => {
  focusedNodeId.value = ''
  focusedEdgeId.value = ''
  wakeRender()
}

const clearAllFilters = () => {
  focusedNodeId.value = ''
  focusedEdgeId.value = ''
  quadrantFilter.value = ''
  stageFilter.value = null
  onlyAdvancement.value = false
  wakeRender()
}

const toggleOnlyAdvancement = () => {
  onlyAdvancement.value = !onlyAdvancement.value
  wakeRender()
}

const setLayoutMode = (mode) => {
  layoutMode.value = mode
  if (mode === 'topology') {
    stageFilter.value = null
    quadrantFilter.value = ''
    setPreset('iso')
  }
  wakeRender()
}

const selectStageSlice = (stNum) => {
  stageFilter.value = stNum
  if (stNum !== null) {
    setPreset('side')
  } else {
    setPreset('iso')
  }
  wakeRender()
}

const toggleQuadrantFilter = (qid) => {
  quadrantFilter.value = quadrantFilter.value === qid ? '' : qid
  wakeRender()
}

const edgeStyleColor = (edge, srcNode, tgtNode) => {
  if (edge.kind === 'model_emit') return srcNode?.color || '#9aa395'
  if (edge.kind === 'falsify_pivot') return '#7c3aed'
  if (edge.kind === 'shadow_lock') return '#0e7490'
  if (edge.kind === 'synergy') return tgtNode?.color || '#6d28d9'
  if (edge.kind === 'cross_pool') return '#c2410c'
  if (tgtNode?.verdict === 'GO') return '#3e6e0a'
  if (tgtNode?.verdict === 'FAIL_CLOSED') return '#b83c32'
  return tgtNode?.color || srcNode?.color || '#4a607a'
}

const nodeFill = (n) => {
  if (n.verdict === 'GO') return '#4b860a'
  if (n.verdict === 'SHADOW') return '#0e7490'
  if (n.verdict === 'SYNERGY') return n.color || '#7c3aed'
  if (n.verdict === 'FAIL_CLOSED') return '#c23b32'
  if (n.verdict === 'NO_EFFECT') return '#7c8b9c'
  return n.color || '#325a8c'
}

const renderFrame = () => {
  rafId = null
  const canvas = canvasRef.value
  if (!canvas || viewMode.value !== '3d' || globalThis.document?.visibilityState === 'hidden') return
  const ctx = canvas.getContext('2d')
  if (!ctx) return

  const dyaw = targetCam.yaw - cam.yaw
  const dpitch = targetCam.pitch - cam.pitch
  const dzoom = targetCam.zoom - cam.zoom
  cam.yaw += dyaw * 0.16
  cam.pitch += dpitch * 0.16
  cam.zoom += dzoom * 0.16
  animTime += 0.012

  const dpr = globalThis.window?.devicePixelRatio || 1
  const w = canvas.clientWidth || 860
  const h = canvas.clientHeight || 470
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr)
    canvas.height = Math.round(h * dpr)
  }

  ctx.save()
  ctx.scale(dpr, dpr)

  // 1. Warm Scientific Optical Laboratory Backdrop
  const bg = ctx.createRadialGradient(w * 0.48, h * 0.44, 30, w * 0.5, h * 0.5, Math.max(w, h) * 0.72)
  bg.addColorStop(0, '#fafbf6')
  bg.addColorStop(1, '#ecefe4')
  ctx.fillStyle = bg
  ctx.fillRect(0, 0, w, h)

  ctx.strokeStyle = 'rgba(175, 182, 165, 0.25)'
  ctx.lineWidth = 1
  for (let gx = 0; gx < w; gx += 36) {
    ctx.beginPath()
    ctx.moveTo(gx, 0)
    ctx.lineTo(gx, h)
    ctx.stroke()
  }
  for (let gy = 0; gy < h; gy += 36) {
    ctx.beginPath()
    ctx.moveTo(0, gy)
    ctx.lineTo(w, gy)
    ctx.stroke()
  }

  // 2. Floor reference grid (Y = -1.32)
  ctx.strokeStyle = 'rgba(130, 142, 122, 0.18)'
  ctx.lineWidth = 1
  for (let s = 0; s <= 4; s++) {
    const x = (s - 2.0) * 1.38
    const a = project3DPoint({ x, y: -1.32, z: -1.85 }, cam, w, h)
    const b = project3DPoint({ x, y: -1.32, z: 1.85 }, cam, w, h)
    ctx.beginPath()
    ctx.moveTo(a.sx, a.sy)
    ctx.lineTo(b.sx, b.sy)
    ctx.stroke()
  }
  for (let gz = -1.8; gz <= 1.81; gz += 0.6) {
    const a = project3DPoint({ x: -2.9, y: -1.32, z: gz }, cam, w, h)
    const b = project3DPoint({ x: 2.9, y: -1.32, z: gz }, cam, w, h)
    ctx.beginPath()
    ctx.moveTo(a.sx, a.sy)
    ctx.lineTo(b.sx, b.sy)
    ctx.stroke()
  }

  // 3. 5 Translucent Glass Gate Planes (with Plan B Four-Quadrant Crosshairs in quadrant mode)
  const isQuadMode = layoutMode.value === 'quadrant'
  const planeItems = stages.value
    .filter((st) => !(isQuadMode && stageFilter.value !== null && st.stage !== stageFilter.value))
    .map((st) => {
      const x = (st.stage - 2.0) * 1.38
      const center = project3DPoint({ x, y: 0, z: 0 }, cam, w, h)
      return { st, x, depth: center.depth }
    })
  planeItems.sort((a, b) => b.depth - a.depth)

  for (const pl of planeItems) {
    const x = pl.x
    const c1 = project3DPoint({ x, y: 1.28, z: -1.82 }, cam, w, h)
    const c2 = project3DPoint({ x, y: 1.28, z: 1.82 }, cam, w, h)
    const c3 = project3DPoint({ x, y: -1.24, z: 1.82 }, cam, w, h)
    const c4 = project3DPoint({ x, y: -1.24, z: -1.82 }, cam, w, h)

    ctx.beginPath()
    ctx.moveTo(c1.sx, c1.sy)
    ctx.lineTo(c2.sx, c2.sy)
    ctx.lineTo(c3.sx, c3.sy)
    ctx.lineTo(c4.sx, c4.sy)
    ctx.closePath()

    const isShadowLayer = pl.st.stage === 4
    const isGenLayer = pl.st.stage === 3
    ctx.fillStyle = isShadowLayer ? 'rgba(14, 116, 144, 0.055)' : isGenLayer ? 'rgba(124, 58, 237, 0.045)' : 'rgba(115, 132, 102, 0.042)'
    ctx.fill()
    ctx.strokeStyle = isShadowLayer ? 'rgba(14, 116, 144, 0.34)' : isGenLayer ? 'rgba(124, 58, 237, 0.28)' : 'rgba(130, 140, 122, 0.28)'
    ctx.lineWidth = 1.15
    ctx.stroke()

    // Draw Plan B 4-quadrant tinted cells + origin (0,0) crosshairs on L1..L4 planes
    if (isQuadMode && pl.st.stage >= 1) {
      const quadPolys = [
        { id: 'Q1', z0: 0, z1: 1.82, y0: 0, y1: 1.28, lx: 1.38, ly: 1.06 },
        { id: 'Q2', z0: -1.82, z1: 0, y0: 0, y1: 1.28, lx: -1.38, ly: 1.06 },
        { id: 'Q4', z0: 0, z1: 1.82, y0: -1.24, y1: 0, lx: 1.38, ly: -1.04 },
        { id: 'Q3', z0: -1.82, z1: 0, y0: -1.24, y1: 0, lx: -1.38, ly: -1.04 },
      ]
      for (const qp of quadPolys) {
        const meta = QUADRANT_META[qp.id]
        const pA = project3DPoint({ x, y: qp.y1, z: qp.z0 }, cam, w, h)
        const pB = project3DPoint({ x, y: qp.y1, z: qp.z1 }, cam, w, h)
        const pC = project3DPoint({ x, y: qp.y0, z: qp.z1 }, cam, w, h)
        const pD = project3DPoint({ x, y: qp.y0, z: qp.z0 }, cam, w, h)
        ctx.save()
        ctx.beginPath()
        ctx.moveTo(pA.sx, pA.sy)
        ctx.lineTo(pB.sx, pB.sy)
        ctx.lineTo(pC.sx, pC.sy)
        ctx.lineTo(pD.sx, pD.sy)
        ctx.closePath()
        const isSelQ = quadrantFilter.value === qp.id
        ctx.fillStyle = meta.tint
        ctx.globalAlpha = isSelQ ? 2.1 : quadrantFilter.value ? 0.35 : 1.0
        ctx.fill()
        ctx.restore()

        if (stageFilter.value === pl.st.stage || pl.st.stage === 2 || pl.st.stage === 3) {
          const lp = project3DPoint({ x, y: qp.ly, z: qp.lx }, cam, w, h)
          ctx.save()
          ctx.font = '700 9.5px "Segoe UI", system-ui, sans-serif'
          ctx.fillStyle = meta.color
          ctx.globalAlpha = quadrantFilter.value && !isSelQ ? 0.3 : 0.78
          ctx.textAlign = 'center'
          ctx.textBaseline = 'middle'
          ctx.fillText(qp.id, lp.sx, lp.sy)
          ctx.restore()
        }
      }
      // Dashed origin crosshairs (Z = 0 vertical & Y = 0 horizontal)
      const hA = project3DPoint({ x, y: 0, z: -1.82 }, cam, w, h)
      const hB = project3DPoint({ x, y: 0, z: 1.82 }, cam, w, h)
      const vA = project3DPoint({ x, y: -1.24, z: 0 }, cam, w, h)
      const vB = project3DPoint({ x, y: 1.28, z: 0 }, cam, w, h)
      ctx.save()
      ctx.strokeStyle = 'rgba(55, 68, 52, 0.42)'
      ctx.lineWidth = 1.05
      ctx.setLineDash([4, 4])
      ctx.beginPath()
      ctx.moveTo(hA.sx, hA.sy)
      ctx.lineTo(hB.sx, hB.sy)
      ctx.moveTo(vA.sx, vA.sy)
      ctx.lineTo(vB.sx, vB.sy)
      ctx.stroke()
      ctx.restore()
    }

    const topMid = project3DPoint({ x, y: 1.40, z: 0 }, cam, w, h)
    const label = `${pl.st.short} (${pl.st.count})`
    ctx.font = '700 10.5px "Segoe UI", system-ui, sans-serif'
    const tw = ctx.measureText(label).width
    ctx.fillStyle = 'rgba(255, 255, 255, 0.88)'
    ctx.strokeStyle = isShadowLayer ? 'rgba(14,116,144,0.45)' : 'rgba(146,154,138,0.45)'
    ctx.lineWidth = 1
    ctx.beginPath()
    ctx.roundRect(topMid.sx - tw / 2 - 7, topMid.sy - 10, tw + 14, 18, 9)
    ctx.fill()
    ctx.stroke()
    ctx.fillStyle = isShadowLayer ? '#0e5d74' : isGenLayer ? '#5b21b6' : '#2d3528'
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.fillText(label, topMid.sx, topMid.sy - 1)
  }

  // 4. 3D Bézier Lineage Ribbons (distinguishes recorded vs reconstructed edges per P2-1!)
  const hasFocus = !!focusedNode.value
  const activeNodes = lineageSets.value.all
  const activeEdges = lineageSets.value.activeEdges

  const edgeRenderList = []
  projectedEdges = []

  const curLayout = layoutMode.value
  const qFilterActive = hasQuadrantFilter.value
  const filterOpts = { stageFilter: stageFilter.value, quadrantFilter: quadrantFilter.value }

  for (const e of edges.value) {
    const sn = nodeById.value[e.source]
    const tn = nodeById.value[e.target]
    if (!sn || !tn) continue
    if (isQuadMode && stageFilter.value !== null && sn.stage !== stageFilter.value && tn.stage !== stageFilter.value) {
      continue
    }
    const p0 = worldPosForNode(sn, curLayout)
    const p3 = worldPosForNode(tn, curLayout)
    const dx = Math.max(0.35, Math.abs(p3.x - p0.x) * 0.45)
    const sameStageLift = sn.stage === tn.stage ? 0.32 : 0.0
    const p1 = { x: p0.x + dx, y: p0.y + sameStageLift, z: p0.z }
    const p2 = { x: p3.x - dx, y: p3.y + sameStageLift, z: p3.z }
    const worldPts = sampleCubic3D(p0, p1, p2, p3, 18)
    const screenPts = worldPts.map((pt) => project3DPoint(pt, cam, w, h))
    const avgDepth = screenPts.reduce((acc, q) => acc + q.depth, 0) / screenPts.length
    const isModelEmit = e.kind === 'model_emit'
    const passesQ = !qFilterActive || matchesQuadrantFilter(sn, filterOpts) || matchesQuadrantFilter(tn, filterOpts)
    const passesAdv = !onlyAdvancement.value || !!sn.advancement_tier || !!tn.advancement_tier
    const isActive = (!hasFocus ? !isModelEmit : activeEdges.has(e.id)) && passesQ && passesAdv
    const isExactEdge = focusedEdgeId.value === e.id || hoveredId.value === e.id
    edgeRenderList.push({ e, sn, tn, screenPts, avgDepth, isActive, isExactEdge, isModelEmit })
    if (!isModelEmit) {
      projectedEdges.push({ e, sn, tn, screenPts })
    }
  }

  edgeRenderList.sort((a, b) => (Number(a.isActive) - Number(b.isActive)) || (b.avgDepth - a.avgDepth))

  for (const item of edgeRenderList) {
    const { e, sn, tn, screenPts, isActive, isExactEdge, isModelEmit } = item
    const color = edgeStyleColor(e, sn, tn)
    const alpha = isModelEmit
      ? (hasFocus ? 0.05 : 0.22)
      : isExactEdge ? 0.98 : isActive ? (hasFocus ? 0.90 : 0.56) : 0.10
    const width = isModelEmit
      ? 0.9
      : isExactEdge ? 3.4 : isActive ? (hasFocus ? 2.4 : (tn.verdict === 'GO' || e.kind === 'shadow_lock' || e.kind === 'synergy' ? 2.1 : 1.35)) : 0.85

    ctx.save()
    ctx.beginPath()
    ctx.moveTo(screenPts[0].sx, screenPts[0].sy)
    for (let i = 1; i < screenPts.length; i++) {
      ctx.lineTo(screenPts[i].sx, screenPts[i].sy)
    }
    ctx.strokeStyle = color
    ctx.globalAlpha = alpha
    ctx.lineWidth = width
    if (isModelEmit) {
      ctx.setLineDash([2, 4])
    } else if (e.kind === 'falsify_pivot' || e.kind === 'cross_pool') {
      ctx.setLineDash([6, 4])
    } else if (e.kind === 'shadow_lock' || e.kind === 'synergy') {
      ctx.setLineDash([9, 3])
    } else if (e.lineage_source === 'reconstructed') {
      ctx.setLineDash([3, 3])
    }
    ctx.stroke()

    if (!isModelEmit && isActive && (hasFocus || tn.verdict === 'GO' || e.kind === 'shadow_lock' || e.kind === 'synergy')) {
      const speed = hasFocus ? 0.55 : 0.25
      const phase = (animTime * speed + item.avgDepth * 0.17) % 1
      const idx = Math.min(screenPts.length - 1, Math.floor(phase * (screenPts.length - 1)))
      const sp = screenPts[idx]
      ctx.setLineDash([])
      ctx.globalAlpha = hasFocus ? 0.95 : 0.65
      ctx.fillStyle = color
      ctx.beginPath()
      ctx.arc(sp.sx, sp.sy, hasFocus ? 3.2 : 2.3, 0, Math.PI * 2)
      ctx.fill()
    }
    ctx.restore()
  }

  // 5. 3D Crystal Nodes (with Dynamic Breathing Beacon Halos for advancement_tier nodes)
  const nodeRenderList = []
  for (const n of nodes.value) {
    if (isQuadMode && stageFilter.value !== null && n.stage !== stageFilter.value) continue
    const pr = project3DPoint(worldPosForNode(n, curLayout), cam, w, h)
    const passesQ = !qFilterActive || matchesQuadrantFilter(n, filterOpts)
    const passesAdv = !onlyAdvancement.value || !!n.advancement_tier
    const isActive = (!hasFocus || activeNodes.has(n.id)) && passesQ && passesAdv
    const isFocused = focusedNodeId.value === n.id
    const isHovered = hoveredId.value === n.id
    const baseR = n.verdict === 'GO' || n.kind === 'shadow' || n.kind === 'synergy'
      ? 8.5
      : n.advancement_tier === 'priority_refine'
        ? 7.4
        : n.robustness === 'ROBUST'
          ? 7.0
          : n.kind === 'origin'
            ? 7.0
            : 5.2
    const r = Math.max(3.6, baseR * Math.min(1.35, Math.max(0.7, pr.scale / 85)))
    nodeRenderList.push({ n, pr, r, isActive, isFocused, isHovered })
  }
  nodeRenderList.sort((a, b) => (Number(a.isActive) - Number(b.isActive)) || (b.pr.depth - a.pr.depth))
  projectedNodes = nodeRenderList

  const breathWave = reduceMotion.value ? 0.55 : (0.5 + 0.5 * Math.sin(animTime * 2.6))
  for (const item of nodeRenderList) {
    const { n, pr, r, isActive, isFocused, isHovered } = item
    const fill = nodeFill(n)
    ctx.save()
    ctx.globalAlpha = isFocused || isHovered ? 1.0 : isActive ? 0.95 : 0.14

    // Dynamic Breathing Halo for data-driven advancement_tier nodes (T1 active_go & T2/T3 priority_refine)
    if (n.advancement_tier && isActive) {
      const isMainGo = n.advancement_tier === 'active_go'
      const haloColor = isMainGo ? '#2e9e2b' : '#1d6ce0'
      const outerColor = isMainGo ? '#d4a11a' : '#d97706'
      const haloR = r + 5.5 + breathWave * 8.5
      const grad = ctx.createRadialGradient(pr.sx, pr.sy, r * 0.6, pr.sx, pr.sy, haloR + 4)
      grad.addColorStop(0, isMainGo ? 'rgba(64, 174, 48, 0.34)' : 'rgba(29, 108, 224, 0.28)')
      grad.addColorStop(0.6, isMainGo ? 'rgba(212, 161, 26, 0.16)' : 'rgba(217, 119, 6, 0.14)')
      grad.addColorStop(1, 'rgba(255, 255, 255, 0)')
      ctx.save()
      ctx.fillStyle = grad
      ctx.beginPath()
      ctx.arc(pr.sx, pr.sy, haloR + 4, 0, Math.PI * 2)
      ctx.fill()
      // Concentric breathing pulse ring
      ctx.beginPath()
      ctx.arc(pr.sx, pr.sy, r + 3.5 + breathWave * 6.5, 0, Math.PI * 2)
      ctx.strokeStyle = outerColor
      ctx.lineWidth = isMainGo ? 1.8 : 1.45
      ctx.globalAlpha = 0.22 + (1.0 - breathWave) * 0.55
      ctx.stroke()
      // Crisp inner beacon ring
      ctx.beginPath()
      ctx.arc(pr.sx, pr.sy, r + 3.0, 0, Math.PI * 2)
      ctx.strokeStyle = haloColor
      ctx.lineWidth = 1.4
      ctx.globalAlpha = 0.72
      ctx.stroke()
      ctx.restore()
    } else if (isFocused || isHovered || n.verdict === 'GO' || n.robustness === 'ROBUST' || n.kind === 'shadow' || n.kind === 'synergy') {
      ctx.beginPath()
      ctx.arc(pr.sx, pr.sy, r + (isFocused ? 6 : 3.5), 0, Math.PI * 2)
      ctx.strokeStyle = isFocused ? '#111827' : fill
      ctx.lineWidth = isFocused ? 2.0 : 1.35
      ctx.globalAlpha = isFocused ? 0.85 : isActive ? 0.45 : 0.08
      ctx.stroke()
      ctx.globalAlpha = isFocused || isHovered ? 1.0 : isActive ? 0.95 : 0.14
    }

    ctx.fillStyle = fill
    ctx.strokeStyle = '#ffffff'
    ctx.lineWidth = 1.6
    if (n.verdict === 'GO' || n.kind === 'shadow' || n.kind === 'synergy') {
      ctx.beginPath()
      ctx.moveTo(pr.sx, pr.sy - r * 1.15)
      ctx.lineTo(pr.sx + r * 1.05, pr.sy)
      ctx.lineTo(pr.sx, pr.sy + r * 1.15)
      ctx.lineTo(pr.sx - r * 1.05, pr.sy)
      ctx.closePath()
      ctx.fill()
      ctx.stroke()
    } else {
      ctx.beginPath()
      ctx.arc(pr.sx, pr.sy, r, 0, Math.PI * 2)
      ctx.fill()
      ctx.stroke()
    }

    const showLabel = isFocused || isHovered || (hasFocus && isActive) || (onlyAdvancement.value && !!n.advancement_tier) || (!hasFocus && (n.verdict === 'GO' || n.advancement_tier === 'priority_refine' || n.kind === 'shadow' || n.kind === 'synergy' || n.kind === 'origin'))
    if (showLabel) {
      const shortName = n.name.length > 16 ? `${n.name.slice(0, 15)}…` : n.name
      ctx.font = `${isFocused ? '700' : '600'} ${isFocused ? 11.5 : 10}px "Segoe UI", system-ui, sans-serif`
      const tw = ctx.measureText(shortName).width
      const lx = pr.sx + r + 6
      const ly = pr.sy
      ctx.fillStyle = isFocused ? 'rgba(22, 28, 20, 0.92)' : 'rgba(255, 255, 255, 0.86)'
      ctx.beginPath()
      ctx.roundRect(lx - 4, ly - 8, tw + 8, 16, 4)
      ctx.fill()
      ctx.fillStyle = isFocused ? '#ffffff' : '#1f261c'
      ctx.textAlign = 'left'
      ctx.textBaseline = 'middle'
      ctx.fillText(shortName, lx, ly)
    }

    ctx.restore()
  }

  ctx.restore()

  // Energy-saving idle stop: keep animating while camera settles, recent interaction, or visible breathing beacons (pauses 100% when tab hidden or reduced-motion!)
  const settling = Math.abs(dyaw) > 0.001 || Math.abs(dpitch) > 0.001 || Math.abs(dzoom) > 0.001
  const activeRecently = dragging.value || (Date.now() - lastActivityAt < IDLE_PAUSE_MS)
  const hasVisibleBeacons = !reduceMotion.value && advancementCount.value > 0
  if (settling || activeRecently) {
    rafId = globalThis.requestAnimationFrame(renderFrame)
  } else if (hasVisibleBeacons && !idleTimerId) {
    // Low-power ~20fps breathing tick while idle so beacons pulse smoothly without burning CPU
    idleTimerId = globalThis.setTimeout(() => {
      idleTimerId = null
      if (viewMode.value === '3d' && globalThis.document?.visibilityState !== 'hidden' && !rafId) {
        rafId = globalThis.requestAnimationFrame(renderFrame)
      }
    }, 48)
  }
}

const getLocalPointer = (evt) => {
  const rect = canvasRef.value?.getBoundingClientRect()
  if (!rect) return { x: 0, y: 0 }
  return { x: evt.clientX - rect.left, y: evt.clientY - rect.top }
}

const onPointerDown = (evt) => {
  dragging.value = true
  dragMoved = false
  dragStart = { x: evt.clientX, y: evt.clientY, yaw: targetCam.yaw, pitch: targetCam.pitch }
  evt.currentTarget?.setPointerCapture?.(evt.pointerId)
  wakeRender()
}

const onPointerMove = (evt) => {
  if (dragging.value && dragStart) {
    const dx = evt.clientX - dragStart.x
    const dy = evt.clientY - dragStart.y
    if (Math.hypot(dx, dy) > 4) dragMoved = true
    targetCam.yaw = dragStart.yaw - dx * 0.0075
    targetCam.pitch = Math.max(-1.42, Math.min(1.52, dragStart.pitch + dy * 0.0075))
    cameraPreset.value = ''
    wakeRender()
    return
  }
  const { x, y } = getLocalPointer(evt)
  const hit = hitTestProjected(x, y, projectedNodes, projectedEdges)
  if (!hit) {
    if (hoveredId.value) {
      hoveredId.value = ''
      hoveredTooltip.value = null
      wakeRender()
    }
    return
  }
  const w = canvasRef.value?.clientWidth || 800
  const tx = Math.min(w - 240, Math.max(12, x + 14))
  const ty = Math.max(12, y - 48)
  if (hit.kind === 'node') {
    hoveredId.value = hit.node.id
    hoveredTooltip.value = {
      x: tx,
      y: ty,
      color: nodeFill(hit.node),
      title: hit.node.name,
      subtitle: `${stageShort(hit.node.stage)} · ${verdictText(hit.node)}${hit.node.robustness ? ` · ${hit.node.robustness}` : ''} · ${hit.node.model_label}`,
      extra: hit.node.branch_reason || hit.node.metrics?.summary || '点击聚焦完整历史推论路径',
    }
  } else {
    hoveredId.value = hit.edge.id
    hoveredTooltip.value = {
      x: tx,
      y: ty,
      color: edgeStyleColor(hit.edge, nodeById.value[hit.edge.source], hit.node),
      title: `推论边：${nodeById.value[hit.edge.source]?.name?.slice(0, 14) || ''} → ${hit.node.name.slice(0, 14)}`,
      subtitle: `${hit.edge.label || hit.edge.kind}${hit.edge.lineage_source === 'reconstructed' ? ' · 事后回填' : ''}`,
      extra: '点击此线条即可高亮整条历史推论链路',
    }
  }
  wakeRender()
}

const onPointerUp = (evt) => {
  if (!dragging.value) return
  dragging.value = false
  evt.currentTarget?.releasePointerCapture?.(evt.pointerId)
  if (!dragMoved) {
    const { x, y } = getLocalPointer(evt)
    const hit = hitTestProjected(x, y, projectedNodes, projectedEdges)
    if (!hit) {
      clearFocus()
    } else if (hit.kind === 'node') {
      focusNode(hit.node.id, '')
    } else {
      focusNode(hit.node.id, hit.edge.id)
    }
  }
  wakeRender()
}

const onPointerLeave = () => {
  if (!dragging.value && hoveredId.value) {
    hoveredId.value = ''
    hoveredTooltip.value = null
    wakeRender()
  }
}

const onWheel = (evt) => {
  const factor = evt.deltaY > 0 ? 0.91 : 1.10
  targetCam.zoom = Math.max(0.55, Math.min(2.35, targetCam.zoom * factor))
  wakeRender()
}

// Keyboard accessibility (P2-6): ArrowRight/Left cycles nodes, Escape clears, Enter locates
const onCanvasKeydown = (evt) => {
  const list = nodes.value
  if (!list.length) return
  if (evt.key === 'Escape') {
    clearFocus()
    return
  }
  if (evt.key === 'ArrowRight' || evt.key === 'ArrowLeft') {
    evt.preventDefault()
    const idx = list.findIndex((n) => n.id === focusedNodeId.value)
    const delta = evt.key === 'ArrowRight' ? 1 : -1
    const nextIdx = idx < 0 ? 0 : (idx + delta + list.length) % list.length
    focusNode(list[nextIdx].id)
    return
  }
  if (evt.key === 'Enter' && focusedNode.value?.kind === 'candidate') {
    emit('locate-candidate', { candidateId: focusedNode.value.id, questId: focusedNode.value.quest_id })
  }
}

const stopRenderLoops = () => {
  if (rafId) {
    globalThis.cancelAnimationFrame(rafId)
    rafId = null
  }
  if (idleTimerId) {
    globalThis.clearTimeout(idleTimerId)
    idleTimerId = null
  }
}

const onVisibilityChange = () => {
  if (globalThis.document?.visibilityState === 'hidden') {
    stopRenderLoops()
  } else {
    wakeRender()
  }
}

watch(() => [props.graph, viewMode.value], () => wakeRender())

onMounted(() => {
  globalThis.document?.addEventListener('visibilitychange', onVisibilityChange)
  wakeRender()
})

onUnmounted(() => {
  globalThis.document?.removeEventListener('visibilitychange', onVisibilityChange)
  stopRenderLoops()
})
</script>

<style scoped>
.l3d-instrument { display: flex; flex-direction: column; gap: 8px; }
.l3d-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 12px; }
.l3d-title-wrap { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.l3d-tag { font: 11px var(--mono); font-weight: 700; color: #1f3c68; background: #e4edf8; border: 1px solid #a6bedd; border-radius: 5px; padding: 2px 8px; }
.l3d-sub { font-size: 12px; color: var(--ink-soft); }
.l3d-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.l3d-seg { display: inline-flex; border: 1px solid #c2c6b9; border-radius: 6px; overflow: hidden; background: #ffffff; }
.l3d-seg-btn { border: none; background: transparent; padding: 4px 9px; font-size: 11.5px; color: var(--ink-soft); cursor: pointer; border-right: 1px solid #e0e3d9; }
.l3d-seg-btn:last-child { border-right: none; }
.l3d-seg-btn.is-active { background: #233020; color: #ffffff; font-weight: 600; }
.l3d-clear-btn { border: 1px solid #c89d98; background: #fdf2f0; color: #8f221a; border-radius: 6px; padding: 4px 9px; font-size: 11.5px; font-weight: 600; cursor: pointer; }
.l3d-beacon-btn { border: 1px solid #c79a26; background: #fdf8e7; color: #7c5604; border-radius: 6px; padding: 4px 9px; font-size: 11.5px; font-weight: 700; cursor: pointer; transition: all 140ms ease; }
.l3d-beacon-btn:hover { background: #faefc8; }
.l3d-beacon-btn.is-active { background: #265908; color: #ffffff; border-color: #265908; box-shadow: 0 0 0 2px rgba(62, 134, 24, 0.28); }
.l3d-leg-beacon { background: #d4a11a; box-shadow: 0 0 0 2px rgba(46, 158, 43, 0.35); }
.l3d-adv-badge { font: 9.5px var(--mono); padding: 1px 6px; border-radius: 999px; font-weight: 700; }
.l3d-adv-badge.is-active_go { background: #e2f5d3; color: #1f5c06; border: 1px solid #8ec262; }
.l3d-adv-badge.is-priority_refine { background: #e6f0fd; color: #174da3; border: 1px solid #8eb5ea; }
.l3d-step-adv { margin: 3px 0 0; font-size: 11px; font-weight: 600; color: #1f5c06; background: #eef7e6; border-radius: 4px; padding: 2px 6px; }

.l3d-quad-bar { display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; border: 1px solid #c7cdbf; border-radius: 7px; background: linear-gradient(180deg, #fbfcf8 0%, #f3f5ec 100%); }
.l3d-quad-row, .l3d-quad-meta-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
.l3d-quad-kicker { font: 11px var(--mono); font-weight: 700; color: #2b3f22; }
.l3d-quad-chips, .l3d-quad-trans, .l3d-quad-fam { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; }
.l3d-qchip { display: inline-flex; align-items: center; gap: 5px; padding: 3px 8px; border-radius: 999px; border: 1px solid #cfd4c7; background: #ffffff; font-size: 11.5px; color: #2a3326; cursor: pointer; transition: all 140ms ease; }
.l3d-qchip:hover { border-color: #3a4a34; transform: translateY(-1px); }
.l3d-qchip.is-active { background: #233020; color: #ffffff; border-color: #233020; }
.l3d-qchip b { font-family: var(--mono); font-size: 11px; }
.l3d-quad-action { font-size: 11.5px; color: #1f3b16; background: #eaf4de; border: 1px solid #b3cf94; padding: 2px 8px; border-radius: 5px; }
.l3d-quad-hint { font-size: 11px; color: var(--ink-soft); }
.l3d-tchip { font: 10.5px var(--mono); padding: 1px 6px; border-radius: 4px; background: #eef0e8; color: #414c3c; border: 1px solid #d5dacd; }
.l3d-tchip.is-rescue { background: #e6f5dc; color: #245708; border-color: #9dc674; font-weight: 700; }
.l3d-fchip { display: inline-flex; align-items: center; gap: 4px; font: 10.5px var(--mono); padding: 1px 6px; border-radius: 4px; background: #ffffff; border: 1px solid #d7dcd0; color: #394435; }
.l3d-qbadge { font: 9.5px var(--mono); padding: 1px 5px; border-radius: 4px; font-weight: 700; }
.l3d-qbadge.is-q1 { background: #dff1cf; color: #265908; }
.l3d-qbadge.is-q2 { background: #dcf1f5; color: #0a586b; }
.l3d-qbadge.is-q4 { background: #faebd4; color: #964e05; }
.l3d-qbadge.is-q3 { background: #e7ebef; color: #4c5c6e; }

.l3d-body { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; }
.l3d-body.has-drawer { grid-template-columns: minmax(0, 1fr) 330px; }
.l3d-canvas-wrap { position: relative; height: 470px; border: 1px solid #c4c9bc; border-radius: 8px; overflow: hidden; background: #f5f7f0; }
.l3d-canvas { width: 100%; height: 100%; display: block; cursor: grab; touch-action: none; outline: none; }
.l3d-canvas:focus-visible { box-shadow: inset 0 0 0 2px #1b5fb5; }
.l3d-canvas.is-dragging { cursor: grabbing; }
.l3d-canvas.is-hovering { cursor: pointer; }

.l3d-list-wrap { max-height: 470px; overflow-y: auto; border: 1px solid #c4c9bc; border-radius: 8px; background: #fafbf7; padding: 10px 12px; display: flex; flex-direction: column; gap: 10px; }
.l3d-list-stage-head { margin: 0 0 5px; font-size: 12px; font-weight: 700; color: #2b3427; }
.l3d-list-items { display: flex; flex-wrap: wrap; gap: 6px; }
.l3d-list-item { display: inline-flex; align-items: center; gap: 5px; padding: 5px 9px; border: 1px solid #cfd4c7; border-radius: 6px; background: #ffffff; font-size: 12px; cursor: pointer; }
.l3d-list-item.is-selected { border-color: #2c6f10; background: #eff7e6; }
.l3d-list-sub { font-size: 11px; color: var(--ink-soft); }

.l3d-hud-tl { position: absolute; top: 10px; left: 10px; display: flex; flex-wrap: wrap; gap: 5px; pointer-events: none; }
.l3d-chip { font: 11px var(--mono); padding: 2px 7px; border-radius: 999px; background: rgba(255, 255, 255, 0.9); border: 1px solid #cfd4c7; color: #2b3327; }
.l3d-chip--go { background: #e8f5dd; border-color: #9dc576; color: #26540b; font-weight: 700; }
.l3d-chip--rob { background: #e4f1fb; border-color: #8ab8df; color: #164978; font-weight: 700; }
.l3d-chip--shd { background: #e2f3f6; border-color: #7cc0ce; color: #0b5a6e; font-weight: 700; }

.l3d-hud-bl { position: absolute; left: 10px; bottom: 8px; right: 10px; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px 12px; padding: 4px 10px; border-radius: 6px; background: rgba(255, 255, 255, 0.85); border: 1px solid #d7dcd0; font-size: 11px; color: #444d3e; pointer-events: none; }
.l3d-leg { display: inline-flex; align-items: center; gap: 4px; }
.l3d-leg i, .l3d-dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; flex: none; }
.l3d-leg-axis { font: 10.5px var(--mono); color: #5d6757; }

.l3d-tooltip { position: absolute; max-width: 245px; padding: 7px 10px; border-radius: 7px; background: rgba(24, 30, 22, 0.94); color: #f4f6f0; font-size: 11.5px; pointer-events: none; box-shadow: 0 8px 20px rgba(0, 0, 0, 0.22); z-index: 6; }
.l3d-tt-head { display: flex; align-items: center; gap: 6px; margin-bottom: 2px; }
.l3d-tt-sub { font-size: 10.5px; color: #c5d0be; }
.l3d-tt-extra { font-size: 10.5px; color: #e2e8dc; margin-top: 3px; line-height: 1.35; }

.l3d-drawer { border: 1px solid #c4c9bc; border-radius: 8px; background: #ffffff; padding: 10px 12px; display: flex; flex-direction: column; gap: 8px; max-height: 470px; overflow: hidden; }
.l3d-drawer-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; border-bottom: 1px solid #e6e9df; padding-bottom: 6px; }
.l3d-drawer-kicker { font: 10.5px var(--mono); color: #1b5fb5; font-weight: 700; display: block; }
.l3d-drawer-title { margin: 2px 0 0; font-size: 13.5px; line-height: 1.3; color: var(--ink); }
.l3d-x { border: 1px solid #cfd4c7; background: #f7f8f3; border-radius: 5px; width: 24px; height: 24px; font-size: 15px; line-height: 1; cursor: pointer; }
.l3d-edge-note { margin: 0; padding: 6px 8px; border-radius: 6px; background: #eef4fc; border-left: 3px solid #1b5fb5; font-size: 11.5px; color: #1f395c; line-height: 1.4; }
.l3d-edge-pill { display: inline-block; margin-left: 5px; padding: 0 6px; border-radius: 999px; background: #d8e7fa; font-weight: 700; font-size: 10.5px; }
.l3d-src-tag { font: 9.5px var(--mono); padding: 1px 5px; border-radius: 4px; background: #f2ede2; color: #7a5718; border: 1px solid #dfd2b6; }
.l3d-timeline { display: flex; flex-direction: column; gap: 7px; overflow-y: auto; padding-right: 3px; }
.l3d-step { border: 1px solid #dce0d5; border-left: 3px solid #9ba595; border-radius: 6px; padding: 7px 9px; background: #fafbf7; cursor: pointer; transition: border-color 140ms ease, background 140ms ease; }
.l3d-step:hover { border-color: #4f6448; background: #f2f5eb; }
.l3d-step.is-current { border-left-color: #2c6f10; background: #eff7e6; border-color: #9ec479; }
.l3d-step.is-ancestor { border-left-color: #1b5fb5; }
.l3d-step.is-descendant { border-left-color: #7c3aed; }
.l3d-step-top { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; margin-bottom: 3px; }
.l3d-stage-tag { font: 10px var(--mono); padding: 1px 5px; border-radius: 4px; background: #e8ece0; color: #364030; font-weight: 700; }
.l3d-verdict-tag { font-size: 10px; padding: 1px 5px; border-radius: 4px; font-weight: 700; }
.l3d-verdict-tag.is-go { background: #dff1cf; color: #265908; }
.l3d-verdict-tag.is-re { background: #faefd7; color: #8c5a00; }
.l3d-verdict-tag.is-no { background: #e7ebef; color: #4c5c6e; }
.l3d-verdict-tag.is-fail { background: #fae2df; color: #9c241c; }
.l3d-verdict-tag.is-shadow { background: #dcf1f5; color: #0a586b; }
.l3d-verdict-tag.is-synergy { background: #ede5fb; color: #5b21b6; }
.l3d-rob-tag { font: 9.5px var(--mono); padding: 1px 5px; border-radius: 4px; font-weight: 700; }
.l3d-rob-tag.is-robust { background: #dcf3e5; color: #165e33; }
.l3d-rob-tag.is-partial { background: #fbf1d8; color: #8c5b00; }
.l3d-rob-tag.is-fragile { background: #fae4e2; color: #99241c; }
.l3d-role-dir { margin-left: auto; font: 10px var(--mono); color: #5f6a5a; }
.l3d-step-name { display: flex; align-items: center; gap: 6px; font-size: 12.5px; font-weight: 700; color: var(--ink); }
.l3d-step-meta { font-size: 10.5px; color: var(--ink-soft); margin-top: 2px; }
.l3d-step-reason { margin: 4px 0 0; font-size: 11.5px; color: #2d352a; line-height: 1.4; }
.l3d-step-metrics { display: flex; flex-wrap: wrap; gap: 4px 8px; margin-top: 5px; font: 10.5px var(--mono); color: #364032; }
.l3d-step-actions { margin-top: 5px; }
.l3d-jump-btn { border: 1px solid #b4beaa; background: #ffffff; color: #21371a; border-radius: 5px; padding: 2px 8px; font-size: 11px; font-weight: 600; cursor: pointer; }
.l3d-jump-btn:hover { background: #eaf4de; border-color: #5b8724; }

@media (max-width: 980px) {
  .l3d-body.has-drawer { grid-template-columns: 1fr; }
  .l3d-canvas-wrap { height: 390px; }
}
</style>
