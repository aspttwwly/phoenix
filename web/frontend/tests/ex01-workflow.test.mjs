import test from 'node:test'
import assert from 'node:assert/strict'
import { engineeringAdapterId, engineeringCanAction, engineeringCanSupplementEvidence, engineeringResearchLabel } from '../src/engineeringState.js'

for (const adapter of ['mr_ex01_v1', 'mr_ex02_v1', 'mr_ex03_v1']) {
test(`${adapter} uses its registered adapter and still requires explicit server permission`, () => {
  const state = { adapter_status: 'registered', selected_adapter_id: adapter, jobs: [], allowed_actions: [] }
  assert.equal(engineeringAdapterId(state), adapter)
  assert.equal(engineeringCanAction(state, 'prepare_workspace'), false)
  state.allowed_actions = ['prepare_workspace']
  assert.equal(engineeringCanAction(state, 'prepare_workspace'), true)
  assert.equal(engineeringCanAction({ ...state, adapter_status: 'unsupported' }, 'prepare_workspace'), false)
  assert.equal(engineeringCanAction({ ...state, jobs: [{ status: 'running' }] }, 'prepare_workspace'), false)
  assert.match(engineeringResearchLabel('not_applicable'), /不适用/)
})
}

test('evidence-only rework requires a current unresolved-evidence review and never grants an action', () => {
  const review = { review_id: 'r1', delivery_id: 'd1', verdict: 'unverified', stale: false }
  const state = { current_delivery_id: 'd1', reviews: [review], jobs: [], allowed_actions: [] }
  assert.equal(engineeringCanSupplementEvidence(state, 'r1'), true)
  assert.equal(engineeringCanAction(state, 'request_rework'), false)
  for (const changed of [{ verdict: 'rework' }, { verdict: 'pass' }, { stale: true }, { delivery_id: 'old' }]) {
    assert.equal(engineeringCanSupplementEvidence({ ...state, reviews: [{ ...review, ...changed }] }, 'r1'), false)
  }
  assert.equal(engineeringCanSupplementEvidence(state, 'missing'), false)
  assert.equal(engineeringCanSupplementEvidence({ reviews: [{ review_id: 'r1', verdict: 'unverified' }] }, 'r1'), false)
  assert.equal(engineeringCanSupplementEvidence(null, 'r1'), false)
})
