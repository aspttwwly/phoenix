<template>
  <!-- Compact Sparkline Mode (inside M600 Baseline Cards in Slide-Over Drawer) -->
  <div v-if="mode === 'sparkline'" class="btc-spark-wrap">
    <svg
      v-if="sparkPoints.length >= 2"
      :viewBox="`0 0 ${SW} ${SH}`"
      class="btc-spark-svg"
      preserveAspectRatio="none"
      role="img"
      aria-label="分段净值微缩轨"
    >
      <rect
        v-for="(z, idx) in sparkZones"
        :key="`sz-${idx}`"
        :x="z.x1"
        y="0"
        :width="Math.max(1, z.x2 - z.x1)"
        :height="SH"
        :fill="segmentBg(z.segment)"
      />
      <line
        v-for="(div, idx) in sparkDividers"
        :key="`sd-${idx}`"
        :x1="div.x"
        :x2="div.x"
        y1="0"
        :y2="SH"
        :stroke="segmentStroke(div.segment)"
        stroke-width="1"
        stroke-dasharray="2 2"
      />
      <line :x1="0" :x2="SW" :y1="sparkRefY" :y2="sparkRefY" stroke="var(--c-grid, rgba(148,163,184,0.22))" stroke-width="0.8" stroke-dasharray="2 2" />
      <polyline :points="sparkLine" fill="none" stroke="var(--c-accent, #38bdf8)" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" />
    </svg>
    <div v-if="sparkPoints.length >= 2" class="btc-spark-legend">
      <span>{{ sparkPoints[0].date }}</span>
      <span class="btc-spark-seg-dots">
        <i v-if="hasSeg('STRICT_WFO_OOS')" class="btc-dot is-wfo" title="WFO 模拟实盘">WFO</i>
        <i v-if="hasSeg('PAPER_SHADOW')" class="btc-dot is-shadow" title="前向模拟">模拟</i>
        <i v-if="hasSeg('LIVE_REAL')" class="btc-dot is-live" title="实盘运行">实盘</i>
        <i v-if="hasSeg('IN_SAMPLE_REPLAY')" class="btc-dot is-replay" title="样本内重放 · 禁裁决">回放锁定</i>
      </span>
      <span>{{ sparkPoints[sparkPoints.length - 1].date }}</span>
    </div>
  </div>

  <!-- Full F1-Telemetry Dual-Deck Mode (Center Stage Primary Viewport) -->
  <div v-else class="btc-tele-root">
    <!-- Top Live Telemetry Scrubber HUD -->
    <div class="btc-hud">
      <div class="btc-hud-left">
        <span class="btc-hud-date">{{ activePt?.date || '—' }}</span>
        <span v-if="activePt?.segment" class="btc-seg-pill" :class="`is-${segKey(activePt.segment)}`">
          {{ chartMode === 'candidate_only' ? '候选实测轨 (WFO OOS)' : segmentLabel(activePt.segment) }}
        </span>
        <span v-if="activePt?.in_pain" class="btc-pain-pill">基线痛苦期</span>
        <span v-if="chartMode === 'candidate_only'" class="btc-hint-pill">基线尚未导轨 · 仅展示候选轨</span>
      </div>
      <div class="btc-hud-metrics">
        <span v-if="activePt?.cand_nav !== null && activePt?.cand_nav !== undefined" class="btc-m-item">
          <i class="btc-swatch is-cand"></i>
          候选 <strong>{{ activePt.cand_nav.toFixed(3) }}</strong>
          <small>({{ fmtDd(activePt.cand_dd) }})</small>
        </span>
        <span v-if="activePt?.base_nav !== null && activePt?.base_nav !== undefined" class="btc-m-item">
          <i class="btc-swatch is-base"></i>
          基线 <strong>{{ activePt.base_nav.toFixed(3) }}</strong>
          <small>({{ fmtDd(activePt.base_dd) }})</small>
        </span>
        <span v-if="showBlend && activePt?.blend_nav !== null && activePt?.blend_nav !== undefined" class="btc-m-item">
          <i class="btc-swatch is-blend"></i>
          70/30 <strong>{{ activePt.blend_nav.toFixed(3) }}</strong>
          <small>({{ fmtDd(activePt.blend_dd) }})</small>
        </span>
      </div>
      <label v-if="hasBlendSeries" class="btc-blend-toggle">
        <input v-model="showBlend" type="checkbox" />
        <span>70/30组合</span>
      </label>
    </div>

    <div
      v-if="series.length >= 2"
      ref="svgWrap"
      class="btc-chart-frame"
      @mousemove="onMouseMove"
      @mouseleave="hoverIdx = -1"
    >
      <svg :viewBox="`0 0 ${W} ${H}`" class="btc-tele-svg" role="img" aria-label="分段净值与水下回撤双轨遥测图">
        <!-- ── DECK 1: Stitched NAV Comparison ── -->
        <g>
          <g v-for="(z, idx) in teleZones" :key="`tz-${idx}`">
            <rect :x="z.x1" :y="PAD_T" :width="Math.max(1, z.x2 - z.x1)" :height="NAV_H" :fill="segmentBg(z.segment)" />
            <text
              v-if="z.x2 - z.x1 >= 60"
              :x="z.x1 + 8"
              :y="PAD_T + 15"
              class="btc-zone-label"
              :fill="segmentStroke(z.segment)"
            >
              {{ chartMode === 'candidate_only' ? 'Phoenix 严格样本外实测 (WFO OOS)' : segmentLabel(z.segment) }}
            </text>
          </g>

          <g v-for="(tick, idx) in navTicks" :key="`nt-${idx}`">
            <line :x1="PAD_L" :x2="W - PAD_R" :y1="tick.y" :y2="tick.y" stroke="var(--c-grid, rgba(148,163,184,0.14))" stroke-width="0.9" />
            <text :x="PAD_L - 7" :y="tick.y + 4" text-anchor="end" class="btc-axis-txt">{{ tick.label }}</text>
          </g>

          <line :x1="PAD_L" :x2="W - PAD_R" :y1="navY(1.0)" :y2="navY(1.0)" stroke="var(--c-txt-dim, #64748b)" stroke-width="1" stroke-dasharray="3 3" />

          <g v-for="(div, idx) in teleDividers" :key="`td-${idx}`">
            <line
              :x1="div.x"
              :x2="div.x"
              :y1="PAD_T"
              :y2="DD_BOTTOM"
              :stroke="segmentStroke(div.segment)"
              stroke-width="1.5"
              stroke-dasharray="4 3"
            />
            <text :x="Math.min(W - PAD_R - 4, div.x + 5)" :y="PAD_T + 29" class="btc-div-label" :fill="segmentStroke(div.segment)">
              {{ div.date }} 切换{{ segmentShort(div.segment) }}
            </text>
          </g>

          <!-- NAV Lines -->
          <polyline v-if="baseNavLine" :points="baseNavLine" fill="none" stroke="var(--c-base-line, #94a3b8)" stroke-width="1.9" stroke-linejoin="round" />
          <polyline v-if="showBlend && blendNavLine" :points="blendNavLine" fill="none" stroke="var(--c-blend-line, #34d399)" stroke-width="1.9" stroke-dasharray="5 3" stroke-linejoin="round" />
          <polyline v-if="candNavLine" :points="candNavLine" fill="none" stroke="var(--c-cand-line, #38bdf8)" stroke-width="2.5" stroke-linejoin="round" class="btc-cand-stroke" />
        </g>

        <!-- Divider between Deck 1 and Deck 2 -->
        <line :x1="PAD_L" :x2="W - PAD_R" :y1="DD_TOP - 8" :y2="DD_TOP - 8" stroke="var(--c-line-strong, #2d4266)" stroke-width="1" />
        <text :x="PAD_L + 6" :y="DD_TOP + 13" class="btc-deck-title">
          {{ painBands.length ? '水下回撤 & 基线痛苦期高亮 (Channel B)' : '水下回撤轨迹 (Underwater Drawdown)' }}
        </text>

        <!-- ── DECK 2: Underwater Drawdown + Pain Zones ── -->
        <g>
          <rect
            v-for="(pw, idx) in painBands"
            :key="`pb-${idx}`"
            :x="pw.x1"
            :y="DD_TOP"
            :width="Math.max(2, pw.x2 - pw.x1)"
            :height="DD_H"
            fill="var(--c-pain-band, rgba(239, 68, 68, 0.16))"
          />
          <g v-for="(tick, idx) in ddTicks" :key="`dt-${idx}`">
            <line :x1="PAD_L" :x2="W - PAD_R" :y1="tick.y" :y2="tick.y" stroke="var(--c-grid, rgba(148,163,184,0.12))" stroke-width="0.8" />
            <text :x="PAD_L - 7" :y="tick.y + 4" text-anchor="end" class="btc-axis-txt">{{ tick.label }}</text>
          </g>
          <polygon v-if="baseDdArea" :points="baseDdArea" fill="rgba(148, 163, 184, 0.16)" />
          <polygon v-else-if="candDdArea" :points="candDdArea" fill="rgba(56, 189, 248, 0.12)" />
          <polyline v-if="baseDdLine" :points="baseDdLine" fill="none" stroke="var(--c-base-line, #94a3b8)" stroke-width="1.5" />
          <polyline v-if="candDdLine" :points="candDdLine" fill="none" stroke="var(--c-cand-line, #38bdf8)" stroke-width="2" />
        </g>

        <!-- X-axis date ticks -->
        <g v-for="(xt, idx) in xTicks" :key="`xt-${idx}`">
          <text
            :x="xt.x"
            :y="H - 5"
            :text-anchor="idx === 0 ? 'start' : idx === xTicks.length - 1 ? 'end' : 'middle'"
            class="btc-axis-txt"
          >
            {{ xt.label }}
          </text>
        </g>

        <!-- Interactive Crosshair -->
        <g v-if="hoverIdx >= 0 && hoverIdx < series.length">
          <line :x1="xAt(hoverIdx)" :x2="xAt(hoverIdx)" :y1="PAD_T" :y2="DD_BOTTOM" stroke="var(--c-txt-main, #f1f5f9)" stroke-opacity="0.45" stroke-width="1" stroke-dasharray="2 2" />
          <circle
            v-if="series[hoverIdx].base_nav !== null && series[hoverIdx].base_nav !== undefined"
            :cx="xAt(hoverIdx)"
            :cy="navY(series[hoverIdx].base_nav)"
            r="3.8"
            fill="var(--c-base-line, #94a3b8)"
            stroke="var(--c-bg-panel, #0c1220)"
            stroke-width="1.5"
          />
          <circle
            v-if="series[hoverIdx].cand_nav !== null && series[hoverIdx].cand_nav !== undefined"
            :cx="xAt(hoverIdx)"
            :cy="navY(series[hoverIdx].cand_nav)"
            r="4.5"
            fill="var(--c-cand-line, #38bdf8)"
            stroke="var(--c-bg-panel, #0c1220)"
            stroke-width="1.5"
          />
          <circle
            v-if="showBlend && series[hoverIdx].blend_nav !== null && series[hoverIdx].blend_nav !== undefined"
            :cx="xAt(hoverIdx)"
            :cy="navY(series[hoverIdx].blend_nav)"
            r="3.5"
            fill="var(--c-blend-line, #34d399)"
            stroke="var(--c-bg-panel, #0c1220)"
            stroke-width="1.4"
          />
        </g>
      </svg>
    </div>
    <div v-else class="btc-empty">
      暂无日收益曲线可供绘制；请点击顶部 <strong>↻ 补算日收益</strong>（为当前课题冠军补算日收益）或在右上 <strong>⚙ M600 基线库</strong> 导入分段收益轨。
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  mode: { type: String, default: 'telemetry' }, // 'telemetry' | 'sparkline'
  series: { type: Array, default: () => [] },
  chartMode: { type: String, default: '' }, // 'aligned' | 'baseline_only' | 'candidate_only'
})

const showBlend = ref(true)
const hoverIdx = ref(-1)
const svgWrap = ref(null)

// Sparkline geometry
const SW = 220
const SH = 44

// Telemetry dual-deck geometry
const W = 720
const H = 310
const PAD_L = 48
const PAD_R = 20
const PAD_T = 12
const NAV_H = 166
const DD_TOP = PAD_T + NAV_H + 22
const DD_H = 80
const DD_BOTTOM = DD_TOP + DD_H
const PLOT_W = W - PAD_L - PAD_R

const segmentBg = (seg) => ({
  STRICT_WFO_OOS: 'var(--c-zone-wfo, rgba(56, 189, 248, 0.06))',
  PAPER_SHADOW: 'var(--c-zone-shadow, rgba(245, 158, 11, 0.10))',
  LIVE_REAL: 'var(--c-zone-live, rgba(16, 185, 129, 0.12))',
  IN_SAMPLE_REPLAY: 'var(--c-err-bg, rgba(239, 68, 68, 0.12))',
})[seg] || 'var(--c-zone-wfo, rgba(56, 189, 248, 0.05))'

const segmentStroke = (seg) => ({
  STRICT_WFO_OOS: 'var(--c-accent, #38bdf8)',
  PAPER_SHADOW: 'var(--c-warn, #f59e0b)',
  LIVE_REAL: 'var(--c-go, #10b981)',
  IN_SAMPLE_REPLAY: 'var(--c-err, #ef4444)',
})[seg] || 'var(--c-txt-sub, #94a3b8)'

const segKey = (seg) => ({
  STRICT_WFO_OOS: 'wfo',
  PAPER_SHADOW: 'shadow',
  LIVE_REAL: 'live',
  IN_SAMPLE_REPLAY: 'replay',
})[seg] || 'wfo'

const segmentLabel = (seg) => ({
  STRICT_WFO_OOS: 'WFO 模拟实盘',
  PAPER_SHADOW: '冻结前向模拟',
  LIVE_REAL: '实盘运行',
  IN_SAMPLE_REPLAY: '样本内重放 · 禁裁决',
})[seg] || seg

const segmentShort = (seg) => ({
  STRICT_WFO_OOS: 'WFO',
  PAPER_SHADOW: '前向模拟',
  LIVE_REAL: '实盘',
  IN_SAMPLE_REPLAY: '重放',
})[seg] || seg

const fmtDd = (v) => (typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : '—')

// ── Sparkline computations ──
const sparkPoints = computed(() => (props.series || []).filter((p) => typeof p?.nav === 'number'))
const hasSeg = (seg) => sparkPoints.value.some((p) => p.segment === seg)

const sparkBounds = computed(() => {
  const vals = sparkPoints.value.map((p) => p.nav)
  if (!vals.length) return { min: 0.9, max: 1.1 }
  const mn = Math.min(1.0, ...vals)
  const mx = Math.max(1.0, ...vals)
  const span = Math.max(0.04, mx - mn)
  return { min: mn - span * 0.1, max: mx + span * 0.1 }
})

const sparkX = (i) => (sparkPoints.value.length <= 1 ? 0 : (i / (sparkPoints.value.length - 1)) * SW)
const sparkY = (v) => {
  const { min, max } = sparkBounds.value
  return SH - 3 - ((v - min) / Math.max(1e-6, max - min)) * (SH - 6)
}
const sparkRefY = computed(() => sparkY(1.0))
const sparkLine = computed(() => sparkPoints.value.map((p, i) => `${sparkX(i).toFixed(1)},${sparkY(p.nav).toFixed(1)}`).join(' '))

const buildZones = (pts, xFn) => {
  const zones = []
  const dividers = []
  if (!pts.length) return { zones, dividers }
  let start = 0
  for (let i = 1; i <= pts.length; i += 1) {
    if (i === pts.length || pts[i].segment !== pts[start].segment) {
      zones.push({ segment: pts[start].segment, x1: xFn(start), x2: xFn(i - 1) })
      if (i < pts.length) {
        dividers.push({ segment: pts[i].segment, date: pts[i].date, x: xFn(i) })
      }
      start = i
    }
  }
  return { zones, dividers }
}

const sparkZoneData = computed(() => buildZones(sparkPoints.value, sparkX))
const sparkZones = computed(() => sparkZoneData.value.zones)
const sparkDividers = computed(() => sparkZoneData.value.dividers)

// ── Full Telemetry Dual-Deck computations ──
const hasBlendSeries = computed(() => props.series.some((p) => typeof p?.blend_nav === 'number'))
const activePt = computed(() => {
  if (!props.series.length) return null
  if (hoverIdx.value >= 0 && hoverIdx.value < props.series.length) return props.series[hoverIdx.value]
  return props.series[props.series.length - 1]
})

const xAt = (i) => (props.series.length <= 1 ? PAD_L : PAD_L + (i / (props.series.length - 1)) * PLOT_W)

const navBounds = computed(() => {
  const vals = [1.0]
  for (const p of props.series) {
    if (typeof p.cand_nav === 'number') vals.push(p.cand_nav)
    if (typeof p.base_nav === 'number') vals.push(p.base_nav)
    if (showBlend.value && typeof p.blend_nav === 'number') vals.push(p.blend_nav)
  }
  const mn = Math.min(...vals)
  const mx = Math.max(...vals)
  const span = Math.max(0.08, mx - mn)
  return { min: mn - span * 0.08, max: mx + span * 0.14 }
})

const navY = (v) => {
  const { min, max } = navBounds.value
  return PAD_T + NAV_H - ((v - min) / Math.max(1e-6, max - min)) * NAV_H
}

const ddMin = computed(() => {
  let mn = -0.05
  for (const p of props.series) {
    if (typeof p.cand_dd === 'number') mn = Math.min(mn, p.cand_dd)
    if (typeof p.base_dd === 'number') mn = Math.min(mn, p.base_dd)
  }
  return Math.min(-0.05, mn * 1.15)
})

const ddY = (v) => {
  const ratio = Math.min(1, Math.max(0, v / ddMin.value))
  return DD_TOP + ratio * DD_H
}

const lineFor = (field, yFn) => {
  const pts = []
  props.series.forEach((p, i) => {
    if (typeof p[field] === 'number' && Number.isFinite(p[field])) {
      pts.push(`${xAt(i).toFixed(1)},${yFn(p[field]).toFixed(1)}`)
    }
  })
  return pts.length >= 2 ? pts.join(' ') : ''
}

const candNavLine = computed(() => lineFor('cand_nav', navY))
const baseNavLine = computed(() => lineFor('base_nav', navY))
const blendNavLine = computed(() => lineFor('blend_nav', navY))
const candDdLine = computed(() => lineFor('cand_dd', ddY))
const baseDdLine = computed(() => lineFor('base_dd', ddY))
const baseDdArea = computed(() => {
  if (!baseDdLine.value || !props.series.length) return ''
  return `${PAD_L.toFixed(1)},${DD_TOP.toFixed(1)} ${baseDdLine.value} ${xAt(props.series.length - 1).toFixed(1)},${DD_TOP.toFixed(1)}`
})
const candDdArea = computed(() => {
  if (!candDdLine.value || !props.series.length) return ''
  return `${PAD_L.toFixed(1)},${DD_TOP.toFixed(1)} ${candDdLine.value} ${xAt(props.series.length - 1).toFixed(1)},${DD_TOP.toFixed(1)}`
})

const teleZoneData = computed(() => buildZones(props.series, xAt))
const teleZones = computed(() => teleZoneData.value.zones)
const teleDividers = computed(() => teleZoneData.value.dividers)

const painBands = computed(() => {
  const bands = []
  let start = -1
  for (let i = 0; i <= props.series.length; i += 1) {
    const inP = i < props.series.length && !!props.series[i].in_pain
    if (inP && start < 0) start = i
    if (!inP && start >= 0) {
      bands.push({ x1: xAt(start), x2: xAt(i - 1) })
      start = -1
    }
  }
  return bands
})

const navTicks = computed(() => {
  const { min, max } = navBounds.value
  const out = []
  for (let k = 0; k <= 3; k += 1) {
    const v = min + ((max - min) * k) / 3
    out.push({ y: navY(v), label: v.toFixed(2) })
  }
  return out
})

const ddTicks = computed(() => [
  { y: ddY(0), label: '0%' },
  { y: ddY(ddMin.value * 0.5), label: `${(ddMin.value * 50).toFixed(0)}%` },
  { y: ddY(ddMin.value), label: `${(ddMin.value * 100).toFixed(0)}%` },
])

const xTicks = computed(() => {
  const n = props.series.length
  if (n < 2) return []
  const count = Math.min(5, n)
  const out = []
  for (let k = 0; k < count; k += 1) {
    const idx = Math.round(((n - 1) * k) / (count - 1))
    out.push({ x: xAt(idx), label: props.series[idx].date.slice(0, 7) })
  }
  return out
})

const onMouseMove = (evt) => {
  if (!svgWrap.value || props.series.length < 2) return
  const rect = svgWrap.value.getBoundingClientRect()
  const relX = ((evt.clientX - rect.left) / Math.max(1, rect.width)) * W
  const t = (relX - PAD_L) / PLOT_W
  const idx = Math.round(Math.min(1, Math.max(0, t)) * (props.series.length - 1))
  hoverIdx.value = idx
}
</script>

<style scoped>
.btc-spark-wrap { display: flex; flex-direction: column; gap: 3px; margin-top: 2px; }
.btc-spark-svg {
  width: 100%; height: 44px; border: 1px solid var(--c-line, #1e2d47);
  border-radius: 6px; background: var(--c-bg-panel, #0c1220); display: block;
}
.btc-spark-legend { display: flex; justify-content: space-between; align-items: center; font: 10.5px var(--mono); color: var(--c-txt-dim, #64748b); }
.btc-spark-seg-dots { display: flex; gap: 4px; }
.btc-dot { font-style: normal; padding: 0 5px; border-radius: 3px; font-weight: 700; font-size: 10px; }
.btc-dot.is-wfo { background: var(--c-accent-bg, rgba(56,189,248,0.14)); color: var(--c-accent, #38bdf8); }
.btc-dot.is-shadow { background: var(--c-warn-bg, rgba(245,158,11,0.15)); color: var(--c-warn, #f59e0b); }
.btc-dot.is-live { background: var(--c-go-bg, rgba(16,185,129,0.15)); color: var(--c-go, #10b981); }
.btc-dot.is-replay { background: var(--c-err-bg, rgba(239,68,68,0.15)); color: var(--c-err, #ef4444); }

.btc-tele-root { display: flex; flex-direction: column; gap: 8px; }
.btc-hud {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 8px 11px; background: var(--c-bg-elev, #121b2e); color: var(--c-txt-main, #f1f5f9);
  border: 1px solid var(--c-line, #1e2d47); border-radius: 8px; font-size: 12px;
}
.btc-hud-left { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.btc-hud-date { font: 700 12.5px var(--mono); color: var(--c-txt-main, #f8fafc); font-variant-numeric: tabular-nums; }
.btc-seg-pill { font: 700 11px var(--mono); padding: 1px 7px; border-radius: 4px; border: 1px solid; }
.btc-seg-pill.is-wfo { background: var(--c-accent-bg, rgba(56,189,248,0.14)); border-color: var(--c-accent, #38bdf8); color: var(--c-accent, #38bdf8); }
.btc-seg-pill.is-shadow { background: var(--c-warn-bg, rgba(245,158,11,0.15)); border-color: var(--c-warn, #f59e0b); color: var(--c-warn, #f59e0b); }
.btc-seg-pill.is-live { background: var(--c-go-bg, rgba(16,185,129,0.15)); border-color: var(--c-go, #10b981); color: var(--c-go, #10b981); }
.btc-seg-pill.is-replay { background: var(--c-err-bg, rgba(239,68,68,0.15)); border-color: var(--c-err, #ef4444); color: var(--c-err, #ef4444); }
.btc-pain-pill { font: 700 11px var(--mono); padding: 1px 7px; border-radius: 4px; background: var(--c-err-bg, rgba(239,68,68,0.18)); color: var(--c-err, #ef4444); }
.btc-hint-pill { font: 600 11px var(--mono); color: var(--c-txt-dim, #94a3b8); }

.btc-hud-metrics { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-family: var(--mono); font-variant-numeric: tabular-nums; }
.btc-m-item { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; color: var(--c-txt-main, #f1f5f9); }
.btc-m-item small { color: var(--c-txt-dim, #94a3b8); font-size: 11px; }
.btc-swatch { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
.btc-swatch.is-cand { background: var(--c-cand-line, #38bdf8); }
.btc-swatch.is-base { background: var(--c-base-line, #94a3b8); }
.btc-swatch.is-blend { background: var(--c-blend-line, #34d399); }
.btc-blend-toggle { display: inline-flex; align-items: center; gap: 5px; font-size: 11.5px; color: var(--c-txt-sub, #94a3b8); cursor: pointer; }

.btc-chart-frame {
  width: 100%; background: var(--c-bg-panel, #0c1220);
  border: 1px solid var(--c-line, #1e2d47); border-radius: 8px; overflow: hidden; cursor: crosshair;
}
.btc-tele-svg { width: 100%; height: auto; display: block; }
.btc-cand-stroke { filter: var(--c-cand-glow, none); }
.btc-axis-txt { font: 11px var(--mono); fill: var(--c-txt-dim, #64748b); }
.btc-zone-label { font: 700 11px var(--mono); opacity: 0.92; }
.btc-div-label { font: 700 10.5px var(--mono); }
.btc-deck-title { font: 700 11px var(--mono); fill: var(--c-txt-dim, #64748b); }
.btc-empty {
  padding: 26px 18px; text-align: center; font-size: 12.5px;
  color: var(--c-txt-sub, #94a3b8); background: var(--c-bg-elev, #121b2e);
  border: 1px dashed var(--c-line-strong, #2d4266); border-radius: 8px;
}
</style>
