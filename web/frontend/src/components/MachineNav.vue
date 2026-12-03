<template>
  <div class="flex flex-col items-center" style="width: 480px;">
    <!-- Engaged module readout — big icon matching cluster scale -->
    <div class="panel rounded-t-2xl px-5 py-3 w-full relative flex items-center justify-center gap-3">
      <div class="rivet absolute top-1.5 left-1.5"></div>
      <div class="rivet absolute top-1.5 right-1.5"></div>
      <div class="rivet absolute bottom-1.5 left-1.5"></div>
      <div class="rivet absolute bottom-1.5 right-1.5"></div>
      <span class="text-[9px] tracking-[0.2em] font-bold px-2 py-0.5 rounded-full" :style="{ color: activeModule ? moduleColor(activeIndex) : '#0066ff', border: '1px solid ' + (activeModule ? moduleColor(activeIndex) : '#0066ff') + '55' }">▼ ACTIVE</span>
      <div>
        <div class="text-[10px] tracking-[0.3em] uppercase text-faint">Engaged Module</div>
        <div class="text-xl font-bold tracking-wide" :style="{ color: activeModule ? moduleColor(activeIndex) : '#0066ff' }">{{ activeModule?.meta?.label ?? '—' }}</div>
      </div>
    </div>

    <!-- Cluster assembly — no center gear, pure organic, zoomable -->
    <div class="schematic-bg panel relative overflow-hidden" style="width: 480px; height: 460px;">
      <div class="absolute inset-0 flex items-center justify-center">
        <div :style="{ transform: `scale(${navZoom})`, transformOrigin: 'center', transition: 'transform 0.3s ease' }" class="relative" style="width: 480px; height: 460px;">
      <!-- Decorative rings -->
      <div class="absolute inset-8 rounded-full border-2 border-dashed spin-cw" style="border-color: rgba(0,102,255,0.10);"></div>
      <div class="absolute inset-20 rounded-full border spin-ccw" style="border-color: rgba(0,184,212,0.10);"></div>

      <!-- Central nucleus (no gear — harmonious with atom theme) -->
      <div class="absolute breathe-glow rounded-full" style="left:50%; top:50%; width:22px; height:22px; margin-left:-11px; margin-top:-11px; background:radial-gradient(circle at 30% 30%, #4dd9ff, #0066ff 60%, #003a99); box-shadow:0 0 14px #0066ff, 0 0 30px rgba(0,184,212,0.6);"></div>

      <!-- Module atom clusters -->
      <div v-for="(mod, i) in modules" :key="mod.path"
        class="gear-module" :class="{ active: isActive(i) }" :style="moduleStyle(i)" @click="select(i)">
        <div class="absolute" :style="armStyle(i)"></div>
        <div class="absolute" style="left:50%; top:50%; width:128px; height:128px; margin-left:-64px; margin-top:-64px;">
          <AtomCluster :seed="i" :size="128" :base-color="moduleColor(i)" :active-set="isActive(i) ? ['x'] : []" :auto-rotate="true" :show-labels="false" :transparent="true" />
        </div>
        <!-- text-only label, pulled inward toward center -->
        <div class="absolute px-2.5 py-0.5 rounded-full text-xs font-semibold"
          :style="labelPillStyle(i)">
          <span :style="{ color: isActive(i) ? moduleColor(i) : '#4a6b8a' }">{{ mod.meta.label }}</span>
        </div>
      </div>
      </div>
      </div>

      <!-- Zoom controls (overlay, top-right) -->
      <div class="absolute top-2 right-2 flex items-center gap-1 panel rounded-lg px-1.5 py-1">
        <button @click="navZoom = Math.max(0.55, navZoom - 0.1)" class="w-6 h-6 rounded text-sm font-bold text-ink hover:bg-blue-100 flex items-center justify-center">−</button>
        <button @click="navZoom = 1" class="text-[9px] text-faint px-1 hover:text-ink">fit</button>
        <button @click="navZoom = Math.min(1.6, navZoom + 0.1)" class="w-6 h-6 rounded text-sm font-bold text-ink hover:bg-blue-100 flex items-center justify-center">+</button>
      </div>
    </div>

    <div class="panel rounded-b-2xl px-5 py-2 w-full flex items-center justify-between text-xs">
      <div class="flex items-center gap-2 text-faint"><div class="rivet"></div><span class="tracking-wider uppercase">Engine</span></div>
      <div class="flex items-center gap-2">
        <span class="relative flex w-2 h-2">
          <span v-if="connected" class="absolute inline-flex h-full w-full rounded-full bg-green-400 opacity-75 animate-ping"></span>
          <span class="relative inline-flex rounded-full h-2 w-2" :class="connected ? 'bg-green-500' : 'bg-red-500'"></span>
        </span>
        <span :class="connected ? 'text-green-600' : 'text-red-500'">{{ connected ? 'POWER' : 'OFFLINE' }}</span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue'
import AtomCluster from './AtomCluster.vue'

const props = defineProps({
  modules: { type: Array, required: true },
  activeIndex: { type: Number, default: 0 },
  connected: { type: Boolean, default: false },
})
const emit = defineEmits(['select'])

const navZoom = ref(0.9) // default slightly zoomed-out so labels fit
const N = computed(() => props.modules.length || 1)
const ringR = 128
const MODULE_COLORS = ['#4d7cff', '#00b8d4', '#7c5cff', '#00b894', '#ff8a3d', '#e84a8a', '#5cb85c', '#9b6dff']
const moduleColor = (i) => MODULE_COLORS[i % MODULE_COLORS.length]
const moduleAngle = (i) => -90 + (i * 360 / N.value)
const assemblyAngle = computed(() => -props.activeIndex * (360 / N.value))
const isActive = (i) => i === props.activeIndex
const activeModule = computed(() => props.modules[props.activeIndex])
const select = (i) => emit('select', i)
const totalAngle = (i) => moduleAngle(i) + assemblyAngle.value

const moduleStyle = (i) => ({
  width: '0px', height: '0px',
  transform: `rotate(${totalAngle(i)}deg) translate(${ringR}px) rotate(${-totalAngle(i)}deg)`,
  transition: 'transform 1.1s cubic-bezier(0.5, 0, 0.2, 1)',
})
const armStyle = (i) => ({
  width: ringR + 'px', height: '2px', left: '0px', top: '-1px',
  background: 'linear-gradient(90deg, rgba(0,102,255,0.18), rgba(0,184,212,0.04))',
  transform: `rotate(${totalAngle(i)}deg)`, transformOrigin: '0 0',
  transition: 'transform 1.1s cubic-bezier(0.5, 0, 0.2, 1)',
})
// Text label pulled inward toward center (inner ring).
const labelPillStyle = (i) => {
  const a = (totalAngle(i) * Math.PI) / 180
  const labelR = ringR - 44 // closer to center than the cluster
  const x = Math.cos(a) * labelR, y = Math.sin(a) * labelR
  return {
    left: '50%', top: '50%',
    transform: `translate(calc(-50% + ${x}px), calc(-50% + ${y}px))`,
    transition: 'transform 1.1s cubic-bezier(0.5, 0, 0.2, 1)',
    background: 'rgba(255,255,255,0.92)', backdropFilter: 'blur(4px)',
    border: '1px solid ' + (isActive(i) ? moduleColor(i) + '99' : 'rgba(140,170,200,0.45)'),
    boxShadow: isActive(i) ? `0 2px 12px ${moduleColor(i)}55` : '0 2px 6px rgba(10,37,64,0.1)',
    zIndex: 20, whiteSpace: 'nowrap',
  }
}
</script>
