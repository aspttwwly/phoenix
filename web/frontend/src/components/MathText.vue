<template>
  <span v-if="latex" class="mt-formula" :class="{ 'is-block': display }" v-html="renderedLatex"></span>
  <div v-else class="mt-prose" v-html="renderedProse"></div>
</template>

<script setup>
import { computed } from 'vue'
import katex from 'katex'
import 'katex/dist/katex.min.css'

const props = defineProps({
  latex: { type: String, default: '' },
  text: { type: String, default: '' },
  display: { type: Boolean, default: false },
})

function escapeHtml(raw) {
  return String(raw || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function renderTeX(tex, displayMode = false) {
  const clean = String(tex || '').trim()
  if (!clean) return ''
  try {
    return katex.renderToString(clean, {
      displayMode,
      throwOnError: false,
      strict: 'ignore',
      trust: false,
    })
  } catch {
    return `<code class="mt-fallback">${escapeHtml(clean)}</code>`
  }
}

const renderedLatex = computed(() => renderTeX(props.latex, props.display))

const renderedProse = computed(() => {
  const raw = String(props.text || '')
  if (!raw) return ''
  const tokens = []
  const stash = (html) => {
    const idx = tokens.length
    tokens.push(html)
    return `@@KATEX_TOKEN_${idx}@@`
  }

  let s = raw
  // Display $$...$$
  s = s.replace(/\$\$([\s\S]+?)\$\$/g, (_, expr) => stash(`<div class="mt-block">${renderTeX(expr, true)}</div>`))
  // Display \[...\]
  s = s.replace(/\\\[([\s\S]+?)\\\]/g, (_, expr) => stash(`<div class="mt-block">${renderTeX(expr, true)}</div>`))
  // Inline \(...\)
  s = s.replace(/\\\((.+?)\\\)/g, (_, expr) => stash(renderTeX(expr, false)))
  // Inline $...$ (skip pure currency numbers like $100)
  s = s.replace(/(?<!\\)\$([^$\r\n]{2,220}?)(?<!\\)\$/g, (full, expr) => {
    if (/^\d+(?:[.,]\d+)?(?:\s*[kKmMbB%])?$/.test(expr.trim())) return full
    return stash(renderTeX(expr, false))
  })

  let safe = escapeHtml(s).replace(/\n/g, '<br/>')
  safe = safe.replace(/@@KATEX_TOKEN_(\d+)@@/g, (_, idx) => tokens[Number(idx)] || '')
  return safe
})
</script>

<style scoped>
.mt-formula {
  display: inline-block;
  max-width: 100%;
  overflow-x: auto;
  vertical-align: middle;
}

.mt-formula.is-block {
  display: block;
  padding: 6px 8px;
  text-align: center;
}

.mt-prose {
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.mt-prose :deep(.mt-block) {
  margin: 8px 0;
  padding: 6px 8px;
  overflow-x: auto;
  text-align: center;
}

.mt-fallback {
  font-family: var(--mono);
  font-size: 12px;
}
</style>
