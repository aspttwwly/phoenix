// ════════════════════════════════════════════════════════════════
// PHOENIX ENGINE — mechanical part generators
// Real gear tooth geometry, DNA helix 3D coordinates, belt paths.
// ════════════════════════════════════════════════════════════════

/**
 * Generate an SVG path for a spur gear with trapezoidal involute-style teeth.
 * The gear is centered at (cx, cy) with `teeth` teeth.
 */
export function gearPath(teeth, outerR, rootR, cx = 0, cy = 0) {
  const step = (2 * Math.PI) / teeth
  const topFrac = 0.30 // fraction of step occupied by tooth tip
  const gapFrac = 0.30 // fraction occupied by gap root
  const riseFrac = (1 - topFrac - gapFrac) / 2
  const pts = []
  for (let i = 0; i < teeth; i++) {
    const base = i * step
    const aGap0 = base
    const aGap1 = base + gapFrac * step
    const aRise = base + (gapFrac + riseFrac) * step
    const aTop1 = base + (gapFrac + riseFrac + topFrac) * step
    const aFall = aTop1 + riseFrac * step
    pts.push([rootR, aGap0], [rootR, aGap1], [outerR, aRise], [outerR, aTop1], [rootR, aFall])
  }
  let d = ''
  pts.forEach((p, idx) => {
    const x = cx + p[0] * Math.cos(p[1])
    const y = cy + p[0] * Math.sin(p[1])
    d += (idx === 0 ? 'M' : 'L') + x.toFixed(2) + ',' + y.toFixed(2) + ' '
  })
  return d + 'Z'
}

/** A circular hole (for the gear hub) as a path, drawn counter-clockwise for subpath. */
export function circlePath(r, cx = 0, cy = 0, segments = 32) {
  let d = ''
  for (let i = 0; i <= segments; i++) {
    const a = (i / segments) * 2 * Math.PI
    const x = cx + r * Math.cos(a)
    const y = cy + r * Math.sin(a)
    d += (i === 0 ? 'M' : 'L') + x.toFixed(2) + ',' + y.toFixed(2) + ' '
  }
  return d + 'Z'
}

/**
 * Generate DNA double-helix 3D transform data for `count` rungs.
 * Returns two strands (arrays of {angle, y}) and rung connectors.
 * `turns` = total rotations over the helix height.
 */
export function dnaHelix(count, turns = 1.5) {
  const strandA = []
  const strandB = []
  const rungs = []
  for (let i = 0; i < count; i++) {
    const t = count <= 1 ? 0.5 : i / (count - 1)
    const angle = t * turns * 360
    const y = t * 100 // percent height
    strandA.push({ angle, y })
    strandB.push({ angle: angle + 180, y })
    rungs.push({ angle, y, index: i })
  }
  return { strandA, strandB, rungs }
}

/** Belt path connecting two pulleys (approximated as a smooth curve). */
export function beltPath(r1, c1, r2, c2) {
  const [x1, y1] = c1, [x2, y2] = c2
  const dx = x2 - x1, dy = y2 - y1
  const dist = Math.hypot(dx, dy) || 1
  const ux = dx / dist, uy = dy / dist
  // outer tangent points (simplified — top side)
  const p1a = [x1 + r1 * uy, y1 - r1 * ux]
  const p1b = [x1 - r1 * uy, y1 + r1 * ux]
  const p2a = [x2 + r2 * uy, y2 - r2 * ux]
  const p2b = [x2 - r2 * uy, y2 + r2 * ux]
  return {
    top: `M${p1a[0]},${p1a[1]} L${p2a[0]},${p2a[1]}`,
    bottom: `M${p2b[0]},${p2b[1]} L${p1b[0]},${p1b[1]}`,
  }
}
