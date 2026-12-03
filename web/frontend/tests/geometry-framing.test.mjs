import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import vm from 'node:vm'
import { computed, reactive, ref, watch, effectScope, nextTick } from 'vue'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import { GEOMETRY_FRAMES, geometryFrame } from '../src/geometryFraming.js'
import { GEOMETRY_SCENES, cachedGeometryPath, createGeometryRotation, geometryVariant } from '../src/geometryScenes.js'

test('full form and four corner crops keep their named corner and overlap the rotation centre', () => {
  const [whole, ...details] = GEOMETRY_FRAMES
  assert.equal(whole.id, 'full')
  assert.deepEqual([whole.x, whole.y, whole.size], [0, 0, 500])
  assert.equal(new Set(GEOMETRY_FRAMES.map(item => item.id)).size, 5)
  for (const item of details) {
    assert.equal(item.size, 300)
    assert.equal(item.x, item.id.endsWith('left') ? 0 : 200)
    assert.equal(item.y, item.id.startsWith('upper') ? 0 : 200)
    assert.ok(item.x <= 250 && item.x + item.size >= 250)
    assert.ok(item.y <= 250 && item.y + item.size >= 250)
    assert.ok(item.x >= 0 && item.y >= 0 && item.x + item.size <= 500 && item.y + item.size <= 500)
    assert.equal(whole.size / item.size, 5 / 3)
    assert.equal(item.viewBox, `${item.x} ${item.y} ${item.size} ${item.size}`)
  }
})

test('unsupported framing falls back to the immutable full form without coercing inputs', () => {
  const unsafe = { toString() { throw Error('Do not interpret framing as text') } }
  for (const value of [undefined, null, '', 'FULL', '0 0 100 100', '__proto__', 1, unsafe]) {
    assert.equal(geometryFrame(value), GEOMETRY_FRAMES[0])
  }
  for (const frame of GEOMETRY_FRAMES) {
    assert.equal(geometryFrame(frame.id), frame)
    assert.equal(Object.isFrozen(frame), true)
    assert.throws(() => { frame.size = 1 }, TypeError)
  }
  assert.equal(Object.isFrozen(GEOMETRY_FRAMES), true)
})

function artwork() {
  const filename = new URL('../src/components/WorkspaceArt.vue', import.meta.url)
  const source = fs.readFileSync(filename, 'utf8')
  const { descriptor, errors } = parse(source, { filename: filename.pathname })
  assert.deepEqual(errors, [])
  const script = compileScript(descriptor, { id: 'geometry-framing' })
  const template = compileTemplate({ source: descriptor.template.content, filename: filename.pathname, id: 'geometry-framing',
    compilerOptions: { bindingMetadata: script.bindings } })
  assert.deepEqual(template.errors, [])
  const props = reactive({ scene: 'rosette', frame: 'full', compact: false, variant: 'hero', seed: '' })
  const scope = effectScope()
  let pathReads = 0
  const state = scope.run(() => vm.runInNewContext(`${descriptor.scriptSetup.content.replace(/^import .*$/gm, '')}
    ;({framing, viewportAspectRatio, normalizedZoom, zoomTransform, linework, layers, activeLayer, rotationStyle})`, {
    computed, reactive, ref, watch, geometryFrame, GEOMETRY_SCENES, geometryVariant, createGeometryRotation,
    cachedGeometryPath(...args) { pathReads++; return cachedGeometryPath(...args) },
    defineProps: () => props, inject: () => ref(false), useId: () => 'frame-test',
    getLocale: () => 'en', onMounted() {}, onUnmounted() {},
  }))
  return { props, state, descriptor, pathReads: () => pathReads, stop: () => scope.stop() }
}

test('changing framing reuses the exact geometry, two-layer budget and running rotation pose', async () => {
  const art = artwork()
  const path = art.state.linework.value, layers = art.state.layers.value, rotation = art.state.rotationStyle
  try {
    for (const frame of GEOMETRY_FRAMES) {
      art.props.frame = frame.id
      await nextTick()
      assert.equal(art.state.framing.value.viewBox, frame.viewBox)
      assert.equal(art.state.viewportAspectRatio.value, frame.id === 'full' ? 'xMidYMid meet' : 'xMidYMid slice')
      assert.equal(art.state.linework.value, path)
      assert.equal(art.state.layers.value, layers)
      assert.equal(art.state.layers.value.length, 2)
      assert.equal(art.state.rotationStyle, rotation)
    }
    assert.equal(art.pathReads(), 1, 'cropping must not generate another mathematical path')
    art.props.frame = 'unknown'
    await nextTick()
    assert.equal(art.state.framing.value.id, 'full')
    assert.equal(art.state.viewportAspectRatio.value, 'xMidYMid meet', 'unknown input cannot accidentally crop the full form')
  } finally { art.stop() }
})

test('the cropped viewport contains a fixed full coordinate system and leaves caption/footer outside', () => {
  const art = artwork()
  try {
    const template = art.descriptor.template.content
    const outer = template.indexOf(':viewBox="framing.viewBox"')
    const fixedCanvas = template.indexOf('viewBox="0 0 500 500"', outer)
    const rotor = template.indexOf('class="geometry-projection"', fixedCanvas)
    const end = template.lastIndexOf('</svg>')
    assert.ok(outer >= 0 && fixedCanvas > outer && rotor > fixedCanvas)
    assert.ok(template.indexOf('class="art-caption"') < outer)
    assert.ok(template.indexOf('class="art-footer"') > end)
    assert.match(art.descriptor.styles[0].content, /transform-origin:250px 250px/)
    assert.match(art.descriptor.styles[0].content, /geometry-coordinate-space\{[^}]*max-width:none/)
  } finally { art.stop() }
})

test('threefold zoom and window fit preserve cached coordinates and the independent rotation pose', async () => {
  const art = artwork()
  const path = art.state.linework.value, rotation = art.state.rotationStyle
  try {
    art.props.zoom = 3
    art.props.fit = 'contain'
    await nextTick()
    assert.equal(art.state.normalizedZoom.value, 3)
    assert.equal(art.state.zoomTransform.value, 'translate(250 250) scale(3) translate(-250 -250)')
    assert.equal(art.state.viewportAspectRatio.value, 'xMidYMid meet')
    art.props.fit = 'cover'
    await nextTick()
    assert.equal(art.state.viewportAspectRatio.value, 'xMidYMid slice')
    for (const value of [NaN, Infinity, '3', null, {}]) {
      art.props.zoom = value
      await nextTick()
      assert.equal(art.state.normalizedZoom.value, 1)
    }
    assert.equal(art.state.linework.value, path)
    assert.equal(art.state.rotationStyle, rotation)
    assert.equal(art.pathReads(), 1)
  } finally { art.stop() }
})
