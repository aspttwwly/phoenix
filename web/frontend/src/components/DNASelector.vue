<template>
  <!-- DNA Double Helix — scalable, the living genetic strand of oracles -->
  <div class="panel-accent rounded-2xl p-5 relative" :style="{ height: height + 'px' }">
    <div class="flex items-center justify-between mb-3">
      <div class="text-[10px] tracking-[0.25em] uppercase text-faint">Genetic Assembly</div>
      <div class="text-sm font-semibold" :style="{ color: activeCount ? '#0066ff' : '#8aa6c0' }">{{ activeCount }}/{{ total }} bound</div>
    </div>

    <div class="dna-stage relative" :style="{ height: (height - 70) + 'px' }">
      <div class="dna-helix absolute" style="left: 50%; top: 0; width: 4px; height: 100%; margin-left: -2px;">
        <div v-for="(rung, i) in helix.rungs" :key="i"
          class="dna-rung"
          :style="rungTransform(rung, i)"
          @click="toggle(i)"
        >
          <!-- connecting bar -->
          <div class="absolute rounded-full transition-all"
            :style="{
              width: rungLength + 'px', height: '5px',
              left: (-rungLength/2) + 'px', top: '-2.5px',
              background: isActive(i) ? 'linear-gradient(90deg, #0066ff, #00b8d4, #4d9cff)' : 'rgba(140,170,200,0.45)',
              boxShadow: isActive(i) ? '0 0 12px rgba(0,102,255,0.6)' : 'none',
              cursor: 'pointer',
            }"
          ></div>
          <!-- strand A node -->
          <div class="absolute rounded-full"
            :style="{ width: '14px', height: '14px', left: (-rungLength/2 - 5) + 'px', top: '-7px', background: isActive(i) ? 'radial-gradient(circle at 30% 30%, #4d9cff, #0066ff)' : '#b8cce4', boxShadow: isActive(i) ? '0 0 10px #0066ff' : 'none' }"
          ></div>
          <!-- strand B node -->
          <div class="absolute rounded-full"
            :style="{ width: '14px', height: '14px', left: (rungLength/2 - 5) + 'px', top: '-7px', background: isActive(i) ? 'radial-gradient(circle at 30% 30%, #4dd9ff, #00b8d4)' : '#b8cce4', boxShadow: isActive(i) ? '0 0 10px #00b8d4' : 'none' }"
          ></div>
          <!-- label -->
          <div class="absolute text-xs whitespace-nowrap font-medium"
            :style="{ left: (rungLength/2 + 12) + 'px', top: '-8px', color: isActive(i) ? '#0066ff' : 'rgba(74,107,138,0.7)', pointerEvents: 'none' }"
          >{{ modelName(i) }}</div>
        </div>
      </div>
    </div>

    <div class="mt-2 text-[10px] text-center text-faint">Click a rung to bind / unbind an oracle to the strand</div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { dnaHelix } from '../mechanics.js'

const props = defineProps({
  models: { type: Object, default: () => ({}) },
  selected: { type: Array, default: () => [] },
  height: { type: Number, default: 340 },
  rungLength: { type: Number, default: 120 },
})
const emit = defineEmits(['toggle'])

const modelList = computed(() => Object.keys(props.models))
const total = computed(() => modelList.value.length)
const helix = computed(() => dnaHelix(Math.max(modelList.value.length, 1), 1.5))
const isActive = (i) => props.selected.includes(modelList.value[i])
const activeCount = computed(() => props.selected.length)
const modelName = (i) => modelList.value[i] || `oracle-${i}`

// Scale rung vertical spacing to fill the container height.
const rungTransform = (rung, i) => {
  const innerH = props.height - 80
  const y = rung.y * innerH
  return { transform: `translateY(${y}px) rotateY(${rung.angle}deg)`, top: '0px' }
}

const toggle = (i) => emit('toggle', modelList.value[i])
</script>
