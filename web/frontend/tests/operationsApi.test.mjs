import assert from 'node:assert/strict'
import { t, getLocale } from '../src/i18n.js'
import test from 'node:test'
import fs from 'node:fs'
import vm from 'node:vm'
import { ref, computed } from 'vue'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import { createOperationsApi } from '../src/operationsApi.js'

const response = (value, status = 200) => ({ ok: status < 400, status, json: async () => value })
function fixture(handler = () => response({})) {
  const calls = []
  let counter = 0
  const api = createOperationsApi({
    getApiKey: () => '', makeId: () => `request-${++counter}`,
    fetchImpl: async (url, options) => {
      const call = { url, method: options.method, headers: options.headers, body: options.body }
      calls.push(call)
      if (url === '/api/collaboration/session') return response({ csrf_token: 'fixture-csrf' })
      return handler(call)
    },
  })
  return { api, calls }
}

test('P4 observation and verification reads never establish a write session or dispatch work', async () => {
  const { api, calls } = fixture()
  await api.status()
  await api.status('task/1?x')
  await api.backups()
  await api.verifyBackup('backup/1')
  await api.projectCatalog()
  await api.connections()
  await api.connections('project/1')
  await api.observeConnection('connection/1')
  await api.taskLinks('task/1')
  await api.verifyLink('link/1')
  assert.equal(calls.length, 10)
  assert.ok(calls.every(call => call.method === 'GET' && !call.headers['X-Phoenix-CSRF'] && !call.body))
  assert.equal(calls[1].url, '/api/collaboration/operations/status?task_id=task%2F1%3Fx')
  assert.equal(calls[7].url, '/api/collaboration/operations/projects/connections/connection%2F1/observation')
  assert.equal(calls[9].url, '/api/collaboration/operations/projects/links/link%2F1/verification')
  assert.equal(api.execute, undefined)
  assert.equal(api.start, undefined)
  assert.equal(api.stop, undefined)
})

test('backup creation is exactly one explicit CSRF-protected owner command', async () => {
  const { api, calls } = fixture(() => response({ data: { package: { package_id: 'bkp_fixture' } }, replayed: false }))
  const result = await api.createBackup('A manual checkpoint.', { idempotencyKey: 'same-owner-operation' })
  assert.equal(result.data.package.package_id, 'bkp_fixture')
  assert.equal(calls.length, 2)
  assert.equal(calls[0].url, '/api/collaboration/session')
  assert.equal(calls[1].method, 'POST')
  assert.equal(calls[1].url, '/api/collaboration/operations/backups')
  assert.equal(calls[1].headers['X-Phoenix-CSRF'], 'fixture-csrf')
  assert.equal(calls[1].headers['Idempotency-Key'], 'same-owner-operation')
  assert.deepEqual(JSON.parse(calls[1].body), { reason: 'A manual checkpoint.' })
})

test('restore and activation are separate explicit commands with the fixed manifest anchor', async () => {
  const { api, calls } = fixture(() => response({ data: {} }))
  const anchor = 'a'.repeat(64)
  await api.restoreBackup('bkp/fixture', { manifest_sha256: anchor, reason: 'Restore separately.' })
  assert.equal(calls.filter(call => call.method === 'POST').length, 1)
  assert.equal(calls.at(-1).url, '/api/collaboration/operations/backups/bkp%2Ffixture/restore')
  assert.deepEqual(JSON.parse(calls.at(-1).body), { manifest_sha256: anchor, reason: 'Restore separately.' })
  assert.ok(!calls.some(call => call.url.endsWith('/activate')))
  await api.activateRecovery({ manifest_sha256: anchor, reason: 'Evidence reviewed.' })
  assert.equal(calls.at(-1).url, '/api/collaboration/operations/recovery/activate')
  assert.ok(!calls.some(call => /start|execute|model|commands/.test(call.url)))
})

test('project registration and saved-run attachment retain independent CAS and optional delivery binding', async () => {
  const { api, calls } = fixture(() => response({ data: {} }))
  await api.connectProject({ project_id: 'prj_fixture', adapter_id: 'registered_only', expected_version: 4 })
  assert.deepEqual(JSON.parse(calls.at(-1).body), { project_id: 'prj_fixture', adapter_id: 'registered_only', expected_version: 4 })
  await api.refreshConnection('conn/fixture', { expected_version: 2 })
  assert.equal(calls.at(-1).url, '/api/collaboration/operations/projects/connections/conn%2Ffixture/refresh')
  const payload = { task_id: 'task_fixture', external_run_id: '123456789abc', delivery_id: null, expected_version: 9 }
  await api.attachRun('conn/fixture', payload)
  assert.equal(calls.at(-1).url, '/api/collaboration/operations/projects/connections/conn%2Ffixture/runs')
  assert.deepEqual(JSON.parse(calls.at(-1).body), payload)
  assert.ok(calls.filter(call => call.method === 'POST').every(call => call.headers['X-Phoenix-CSRF']))
})

test('an uncertain write is surfaced once and never automatically repeated', async () => {
  let attempts = 0
  const { api, calls } = fixture(() => { attempts += 1; throw Error('Connection lost') })
  await assert.rejects(api.createBackup('Keep draft.', { idempotencyKey: 'lost-ack' }), error => error.uncertain === true)
  assert.equal(attempts, 1)
  assert.equal(calls.length, 2)
  await api.backups().catch(() => {})
  assert.equal(attempts, 2)
  assert.equal(calls.at(-1).method, 'GET')
  assert.equal(calls.filter(call => call.method === 'POST').length, 1)
})

test('an explicit original-request check uses exactly the same operation identity and frozen body', async () => {
  let first = true
  const { api, calls } = fixture(() => {
    if (first) { first = false; throw Error('Lost acknowledgement') }
    return response({ data: { target_root: 'fixture' }, replayed: true })
  })
  const data = { manifest_sha256: 'b'.repeat(64), reason: 'Manual restore.' }
  await api.restoreBackup('backup', data, { idempotencyKey: 'restore-once' }).catch(() => {})
  const result = await api.restoreBackup('backup', data, { idempotencyKey: 'restore-once' })
  const writes = calls.filter(call => call.method === 'POST')
  assert.equal(writes.length, 2)
  assert.equal(writes[0].headers['Idempotency-Key'], writes[1].headers['Idempotency-Key'])
  assert.equal(writes[0].body, writes[1].body)
  assert.equal(result.replayed, true)
})

test('version conflicts and server-side ownership rejections stay visible without a retry', async () => {
  const { api, calls } = fixture(() => response({ detail: { code: 'external_execution_owner', message: 'Legacy owns execution.' } }, 409))
  await assert.rejects(api.attachRun('connection', { expected_version: 1 }), error => error.status === 409 && error.code === 'external_execution_owner')
  assert.equal(calls.filter(call => call.method === 'POST').length, 1)
})

test('transport options cannot change a declared owner command into a different HTTP method', async () => {
  const { api, calls } = fixture(() => response({ data: {} }))
  await api.createBackup('Explicit request.', { method: 'GET', idempotencyKey: 'fixed-method' })
  assert.equal(calls.at(-1).method, 'POST')
})

function viewFixture(overrides = {}, recovery = { state: 'original', writable: true }) {
  const source = fs.readFileSync(new URL('../src/views/OperationsView.vue', import.meta.url), 'utf8')
  const { descriptor, errors } = parse(source)
  assert.equal(errors.length, 0)
  const compiled = compileScript(descriptor, { id: 'operations-behavior' })
  const template = compileTemplate({ source: descriptor.template.content, filename: 'OperationsView.vue', id: 'operations-behavior', compilerOptions: { bindingMetadata: compiled.bindings } })
  assert.equal(template.errors.length, 0)
  const calls = [], mounted = []
  const current = { data_root: 'fixture-data', recovery, budgets: [], workers: {} }
  const operationsApi = {
    status: async () => { calls.push('GET status'); return current },
    backups: async () => { calls.push('GET backups'); return [] },
    projectCatalog: async () => { calls.push('GET catalog'); return [] },
    connections: async () => { calls.push('GET connections'); return [] },
    ...overrides,
  }
  const script = descriptor.scriptSetup.content.replace(/^import .*$/gm, '')
  const exposed = ['refreshAll', 'submitBackup', 'submitActivation', 'retryUncertain', 'submitAttach', 'canWrite', 'canActivate', 'canAttach', 'backupReason', 'activationReason', 'uncertainAction', 'readFailed', 'readErrors', 'status', 'packages', 'selectedTask', 'connections', 'selectedConnectionId', 'observation', 'externalRunId', 'error', 'number', 'seconds', 'uiText']
  let id = 0
  const state = new vm.Script(`(function(){${script}\nreturn {${exposed.join(',')}}})()`).runInNewContext({
    ref, computed, t, getLocale, useRoute: () => ({ query: {} }), onMounted: callback => mounted.push(callback), onUnmounted() {}, watch() {},
    operationsApi, taskApi: { projects: async () => { calls.push('GET projects'); return [] } }, engineeringApi: {},
    taskLink: () => '/tasks', displayTime: value => value, taskErrorText: error => error.message || 'Unknown',
    crypto: { randomUUID: () => `manual-ui-${++id}` },
  })
  return { state, mounted, calls, current }
}

test('operations page initialization performs only independent GET reads and preserves unknown status', async () => {
  const { state, mounted, calls } = viewFixture({ status: async () => { throw Error('Offline fixture') } })
  assert.equal(mounted.length, 1)
  await mounted[0]()
  assert.equal(calls.length, 4)
  assert.ok(calls.every(call => call.startsWith('GET ')))
  assert.equal(state.status.value, null)
  assert.equal(state.packages.value.length, 0)
  assert.equal(state.readFailed.value, true)
  assert.equal(state.canWrite.value, false)
  assert.equal(state.number(null), '—')
  assert.equal(state.number(0), '0')
  assert.equal(state.seconds(null), '—')
})

test('the operations page locks new writes after an uncertain response and checks only the original frozen operation', async () => {
  const writes = []
  let first = true
  const { state, mounted } = viewFixture({ createBackup: async (reason, options) => {
    writes.push({ reason, key: options.idempotencyKey })
    if (first) { first = false; throw Object.assign(Error('Lost acknowledgement'), { uncertain: true }) }
    return { data: { package: { package_id: 'bkp_fixture', manifest_sha256: 'a'.repeat(64) } }, replayed: true }
  } })
  await mounted[0]()
  state.backupReason.value = 'Original reason'
  await state.submitBackup()
  assert.equal(writes.length, 1)
  assert.ok(state.uncertainAction.value)
  assert.equal(state.canWrite.value, false)
  state.backupReason.value = 'Changed draft cannot replace pending request'
  await state.submitBackup()
  assert.equal(writes.length, 1)
  await state.refreshAll()
  assert.ok(state.uncertainAction.value)
  await state.retryUncertain()
  assert.equal(writes.length, 2)
  assert.equal(writes[0].key, writes[1].key)
  assert.equal(writes[0].reason, writes[1].reason)
  assert.equal(state.uncertainAction.value, null)
})

test('a quarantined recovery permits only explicit activation while ordinary writes stay closed', async () => {
  let activations = 0, backups = 0
  const manifest = 'b'.repeat(64)
  const { state, mounted } = viewFixture({
    createBackup: async () => { backups += 1 },
    activateRecovery: async data => { activations += 1; assert.equal(data.manifest_sha256, manifest); return { data: { recovery: { state: 'active', manifest_sha256: manifest } } } },
  }, { state: 'quarantined', writable: false, manifest_sha256: manifest })
  await mounted[0]()
  assert.equal(state.canWrite.value, false)
  assert.equal(state.canActivate.value, true)
  state.backupReason.value = 'Cannot write here'
  await state.submitBackup()
  assert.equal(backups, 0)
  assert.equal(activations, 0)
  state.activationReason.value = 'Reviewed recovery evidence'
  await state.submitActivation()
  assert.equal(activations, 1)
})

test('cross-project or archived task selections cannot submit an external-run attachment', async () => {
  let attachments = 0
  const { state, mounted } = viewFixture({ attachRun: async () => { attachments += 1 } })
  await mounted[0]()
  state.connections.value = [{ connection_id: 'connection', project_id: 'project-a' }]
  state.selectedConnectionId.value = 'connection'
  state.selectedTask.value = { task_id: 'task', project_id: 'project-b', version: 1, status: 'ready' }
  state.observation.value = { runs: [{ id: '123456789abc', finishedAt: '2026-01-01', exitCode: 0 }] }
  state.externalRunId.value = '123456789abc'
  assert.equal(state.canAttach.value, false)
  await state.submitAttach()
  state.selectedTask.value = { task_id: 'task', project_id: 'project-a', version: 1, status: 'completed' }
  assert.equal(state.canAttach.value, false)
  await state.submitAttach()
  assert.equal(attachments, 0)
})

test('a malformed successful backup acknowledgement stays uncertain rather than claiming completion', async () => {
  const { state, mounted } = viewFixture({ createBackup: async () => ({ data: {} }) })
  await mounted[0]()
  state.backupReason.value = 'Keep original request'
  await state.submitBackup()
  assert.ok(state.uncertainAction.value)
  assert.equal(state.canWrite.value, false)
  assert.match(state.uiText(state.error.value), /回执/)
})
