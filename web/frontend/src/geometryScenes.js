import { CURVES, SEGMENTS, COUNT, safeScene, geometryVariant, createGeometry } from './geometryModels.js'
export { GEOMETRY_SCENES, GEOMETRY_BUDGET, geometryPoint, stereographicPoint, hopfPoint, cliffordPoint, createGeometryRotation, geometryVariant, createGeometry } from './geometryModels.js'

// Equal sample-array sizes support optional visual interpolation, not a
// topology-preserving deformation. WorkspaceArt crossfades exact cached paths.
const pathCache = new Map()
export function cachedGeometryPath(id = 'ribbon', variant = 'hero', seed = '') {
  const key = safeScene(id) + ':' + geometryVariant(variant, seed)
  if (!pathCache.has(key)) pathCache.set(key, geometryPath(createGeometry(id, variant, seed)))
  return pathCache.get(key)
}

function copyPoints(points) {
  if ((!Array.isArray(points) && !ArrayBuffer.isView(points)) || points.length !== COUNT || !Array.from(points).every(Number.isFinite)) {
    throw new TypeError(`Geometry requires ${COUNT} finite coordinates.`)
  }
  return new Float64Array(points)
}

export function geometryPath(points) {
  const values = copyPoints(points)
  const coordinate = value => String(Number(value.toFixed(2)))
  let path = ''
  for (let curve = 0; curve < CURVES; curve++) {
    const start = curve * SEGMENTS * 4
    path += `M${coordinate(values[start])} ${coordinate(values[start + 1])}`
    for (let segment = 0; segment < SEGMENTS; segment++) {
      const offset = start + segment * 4
      path += `L${coordinate(values[offset + 2])} ${coordinate(values[offset + 3])}`
    }
  }
  return path
}

const clamp = value => Number.isNaN(Number(value)) ? 0 : Math.min(1, Math.max(0, Number(value)))
export function interpolateGeometry(from, to, t) {
  const start = copyPoints(from), end = copyPoints(to)
  const progress = clamp(t)
  if (progress === 0) return start
  if (progress === 1) return end
  return start.map((value, index) => value + (end[index] - value) * progress)
}

const samePoints = (left, right) => left !== null && right !== null && left.every((value, index) => value === right[index])

export function createGeometryMorph({ requestFrame = globalThis.requestAnimationFrame?.bind(globalThis), cancelFrame = globalThis.cancelAnimationFrame?.bind(globalThis), onFrame, duration = 520 } = {}) {
  if (typeof onFrame !== 'function') throw new TypeError('onFrame must be a function.')
  const milliseconds = Number.isFinite(duration) ? Math.max(0, duration) : 520
  let current = null, target = null, frameId = null, generation = 0, destroyed = false
  const invalidate = () => {
    generation += 1
    if (frameId !== null) { cancelFrame?.(frameId); frameId = null }
  }
  const emit = () => { if (!destroyed && current) onFrame(new Float64Array(current)) }
  const finish = () => {
    if (destroyed || !target) return
    invalidate()
    current = new Float64Array(target)
    emit()
  }
  const setTarget = (points, { immediate = false } = {}) => {
    if (destroyed) return
    const next = copyPoints(points)
    if (samePoints(next, target)) { if (immediate) finish(); return }
    invalidate()
    target = next
    if (!current || immediate || milliseconds === 0 || samePoints(current, target)) {
      current = new Float64Array(target)
      emit()
      return
    }
    if (typeof requestFrame !== 'function' || typeof cancelFrame !== 'function') throw new TypeError('Animated transitions require requestFrame and cancelFrame functions.')
    const start = new Float64Array(current), destination = new Float64Array(target), token = generation
    let startedAt = null
    const tick = timestamp => {
      if (destroyed || token !== generation) return
      frameId = null
      const now = Number.isFinite(timestamp) ? timestamp : startedAt ?? 0
      if (startedAt === null) startedAt = now
      const elapsed = clamp((now - startedAt) / milliseconds)
      const eased = 1 - Math.pow(1 - elapsed, 3)
      current = interpolateGeometry(start, destination, eased)
      emit()
      if (!destroyed && token === generation && elapsed < 1) frameId = requestFrame(tick)
    }
    frameId = requestFrame(tick)
  }
  const destroy = () => {
    if (destroyed) return
    invalidate()
    destroyed = true
    current = null
    target = null
  }
  return { setTarget, finish, destroy }
}
