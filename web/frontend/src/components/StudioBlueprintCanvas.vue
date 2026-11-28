<template>
  <section class="bp-instrument" aria-label="解空间靶区蓝图">
    <div class="bp-bar">
      <div class="bp-title-wrap">
        <span class="bp-tag">BLUEPRINT // 解空间坐标总图</span>
        <span class="bp-sub">{{ axisSpec.subtitle }} · 移动光标实时测距 · 点航点看详细证伪</span>
      </div>
      <div class="bp-pills">
        <div v-if="hasOosData" class="bp-view-toggle" role="group" aria-label="蓝图视角切换">
          <button
            type="button"
            class="bp-view-btn"
            :class="{ 'is-active': viewMode === 'oos' }"
            @click="viewMode = 'oos'"
          >
            拟合窗外 OOS (2020-09..2024-07)
          </button>
          <button
            type="button"
            class="bp-view-btn"
            :class="{ 'is-active': viewMode === 'main' }"
            @click="viewMode = 'main'"
          >
            25个月主窗
          </button>
        </div>
        <span class="bp-pill bp-pill--go">绿色虚线框 = 契约靶区</span>
        <span class="bp-pill bp-pill--reef">左下暗礁 = {{ failureMemoriesCount }} 条历史失败记忆</span>
      </div>
    </div>

    <div class="bp-canvas-wrap">
      <svg
        ref="svgRef"
        :viewBox="`0 0 ${W} ${H}`"
        class="bp-svg"
        role="img"
        aria-label="候选解空间坐标与演进向量蓝图"
        @mousemove="onSvgMove"
        @mouseleave="cursorPt = null"
      >
        <defs>
          <pattern id="bp-grid" width="32" height="32" patternUnits="userSpaceOnUse">
            <path d="M 32 0 L 0 0 0 32" fill="none" stroke="#dbe4ef" stroke-width="1" />
          </pattern>
          <pattern id="bp-target-hatch" width="12" height="12" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="12" stroke="#1d7a46" stroke-width="0.9" stroke-opacity="0.14" />
          </pattern>
          <filter id="bp-dot-shadow" x="-30%" y="-30%" width="160%" height="160%">
            <feDropShadow dx="0" dy="1.8" stdDeviation="2" flood-color="#132238" flood-opacity="0.22" />
          </filter>
          <marker id="bp-arrow-head" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
            <path d="M 1 1.5 L 8.5 5 L 1 8.5 z" fill="context-stroke" opacity="0.8" />
          </marker>
          <clipPath id="bp-plot-clip">
            <rect :x="PAD_L" :y="PAD_T" :width="W - PAD_L - PAD_R" :height="H - PAD_T - PAD_B" />
          </clipPath>
        </defs>
        <rect :width="W" :height="H" fill="url(#bp-grid)" />

        <!-- Concentric Evolution Range Rings Radiating from Baseline Anchor -->
        <g clip-path="url(#bp-plot-clip)" fill="none" stroke="#6f8eb0" stroke-opacity="0.2" stroke-dasharray="3 5">
          <circle :cx="baselinePoint.px" :cy="baselinePoint.py" r="78" />
          <circle :cx="baselinePoint.px" :cy="baselinePoint.py" r="156" />
          <circle :cx="baselinePoint.px" :cy="baselinePoint.py" r="234" />
        </g>

        <!-- Axes -->
        <line :x1="PAD_L" :y1="H - PAD_B" :x2="W - PAD_R" :y2="H - PAD_B" stroke="#132238" stroke-width="1.6" />
        <line :x1="PAD_L" :y1="PAD_T" :x2="PAD_L" :y2="H - PAD_B" stroke="#132238" stroke-width="1.6" />
        <text :x="(PAD_L + W - PAD_R) / 2" :y="H - 10" text-anchor="middle" font-size="12" fill="#324c6b" font-weight="600">
          {{ axisSpec.xLabel }}
        </text>
        <text x="20" :y="(PAD_T + H - PAD_B) / 2" text-anchor="middle" font-size="12" fill="#324c6b" font-weight="600" :transform="`rotate(-90 20 ${(PAD_T + H - PAD_B) / 2})`">
          {{ axisSpec.yLabel }}
        </text>

        <!-- Target GO Zone (top-right quadrant) -->
        <rect
          :x="targetBox.x"
          :y="targetBox.y"
          :width="targetBox.w"
          :height="targetBox.h"
          rx="5"
          fill="#daf3e4"
          fill-opacity="0.64"
        />
        <rect
          :x="targetBox.x"
          :y="targetBox.y"
          :width="targetBox.w"
          :height="targetBox.h"
          rx="5"
          fill="url(#bp-target-hatch)"
          stroke="#1d7a46"
          stroke-width="1.6"
          stroke-dasharray="6 3"
        />
        <text :x="targetBox.x + 10" :y="targetBox.y + 16" text-anchor="start" font-size="11" fill="#166534" font-weight="700" class="mono">
          GO TARGET ZONE
        </text>
        <g v-if="effectiveMode === 'oos'" pointer-events="none">
          <line :x1="targetBox.x" :y1="PAD_T" :x2="targetBox.x" :y2="H - PAD_B" stroke="#1d7a46" stroke-width="1" stroke-dasharray="3 4" opacity="0.55" />
          <text :x="targetBox.x + 5" :y="H - PAD_B - 6" font-size="10" fill="#166534" font-weight="600" class="mono">0元盈亏线</text>
          <text :x="W - PAD_R - 6" :y="targetBox.y + targetBox.h - 5" text-anchor="end" font-size="10" fill="#166534" font-weight="600" class="mono">回撤门槛 ≤12%</text>
        </g>

        <!-- Historical Failure Reef (bottom-left) -->
        <rect
          :x="PAD_L + 10"
          :y="H - PAD_B - 86"
          width="244"
          height="78"
          rx="5"
          fill="#f8e1df"
          fill-opacity="0.64"
          stroke="#c85a50"
          stroke-dasharray="3 3"
        />
        <text :x="PAD_L + 20" :y="H - PAD_B - 68" font-size="11" fill="#9b2c2c" font-weight="700">
          已证伪暗礁（{{ failureMemoriesCount }} 条失败记忆）
        </text>
        <g fill="#b04239" opacity="0.75">
          <circle v-for="(pt, idx) in reefDots" :key="idx" :cx="pt.x" :cy="pt.y" r="3.4" />
        </g>

        <!-- Interactive Precision Crosshair Cursor -->
        <g v-if="cursorPt" pointer-events="none">
          <line :x1="cursorPt.x" :y1="PAD_T" :x2="cursorPt.x" :y2="H - PAD_B" stroke="#0f4c81" stroke-width="0.9" stroke-dasharray="3 3" opacity="0.55" />
          <line :x1="PAD_L" :y1="cursorPt.y" :x2="W - PAD_R" :y2="cursorPt.y" stroke="#0f4c81" stroke-width="0.9" stroke-dasharray="3 3" opacity="0.55" />
          <circle :cx="cursorPt.x" :cy="cursorPt.y" r="3.2" fill="none" stroke="#0f4c81" stroke-width="1.2" />
        </g>

        <!-- Baseline Anchor -->
        <circle
          v-if="!reduceMotion"
          :cx="baselinePoint.px"
          :cy="baselinePoint.py"
          r="9"
          fill="none"
          stroke="#132238"
          stroke-width="1.2"
          class="bp-anchor-pulse"
        />
        <circle :cx="baselinePoint.px" :cy="baselinePoint.py" r="8" fill="#ffffff" stroke="#132238" stroke-width="2.5" />
        <text :x="baselinePoint.px" :y="baselinePoint.py + 22" text-anchor="middle" font-size="11.5" fill="#132238" font-weight="700">
          {{ axisSpec.baselineName }}
        </text>

        <!-- Evolution Vectors & Candidate Waypoints -->
        <g
          v-for="pt in plottedCandidates"
          :key="pt.id"
          class="svg-hit"
          :opacity="hoveredId && hoveredId !== pt.id && selectedCandidateId !== pt.id ? 0.34 : 1"
          @mouseenter="hoveredId = pt.id"
          @mouseleave="hoveredId = ''"
          @click="emit('select-candidate', pt.id)"
        >
          <line
            :x1="baselinePoint.px"
            :y1="baselinePoint.py"
            :x2="pt.arrowEndX"
            :y2="pt.arrowEndY"
            :stroke="pt.color"
            :stroke-width="selectedCandidateId === pt.id ? 2.5 : 1.75"
            stroke-dasharray="5 3"
            marker-end="url(#bp-arrow-head)"
            :class="{ 'bp-vector-flow': !reduceMotion }"
          />
          <!-- Dual Counter-Rotating Precision Reticle on Selected Waypoint -->
          <template v-if="selectedCandidateId === pt.id">
            <circle
              :cx="pt.px"
              :cy="pt.py"
              r="16"
              fill="none"
              :stroke="pt.color"
              stroke-width="1.4"
              stroke-dasharray="4 3"
              :class="{ 'bp-reticle-spin': !reduceMotion }"
            />
            <circle
              :cx="pt.px"
              :cy="pt.py"
              r="21"
              fill="none"
              :stroke="pt.color"
              stroke-width="1"
              stroke-opacity="0.45"
              stroke-dasharray="2 9"
              :class="{ 'bp-reticle-counter': !reduceMotion }"
            />
          </template>
          <circle
            v-if="pt.shadowRole"
            :cx="pt.px"
            :cy="pt.py"
            r="16"
            fill="none"
            stroke="#c28c14"
            stroke-width="2"
            stroke-dasharray="4 2"
          />
          <circle
            v-if="pt.robustLabel === 'ROBUST'"
            :cx="pt.px"
            :cy="pt.py"
            r="13.5"
            fill="none"
            stroke="#166534"
            stroke-width="1.6"
            stroke-opacity="0.72"
          />
          <circle
            :cx="pt.px"
            :cy="pt.py"
            :r="selectedCandidateId === pt.id ? 10.5 : 8.5"
            :fill="pt.color"
            :fill-opacity="pt.robustLabel === 'FRAGILE' ? 0.55 : 1"
            stroke="#ffffff"
            stroke-width="2"
            filter="url(#bp-dot-shadow)"
          />
          <text
            :x="pt.px"
            :y="pt.py - 16"
            text-anchor="middle"
            font-size="11.5"
            :fill="pt.shadowRole ? '#7c5404' : pt.color"
            font-weight="700"
            paint-order="stroke"
            stroke="#f3f6fa"
            stroke-width="3.8"
            stroke-linejoin="round"
          >
            {{ pt.shadowRole ? `★${pt.shadowRole === 'primary' ? '影子主线' : '影子挑战'} · ` : '' }}{{ pt.shortName }} ({{ pt.verdict }})
          </text>
          <text
            :x="pt.px"
            :y="pt.py + 23"
            text-anchor="middle"
            font-size="10.5"
            fill="#324c6b"
            class="mono"
            paint-order="stroke"
            stroke="#f3f6fa"
            stroke-width="3.2"
            stroke-linejoin="round"
          >
            {{ pt.coordText }}
          </text>
        </g>

        <text v-if="!plottedCandidates.length" :x="W / 2 + 20" :y="H / 2" text-anchor="middle" font-size="13.5" fill="#486280" font-weight="600">
          尚无已评估航点 · 启动多轮实验或导入外部提案后将自动绘制演化向量
        </text>
      </svg>
    </div>

    <!-- Bottom Coordinate Telemetry Readout -->
    <div class="bp-footer">
      <span class="bp-sub">同心虚线环 = 相对基线演进半径 · 金色虚环 ★ = 方案1影子锁定 · 绿色外环 = ROBUST · 半透明 = FRAGILE</span>
      <span class="bp-cursor-readout mono">
        {{ cursorReadout }}
      </span>
    </div>
  </section>
</template>

<script setup>
import { computed, inject, ref } from 'vue'
import { candidateModelHaystack, resolveModelStyle } from '../studioModelPalette.js'

const props = defineProps({
  quest: { type: Object, required: true },
  candidates: { type: Array, default: () => [] },
  memories: { type: Array, default: () => [] },
  shadowTracks: { type: Array, default: () => [] },
  selectedCandidateId: { type: String, default: '' },
})
const emit = defineEmits(['select-candidate'])

const reduceMotion = inject('workspaceReduceMotion', ref(false))
const svgRef = ref(null)
const hoveredId = ref('')
const cursorPt = ref(null)
const hasOosData = computed(() => props.candidates.some((c) => c.evaluation?.oos_validation?.status === 'ok'))
const viewMode = ref('oos')
const effectiveMode = computed(() => (hasOosData.value && props.quest?.domain === 'strategy' ? viewMode.value : 'main'))

const W = 1080
const H = 420
const PAD_L = 68
const PAD_R = 28
const PAD_T = 24
const PAD_B = 44

const failureMemoriesCount = computed(() => props.memories.filter((m) => m.kind === 'failure').length)

const axisSpec = computed(() => {
  const d = props.quest?.domain
  if (d === 'network') {
    return {
      xLabel: '成本裕度（左超支 → 右更省成本）',
      yLabel: '延迟裕度（下慢 → 上更快）',
      subtitle: 'X = 成本裕度 · Y = 延迟裕度',
      baselineName: 'SLA 边界锚点',
    }
  }
  if (d === 'math') {
    return {
      xLabel: '有效检验覆盖率',
      yLabel: '不等式安全余量 / 评分',
      subtitle: 'X = 覆盖率 · Y = 数值存活余量',
      baselineName: '命题临界线',
    }
  }
  if (d === 'learning') {
    return {
      xLabel: '跨界结构完整度',
      yLabel: '检验评分',
      subtitle: 'X = 同构完整度 · Y = 验收分',
      baselineName: '及格基线',
    }
  }
  if (effectiveMode.value === 'oos') {
    return {
      xLabel: '拟合窗外 1.5x 成本净利（元 · 2020-09..2024-07，左亏 → 右赚）',
      yLabel: '窗外回撤控制（越靠上回撤越小 · 门槛 ≤12%）',
      subtitle: 'v3 拟合窗外视角（动态标尺审计）· X = 窗外 1.5x 净利 · Y = 最大回撤控制',
      baselineName: '基线 e2a2b1c (-13.7k)',
    }
  }
  return {
    xLabel: '胜率 Win Rate（左低 → 右高）',
    yLabel: '实现盈亏比 Payoff',
    subtitle: '25个月主窗 · X = 胜率 · Y = 实现盈亏比',
    baselineName: '基线 e2a2b1c',
  }
})

const mapX = (norm) => Math.round(PAD_L + Math.max(0.05, Math.min(0.95, norm)) * (W - PAD_L - PAD_R))
const mapY = (norm) => Math.round((H - PAD_B) - Math.max(0.06, Math.min(0.94, norm)) * (H - PAD_T - PAD_B))

const targetBox = computed(() => {
  if (effectiveMode.value === 'oos') {
    // OOS x in [-15000, +23000], zero at norm = 15000 / 38000 ≈ 0.395; dd in [22%, 2%], 12% at norm = 0.50
    const x = mapX(15000 / 38000)
    const y = PAD_T + 4
    const yBottom = mapY(0.5)
    return { x, y, w: W - PAD_R - x, h: Math.max(40, yBottom - y) }
  }
  const x = mapX(0.5)
  const y = PAD_T + 4
  return { x, y, w: W - PAD_R - x, h: Math.round((H - PAD_T - PAD_B) * 0.54) }
})

const reefDots = computed(() => {
  const count = Math.min(12, Math.max(3, failureMemoriesCount.value))
  const dots = []
  for (let i = 0; i < count; i += 1) {
    const col = i % 6
    const row = Math.floor(i / 6)
    dots.push({
      x: PAD_L + 30 + col * 38 + (row % 2) * 14,
      y: H - PAD_B - 44 + row * 22 + ((i * 7) % 9) - 4,
    })
  }
  return dots
})

const colorForCandidate = (cand) => {
  if (cand.verdict === 'FAIL_CLOSED') return '#b83c32'
  if (cand.verdict === 'NO_EFFECT') return '#687b91'
  return resolveModelStyle(candidateModelHaystack(cand)).color
}

const baselinePoint = computed(() => {
  if (effectiveMode.value === 'oos') {
    const sample = props.candidates.find((c) => c.evaluation?.oos_validation?.status === 'ok')
    const baseNet = Number(sample?.evaluation?.oos_validation?.baseline_net_pnl ?? -13736)
    const nx = Math.min(0.92, Math.max(0.08, (baseNet + 15000) / 38000))
    return { px: mapX(nx), py: mapY(0.28) }
  }
  const sample = props.candidates.find((c) => c.evaluation?.baseline_metrics)
  const b = sample?.evaluation?.baseline_metrics || {}
  if (props.quest?.domain === 'strategy' && typeof b.win_rate === 'number') {
    const nx = Math.min(0.88, Math.max(0.18, (b.win_rate - 0.30) / 0.44))
    const ny = Math.min(0.86, Math.max(0.16, ((b.realized_payoff || 0.8) - 0.30) / 1.65))
    return { px: mapX(nx), py: mapY(ny) }
  }
  return { px: mapX(0.40), py: mapY(0.34) }
})

const shadowRoleById = computed(() => {
  const map = {}
  for (const track of props.shadowTracks || []) {
    if (track?.status !== 'active') continue
    for (const e of track.entries || []) {
      if (e?.candidate_id && !map[e.candidate_id]) map[e.candidate_id] = e.role || 'tracked'
    }
  }
  return map
})

const plottedCandidates = computed(() => {
  const points = props.candidates.map((cand) => {
    const ev = cand.evaluation || {}
    const m = ev.metrics || {}
    const inc = ev.increment || {}
    const oos = ev.oos_validation
    const rob = cand.robustness_audit?.label || ''
    let nx = 0.5
    let ny = 0.5
    let coordText = `评分 ${Number(cand.score || 0).toFixed(1)}`

    if (effectiveMode.value === 'oos' && oos && oos.status === 'ok') {
      const s15 = Number(oos.stress_1_5x_net_pnl || 0)
      const dd = Number(oos.max_drawdown || 0.15)
      nx = Math.min(0.94, Math.max(0.08, (s15 + 15000) / 38000))
      ny = Math.min(0.92, Math.max(0.10, (0.22 - dd) / 0.20))
      const sign = s15 >= 0 ? '+' : ''
      coordText = `窗外1.5x ${sign}${Math.round(s15)} · DD ${(dd * 100).toFixed(1)}%${rob ? ` · ${rob}` : ''}`
    } else if (props.quest?.domain === 'strategy' && typeof m.win_rate === 'number') {
      nx = Math.min(0.92, Math.max(0.14, (m.win_rate - 0.30) / 0.44))
      ny = Math.min(0.90, Math.max(0.14, ((m.realized_payoff || 0.4) - 0.30) / 1.65))
      if (cand.verdict === 'GO') {
        nx = Math.max(nx, 0.58)
        ny = Math.max(ny, 0.58)
      } else if (cand.verdict === 'FAIL_CLOSED') {
        nx = Math.min(nx, 0.44)
        ny = Math.min(ny, 0.24)
      }
      coordText = `胜率 ${Math.round(m.win_rate * 100)}% · R ${(m.realized_payoff || 0).toFixed(2)}${rob ? ` · ${rob}` : ''}`
    } else if (props.quest?.domain === 'network' && typeof m.total_cost === 'number') {
      nx = Math.min(0.92, Math.max(0.14, 0.5 + (inc.cost_headroom || 0) / 140))
      ny = Math.min(0.90, Math.max(0.14, 0.5 + (inc.latency_headroom_ms || 0) / 40))
      coordText = `${m.worst_latency_ms}ms · ¥${m.total_cost}`
    } else {
      const scoreNorm = (Number(cand.score || 0) + 100) / 300
      nx = Math.min(0.90, Math.max(0.16, scoreNorm))
      ny = Math.min(0.88, Math.max(0.16, cand.verdict === 'GO' ? 0.78 : cand.verdict === 'RE_ESTIMATE' ? 0.56 : 0.24))
    }

    return {
      id: cand.candidate_id,
      verdict: cand.verdict,
      robustLabel: rob,
      shadowRole: shadowRoleById.value[cand.candidate_id] || '',
      shortName: cand.name.length > 13 ? `${cand.name.slice(0, 12).replace(/[：:·\s]+$/, '')}…` : cand.name,
      px: Math.max(PAD_L + 84, Math.min(W - PAD_R - 96, mapX(nx))),
      py: Math.max(PAD_T + 48, Math.min(H - PAD_B - 30, mapY(ny))),
      color: colorForCandidate(cand),
      coordText,
    }
  })

  const obstacles = [{ px: baselinePoint.value.px, py: baselinePoint.value.py }]
  const minX = PAD_L + 84
  const maxX = W - PAD_R - 96
  const minY = PAD_T + 48
  const maxY = H - PAD_B - 30
  const collides = (px, py) => obstacles.some((o) => Math.abs(px - o.px) < 164 && Math.abs(py - o.py) < 46)

  for (const pt of points) {
    if (collides(pt.px, pt.py)) {
      const candidatesPos = [
        [pt.px, pt.py + 50],
        [pt.px, pt.py - 50],
        [pt.px + 150, pt.py],
        [pt.px - 150, pt.py],
        [pt.px + 130, pt.py - 48],
        [pt.px - 130, pt.py + 48],
        [pt.px + 130, pt.py + 48],
        [pt.px - 130, pt.py - 48],
        [pt.px, pt.py + 96],
        [pt.px, pt.py - 96],
        [pt.px - 220, pt.py + 48],
        [pt.px - 220, pt.py - 48],
      ]
      for (const [cx, cy] of candidatesPos) {
        const clampedX = Math.max(minX, Math.min(maxX, cx))
        const clampedY = Math.max(minY, Math.min(maxY, cy))
        if (!collides(clampedX, clampedY)) {
          pt.px = clampedX
          pt.py = clampedY
          break
        }
      }
    }
    obstacles.push({ px: pt.px, py: pt.py })

    // Shorten vector endpoint cleanly to stop just outside waypoint circle
    const dx = pt.px - baselinePoint.value.px
    const dy = pt.py - baselinePoint.value.py
    const dist = Math.hypot(dx, dy) || 1
    const stopGap = 14
    pt.arrowEndX = dist > stopGap + 4 ? Math.round(pt.px - (dx / dist) * stopGap) : pt.px
    pt.arrowEndY = dist > stopGap + 4 ? Math.round(pt.py - (dy / dist) * stopGap) : pt.py
  }
  return points
})

const onSvgMove = (event) => {
  const el = svgRef.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  if (!rect.width || !rect.height) return
  const x = ((event.clientX - rect.left) / rect.width) * W
  const y = ((event.clientY - rect.top) / rect.height) * H
  if (x >= PAD_L && x <= W - PAD_R && y >= PAD_T && y <= H - PAD_B) {
    cursorPt.value = { x: Math.round(x), y: Math.round(y) }
  } else {
    cursorPt.value = null
  }
}

const cursorReadout = computed(() => {
  if (!cursorPt.value) {
    const sel = plottedCandidates.value.find((p) => p.id === (hoveredId.value || props.selectedCandidateId))
    return sel ? `LOCKED: ${sel.shortName} · ${sel.coordText}` : 'CURSOR READY · 悬停坐标面测距'
  }
  const nx = (cursorPt.value.x - PAD_L) / (W - PAD_L - PAD_R)
  const ny = ((H - PAD_B) - cursorPt.value.y) / (H - PAD_T - PAD_B)
  if (effectiveMode.value === 'oos') {
    const net = Math.round(-15000 + nx * 38000)
    const dd = Math.max(0, (0.22 - ny * 0.20) * 100).toFixed(1)
    return `XY 准星 · 窗外1.5x ${net >= 0 ? '+' : ''}${net} · 回撤 ${dd}%`
  }
  if (props.quest?.domain === 'strategy') {
    const wr = Math.round((0.30 + nx * 0.44) * 100)
    const r = (0.30 + ny * 1.65).toFixed(2)
    return `XY 准星 · 胜率 ${Math.min(100, Math.max(0, wr))}% · 盈亏比 ${r}`
  }
  return `XY 准星 · X ${(nx * 100).toFixed(0)}% · Y ${(ny * 100).toFixed(0)}%`
})
</script>

<style scoped>
.bp-instrument {
  background: #f3f6fa;
  border: 1px solid #96acc4;
  border-radius: 0 0 10px 10px;
  color: #132238;
  padding: 12px 14px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.78), 0 10px 26px -18px rgba(19, 34, 56, 0.24);
}
.bp-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid #bdd0e3;
}
.bp-title-wrap { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.bp-tag {
  font: 11.5px var(--mono);
  font-weight: 700;
  color: #0f4c81;
  background: #e2edf8;
  border: 1px solid #a4c1df;
  border-radius: 5px;
  padding: 2px 9px;
  letter-spacing: .05em;
}
.bp-sub { font-size: 12px; color: #46617e; }
.bp-pills { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 11.5px; font-weight: 600; }
.bp-view-toggle { display: inline-flex; padding: 2px; border: 1px solid #8fa7c2; border-radius: 6px; background: #e6edf5; }
.bp-view-btn { border: 0; background: transparent; color: #2b4462; padding: 2px 9px; border-radius: 4px; font-size: 11.5px; font-weight: 600; cursor: pointer; }
.bp-view-btn.is-active { background: #132238; color: #f6f9fc; }
.bp-pill { padding: 2px 9px; border: 1px solid; border-radius: 999px; }
.bp-pill--go { background: #dff5e6; border-color: #1d7a46; color: #166534; }
.bp-pill--reef { background: #f9e3e1; border-color: #c85a50; color: #9b2c2c; }
.bp-canvas-wrap { width: 100%; overflow-x: auto; }
.bp-svg { display: block; width: 100%; min-width: 720px; height: auto; cursor: crosshair; }
.svg-hit { cursor: pointer; transition: opacity 180ms ease; }
.mono { font-family: var(--mono); }

.bp-vector-flow { animation: bpDash 2.8s linear infinite; }
.bp-reticle-spin {
  transform-box: fill-box;
  transform-origin: center;
  animation: bpSpin 12s linear infinite;
}
.bp-reticle-counter {
  transform-box: fill-box;
  transform-origin: center;
  animation: bpSpinReverse 18s linear infinite;
}
.bp-anchor-pulse {
  transform-box: fill-box;
  transform-origin: center;
  animation: bpPulse 3.2s ease-out infinite;
}

@keyframes bpDash {
  from { stroke-dashoffset: 32; }
  to { stroke-dashoffset: 0; }
}
@keyframes bpSpin {
  to { transform: rotate(360deg); }
}
@keyframes bpSpinReverse {
  to { transform: rotate(-360deg); }
}
@keyframes bpPulse {
  0% { transform: scale(1); opacity: 0.55; }
  100% { transform: scale(2.15); opacity: 0; }
}

.bp-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 7px;
  border-top: 1px solid #c9d8e8;
}
.bp-cursor-readout {
  font-size: 11.5px;
  font-weight: 600;
  color: #0f4c81;
  background: #e6eff9;
  border: 1px solid #b1c9e2;
  border-radius: 999px;
  padding: 2px 10px;
}
</style>
