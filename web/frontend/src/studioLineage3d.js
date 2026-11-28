/**
 * Pure 3D projection, cubic Bézier sampling, and screen-space hit-testing utilities
 * for Phoenix Studio's 3D Multi-Layer Progression Chamber.
 */

export const QUADRANT_META = {
  Q1: { id: 'Q1', label: 'Q1 稳健有效', short: '稳健有效', color: '#2f6f0c', tint: 'rgba(62, 134, 24, 0.085)', action: '晋级下层 / 锁定前向影子' },
  Q2: { id: 'Q2', label: 'Q2 保守防御', short: '保守防御', color: '#0e7490', tint: 'rgba(14, 116, 144, 0.075)', action: '放宽触发增效 / 低相关组合配对' },
  Q4: { id: 'Q4', label: 'Q4 激进过拟合', short: '激进过拟合', color: '#c26a0a', tint: 'rgba(202, 115, 16, 0.085)', action: '拆出风控止血 / 去过拟合消融' },
  Q3: { id: 'Q3', label: 'Q3 证伪沉降', short: '证伪沉降', color: '#6d7d90', tint: 'rgba(109, 125, 144, 0.070)', action: '提炼共性避坑记忆' },
}

export function worldPosForNode(node, layoutMode = 'topology') {
  const stage = Number(node?.stage || 0)
  const useQuadrant = layoutMode === 'quadrant' && stage >= 1 && node?.q_y != null && node?.q_z != null
  return {
    x: (stage - 2.0) * 1.38,
    y: Number(useQuadrant ? node.q_y : node?.y_norm || 0) * 1.18,
    z: Number(useQuadrant ? node.q_z : node?.z_norm || 0) * 1.65,
  }
}

export function matchesQuadrantFilter(node, { stageFilter = null, quadrantFilter = '' } = {}) {
  if (!node) return false
  if (stageFilter !== null && stageFilter !== '' && Number(node.stage) !== Number(stageFilter)) {
    return false
  }
  if (quadrantFilter && node.quadrant !== quadrantFilter) {
    return false
  }
  return true
}

export function project3DPoint(point, cam, width, height) {
  const cy = Math.cos(cam.yaw)
  const sy = Math.sin(cam.yaw)
  const cp = Math.cos(cam.pitch)
  const sp = Math.sin(cam.pitch)

  const x1 = point.x * cy - point.z * sy
  const z1 = point.x * sy + point.z * cy
  const y2 = point.y * cp - z1 * sp
  const z2 = point.y * sp + z1 * cp

  const fov = 8.4
  const depth = Math.max(1.8, fov + z2)
  const scale = (Math.min(width, height) * 0.245 * cam.zoom * fov) / depth
  return {
    sx: width * 0.5 + x1 * scale,
    sy: height * 0.52 - y2 * scale,
    depth,
    scale,
  }
}

export function sampleCubic3D(p0, p1, p2, p3, steps = 16) {
  const pts = []
  const count = Math.max(2, steps)
  for (let i = 0; i <= count; i++) {
    const t = i / count
    const mt = 1 - t
    const mt2 = mt * mt
    const t2 = t * t
    pts.push({
      x: mt2 * mt * p0.x + 3 * mt2 * t * p1.x + 3 * mt * t2 * p2.x + t2 * t * p3.x,
      y: mt2 * mt * p0.y + 3 * mt2 * t * p1.y + 3 * mt * t2 * p2.y + t2 * t * p3.y,
      z: mt2 * mt * p0.z + 3 * mt2 * t * p1.z + 3 * mt * t2 * p2.z + t2 * t * p3.z,
    })
  }
  return pts
}

export function distToSegment2D(mx, my, ax, ay, bx, by) {
  const dx = bx - ax
  const dy = by - ay
  const len2 = dx * dx + dy * dy
  if (len2 < 1e-6) return Math.hypot(mx - ax, my - ay)
  const t = Math.max(0, Math.min(1, ((mx - ax) * dx + (my - ay) * dy) / len2))
  return Math.hypot(mx - (ax + t * dx), my - (ay + t * dy))
}

export function hitTestProjected(mx, my, projectedNodes, projectedEdges, { nodePad = 7, edgeThreshold = 9.0 } = {}) {
  for (let i = projectedNodes.length - 1; i >= 0; i--) {
    const item = projectedNodes[i]
    if (Math.hypot(mx - item.pr.sx, my - item.pr.sy) <= item.r + nodePad) {
      return { kind: 'node', node: item.n, sx: item.pr.sx, sy: item.pr.sy }
    }
  }
  let best = null
  let bestDist = edgeThreshold
  for (const pe of projectedEdges) {
    const pts = pe.screenPts
    for (let i = 1; i < pts.length; i++) {
      const d = distToSegment2D(mx, my, pts[i - 1].sx, pts[i - 1].sy, pts[i].sx, pts[i].sy)
      if (d < bestDist) {
        bestDist = d
        best = pe
      }
    }
  }
  if (best) {
    return { kind: 'edge', edge: best.e, node: best.tn, sx: mx, sy: my }
  }
  return null
}

export function computeLineageSpotlight(rootId, nodeById, edges) {
  const anc = new Set()
  const desc = new Set()
  const activeEdges = new Set()
  if (!rootId || !nodeById[rootId]) {
    return { anc, desc, all: new Set(), activeEdges }
  }
  const parentsOf = {}
  const childrenOf = {}
  for (const e of edges) {
    if (e.kind === 'model_emit') continue
    ;(parentsOf[e.target] ||= []).push(e)
    ;(childrenOf[e.source] ||= []).push(e)
  }
  const qUp = [rootId]
  anc.add(rootId)
  while (qUp.length) {
    const cur = qUp.shift()
    for (const e of parentsOf[cur] || []) {
      activeEdges.add(e.id)
      if (!anc.has(e.source)) {
        anc.add(e.source)
        qUp.push(e.source)
      }
    }
  }
  const qDn = [rootId]
  desc.add(rootId)
  while (qDn.length) {
    const cur = qDn.shift()
    for (const e of childrenOf[cur] || []) {
      activeEdges.add(e.id)
      if (!desc.has(e.target)) {
        desc.add(e.target)
        qDn.push(e.target)
      }
    }
  }
  return { anc, desc, all: new Set([...anc, ...desc]), activeEdges }
}
