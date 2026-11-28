<template>
  <section class="l3d-instrument" aria-label="3D 多层递进推演舱">
    <!-- Top Control Strip -->
    <div class="l3d-bar">
      <div class="l3d-title-wrap">
        <span class="l3d-tag">CHAMBER 3D // 多层递进推演舱</span>
        <span class="l3d-sub">左键拖拽 360° 旋转 · 滚轮缩放 · 点击任意线条或晶体聚焦完整历史推论路径</span>
      </div>

      <div class="l3d-controls">
        <div class="l3d-seg" role="group" aria-label="图谱范围">
          <button
            type="button"
            class="l3d-seg-btn"
            :class="{ 'is-active': scope === 'all' }"
            @click="$emit('change-scope', 'all')"
          >
            跨课题全景
          </button>
          <button
            type="button"
            class="l3d-seg-btn"
            :class="{ 'is-active': scope === 'quest' }"
            @click="$emit('change-scope', 'quest')"
          >
            仅当前课题
          </button>
        </div>

        <div class="l3d-seg" role="group" aria-label="工程视角预设">
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': cameraPreset === 'iso' }" @click="setPreset('iso')">3D 透视</button>
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': cameraPreset === 'front' }" @click="setPreset('front')">正视 X-Y</button>
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': cameraPreset === 'top' }" @click="setPreset('top')">俯视 X-Z</button>
          <button type="button" class="l3d-seg-btn" :class="{ 'is-active': cameraPreset === 'side' }" @click="setPreset('side')">侧视 Y-Z</button>
        </div>

        <button v-if="focusedNodeId" type="button" class="l3d-clear-btn" @click="clearFocus">
          ✕ 清除聚焦
        </button>
      </div>
    </div>

    <!-- Main Split Stage: 3D Interactive Canvas + 2D Reasoning Path Timeline -->
    <div class="l3d-body" :class="{ 'has-drawer': !!focusedNode }">
      <div ref="stageRef" class="l3d-canvas-wrap">
        <canvas
          ref="canvasRef"
          class="l3d-canvas"
          :class="{ 'is-dragging': dragging, 'is-hovering': !!hoveredId }"
          @pointerdown="onPointerDown"
          @pointermove="onPointerMove"
          @pointerup="onPointerUp"
          @pointerleave="onPointerLeave"
          @wheel.prevent="onWheel"
        />

        <!-- Floating Stats HUD (Top-Left) -->
        <div v-if="graph?.counts" class="l3d-hud-tl">
          <span class="l3d-chip">{{ graph.counts.quests }} 课题</span>
          <span class="l3d-chip">{{ graph.counts.nodes }} 节点</span>
          <span class="l3d-chip">{{ graph.counts.edges }} 推论边</span>
          <span v-if="graph.counts.go" class="l3d-chip l3d-chip--go">{{ graph.counts.go }} GO</span>
          <span v-if="graph.counts.robust" class="l3d-chip l3d-chip--rob">{{ graph.counts.robust }} ROBUST</span>
          <span v-if="graph.counts.shadows" class="l3d-chip l3d-chip--shd">{{ graph.counts.shadows }} 前向影子</span>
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
          <span class="l3d-leg"><i style="background:#b87409"></i>复估 / 观察</span>
          <span class="l3d-leg"><i style="background:#6d7d90"></i>无增量 / 证伪</span>
          <span class="l3d-leg"><i style="background:#0e7490"></i>前向影子</span>
          <span class="l3d-leg"><i style="background:#7c3aed"></i>证伪转向 / 协同</span>
          <span class="l3d-leg-axis">X:递进阶层 · Y:证据高度 · Z:分支族系</span>
        </div>
      </div>

      <!-- Right 2D Historical Reasoning Path Panel (Shown when a node or line is clicked) -->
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
              <span class="l3d-verdict-tag" :class="verdictClass(step)">{{ verdictText(step) }}</span>
              <span v-if="step.robustness && step.kind === 'candidate'" class="l3d-rob-tag" :class="`is-${String(step.robustness).toLowerCase()}`">
                {{ step.robustness }}
              </span>
              <span class="l3d-role-dir">
                {{ step.id === focusedNode.id ? '● 焦点' : ancestorSet.has(step.id) ? `↑ 溯源 #${idx + 1}` : '↓ 衍生' }}
              </span>
            </div>

            <div class="l3d-step-name">
              <i class="l3d-dot" :style="{ background: step.color }"></i>
              <span>{{ step.name }}</span>
            </div>
            <div class="l3d-step-meta">{{ step.model_snapshot || step.model_label }} · {{ step.quest_title }}</div>

            <p v-if="step.branch_reason || step.hypothesis" class="l3d-step-reason">
              {{ step.branch_reason || step.hypothesis }}
            </p>

            <div v-if="step.metrics?.summary || step.metrics?.full_6yr_net != null" class="l3d-step-metrics">
              <span v-if="step.metrics?.main_1_5x != null">主窗1.5x <b>{{ fmtSigned(step.metrics.main_1_5x) }}</b></span>
              <span v-if="step.metrics?.oos_1_5x != null">远期1.5x <b>{{ fmtSigned(step.metrics.oos_1_5x) }}</b></span>
              <span v-if="step.metrics?.full_6yr_net != null">6年连续 <b>{{ fmtSigned(step.metrics.full_6yr_net) }}</b></span>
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
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

const props = defineProps({
  graph: { type: Object, default: null },
  scope: { type: String, default: 'all' },
  selectedCandidateId: { type: String, default: '' },
})

const emit = defineEmits(['change-scope', 'locate-candidate', 'select-node'])

const stageRef = ref(null)
const canvasRef = ref(null)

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

// Cached 2D screen projections for fast exact hit-testing
let projectedNodes = []
let projectedEdges = []
let rafId = null
let resizeObserver = null
let animTime = 0

const nodes = computed(() => props.graph?.nodes || [])
const edges = computed(() => props.graph?.edges || [])
const stages = computed(() => props.graph?.stages || [])

const nodeById = computed(() => {
  const m = {}
  for (const n of nodes.value) m[n.id] = n
  return m
})

const edgeById = computed(() => {
  const m = {}
  for (const e of edges.value) m[e.id] = e
  return m
})

const focusedNode = computed(() => (focusedNodeId.value ? nodeById.value[focusedNodeId.value] || null : null))
const focusedEdge = computed(() => (focusedEdgeId.value ? edgeById.value[focusedEdgeId.value] || null : null))

// Compute full bidirectional lineage sets (ancestors + descendants) for spotlight path isolation
const lineageSets = computed(() => {
  const anc = new Set()
  const desc = new Set()
  const activeEdges = new Set()
  const rootId = focusedNodeId.value
  if (!rootId || !nodeById.value[rootId]) return { anc, desc, all: new Set(), activeEdges }

  const parentsOf = {}
  const childrenOf = {}
  for (const e of edges.value) {
    ;(parentsOf[e.target] ||= []).push(e)
    ;(childrenOf[e.source] ||= []).push(e)
  }

  // BFS backward (ancestors)
  const qUp = [rootId]
  anc.add(rootId)
  while (qUp.length) {
    const cur = qUp.shift()
    for (const e of parentsOf[cur] || []) {
      activeEdges.add(e.id)
      if (!anc.has(e.source)) {
        anc.add(e.source)
        qUp.push(e.source)
      }
    }
  }
  // BFS forward (descendants)
  const qDn = [rootId]
  desc.add(rootId)
  while (qDn.length) {
    const cur = qDn.shift()
    for (const e of childrenOf[cur] || []) {
      activeEdges.add(e.id)
      if (!desc.has(e.target)) {
        desc.add(e.target)
        qDn.push(e.target)
      }
    }
  }
  const all = new Set([...anc, ...desc])
  return { anc, desc, all, activeEdges }
})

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
  if (n.verdict === 'SYNERGY') return '双引擎协同'
  if (n.verdict === 'ORIGIN') return '发射源'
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
}

const focusNode = (id, edgeId = '') => {
  focusedNodeId.value = id
  focusedEdgeId.value = edgeId
  emit('select-node', nodeById.value[id] || null)
}

const clearFocus = () => {
  focusedNodeId.value = ''
  focusedEdgeId.value = ''
}

// 3D world coordinates for a node (X: stage [-2.6..+2.6], Y: score [-1.25..+1.25], Z: branch [-1.7..+1.7])
const worldPos = (n) => ({
  x: (Number(n.stage || 0) - 2.0) * 1.38,
  y: Number(n.y_norm || 0) * 1.18,
  z: Number(n.z_norm || 0) * 1.65,
})

// Rotate + perspective project a 3D world point to 2D canvas coordinates
const project3D = (p, w, h) => {
  const cy = Math.cos(cam.yaw)
  const sy = Math.sin(cam.yaw)
  const cp = Math.cos(cam.pitch)
  const sp = Math.sin(cam.pitch)

  // Rotate around Y (yaw)
  const x1 = p.x * cy - p.z * sy
  const z1 = p.x * sy + p.z * cy
  // Rotate around X (pitch)
  const y2 = p.y * cp - z1 * sp
  const z2 = p.y * sp + z1 * cp

  const fov = 8.4
  const depth = Math.max(1.8, fov + z2)
  const scale = (Math.min(w, h) * 0.245 * cam.zoom * fov) / depth
  return {
    sx: w * 0.5 + x1 * scale,
    sy: h * 0.52 - y2 * scale,
    depth,
    scale,
  }
}

const sampleCubic = (p0, p1, p2, p3, steps = 16) => {
  const pts = []
  for (let i = 0; i <= steps; i++) {
    const t = i / steps
    const mt = 1 - t
    pts.push({
      x: mt * mt * mt * p0.x + 3 * mt * mt * t * p1.x + 3 * mt * t * t * p2.x + t * t * t * p3.x,
      y: mt * mt * mt * p0.y + 3 * mt * mt * t * p1.y + 3 * mt * t * t * p2.y + t * t * t * p3.y,
      z: mt * mt * mt * p0.z + 3 * mt * mt * t * p1.z + 3 * mt * t * t * p2.z + t * t * t * p3.z,
    })
  }
  return pts
}

const edgeStyleColor = (edge, srcNode, tgtNode) => {
  if (edge.kind === 'falsify_pivot') return '#7c3aed'
  if (edge.kind === 'shadow_lock') return '#0e7490'
  if (edge.kind === 'synergy') return '#6d28d9'
  if (edge.kind === 'cross_pool') return '#c2410c'
  if (tgtNode?.verdict === 'GO') return '#3e6e0a'
  if (tgtNode?.verdict === 'FAIL_CLOSED') return '#b83c32'
  return tgtNode?.color || srcNode?.color || '#4a607a'
}

const nodeFill = (n) => {
  if (n.verdict === 'GO') return '#4b860a'
  if (n.verdict === 'SHADOW') return '#0e7490'
  if (n.verdict === 'SYNERGY') return '#7c3aed'
  if (n.verdict === 'FAIL_CLOSED') return '#c23b32'
  if (n.verdict === 'NO_EFFECT') return '#7c8b9c'
  return n.color || '#325a8c'
}

const renderFrame = () => {
  const canvas = canvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return

  // Smooth camera easing
  cam.yaw += (targetCam.yaw - cam.yaw) * 0.14
  cam.pitch += (targetCam.pitch - cam.pitch) * 0.14
  cam.zoom += (targetCam.zoom - cam.zoom) * 0.14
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

  // Subtle architectural grid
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

  // 2. Floor reference grid (Y = -1.32) for unmistakable 3D spatial grounding
  ctx.strokeStyle = 'rgba(130, 142, 122, 0.18)'
  ctx.lineWidth = 1
  for (let s = 0; s <= 4; s++) {
    const x = (s - 2.0) * 1.38
    const a = project3D({ x, y: -1.32, z: -1.85 }, w, h)
    const b = project3D({ x, y: -1.32, z: 1.85 }, w, h)
    ctx.beginPath()
    ctx.moveTo(a.sx, a.sy)
    ctx.lineTo(b.sx, b.sy)
    ctx.stroke()
  }
  for (let gz = -1.8; gz <= 1.81; gz += 0.6) {
    const a = project3D({ x: -2.9, y: -1.32, z: gz }, w, h)
    const b = project3D({ x: 2.9, y: -1.32, z: gz }, w, h)
    ctx.beginPath()
    ctx.moveTo(a.sx, a.sy)
    ctx.lineTo(b.sx, b.sy)
    ctx.stroke()
  }

  // 3. Draw 5 Translucent Frosted Glass Gate Planes (sorted back-to-front by center depth)
  const planeItems = stages.value.map((st) => {
    const x = (st.stage - 2.0) * 1.38
    const center = project3D({ x, y: 0, z: 0 }, w, h)
    return { st, x, depth: center.depth }
  })
  planeItems.sort((a, b) => b.depth - a.depth)

  for (const pl of planeItems) {
    const x = pl.x
    const c1 = project3D({ x, y: 1.28, z: -1.82 }, w, h)
    const c2 = project3D({ x, y: 1.28, z: 1.82 }, w, h)
    const c3 = project3D({ x, y: -1.24, z: 1.82 }, w, h)
    const c4 = project3D({ x, y: -1.24, z: -1.82 }, w, h)

    ctx.beginPath()
    ctx.moveTo(c1.sx, c1.sy)
    ctx.lineTo(c2.sx, c2.sy)
    ctx.lineTo(c3.sx, c3.sy)
    ctx.lineTo(c4.sx, c4.sy)
    ctx.closePath()

    const isShadowLayer = pl.st.stage === 4
    const isGenLayer = pl.st.stage === 3
    ctx.fillStyle = isShadowLayer
      ? 'rgba(14, 116, 144, 0.055)'
      : isGenLayer
        ? 'rgba(124, 58, 237, 0.045)'
        : 'rgba(115, 132, 102, 0.042)'
    ctx.fill()
    ctx.strokeStyle = isShadowLayer
      ? 'rgba(14, 116, 144, 0.34)'
      : isGenLayer
        ? 'rgba(124, 58, 237, 0.28)'
        : 'rgba(130, 140, 122, 0.28)'
    ctx.lineWidth = 1.15
    ctx.stroke()

    // Stage badge at top-center of each glass gate plane
    const topMid = project3D({ x, y: 1.40, z: 0 }, w, h)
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

  // 4. Project & draw 3D Bézier lineage ribbons
  const hasFocus = !!focusedNode.value
  const activeNodes = lineageSets.value.all
  const activeEdges = lineageSets.value.activeEdges

  const edgeRenderList = []
  projectedEdges = []

  for (const e of edges.value) {
    const sn = nodeById.value[e.source]
    const tn = nodeById.value[e.target]
    if (!sn || !tn) continue
    const p0 = worldPos(sn)
    const p3 = worldPos(tn)
    const dx = Math.max(0.35, Math.abs(p3.x - p0.x) * 0.45)
    // Gentle vertical lift on same-stage edges (e.g. Q2->Q3 falsification pivot inside L3)
    const sameStageLift = sn.stage === tn.stage ? 0.32 : 0.0
    const p1 = { x: p0.x + dx, y: p0.y + sameStageLift, z: p0.z }
    const p2 = { x: p3.x - dx, y: p3.y + sameStageLift, z: p3.z }
    const worldPts = sampleCubic(p0, p1, p2, p3, 18)
    const screenPts = worldPts.map((pt) => project3D(pt, w, h))
    const avgDepth = screenPts.reduce((acc, q) => acc + q.depth, 0) / screenPts.length
    const isActive = !hasFocus || activeEdges.has(e.id)
    const isExactEdge = focusedEdgeId.value === e.id || hoveredId.value === e.id
    edgeRenderList.push({ e, sn, tn, screenPts, avgDepth, isActive, isExactEdge })
    projectedEdges.push({ e, sn, tn, screenPts })
  }

  // Draw dimmed edges first, then active edges sorted back-to-front
  edgeRenderList.sort((a, b) => (Number(a.isActive) - Number(b.isActive)) || (b.avgDepth - a.avgDepth))

  for (const item of edgeRenderList) {
    const { e, sn, tn, screenPts, isActive, isExactEdge } = item
    const color = edgeStyleColor(e, sn, tn)
    const alpha = isExactEdge ? 0.98 : isActive ? (hasFocus ? 0.90 : 0.56) : 0.10
    const width = isExactEdge ? 3.4 : isActive ? (hasFocus ? 2.4 : (tn.verdict === 'GO' || e.kind === 'shadow_lock' || e.kind === 'synergy' ? 2.1 : 1.35)) : 0.85

    ctx.save()
    ctx.beginPath()
    ctx.moveTo(screenPts[0].sx, screenPts[0].sy)
    for (let i = 1; i < screenPts.length; i++) {
      ctx.lineTo(screenPts[i].sx, screenPts[i].sy)
    }
    ctx.strokeStyle = color
    ctx.globalAlpha = alpha
    ctx.lineWidth = width
    if (e.kind === 'falsify_pivot' || e.kind === 'cross_pool') {
      ctx.setLineDash([5, 4])
    } else if (e.kind === 'shadow_lock' || e.kind === 'synergy') {
      ctx.setLineDash([8, 3])
    }
    ctx.stroke()

    // Flowing pulse spark along spotlighted edges (or GO/Shadow/Synergy edges in overview)
    if (isActive && (hasFocus || tn.verdict === 'GO' || e.kind === 'shadow_lock' || e.kind === 'synergy')) {
      const speed = hasFocus ? 0.55 : 0.25
      const phase = (animTime * speed + (item.avgDepth * 0.17)) % 1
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

  // 5. Project & draw 3D crystal nodes sorted back-to-front
  const nodeRenderList = []
  for (const n of nodes.value) {
    const pr = project3D(worldPos(n), w, h)
    const isActive = !hasFocus || activeNodes.has(n.id)
    const isFocused = focusedNodeId.value === n.id
    const isHovered = hoveredId.value === n.id
    const baseR = n.verdict === 'GO' || n.kind === 'shadow' || n.kind === 'synergy'
      ? 8.5
      : n.robustness === 'ROBUST'
        ? 7.2
        : n.kind === 'origin'
          ? 7.0
          : 5.2
    const r = Math.max(3.6, baseR * Math.min(1.35, Math.max(0.7, pr.scale / 85)))
    nodeRenderList.push({ n, pr, r, isActive, isFocused, isHovered })
  }
  nodeRenderList.sort((a, b) => (Number(a.isActive) - Number(b.isActive)) || (b.pr.depth - a.pr.depth))
  projectedNodes = nodeRenderList

  for (const item of nodeRenderList) {
    const { n, pr, r, isActive, isFocused, isHovered } = item
    const fill = nodeFill(n)
    ctx.save()
    ctx.globalAlpha = isFocused || isHovered ? 1.0 : isActive ? 0.95 : 0.14

    // Outer halo for GO / ROBUST / SHADOW / SYNERGY / Focused
    if (isFocused || isHovered || n.verdict === 'GO' || n.robustness === 'ROBUST' || n.kind === 'shadow' || n.kind === 'synergy') {
      ctx.beginPath()
      ctx.arc(pr.sx, pr.sy, r + (isFocused ? 6 : 3.5), 0, Math.PI * 2)
      ctx.strokeStyle = isFocused ? '#111827' : fill
      ctx.lineWidth = isFocused ? 2.0 : 1.35
      ctx.globalAlpha = isFocused ? 0.85 : isActive ? 0.45 : 0.08
      ctx.stroke()
      ctx.globalAlpha = isFocused || isHovered ? 1.0 : isActive ? 0.95 : 0.14
    }

    // Crystal shape: Diamond for GO/SHADOW/SYNERGY, Hexagon-ish/Circle for others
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

    // Minimalist labels: ONLY show on focused path OR top milestone nodes (GO / SHADOW / SYNERGY / ORIGIN) to keep 3D spotless!
    const showLabel = isFocused || isHovered || (hasFocus && isActive) || (!hasFocus && (n.verdict === 'GO' || n.kind === 'shadow' || n.kind === 'synergy' || n.kind === 'origin'))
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
  rafId = globalThis.requestAnimationFrame(renderFrame)
}

// Distance from pointer (mx, my) to segment (ax, ay)-(bx, by)
const distToSeg = (mx, my, ax, ay, bx, by) => {
  const dx = bx - ax
  const dy = by - ay
  const len2 = dx * dx + dy * dy
  if (len2 < 1e-6) return Math.hypot(mx - ax, my - ay)
  const t = Math.max(0, Math.min(1, ((mx - ax) * dx + (my - ay) * dy) / len2))
  return Math.hypot(mx - (ax + t * dx), my - (ay + t * dy))
}

const hitTest = (mx, my) => {
  // 1. Check nodes front-to-back first
  for (let i = projectedNodes.length - 1; i >= 0; i--) {
    const item = projectedNodes[i]
    if (Math.hypot(mx - item.pr.sx, my - item.pr.sy) <= item.r + 7) {
      return { kind: 'node', node: item.n, sx: item.pr.sx, sy: item.pr.sy }
    }
  }
  // 2. Check 3D Bézier edge segments (single-line click!)
  let best = null
  let bestDist = 9.0
  for (const pe of projectedEdges) {
    const pts = pe.screenPts
    for (let i = 1; i < pts.length; i++) {
      const d = distToSeg(mx, my, pts[i - 1].sx, pts[i - 1].sy, pts[i].sx, pts[i].sy)
      if (d < bestDist) {
        bestDist = d
        best = pe
      }
    }
  }
  if (best) {
    return { kind: 'edge', edge: best.e, node: best.tn, sx: mx, sy: my }
  }
  return null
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
}

const onPointerMove = (evt) => {
  if (dragging.value && dragStart) {
    const dx = evt.clientX - dragStart.x
    const dy = evt.clientY - dragStart.y
    if (Math.hypot(dx, dy) > 4) dragMoved = true
    targetCam.yaw = dragStart.yaw - dx * 0.0075
    targetCam.pitch = Math.max(-1.42, Math.min(1.52, dragStart.pitch + dy * 0.0075))
    cameraPreset.value = ''
    return
  }
  const { x, y } = getLocalPointer(evt)
  const hit = hitTest(x, y)
  if (!hit) {
    hoveredId.value = ''
    hoveredTooltip.value = null
    return
  }
  const w = canvasRef.value?.clientWidth || 800
  const tx = Math.min(w - 230, Math.max(12, x + 14))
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
      subtitle: hit.edge.label || hit.edge.kind,
      extra: '点击此线条即可高亮整条历史推论链路',
    }
  }
}

const onPointerUp = (evt) => {
  if (!dragging.value) return
  dragging.value = false
  evt.currentTarget?.releasePointerCapture?.(evt.pointerId)
  if (!dragMoved) {
    const { x, y } = getLocalPointer(evt)
    const hit = hitTest(x, y)
    if (!hit) {
      clearFocus()
    } else if (hit.kind === 'node') {
      focusNode(hit.node.id, '')
    } else {
      focusNode(hit.node.id, hit.edge.id)
    }
  }
}

const onPointerLeave = () => {
  if (!dragging.value) {
    hoveredId.value = ''
    hoveredTooltip.value = null
  }
}

const onWheel = (evt) => {
  const factor = evt.deltaY > 0 ? 0.91 : 1.10
  targetCam.zoom = Math.max(0.55, Math.min(2.35, targetCam.zoom * factor))
}

watch(
  () => props.selectedCandidateId,
  (cid) => {
    if (cid && nodeById.value[cid] && !focusedNodeId.value) {
      // Keep overview uncluttered until user clicks, or update silently if already focused
    }
  },
)

onMounted(() => {
  rafId = globalThis.requestAnimationFrame(renderFrame)
  if (typeof ResizeObserver !== 'undefined' && stageRef.value) {
    resizeObserver = new ResizeObserver(() => {})
    resizeObserver.observe(stageRef.value)
  }
})

onUnmounted(() => {
  if (rafId) globalThis.cancelAnimationFrame(rafId)
  resizeObserver?.disconnect()
})
</script>

<style scoped>
.l3d-instrument {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.l3d-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
}
.l3d-title-wrap {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.l3d-tag {
  font: 11px var(--mono);
  font-weight: 700;
  color: #1f3c68;
  background: #e4edf8;
  border: 1px solid #a6bedd;
  border-radius: 5px;
  padding: 2px 8px;
}
.l3d-sub {
  font-size: 12px;
  color: var(--ink-soft);
}
.l3d-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.l3d-seg {
  display: inline-flex;
  border: 1px solid #c2c6b9;
  border-radius: 6px;
  overflow: hidden;
  background: #ffffff;
}
.l3d-seg-btn {
  border: none;
  background: transparent;
  padding: 4px 9px;
  font-size: 11.5px;
  color: var(--ink-soft);
  cursor: pointer;
  border-right: 1px solid #e0e3d9;
}
.l3d-seg-btn:last-child { border-right: none; }
.l3d-seg-btn.is-active {
  background: #233020;
  color: #ffffff;
  font-weight: 600;
}
.l3d-clear-btn {
  border: 1px solid #c89d98;
  background: #fdf2f0;
  color: #8f221a;
  border-radius: 6px;
  padding: 4px 9px;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
}

.l3d-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
}
.l3d-body.has-drawer {
  grid-template-columns: minmax(0, 1fr) 330px;
}
.l3d-canvas-wrap {
  position: relative;
  height: 470px;
  border: 1px solid #c4c9bc;
  border-radius: 8px;
  overflow: hidden;
  background: #f5f7f0;
}
.l3d-canvas {
  width: 100%;
  height: 100%;
  display: block;
  cursor: grab;
  touch-action: none;
}
.l3d-canvas.is-dragging { cursor: grabbing; }
.l3d-canvas.is-hovering { cursor: pointer; }

.l3d-hud-tl {
  position: absolute;
  top: 10px;
  left: 10px;
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  pointer-events: none;
}
.l3d-chip {
  font: 11px var(--mono);
  padding: 2px 7px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid #cfd4c7;
  color: #2b3327;
}
.l3d-chip--go { background: #e8f5dd; border-color: #9dc576; color: #26540b; font-weight: 700; }
.l3d-chip--rob { background: #e4f1fb; border-color: #8ab8df; color: #164978; font-weight: 700; }
.l3d-chip--shd { background: #e2f3f6; border-color: #7cc0ce; color: #0b5a6e; font-weight: 700; }

.l3d-hud-bl {
  position: absolute;
  left: 10px;
  bottom: 8px;
  right: 10px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
  padding: 4px 10px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.85);
  border: 1px solid #d7dcd0;
  font-size: 11px;
  color: #444d3e;
  pointer-events: none;
}
.l3d-leg {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.l3d-leg i, .l3d-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
  flex: none;
}
.l3d-leg-axis {
  font: 10.5px var(--mono);
  color: #5d6757;
}

.l3d-tooltip {
  position: absolute;
  max-width: 245px;
  padding: 7px 10px;
  border-radius: 7px;
  background: rgba(24, 30, 22, 0.94);
  color: #f4f6f0;
  font-size: 11.5px;
  pointer-events: none;
  box-shadow: 0 8px 20px rgba(0, 0, 0, 0.22);
  z-index: 6;
}
.l3d-tt-head { display: flex; align-items: center; gap: 6px; margin-bottom: 2px; }
.l3d-tt-sub { font-size: 10.5px; color: #c5d0be; }
.l3d-tt-extra { font-size: 10.5px; color: #e2e8dc; margin-top: 3px; line-height: 1.35; }

/* Right 2D Reasoning Path Drawer */
.l3d-drawer {
  border: 1px solid #c4c9bc;
  border-radius: 8px;
  background: #ffffff;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 470px;
  overflow: hidden;
}
.l3d-drawer-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  border-bottom: 1px solid #e6e9df;
  padding-bottom: 6px;
}
.l3d-drawer-kicker { font: 10.5px var(--mono); color: #1b5fb5; font-weight: 700; display: block; }
.l3d-drawer-title { margin: 2px 0 0; font-size: 13.5px; line-height: 1.3; color: var(--ink); }
.l3d-x {
  border: 1px solid #cfd4c7;
  background: #f7f8f3;
  border-radius: 5px;
  width: 24px;
  height: 24px;
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
}
.l3d-edge-note {
  margin: 0;
  padding: 6px 8px;
  border-radius: 6px;
  background: #eef4fc;
  border-left: 3px solid #1b5fb5;
  font-size: 11.5px;
  color: #1f395c;
  line-height: 1.4;
}
.l3d-edge-pill {
  display: inline-block;
  margin-left: 5px;
  padding: 0 6px;
  border-radius: 999px;
  background: #d8e7fa;
  font-weight: 700;
  font-size: 10.5px;
}
.l3d-timeline {
  display: flex;
  flex-direction: column;
  gap: 7px;
  overflow-y: auto;
  padding-right: 3px;
}
.l3d-step {
  border: 1px solid #dce0d5;
  border-left: 3px solid #9ba595;
  border-radius: 6px;
  padding: 7px 9px;
  background: #fafbf7;
  cursor: pointer;
  transition: border-color 140ms ease, background 140ms ease;
}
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
.l3d-step-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  margin-top: 5px;
  font: 10.5px var(--mono);
  color: #364032;
}
.l3d-step-actions { margin-top: 5px; }
.l3d-jump-btn {
  border: 1px solid #b4beaa;
  background: #ffffff;
  color: #21371a;
  border-radius: 5px;
  padding: 2px 8px;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}
.l3d-jump-btn:hover { background: #eaf4de; border-color: #5b8724; }

@media (max-width: 980px) {
  .l3d-body.has-drawer { grid-template-columns: 1fr; }
  .l3d-canvas-wrap { height: 390px; }
}
</style>
