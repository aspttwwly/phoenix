// Finite mathematical wireframes. These visual samples are not certified knot diagrams.
// Sources: mathworld.wolfram.com/{MoebiusStrip,TorusKnot,CliffordTorus,LissajousCurve}.html
// Hopf / projection: https://people.ucsc.edu/~rmont/classes/ManifoldsI/HW/FINAL_on_Hopf.pdf
export const GEOMETRY_SCENES = Object.freeze([
  { id: 'ribbon', label: '目标', figure: '01', title: 'Möbius wireframe', titleZh: '莫比乌斯带线框', formula: '((R+s cos(t/2)) cos t, (R+s cos(t/2)) sin t, s sin(t/2))', note: 'One half twist; opposite sides meet at the seam.', noteZh: '半扭转带；接缝两侧反向相接。', reference: 'https://mathworld.wolfram.com/MoebiusStrip.html' },
  { id: 'beams', label: '计划', figure: '02', title: 'Torus-knot family', titleZh: '环面纽结族', formula: '((R+r cos(qt)) cos(pt), (R+r cos(qt)) sin(pt), r sin(qt))', note: 'Coprime winding numbers; nearby radii form a wire family.', noteZh: '互素绕行数；相邻半径组成线族。', reference: 'https://mathworld.wolfram.com/TorusKnot.html' },
  { id: 'rosette', label: '对话', figure: '03', title: 'Hopf fibers', titleZh: '霍普夫纤维', formula: 'X=(cos η cos t, cos η sin t, sin η cos(t+φ), sin η sin(t+φ)); P(X)=X₁₋₃/(1−X₄)', note: 'Circle fibers on S³, stereographically projected into R³.', noteZh: '三维球面上的圆纤维，经立体投影进入三维空间。', reference: 'https://people.ucsc.edu/~rmont/classes/ManifoldsI/HW/FINAL_on_Hopf.pdf' },
  { id: 'diamond', label: '审批', figure: '04', title: 'Clifford-torus projection', titleZh: '克利福德环面投影', formula: 'X=(cos u,sin u,cos v,sin v)/√2; Y=RθX; P(Y)=Y₁₋₃/(1−Y₄)', note: 'Two circle directions on S³; Rθ rotates the (X₁,X₄) plane by |θ|≤0.21.', noteZh: '三维球面中两组圆方向；Rθ 在 (X₁,X₄) 平面旋转，|θ|≤0.21。', reference: 'https://mathworld.wolfram.com/CliffordTorus.html' },
  { id: 'knot', label: '验证', figure: '05', title: 'Trefoil wire family', titleZh: '三叶结线族', formula: '((R+r cos 3t) cos 2t, (R+r cos 3t) sin 2t, r sin 3t)', note: 'The (2,3) torus knot, with a small range of minor radii.', noteZh: '固定为 (2,3) 环面纽结，以小范围管径绘制线族。', reference: 'https://mathworld.wolfram.com/TorusKnot.html' },
  { id: 'wave', label: '验收', figure: '06', title: 'Spatial Lissajous curves', titleZh: '三维李萨如曲线', formula: '(sin(3t+δx), 0.86 sin(4t+δy), 0.78 sin(5t+δz))', note: 'Three harmonic coordinates; no knot type is asserted.', noteZh: '三个谐波坐标形成空间曲线，不声明其纽结类型。', reference: 'https://mathworld.wolfram.com/LissajousCurve.html' },
].map(Object.freeze))

export const CURVES = 12, SAMPLES = 192, SEGMENTS = SAMPLES - 1
export const COUNT = CURVES * SEGMENTS * 4
const TAU = Math.PI * 2
const sceneIds = new Set(GEOMETRY_SCENES.map(scene => scene.id))
const geometryCache = new Map()
export const GEOMETRY_BUDGET = Object.freeze({ curves: CURVES, samplesPerCurve: SAMPLES, sampledPoints: CURVES * SAMPLES, lineSegments: CURVES * SEGMENTS, svgPaths: 1, cachedVariants: 30, rotationSecondsMin: 12, rotationSecondsMax: 18 })
export const safeScene = id => sceneIds.has(id) ? id : 'ribbon'

export function geometryVariant(variant = 'hero', seed = '') {
  if (variant === 'record') return 1
  if (variant !== 'route') return 0
  let hash = 0
  for (const character of String(seed).slice(0, 256)) hash = (Math.imul(hash, 31) + character.charCodeAt(0)) | 0
  return 2 + ((hash % 3) + 3) % 3
}

// No pole clamping: Hopf η∈[.47,.83] gives 1-X4>.26. For Clifford |θ|≤.21,
// 1-X4 ≥ 1-(|sin θ|+|cos θ|)/sqrt(2)>.16, even after the declared R4 rotation.
export function stereographicPoint([x, y, z, w]) {
  const denominator = 1 - w
  if (![x, y, z, w].every(Number.isFinite) || denominator <= .15) throw new RangeError('Unsafe stereographic pole.')
  return [x / denominator, y / denominator, z / denominator]
}
export function hopfPoint(t, phi, eta) {
  return [Math.cos(eta) * Math.cos(t), Math.cos(eta) * Math.sin(t), Math.sin(eta) * Math.cos(t + phi), Math.sin(eta) * Math.sin(t + phi)]
}
export const cliffordPoint = (u, v) => [Math.cos(u), Math.sin(u), Math.cos(v), Math.sin(v)].map(value => value / Math.SQRT2)

function modelPoint(id, curve, t, flavor) {
  const fraction = curve / (CURVES - 1)
  switch (id) {
    case 'ribbon': {
      const width = [.64, .9, .56, .78, 1.02][flavor]
      const radius = [1.8, 2.05, 1.8, 2, 2.2][flavor]
      const s = (fraction * 2 - 1) * width
      return [(radius + s * Math.cos(t / 2)) * Math.cos(t), (radius + s * Math.cos(t / 2)) * Math.sin(t), s * Math.sin(t / 2)]
    }
    case 'beams':
    case 'knot': {
      const p = id === 'knot' ? 2 : [3, 4, 3, 4, 3][flavor]
      const q = id === 'knot' ? 3 : [5, 5, 7, 3, 5][flavor]
      const radius = id === 'knot' ? [1.7, 2.05, 1.9, 1.6, 2.2][flavor] : 1.9
      const minor = (id === 'knot' ? [.78, 1.04, .7, .85, 1.12][flavor] : .73) + (fraction - .5) * .27
      return [(radius + minor * Math.cos(q * t)) * Math.cos(p * t), (radius + minor * Math.cos(q * t)) * Math.sin(p * t), minor * Math.sin(q * t)]
    }
    case 'rosette': {
      const phi = TAU * curve / CURVES + flavor * .17
      const eta = .65 + .18 * Math.sin(phi + flavor * .5)
      return stereographicPoint(hopfPoint(t, phi, eta))
    }
    case 'diamond': {
      const angle = TAU * (curve % 6) / 6 + flavor * .11
      const point = curve < 6 ? cliffordPoint(angle, t) : cliffordPoint(t, angle)
      const theta = [.14, -.19, .21, -.12, .18][flavor]
      const [x, y, z, w] = point
      return stereographicPoint([x * Math.cos(theta) - w * Math.sin(theta), y, z, x * Math.sin(theta) + w * Math.cos(theta)])
    }
    default: {
      const delta = TAU * curve / CURVES
      return [Math.sin(3 * t + .28 + flavor * .1), .86 * Math.sin(4 * t + delta), .78 * Math.sin(5 * t + .43 + delta * .5 + flavor * .17)]
    }
  }
}

// Pure evaluator for mathematical invariant tests, not called on animation frames.
export function geometryPoint(id, curve, t, variant = 'hero', seed = '') {
  if (!Number.isInteger(curve) || curve < 0 || curve >= CURVES || !Number.isFinite(t)) throw new TypeError('Invalid geometry parameter.')
  return modelPoint(safeScene(id), curve, t, geometryVariant(variant, seed))
}
function project([x, y, z], flavor) {
  const ax = -.42 + flavor * .035, ay = .5 - flavor * .07
  const tiltedY = y * Math.cos(ax) - z * Math.sin(ax)
  const tiltedZ = y * Math.sin(ax) + z * Math.cos(ax)
  return [x * Math.cos(ay) + tiltedZ * Math.sin(ay), tiltedY]
}

export function createGeometry(id = 'ribbon', variant = 'hero', seed = '') {
  const scene = safeScene(id), flavor = geometryVariant(variant, seed), key = `${scene}:${flavor}`
  if (!geometryCache.has(key)) {
    const curves = Array.from({ length: CURVES }, (_, curve) => Array.from({ length: SAMPLES }, (_, index) => project(modelPoint(scene, curve, TAU * index / SEGMENTS, flavor), flavor)))
    const all = curves.flat(), xs = all.map(p => p[0]), ys = all.map(p => p[1])
    const centerX = (Math.min(...xs) + Math.max(...xs)) / 2, centerY = (Math.min(...ys) + Math.max(...ys)) / 2
    // Bounded disk leaves enough room for the finite-tilt CSS projection rotation.
    const scale = 190 / Math.max(...all.map(([x, y]) => Math.hypot(x - centerX, y - centerY)), 1)
    const points = new Float64Array(COUNT)
    let cursor = 0
    for (const curve of curves) for (let index = 0; index < SEGMENTS; index++) for (const [x, y] of [curve[index], curve[index + 1]]) {
      points[cursor++] = 250 + (x - centerX) * scale
      points[cursor++] = 250 + (y - centerY) * scale
    }
    geometryCache.set(key, points)
  }
  return new Float64Array(geometryCache.get(key))
}

export function createGeometryRotation(random = Math.random) {
  const bounded = () => { const value = Number(random()); return Number.isFinite(value) ? Math.max(0, Math.min(1, value)) : .5 }
  // z-biased random axis: no full edge-on collapse during the 360-degree turn.
  const x = (bounded() - .5) * .6, y = (bounded() - .5) * .6, z = .9 + bounded() * .2
  const norm = Math.hypot(x, y, z), phase = bounded() * 360, direction = bounded() < .5 ? -1 : 1
  return Object.freeze({ x: x / norm, y: y / norm, z: z / norm, phase, direction, seconds: 12 + bounded() * 6 })
}
