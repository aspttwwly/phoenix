import test from 'node:test'
import assert from 'node:assert/strict'
import { GEOMETRY_SCENES, GEOMETRY_BUDGET, createGeometry, geometryPath, interpolateGeometry, createGeometryMorph, geometryPoint, hopfPoint, cliffordPoint, stereographicPoint, createGeometryRotation, geometryVariant, cachedGeometryPath } from '../src/geometryScenes.js'

function clock() {
  let nextId = 0
  const pending = new Map(), cancelled = []
  return {
    pending, cancelled,
    requestFrame(callback) { const id = ++nextId; pending.set(id, callback); return id },
    cancelFrame(id) { cancelled.push(id); pending.delete(id) },
    advance(timestamp) { const callbacks = [...pending.values()]; pending.clear(); callbacks.forEach(callback => callback(timestamp)) },
  }
}

test('six mathematical scenes have bounded projected samples and connected curve segments', () => {
  assert.deepEqual(GEOMETRY_SCENES.map(scene => scene.id), ['ribbon', 'beams', 'rosette', 'diamond', 'knot', 'wave'])
  const signatures = new Set()
  for (const scene of GEOMETRY_SCENES) {
    const points = createGeometry(scene.id)
    assert.ok(points instanceof Float64Array)
    assert.equal(points.length, GEOMETRY_BUDGET.lineSegments * 4)
    assert.ok(points.every(value => Number.isFinite(value) && value >= 20 && value <= 480))
    const stride = (GEOMETRY_BUDGET.samplesPerCurve - 1) * 4
    for (let curve = 0; curve < GEOMETRY_BUDGET.curves; curve++) {
      for (let segment = 1; segment < GEOMETRY_BUDGET.samplesPerCurve - 1; segment++) {
        const next = curve * stride + segment * 4
        assert.equal(points[next - 2], points[next])
        assert.equal(points[next - 1], points[next + 1])
      }
    }
    signatures.add(geometryPath(points))
    assert.deepEqual(points, createGeometry(scene.id))
  }
  assert.equal(signatures.size, 6)
})

test('unknown scene identifiers fall back safely and returned coordinates are independent', () => {
  const fallback = createGeometry('missing-scene')
  assert.deepEqual(fallback, createGeometry('ribbon'))
  fallback.fill(0)
  assert.notDeepEqual(fallback, createGeometry('ribbon'))
})

test('a scene stays within the finite 2304-point budget in one compound path', () => {
  const path = geometryPath(createGeometry('knot'))
  assert.equal((path.match(/M/g) || []).length, 12)
  assert.equal((path.match(/L/g) || []).length, GEOMETRY_BUDGET.lineSegments)
  assert.equal(GEOMETRY_BUDGET.sampledPoints, 2304)
  assert.ok(GEOMETRY_BUDGET.sampledPoints <= 2500)
  assert.ok(path.length < 45000)
  assert.doesNotMatch(path, /NaN|Infinity|undefined/)
  assert.throws(() => geometryPath([NaN]), TypeError)
})

test('optional visual interpolation clamps endpoints without asserting topology preservation', () => {
  const from = createGeometry('ribbon'), to = createGeometry('diamond')
  assert.deepEqual(interpolateGeometry(from, to, -1), from)
  assert.deepEqual(interpolateGeometry(from, to, Infinity), to)
  assert.deepEqual(interpolateGeometry(from, to, 0), from)
  assert.deepEqual(interpolateGeometry(from, to, 1), to)
  const middle = interpolateGeometry(from, to, .5)
  assert.ok(middle.every((value, index) => Math.abs(value - (from[index] + to[index]) / 2) < 1e-10))
})

const closePoint = (a, b) => a.every((value, index) => Math.abs(value - b[index]) < 1e-11)
test('Möbius seam reverses the width coordinate, while closed curves meet their endpoints', () => {
  for (let curve = 0; curve < 12; curve++) {
    assert.ok(closePoint(geometryPoint('ribbon', curve, 2 * Math.PI), geometryPoint('ribbon', 11 - curve, 0)))
    for (const id of ['beams', 'rosette', 'diamond', 'knot', 'wave']) {
      assert.ok(closePoint(geometryPoint(id, curve, 0), geometryPoint(id, curve, 2 * Math.PI)), id)
    }
  }
})

test('Hopf circles keep their base point and Clifford coordinates remain on the unit S3', () => {
  const phi = .7, eta = .65
  for (let index = 0; index < 32; index++) {
    const t = index * 2 * Math.PI / 32, [x, y, z, w] = hopfPoint(t, phi, eta)
    assert.ok(Math.abs(x*x + y*y + z*z + w*w - 1) < 1e-12)
    const base = [2 * (x*z + y*w), 2 * (y*z - x*w), x*x + y*y - z*z - w*w]
    assert.ok(closePoint(base, [Math.sin(2*eta) * Math.cos(phi), -Math.sin(2*eta) * Math.sin(phi), Math.cos(2*eta)]))
    const c = cliffordPoint(t, t * .83)
    assert.ok(Math.abs(c.reduce((sum, value) => sum + value*value, 0) - 1) < 1e-12)
    for (const theta of [.14, -.19, .21, -.12, .18]) {
      const rotated = [c[0] * Math.cos(theta) - c[3] * Math.sin(theta), c[1], c[2], c[0] * Math.sin(theta) + c[3] * Math.cos(theta)]
      assert.ok(1 - rotated[3] > .16)
      assert.ok(stereographicPoint(rotated).every(Number.isFinite))
    }
  }
  assert.throws(() => stereographicPoint([0, 0, 0, 1]), RangeError)
})

test('all seeded variants are finite and the seed reduces to a fixed cache domain', () => {
  const variants = new Set()
  for (let index = 0; index < 100; index++) variants.add(geometryVariant('route', '/tasks:' + index))
  assert.deepEqual([...variants].sort(), [2, 3, 4])
  for (const scene of GEOMETRY_SCENES) for (const variant of ['hero', 'record', 'route']) {
    const points = createGeometry(scene.id, variant)
    assert.ok(points.every(Number.isFinite))
    assert.ok(points.length === GEOMETRY_BUDGET.lineSegments * 4)
    assert.equal(cachedGeometryPath(scene.id, variant), geometryPath(points))
    if (variant === 'record') assert.notDeepEqual(points, createGeometry(scene.id, 'hero'))
  }
})

test('random rotation is sampled once, bounded in speed and biased away from edge-on collapse', () => {
  let calls = 0
  const rotation = createGeometryRotation(() => { calls++; return .25 })
  assert.equal(calls, 6)
  assert.ok(Object.isFrozen(rotation))
  assert.ok(Math.abs(Math.hypot(rotation.x, rotation.y, rotation.z) - 1) < 1e-12)
  assert.ok(rotation.z > .9)
  assert.ok(rotation.seconds >= 12 && rotation.seconds <= 18)
  assert.ok(rotation.phase >= 0 && rotation.phase <= 360)
  assert.ok([-1, 1].includes(rotation.direction))
})

test('first and immediate targets emit synchronously without scheduling animation', () => {
  const scheduler = clock(), emitted = []
  const morph = createGeometryMorph({ ...scheduler, onFrame: points => emitted.push(points) })
  morph.setTarget(createGeometry('ribbon'))
  morph.setTarget(createGeometry('beams'), { immediate: true })
  assert.equal(scheduler.pending.size, 0)
  assert.equal(emitted.length, 2)
  assert.deepEqual(emitted.at(-1), createGeometry('beams'))
})

test('rapid A to B to C starts at the visible intermediate state and finishes only C', () => {
  const scheduler = clock(), emitted = []
  const morph = createGeometryMorph({ ...scheduler, duration: 520, onFrame: points => emitted.push(points) })
  const a = createGeometry('ribbon'), b = createGeometry('beams'), c = createGeometry('rosette')
  morph.setTarget(a)
  morph.setTarget(b)
  scheduler.advance(0)
  scheduler.advance(200)
  const visible = emitted.at(-1)
  assert.notDeepEqual(visible, a)
  assert.notDeepEqual(visible, b)
  morph.setTarget(c)
  assert.equal(scheduler.pending.size, 1)
  scheduler.advance(210)
  assert.deepEqual(emitted.at(-1), visible)
  scheduler.advance(730)
  assert.deepEqual(emitted.at(-1), c)
  assert.equal(scheduler.pending.size, 0)
})

test('repeated scene input does not restart a transition or add queued frames', () => {
  const scheduler = clock()
  const morph = createGeometryMorph({ ...scheduler, onFrame() {} })
  morph.setTarget(createGeometry('ribbon'))
  morph.setTarget(createGeometry('knot'))
  const pendingId = [...scheduler.pending.keys()][0]
  morph.setTarget(createGeometry('knot'))
  assert.deepEqual([...scheduler.pending.keys()], [pendingId])
  assert.equal(scheduler.cancelled.length, 0)
})

test('finish immediately emits the latest destination and cancels any remaining frame', () => {
  const scheduler = clock(), emitted = []
  const morph = createGeometryMorph({ ...scheduler, onFrame: points => emitted.push(points) })
  morph.setTarget(createGeometry('ribbon'))
  morph.setTarget(createGeometry('wave'))
  scheduler.advance(0)
  morph.finish()
  assert.deepEqual(emitted.at(-1), createGeometry('wave'))
  assert.equal(scheduler.pending.size, 0)
  assert.equal(scheduler.cancelled.length, 1)
})

test('destroy cancels scheduled work and stale callbacks cannot emit or reschedule', () => {
  const scheduler = clock(), emitted = []
  const morph = createGeometryMorph({ ...scheduler, onFrame: points => emitted.push(points) })
  morph.setTarget(createGeometry('ribbon'))
  morph.setTarget(createGeometry('diamond'))
  const stale = [...scheduler.pending.values()][0]
  morph.destroy()
  stale(0)
  morph.setTarget(createGeometry('wave'), { immediate: true })
  morph.finish()
  assert.equal(emitted.length, 1)
  assert.equal(scheduler.pending.size, 0)
})

test('callbacks receive independent buffers and may destroy a morph without leaking a frame', () => {
  const scheduler = clock()
  let morph, calls = 0
  morph = createGeometryMorph({ ...scheduler, onFrame(points) { calls++; points.fill(0); if (calls === 2) morph.destroy() } })
  morph.setTarget(createGeometry('ribbon'))
  morph.setTarget(createGeometry('beams'))
  scheduler.advance(0)
  assert.equal(calls, 2)
  assert.equal(scheduler.pending.size, 0)
})
