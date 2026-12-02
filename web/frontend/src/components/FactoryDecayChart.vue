<template>
  <div class="fdc-root">
    <div class="fdc-hud">
      <span class="fdc-title">ICU 三阶段衰减监护走廊（素颜 → 精调 → 封存盲测 · 红线 ≤ 35%）</span>
      <span v-if="selectedItem" class="fdc-status" :class="statusTone">
        {{ statusSummary }}
      </span>
    </div>

    <div v-if="selectedItem && stage1Sh !== null" class="fdc-frame">
      <svg :viewBox="`0 0 ${W} ${H}`" class="fdc-svg" role="img" aria-label="三阶段夏普衰减安全走廊图">
        <!-- Safe Decay Corridor (Stage 2 -> Stage 3 <= 35% decay; if Stage 2 not recorded yet, project from Stage 1) -->
        <polygon
          :points="corridorPoly"
          fill="var(--c-go-bg, rgba(16,185,129,0.14))"
        />
        <line
          :x1="xs[1]"
          :x2="xs[2]"
          :y1="ySh(anchorRef)"
          :y2="ySh(safeFloor)"
          stroke="var(--c-go, #10b981)"
          stroke-dasharray="4 3"
          stroke-width="1.4"
        />
        <text :x="xs[2] - 8" :y="ySh(safeFloor) + 15" text-anchor="end" class="fdc-safe-lbl">
          35% 衰减安全下界 (Sh ≥ {{ safeFloor.toFixed(2) }})
        </text>

        <!-- Hard Blind Floor (Sh = 0.45) -->
        <line
          :x1="PL"
          :x2="W - PR"
          :y1="ySh(0.45)"
          :y2="ySh(0.45)"
          stroke="var(--c-err, #ef4444)"
          stroke-opacity="0.55"
          stroke-dasharray="3 3"
          stroke-width="1.1"
        />
        <text :x="PL + 6" :y="ySh(0.45) - 5" class="fdc-floor-lbl">封存盲测硬底线 Sh = 0.45</text>

        <!-- Vertical Stage Pillars -->
        <g v-for="(lbl, idx) in stageLabels" :key="`sp-${idx}`">
          <line :x1="xs[idx]" :x2="xs[idx]" :y1="PT" :y2="PT + PH" stroke="var(--c-grid, rgba(148,163,184,0.18))" stroke-width="1.4" />
          <text :x="xs[idx]" :y="H - 12" text-anchor="middle" class="fdc-stage-lbl">{{ lbl }}</text>
        </g>

        <!-- Horizontal Sharpe Grid -->
        <g v-for="(tk, i) in yTicks" :key="`yt-${i}`">
          <line :x1="PL" :x2="W - PR" :y1="tk.y" :y2="tk.y" stroke="var(--c-grid, rgba(148,163,184,0.12))" />
          <text :x="PL - 8" :y="tk.y + 4" text-anchor="end" class="fdc-axis">{{ tk.label }}</text>
        </g>

        <!-- Other Candidates (faint context lines) -->
        <g v-for="other in otherPaths" :key="other.id" class="fdc-other" @click="emit('select', other.id)">
          <polyline v-if="other.pts" :points="other.pts" fill="none" stroke="var(--c-txt-dim, #64748b)" stroke-width="1.4" />
          <circle :cx="xs[0]" :cy="other.y1" r="3.5" fill="var(--c-txt-dim, #64748b)" />
        </g>

        <!-- Selected Candidate Trajectory -->
        <polyline
          v-if="selectedSolidPts"
          :points="selectedSolidPts"
          fill="none"
          :stroke="selectedColor"
          stroke-width="3"
          stroke-linejoin="round"
        />
        <line
          v-if="selectedProjected"
          :x1="selectedProjected.x1"
          :y1="selectedProjected.y1"
          :x2="selectedProjected.x2"
          :y2="selectedProjected.y2"
          stroke="var(--c-txt-dim, #64748b)"
          stroke-dasharray="4 4"
          stroke-width="1.6"
        />

        <!-- Stage 1 Dot -->
        <circle :cx="xs[0]" :cy="ySh(stage1Sh)" r="6" :fill="selectedColor" stroke="var(--c-bg-panel, #0c1220)" stroke-width="2" />
        <text :x="xs[0]" :y="ySh(stage1Sh) - 11" text-anchor="middle" class="fdc-val-lbl">{{ stage1Sh.toFixed(2) }}</text>

        <!-- Stage 2 Dot -->
        <g v-if="stage2Sh !== null">
          <circle :cx="xs[1]" :cy="ySh(stage2Sh)" r="6" :fill="selectedColor" stroke="var(--c-bg-panel, #0c1220)" stroke-width="2" />
          <text :x="xs[1]" :y="ySh(stage2Sh) - 11" text-anchor="middle" class="fdc-val-lbl">{{ stage2Sh.toFixed(2) }}</text>
        </g>
        <g v-else>
          <circle :cx="xs[1]" :cy="ySh(stage1Sh)" r="5" fill="var(--c-bg-panel, #0c1220)" stroke="var(--c-txt-dim, #64748b)" stroke-width="1.6" stroke-dasharray="2 2" />
          <text :x="xs[1]" :y="ySh(stage1Sh) - 11" text-anchor="middle" class="fdc-axis">待录入精调</text>
        </g>

        <!-- Stage 3 Dot -->
        <g v-if="stage3Sh !== null">
          <circle :cx="xs[2]" :cy="ySh(stage3Sh)" r="6.5" :fill="selectedColor" stroke="var(--c-bg-panel, #0c1220)" stroke-width="2" />
          <text :x="xs[2]" :y="ySh(stage3Sh) - 11" text-anchor="middle" class="fdc-val-lbl" :fill="selectedColor">{{ stage3Sh.toFixed(2) }}</text>
        </g>
        <g v-else>
          <circle :cx="xs[2]" :cy="ySh(safeFloor)" r="5" fill="var(--c-bg-panel, #0c1220)" stroke="var(--c-go, #10b981)" stroke-width="1.6" stroke-dasharray="2 2" />
          <text :x="xs[2]" :y="ySh(safeFloor) - 11" text-anchor="middle" class="fdc-axis">🔒 待盲测 (0/1)</text>
        </g>
      </svg>
    </div>

    <div v-else class="fdc-empty">
      选中策略尚无素颜夏普值；请先点击顶部 <strong>↻ 补算日收益</strong>。
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  selectedId: { type: String, default: '' },
})
const emit = defineEmits(['select'])

const W = 720
const H = 310
const PL = 54
const PR = 34
const PT = 28
const PB = 42
const PW = W - PL - PR
const PH = H - PT - PB
const xs = [PL + 32, PL + PW * 0.5, W - PR - 32]
const stageLabels = ['阶段 1 · Phoenix 素颜', '阶段 2 · 9950 寻优精调', '阶段 3 · 封存池单次盲测']

const selectedItem = computed(() => (props.items || []).find((x) => x.candidate_id === props.selectedId) || props.items?.[0] || null)
const toNum = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)

const stage1Sh = computed(() => toNum(selectedItem.value?.stage1_raw?.sharpe))
const stage2Sh = computed(() => toNum(selectedItem.value?.stage2_optimized?.sharpe))
const stage3Sh = computed(() => toNum(selectedItem.value?.stage3_blind?.sharpe))
const anchorRef = computed(() => stage2Sh.value ?? stage1Sh.value ?? 0.8)
const safeFloor = computed(() => Math.max(0.45, +(anchorRef.value * 0.65).toFixed(2)))

const yBounds = computed(() => {
  const vals = [0.35, 1.15, safeFloor.value]
  for (const it of props.items || []) {
    if (toNum(it.stage1_raw?.sharpe) !== null) vals.push(it.stage1_raw.sharpe)
    if (toNum(it.stage2_optimized?.sharpe) !== null) vals.push(it.stage2_optimized.sharpe)
    if (toNum(it.stage3_blind?.sharpe) !== null) vals.push(it.stage3_blind.sharpe)
  }
  const mn = Math.max(0, Math.min(...vals) - 0.12)
  const mx = Math.max(...vals) + 0.18
  return { mn, mx: Math.max(mn + 0.6, mx) }
})

const ySh = (v) => {
  const { mn, mx } = yBounds.value
  return PT + PH - ((v - mn) / Math.max(1e-6, mx - mn)) * PH
}

const corridorPoly = computed(() => {
  const top = Math.min(yBounds.value.mx, anchorRef.value * 1.08)
  return `${xs[1]},${ySh(anchorRef.value).toFixed(1)} ${xs[2]},${ySh(top).toFixed(1)} ${xs[2]},${ySh(safeFloor.value).toFixed(1)}`
})

const worstDecay = computed(() => toNum(selectedItem.value?.decay?.worst_decay))
const isRejected = computed(() => selectedItem.value?.lifecycle_stage === 'DECAY_REJECTED' || selectedItem.value?.contaminated)

const selectedColor = computed(() => {
  if (isRejected.value) return 'var(--c-err, #ef4444)'
  if (stage3Sh.value !== null) return 'var(--c-go, #10b981)'
  return 'var(--c-accent, #38bdf8)'
})

const statusTone = computed(() => {
  if (isRejected.value) return 'is-err'
  if (stage3Sh.value !== null) return 'is-go'
  return 'is-info'
})

const statusSummary = computed(() => {
  if (!selectedItem.value) return ''
  if (selectedItem.value.contaminated) return '⚠ 已覆写污染 · 禁止晋升实盘'
  if (stage3Sh.value !== null && worstDecay.value !== null) {
    const pct = `${(worstDecay.value * 100).toFixed(1)}%`
    return isRejected.value ? `✕ 盲测衰减 ${pct} 跌穿安全走廊` : `✓ 盲测衰减 ${pct} · 安全走廊内准模拟/实盘`
  }
  if (stage2Sh.value !== null) return `已录入精调 Sh ${stage2Sh.value.toFixed(2)} · 封存池未拆封 (0/1)`
  return `当前处于素颜阶段 · 下一步经 9950 精调后进入盲测安全走廊`
})

const selectedSolidPts = computed(() => {
  if (stage1Sh.value === null) return ''
  const pts = [`${xs[0]},${ySh(stage1Sh.value).toFixed(1)}`]
  if (stage2Sh.value !== null) {
    pts.push(`${xs[1]},${ySh(stage2Sh.value).toFixed(1)}`)
    if (stage3Sh.value !== null) {
      pts.push(`${xs[2]},${ySh(stage3Sh.value).toFixed(1)}`)
    }
  } else if (stage3Sh.value !== null) {
    pts.push(`${xs[2]},${ySh(stage3Sh.value).toFixed(1)}`)
  }
  return pts.length >= 2 ? pts.join(' ') : ''
})

const selectedProjected = computed(() => {
  if (stage1Sh.value === null || stage3Sh.value !== null) return null
  if (stage2Sh.value !== null) {
    return { x1: xs[1], y1: ySh(stage2Sh.value), x2: xs[2], y2: ySh(safeFloor.value) }
  }
  return { x1: xs[0], y1: ySh(stage1Sh.value), x2: xs[1], y2: ySh(stage1Sh.value) }
})

const otherPaths = computed(() =>
  (props.items || [])
    .filter((it) => it.candidate_id !== selectedItem.value?.candidate_id && toNum(it.stage1_raw?.sharpe) !== null)
    .map((it) => {
      const s1 = it.stage1_raw.sharpe
      const s2 = toNum(it.stage2_optimized?.sharpe)
      const s3 = toNum(it.stage3_blind?.sharpe)
      const pts = [`${xs[0]},${ySh(s1).toFixed(1)}`]
      if (s2 !== null) pts.push(`${xs[1]},${ySh(s2).toFixed(1)}`)
      if (s3 !== null) pts.push(`${xs[2]},${ySh(s3).toFixed(1)}`)
      return { id: it.candidate_id, y1: ySh(s1), pts: pts.length >= 2 ? pts.join(' ') : '' }
    }),
)

const yTicks = computed(() => {
  const { mn, mx } = yBounds.value
  return [0, 1, 2, 3].map((k) => {
    const v = mn + ((mx - mn) * k) / 3
    return { y: ySh(v), label: v.toFixed(2) }
  })
})
</script>

<style scoped>
.fdc-root { display: flex; flex-direction: column; gap: 8px; }
.fdc-hud {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 8px 11px; background: var(--c-bg-elev, #121b2e); border: 1px solid var(--c-line, #1e2d47);
  border-radius: 8px; font-size: 12px;
}
.fdc-title { font-weight: 700; color: var(--c-txt-main, #f1f5f9); }
.fdc-status { font: 700 11.5px var(--mono); }
.fdc-status.is-go { color: var(--c-go, #10b981); }
.fdc-status.is-err { color: var(--c-err, #ef4444); }
.fdc-status.is-info { color: var(--c-accent, #38bdf8); }
.fdc-frame {
  width: 100%; background: var(--c-bg-panel, #0c1220);
  border: 1px solid var(--c-line, #1e2d47); border-radius: 8px; overflow: hidden;
}
.fdc-svg { width: 100%; height: auto; display: block; user-select: none; }
.fdc-safe-lbl { font: 700 11px var(--mono); fill: var(--c-go, #10b981); }
.fdc-floor-lbl { font: 700 10.5px var(--mono); fill: var(--c-err, #ef4444); }
.fdc-stage-lbl { font: 600 11.5px var(--mono); fill: var(--c-txt-sub, #94a3b8); }
.fdc-axis { font: 11px var(--mono); fill: var(--c-txt-dim, #64748b); }
.fdc-val-lbl { font: 700 12px var(--mono); fill: var(--c-txt-main, #f1f5f9); }
.fdc-other { opacity: 0.35; cursor: pointer; }
.fdc-other:hover { opacity: 0.75; }
.fdc-empty {
  padding: 28px 18px; text-align: center; font-size: 12.5px; color: var(--c-txt-sub, #94a3b8);
  background: var(--c-bg-elev, #121b2e); border: 1px dashed var(--c-line-strong, #2d4266); border-radius: 8px;
}
</style>
