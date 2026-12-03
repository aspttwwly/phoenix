import assert from 'node:assert/strict'
import test from 'node:test'
import { engineeringAdapterId, engineeringCanAction, engineeringResearchLabel } from '../src/engineeringState.js'

test('a registered engineering pilot has a distinct adapter and honest non-research label', () => {
  assert.equal(engineeringAdapterId({ selected_adapter_id: 'research_integrity_pilot_v1' }), 'research_integrity_pilot_v1')
  assert.match(engineeringResearchLabel('not_applicable'), /不适用/)
  assert.equal(engineeringAdapterId({ selected_adapter_id: 'arbitrary_project' }), null)
})

test('pilot selection does not grant execution actions or bypass an unknown prior attempt', () => {
  const state = { selected_adapter_id: 'research_integrity_pilot_v1', allowed_actions: [], jobs: [] }
  assert.equal(engineeringCanAction(state, 'prepare_workspace'), false)
  state.allowed_actions = ['run_tests']
  state.jobs = [{ status: 'state_unknown' }]
  assert.equal(engineeringCanAction(state, 'run_tests'), false)
  assert.equal(engineeringCanAction(state, 'run_backtest'), false)
})
