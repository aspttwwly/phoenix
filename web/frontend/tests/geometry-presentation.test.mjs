import test from 'node:test'
import assert from 'node:assert/strict'
import { routeGeometryPresentation, geometryPresentationStyle } from '../src/geometryPresentation.js'
import { geometryFrame } from '../src/geometryFraming.js'

test('dense tables and research retain full width while discussion reserves its own art space', () => {
  for (const path of ['/tasks', '/patch', '/reports', '/metrics', '/settings', '/operations']) {
    assert.doesNotMatch(routeGeometryPresentation(path).layout, /^rail-/)
  }
  assert.equal(routeGeometryPresentation('/chat').layout, 'rail-left')
  assert.equal(routeGeometryPresentation('/research').layout, 'background')
  assert.equal(routeGeometryPresentation('/reports').layout, 'footer-end')
  assert.equal(routeGeometryPresentation('/operations').layout, 'footer-start')
  assert.ok(routeGeometryPresentation('/metrics').width > routeGeometryPresentation('/tasks').width)
})

test('each page has a distinct bounded composition and every corner detail is available', () => {
  const paths = ['/tasks', '/chat', '/patch', '/autopilot', '/reports', '/metrics', '/research', '/settings', '/operations']
  const seen = new Set(), frames = new Set()
  for (const path of paths) {
    const item = routeGeometryPresentation(path)
    seen.add(`${item.layout}:${item.width}:${item.ratio}:${item.offset || 0}`)
    frames.add(item.frame)
    assert.ok(item.width >= 120 && item.width <= (item.layout === 'background' ? 760 : 320))
    assert.ok(Number.isFinite(item.ratio) && item.ratio >= 1 / 3 && item.ratio <= 2)
    assert.equal(geometryFrame(item.frame).id, item.frame)
  }
  assert.equal(seen.size, paths.length)
  for (let index = 0; index < 4; index++) frames.add(routeGeometryPresentation('/research', `project-list:${index}`).frame)
  assert.deepEqual([...frames].sort(), ['full', 'lower-left', 'lower-right', 'upper-left', 'upper-right'])
})

test('mode choices change emphasis without moving the discussion form reservation', () => {
  const choices = [0, 1, 2].map(index => routeGeometryPresentation('/chat', `mode-switch:${index}`))
  assert.equal(new Set(choices.map(item => item.width)).size, 3)
  assert.ok(choices.every(item => item.zoom === 3 && item.ratio === 1 / 3 && item.fit === 'contain' && item.frame === 'full'))
  assert.equal(new Set(choices.map(item => item.rail)).size, 1)
  const settings = [0, 1, 2].map(index => routeGeometryPresentation('/settings', `settings-tabs:${index}`))
  assert.equal(new Set(settings.map(item => item.frame)).size, 3)
  assert.equal(new Set(settings.map(item => item.reserve)).size, 1)
})

test('unknown route and hostile-looking choice strings cannot inject arbitrary layout or styles', () => {
  const baseline = routeGeometryPresentation('/tasks')
  for (const path of ['/unknown', '__proto__', 'constructor', null, {}]) assert.deepEqual(routeGeometryPresentation(path), baseline)
  for (const key of [null, {}, '__proto__', '";position:fixed;left:0', 'x'.repeat(100000)]) {
    const item = routeGeometryPresentation('/patch', key)
    assert.equal(item.layout, 'header-start')
    assert.equal(item.width, 236)
    assert.equal(geometryFrame(item.frame).id, item.frame)
    const style = geometryPresentationStyle(item)
    for (const value of Object.values(style)) assert.match(value, /^\d+(?:\.\d+)?(?:px)?$/)
  }
})

test('choice previews leave saved defaults untouched and repeat deterministically', () => {
  const before = routeGeometryPresentation('/research')
  const choice = routeGeometryPresentation('/research', 'project-list:2')
  assert.ok(Object.isFrozen(choice))
  assert.deepEqual(choice, routeGeometryPresentation('/research', 'project-list:2'))
  assert.deepEqual(before, routeGeometryPresentation('/research'))
})
