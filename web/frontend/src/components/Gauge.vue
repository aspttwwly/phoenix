<template>
  <!-- Analog pressure gauge — a real instrument, not a number on a card -->
  <div class="panel rounded-2xl p-4 relative overflow-hidden rise-in" :style="{ animationDelay: delay + 's' }">
    <div class="rivet absolute top-2 left-2"></div>
    <div class="rivet absolute top-2 right-2"></div>

    <div class="flex items-center justify-between mb-2">
      <span class="text-lg" :style="{ filter: `drop-shadow(0 0 6px ${gauge.color})` }">{{ gauge.icon }}</span>
      <span class="text-[9px] tracking-[0.2em] uppercase text-faint">{{ gauge.label }}</span>
    </div>

    <!-- Dial -->
    <div class="relative mx-auto" style="width: 110px; height: 70px;">
      <svg viewBox="0 0 110 65" class="w-full h-full">
        <path d="M 10 60 A 45 45 0 0 1 100 60" fill="none" stroke="#d8e6f4" stroke-width="6"/>
        <path :d="arcPath" fill="none" :stroke="gauge.color" stroke-width="6" stroke-linecap="round"
              :style="{ filter: `drop-shadow(0 0 5px ${gauge.color})` }"/>
        <line v-for="t in 9" :key="t"
          :x1="tickX(t, 50)" :y1="tickY(t, 50)" :x2="tickX(t, 45)" :y2="tickY(t, 45)"
          stroke="#8aa6c0" stroke-width="1"/>
        <g :style="{ transform: `rotate(${needleAngle}deg)`, transformOrigin: '55px 60px', transition: 'transform 1s cubic-bezier(0.4,0,0.2,1)' }">
          <line x1="55" y1="60" x2="55" y2="20" :stroke="gauge.color" stroke-width="2.5" stroke-linecap="round" :style="{ filter: `drop-shadow(0 0 4px ${gauge.color})` }"/>
          <circle cx="55" cy="60" r="3.5" fill="#eaf2fb" :stroke="gauge.color" stroke-width="2"/>
        </g>
      </svg>
    </div>

    <div class="text-center mt-1">
      <span class="text-2xl font-bold" :style="{ color: gauge.color, textShadow: `0 0 10px ${gauge.color}40` }">{{ gauge.value }}</span>
      <span class="text-sm ml-0.5 text-faint">{{ gauge.unit }}</span>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
const props = defineProps({
  gauge: { type: Object, required: true },
  delay: { type: Number, default: 0 },
})

// Arc from 0% to pct% (sweep 180deg, from left to right)
const pct = computed(() => Math.max(0, Math.min(100, props.gauge.pct || 0)))

// Needle angle: 0% = -90deg (pointing left), 100% = +90deg (pointing right)
const needleAngle = computed(() => -90 + (pct.value / 100) * 180)

// Filled arc path (semicircle from angle -180 to angle -180 + pct*180)
// Using SVG arc. Start at left (10,60), end at point on arc at given pct.
const arcEnd = computed(() => {
  const angle = Math.PI + (pct.value / 100) * Math.PI // PI = left, 2PI = right
  return { x: 55 + 45 * Math.cos(angle), y: 60 + 45 * Math.sin(angle) }
})
const arcPath = computed(() => {
  const e = arcEnd.value
  const large = pct.value > 50 ? 1 : 0
  return `M 10 60 A 45 45 0 ${large} 1 ${e.x.toFixed(2)} ${e.y.toFixed(2)}`
})

// Tick marks along the arc
const tickX = (t, r) => {
  const angle = Math.PI + (t / 9) * Math.PI
  return 55 + r * Math.cos(angle)
}
const tickY = (t, r) => {
  const angle = Math.PI + (t / 9) * Math.PI
  return 60 + r * Math.sin(angle)
}
</script>
