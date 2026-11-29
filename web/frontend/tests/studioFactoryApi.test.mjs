import test from 'node:test'
import assert from 'node:assert/strict'
import { createStudioApi } from '../src/studioApi.js'

test('studioApi exposes all 5 Strategy Factory guardrail and 3-stage pipeline endpoints', async () => {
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

  assert.deepEqual(
    calls.map((c) => [c.method, c.path]),
    [
      ['GET', '/studio/quests/qst_1/factory'],
      ['POST', '/studio/quests/qst_1/factory/backfill-returns'],
      ['POST', '/studio/quests/qst_1/factory/pipeline/scnd_a/stage'],
      ['POST', '/studio/quests/qst_1/factory/pipeline/scnd_a/promote'],
      ['GET', '/studio/quests/qst_1/factory/pipeline/scnd_a/handoff'],
    ],
  )
  assert.equal(calls[2].data.stage, 'optimized')
  assert.equal(calls[3].data.promote, true)
})
