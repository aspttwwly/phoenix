<template>
  <article class="metric-card">
    <span class="metric-label">{{ label }}</span>
    <strong class="metric-value" :class="{ 'metric-muted': !ok }">{{ value }}</strong>
    <span class="metric-rule" :class="{ 'metric-muted-rule': !ok }" aria-hidden="true"></span>
  </article>
</template>

<script setup>
defineProps({
  label: String,
  value: { type: [String, Number], default: '—' },
  ok: { type: Boolean, default: true },
})
</script>

<style scoped>
.metric-card{position:relative;display:flex;flex-direction:column;justify-content:space-between;min-height:132px;padding:22px 24px;border:1px solid #c2c4bc;background:#f8f8f4;transition:background 180ms ease}.metric-card:hover{background:#f0f2e7}.metric-label{font-size:12px;color:#62645e}.metric-value{font-size:34px;font-weight:500;letter-spacing:-1.5px;line-height:1.2;color:#1e1e1e;margin-top:16px;overflow-wrap:anywhere}.metric-rule{position:absolute;width:24px;height:3px;background:#c4e817;right:24px;top:24px}.metric-muted{color:#7a7d74}.metric-muted-rule{background:#c2c4bc}@media(prefers-reduced-motion:reduce){.metric-card{transition:none}}
.metric-card{min-width:0}
</style>
