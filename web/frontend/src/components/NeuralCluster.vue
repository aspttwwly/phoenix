<template>
  <!-- True 3D neural cluster — a sphere of glowing cells rotating in space -->
  <div class="nc-stage" :style="{ width: size + 'px', height: size + 'px' }">
    <div class="nc-3d" :class="{ 'nc-fast': active }">
      <!-- Membrane (translucent cell wall) -->
      <div class="nc-membrane" :style="membraneStyle"></div>
      <!-- Inner glow core -->
      <div class="nc-inner-glow" :style="{ background: active ? 'radial-gradient(circle, rgba(0,102,255,0.35) 0%, transparent 60%)' : 'radial-gradient(circle, rgba(120,150,190,0.18) 0%, transparent 60%)' }"></div>
      <!-- Nodes (3D point cloud on a sphere) -->
      <div v-for="(n, i) in nodes" :key="i" class="nc-node" :style="nodeStyle(n)"></div>
      <!-- Central nucleus -->
      <div class="nc-nucleus" :class="{ 'breathe-glow': active }" :style="{ background: active ? '#0066ff' : '#7a96b8', boxShadow: active ? '0 0 10px #0066ff, 0 0 20px rgba(0,184,212,0.6)' : '0 0 6px rgba(120,150,190,0.4)' }"></div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  seed: { type: Number, default: 0 },
  size: { type: Number, default: 110 },
  active: { type: Boolean, default: false },
})

function mulberry32(a) {
  return function () {
    a |= 0; a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

// Fibonacci sphere distribution + jitter for organic cell-cluster look
function sphereNodes(seed, count, R) {
  const rand = mulberry32(seed * 99991 + 7)
  const ga = 2.39996323 // golden angle
  const nodes = []
  for (let k = 0; k < count; k++) {
    const y = 1 - (2 * k + 1) / count
    const r = Math.sqrt(Math.max(0, 1 - y * y))
    const theta = k * ga + rand() * 0.5
    const jitter = 0.82 + rand() * 0.3
    nodes.push({
      x: (Math.cos(theta) * r * R + (rand() - 0.5) * R * 0.15) * jitter,
      y: y * R * jitter + (rand() - 0.5) * R * 0.15,
      z: Math.sin(theta) * r * R * jitter,
      sz: R * (0.10 + rand() * 0.10),
    })
  }
  return nodes
}

const R = computed(() => props.size * 0.34)
const nodes = computed(() => sphereNodes(props.seed, 11, R.value))

const membraneStyle = computed(() => ({
  width: props.size * 0.78 + 'px',
  height: props.size * 0.78 + 'px',
  marginLeft: -(props.size * 0.39) + 'px',
  marginTop: -(props.size * 0.39) + 'px',
  background: props.active
    ? 'radial-gradient(circle, rgba(0,102,255,0.10) 30%, rgba(0,184,212,0.18) 70%, transparent 100%)'
    : 'radial-gradient(circle, rgba(140,170,200,0.06) 30%, rgba(140,170,200,0.12) 70%, transparent 100%)',
  border: '1px solid ' + (props.active ? 'rgba(0,102,255,0.25)' : 'rgba(140,170,200,0.18)'),
}))

const nodeStyle = (n) => ({
  transform: `translate3d(${n.x.toFixed(1)}px, ${n.y.toFixed(1)}px, ${n.z.toFixed(1)}px)`,
  width: n.sz.toFixed(1) + 'px',
  height: n.sz.toFixed(1) + 'px',
  marginLeft: (-n.sz / 2).toFixed(1) + 'px',
  marginTop: (-n.sz / 2).toFixed(1) + 'px',
  background: props.active ? 'radial-gradient(circle at 30% 30%, #4d9cff, #0066ff 60%, #003a99)' : 'radial-gradient(circle at 30% 30%, #cfe0f5, #7a96b8 60%, #4a6b8a)',
  boxShadow: props.active ? '0 0 6px rgba(0,184,212,0.7)' : '0 0 3px rgba(120,150,190,0.3)',
})
</script>

<style scoped>
.nc-stage { perspective: 320px; position: relative; }
.nc-3d {
  position: absolute; inset: 0;
  transform-style: preserve-3d;
  animation: nc-spin 16s linear infinite;
}
.nc-fast { animation-duration: 7s; }
@keyframes nc-spin {
  0% { transform: rotateX(-15deg) rotateY(0deg); }
  100% { transform: rotateX(-15deg) rotateY(360deg); }
}
.nc-membrane, .nc-inner-glow {
  position: absolute; left: 50%; top: 50%;
  border-radius: 50%;
}
.nc-inner-glow { width: 60%; height: 60%; margin-left: -30%; margin-top: -30%; }
.nc-node {
  position: absolute; left: 50%; top: 50%;
  border-radius: 50%;
  transform-style: preserve-3d;
}
.nc-nucleus {
  position: absolute; left: 50%; top: 50%;
  width: 14px; height: 14px; margin-left: -7px; margin-top: -7px;
  border-radius: 50%;
}
</style>
