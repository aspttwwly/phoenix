import assert from 'node:assert/strict'
import test from 'node:test'
import { createEngineeringApi } from '../src/engineeringApi.js'
import { taskStatusLabel } from '../src/taskBoardState.js'
import { canResolveEngineeringUnknown, engineeringActionLabel, engineeringCanAction, engineeringEvidenceLabel, engineeringHasPendingJob,
  engineeringResultLabel, engineeringStatusLabel, findingStatusLabel, publicEngineeringProfiles,
  validEngineeringSnapshot } from '../src/engineeringState.js'

const snapshot = (changes = {}) => ({ task_id: 't1', version: 0, proposals: [], deliveries: [], experiments: [],
  validations: [], reviews: [], findings: [], acceptances: [], jobs: [], allowed_actions: ['prepare_workspace'],
  blocked_reasons: [], engineering_result: 'unverified', ...changes })
const jsonResponse = (value, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const fixture = (handler) => {
  const calls = []
  let sequence = 0
  const api = createEngineeringApi({ getApiKey: () => '', makeId: () => `engineering-${++sequence}`,
    fetchImpl: async (url, init) => {
      calls.push({ url, ...init })
      return url.endsWith('/session') ? jsonResponse({ csrf_token: 'fixture-csrf' }) : handler(url, init)
    } })
  return { api, calls }
}

test('an engineering snapshot uses its own strict version, including uninitialized zero', () => {
  assert.equal(validEngineeringSnapshot(snapshot(), 't1'), true)
  assert.equal(validEngineeringSnapshot(snapshot({ version: '0' }), 't1'), false)
  assert.equal(validEngineeringSnapshot(snapshot({ version: -1 }), 't1'), false)
  assert.equal(validEngineeringSnapshot(snapshot({ jobs: undefined }), 't1'), false)
  assert.equal(validEngineeringSnapshot(snapshot(), 'different-task'), false)
})

test('a successful job, model verdict, or manual pass never creates engineering acceptance', () => {
  assert.match(engineeringResultLabel(snapshot({ jobs: [{ status: 'succeeded' }], reviews: [{ verdict: 'pass' }] })), /尚未验证/)
  assert.match(engineeringResultLabel({ declared_verdict: 'pass', status: 'completed' }), /尚未验证/)
  assert.match(engineeringResultLabel({ engineering_result: 'passed' }), /验收已通过/)
  assert.equal(taskStatusLabel({ status: 'completed', completion_kind: 'engineering_delivery' }), '工程交付归档')
  assert.match(engineeringStatusLabel('succeeded'), /不代表工程验收/)
})

test('pending and unknown engineering effects freeze subsequent manual actions', () => {
  for (const status of ['queued', 'running', 'dispatching', 'state_unknown', 'dispatch_unknown']) {
    const state = snapshot({ jobs: [{ status }] })
    assert.equal(engineeringHasPendingJob(state), true, status)
    assert.equal(engineeringCanAction(state, 'prepare_workspace'), false, status)
  }
  assert.equal(engineeringCanAction(snapshot({ jobs: [{ status: 'succeeded' }] }), 'prepare_workspace'), true)
  const sealed = { status: 'state_unknown', resolved_at: '2026-10-27T16:00:00+08:00' }
  assert.equal(canResolveEngineeringUnknown(sealed), false)
  assert.equal(engineeringHasPendingJob(snapshot({ jobs: [sealed] })), false)
})

test('the UI requires server permission and never exposes agent workspace or legacy acceptance', () => {
  assert.equal(engineeringCanAction(snapshot(), 'run_tests'), false)
  assert.equal(engineeringCanAction(snapshot({ allowed_actions: ['agent_workspace', 'engineering_accept'] }), 'agent_workspace'), false)
  assert.equal(engineeringCanAction(snapshot({ allowed_actions: ['engineering_accept'] }), 'engineering_accept'), false)
  assert.match(engineeringActionLabel('request_model_proposal'), /不应用/)
})

test('stale evidence stays expired and reporting a fix is not issue closure', () => {
  assert.match(engineeringEvidenceLabel({ status: 'passed', stale: true }), /已过期/)
  assert.match(engineeringEvidenceLabel({ verdict: 'pass', stale: true }), /已过期/)
  assert.match(engineeringEvidenceLabel({ status: 'unknown' }), /未核实/)
  assert.match(findingStatusLabel('fixed_reported'), /待独立核验/)
  assert.match(findingStatusLabel('resolved'), /后续复核/)
})

test('engineering profile choices preserve roles and unavailability', () => {
  const profiles = [{ profile_id: 'proposal', roles: ['implementer'], enabled: true },
    { profile_id: 'review', roles: ['reviewer'], enabled: false, blocked_reasons: ['Unavailable'] },
    { profile_id: 'unbound', enabled: true }]
  assert.deepEqual(publicEngineeringProfiles(profiles, 'reviewer'), [profiles[1]])
  assert.deepEqual(publicEngineeringProfiles(profiles, 'acceptor'), [])
})

test('polling profiles, jobs, events and handoff never starts commands or a write session', async () => {
  const { api, calls } = fixture(() => jsonResponse({ events: [], next_seq: 12 }))
  await api.profiles()
  await api.task('t/1')
  await api.job('job/1')
  await api.events('t/1', 12)
  await api.handoff('t/1')
  assert.equal(calls.length, 5)
  assert.ok(calls.every((call) => call.method === 'GET' && !call.headers['X-Phoenix-CSRF']))
  assert.equal(calls.at(-1).url, '/api/collaboration/engineering/tasks/t%2F1/handoff')
})

test('one explicit action sends one command, with engineering CAS, without triggering a next stage', async () => {
  const { api, calls } = fixture(() => jsonResponse({ data: { job: { action: 'apply_proposal', status: 'queued' } } }, 202))
  const body = { action: 'apply_proposal', payload: { proposal_id: 'proposal1' }, expected_version: 17 }
  const result = await api.command('t1', body)
  assert.equal(calls.length, 2)
  assert.equal(calls[0].url, '/api/collaboration/session')
  assert.equal(calls[1].url, '/api/collaboration/engineering/tasks/t1/commands')
  assert.equal(calls[1].headers['X-Phoenix-CSRF'], 'fixture-csrf')
  assert.deepEqual(JSON.parse(calls[1].body), body)
  assert.equal(result.data.job.status, 'queued')
  assert.equal(calls.filter((call) => call.method === 'POST').length, 1)
})

test('a lost engineering acknowledgement never automatically repeats the external action', async () => {
  let attempts = 0
  const { api, calls } = fixture(() => {
    if (++attempts === 1) throw new Error('lost response')
    return jsonResponse({ replayed: true, data: { job: { status: 'queued' } } }, 202)
  })
  const body = { action: 'run_backtest', payload: { delivery_id: 'd1', experiment_id: 'e1' }, expected_version: 4 }
  await assert.rejects(api.command('t1', body), (error) => error.uncertain === true)
  assert.equal(attempts, 1)
  const replay = await api.command('t1', body)
  assert.equal(replay.replayed, true)
  assert.equal(calls[1].headers['Idempotency-Key'], calls[2].headers['Idempotency-Key'])
})

test('an engineering version conflict remains a visible error and is not retried', async () => {
  const { api, calls } = fixture(() => jsonResponse({ detail: { code: 'version_conflict', message: 'Refresh.', current_version: 9 } }, 409))
  await assert.rejects(api.command('t1', { action: 'run_tests', payload: { delivery_id: 'd1' }, expected_version: 8 }),
    (error) => error.status === 409 && error.currentVersion === 9 && !error.uncertain)
  assert.equal(calls.filter((call) => call.method === 'POST').length, 1)
})

test('unknown reconciliation sends only server-check intent and never retries the engineering command', async () => {
  const { api, calls } = fixture(() => jsonResponse({ data: { job: { status: 'state_unknown', resolved_at: 'now' } } }))
  const body = { expected_version: 11, reason: 'Inspect recorded managed processes.' }
  const result = await api.resolve('job/1', body)
  assert.equal(result.data.job.status, 'state_unknown')
  assert.equal(calls.length, 2)
  assert.equal(calls[1].url, '/api/collaboration/engineering/jobs/job%2F1/resolve')
  assert.deepEqual(JSON.parse(calls[1].body), body)
  assert.ok(calls.every((call) => !call.url.endsWith('/commands')))
})
