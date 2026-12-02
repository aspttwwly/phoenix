import test from 'node:test'
import assert from 'node:assert/strict'
import { createStudioApi } from '../src/studioApi.js'

test('studioApi exposes Strategy Factory guardrails, 3-stage pipeline, and live baseline endpoints', async () => {
  const calls = []
  const transport = {
    request: async (path, options = {}) => {
      calls.push({ path, method: options.method || 'GET', data: options.data })
      return { ok: true }
    },
  }
  const api = createStudioApi({ transport })

  await api.factory('qst_1')
  await api.backfillFactoryReturns('qst_1', { max_candidates: 8 })
  await api.recordFactoryStage('qst_1', 'scnd_a', { stage: 'optimized', sharpe: 1.1, cagr_pct: 10.2 })
  await api.promoteFactoryCandidate('qst_1', 'scnd_a', { promote: true, note: 'low decay' })
  await api.exportFactoryHandoff('qst_1', 'scnd_a')
  await api.compareFactoryCandidate('qst_1', 'scnd_a', 'bl_live_right_trend')
  await api.factoryBaselines()
  await api.discoverM600Baselines()
  await api.saveFactoryBaseline({ baseline_id: 'bl_live_left_osc', name: '线上左侧', style_scope: 'left_osc', sharpe: 0.55 })
  await api.importFactoryBaselineTrack('bl_live_left_osc', { default_segment: 'STRICT_WFO_OOS', merge_mode: 'append', records: [] })
  await api.deleteFactoryBaseline('bl_custom_1')

  assert.deepEqual(
    calls.map((c) => [c.method, c.path]),
    [
      ['GET', '/studio/quests/qst_1/factory'],
      ['POST', '/studio/quests/qst_1/factory/backfill-returns'],
      ['POST', '/studio/quests/qst_1/factory/pipeline/scnd_a/stage'],
      ['POST', '/studio/quests/qst_1/factory/pipeline/scnd_a/promote'],
      ['GET', '/studio/quests/qst_1/factory/pipeline/scnd_a/handoff'],
      ['GET', '/studio/quests/qst_1/factory/compare/scnd_a?baseline_id=bl_live_right_trend'],
      ['GET', '/studio/factory/baselines'],
      ['GET', '/studio/factory/baselines/discover-m600'],
      ['POST', '/studio/factory/baselines'],
      ['POST', '/studio/factory/baselines/bl_live_left_osc/import-track'],
      ['DELETE', '/studio/factory/baselines/bl_custom_1'],
    ],
  )
  assert.equal(calls[2].data.stage, 'optimized')
  assert.equal(calls[3].data.promote, true)
  assert.equal(calls[8].data.style_scope, 'left_osc')
  assert.equal(calls[9].data.default_segment, 'STRICT_WFO_OOS')
})
