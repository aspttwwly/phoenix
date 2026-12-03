import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import vm from 'node:vm'
import { ref, computed } from 'vue'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import { t, getLocale } from '../src/i18n.js'

// Exercise the shipped SFC handlers with a transport fixture; no HTTP or models run.
function viewHandlers(name, dependencies, exposed) {
  const filename = new URL(`../src/views/${name}.vue`, import.meta.url)
  const { descriptor, errors } = parse(fs.readFileSync(filename, 'utf8'), { filename: filename.pathname })
  assert.deepEqual(errors, [])
  const script = compileScript(descriptor, { id: name })
  const template = compileTemplate({ source: descriptor.template.content, filename: filename.pathname, id: name,
    compilerOptions: { bindingMetadata: script.bindings } })
  assert.deepEqual(template.errors, [])
  const source = descriptor.scriptSetup.content.replace(/^import .*$/gm, '')
  return vm.runInNewContext(`${source}\n;({${exposed.join(',')}})`, {
    ref, computed, t, getLocale, onMounted() {}, onUnmounted() {}, watch() {}, ...dependencies,
  })
}

function deferred() {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

test('metrics preserve independent successes and never render failed reads as zero', async () => {
  const model = { alias: 'fixture', call_count: 2, success_rate: 0, total_tokens: null, total_cost_usd: 0 }
  const api = {
    getSummary: () => { throw Error('synchronous offline fixture') },
    getModelMetrics: async () => ({ data: [model] }),
    getModeMetrics: async () => { throw Error('offline fixture') },
  }
  const state = viewHandlers('MetricsView', { api }, ['refresh', 'summary', 'models', 'modes', 'errors', 'cards', 'loading'])
  await state.refresh()
  assert.equal(state.summary.value, null)
  assert.equal(state.models.value[0].alias, 'fixture')
  assert.equal(state.modes.value, null)
  assert.equal(state.errors.value.length, 2)
  assert.ok(state.cards.value.every(card => card.value === '—'))
  assert.equal(state.loading.value, false)
})

test('metrics distinguish real zero, unknown numeric fields and zero-call rates', async () => {
  const api = {
    getSummary: async () => ({ data: { runs: { total_runs: 0, success_rate: 0, total_cost_usd: 0, total_tokens: 0, avg_elapsed_seconds: 0 } } }),
    getModelMetrics: async () => ({ data: [] }), getModeMetrics: async () => ({ data: [] }),
  }
  const state = viewHandlers('MetricsView', { api }, ['refresh', 'cards', 'formatCount', 'formatNumber', 'formatRate', 'rateClass'])
  await state.refresh()
  assert.equal(state.cards.value.map(card => card.value).join('|'), '0|—（无调用）|$0.0000|0|0.0s')
  for (const value of [null, undefined, NaN, Infinity, '0']) {
    assert.equal(state.formatCount(value), '—')
    assert.equal(state.formatNumber(value, 1), '—')
  }
  assert.equal(state.formatRate(0, 2), '0%')
  assert.equal(state.formatRate(null, 2), '—')
  assert.equal(state.rateClass(null, 2), 'text-faint')
})

test('metrics reject malformed source shapes without losing other sections', async () => {
  const api = {
    getSummary: async () => ({ data: { runs: null } }),
    getModelMetrics: async () => ({ data: [null] }), getModeMetrics: async () => ({ data: [] }),
  }
  const state = viewHandlers('MetricsView', { api }, ['refresh', 'summary', 'models', 'modes', 'errors'])
  await state.refresh()
  assert.equal(state.summary.value, null)
  assert.equal(state.models.value, null)
  assert.equal(state.modes.value.length, 0)
  assert.equal(state.errors.value.length, 2)
})

test('discussion handler rejects empty and repeated keyboard sends while a call is pending', async () => {
  const pending = deferred()
  let calls = 0
  const chat = { task: '   ', loading: false, selectedModels: [], attachments: [], results: [], run: async () => {
    calls += 1; chat.loading = true
    try { return await pending.promise } finally { chat.loading = false }
  } }
  const state = viewHandlers('ChatView', { useChatStore: () => chat, useConfigStore: () => ({ models: {} }), gearPath: () => '' }, ['ignite'])
  await state.ignite()
  assert.equal(calls, 0)
  chat.task = 'Explicit discussion'
  const first = state.ignite()
  await state.ignite()
  assert.equal(calls, 1)
  pending.resolve({})
  await first
  assert.equal(chat.loading, false)
})

test('discussion errors stay handled by the existing store without an automatic retry', async () => {
  let calls = 0
  const chat = { task: 'Explicit discussion', loading: false, selectedModels: [], attachments: [], results: [], run: async () => {
    calls += 1; throw Error('fixture failure already shown by store')
  } }
  const state = viewHandlers('ChatView', { useChatStore: () => chat, useConfigStore: () => ({ models: {} }), gearPath: () => '' }, ['ignite'])
  await state.ignite()
  assert.equal(calls, 1)
})

const researchFields = ['selectProject', 'selected', 'detail', 'detailLoading', 'canRecord', 'newEvidence', 'addEvidence', 'error', 'saving']

test('out-of-order project reads cannot replace the latest selection or enable stale writes', async () => {
  const a = deferred(), b = deferred()
  const writes = []
  const api = { getProject: id => id === 'a' ? a.promise : b.promise, addEvidence: (...args) => writes.push(args) }
  const state = viewHandlers('ResearchView', { api }, researchFields)
  const readA = state.selectProject({ project_id: 'a' })
  const readB = state.selectProject({ project_id: 'b' })
  state.newEvidence.value = 'must not save while reading'
  await state.addEvidence()
  assert.equal(writes.length, 0)
  assert.equal(state.detail.value, null)
  b.resolve({ data: { project_id: 'b', name: 'B' } })
  await readB
  a.resolve({ data: { project_id: 'a', name: 'A' } })
  await readA
  assert.equal(state.selected.value.project_id, 'b')
  assert.equal(state.detail.value.project_id, 'b')
  assert.equal(state.canRecord.value, true)
})

test('failed latest read and mismatched IDs leave no previous project or enabled form', async () => {
  const a = deferred(), b = deferred()
  const api = { getProject: id => id === 'a' ? a.promise : b.promise }
  const state = viewHandlers('ResearchView', { api }, researchFields)
  const readA = state.selectProject({ project_id: 'a' })
  const readB = state.selectProject({ project_id: 'b' })
  b.reject(Error('offline fixture'))
  await readB
  a.resolve({ data: { project_id: 'a' } })
  await readA
  assert.equal(state.detail.value, null)
  assert.equal(state.canRecord.value, false)
  assert.match(state.error.value, /读取失败/)
  api.getProject = async () => ({ data: { project_id: 'wrong-project' } })
  await state.selectProject({ project_id: 'b' })
  assert.equal(state.detail.value, null)
  assert.equal(state.canRecord.value, false)
})

test('research submit captures the displayed project and blocks another write or selection until saved', async () => {
  const pending = deferred()
  const writes = []
  const api = {
    getProject: async id => ({ data: { project_id: id, name: id.toUpperCase() } }),
    addEvidence: (id, payload) => { writes.push([id, payload.finding]); return pending.promise },
  }
  const state = viewHandlers('ResearchView', { api }, researchFields)
  await state.selectProject({ project_id: 'a' })
  state.newEvidence.value = ' A observation '
  const save = state.addEvidence()
  await state.selectProject({ project_id: 'b' })
  await state.addEvidence()
  assert.equal(state.selected.value.project_id, 'a')
  assert.deepEqual(writes, [['a', 'A observation']])
  pending.resolve({})
  await save
  assert.equal(state.detail.value.project_id, 'a')
  assert.equal(state.newEvidence.value, '')
  assert.equal(state.saving.value, '')
})

test('uncertain research save does not retry or silently clear the original draft', async () => {
  let writes = 0
  const api = {
    getProject: async id => ({ data: { project_id: id } }),
    addEvidence: async () => { writes += 1; throw Error('transport fixture') },
  }
  const state = viewHandlers('ResearchView', { api }, researchFields)
  await state.selectProject({ project_id: 'a' })
  state.newEvidence.value = 'keep this observation'
  await state.addEvidence()
  assert.equal(writes, 1)
  assert.equal(state.newEvidence.value, 'keep this observation')
  assert.match(state.error.value, /未确认/)
})
