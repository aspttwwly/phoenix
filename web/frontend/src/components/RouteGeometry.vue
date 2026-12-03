<template>
  <aside ref="ambientElement" class="route-geometry" :class="{ 'is-wander-paused': wanderPaused }" aria-hidden="true" :data-scene="scene" :data-context="routePath" :data-layout="composition.layout" :data-chrome="composition.chrome" :data-frame="composition.frame" :data-wandering="composition.wander ? 'true' : undefined">
    <div class="geometry-ambient-frame"><WorkspaceArt :scene="scene" :frame="composition.frame" :zoom="composition.zoom || 1" :fit="composition.fit || 'auto'" compact variant="route" :seed="`${routePath}:${optionKey}`" /></div>
    <span class="route-geometry-caption">{{ $t('随选择变化') }} ↗</span>
  </aside>
</template>
<script setup>
import { computed, ref, inject, onMounted, onUnmounted } from 'vue'
import WorkspaceArt from './WorkspaceArt.vue'
import { routeGeometryScene } from '../workspaceChrome.js'
import { routeGeometryPresentation } from '../geometryPresentation.js'
const props = defineProps({ routePath: { type: String, required: true }, optionKey: { type: String, default: '' }, presentation: { type: Object, default: null } })
const scene = computed(() => routeGeometryScene(props.routePath, props.optionKey))
const composition = computed(() => props.presentation || routeGeometryPresentation(props.routePath, props.optionKey))
const ambientElement = ref(null)
const reduceMotion = inject('workspaceReduceMotion', ref(true))
const hidden = ref(false), inViewport = ref(true)
const wanderPaused = computed(() => reduceMotion.value || hidden.value || !inViewport.value)
let observer
const syncVisibility = () => { hidden.value = document.visibilityState === 'hidden' }
onMounted(() => {
  syncVisibility()
  document.addEventListener('visibilitychange', syncVisibility)
  if (typeof IntersectionObserver === 'function' && ambientElement.value) {
    // Observe the stable background area, not the travelling artwork: pausing
    // when the artwork leaves the viewport would prevent it returning.
    observer = new IntersectionObserver(entries => {
      const entry = entries.find(item => item.target === ambientElement.value)
      if (entry) inViewport.value = entry.isIntersecting
    }, { rootMargin: '60px', threshold: 0 })
    observer.observe(ambientElement.value)
  }
})
onUnmounted(() => { observer?.disconnect(); document.removeEventListener('visibilitychange', syncVisibility) })
</script>
