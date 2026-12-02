<template>
  <Teleport to="body">
    <div
      class="di-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="di-dialog-title"
      @click.self="emit('close')"
      @keydown.esc="emit('close')"
    >
    <section class="di-dialog">
      <header class="di-head">
        <div class="di-head-left">
          <span class="di-tag">DEEPINFER // PREFIX CACHE &amp; DETERMINISM</span>
          <h3 id="di-dialog-title" class="di-title">DeepSeek 工程内核与前缀缓存遥测台</h3>
          <span
            class="di-status-pill"
            :class="telemetry?.deepseek_route?.available ? 'is-ok' : 'is-warn'"
          >
            <i class="di-dot" aria-hidden="true"></i>
            {{ telemetry?.deepseek_route?.available ? `${telemetry.deepseek_route.requested_model} 就绪` : 'DeepSeek 路线未启用' }}
          </span>
        </div>
        <div class="di-head-right">
          <button type="button" class="di-btn-xs" :disabled="loading" @click="loadTelemetry">
            {{ loading ? '刷新中…' : '↻ 刷新遥测' }}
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
          <p class="di-hint">
            课题目标、硬约束、Walk-Forward 三窗协议、10/20/60/90 指标表与 JSON 输出格式已锁定在 <code>messages[0]</code>（跨轮次字节级不变）；
            <code>round_index</code>、实时候选池与避坑记忆全部后移至 <code>user</code> 尾段，避免每轮打碎服务端 KV 缓存。
          </p>
        </section>

        <!-- 5 Active DeepInfer Engineering Pillars + WFO Engine Diagnostics -->
        <section class="di-card">
          <div class="di-row-between">
            <strong class="di-card-title">已融入 Phoenix 的 5 项 DeepSeek / DeepInfer 工程能力</strong>
            <span class="di-mini-meta">
              WFO 向量复用 <b>{{ fmtInt(wfoEngine.comp_vector_reuses) }}</b> 次 · 特征缓存命中 <b>{{ fmtInt(wfoEngine.feat_cache_hits) }}</b> 次 · 异步预热 <b>{{ fmtInt(wfoEngine.prewarm?.runs) }}</b> 次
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
              <strong class="di-card-title">确定性复现开关 &amp; 一键实测 Token Plan 前缀缓存</strong>
              <p class="di-hint">
                点击下方按钮将向当前 <code>{{ telemetry?.deepseek_route?.requested_model || 'deepseek-flash' }}</code> 端点发送 2 轮极短只读探针（复用约 2,000 token 固定 WFO 规则前缀 + <code>temperature=0</code> + 固定 <code>seed</code>），实测真实缓存命中与 TTFT 加速比。
              </p>
            </div>
            <div class="di-ctrl-group">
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
                :disabled="probing || !telemetry?.deepseek_route?.available"
                @click="runLiveProbe"
              >
                {{ probing ? '2 轮探针实测中…' : '🧪 实测前缀缓存 & TTFT' }}
              </button>
            </div>
          </div>

          <div v-if="probeResult" class="di-probe-res">
            <div class="di-probe-verdict" :class="probeResult.cache_confirmed ? 'is-go' : 'is-warn'">
              <strong>{{ probeResult.cache_confirmed ? '✅ 实测确认：服务端真实支持前缀缓存' : 'ℹ 连通正常：接口未回报缓存命中字段' }}</strong>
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
            <strong class="di-card-title">最近模型调用遥测台账（自动落库 · 最近 {{ recentCalls.length }} 条）</strong>
            <span class="di-mini-meta">支持 DeepSeek / OpenAI / Anthropic 缓存字段自动归一化</span>
          </div>
          <div v-if="recentCalls.length" class="di-table-wrap">
            <table class="di-table">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>路线 / 模型</th>
                  <th>前缀哈希</th>
                  <th>Prompt / Cached</th>
                  <th>命中率</th>
                  <th>TTFT</th>
                  <th>折后花费 / 省费</th>
                  <th>复现 / 指纹</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="c in recentCalls" :key="c.call_id">
                  <td class="di-mono">{{ fmtTime(c.created_at) }}</td>
                  <td>{{ c.actual_model || c.requested_model || c.route_id }}</td>
                  <td class="di-mono">{{ c.prefix_hash || '—' }}</td>
                  <td class="di-mono">{{ c.prompt_tokens }} / {{ c.cached_tokens }}</td>
                  <td class="di-mono" :class="c.cache_hit_rate >= 0.4 ? 'is-go' : ''">{{ fmtPct(c.cache_hit_rate) }}</td>
                  <td class="di-mono">{{ c.ttft_ms != null ? `${c.ttft_ms}ms` : '—' }}</td>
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
import { computed, onMounted, ref, watch } from 'vue'
import studioApi from '../studioApi.js'
import { taskErrorText } from '../taskBoardState.js'

const props = defineProps({
  quest: { type: Object, default: null },
  deterministic: { type: Boolean, default: false },
  seed: { type: Number, default: 42 },
})

const emit = defineEmits(['close', 'update:deterministic', 'update:seed', 'telemetry-updated'])

const loading = ref(false)
const probing = ref(false)
const localError = ref('')
const localNotice = ref('')
const telemetry = ref(null)
const probeResult = ref(null)

const summary = computed(() => telemetry.value?.summary || {})
const questPreview = computed(() => telemetry.value?.quest_prefix_preview || null)
const pillars = computed(() => telemetry.value?.pillars || [])
const wfoEngine = computed(() => telemetry.value?.wfo_engine || {})
const recentCalls = computed(() => telemetry.value?.recent_calls || [])

const fmtPct = (v) => (typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : '0.0%')
const fmtInt = (v) => (typeof v === 'number' && Number.isFinite(v) ? v.toLocaleString('en-US') : '0')
const fmtUsd = (v) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(5) : '0.00000')
const fmtTime = (iso) => (iso ? String(iso).slice(5, 19).replace('T', ' ') : '—')

const loadTelemetry = async () => {
  loading.value = true
  localError.value = ''
  try {
    const res = await studioApi.deepseekTelemetry(props.quest?.quest_id || '')
    telemetry.value = res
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
    const routeId = telemetry.value?.deepseek_route?.route_id || 'dsh-deepseek-flash'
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
  width: min(980px, 96vw); max-height: 90vh; overflow: hidden;
  display: flex; flex-direction: column;
  background: #0c1220; color: #f1f5f9;
  border: 1px solid #263a5c; border-radius: 14px;
  box-shadow: 0 22px 60px rgba(2, 6, 23, 0.55);
}
.di-head {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 13px 16px; border-bottom: 1px solid #1e2d47; background: #080d17;
}
.di-head-left, .di-head-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.di-tag {
  font: 700 10.5px var(--mono); letter-spacing: 0.08em;
  padding: 2px 8px; border-radius: 5px; background: rgba(56, 189, 248, 0.14); color: #38bdf8;
}
.di-title { margin: 0; font-size: 15px; font-weight: 700; color: #f8fafc; }
.di-status-pill {
  display: inline-flex; align-items: center; gap: 6px;
  font: 600 11.5px var(--mono); padding: 2px 9px; border-radius: 999px; border: 1px solid;
}
.di-status-pill.is-ok { background: rgba(16, 185, 129, 0.14); border-color: rgba(16, 185, 129, 0.45); color: #34d399; }
.di-status-pill.is-warn { background: rgba(245, 158, 11, 0.14); border-color: rgba(245, 158, 11, 0.45); color: #fbbf24; }
.di-dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; }
.di-btn-xs {
  border: 1px solid #2d4266; background: #121b2e; color: #e2e8f0;
  padding: 5px 10px; border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer;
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

@media (max-width: 780px) {
  .di-kpi-grid, .di-round-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
