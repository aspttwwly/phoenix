<template>
  <Teleport to="body">
    <div
      class="di-backdrop"
      :class="`di-theme--${theme}`"
      role="dialog"
      aria-modal="true"
      aria-labelledby="di-dialog-title"
      @click.self="emit('close')"
      @keydown.esc="emit('close')"
    >
    <section class="di-dialog">
      <header class="di-head">
        <div class="di-head-left">
          <span class="di-tag">DEEPINFER // CACHE</span>
          <h3 id="di-dialog-title" class="di-title">DeepSeek 工程内核与前缀缓存遥测台</h3>
          <span
            class="di-status-pill"
            :class="activeProbeRoute?.available ? 'is-ok' : 'is-warn'"
          >
            <i class="di-dot" aria-hidden="true"></i>
            {{ activeProbeRoute?.available ? `${activeProbeRoute.requested_model} · ${activeProbeRoute.runner === 'api_chat' ? 'Direct API' : 'Harness CLI'} 就绪` : 'DeepSeek 路线未启用' }}
          </span>
        </div>
        <div class="di-head-right">
          <div class="di-seg-group" role="group" aria-label="遥测台明暗主题切换">
            <button
              type="button"
              class="di-seg-btn"
              :class="{ 'is-active': theme === 'obsidian' }"
              @click="setTheme('obsidian')"
            >
              🌙 深空航电
            </button>
            <button
              type="button"
              class="di-seg-btn"
              :class="{ 'is-active': theme === 'linear' }"
              @click="setTheme('linear')"
            >
              ☀ 高定冷白
            </button>
          </div>
          <button type="button" class="di-btn-xs" :disabled="loading" @click="loadTelemetry">
            {{ loading ? '刷新中…' : '↻ 刷新' }}
          </button>
          <button type="button" class="di-close" aria-label="关闭 DeepInfer 面板" @click="emit('close')">×</button>
        </div>
      </header>

      <div class="di-body">
        <p v-if="localError" class="di-alert di-alert--err" role="alert">{{ localError }}</p>
        <p v-if="localNotice" class="di-alert di-alert--ok" role="status">{{ localNotice }}</p>

        <!-- 4 Hero Telemetry KPIs -->
        <section class="di-kpi-grid">
          <article class="di-kpi">
            <span class="di-kpi-l">前缀缓存命中率</span>
            <strong class="di-kpi-v" :class="(summary.overall_cache_hit_rate || 0) >= 0.5 ? 'is-go' : ''">
              {{ fmtPct(summary.overall_cache_hit_rate) }}
            </strong>
            <span class="di-kpi-s">
              {{ fmtInt(summary.total_cached_tokens) }} / {{ fmtInt(summary.total_prompt_tokens) }} tok
            </span>
          </article>
          <article class="di-kpi">
            <span class="di-kpi-l">首字时延 TTFT</span>
            <strong class="di-kpi-v">
              {{ summary.p50_ttft_ms != null ? `${summary.p50_ttft_ms} ms` : '—' }}
            </strong>
            <span class="di-kpi-s">
              均值 {{ summary.avg_ttft_ms != null ? `${summary.avg_ttft_ms} ms` : '待实测' }} · {{ summary.total_calls || 0 }} 次调用
            </span>
          </article>
          <article class="di-kpi">
            <span class="di-kpi-l">缓存实省费用</span>
            <strong class="di-kpi-v is-go">${{ fmtUsd(summary.total_savings_usd) }}</strong>
            <span class="di-kpi-s">累计折后花费 ${{ fmtUsd(summary.total_cost_usd) }}</span>
          </article>
          <article class="di-kpi">
            <span class="di-kpi-l">冻结前缀占比</span>
            <strong class="di-kpi-v is-accent">
              {{ fmtPct(questPreview?.prefix_ratio ?? summary.avg_prefix_share) }}
            </strong>
            <span class="di-kpi-s">
              {{ questPreview ? `前缀哈希 ${questPreview.prefix_hash}` : `确定性复现 ${summary.deterministic_calls || 0} 次` }}
            </span>
          </article>
        </section>

        <!-- Current Quest Prefix Split Visualizer -->
        <section v-if="questPreview" class="di-card">
          <div class="di-row-between">
            <strong class="di-card-title">当前课题「前缀分家」切分预览（System 冻结前缀 vs User 动态后缀）</strong>
            <code class="di-hash">SHA {{ questPreview.prefix_hash }}</code>
          </div>
          <div class="di-split-bar" role="img" aria-label="前缀与后缀占比条">
            <div class="di-split-prefix" :style="{ width: `${Math.max(8, Math.round((questPreview.prefix_ratio || 0) * 100))}%` }">
              冻结 System 前缀 {{ fmtInt(questPreview.prefix_chars) }} 字符 ({{ fmtPct(questPreview.prefix_ratio) }})
            </div>
            <div class="di-split-suffix">
              动态后缀 {{ fmtInt(questPreview.suffix_chars) }} 字符
            </div>
          </div>
          <p v-if="questPreview.suffix_breakdown" class="di-hint">
            动态后缀构成：已有候选实测 <b>{{ fmtInt(questPreview.suffix_breakdown.candidates_chars) }}</b> 字符（{{ questPreview.suffix_breakdown.candidate_count }} 条）·
            历史避坑/发现记忆 <b>{{ fmtInt(questPreview.suffix_breakdown.memories_chars) }}</b> 字符（{{ questPreview.suffix_breakdown.memory_count }} 条）·
            实时工厂护栏 <b>{{ fmtInt(questPreview.suffix_breakdown.guardrails_chars) }}</b> 字符（刻意保留在尾段，防止每轮新增候选击穿顶部 System KV 缓存）。
          </p>
          <p v-else class="di-hint">
            课题目标、硬约束、Walk-Forward 三窗协议、10/20/60/90 指标表与 JSON 输出格式已锁定在 <code>messages[0]</code>（跨轮次字节级不变）；
            <code>round_index</code>、实时候选池与避坑记忆全部后移至 <code>user</code> 尾段，避免每轮打碎服务端 KV 缓存。
          </p>
        </section>

        <!-- 5 Active DeepInfer Engineering Pillars + WFO Engine Diagnostics -->
        <section class="di-card">
          <div class="di-row-between">
            <strong class="di-card-title">已融入 Phoenix 的 5 项 DeepSeek / DeepInfer 工程能力</strong>
            <span class="di-mini-meta">
              内核 <b>{{ String(wfoEngine.kernel_backend || '').startsWith('numba') ? `Numba ${wfoEngine.numba_version || ''} (float64)` : 'Python/NumPy' }}</b>
              <template v-if="wfoEngine.numba_calls"> · JIT 调用 <b>{{ fmtInt(wfoEngine.numba_calls) }}</b> 次</template>
              · 向量复用 <b>{{ fmtInt(wfoEngine.comp_vector_reuses) }}</b> 次 · 特征缓存 <b>{{ fmtInt(wfoEngine.feat_cache_hits) }}</b> 次 · 预热 <b>{{ fmtInt(wfoEngine.prewarm?.runs) }}</b> 次
            </span>
          </div>
          <div class="di-pillars">
            <div v-for="p in pillars" :key="p.id" class="di-pillar">
              <span class="di-p-led is-on">●</span>
              <span class="di-p-name">{{ p.name }}</span>
              <span class="di-p-tag">已激活</span>
            </div>
          </div>
        </section>

        <!-- Determinism / Reproducibility Toggle + Live Prefix-Cache Probe -->
        <section class="di-card di-probe-card">
          <div class="di-row-between">
            <div>
              <strong class="di-card-title">确定性复现开关 &amp; 一键实测前缀缓存（支持直连 API / Harness 路线切换）</strong>
              <p class="di-hint">
                点击下方按钮将向所选 <code>{{ activeProbeRoute?.requested_model || 'deepseek-flash' }}</code> 路线发送 2 轮极短只读探针（复用约 2,000 token 固定 WFO 规则前缀 + <code>temperature=0</code> + 固定 <code>seed</code>）。
                <span v-if="activeProbeRoute?.runner === 'dsh_headless'">
                  当前为 Harness CLI（Token Plan）通道，可切到 <code>Direct API</code> 对比官方接口原生的 <code>prompt_cache_hit_tokens</code> 与 <code>system_fingerprint</code>。
                </span>
                <span v-else>
                  当前为直连流式 API（<code>api_chat</code>）通道，完整透传 <code>system/user</code> 拆分、SSE 首字时延 TTFT、缓存命中与服务端指纹。
                </span>
              </p>
            </div>
            <div class="di-ctrl-group">
              <label v-if="availableRoutes.length" class="di-route-box">
                <span>通道</span>
                <select v-model="selectedRouteId" class="di-route-select" :disabled="probing">
                  <option
                    v-for="r in availableRoutes"
                    :key="r.route_id"
                    :value="r.route_id"
                    :disabled="!r.available"
                  >
                    {{ r.runner === 'api_chat' ? 'Direct API · ' : 'Harness CLI · ' }}{{ r.route_id }}{{ r.available ? '' : ' (未启用)' }}
                  </option>
                </select>
              </label>
              <label class="di-det-toggle">
                <input
                  type="checkbox"
                  :checked="deterministic"
                  @change="emit('update:deterministic', $event.target.checked)"
                />
                <span>🔒 实验室默认复现模式 (temp=0)</span>
              </label>
              <label class="di-seed-box">
                <span>seed</span>
                <input
                  type="number"
                  min="0"
                  max="2147483647"
                  class="di-seed-input"
                  :value="seed"
                  @input="emit('update:seed', Number($event.target.value) || 42)"
                />
              </label>
              <button
                type="button"
                class="di-probe-btn"
                :disabled="probing || !activeProbeRoute?.available"
                @click="runLiveProbe"
              >
                {{ probing ? '2 轮探针实测中…' : '🧪 实测前缀缓存 & TTFT' }}
              </button>
            </div>
          </div>

          <div v-if="probeResult" class="di-probe-res">
            <div class="di-probe-verdict" :class="probeResult.cache_confirmed ? 'is-go' : 'is-warn'">
              <strong>{{ probeResult.cache_confirmed ? '✅ 实测确认：服务端真实支持前缀缓存' : 'ℹ 连通正常：该通道未回报缓存命中字段' }}</strong>
              <span>{{ probeResult.summary }}</span>
            </div>
            <div class="di-round-grid">
              <article v-for="r in probeResult.rounds" :key="r.turn" class="di-round-box">
                <div class="di-rb-top">
                  <strong>{{ r.turn === 'round_1_cold' ? 'Round 1 · 冷写前缀' : 'Round 2 · 热读复测' }}</strong>
                  <code v-if="r.system_fingerprint">{{ r.system_fingerprint }}</code>
                </div>
                <div class="di-rb-nums">
                  <span>Prompt <b>{{ r.prompt_tokens }}</b></span>
                  <span>Cached <b :class="r.cached_tokens > 0 ? 'is-go' : ''">{{ r.cached_tokens }}</b> ({{ fmtPct(r.cache_hit_rate) }})</span>
                  <span>TTFT <b>{{ r.ttft_ms != null ? `${r.ttft_ms}ms` : '—' }}</b></span>
                  <span v-if="r.elapsed_ms != null">总耗时 <b>{{ r.elapsed_ms }}ms</b></span>
                  <span>省费 <b class="is-go">${{ fmtUsd(r.savings_usd) }}</b></span>
                </div>
                <p class="di-rb-reply">{{ r.reply_excerpt }}</p>
              </article>
            </div>
          </div>
        </section>

        <!-- Recent Telemetry Ledger -->
        <section class="di-card">
          <div class="di-row-between">
            <strong class="di-card-title">最近模型调用遥测台账（自动落库 · 本地时间 · 最近 {{ recentCalls.length }} 条）</strong>
            <span class="di-mini-meta">支持 DeepSeek / OpenAI / Anthropic 缓存字段自动归一化</span>
          </div>
          <div v-if="recentCalls.length" class="di-table-wrap">
            <table class="di-table">
              <thead>
                <tr>
                  <th>本地时间</th>
                  <th>通道 / 模型</th>
                  <th>前缀哈希</th>
                  <th>Prompt / Cached</th>
                  <th>命中率</th>
                  <th>TTFT / 耗时</th>
                  <th>折后花费 / 省费</th>
                  <th>复现 / 指纹</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="c in recentCalls" :key="c.call_id">
                  <td class="di-mono">{{ fmtTime(c.created_at) }}</td>
                  <td>
                    <span class="di-route-chip" :class="String(c.route_id || '').startsWith('api-') ? 'is-api' : 'is-dsh'">
                      {{ String(c.route_id || '').startsWith('api-') ? 'API' : 'DSH' }}
                    </span>
                    {{ c.actual_model || c.requested_model || c.route_id }}
                  </td>
                  <td class="di-mono">{{ c.prefix_hash || '—' }}</td>
                  <td class="di-mono">{{ c.prompt_tokens }} / {{ c.cached_tokens }}</td>
                  <td class="di-mono" :class="c.cache_hit_rate >= 0.4 ? 'is-go' : ''">{{ fmtPct(c.cache_hit_rate) }}</td>
                  <td class="di-mono">{{ c.ttft_ms != null ? `${c.ttft_ms}ms` : '—' }}<small v-if="c.elapsed_ms != null" class="di-sub"> / {{ c.elapsed_ms }}ms</small></td>
                  <td class="di-mono">${{ fmtUsd(c.cost_usd) }} <small v-if="c.savings_usd > 0" class="is-go">(-${{ fmtUsd(c.savings_usd) }})</small></td>
                  <td class="di-mono">{{ c.deterministic ? `🔒 s=${c.seed}` : '常规' }} {{ c.system_fingerprint ? `· ${c.system_fingerprint.slice(0, 10)}` : '' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="di-empty">
            暂无调用遥测记录。运行一次「单轮引导发散」「多轮自动实验」或点击上方「🧪 实测前缀缓存 &amp; TTFT」即可实时看到缓存命中率与省费统计。
          </p>
        </section>
      </div>
    </section>
  </div>
  </Teleport>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import studioApi from '../studioApi.js'
import { taskErrorText } from '../taskBoardState.js'

const props = defineProps({
  quest: { type: Object, default: null },
  deterministic: { type: Boolean, default: false },
  seed: { type: Number, default: 42 },
})

const emit = defineEmits(['close', 'update:deterministic', 'update:seed', 'telemetry-updated'])

const THEME_KEY = 'phoenix_deepinfer_theme'
const theme = ref('obsidian')
try {
  const saved = globalThis.localStorage?.getItem(THEME_KEY)
  const globalMode = globalThis.document?.documentElement?.getAttribute('data-theme')
  if (saved === 'obsidian' || saved === 'linear') theme.value = saved
  else if (globalMode === 'dark' || globalMode === 'light') theme.value = globalMode === 'dark' ? 'obsidian' : 'linear'
} catch { /* ignore */ }
const setTheme = (mode) => {
  if (mode !== 'obsidian' && mode !== 'linear') return
  theme.value = mode
  try { globalThis.localStorage?.setItem(THEME_KEY, mode) } catch { /* ignore */ }
}
const onGlobalThemeChange = (evt) => {
  setTheme(evt?.detail?.theme === 'dark' ? 'obsidian' : 'linear')
}
onMounted(() => { globalThis.window?.addEventListener('phoenix-theme-change', onGlobalThemeChange) })
onUnmounted(() => { globalThis.window?.removeEventListener('phoenix-theme-change', onGlobalThemeChange) })

const loading = ref(false)
const probing = ref(false)
const localError = ref('')
const localNotice = ref('')
const telemetry = ref(null)
const probeResult = ref(null)
const selectedRouteId = ref('')

const summary = computed(() => telemetry.value?.summary || {})
const questPreview = computed(() => telemetry.value?.quest_prefix_preview || null)
const pillars = computed(() => telemetry.value?.pillars || [])
const wfoEngine = computed(() => telemetry.value?.wfo_engine || {})
const recentCalls = computed(() => telemetry.value?.recent_calls || [])
const availableRoutes = computed(() => {
  const list = telemetry.value?.deepseek_routes
  if (Array.isArray(list) && list.length) return list
  return telemetry.value?.deepseek_route ? [telemetry.value.deepseek_route] : []
})
const activeProbeRoute = computed(() => {
  const list = availableRoutes.value
  return list.find((r) => r.route_id === selectedRouteId.value) || telemetry.value?.deepseek_route || list[0] || null
})

const fmtPct = (v) => (typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : '0.0%')
const fmtInt = (v) => (typeof v === 'number' && Number.isFinite(v) ? v.toLocaleString('en-US') : '0')
const fmtUsd = (v) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(5) : '0.00000')
const fmtTime = (iso) => {
  if (!iso) return '—'
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return String(iso).slice(5, 19).replace('T', ' ')
  const pad = (n) => String(n).padStart(2, '0')
  return `${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}:${pad(dt.getSeconds())}`
}

const loadTelemetry = async () => {
  loading.value = true
  localError.value = ''
  try {
    const res = await studioApi.deepseekTelemetry(props.quest?.quest_id || '')
    telemetry.value = res
    const routes = Array.isArray(res?.deepseek_routes) ? res.deepseek_routes : []
    if (!selectedRouteId.value || !routes.some((r) => r.route_id === selectedRouteId.value)) {
      const preferred = routes.find((r) => r.available) || res?.deepseek_route || routes[0]
      if (preferred?.route_id) selectedRouteId.value = preferred.route_id
    }
    emit('telemetry-updated', res)
  } catch (err) {
    localError.value = taskErrorText(err)
  } finally {
    loading.value = false
  }
}

const runLiveProbe = async () => {
  probing.value = true
  localError.value = ''
  localNotice.value = ''
  try {
    const routeId = selectedRouteId.value || telemetry.value?.deepseek_route?.route_id || 'dsh-deepseek-flash'
    const res = await studioApi.probeDeepseekCache({
      route_id: routeId,
      deterministic: true,
      seed: Number(props.seed) || 42,
      quest_id: props.quest?.quest_id || null,
    })
    probeResult.value = res
    localNotice.value = res.summary || '已完成 2 轮前缀缓存探针实测。'
    await loadTelemetry()
  } catch (err) {
    localError.value = taskErrorText(err)
  } finally {
    probing.value = false
  }
}

onMounted(loadTelemetry)
watch(() => props.quest?.quest_id, loadTelemetry)
</script>

<style scoped>
.di-backdrop {
  position: fixed; inset: 0; z-index: 95;
  background: rgba(2, 6, 23, 0.62); backdrop-filter: blur(4px);
  display: flex; align-items: center; justify-content: center; padding: 18px;
}
.di-dialog {
  width: min(1040px, 96vw); max-height: 90vh; overflow: hidden;
  display: flex; flex-direction: column;
  background: #0c1220; color: #f1f5f9;
  border: 1px solid #263a5c; border-radius: 14px;
  box-shadow: 0 22px 60px rgba(2, 6, 23, 0.55);
}
.di-head {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  padding: 12px 16px; border-bottom: 1px solid #1e2d47; background: #080d17;
}
.di-head-left { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; flex: 1; }
.di-head-right { display: flex; align-items: center; gap: 8px; flex-wrap: nowrap; flex-shrink: 0; }
.di-tag {
  font: 700 10.5px var(--mono); letter-spacing: 0.07em; white-space: nowrap;
  padding: 2px 7px; border-radius: 5px; background: rgba(56, 189, 248, 0.14); color: #38bdf8;
}
.di-title { margin: 0; font-size: 14.5px; font-weight: 700; color: #f8fafc; white-space: nowrap; }
.di-status-pill {
  display: inline-flex; align-items: center; gap: 6px; white-space: nowrap;
  font: 600 11px var(--mono); padding: 2px 8px; border-radius: 999px; border: 1px solid;
}
.di-status-pill.is-ok { background: rgba(16, 185, 129, 0.14); border-color: rgba(16, 185, 129, 0.45); color: #34d399; }
.di-status-pill.is-warn { background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.45); color: #fbbf24; }
.di-dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
.di-btn-xs {
  border: 1px solid #2d4266; background: #121b2e; color: #e2e8f0; white-space: nowrap;
  padding: 5px 9px; border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer;
}
.di-btn-xs:hover { background: #18253f; }
.di-close {
  border: 1px solid #2d4266; background: #121b2e; color: #cbd5e1;
  width: 28px; height: 28px; border-radius: 6px; font-size: 18px; line-height: 1; cursor: pointer;
}
.di-body { padding: 14px 16px 18px; overflow-y: auto; display: flex; flex-direction: column; gap: 12px; }
.di-alert { margin: 0; padding: 8px 12px; border-radius: 8px; font-size: 12.5px; }
.di-alert--err { background: rgba(239, 68, 68, 0.15); border: 1px solid rgba(239, 68, 68, 0.45); color: #fca5a5; }
.di-alert--ok { background: rgba(16, 185, 129, 0.14); border: 1px solid rgba(16, 185, 129, 0.4); color: #6ee7b7; }

.di-kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.di-kpi {
  background: #121b2e; border: 1px solid #1e2d47; border-radius: 10px;
  padding: 11px 12px; display: flex; flex-direction: column; gap: 3px;
}
.di-kpi-l { font-size: 11px; color: #94a3b8; font-weight: 600; }
.di-kpi-v { font: 700 20px/1.2 var(--mono); color: #f8fafc; font-variant-numeric: tabular-nums; }
.di-kpi-v.is-go { color: #34d399; }
.di-kpi-v.is-accent { color: #38bdf8; }
.di-kpi-s { font: 500 11px var(--mono); color: #64748b; }

.di-card {
  background: #101829; border: 1px solid #1e2d47; border-radius: 10px;
  padding: 12px 13px; display: flex; flex-direction: column; gap: 9px;
}
.di-row-between { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.di-card-title { font-size: 13px; color: #f1f5f9; }
.di-hash { font: 600 11px var(--mono); color: #38bdf8; background: rgba(56, 189, 248, 0.12); padding: 2px 7px; border-radius: 5px; }
.di-mini-meta { font: 500 11.5px var(--mono); color: #94a3b8; }
.di-mini-meta b { color: #e2e8f0; }

.di-split-bar {
  display: flex; height: 26px; border-radius: 7px; overflow: hidden;
  border: 1px solid #263a5c; font: 600 11px var(--mono);
}
.di-split-prefix {
  background: linear-gradient(90deg, rgba(56, 189, 248, 0.28), rgba(16, 185, 129, 0.26));
  color: #e0f2fe; display: flex; align-items: center; padding: 0 10px; white-space: nowrap; overflow: hidden;
}
.di-split-suffix {
  flex: 1; background: rgba(245, 158, 11, 0.14); color: #fde68a;
  display: flex; align-items: center; justify-content: flex-end; padding: 0 10px; white-space: nowrap;
}
.di-hint { margin: 0; font-size: 12px; color: #94a3b8; line-height: 1.5; }
.di-hint code { color: #38bdf8; background: rgba(56, 189, 248, 0.10); padding: 1px 5px; border-radius: 4px; }

.di-pillars { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 7px; }
.di-pillar {
  display: flex; align-items: center; gap: 7px; padding: 7px 9px;
  background: #0c1220; border: 1px solid #1e2d47; border-radius: 7px; font-size: 12px;
}
.di-p-led.is-on { color: #10b981; font-size: 10px; }
.di-p-name { flex: 1; color: #e2e8f0; }
.di-p-tag { font: 700 10px var(--mono); color: #34d399; background: rgba(16, 185, 129, 0.14); padding: 1px 6px; border-radius: 4px; }

.di-ctrl-group { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.di-route-box { display: inline-flex; align-items: center; gap: 6px; font: 600 11.5px var(--mono); color: #94a3b8; }
.di-route-select {
  max-width: 290px; padding: 4px 8px; border-radius: 5px;
  border: 1px solid #2d4266; background: #080d17; color: #f8fafc;
  font: 600 11.5px var(--mono); color-scheme: dark; cursor: pointer;
}
.di-route-chip {
  display: inline-block; padding: 1px 5px; margin-right: 5px; border-radius: 4px;
  font: 700 10px var(--mono); letter-spacing: 0.04em;
}
.di-route-chip.is-api { background: rgba(56, 189, 248, 0.16); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.35); }
.di-route-chip.is-dsh { background: rgba(168, 85, 247, 0.16); color: #c084fc; border: 1px solid rgba(168, 85, 247, 0.35); }
.di-sub { color: #64748b; }
.di-det-toggle { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: #e2e8f0; cursor: pointer; }
.di-det-toggle input[type="checkbox"] { accent-color: #38bdf8; width: 15px; height: 15px; cursor: pointer; }
.di-seed-box { display: inline-flex; align-items: center; gap: 5px; font: 600 11.5px var(--mono); color: #94a3b8; }
.di-seed-input {
  width: 72px !important; padding: 4px 8px !important; border-radius: 5px !important;
  border: 1px solid #2d4266 !important; background: #080d17 !important; color: #f8fafc !important;
  font: 600 12px var(--mono) !important; color-scheme: dark;
}
.di-probe-btn {
  border: 1px solid #38bdf8; background: linear-gradient(135deg, #0284c7, #0ea5e9); color: #ffffff;
  padding: 6px 13px; border-radius: 7px; font-size: 12.5px; font-weight: 700; cursor: pointer;
}
.di-probe-btn:disabled { opacity: 0.5; cursor: not-allowed; }

.di-probe-res { display: flex; flex-direction: column; gap: 8px; padding-top: 6px; border-top: 1px dashed #263a5c; }
.di-probe-verdict {
  padding: 8px 10px; border-radius: 8px; font-size: 12px; display: flex; flex-direction: column; gap: 3px;
}
.di-probe-verdict.is-go { background: rgba(16, 185, 129, 0.14); border: 1px solid rgba(16, 185, 129, 0.45); color: #6ee7b7; }
.di-probe-verdict.is-warn { background: rgba(245, 158, 11, 0.12); border: 1px solid rgba(245, 158, 11, 0.4); color: #fde68a; }
.di-round-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.di-round-box {
  background: #0c1220; border: 1px solid #1e2d47; border-radius: 8px; padding: 9px 10px;
  display: flex; flex-direction: column; gap: 5px;
}
.di-rb-top { display: flex; justify-content: space-between; align-items: center; font-size: 12px; color: #f1f5f9; }
.di-rb-top code { font: 500 10.5px var(--mono); color: #94a3b8; }
.di-rb-nums { display: flex; flex-wrap: wrap; gap: 10px; font: 500 11.5px var(--mono); color: #94a3b8; }
.di-rb-nums b { color: #f1f5f9; }
.di-rb-nums b.is-go, .is-go { color: #34d399; }
.di-rb-reply { margin: 0; font-size: 11.5px; color: #cbd5e1; line-height: 1.45; }

.di-table-wrap { overflow-x: auto; border: 1px solid #1e2d47; border-radius: 8px; }
.di-table { width: 100%; border-collapse: collapse; font-size: 11.5px; }
.di-table th, .di-table td { padding: 6px 8px; text-align: left; border-bottom: 1px solid #1e2d47; white-space: nowrap; }
.di-table th { background: #080d17; color: #94a3b8; font-weight: 700; }
.di-table td { color: #e2e8f0; }
.di-mono { font-family: var(--mono); font-variant-numeric: tabular-nums; }
.di-empty { margin: 0; font-size: 12px; color: #64748b; padding: 10px 4px; }

/* ── Theme Segmented Control (Obsidian default) ── */
.di-seg-group {
  display: inline-flex; align-items: center; gap: 2px; padding: 2px;
  border-radius: 8px; background: #121b2e; border: 1px solid #1e2d47;
}
.di-seg-btn {
  border: 1px solid transparent; background: transparent; color: #94a3b8;
  padding: 3px 9px; border-radius: 6px; font-size: 11.5px; font-weight: 600;
  cursor: pointer; white-space: nowrap; transition: background-color 0.16s ease, color 0.16s ease, border-color 0.16s ease;
}
.di-seg-btn:hover { color: #f1f5f9; }
.di-seg-btn.is-active {
  background: rgba(56, 189, 248, 0.14); border-color: #38bdf8; color: #38bdf8;
}

/* ══════════════════════════════════════════════════════════════════════ */
/* 高定冷白 (Linear Crisp Light) — Obsidian 深空航电保持原样零改动        */
/* ══════════════════════════════════════════════════════════════════════ */
.di-backdrop.di-theme--linear {
  background: rgba(15, 23, 42, 0.34);
  backdrop-filter: blur(5px);
}
.di-theme--linear .di-dialog {
  background: #f5f7fa;
  color: #0f172a;
  border-color: #cbd5e1;
  box-shadow: 0 22px 60px rgba(15, 23, 42, 0.16);
}
.di-theme--linear .di-head {
  background: #ffffff;
  border-bottom-color: #e2e8f0;
}
.di-theme--linear .di-tag {
  background: rgba(37, 99, 235, 0.10);
  color: #2563eb;
}
.di-theme--linear .di-title { color: #0f172a; }
.di-theme--linear .di-status-pill.is-ok {
  background: rgba(5, 150, 105, 0.10);
  border-color: rgba(5, 150, 105, 0.36);
  color: #047857;
}
.di-theme--linear .di-status-pill.is-warn {
  background: rgba(217, 119, 6, 0.10);
  border-color: rgba(217, 119, 6, 0.36);
  color: #b45309;
}
.di-theme--linear .di-seg-group {
  background: #f1f5f9;
  border-color: #e2e8f0;
}
.di-theme--linear .di-seg-btn { color: #475569; }
.di-theme--linear .di-seg-btn:hover { color: #0f172a; }
.di-theme--linear .di-seg-btn.is-active {
  background: #ffffff;
  border-color: #2563eb;
  color: #2563eb;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06);
}
.di-theme--linear .di-btn-xs,
.di-theme--linear .di-close {
  border-color: #cbd5e1;
  background: #f8fafc;
  color: #334155;
}
.di-theme--linear .di-btn-xs:hover,
.di-theme--linear .di-close:hover {
  background: #e7eef7;
  color: #0f172a;
}
.di-theme--linear .di-alert--err {
  background: rgba(220, 38, 38, 0.08);
  border-color: rgba(220, 38, 38, 0.30);
  color: #b91c1c;
}
.di-theme--linear .di-alert--ok {
  background: rgba(5, 150, 105, 0.09);
  border-color: rgba(5, 150, 105, 0.32);
  color: #047857;
}
.di-theme--linear .di-kpi {
  background: #ffffff;
  border-color: #e2e8f0;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
}
.di-theme--linear .di-kpi-l { color: #475569; }
.di-theme--linear .di-kpi-v { color: #0f172a; }
.di-theme--linear .di-kpi-v.is-go { color: #059669; }
.di-theme--linear .di-kpi-v.is-accent { color: #2563eb; }
.di-theme--linear .di-kpi-s { color: #64748b; }
.di-theme--linear .di-card {
  background: #ffffff;
  border-color: #e2e8f0;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
}
.di-theme--linear .di-card-title { color: #0f172a; }
.di-theme--linear .di-hash {
  color: #2563eb;
  background: rgba(37, 99, 235, 0.09);
}
.di-theme--linear .di-mini-meta { color: #475569; }
.di-theme--linear .di-mini-meta b { color: #0f172a; }
.di-theme--linear .di-split-bar { border-color: #cbd5e1; }
.di-theme--linear .di-split-prefix {
  background: linear-gradient(90deg, rgba(37, 99, 235, 0.16), rgba(5, 150, 105, 0.17));
  color: #0f172a;
}
.di-theme--linear .di-split-suffix {
  background: rgba(217, 119, 6, 0.12);
  color: #92400e;
}
.di-theme--linear .di-hint { color: #475569; }
.di-theme--linear .di-hint b { color: #0f172a; }
.di-theme--linear .di-hint code {
  color: #1d4ed8;
  background: rgba(37, 99, 235, 0.08);
}
.di-theme--linear .di-pillar {
  background: #f8fafc;
  border-color: #e2e8f0;
}
.di-theme--linear .di-p-led.is-on { color: #059669; }
.di-theme--linear .di-p-name { color: #0f172a; }
.di-theme--linear .di-p-tag {
  color: #047857;
  background: rgba(5, 150, 105, 0.11);
}
.di-theme--linear .di-route-box,
.di-theme--linear .di-seed-box { color: #475569; }
.di-theme--linear .di-route-select {
  border-color: #cbd5e1;
  background: #ffffff;
  color: #0f172a;
  color-scheme: light;
}
.di-theme--linear .di-det-toggle { color: #0f172a; }
.di-theme--linear .di-det-toggle input[type="checkbox"] { accent-color: #2563eb; }
.di-theme--linear .di-seed-input {
  border-color: #cbd5e1 !important;
  background: #ffffff !important;
  color: #0f172a !important;
  color-scheme: light;
}
.di-theme--linear .di-probe-btn {
  border-color: #2563eb;
  background: linear-gradient(135deg, #2563eb, #1d4ed8);
  color: #ffffff;
}
.di-theme--linear .di-probe-res { border-top-color: #cbd5e1; }
.di-theme--linear .di-probe-verdict.is-go {
  background: rgba(5, 150, 105, 0.09);
  border-color: rgba(5, 150, 105, 0.35);
  color: #047857;
}
.di-theme--linear .di-probe-verdict.is-warn {
  background: rgba(217, 119, 6, 0.10);
  border-color: rgba(217, 119, 6, 0.35);
  color: #92400e;
}
.di-theme--linear .di-round-box {
  background: #f8fafc;
  border-color: #e2e8f0;
}
.di-theme--linear .di-rb-top { color: #0f172a; }
.di-theme--linear .di-rb-top code { color: #64748b; }
.di-theme--linear .di-rb-nums { color: #475569; }
.di-theme--linear .di-rb-nums b { color: #0f172a; }
.di-theme--linear .di-rb-nums b.is-go,
.di-theme--linear .is-go { color: #059669; }
.di-theme--linear .di-rb-reply { color: #334155; }
.di-theme--linear .di-table-wrap { border-color: #e2e8f0; }
.di-theme--linear .di-table th {
  background: #f1f5f9;
  color: #475569;
  border-bottom-color: #e2e8f0;
}
.di-theme--linear .di-table td {
  color: #0f172a;
  border-bottom-color: #e2e8f0;
}
.di-theme--linear .di-table tbody tr:hover td { background: #f8fafc; }
.di-theme--linear .di-route-chip.is-api {
  background: rgba(37, 99, 235, 0.10);
  color: #1d4ed8;
  border-color: rgba(37, 99, 235, 0.28);
}
.di-theme--linear .di-route-chip.is-dsh {
  background: rgba(124, 58, 237, 0.10);
  color: #6d28d9;
  border-color: rgba(124, 58, 237, 0.28);
}
.di-theme--linear .di-sub,
.di-theme--linear .di-empty { color: #64748b; }

@media (max-width: 780px) {
  .di-head { flex-wrap: wrap; }
  .di-head-right { flex-wrap: wrap; }
  .di-kpi-grid, .di-round-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
