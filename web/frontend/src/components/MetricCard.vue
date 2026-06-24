<template>
  <div class="p-4">
    <div class="flex items-center justify-between px-3 py-2 bg-gray-900 rounded-lg border border-gray-800 mb-4">
      <div class="flex items-center gap-2 text-sm">
        <span :class="ok ? 'text-green-400' : 'text-gray-500'">{{ label }}</span>
        <span class="text-lg font-semibold text-gray-100">{{ value }}</span>
      </div>
    </div>
  </div>
</template>

<script setup>
defineProps({
  label: String,
  value: { type: [String, Number], default: '—' },
  ok: { type: Boolean, default: true },
})
</script>
