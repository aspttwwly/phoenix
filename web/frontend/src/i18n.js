import { readonly, ref } from 'vue'

export const LOCALE_STORAGE_KEY = 'phoenix_ui_locale'
const COOKIE_KEY = 'phoenix_ui_locale'
export const SUPPORTED_LOCALES = Object.freeze(['zh-CN', 'en'])
const selected = ref('zh-CN')
export const locale = readonly(selected)
const messages = Object.create(null)
let browserWindow = null
let browserDocument = null
let stopListening = null

export const getLocale = () => selected.value
const validLocale = value => SUPPORTED_LOCALES.includes(value)

export function registerMessages(...catalogs) {
  for (const catalog of catalogs) {
    for (const [source, translation] of Object.entries(catalog)) {
      if (typeof translation !== 'string' || !translation.trim()) throw new TypeError(`Invalid UI translation: ${source}`)
      messages[source] = translation
    }
  }
}

export function getMessages() { return { ...messages } }

// Explicit UI strings only. Never run translations over user records, model
// replies, code, audit evidence, form values or an entire rendered DOM tree.
export function t(source, parameters = {}) {
  if (typeof source !== 'string') return source ?? ''
  const text = selected.value === 'en' && Object.hasOwn(messages, source) ? messages[source] : source
  return text.replace(/\{([A-Za-z0-9_]+)\}/g, (token, key) => Object.hasOwn(parameters, key) ? String(parameters[key]) : token)
}

function readPreference() {
  // A host preference also survives moving between Phoenix's local workspace
  // ports. Storage remains a fallback when cookies are unavailable.
  try {
    const item = browserDocument?.cookie?.split(';').map(value => value.trim()).find(value => value.startsWith(`${COOKIE_KEY}=`))
    const value = item && decodeURIComponent(item.slice(COOKIE_KEY.length + 1))
    if (validLocale(value)) return value
  } catch { /* A preference must not block the workspace. */ }
  try {
    const value = browserWindow?.localStorage?.getItem(LOCALE_STORAGE_KEY)
    if (validLocale(value)) return value
  } catch { /* Private storage may be blocked. */ }
  return null
}

function applyLocale(value) {
  selected.value = value
  if (browserDocument?.documentElement) browserDocument.documentElement.lang = value
}

export function setLocale(value) {
  if (!validLocale(value)) return false
  applyLocale(value)
  try { browserWindow?.localStorage?.setItem(LOCALE_STORAGE_KEY, value) } catch { /* Optional persistence. */ }
  try {
    if (browserDocument) browserDocument.cookie = `${COOKIE_KEY}=${encodeURIComponent(value)}; Path=/; Max-Age=31536000; SameSite=Lax${browserWindow?.location?.protocol === 'https:' ? '; Secure' : ''}`
  } catch { /* Optional persistence. */ }
  return true
}

export function toggleLocale() { setLocale(selected.value === 'en' ? 'zh-CN' : 'en') }

export function initializeI18n(windowObject = globalThis.window, documentObject = globalThis.document) {
  stopListening?.()
  browserWindow = windowObject ?? null
  browserDocument = documentObject ?? null
  const targetWindow = browserWindow
  const targetDocument = browserDocument
  applyLocale(readPreference() ?? 'zh-CN')
  const syncPreference = () => { const value = readPreference(); if (value) applyLocale(value) }
  const syncStorage = event => { if (event.key === LOCALE_STORAGE_KEY && validLocale(event.newValue)) applyLocale(event.newValue) }
  const syncVisible = () => { if (browserDocument?.visibilityState !== 'hidden') syncPreference() }
  browserWindow?.addEventListener?.('storage', syncStorage)
  browserWindow?.addEventListener?.('focus', syncPreference)
  browserDocument?.addEventListener?.('visibilitychange', syncVisible)
  let listening = true
  const dispose = () => {
    if (!listening) return
    listening = false
    targetWindow?.removeEventListener?.('storage', syncStorage)
    targetWindow?.removeEventListener?.('focus', syncPreference)
    targetDocument?.removeEventListener?.('visibilitychange', syncVisible)
  }
  stopListening = dispose
  return dispose
}
