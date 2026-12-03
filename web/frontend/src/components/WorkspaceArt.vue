<template>
  <div ref="artElement" class="workspace-art geometry-window" :class="{ 'geometry-window--compact': compact, 'geometry-window--route': variant === 'route', 'is-paused': paused, 'is-reduced': reduceMotion }" :data-scene="descriptor.id" :data-variant="variantKey" :data-frame="framing.id" :data-zoom="normalizedZoom" :title="mathInfo" :style="rotationStyle" aria-hidden="true">
    <div class="art-caption"><span class="window-glyph">▧</span><span class="art-figure">[ FIG. {{ descriptor.figure }} ]</span><span class="window-glyph">⌘</span></div>
    <div class="geometry-viewport"><svg :viewBox="framing.viewBox" :preserveAspectRatio="viewportAspectRatio" fill="none" class="art-geometry geometry-canvas">
      <svg viewBox="0 0 500 500" width="500" height="500" class="geometry-coordinate-space">
      <defs><pattern :id="gridId" width="25" height="25" patternUnits="userSpaceOnUse"><circle cx="12.5" cy="12.5" r=".8" fill="currentColor" opacity=".25" /></pattern></defs>
      <rect x="0" y="0" width="500" height="500" :fill="`url(#${gridId})`" />
      <g class="geometry-scale" :transform="zoomTransform"><g class="geometry-projection"><path v-for="(path, index) in layers" :key="index" :d="path" class="geometry-ink" :class="{ 'is-front': activeLayer === index }" :data-geometry-layer="index" stroke="currentColor" stroke-width=".72" stroke-linejoin="round" stroke-linecap="round" @transitionend="finishFade($event, index)" /></g></g>
      <path d="M13 30V13h17m440 0h17v17M13 470v17h17m440 0h17v-17" stroke="currentColor" opacity=".4" />
      </svg>
    </svg></div>
    <div class="art-footer"><span>{{ geometryTitle }}</span><span>PHOENIX / {{ descriptor.figure }}</span></div>
  </div>
</template>

<script setup>
import { computed, inject, ref, watch, onMounted, onUnmounted, useId } from 'vue'
import { GEOMETRY_SCENES, cachedGeometryPath, createGeometryRotation, geometryVariant } from '../geometryScenes.js'
import { geometryFrame } from '../geometryFraming.js'
import { getLocale } from '../i18n.js'

const props = defineProps({ scene: { type: String, default: 'ribbon' }, frame: { type: String, default: 'full' }, zoom: { type: Number, default: 1 }, fit: { type: String, default: 'auto' }, compact: Boolean, variant: { type: String, default: 'hero' }, seed: { type: [String, Number], default: '' } })
const reduceMotion = inject('workspaceReduceMotion', ref(true))
const descriptor = computed(() => GEOMETRY_SCENES.find(item => item.id === props.scene) || GEOMETRY_SCENES[0])
const framing = computed(() => geometryFrame(props.frame))
const viewportAspectRatio = computed(() => props.fit === 'cover' ? 'xMidYMid slice' : props.fit === 'contain' || framing.value.id === 'full' ? 'xMidYMid meet' : 'xMidYMid slice')
const normalizedZoom = computed(() => typeof props.zoom === 'number' && Number.isFinite(props.zoom) ? Math.min(3, Math.max(1, props.zoom)) : 1)
const zoomTransform = computed(() => `translate(250 250) scale(${normalizedZoom.value}) translate(-250 -250)`)
const gridId = `geometry-grid-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
const variantKey = computed(() => geometryVariant(props.variant, props.seed))
const linework = computed(() => cachedGeometryPath(descriptor.value.id, props.variant, props.seed))
const geometryTitle = computed(() => getLocale() === 'en' ? descriptor.value.title : descriptor.value.titleZh)
const mathInfo = computed(() => `${geometryTitle.value}\n${getLocale() === 'en' ? framing.value.labelEn : framing.value.labelZh}\n${descriptor.value.formula}\n${getLocale() === 'en' ? descriptor.value.note : descriptor.value.noteZh}`)
const rotation = createGeometryRotation()
const rotationStyle = Object.freeze({ '--geometry-axis-x': rotation.x, '--geometry-axis-y': rotation.y, '--geometry-axis-z': rotation.z,
  '--geometry-angle-from': `${rotation.phase}deg`, '--geometry-angle-to': `${rotation.phase + rotation.direction * 360}deg`, '--geometry-period': `${rotation.seconds}s` })
const artElement = ref(null)
const hidden = ref(false)
const inViewport = ref(true)
const paused = computed(() => reduceMotion.value || hidden.value || !inViewport.value)
// Exactly two DOM paths, even during rapid selection. CSS blends cached endpoints;
// neither Vue nor JavaScript recalculates coordinates on animation frames.
const layers = ref([linework.value, '']), activeLayer = ref(0)
let observer = null, live = true
const settle = () => { layers.value = [linework.value, '']; activeLayer.value = 0 }
watch(linework, path => {
  if (paused.value) return settle()
  const next = 1 - activeLayer.value, copy = [...layers.value]
  copy[next] = path; layers.value = copy; activeLayer.value = next
})
watch(paused, value => { if (value) settle() })
const finishFade = (event, index) => {
  if (event.propertyName !== 'opacity' || index !== activeLayer.value) return
  const copy = [...layers.value]; copy[1 - index] = ''; layers.value = copy
}
const syncVisibility = () => { hidden.value = document.visibilityState === 'hidden' }
onMounted(() => {
  syncVisibility()
  document.addEventListener('visibilitychange', syncVisibility)
  if (typeof IntersectionObserver === 'function' && artElement.value) {
    observer = new IntersectionObserver(entries => {
      if (!live) return
      const entry = entries.find(item => item.target === artElement.value)
      if (entry) inViewport.value = entry.isIntersecting
    }, { rootMargin: '60px', threshold: .01 })
    observer.observe(artElement.value)
  }
})
onUnmounted(() => { live = false; observer?.disconnect(); document.removeEventListener('visibilitychange', syncVisibility) })
</script>

<style scoped>
.geometry-viewport{position:relative;width:100%;overflow:hidden}
.geometry-window{transform:none;background:#e5e6de;overflow:hidden}.geometry-window .art-caption{height:31px;padding:6px 11px;background:#d9dbd0;border-bottom:1px solid var(--ink)}.geometry-window .art-figure{font:12px var(--mono);letter-spacing:.06em}.geometry-window .window-glyph{font-size:15px;line-height:1}.geometry-canvas{aspect-ratio:var(--geometry-canvas-ratio,1);max-height:410px;background:#e7e9df;color:var(--ink);perspective:1200px}.geometry-coordinate-space{max-width:none;max-height:none;overflow:visible;perspective:1200px}.geometry-projection{transform-box:view-box;transform-origin:250px 250px;transform:rotate3d(var(--geometry-axis-x),var(--geometry-axis-y),var(--geometry-axis-z),var(--geometry-angle-from));animation:geometry-turn var(--geometry-period) linear infinite;opacity:.84}.geometry-ink{opacity:0;transition:opacity 220ms ease}.geometry-ink.is-front{opacity:1}.geometry-window .art-footer{padding:10px 12px;font-size:11px;background:#dfe2d4;gap:8px}.geometry-window .art-footer>span:first-child{min-width:0;overflow-wrap:anywhere}.geometry-window .art-footer>span:last-child{flex-shrink:0}.geometry-window--compact .geometry-canvas{max-height:none}.is-paused .geometry-projection{animation-play-state:paused}.is-paused .geometry-ink{transition:none}
@keyframes geometry-turn{from{transform:rotate3d(var(--geometry-axis-x),var(--geometry-axis-y),var(--geometry-axis-z),var(--geometry-angle-from))}to{transform:rotate3d(var(--geometry-axis-x),var(--geometry-axis-y),var(--geometry-axis-z),var(--geometry-angle-to))}}
@media(max-width:800px){.geometry-canvas{max-height:340px}.geometry-window--compact .geometry-canvas{max-height:280px}}
@media(prefers-reduced-motion:reduce){.geometry-projection{animation:none}}
.geometry-window .art-caption{height:auto;min-height:36px}
.geometry-window--compact .art-caption{display:grid;grid-template-columns:14px minmax(0,1fr) 14px;gap:6px;padding-inline:8px}
.geometry-window--compact .art-figure{font-size:11px;line-height:1.4;letter-spacing:.02em;text-align:center;white-space:nowrap}
.geometry-window--compact .window-glyph{font-size:12px;text-align:center}
.geometry-window--compact .art-footer{display:grid;grid-template-columns:minmax(0,1fr);gap:3px;padding:8px 9px;line-height:1.5}
.geometry-window--compact .art-footer>span:first-child{overflow:hidden;white-space:nowrap;overflow-wrap:normal;text-overflow:ellipsis}
.geometry-window--compact .art-footer>span:last-child{justify-self:end;white-space:nowrap}
@media(max-width:800px){.geometry-window--route.geometry-window--compact .art-caption,.geometry-window--route.geometry-window--compact .art-footer{display:none}}
</style>
