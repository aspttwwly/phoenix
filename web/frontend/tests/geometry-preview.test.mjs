import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import vm from 'node:vm'
import { ref, reactive, computed, watch, effectScope, nextTick, readonly, isReadonly } from 'vue'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import { GEOMETRY_SCENES, createGeometry, geometryPath, cachedGeometryPath, createGeometryRotation, geometryVariant } from '../src/geometryScenes.js'
import { t, locale, getLocale, toggleLocale } from '../src/i18n.js'

// Run the shipped handlers and watchers with deterministic browser fixtures.
// These tests do not mount a browser, navigate, or call the application service.
function component(relative, dependencies, exposed) {
  const filename = new URL(`../src/${relative}`, import.meta.url)
  const { descriptor, errors } = parse(fs.readFileSync(filename, 'utf8'), { filename: filename.pathname })
  assert.deepEqual(errors, [])
  const script = compileScript(descriptor, { id: relative })
  const template = compileTemplate({ source: descriptor.template.content, filename: filename.pathname, id: relative,
    compilerOptions: { bindingMetadata: script.bindings } })
  assert.deepEqual(template.errors, [])
  const mounted = [], unmounted = [], scope = effectScope()
  const source = descriptor.scriptSetup.content.replace(/^import .*$/gm, '')
  const state = scope.run(() => vm.runInNewContext(`${source}\n;({${exposed.join(',')}})`, {
    ref, reactive, computed, watch, readonly, nextTick, t, locale, getLocale, toggleLocale, document: { title: '' }, onMounted: callback => mounted.push(callback),
    onUnmounted: callback => unmounted.push(callback), ...dependencies,
  }))
  return { state, mount() { mounted.forEach(callback => callback()) }, unmount() { unmounted.forEach(callback => callback()); scope.stop() } }
}

function home() {
  let reads = 0
  const harness = component('views/HomeView.vue', {
    GEOMETRY_SCENES,
    loadWorkspaceOverview() { reads += 1; throw Error('Preview must not load records') },
  }, ['pinnedGeometry', 'hoveredGeometry', 'focusedGeometry', 'activeGeometry', 'geometryAt',
    'previewGeometry', 'focusGeometry', 'clearGeometryHover', 'clearGeometryFocus', 'recordPinnedGeometry', 'recordHoveredGeometry',
    'recordFocusedGeometry', 'preferredRecordGeometry', 'activeRecordGeometry', 'previewRecordGeometry', 'focusRecordGeometry', 'clearRecordHover', 'clearRecordFocus'])
  return { ...harness, get reads() { return reads } }
}

function browserFixture() {
  let id = 0
  const pending = new Map(), listeners = new Map()
  const document = {
    visibilityState: 'visible',
    addEventListener(type, callback) { if (!listeners.has(type)) listeners.set(type, new Set()); listeners.get(type).add(callback) },
    removeEventListener(type, callback) { listeners.get(type)?.delete(callback) },
  }
  return {
    document, pending, listeners,
    requestAnimationFrame(callback) { const handle = ++id; pending.set(handle, callback); return handle },
    cancelAnimationFrame(handle) { pending.delete(handle) },
    frame(timestamp) { const callbacks = [...pending.values()]; pending.clear(); callbacks.forEach(callback => callback(timestamp)) },
    visibility(value) { document.visibilityState = value; [...(listeners.get('visibilitychange') || [])].forEach(callback => callback()) },
  }
}

function artwork({ scene = 'ribbon', reduced = false, id = 'fixture-1', variant = 'hero', seed = '' } = {}) {
  const browser = browserFixture(), props = reactive({ scene, compact: false, variant, seed }), reduceMotion = ref(reduced)
  let observerCallback = null, disconnected = false, observed = null
  const harness = component('components/WorkspaceArt.vue', {
    GEOMETRY_SCENES, cachedGeometryPath, createGeometryRotation, geometryVariant,
    defineProps: () => props, inject: (_key, fallback) => reduceMotion || fallback, useId: () => id,
    document: browser.document, requestAnimationFrame: browser.requestAnimationFrame, cancelAnimationFrame: browser.cancelAnimationFrame,
    IntersectionObserver: class { constructor(callback) { observerCallback = callback } observe(element) { observed = element } disconnect() { disconnected = true } },
  }, ['descriptor', 'linework', 'hidden', 'gridId', 'artElement', 'paused', 'layers', 'activeLayer', 'inViewport', 'finishFade', 'rotationStyle'])
  harness.state.artElement.value = {}
  return { ...harness, browser, props, reduceMotion, intersection(value) { observerCallback?.([{ target: observed, isIntersecting: value }]) }, get disconnected() { return disconnected } }
}

test('geometry hover previews never navigate, load records or react to touch pointer entry', () => {
  const preview = home(), state = preview.state
  state.previewGeometry('beams', { pointerType: 'touch' })
  assert.equal(state.activeGeometry.value, 'ribbon')
  state.previewGeometry('beams', { pointerType: 'mouse' })
  assert.equal(state.activeGeometry.value, 'beams')
  state.previewGeometry('rosette', { pointerType: 'pen' })
  assert.equal(state.activeGeometry.value, 'rosette')
  state.clearGeometryHover()
  assert.equal(state.activeGeometry.value, 'ribbon')
  assert.equal(preview.reads, 0)
  preview.unmount()
})

test('keyboard focus, hover and pinned selection recover in the intended priority', () => {
  const preview = home(), state = preview.state
  state.pinnedGeometry.value = 'diamond'
  state.previewGeometry('wave', { pointerType: 'mouse' })
  state.focusGeometry('beams')
  assert.equal(state.hoveredGeometry.value, null)
  assert.equal(state.activeGeometry.value, 'beams')
  state.previewGeometry('rosette', { pointerType: 'mouse' })
  assert.equal(state.activeGeometry.value, 'rosette')
  state.clearGeometryHover()
  assert.equal(state.activeGeometry.value, 'beams')
  state.clearGeometryFocus({ relatedTarget: null })
  assert.equal(state.activeGeometry.value, 'diamond')
  preview.unmount()
})

test('focus moving between preview controls keeps a preview until the new target takes focus', () => {
  const preview = home(), state = preview.state
  state.focusGeometry('beams')
  state.clearGeometryFocus({ relatedTarget: { closest: selector => selector === '[data-geometry]' ? {} : null } })
  assert.equal(state.activeGeometry.value, 'beams')
  state.focusGeometry('knot')
  assert.equal(state.activeGeometry.value, 'knot')
  state.clearGeometryFocus({ relatedTarget: { closest: () => null } })
  assert.equal(state.activeGeometry.value, 'ribbon')
  assert.deepEqual(Array.from({ length: 6 }, (_, index) => state.geometryAt(index)), GEOMETRY_SCENES.map(scene => scene.id))
  assert.equal(state.geometryAt(6), 'ribbon')
  preview.unmount()
})

test('hero and record scenes keep independent interactions and avoid the same mathematical family', () => {
  const preview = home(), state = preview.state
  assert.equal(state.activeGeometry.value, 'ribbon')
  assert.equal(state.activeRecordGeometry.value, 'rosette')
  state.previewRecordGeometry('beams', { pointerType: 'mouse' })
  assert.equal(state.activeRecordGeometry.value, 'beams')
  assert.equal(state.activeGeometry.value, 'ribbon')
  state.focusGeometry('beams')
  assert.equal(state.preferredRecordGeometry.value, 'beams')
  assert.notEqual(state.activeRecordGeometry.value, state.activeGeometry.value)
  state.focusRecordGeometry('knot')
  assert.equal(state.activeGeometry.value, 'beams')
  assert.equal(state.activeRecordGeometry.value, 'knot')
  state.previewRecordGeometry('wave', { pointerType: 'touch' })
  assert.equal(state.activeRecordGeometry.value, 'knot')
  assert.equal(preview.reads, 0)
  preview.unmount()
})

test('artwork changes cached endpoint layers without requesting animation frames', async () => {
  const art = artwork()
  art.mount()
  assert.equal(art.browser.listeners.get('visibilitychange').size, 1)
  const pose = art.state.rotationStyle
  for (let index = 0; index < 40; index++) {
    const scene = GEOMETRY_SCENES[index % GEOMETRY_SCENES.length].id
    art.props.scene = scene
    await nextTick()
    assert.equal(art.state.layers.value.length, 2)
    assert.equal(art.state.layers.value[art.state.activeLayer.value], cachedGeometryPath(scene))
    assert.equal(art.browser.pending.size, 0)
    assert.equal(art.state.rotationStyle, pose)
  }
  const active = art.state.activeLayer.value
  art.state.finishFade({ propertyName: 'opacity' }, 1-active)
  assert.equal(art.state.layers.value[active], art.state.linework.value)
  art.state.finishFade({ propertyName: 'opacity' }, active)
  assert.equal(art.state.layers.value[1-active], '')
  art.unmount()
})

test('reducing motion settles to one exact shape and stops all active fade layers', async () => {
  const art = artwork()
  art.mount()
  art.props.scene = 'beams'
  await nextTick()
  art.reduceMotion.value = true
  await nextTick()
  assert.equal(art.state.paused.value, true)
  assert.equal(art.state.layers.value[0], cachedGeometryPath('beams'))
  assert.equal(art.state.layers.value[1], '')
  art.props.scene = 'wave'
  await nextTick()
  assert.equal(art.state.layers.value[0], cachedGeometryPath('wave'))
  assert.equal(art.browser.pending.size, 0)
  art.unmount()
})

test('hidden and offscreen artwork pauses; unmount disconnects observation and stale callbacks', async () => {
  const art = artwork()
  art.mount()
  art.intersection(false)
  await nextTick()
  assert.equal(art.state.paused.value, true)
  art.props.scene = 'diamond'
  await nextTick()
  assert.equal(art.state.layers.value[0], cachedGeometryPath('diamond'))
  assert.equal(art.state.layers.value[1], '')
  art.intersection(true)
  await nextTick()
  assert.equal(art.state.paused.value, false)
  art.browser.visibility('hidden')
  await nextTick()
  assert.equal(art.state.paused.value, true)
  art.browser.visibility('visible')
  await nextTick()
  assert.equal(art.state.paused.value, false)
  art.unmount()
  assert.equal(art.disconnected, true)
  assert.equal(art.browser.listeners.get('visibilitychange').size, 0)
  art.intersection(false)
  await nextTick()
  assert.equal(art.state.inViewport.value, true)
  assert.equal(art.browser.pending.size, 0)
})

test('artwork instances have independent grids and bounded seeded variants', async () => {
  const first = artwork({ scene: 'unrecognized', id: 'one' }), second = artwork({ scene: 'wave', id: 'two', variant: 'record' })
  assert.notEqual(first.state.gridId, second.state.gridId)
  assert.equal(first.state.descriptor.value.id, 'ribbon')
  assert.equal(first.state.linework.value, cachedGeometryPath('ribbon'))
  assert.equal(second.state.linework.value, cachedGeometryPath('wave', 'record'))
  second.props.variant = 'route'; second.props.seed = '/tasks:4'
  await nextTick()
  assert.equal(second.state.linework.value, cachedGeometryPath('wave', 'route', '/tasks:4'))
  first.unmount(); second.unmount()
})

test('the application shares a readonly motion preference and system reduction overrides manual preference', async () => {
  const provided = new Map(), mediaListeners = new Set(), saved = new Map()
  const media = { matches: false, addEventListener(_type, callback) { mediaListeners.add(callback) }, removeEventListener(_type, callback) { mediaListeners.delete(callback) } }
  const harness = component('App.vue', {
    provide: (key, value) => provided.set(key, value), useRoute: () => reactive({ path: '/', meta: { label: '工作台' } }), routes: [{ path: '/', meta: { label: '工作台' } }],
    api: { health: async () => ({}) },
    window: { matchMedia: () => media }, localStorage: { getItem: () => null, setItem: (key, value) => saved.set(key, value) },
    location: { protocol: 'http:', host: 'fixture.invalid' }, WebSocket: class { close() {} },
  }, ['reduceMotion', 'systemReduceMotion', 'toggleMotion'])
  const preference = provided.get('workspaceReduceMotion')
  assert.equal(isReadonly(preference), true)
  harness.mount()
  assert.equal(preference.value, false)
  harness.state.toggleMotion()
  assert.equal(preference.value, true)
  assert.equal(saved.get('phoenix_reduce_motion'), 'true')
  harness.state.toggleMotion()
  assert.equal(preference.value, false)
  media.matches = true
  mediaListeners.forEach(callback => callback())
  await nextTick()
  assert.equal(harness.state.systemReduceMotion.value, true)
  assert.equal(preference.value, true)
  harness.state.toggleMotion()
  assert.equal(preference.value, true)
  harness.unmount()
  assert.equal(mediaListeners.size, 0)
})
