import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import vm from 'node:vm'
import { computed, effectScope, nextTick, reactive, readonly, ref, shallowRef, watch } from 'vue'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import { createWorkspaceReadFeed, workspaceReads } from '../src/workspaceReadFeed.js'
import { buildWorkspaceTicker, routeGeometryScene, geometryOptionFromEvent } from '../src/workspaceChrome.js'
import { createTaskApi, TaskApiError } from '../src/taskApi.js'
import { initializeI18n, registerMessages, setLocale, t, locale, toggleLocale } from '../src/i18n.js'
import chrome from '../src/locales/chrome.js'
import core from '../src/locales/core.js'
import collaboration from '../src/locales/collaboration.js'
import workspace from '../src/locales/workspace.js'

registerMessages(workspace, collaboration, chrome, core)
initializeI18n(null, null)
const task = (overrides = {}) => ({ task_id: 'task_chrome', project_id: 'project', title: 'EX03：意图版本',
  version: 1, status: 'ready', engineering_result: 'unverified', updated_at: '2026-10-28T03:00:00Z', ...overrides })
const engineering = (overrides = {}) => ({ task_id: 'task_chrome', version: 1, state: 'unprepared',
  engineering_result: 'unverified', jobs: [], findings: [], allowed_actions: ['prepare_workspace'], ...overrides })
const response = payload => ({ ok: true, status: 200, json: async () => payload })
const text = items => items.map(item => item.text).join(' ')

test('read feed projects immutable summary fields without retaining drafts, reports or model replies', () => {
  const feed = createWorkspaceReadFeed(), source = task({ drafts: { message: 'do not retain' },
    reports: [{ raw: 'source evidence' }], model_reply: 'call completed', blocked_reasons: ['goal_changed'] })
  const before = JSON.stringify(source)
  assert.equal(feed.publish('/tasks', [source]), true)
  const snapshot = feed.snapshot()
  assert.equal(JSON.stringify(source), before)
  assert.equal(snapshot.tasks[0].record_verified, true)
  assert.equal(Object.isFrozen(snapshot.tasks[0]), true)
  assert.equal(Object.isFrozen(snapshot.tasks[0].blocked_reasons), true)
  assert.equal(Object.hasOwn(snapshot.tasks[0], 'drafts'), false)
  assert.equal(Object.hasOwn(snapshot.tasks[0], 'reports'), false)
  assert.equal(Object.hasOwn(snapshot.tasks[0], 'model_reply'), false)
})

test('late GET responses cannot replace a newer task or engineering version', () => {
  const feed = createWorkspaceReadFeed()
  feed.publish('/tasks', [task({ version: 9, status: 'review_pending' })])
  feed.publish('/tasks/task_chrome', task({ version: 2, status: 'ready' }))
  feed.publish('/engineering/tasks/task_chrome', engineering({ version: 8, state: 'reviewed' }))
  feed.publish('/engineering/tasks/task_chrome', engineering({ version: 2, state: 'unprepared' }))
  assert.equal(feed.snapshot().tasks[0].version, 9)
  assert.equal(feed.snapshot().tasks[0].status, 'review_pending')
  assert.equal(feed.snapshot().engineering[0].state, 'reviewed')
})

test('malformed reads and failures mark retained records unverified without inventing an empty success', () => {
  const feed = createWorkspaceReadFeed()
  feed.publish('/tasks', [task({ status: 'completed', completion_kind: 'engineering_delivery', engineering_result: 'passed' })])
  feed.publish('/tasks', { tasks: [] })
  assert.equal(feed.snapshot().status, 'unverified')
  assert.equal(feed.snapshot().tasks.length, 1)
  assert.equal(feed.snapshot().tasks[0].record_verified, false)
  assert.match(text(buildWorkspaceTicker(feed.snapshot())), /状态待核验/)
  assert.doesNotMatch(text(buildWorkspaceTicker(feed.snapshot())), /工程验收通过/)
  feed.publish('/tasks/task_chrome', task())
  feed.fail('/engineering/tasks/task_chrome')
  assert.match(text(buildWorkspaceTicker(feed.snapshot())), /状态待核验/)
})

test('a completed model call or administrative archive never becomes engineering acceptance in the ticker', () => {
  const feed = createWorkspaceReadFeed()
  feed.publish('/tasks', [task({ status: 'review_pending', engineering_result: 'passed' })])
  assert.doesNotMatch(text(buildWorkspaceTicker(feed.snapshot())), /工程验收通过/)
  feed.publish('/tasks', [task({ status: 'completed', engineering_result: 'passed', completion_kind: 'manual_record' })])
  assert.doesNotMatch(text(buildWorkspaceTicker(feed.snapshot())), /工程验收通过/)
  feed.publish('/tasks', [task({ status: 'completed', engineering_result: 'passed', completion_kind: 'engineering_delivery' })])
  assert.match(text(buildWorkspaceTicker(feed.snapshot())), /工程验收通过/)
  feed.publish('/engineering/tasks/task_chrome', engineering({ state: 'completed', engineering_result: 'passed',
    jobs: [{ status: 'state_unknown' }] }))
  assert.doesNotMatch(text(buildWorkspaceTicker(feed.snapshot())), /工程验收通过/)
  assert.match(text(buildWorkspaceTicker(feed.snapshot())), /结果未知/)
  assert.doesNotMatch(text(buildWorkspaceTicker(feed.snapshot(), '', false)), /工程验收通过/)
})

test('selected-task context and actionable engineering findings stay distinct from curated lessons', () => {
  const feed = createWorkspaceReadFeed()
  feed.publish('/tasks', [task(), task({ task_id: 'task_other', title: 'Other task', status: 'completed' })])
  feed.publish('/engineering/tasks/task_chrome', engineering({ findings: [{ status: 'open' }], allowed_actions: ['request_review'] }))
  const items = buildWorkspaceTicker(feed.snapshot(), 'task_chrome')
  assert.match(items.find(item => item.id === 'focus').text, /1 项复核问题/)
  assert.match(items.find(item => item.id === 'lesson').text, /^经验提示：/)
  assert.match(text(items), /返工后重新测试/)
  assert.doesNotMatch(text(buildWorkspaceTicker(feed.snapshot(), 'task_missing')), /Other task|EX03/)
})

test('observer failures never change API results, and unsubscribed chrome stops receiving updates', () => {
  const feed = createWorkspaceReadFeed()
  let updates = 0
  feed.subscribe(() => { throw Error('broken optional observer') })
  const stop = feed.subscribe(() => { updates += 1 })
  assert.doesNotThrow(() => feed.publish('/tasks', [task()]))
  assert.equal(updates, 2)
  stop()
  feed.publish('/tasks', [task({ version: 2 })])
  assert.equal(updates, 2)
  assert.equal(feed.publish('/session', { csrf_token: 'fixture-only' }), false)
  assert.equal(feed.publish('/tasks/task_chrome/events', { events: [] }), false)
})

test('summary caches stay bounded for large collections and repeated failed engineering reads', () => {
  const feed = createWorkspaceReadFeed()
  const source = Array.from({ length: 450 }, (_, index) => task({ task_id: `task_${index}`, updated_at: String(index).padStart(4, '0') }))
  feed.publish('/tasks', source)
  assert.equal(feed.snapshot().tasks.length, 300)
  assert.equal(feed.snapshot().tasks.some(item => item.task_id === 'task_449'), true)
  for (let index = 0; index < 450; index++) feed.fail(`/engineering/tasks/task_${index}`)
  assert.equal(feed.snapshot().engineering.length, 300)
})

test('records absent from a later collection cannot retain a verified completion label', () => {
  const feed = createWorkspaceReadFeed()
  feed.publish('/tasks', [task({ status: 'completed', completion_kind: 'engineering_delivery', engineering_result: 'passed' })])
  feed.publish('/tasks', [])
  assert.doesNotMatch(text(buildWorkspaceTicker(feed.snapshot())), /工程验收通过/)
  assert.match(text(buildWorkspaceTicker(feed.snapshot())), /状态待核验/)
})

test('transport publishes existing GET results only, preserving payload identity, drafts and POST semantics', async () => {
  const id = 'task_transport_chrome', payload = task({ task_id: id }), calls = []
  const client = createTaskApi({ getApiKey: () => '', makeId: () => 'fixture-write', fetchImpl: async (url, options) => {
    calls.push({ url, ...options })
    if (url.endsWith('/session')) return response({ csrf_token: 'fixture-csrf' })
    return response(options.method === 'POST' ? { ...payload, version: 2, status: 'completed' } : payload)
  } })
  const draft = { objective: '原始草稿保持 / draft remains', expected_version: 1 }
  const before = JSON.stringify(draft)
  assert.equal(await client.task(id), payload)
  assert.equal(workspaceReads.snapshot().tasks.find(item => item.task_id === id).version, 1)
  await client.createPlan(id, draft)
  assert.equal(JSON.stringify(draft), before)
  assert.equal(workspaceReads.snapshot().tasks.find(item => item.task_id === id).version, 1)
  assert.equal(calls.length, 3)
  assert.equal(calls[0].method, 'GET')
  assert.equal(calls[2].method, 'POST')
  assert.equal(calls[2].headers['X-Phoenix-CSRF'], 'fixture-csrf')
  assert.equal(calls[2].body, JSON.stringify(draft))
})

test('failed GETs keep their original TaskApiError and do not trigger retry requests', async () => {
  const id = 'task_failed_chrome'
  workspaceReads.publish('/tasks/' + id, task({ task_id: id }))
  let reads = 0
  const client = createTaskApi({ getApiKey: () => '', fetchImpl: async () => { reads += 1; throw Error('offline fixture') } })
  await assert.rejects(client.task(id), error => error instanceof TaskApiError && error.code === 'network_error' && !error.uncertain)
  assert.equal(reads, 1)
  assert.equal(workspaceReads.snapshot().tasks.find(item => item.task_id === id).record_verified, false)
})

test('language changes reformat the same observed records without changing task titles or requiring new reads', () => {
  const feed = createWorkspaceReadFeed()
  feed.publish('/tasks', [task()])
  const before = JSON.stringify(feed.snapshot())
  setLocale('en')
  const english = text(buildWorkspaceTicker(feed.snapshot()))
  assert.match(english, /Current task: EX03：意图版本/)
  assert.match(english, /Practical tip:/)
  assert.doesNotMatch(english, /当前任务|经验提示|下一步/)
  assert.equal(JSON.stringify(feed.snapshot()), before)
  setLocale('zh-CN')
  assert.match(text(buildWorkspaceTicker(feed.snapshot())), /当前任务/)
  for (const [source, translated] of Object.entries(chrome)) assert.doesNotMatch(translated, /[\u3400-\u9fff]/u, source)
})

test('geometry choice handling ignores text fields and never reads a draft value', () => {
  let draftReads = 0
  const input = { closest: () => null, get value() { draftReads += 1; throw Error('Do not read drafts') } }
  assert.equal(geometryOptionFromEvent({ type: 'change', target: input }), null)
  assert.equal(geometryOptionFromEvent({ type: 'click', target: input }), null)
  assert.equal(draftReads, 0)
  const buttons = []
  const group = { className: 'conversation-roles', querySelectorAll: () => buttons }
  for (let index = 0; index < 4; index++) buttons.push({ parentElement: group, disabled: false })
  const keys = buttons.map(button => geometryOptionFromEvent({ type: 'click', target: { closest: () => button } }))
  assert.equal(new Set(keys).size, 4)
  assert.equal(new Set(keys.map(key => routeGeometryScene('/tasks', key))).size, 4)
})

function tickerHarness() {
  const filename = new URL('../src/components/WorkspaceTicker.vue', import.meta.url)
  const { descriptor, errors } = parse(fs.readFileSync(filename, 'utf8'))
  assert.deepEqual(errors, [])
  const script = compileScript(descriptor, { id: 'ticker-test' })
  assert.deepEqual(compileTemplate({ source: descriptor.template.content, filename: filename.pathname, id: 'ticker-test',
    compilerOptions: { bindingMetadata: script.bindings } }).errors, [])
  const mounted = [], unmounted = [], scope = effectScope(), feed = createWorkspaceReadFeed()
  const props = reactive({ connected: true, preferredTaskId: '' }), reduced = ref(false)
  let reads = 0
  const state = scope.run(() => vm.runInNewContext(descriptor.scriptSetup.content.replace(/^import .*$/gm, '')
    + '\n;({items, records, paused, duration})', { computed, ref, shallowRef, defineProps: () => props,
      inject: () => reduced, workspaceReads: feed, buildWorkspaceTicker,
      onMounted: callback => mounted.push(callback), onUnmounted: callback => unmounted.push(callback),
      taskApi: { request: async path => { reads += 1; assert.equal(path, '/tasks'); feed.publish(path, [task()]); return [] } },
    }))
  return { state, props, reduced, feed, get reads() { return reads }, mount() { mounted.forEach(callback => callback()) },
    unmount() { unmounted.forEach(callback => callback()); scope.stop() } }
}

test('persistent ticker reads once, preserves pause across context and language changes, and releases its subscriber', async () => {
  const harness = tickerHarness()
  harness.mount()
  assert.equal(harness.reads, 1)
  harness.state.paused.value = true
  harness.props.preferredTaskId = 'task_chrome'
  setLocale('en')
  await nextTick()
  assert.equal(harness.reads, 1)
  assert.equal(harness.state.paused.value, true)
  assert.match(text(harness.state.items.value), /Current task:/)
  harness.reduced.value = true
  harness.props.connected = false
  await nextTick()
  assert.equal(harness.reads, 1)
  assert.doesNotMatch(text(harness.state.items.value), /accepted/)
  const previous = harness.state.records.value
  harness.unmount()
  harness.feed.publish('/tasks', [task({ version: 5 })])
  assert.equal(harness.state.records.value, previous)
  setLocale('zh-CN')
})

test('application keeps the explicitly focused task while switching tabs and accepts only valid replacement IDs', async () => {
  const filename = new URL('../src/App.vue', import.meta.url)
  const { descriptor, errors } = parse(fs.readFileSync(filename, 'utf8'))
  assert.deepEqual(errors, [])
  const first = 'task_' + 'a'.repeat(32), second = 'task_' + 'b'.repeat(32)
  const route = reactive({ path: '/tasks', query: { task_id: first }, meta: { label: '研发协作' } })
  const scope = effectScope()
  const state = scope.run(() => vm.runInNewContext(descriptor.scriptSetup.content.replace(/^import .*$/gm, '')
    + '\n;({focusedTaskId})', { ref, computed, readonly, watch, nextTick, locale, t, toggleLocale,
      useRoute: () => route, routes: [], provide() {}, onMounted() {}, onUnmounted() {}, document: { title: '' },
    }))
  assert.equal(state.focusedTaskId.value, first)
  route.path = '/settings'; route.query = {}; route.meta.label = '设置'
  await nextTick()
  assert.equal(state.focusedTaskId.value, first)
  route.path = '/reports'; route.query = { task_id: ['task_' + 'c'.repeat(32)] }
  await nextTick()
  assert.equal(state.focusedTaskId.value, first)
  route.query = { task_id: 'task_not_a_valid_identity' }
  await nextTick()
  assert.equal(state.focusedTaskId.value, first)
  route.path = '/tasks'; route.query = { task_id: second }
  await nextTick()
  assert.equal(state.focusedTaskId.value, second)
  route.path = '/'; route.query = {}
  await nextTick()
  assert.equal(state.focusedTaskId.value, second)
  scope.stop()
})
