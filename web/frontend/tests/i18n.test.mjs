import test from 'node:test'
import assert from 'node:assert/strict'
import { computed, isReadonly } from 'vue'
import { t, locale, getLocale, setLocale, toggleLocale, initializeI18n, registerMessages, getMessages, LOCALE_STORAGE_KEY } from '../src/i18n.js'
import core from '../src/locales/core.js'
import workspace from '../src/locales/workspace.js'
import operations from '../src/locales/operations.js'
import collaboration from '../src/locales/collaboration.js'

registerMessages(workspace, collaboration, operations, core)

function target() {
  const handlers = new Map()
  return {
    addEventListener(type, listener) { if (!handlers.has(type)) handlers.set(type, new Set()); handlers.get(type).add(listener) },
    removeEventListener(type, listener) { handlers.get(type)?.delete(listener) },
    fire(type, event = {}) { for (const listener of handlers.get(type) || []) listener(event) },
    count() { return [...handlers.values()].reduce((sum, set) => sum + set.size, 0) },
  }
}

test('a shared reactive locale updates UI text without changing opaque records or action state', () => {
  initializeI18n(null, null)
  const record = Object.freeze({ title: 'EX01：修复开盘资金', model_reply: '通过', code: "result = '通过'", goal_revision_id: 'goal_unchanged' })
  const before = JSON.stringify(record)
  const label = computed(() => t('保存'))
  assert.equal(label.value, '保存')
  assert.equal(isReadonly(locale), true)
  toggleLocale()
  assert.equal(label.value, 'Save')
  assert.equal(t(record.title), record.title)
  assert.equal(JSON.stringify(record), before)
  toggleLocale()
  assert.equal(label.value, '保存')
})

test('only supported locale values can be persisted and interpolation is text only', () => {
  initializeI18n(null, null)
  registerMessages({ '完成 {count} 项': 'Completed {count} checks' })
  assert.equal(setLocale('en'), true)
  assert.equal(t('完成 {count} 项', { count: 41 }), 'Completed 41 checks')
  assert.equal(t('完成 {count} 项'), 'Completed {count} checks')
  assert.equal(t('unknown_status'), 'unknown_status')
  assert.equal(setLocale('fr'), false)
  assert.equal(getLocale(), 'en')
  assert.equal(t('完成 {count} 项', { count: '<script>original text</script>' }), 'Completed <script>original text</script> checks')
  setLocale('zh-CN')
})

test('the preference survives reloads and host cookies synchronize independent workspace ports', () => {
  const window = target(), document = { ...target(), documentElement: {}, cookie: 'phoenix_ui_locale=en', visibilityState: 'visible' }
  const stored = new Map([[LOCALE_STORAGE_KEY, 'zh-CN']])
  window.localStorage = { getItem: key => stored.get(key), setItem: (key, value) => stored.set(key, value) }
  window.location = { protocol: 'http:' }
  const dispose = initializeI18n(window, document)
  assert.equal(getLocale(), 'en')
  assert.equal(document.documentElement.lang, 'en')
  setLocale('zh-CN')
  assert.equal(stored.get(LOCALE_STORAGE_KEY), 'zh-CN')
  assert.match(document.cookie, /phoenix_ui_locale=zh-CN; Path=\//)
  document.cookie = 'phoenix_ui_locale=en'
  window.fire('focus')
  assert.equal(getLocale(), 'en')
  window.fire('storage', { key: LOCALE_STORAGE_KEY, newValue: 'zh-CN' })
  assert.equal(getLocale(), 'zh-CN')
  dispose()
  assert.equal(window.count() + document.count(), 0)
  initializeI18n(null, null)
})

test('blocked or malformed optional preference storage never blocks language switching', () => {
  const window = target(), document = { ...target(), documentElement: {}, visibilityState: 'visible' }
  Object.defineProperty(window, 'localStorage', { get() { throw Error('Storage blocked') } })
  Object.defineProperty(document, 'cookie', { get() { return 'phoenix_ui_locale=%broken' }, set() { throw Error('Cookies blocked') } })
  const dispose = initializeI18n(window, document)
  assert.equal(getLocale(), 'zh-CN')
  assert.doesNotThrow(() => setLocale('en'))
  assert.equal(document.documentElement.lang, 'en')
  dispose()
  initializeI18n(null, null)
})

test('initializing the app again removes previous preference listeners', () => {
  const first = target(), second = target()
  const oldDispose = initializeI18n(first, { ...target(), documentElement: {} })
  const dispose = initializeI18n(second, { ...target(), documentElement: {} })
  assert.equal(first.count(), 0)
  oldDispose()
  assert.equal(second.count(), 2)
  dispose()
  initializeI18n(null, null)
})

test('all catalog entries are actual English UI translations', () => {
  for (const [source, translated] of Object.entries(getMessages())) {
    assert.equal(typeof translated, 'string', source)
    assert.ok(translated.trim(), source)
    assert.doesNotMatch(translated, /[\u3400-\u9fff]/u, `Untranslated English entry: ${source}`)
  }
})
