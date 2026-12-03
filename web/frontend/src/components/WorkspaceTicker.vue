<template>
  <section class="workspace-ticker" :class="{ 'is-static': reduceMotion, 'is-manually-paused': paused || hidden }" :aria-label="$t('工作摘要')" aria-live="off">
    <div class="ticker-inner">
      <span class="ticker-label" aria-hidden="true">PHOENIX / BRIEF</span>
      <div class="ticker-viewport" tabindex="0" :aria-label="$t('指向或聚焦可暂停；动态关闭时可横向查看。')">
        <div class="ticker-track" :style="{ '--ticker-duration': `${duration}s` }">
          <div class="ticker-copy"><span v-for="item in items" :key="item.id" :class="`ticker-item ticker-item--${item.id}`">{{ item.text }}</span></div>
          <div class="ticker-copy ticker-copy--duplicate" aria-hidden="true"><span v-for="item in items" :key="item.id" :class="`ticker-item ticker-item--${item.id}`">{{ item.text }}</span></div>
        </div>
      </div>
      <button type="button" class="ticker-pause" :disabled="reduceMotion" :aria-pressed="paused" :aria-label="$t(paused ? '继续字幕滚动' : '暂停字幕滚动')" :title="$t(paused ? '摘要已暂停；也可使用方向键查看。' : '暂停字幕滚动')" @click="paused = !paused"><span aria-hidden="true">{{ paused ? '▶' : 'Ⅱ' }}</span></button>
    </div>
  </section>
</template>
<script setup>
import { computed, inject, onMounted, onUnmounted, ref, shallowRef } from 'vue'
import taskApi from '../taskApi.js'
import { workspaceReads } from '../workspaceReadFeed.js'
import { buildWorkspaceTicker } from '../workspaceChrome.js'

const props = defineProps({ preferredTaskId: { type: String, default: '' }, connected: Boolean })
const reduceMotion = inject('workspaceReduceMotion', ref(true))
const paused = ref(false)
const hidden = ref(false)
const records = shallowRef(workspaceReads.snapshot())
const items = computed(() => buildWorkspaceTicker(records.value, props.preferredTaskId, props.connected))
const duration = computed(() => Math.max(45, Math.min(120, items.value.reduce((sum, item) => sum + item.text.length, 0) * .32)))
let unsubscribe = null
const syncVisibility = () => { hidden.value = typeof document !== 'undefined' && document.visibilityState === 'hidden' }
onMounted(() => {
  syncVisibility()
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', syncVisibility)
  unsubscribe = workspaceReads.subscribe(value => { records.value = value })
  // One initial read. Further updates reuse GETs made by existing pages.
  taskApi.request('/tasks').catch(() => {})
})
onUnmounted(() => { unsubscribe?.(); if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', syncVisibility) })
</script>
