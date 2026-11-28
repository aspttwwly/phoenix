import test from 'node:test'
import assert from 'node:assert/strict'
import {
  computeLineageSpotlight,
  distToSegment2D,
  hitTestProjected,
  matchesQuadrantFilter,
  project3DPoint,
  sampleCubic3D,
  worldPosForNode,
} from '../src/studioLineage3d.js'

test('worldPosForNode supports topology and Plan B quadrant layouts', () => {
  const n = { stage: 2, y_norm: 0.2, z_norm: -0.5, q_y: 0.75, q_z: 0.6, quadrant: 'Q1' }
  const topo = worldPosForNode(n, 'topology')
  const quad = worldPosForNode(n, 'quadrant')
  assert.equal(topo.x, 0)
  assert.ok(Math.abs(topo.y - 0.2 * 1.18) < 1e-6)
  assert.ok(Math.abs(quad.y - 0.75 * 1.18) < 1e-6)
  assert.ok(Math.abs(quad.z - 0.6 * 1.65) < 1e-6)
  // L0 origin stays topological even in quadrant mode
  const origin = { stage: 0, y_norm: 0, z_norm: -0.8, q_y: null, q_z: null }
  assert.ok(Math.abs(worldPosForNode(origin, 'quadrant').z - -0.8 * 1.65) < 1e-6)
})

test('matchesQuadrantFilter filters by stage and quadrant cleanly', () => {
  const n1 = { stage: 2, quadrant: 'Q1' }
  const n2 = { stage: 3, quadrant: 'Q4' }
  assert.equal(matchesQuadrantFilter(n1, { stageFilter: null, quadrantFilter: '' }), true)
  assert.equal(matchesQuadrantFilter(n1, { stageFilter: 2, quadrantFilter: 'Q1' }), true)
  assert.equal(matchesQuadrantFilter(n1, { stageFilter: 3, quadrantFilter: 'Q1' }), false)
  assert.equal(matchesQuadrantFilter(n2, { stageFilter: null, quadrantFilter: 'Q4' }), true)
  assert.equal(matchesQuadrantFilter(n2, { stageFilter: null, quadrantFilter: 'Q1' }), false)
})

test('project3DPoint preserves center alignment and perspective foreshortening', () => {
  const cam = { yaw: 0, pitch: 0, zoom: 1.0 }
  const origin = project3DPoint({ x: 0, y: 0, z: 0 }, cam, 800, 500)
  assert.equal(origin.sx, 400)
  assert.equal(origin.sy, 260)

  const near = project3DPoint({ x: 1, y: 0, z: -1 }, cam, 800, 500)
  const far = project3DPoint({ x: 1, y: 0, z: 2 }, cam, 800, 500)
  assert.ok(near.scale > far.scale, 'closer point must project with larger scale')
  assert.ok(near.sx > far.sx, 'closer point at x=1 must appear further right than farther point')
})

test('sampleCubic3D hits endpoints exactly and honors intermediate lift', () => {
  const p0 = worldPosForNode({ stage: 1, y_norm: 0, z_norm: 0 })
  const p3 = worldPosForNode({ stage: 3, y_norm: 0.5, z_norm: 0.4 })
  const p1 = { x: p0.x + 1, y: p0.y + 0.5, z: p0.z }
  const p2 = { x: p3.x - 1, y: p3.y + 0.5, z: p3.z }
  const pts = sampleCubic3D(p0, p1, p2, p3, 10)
  assert.equal(pts.length, 11)
  assert.deepEqual(pts[0], p0)
  assert.ok(Math.abs(pts[10].x - p3.x) < 1e-9 && Math.abs(pts[10].y - p3.y) < 1e-9)
  assert.ok(pts[5].y > (p0.y + p3.y) / 2, 'midpoint must reflect control point lift')
})

test('hitTestProjected prioritizes frontmost node over edge segments and detects single-line clicks', () => {
  assert.equal(distToSegment2D(5, 3, 0, 0, 10, 0), 3)
  const nA = { id: 'a', name: 'A' }
  const nB = { id: 'b', name: 'B' }
  const projNodes = [
    { n: nA, pr: { sx: 100, sy: 100 }, r: 6 },
    { n: nB, pr: { sx: 200, sy: 100 }, r: 6 },
  ]
  const projEdges = [
    { e: { id: 'e:a->b', source: 'a', target: 'b' }, tn: nB, screenPts: [{ sx: 100, sy: 100 }, { sx: 200, sy: 100 }] },
  ]
  const hitNode = hitTestProjected(102, 101, projNodes, projEdges)
  assert.equal(hitNode?.kind, 'node')
  assert.equal(hitNode?.node.id, 'a')

  const hitEdge = hitTestProjected(150, 104, projNodes, projEdges)
  assert.equal(hitEdge?.kind, 'edge')
  assert.equal(hitEdge?.edge.id, 'e:a->b')

  const miss = hitTestProjected(150, 130, projNodes, projEdges)
  assert.equal(miss, null)
})

test('computeLineageSpotlight isolates bidirectional ancestors and descendants excluding unrelated branches', () => {
  const nodes = {
    o: { id: 'o' },
    p: { id: 'p' },
    c: { id: 'c' },
    d: { id: 'd' },
    other: { id: 'other' },
  }
  const edges = [
    { id: 'e1', source: 'o', target: 'p', kind: 'diverge' },
    { id: 'e2', source: 'p', target: 'c', kind: 'refine' },
    { id: 'e3', source: 'c', target: 'd', kind: 'shadow_lock' },
    { id: 'e4', source: 'o', target: 'other', kind: 'diverge' },
    { id: 'e5', source: 'o', target: 'c', kind: 'model_emit' },
  ]
  const sp = computeLineageSpotlight('c', nodes, edges)
  assert.deepEqual([...sp.anc].sort(), ['c', 'o', 'p'])
  assert.deepEqual([...sp.desc].sort(), ['c', 'd'])
  assert.equal(sp.all.has('other'), false)
  assert.equal(sp.activeEdges.has('e5'), false)
})
