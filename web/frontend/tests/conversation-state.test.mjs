import assert from 'node:assert/strict'
import test from 'node:test'
import { createConversationApi } from '../src/conversationApi.js'
import { canCancelConversationJob, conversationCanSend, conversationStatusLabel, mergeConversationEvents,
  modelIdentity, nativeSessionLabel, sessionStateLabel, unresolvedUnknown, validConversationSnapshot } from '../src/conversationState.js'

const jsonResponse = (value, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const fixtureApi = (handler) => {
  const calls = []
  let next = 0
  const api = createConversationApi({ getApiKey: () => '', makeId: () => `conversation-${++next}`,
    fetchImpl: async (url, init) => {
      calls.push({ url, ...init })
      return url.endsWith('/session') ? jsonResponse({ csrf_token: 'fixture-csrf' }) : handler(url, init)
    } })
  return { api, calls }
}

test('dispatch, native confirmation, cancellation, and completion have different meanings', () => {
  assert.match(conversationStatusLabel('queued'), /尚未派发/)
  assert.match(conversationStatusLabel('dispatched'), /接收待确认/)
  assert.match(conversationStatusLabel('native_accepted'), /确认接收/)
  assert.match(conversationStatusLabel('cancel_requested'), /尚未确认结束/)
  assert.match(conversationStatusLabel('completed'), /非工程验收/)
  assert.match(conversationStatusLabel('unexpected'), /未知/)
  assert.equal(canCancelConversationJob({ status: 'completed' }), false)
  assert.equal(canCancelConversationJob({ status: 'running' }), true)
})

test('unknown dispatch cannot silently become a retry and replacement remains a new session', () => {
  const active = { session_id: 's1', state: 'active' }
  const snapshot = { execution_scope: 'discussion_only', jobs: [{ session_id: 's1', status: 'dispatch_unknown' }] }
  assert.equal(unresolvedUnknown(snapshot.jobs[0]), true)
  assert.equal(conversationCanSend(snapshot, active), false)
  assert.equal(conversationCanSend({ ...snapshot, jobs: [{ session_id: 's1', status: 'running' }] }, active), true)
  assert.equal(conversationCanSend({ ...snapshot, jobs: [] }, { ...active, state: 'requires_replacement' }), false)
  assert.match(sessionStateLabel('requires_replacement'), /新建会话/)
  assert.match(modelIdentity({ model: 'configured-only' }), /尚未确认/)
  assert.match(nativeSessionLabel({}), /尚无/)
})

test('snapshots and event cursors reject unrelated or malformed state', () => {
  const snapshot = { task_id: 't1', task_version: 3, execution_scope: 'discussion_only', sessions: [], messages: [], jobs: [] }
  assert.equal(validConversationSnapshot(snapshot, 't1'), true)
  assert.equal(validConversationSnapshot(snapshot, 't2'), false)
  assert.equal(validConversationSnapshot({ ...snapshot, task_version: '3' }, 't1'), false)
  assert.equal(validConversationSnapshot({ ...snapshot, execution_scope: 'write' }, 't1'), false)
  assert.deepEqual(mergeConversationEvents([{ seq: 2 }, { seq: 1 }], [{ seq: 2, newer: true }, { seq: 3 }, { seq: '4' }]),
    [{ seq: 1 }, { seq: 2, newer: true }, { seq: 3 }])
})

test('read-only polling never obtains CSRF or issues a mutation', async () => {
  const { api, calls } = fixtureApi(() => jsonResponse({ events: [], next_seq: 7 }))
  await api.profiles()
  await api.task('t/1')
  await api.events('t/1', 7)
  assert.deepEqual(calls.map((call) => call.url), [
    '/api/collaboration/conversations/profiles', '/api/collaboration/conversations/tasks/t%2F1',
    '/api/collaboration/conversations/tasks/t%2F1/events?after_seq=7',
  ])
  assert.ok(calls.every((call) => call.method === 'GET' && !call.headers['X-Phoenix-CSRF']))
})

test('sending uses the shared owner/CSRF/idempotency transport and keeps a queued response', async () => {
  const { api, calls } = fixtureApi(() => jsonResponse({ data: { job: { status: 'queued', executed: false } } }, 202))
  const result = await api.send('t1', { expected_version: 5, session_id: 's1', text: 'Discuss' })
  assert.equal(calls.length, 2)
  assert.equal(calls[0].url, '/api/collaboration/session')
  assert.equal(calls[1].headers['X-Phoenix-CSRF'], 'fixture-csrf')
  assert.equal(calls[1].headers['Idempotency-Key'], 'conversation-1')
  assert.equal(result.data.job.status, 'queued')
  assert.equal(result.data.job.executed, false)
})

test('an uncertain send is not automatically repeated; explicit identical retry uses its original key', async () => {
  let attempts = 0
  const { api, calls } = fixtureApi(() => {
    if (++attempts === 1) throw new Error('lost connection')
    return jsonResponse({ replayed: true, data: { job: { status: 'queued' } } }, 202)
  })
  const body = { expected_version: 5, session_id: 's1', text: 'Question' }
  await assert.rejects(api.send('t1', body), (error) => error.uncertain === true)
  assert.equal(attempts, 1)
  const retried = await api.send('t1', body)
  assert.equal(retried.replayed, true)
  assert.equal(calls[1].headers['Idempotency-Key'], calls[2].headers['Idempotency-Key'])
})

test('recover, cancel, and abandon are explicit commands with task version and reason', async () => {
  const { api, calls } = fixtureApi(() => jsonResponse({ data: {} }))
  await api.recover('t1', 'old', { expected_version: 4, profile_id: 'p2', reason: 'Native history unavailable' })
  await api.cancel('job1', { expected_version: 5, reason: 'Stop' })
  await api.resolve('job1', { expected_version: 6, decision: 'abandon', reason: 'Inspected' })
  assert.deepEqual(calls.slice(1).map((call) => call.url), [
    '/api/collaboration/conversations/tasks/t1/sessions/old/recover',
    '/api/collaboration/conversations/jobs/job1/cancel', '/api/collaboration/conversations/jobs/job1/resolve',
  ])
  assert.equal(JSON.parse(calls.at(-1).body).decision, 'abandon')
})

test('a server error after a write remains uncertain and keeps its original operation key', async () => {
  let attempts = 0
  const { api, calls } = fixtureApi(() => ++attempts === 1
    ? jsonResponse({ detail: { code: 'unavailable', message: 'Refresh before repeating.' } }, 503)
    : jsonResponse({ replayed: true }, 202))
  const body = { expected_version: 5, session_id: 's1', text: 'Question' }
  await assert.rejects(api.send('t1', body), (error) => error.status === 503 && error.uncertain === true)
  assert.equal(attempts, 1)
  await api.send('t1', body)
  assert.equal(calls[1].headers['Idempotency-Key'], calls[2].headers['Idempotency-Key'])
})

test('handoff export only reads a snapshot and never dispatches or recovers a session', async () => {
  const { api, calls } = fixtureApi(() => jsonResponse({ authoritative: false, markdown: '# Discussion history' }))
  const result = await api.handoff('t1')
  assert.equal(result.authoritative, false)
  assert.match(result.markdown, /Discussion history/)
  assert.equal(calls.length, 1)
  assert.equal(calls[0].method, 'GET')
  assert.equal(calls[0].url, '/api/collaboration/conversations/tasks/t1/handoff')
})
