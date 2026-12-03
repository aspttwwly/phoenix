<template>
  <!-- 3D atom cluster — transparent bg, node labels, click-to-pause, gradient halo -->
  <div class="ac-stage" :class="{ interactive }" :style="stageStyle"
    @wheel.prevent="onWheel" @pointerdown="onDown" @pointermove="onMove" @pointerup="onUp" @pointerleave="onUp">
    <div v-if="!transparent" class="ac-viewport"></div>
    <div v-if="!transparent" class="ac-inner-glow"></div>

    <!-- Bonds: thick luminous neural fibers with organic rough edges -->
    <svg class="ac-bonds" :viewBox="`-${size/2} -${size/2} ${size} ${size}`">
      <defs>
        <filter id="neuralRough" x="-20%" y="-20%" width="140%" height="140%">
          <feTurbulence type="fractalNoise" baseFrequency="0.025 0.05" numOctaves="2" seed="4" result="noise"/>
          <feDisplacementMap in="SourceGraphic" in2="noise" scale="2.4" xChannelSelector="R" yChannelSelector="G"/>
        </filter>
      </defs>
      <g filter="url(#neuralRough)">
        <g v-for="(b, i) in bonds" :key="'b'+i">
          <line :x1="b.x1" :y1="b.y1" :x2="b.x2" :y2="b.y2"
            :stroke="b.active ? activeColor : bondColor" :stroke-width="b.width * 3.0" :opacity="b.opacity * 0.28" stroke-linecap="round"/>
          <line :x1="b.x1" :y1="b.y1" :x2="b.x2" :y2="b.y2"
            :stroke="b.active ? lighten(activeColor) : lighten(bondColor)" :stroke-width="b.width * 1.3" :opacity="b.opacity * 0.9" stroke-linecap="round"/>
          <line v-if="b.active" :x1="b.x1" :y1="b.y1" :x2="b.x2" :y2="b.y2"
            :stroke="activeColor" :stroke-width="b.width * 0.5" :opacity="0.95" stroke-dasharray="4 7" class="power-flow"/>
        </g>
      </g>
    </svg>

    <!-- Nodes (wrapper positions each node; halo + sphere + label inside) -->
    <div v-for="n in projected" :key="n.i" class="ac-node-wrap" :style="wrapStyle(n)" @click.stop="onNodeClick(n, $event)">
      <div v-if="n.active" class="ac-halo" :style="haloStyle(n)"></div>
      <div class="ac-node" :style="nodeStyle(n)"></div>
      <div v-if="showLabels && n.label" class="ac-label" :style="labelStyle(n)">{{ n.label }}</div>
    </div>

    <!-- Nucleus -->
    <div class="ac-nucleus" :style="{ background: `radial-gradient(circle at 30% 30%, ${lighten(baseColor)}, ${baseColor})` }"></div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  size: { type: Number, default: 200 },
  seed: { type: Number, default: 0 },
  interactive: { type: Boolean, default: false },
  activeSet: { type: Array, default: () => [] },
  autoRotate: { type: Boolean, default: true },
  transparent: { type: Boolean, default: false },
  showLabels: { type: Boolean, default: false },
  paused: { type: Boolean, default: false },
  baseColor: { type: String, default: '#4d7cff' },
  activeColor: { type: String, default: '#ff6b6b' },
  bondColor: { type: String, default: '#3a6090' },
})
const emit = defineEmits(['select', 'toggle'])

function mulberry32(a) {
  return function () {
    a |= 0; a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}
function fibSphere(n, R, seed) {
  const rand = mulberry32(seed * 99991 + 7)
  const ga = 2.39996323
  const pts = []
  for (let k = 0; k < n; k++) {
    const y = 1 - (2 * k + 1) / n
    const r = Math.sqrt(Math.max(0, 1 - y * y))
    const theta = k * ga + rand() * 0.6
    const j = 0.8 + rand() * 0.35
    // per-node size variation (some big pearls, some small)
    const szf = 0.65 + rand() * 0.7
    pts.push({
      x: Math.cos(theta) * r * R * j + (rand() - 0.5) * R * 0.12,
      y: y * R * j + (rand() - 0.5) * R * 0.12,
      z: Math.sin(theta) * r * R * j,
      szf,
    })
  }
  return pts
}
function lighten(hex) {
  // simple lighten: mix with white
  const n = parseInt(hex.slice(1), 16); const r = Math.min(255, ((n >> 16) & 255) + 80); const g = Math.min(255, ((n >> 8) & 255) + 80); const b = Math.min(255, (n & 255) + 80)
  return `#${((r << 16) | (g << 8) | b).toString(16).padStart(6, '0')}`
}

const R = computed(() => props.size * 0.30)
const count = computed(() => Math.max(props.items.length || 1, 8))
const positions = computed(() => fibSphere(count.value, R.value, props.seed))
const persp = computed(() => R.value * 4.5)

const ay = ref(0), ax = ref(-0.28), zoom = ref(1), panX = ref(0), panY = ref(0)
const tick = ref(0)
const hasActive = computed(() => props.activeSet.length > 0)

let raf = null, last = 0, dragging = false, dragMoved = false, lastPt = null
const loop = (t) => {
  const dt = (t - last) / 1000 || 0; last = t
  if (!dragging && props.autoRotate && !props.paused) ay.value += dt * 0.18
  tick.value++
  raf = requestAnimationFrame(loop)
}

const projected = computed(() => {
  const c = Math.cos(ax.value), s = Math.sin(ax.value)
  const cy = Math.cos(ay.value), sy = Math.sin(ay.value)
  const P = persp.value
  return positions.value.map((p, i) => {
    let x = p.x * cy - p.z * sy
    let z = p.x * sy + p.z * cy
    let y = p.y
    let y2 = y * c - z * s
    let z2 = y * s + z * c
    const sc = (P / (P + z2)) * zoom.value
    const item = props.items[i]
    return {
      i, x: x * sc + panX.value, y: y2 * sc + panY.value, z: z2, sc, szf: p.szf,
      label: item?.label ?? null, sub: item?.sub ?? null, detail: item?.detail ?? null,
      active: item ? props.activeSet.includes(item.label) : false,
    }
  })
})

const bonds = computed(() => {
  const ps = positions.value; const proj = projected.value; const result = []
  for (let i = 0; i < ps.length; i++) {
    const dists = ps.map((p, j) => (j === i ? Infinity : Math.hypot(p.x - ps[i].x, p.y - ps[i].y, p.z - ps[i].z)))
    const order = [...Array(ps.length).keys()].sort((a, b) => dists[a] - dists[b])
    for (let k = 0; k < 2; k++) { const j = order[k]; if (j > i) { const a = proj[i], b = proj[j]; const d = (a.z + b.z) / 2; result.push({ x1: a.x, y1: a.y, x2: b.x, y2: b.y, scAvg: (a.sc + b.sc) / 2, width: Math.max(2.5, 4.5 * ((a.sc + b.sc) / 2) * ((a.szf || 1) + (b.szf || 1)) / 2), opacity: 0.32 + 0.5 * ((d + R.value) / (2 * R.value)), active: a.active || b.active }) } }
  }
  return result
})

const stageStyle = computed(() => ({ width: props.size + 'px', height: props.size + 'px' }))

const wrapStyle = (n) => ({
  left: `calc(50% + ${n.x}px)`, top: `calc(50% + ${n.y}px)`,
  zIndex: Math.round(1000 + n.z), position: 'absolute',
})

const nodeStyle = (n) => {
  const base = R.value * 0.30
  const sz = Math.max(8, base * n.sc * (n.szf || 1))
  const depthFade = 0.55 + 0.45 * ((n.z + R.value) / (2 * R.value))
  const col = n.active ? props.activeColor : props.baseColor
  const lit = lighten(col), drk = darken(col)
  return {
    width: sz + 'px', height: sz + 'px', marginLeft: -sz / 2 + 'px', marginTop: -sz / 2 + 'px',
    opacity: depthFade,
    background: `radial-gradient(circle at 30% 28%, #ffffff 0%, ${lit} 18%, ${col} 52%, ${drk} 100%)`,
    boxShadow: [
      `inset ${sz*0.12}px ${sz*0.12}px ${sz*0.25}px rgba(255,255,255,0.55)`,   // glossy highlight
      `inset -${sz*0.1}px -${sz*0.1}px ${sz*0.2}px rgba(0,0,0,0.35)`,           // shadow side
      `0 0 ${sz*0.4}px ${col}aa`,                                                // outer glow
      n.active ? `0 0 ${sz*0.8}px ${props.activeColor}88` : '',
    ].filter(Boolean).join(', '),
  }
}

const haloStyle = (n) => {
  const base = R.value * 0.30
  const sz = Math.max(8, base * n.sc * (n.szf || 1))
  const halo = sz * 3.4
  return {
    width: halo + 'px', height: halo + 'px', marginLeft: -halo / 2 + 'px', marginTop: -halo / 2 + 'px',
    background: `radial-gradient(circle, ${props.activeColor}cc 0%, ${props.activeColor}55 35%, ${props.activeColor}00 70%)`,
  }
}

const labelStyle = (n) => ({
  left: (R.value * 0.24 * n.sc * (n.szf || 1) + 6) + 'px',
  top: (-R.value * 0.06 * n.sc) + 'px',
  color: n.active ? props.activeColor : '#1a3a5a',
  opacity: 0.65 + 0.35 * ((n.z + R.value) / (2 * R.value)),
  fontSize: (10 + 4 * n.sc) + 'px',
})

function darken(hex) {
  const n = parseInt(hex.slice(1), 16); const r = Math.max(0, ((n >> 16) & 255) - 60); const g = Math.max(0, ((n >> 8) & 255) - 60); const b = Math.max(0, (n & 255) - 60)
  return `#${((r << 16) | (g << 8) | b).toString(16).padStart(6, '0')}`
}

const onWheel = (e) => { if (!props.interactive) return; zoom.value = Math.max(0.4, Math.min(3.2, zoom.value - e.deltaY * 0.0015)) }
const ptr = (e) => ({ x: e.clientX, y: e.clientY })
const onDown = (e) => { if (!props.interactive) return; dragging = true; dragMoved = false; lastPt = ptr(e) }
const onMove = (e) => { if (!dragging) return; const p = ptr(e); const dx = p.x - lastPt.x, dy = p.y - lastPt.y; if (Math.abs(dx) + Math.abs(dy) > 4) dragMoved = true; ay.value += dx * 0.01; ax.value -= dy * 0.01; ax.value = Math.max(-1.2, Math.min(1.2, ax.value)); lastPt = p }
const onUp = () => { dragging = false }

// Click a node → emit its data to parent (parent shows info panel + toggles pause).
const onNodeClick = (n, ev) => {
  if (!props.interactive || !n.label) { if (n.label) emit('select', n); return }
  if (dragMoved) return
  emit('select', { label: n.label, sub: n.sub, detail: n.detail, active: n.active })
}

onMounted(() => { raf = requestAnimationFrame(loop) })
onUnmounted(() => { if (raf) cancelAnimationFrame(raf) })
</script>

<style scoped>
.ac-stage { position: relative; cursor: grab; user-select: none; }
.ac-stage.interactive:active { cursor: grabbing; }
.ac-viewport { position: absolute; inset: 0; border-radius: 50%; background: radial-gradient(circle at 40% 35%, #0c1a30 0%, #060c1c 60%, #03060f 100%); }
.ac-inner-glow { position: absolute; left: 50%; top: 50%; width: 60%; height: 60%; margin-left: -30%; margin-top: -30%; border-radius: 50%; background: radial-gradient(circle, rgba(0,102,255,0.14) 0%, transparent 70%); pointer-events: none; }
.ac-bonds { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; z-index: 1; }
.ac-node-wrap { position: absolute; }
.ac-node { position: absolute; border-radius: 50%; transition: background 0.25s, box-shadow 0.25s; z-index: 10; }
.ac-halo { position: absolute; border-radius: 50%; z-index: 8; animation: halo-breathe 2.4s ease-in-out infinite; }
@keyframes halo-breathe {
  0%, 100% { transform: scale(0.85); opacity: 0.7; }
  50% { transform: scale(1.15); opacity: 1; }
}
.ac-label { position: absolute; font-size: 11px; font-weight: 600; pointer-events: none; white-space: nowrap; text-shadow: 0 1px 2px rgba(255,255,255,0.7); z-index: 12; }
.ac-nucleus { position: absolute; left: 50%; top: 50%; width: 12px; height: 12px; margin-left: -6px; margin-top: -6px; border-radius: 50%; box-shadow: 0 0 10px currentColor; pointer-events: none; z-index: 5; opacity: 0.6; }

.ac-popup {
  position: absolute; z-index: 200; width: 230px;
  background: linear-gradient(135deg, rgba(255,255,255,0.96), rgba(235,245,255,0.96));
  border: 1px solid #00b8d4; border-radius: 12px; padding: 14px;
  color: #0a2540; font-size: 12px;
  box-shadow: 0 12px 40px rgba(0,102,255,0.25), 0 0 0 1px rgba(0,184,212,0.25), inset 0 1px 0 rgba(255,255,255,0.8);
  backdrop-filter: blur(10px); pointer-events: auto;
}
.ac-popup-bar { height: 3px; background: linear-gradient(90deg, #0066ff, #00b8d4, #4d7cff); border-radius: 2px; margin-bottom: 10px; }
.ac-popup-title { font-weight: bold; color: #0066ff; font-size: 15px; }
.ac-popup-sub { color: #4a6b8a; font-family: monospace; margin-top: 2px; font-size: 11px; }
.ac-popup-detail { color: #2a4a6a; margin-top: 8px; line-height: 1.4; }
.ac-popup-status { margin-top: 8px; font-size: 11px; color: #4a6b8a; }
.ac-popup-actions { display: flex; gap: 6px; margin-top: 12px; }
.ac-popup-btn { flex: 1; padding: 6px 8px; font-size: 11px; border-radius: 6px; cursor: pointer; font-weight: 600; }
.ac-popup-btn.primary { border: 1px solid #0066ff; background: linear-gradient(180deg, #0066ff, #0046b8); color: #fff; }
.ac-popup-btn.primary:hover { box-shadow: 0 4px 14px rgba(0,102,255,0.4); }
.ac-popup-btn.ghost { border: 1px solid rgba(140,170,200,0.5); color: #4a6b8a; background: transparent; }

.pop-enter-active, .pop-leave-active { transition: all 0.22s ease; }
.pop-enter-from, .pop-leave-to { opacity: 0; transform: scale(0.85); }
</style>
