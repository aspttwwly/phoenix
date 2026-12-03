<template>
  <div class="glass-ember rounded-2xl p-5 relative overflow-hidden group hover:scale-[1.03] transition-transform fade-rise"
    :style="{ animationDelay: delay + 's', '--glow': card.color }"
  >
    <!-- Glow aura -->
    <div class="absolute -top-8 -right-8 w-24 h-24 rounded-full opacity-20 blur-2xl transition-opacity group-hover:opacity-40"
      :style="{ background: card.color }"
    ></div>

    <div class="relative z-10">
      <div class="flex items-center justify-between mb-3">
        <span class="text-2xl" :style="{ filter: `drop-shadow(0 0 8px ${card.color})` }">{{ card.icon }}</span>
        <div class="w-1.5 h-1.5 rounded-full breathe" :style="{ background: card.color, boxShadow: `0 0 10px ${card.color}` }"></div>
      </div>
      <div class="text-3xl font-bold mb-1" :style="{ color: card.color, textShadow: `0 0 20px ${card.color}80` }">
        {{ card.value ?? '—' }}
      </div>
      <div class="text-sm font-medium text-purple-200/80">{{ card.label }}</div>
      <div class="text-[10px] text-purple-400/40 mt-0.5 tracking-wide uppercase">{{ card.sublabel }}</div>
    </div>
  </div>
</template>

<script setup>
defineProps({
  card: { type: Object, required: true },
  delay: { type: Number, default: 0 },
})
</script>
