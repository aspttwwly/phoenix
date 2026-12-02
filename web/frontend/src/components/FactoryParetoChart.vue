<template>
  <div class="fpc-root">
    <div class="fpc-hud">
      <span class="fpc-title">W&amp;B 风险-收益帕累托靶场（点击任意策略点联动右栏）</span>
      <span v-if="baseline" class="fpc-target-pill">
        左上高亮区 = 夏普 &gt; {{ fmtNum(baseline.sharpe) }} 且 回撤 ≤ {{ fmtDd(baseline.max_drawdown) }}
      </span>
    </div>

    <div v-if="plottableItems.length" class="fpc-frame">
      <svg :viewBox="`0 0 ${W} ${H}`" class="fpc-svg" role="img" aria-label="策略风险收益帕累托星图">
        <!-- Target Beat Quadrant (Upper-Left: Higher Sharpe + Lower Drawdown) -->
        <rect
          v-if="baseX !== null && baseY !== null"
          :x="PL"
          :y="PT"
          :width="Math.max(4, baseX - PL)"
          :height="Math.max(4, baseY - PT)"
          fill="var(--c-go-bg, rgba(16,185,129,0.14))"
        />
        <text
          v-if="baseX !== null && baseY !== null"
          :x="PL + 10"
          :y="PT + 19"
          class="fpc-quad-lbl"
        >
          ★ 超越在役基线 · 放行靶区
        </text>

        <!-- Horizontal Sharpe Grid -->
        <g v-for="(tk, i) in yTicks" :key="`yt-${i}`">
          <line :x1="PL" :x2="W - PR" :y1="tk.y" :y2="tk.y" stroke="var(--c-grid, rgba(148,163,184,0.14))" />
          <text :x="PL - 8" :y="tk.y + 4" text-anchor="end" class="fpc-axis">{{ tk.label }}</text>
        </g>

        <!-- Vertical MaxDD Grid -->
        <g v-for="(tk, i) in xTicks" :key="`xt-${i}`">
          <line :x1="tk.x" :x2="tk.x" :y1="PT" :y2="PT + PH" stroke="var(--c-grid, rgba(148,163,184,0.14))" />
          <text :x="tk.x" :y="H - 12" text-anchor="middle" class="fpc-axis">{{ tk.label }}</text>
        </g>

        <!-- M600 Baseline Crosshair -->
        <g v-if="baseX !== null && baseY !== null">
          <line :x1="PL" :x2="W - PR" :y1="baseY" :y2="baseY" stroke="var(--c-err, #ef4444)" stroke-dasharray="5 3" stroke-width="1.6" />
          <line :x1="baseX" :x2="baseX" :y1="PT" :y2="PT + PH" stroke="var(--c-err, #ef4444)" stroke-dasharray="5 3" stroke-width="1.2" />
          <rect
            :x="Math.min(W - PR - 124, Math.max(PL + 4, baseX - 62))"
            :y="Math.max(PT + 2, baseY - 12)"
            width="124"
            height="22"
            rx="4"
            fill="var(--c-bg-panel, #0c1220)"
            stroke="var(--c-err, #ef4444)"
            stroke-width="1.2"
          />
          <text
            :x="Math.min(W - PR - 62, Math.max(PL + 66, baseX))"
            :y="Math.max(PT + 17, baseY + 3)"
            text-anchor="middle"
            class="fpc-base-lbl"
          >
            基线 Sh {{ fmtNum(baseline.sharpe) }}
          </text>
        </g>

        <!-- Candidate Stars -->
        <g
          v-for="pt in plottableItems"
          :key="pt.id"
          class="fpc-node"
          @click="emit('select', pt.id)"
        >
          <circle
            v-if="pt.id === selectedId"
            :cx="pt.cx"
            :cy="pt.cy"
            r="15"
            :fill="pt.bg"
            :stroke="pt.color"
            stroke-width="1.6"
          />
          <circle
            :cx="pt.cx"
            :cy="pt.cy"
            :r="pt.id === selectedId ? 7.5 : 5.8"
            :fill="pt.color"
            stroke="var(--c-bg-panel, #0c1220)"
            stroke-width="2"
          />
          <line
            v-if="Math.abs(pt.labelY - (pt.cy + 4)) > 6"
            :x1="pt.cx"
            :y1="pt.cy"
            :x2="pt.labelX - (pt.anchor === 'start' ? 2 : -2)"
            :y2="pt.labelY - 3"
            :stroke="pt.color"
            stroke-opacity="0.45"
            stroke-width="1"
          />
          <text
            :x="pt.labelX"
            :y="pt.labelY"
            :text-anchor="pt.anchor"
            class="fpc-node-lbl"
            :class="{ 'is-sel': pt.id === selectedId }"
          >
            {{ pt.shortLabel }} ({{ pt.metricLabel }})
          </text>
        </g>

        <text :x="W / 2" :y="H - 27" text-anchor="middle" class="fpc-axis-title">
          ← 更稳健 · 最大回撤 MaxDD · 更危险 →
        </text>
      </svg>
    </div>

    <div v-else class="fpc-empty">
      当前课题候选尚未补算夏普/回撤指标；点击顶部 <strong>↻ 补算日收益</strong> 后即可渲染帕累托靶场星图。
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  selectedId: { type: String, default: '' },
  baseline: { type: Object, default: null },
})
const emit = defineEmits(['select'])

const W = 720
const H = 310
const PL = 54
const PR = 24
const PT = 22
const PB = 44
const PW = W - PL - PR
const PH = H - PT - PB

const fmtNum = (v) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(2) : '—')
const fmtDd = (v) => (typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : '—')

const rawMetrics = computed(() =>
  (props.items || [])
    .map((it) => {
      const s1 = it.stage1_raw || {}
      const sh = typeof s1.sharpe === 'number' ? s1.sharpe : null
      const dd = typeof s1.max_drawdown === 'number' ? s1.max_drawdown : null
      if (sh === null || dd === null) return null
      return { it, sh, dd }
    })
    .filter(Boolean),
)

const bounds = computed(() => {
  const dds = rawMetrics.value.map((x) => x.dd)
  const shs = rawMetrics.value.map((x) => x.sh)
  if (typeof props.baseline?.max_drawdown === 'number') dds.push(props.baseline.max_drawdown)
  if (typeof props.baseline?.sharpe === 'number') shs.push(props.baseline.sharpe)
  const minDd = dds.length ? Math.max(0.01, Math.min(...dds) - 0.025) : 0.02
  const maxDd = dds.length ? Math.min(0.35, Math.max(...dds) + 0.03) : 0.20
  const minSh = shs.length ? Math.min(...shs) - 0.18 : 0.2
  const maxSh = shs.length ? Math.max(...shs) + 0.20 : 1.2
  return {
    minDd,
    maxDd: Math.max(minDd + 0.06, maxDd),
    minSh,
    maxSh: Math.max(minSh + 0.4, maxSh),
  }
})

const xDd = (dd) => {
  const { minDd, maxDd } = bounds.value
  return PL + ((dd - minDd) / Math.max(1e-6, maxDd - minDd)) * PW
}
const ySh = (sh) => {
  const { minSh, maxSh } = bounds.value
  return PT + PH - ((sh - minSh) / Math.max(1e-6, maxSh - minSh)) * PH
}

const baseX = computed(() => (typeof props.baseline?.max_drawdown === 'number' ? xDd(props.baseline.max_drawdown) : null))
const baseY = computed(() => (typeof props.baseline?.sharpe === 'number' ? ySh(props.baseline.sharpe) : null))

const toneFor = (st) => {
  if (st === 'READY_FOR_OPTIMIZER') return { color: 'var(--c-go, #10b981)', bg: 'var(--c-go-bg, rgba(16,185,129,0.16))' }
  if (st === 'CONDITIONAL_SANDBOX') return { color: 'var(--c-warn, #f59e0b)', bg: 'var(--c-warn-bg, rgba(245,158,11,0.16))' }
  return { color: 'var(--c-err, #ef4444)', bg: 'var(--c-err-bg, rgba(239,68,68,0.16))' }
}

const plottableItems = computed(() => {
  const items = rawMetrics.value.map(({ it, sh, dd }) => {
    const cx = xDd(dd)
    const cy = ySh(sh)
    const t = toneFor(it.graduation?.status)
    const rightSide = cx > W - PR - 150
    const rawName = String(it.name || it.candidate_id).split('·')[0].trim()
    return {
      id: it.candidate_id,
      cx,
      cy,
      labelY: cy + 4,
      color: t.color,
      bg: t.bg,
      anchor: rightSide ? 'end' : 'start',
      labelX: rightSide ? cx - 11 : cx + 11,
      shortLabel: rawName.length > 14 ? `${rawName.slice(0, 13)}…` : rawName,
      metricLabel: sh.toFixed(2),
    }
  })
  // Simple greedy anti-overlap pass so tightly clustered strategies & baseline crosshair never collide
  const placed = []
  const byY = [...items].sort((a, b) => a.cy - b.cy)
  for (const pt of byY) {
    let ly = pt.cy + 4
    if (baseY.value !== null && Math.abs(ly - (baseY.value - 5)) < 11) {
      ly = ly >= baseY.value ? baseY.value + 13 : baseY.value - 15
    }
    for (let guard = 0; guard < 8; guard += 1) {
      const clash = placed.find(
        (p) => Math.abs(p.labelX - pt.labelX) < 135 && Math.abs(p.labelY - ly) < 15,
      )
      if (!clash) break
      ly = clash.labelY + 15
    }
    pt.labelY = Math.max(PT + 11, Math.min(PT + PH - 4, ly))
    placed.push(pt)
  }
  return items
})

const yTicks = computed(() => {
  const { minSh, maxSh } = bounds.value
  return [0, 1, 2, 3, 4].map((k) => {
    const v = minSh + ((maxSh - minSh) * k) / 4
    return { y: ySh(v), label: v.toFixed(2) }
  })
})

const xTicks = computed(() => {
  const { minDd, maxDd } = bounds.value
  return [0, 1, 2, 3, 4].map((k) => {
    const v = minDd + ((maxDd - minDd) * k) / 4
    return { x: xDd(v), label: `${(v * 100).toFixed(0)}%` }
  })
})
</script>

<style scoped>
.fpc-root { display: flex; flex-direction: column; gap: 8px; }
.fpc-hud {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 8px 11px; background: var(--c-bg-elev, #121b2e); border: 1px solid var(--c-line, #1e2d47);
  border-radius: 8px; font-size: 12px;
}
.fpc-title { font-weight: 700; color: var(--c-txt-main, #f1f5f9); }
.fpc-target-pill { font: 700 11.5px var(--mono); color: var(--c-go, #10b981); }
.fpc-frame {
  width: 100%; background: var(--c-bg-panel, #0c1220);
  border: 1px solid var(--c-line, #1e2d47); border-radius: 8px; overflow: hidden;
}
.fpc-svg { width: 100%; height: auto; display: block; user-select: none; }
.fpc-quad-lbl { font: 700 11.5px var(--mono); fill: var(--c-go, #10b981); }
.fpc-axis { font: 11px var(--mono); fill: var(--c-txt-dim, #64748b); }
.fpc-axis-title { font: 11px var(--mono); fill: var(--c-txt-sub, #94a3b8); }
.fpc-base-lbl { font: 700 11px var(--mono); fill: var(--c-err, #ef4444); }
.fpc-node { cursor: pointer; }
.fpc-node-lbl { font: 500 11.5px var(--mono); fill: var(--c-txt-sub, #94a3b8); }
.fpc-node-lbl.is-sel { font-weight: 700; fill: var(--c-txt-main, #f1f5f9); }
.fpc-empty {
  padding: 28px 18px; text-align: center; font-size: 12.5px; color: var(--c-txt-sub, #94a3b8);
  background: var(--c-bg-elev, #121b2e); border: 1px dashed var(--c-line-strong, #2d4266); border-radius: 8px;
}
</style>
