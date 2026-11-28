<template>
  <div
    class="jev-backdrop"
    role="dialog"
    aria-modal="true"
    aria-labelledby="jev-dialog-title"
    @click.self="emit('close')"
    @keydown.esc="emit('close')"
  >
    <section class="jev-dialog">
      <!-- Header -->
      <header class="jev-head">
        <div class="jev-head-left">
          <span class="jev-tag">JEV // SYSTEM ONE API</span>
          <h3 id="jev-dialog-title" class="jev-title">TypeSafe AI 直连接口与密钥配置</h3>
          <span class="jev-status-pill" :class="status.configured ? 'is-ok' : 'is-empty'">
            <i class="jev-dot" aria-hidden="true"></i>
            {{ status.configured ? '已配置 TYPESAFE_API_KEY' : '未配置密钥' }}
          </span>
        </div>
        <button type="button" class="jev-close" aria-label="关闭 JEV 面板" @click="emit('close')">×</button>
      </header>

      <div class="jev-body">
        <p v-if="localError" class="jev-alert jev-alert--error" role="alert">{{ localError }}</p>
        <p v-if="localNotice" class="jev-alert jev-alert--ok" role="status">{{ localNotice }}</p>

        <!-- Key Management Box (Hidden Plaintext Password Input -> Windows Env TYPESAFE_API_KEY) -->
        <section class="jev-card">
          <div class="jev-row-between">
            <div class="jev-key-info">
              <strong class="jev-card-title">API Key 环境变量（明文不落库、不回显）</strong>
              <div class="jev-meta-line">
                <span>变量名：<code>{{ status.env_var || 'TYPESAFE_API_KEY' }}</code></span>
                <span>接口：<code>{{ status.endpoint || 'https://api.typesafe.ai/v1/systemone' }}</code></span>
                <span v-if="status.configured">
                  来源：<strong>{{ sourceLabel(status.source) }}</strong> · 掩码：<code>{{ status.masked_key }}</code>
                </span>
              </div>
            </div>
            <div class="jev-btn-group">
              <button type="button" class="btn-tech jev-btn-xs" :disabled="!!busy" @click="keyFormOpen = !keyFormOpen">
                {{ keyFormOpen ? '收起输入' : status.configured ? '更换 Key' : '设置 Key' }}
              </button>
              <button
                v-if="status.configured"
                type="button"
                class="btn-tech jev-btn-xs jev-btn-danger"
                :disabled="!!busy"
                @click="handleClearKey"
              >
                清除 Key
              </button>
            </div>
          </div>

          <form v-if="keyFormOpen || !status.configured" class="jev-key-form" @submit.prevent="handleSaveKey">
            <div class="jev-key-input-row">
              <input
                v-model="apiKeyInput"
                type="password"
                autocomplete="new-password"
                spellcheck="false"
                class="jev-input jev-grow"
                placeholder="粘贴你的 TypeSafe AI 官方 API Key（输入全程隐藏明文）"
                :disabled="!!busy"
              />
              <button type="submit" class="btn-ignition jev-btn-sm" :disabled="!!busy || apiKeyInput.trim().length < 8">
                {{ busy === 'key' ? '保存中…' : '保存到环境变量' }}
              </button>
            </div>
            <label v-if="status.windows_env_supported !== false" class="jev-check-row">
              <input v-model="persistWindowsEnv" type="checkbox" :disabled="!!busy" />
              <span>同时写入 Windows 用户环境变量 <code>TYPESAFE_API_KEY</code>（关闭或重启 Phoenix 后依然有效）</span>
            </label>
          </form>
        </section>

        <!-- Quick System One Evaluation Bench -->
        <section class="jev-card">
          <div class="jev-row-between">
            <strong class="jev-card-title">System One 快速连通与裁决实验台</strong>
            <div class="jev-btn-group">
              <label class="jev-model-picker">
                <span class="jev-sub">模型</span>
                <select v-model="selectedModel" class="jev-select" :disabled="!!busy">
                  <option v-for="m in modelOptions" :key="m" :value="m">{{ m }}</option>
                </select>
              </label>
            </div>
          </div>

          <!-- 3 Phoenix-tailored 1-click presets -->
          <div class="jev-presets">
            <span class="jev-sub">快捷预设：</span>
            <button type="button" class="jev-preset-chip" :class="{ 'is-active': activePreset === 'consistency' }" @click="applyPreset('consistency')">
              当前候选一致性预检 (noul+score)
            </button>
            <button type="button" class="jev-preset-chip" :class="{ 'is-active': activePreset === 'routing' }" @click="applyPreset('routing')">
              跨界课题路由 (choice+noul)
            </button>
            <button type="button" class="jev-preset-chip" :class="{ 'is-active': activePreset === 'novelty' }" @click="applyPreset('novelty')">
              避坑查重新颖度 (score+noul)
            </button>
          </div>

          <div class="jev-grid-two">
            <label class="jev-field">
              <span class="jev-label">待裁决状态（<code>state</code>）</span>
              <textarea
                v-model="stateText"
                rows="6"
                class="jev-input jev-mono-area"
                placeholder="输入待评估的提案、规则、文本或上下文状态…"
                :disabled="!!busy"
              ></textarea>
            </label>

            <label class="jev-field">
              <span class="jev-label">
                结构化问题定义（<code>questions</code> · 支持 <code>choice / score / noul</code>）
                <span v-if="questionsJsonError" class="jev-err-tag">JSON 语法有误</span>
              </span>
              <textarea
                v-model="questionsJson"
                rows="6"
                class="jev-input jev-mono-area"
                spellcheck="false"
                :disabled="!!busy"
              ></textarea>
            </label>
          </div>

          <div class="jev-row-between">
            <span class="jev-sub">
              提示：这里先验证直连连通性与概率输出结构；后续可一键挂入研究工作室的自动筛选流道或红队预检。
            </span>
            <button
              type="button"
              class="btn-ignition jev-btn-sm"
              :disabled="!!busy || !status.configured || !!questionsJsonError || !stateText.trim()"
              @click="handleEvaluate"
            >
              {{ busy === 'eval' ? '裁决中…' : '▶ 发送 JEV 裁决测试' }}
            </button>
          </div>
        </section>

        <!-- Visual Probability Result Cards -->
        <section v-if="evalResult" class="jev-card jev-result-card">
          <div class="jev-row-between">
            <strong class="jev-card-title">裁决结果（结构化概率分布）</strong>
            <div class="jev-meta-line">
              <span>模型：<code>{{ evalResult.actual_model }}</code></span>
              <span>耗时：<strong>{{ evalResult.latency_ms }} ms</strong></span>
              <span v-if="evalResult.usage?.input_tokens !== undefined">
                输入 Tokens：<code>{{ evalResult.usage.input_tokens }}</code>
              </span>
            </div>
          </div>

          <div class="jev-answer-grid">
            <article v-for="(ans, qkey) in evalResult.answers || {}" :key="qkey" class="jev-ans-tile">
              <div class="jev-ans-head">
                <code class="jev-ans-key">{{ qkey }}</code>
                <span class="jev-type-pill">{{ ans.type }}</span>
                <span v-if="typeof ans.confidence === 'number'" class="jev-conf-pill">
                  置信度 {{ Math.round(ans.confidence * 100) }}%
                </span>
              </div>

              <!-- NOUL (Yes/No Probability) -->
              <template v-if="ans.type === 'noul' && typeof ans.noul === 'number'">
                <div class="jev-big-val">{{ (ans.noul * 100).toFixed(1) }}%</div>
                <div class="jev-bar-track">
                  <div class="jev-bar-fill jev-bar--noul" :style="{ width: `${Math.round(ans.noul * 100)}%` }"></div>
                </div>
                <div class="jev-bar-caption"><span>0% (否)</span><span>100% (是)</span></div>
              </template>

              <!-- CHOICE -->
              <template v-else-if="ans.type === 'choice'">
                <div class="jev-big-val jev-choice-win">{{ ans.choice }}</div>
                <div v-if="ans.probabilities" class="jev-prob-list">
                  <div v-for="row in sortedProbs(ans.probabilities)" :key="row.label" class="jev-prob-row">
                    <span class="jev-prob-name">{{ row.label }}</span>
                    <div class="jev-bar-track jev-grow">
                      <div class="jev-bar-fill" :class="{ 'is-top': row.label === ans.choice }" :style="{ width: `${row.pct}%` }"></div>
                    </div>
                    <span class="jev-prob-pct">{{ row.pct }}%</span>
                  </div>
                </div>
              </template>

              <!-- SCORE -->
              <template v-else-if="ans.type === 'score'">
                <div class="jev-big-val">{{ typeof ans.score === 'number' ? ans.score.toFixed(2) : ans.score }}</div>
                <div v-if="ans.probabilities" class="jev-prob-list">
                  <div v-for="row in orderedProbs(ans.probabilities)" :key="row.label" class="jev-prob-row">
                    <span class="jev-prob-name">级 {{ row.label }}</span>
                    <div class="jev-bar-track jev-grow">
                      <div class="jev-bar-fill is-top" :style="{ width: `${row.pct}%` }"></div>
                    </div>
                    <span class="jev-prob-pct">{{ row.pct }}%</span>
                  </div>
                </div>
              </template>

              <!-- Fallback -->
              <pre v-else class="jev-raw-mini">{{ JSON.stringify(ans, null, 2) }}</pre>
            </article>
          </div>

          <details class="jev-details">
            <summary class="jev-summary">查看原始 JSON 响应</summary>
            <pre class="jev-raw">{{ JSON.stringify(evalResult.raw || evalResult, null, 2) }}</pre>
          </details>
        </section>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import studioApi from '../studioApi.js'
import { taskErrorText } from '../taskBoardState.js'

const props = defineProps({
  status: {
    type: Object,
    default: () => ({
      configured: false,
      env_var: 'TYPESAFE_API_KEY',
      source: 'none',
      masked_key: '',
      endpoint: 'https://api.typesafe.ai/v1/systemone',
      default_model: 'jev-latest',
      models: ['jev-latest', 'jev-1.14.0', 'jev-1.13.0', 'jev-preview'],
      windows_env_supported: true,
    }),
  },
  quest: { type: Object, default: null },
  selectedCandidate: { type: Object, default: null },
})

const emit = defineEmits(['close', 'status-updated'])

const busy = ref('')
const localError = ref('')
const localNotice = ref('')
const keyFormOpen = ref(false)
const apiKeyInput = ref('')
const persistWindowsEnv = ref(true)
const selectedModel = ref(props.status?.default_model || 'jev-latest')
const activePreset = ref('consistency')
const stateText = ref('')
const questionsJson = ref('')
const evalResult = ref(null)

const modelOptions = computed(() => props.status?.models?.length ? props.status.models : ['jev-latest', 'jev-1.14.0', 'jev-1.13.0', 'jev-preview'])

const parsedQuestions = computed(() => {
  try {
    const obj = JSON.parse(questionsJson.value)
    return obj && typeof obj === 'object' && !Array.isArray(obj) ? obj : null
  } catch {
    return null
  }
})
const questionsJsonError = computed(() => (parsedQuestions.value ? '' : 'invalid'))

const sourceLabel = (src) => ({
  windows_user_env: 'Windows 用户环境变量',
  process_env: '当前进程环境变量',
  none: '未配置',
})[src] || src || '未配置'

const applyPreset = (kind) => {
  activePreset.value = kind
  localError.value = ''
  if (kind === 'consistency') {
    const cand = props.selectedCandidate
    stateText.value = cand
      ? `候选名称：${cand.name}\n文字假设：${cand.hypothesis || '—'}\n执行机制：${cand.mechanism || '—'}\n失效条件：${cand.failure_conditions || '—'}\n可执行 spec：${JSON.stringify(cand.spec || {}, null, 2)}`
      : '候选名称：阻尼收敛 + 波动率收缩门控\n文字假设：仅在偏离开始回拉且未进入单边趋势相变时入场，严格保留两段止盈。\n可执行 spec：{"z_convergence_min": 0.05, "regime_vol_ratio_max": 1.15, "two_stage_tp": true}'
    questionsJson.value = JSON.stringify(
      {
        spec_contradicts_prose: {
          type: 'noul',
          instructions: 'Does the executable spec contradict or omit any key requirement claimed in the prose hypothesis?',
        },
        falsifiability_quality: {
          type: 'score',
          instructions: 'Rate how concrete and falsifiable this research hypothesis is.',
          criteria: [
            'Vague, hand-wavy, or unfalsifiable',
            'Partially concrete with some testable parameters',
            'Crisp mechanism, explicit parameters, and clear failure boundary',
          ],
        },
      },
      null,
      2,
    )
    return
  }
  if (kind === 'routing') {
    stateText.value = props.quest?.objective
      ? `课题：${props.quest.title}\n目标：${props.quest.objective}`
      : '设计一个具备 N-1 链路容错且 DMZ 与数据库严格隔离的低延迟网络拓扑。'
    questionsJson.value = JSON.stringify(
      {
        research_domain: {
          type: 'choice',
          instructions: 'Which Phoenix Research Studio domain best fits this research objective?',
          criteria: {
            strategy: 'Trading strategy inverse design, entry/exit filters, expectancy optimization',
            network: 'Network topology layout, latency, cost, and N-1 fault tolerance',
            math: 'Mathematical conjecture testing, inequalities, and counterexample search',
            learning: 'Cross-domain knowledge transfer, isomorphism mapping, and learning rubric',
          },
        },
        needs_hard_constraints: {
          type: 'noul',
          instructions: 'Does this problem require strict hard constraints to prevent reward hacking or invalid solutions?',
        },
      },
      null,
      2,
    )
    return
  }
  stateText.value = '新提案思路：放宽入场偏离阈值并直接取消两段止盈，改成让利润持续奔跑，期望通过少数大单拉高盈亏比。'
  questionsJson.value = JSON.stringify(
    {
      novelty_level: {
        type: 'score',
        instructions: 'Evaluate the novelty and structural safety of this proposal relative to known oscillation strategy constraints (two-stage take-profit must be preserved).',
        criteria: [
          'Violates core constraint or repeats a known dead-end',
          'Safe parameter tweak with limited structural novelty',
          'Structurally novel direction respecting all core constraints',
        ],
      },
      violates_known_redline: {
        type: 'noul',
        instructions: 'Does this proposal violate the rule that two-stage take-profit must be preserved?',
      },
    },
    null,
    2,
  )
}

const handleSaveKey = async () => {
  const raw = apiKeyInput.value.trim()
  if (raw.length < 8) return
  busy.value = 'key'
  localError.value = ''
  localNotice.value = ''
  try {
    const res = await studioApi.saveJevKey({
      api_key: raw,
      persist_windows_env: persistWindowsEnv.value,
    })
    apiKeyInput.value = ''
    keyFormOpen.value = false
    emit('status-updated', res.jev)
    localNotice.value = persistWindowsEnv.value
      ? '已安全保存至 Windows 用户环境变量 TYPESAFE_API_KEY 并即时生效。'
      : '已载入当前进程环境变量 TYPESAFE_API_KEY。'
  } catch (err) {
    localError.value = taskErrorText(err)
  } finally {
    busy.value = ''
  }
}

const handleClearKey = async () => {
  busy.value = 'clear'
  localError.value = ''
  localNotice.value = ''
  try {
    const res = await studioApi.saveJevKey({
      clear: true,
      persist_windows_env: true,
    })
    apiKeyInput.value = ''
    evalResult.value = null
    emit('status-updated', res.jev)
    localNotice.value = '已从环境变量中清除 TYPESAFE_API_KEY。'
  } catch (err) {
    localError.value = taskErrorText(err)
  } finally {
    busy.value = ''
  }
}

const handleEvaluate = async () => {
  if (!parsedQuestions.value || !stateText.value.trim()) return
  busy.value = 'eval'
  localError.value = ''
  localNotice.value = ''
  try {
    const res = await studioApi.evaluateJev({
      model: selectedModel.value,
      state: stateText.value.trim(),
      questions: parsedQuestions.value,
    })
    evalResult.value = res.result
    localNotice.value = `JEV (${res.result.actual_model}) 裁决完成，耗时 ${res.result.latency_ms} ms。`
  } catch (err) {
    localError.value = taskErrorText(err)
  } finally {
    busy.value = ''
  }
}

const sortedProbs = (probs) => Object.entries(probs || {})
  .map(([label, v]) => ({ label, pct: Math.max(0, Math.min(100, Math.round(Number(v || 0) * 100))) }))
  .sort((a, b) => b.pct - a.pct)

const orderedProbs = (probs) => Object.entries(probs || {})
  .map(([label, v]) => ({ label, pct: Math.max(0, Math.min(100, Math.round(Number(v || 0) * 100))) }))
  .sort((a, b) => Number(a.label) - Number(b.label))

onMounted(() => {
  applyPreset('consistency')
})
</script>

<style scoped>
.jev-backdrop {
  position: fixed;
  inset: 0;
  z-index: 90;
  background: rgba(22, 26, 20, 0.36);
  backdrop-filter: blur(4px);
  display: grid;
  place-items: center;
  padding: 20px;
}
.jev-dialog {
  width: min(920px, 100%);
  max-height: 90vh;
  display: flex;
  flex-direction: column;
  background: var(--bg);
  border: 1px solid var(--ink);
  border-radius: 10px;
  box-shadow: 0 24px 56px -20px rgba(18, 22, 16, 0.45);
  overflow: hidden;
  animation: jevPop 180ms cubic-bezier(0.22, 1, 0.36, 1) both;
}
@keyframes jevPop {
  from { opacity: 0; transform: translateY(8px) scale(0.985); }
  to { opacity: 1; transform: none; }
}
.jev-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px;
  background: linear-gradient(180deg, #fafaf6 0%, #f0f2e8 100%);
  border-bottom: 1px solid #c3c7bb;
}
.jev-head-left { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.jev-tag {
  font: 11px var(--mono);
  font-weight: 700;
  color: #184f8e;
  background: #e3eef9;
  border: 1px solid #9dc0e3;
  border-radius: 5px;
  padding: 2px 8px;
}
.jev-title { margin: 0; font-size: 15.5px; font-weight: 700; color: var(--ink); }
.jev-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 10px;
  font-size: 12px;
  font-weight: 600;
  border-radius: 999px;
  border: 1px solid;
}
.jev-status-pill.is-ok { background: #e3f4ea; border-color: #6ab58d; color: #165b39; }
.jev-status-pill.is-empty { background: #f8efd7; border-color: #c9a145; color: #7a520f; }
.jev-dot { width: 7px; height: 7px; border-radius: 50%; background: currentColor; display: inline-block; }
.jev-close {
  width: 30px;
  height: 30px;
  border-radius: 6px;
  border: 1px solid #bec2b6;
  background: #ffffff;
  font-size: 18px;
  line-height: 1;
  color: var(--ink);
}
.jev-close:hover { background: var(--accent); border-color: var(--ink); }

.jev-body {
  padding: 14px 16px 18px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.jev-alert { margin: 0; padding: 8px 12px; border-left: 4px solid; border-radius: 6px; font-size: 13px; }
.jev-alert--error { background: #f9e8e6; border-color: #b33b30; color: #7f2119; }
.jev-alert--ok { background: #e8f4dd; border-color: #558021; color: #24400c; }

.jev-card {
  padding: 12px 14px;
  background: #fafaf6;
  border: 1px solid #c9cdc2;
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.jev-result-card { background: #ffffff; border-color: #a9b89c; }
.jev-row-between { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 12px; }
.jev-card-title { font-size: 13.5px; color: var(--ink); }
.jev-key-info { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.jev-meta-line { display: flex; flex-wrap: wrap; gap: 6px 14px; font-size: 12px; color: var(--ink-soft); }
.jev-btn-group { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.jev-btn-sm { font-size: 13px; padding: 6px 13px; gap: 6px; white-space: nowrap; border-radius: 6px !important; }
.jev-btn-xs { font-size: 12px; padding: 4px 10px; gap: 5px; white-space: nowrap; border-radius: 5px !important; }
.jev-btn-danger { border-color: #c2554c !important; color: #8c231b !important; }
.jev-btn-danger:hover { background: #fdebe9 !important; }

.jev-key-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 9px;
  border-top: 1px solid #dcdfd6;
}
.jev-key-input-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.jev-check-row { display: inline-flex; align-items: center; gap: 7px; font-size: 12.5px; color: var(--ink-soft); cursor: pointer; }

.jev-model-picker { display: inline-flex; align-items: center; gap: 6px; }
.jev-select {
  height: 30px;
  padding: 2px 9px !important;
  font-size: 12.5px;
  font-family: var(--mono);
  background: #ffffff !important;
  border: 1px solid #aeb2a5;
  border-radius: 6px !important;
}
.jev-presets { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.jev-preset-chip {
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid #c2c6ba;
  border-radius: 999px;
  background: #ffffff;
  color: var(--ink-soft);
  transition: all 140ms ease;
}
.jev-preset-chip:hover { border-color: var(--ink); color: var(--ink); }
.jev-preset-chip.is-active { background: var(--ink); border-color: var(--ink); color: var(--paper); }

.jev-grid-two { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.jev-field { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.jev-label { font-size: 12px; font-weight: 600; color: var(--ink-soft); display: flex; align-items: center; gap: 6px; }
.jev-err-tag { font-size: 11px; color: #9f231b; background: #fdecea; padding: 0 6px; border-radius: 999px; }
.jev-input {
  width: 100%;
  padding: 7px 10px !important;
  border: 1px solid #aeb2a5;
  border-radius: 6px !important;
  background: #ffffff !important;
  color: var(--ink);
  font-size: 13px;
}
.jev-mono-area { font-family: var(--mono); font-size: 12px; line-height: 1.5; }
.jev-grow { flex: 1 1 200px; min-width: 0; }
.jev-sub { font-size: 12px; color: var(--ink-faint); }

.jev-answer-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 10px; }
.jev-ans-tile {
  padding: 11px 12px;
  background: #f8f9f5;
  border: 1px solid #cfd3c9;
  border-radius: 7px;
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.jev-ans-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.jev-ans-key { font: 12px var(--mono); font-weight: 700; color: var(--ink); }
.jev-type-pill {
  font: 10.5px var(--mono);
  font-weight: 700;
  text-transform: uppercase;
  padding: 1px 6px;
  border-radius: 4px;
  background: #e5effa;
  color: #184f8e;
}
.jev-conf-pill {
  margin-left: auto;
  font: 11px var(--mono);
  color: #165b39;
  background: #e3f4ea;
  padding: 1px 7px;
  border-radius: 999px;
}
.jev-big-val { font: 22px/1.15 var(--mono); font-weight: 700; color: var(--ink); }
.jev-choice-win { color: #165b39; }
.jev-bar-track { height: 7px; background: #e2e5dc; border-radius: 999px; overflow: hidden; }
.jev-bar-fill { height: 100%; background: #8e978b; border-radius: 999px; transition: width 360ms ease; }
.jev-bar-fill.is-top { background: linear-gradient(90deg, #4c7e0a, #1b7a48); }
.jev-bar--noul { background: linear-gradient(90deg, #1b5fb5, #0e8562); }
.jev-bar-caption { display: flex; justify-content: space-between; font: 10.5px var(--mono); color: var(--ink-faint); }

.jev-prob-list { display: flex; flex-direction: column; gap: 5px; }
.jev-prob-row { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.jev-prob-name { width: 78px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: var(--ink-soft); font-family: var(--mono); }
.jev-prob-pct { width: 38px; text-align: right; font: 11.5px var(--mono); font-weight: 600; color: var(--ink); }

.jev-details { padding-top: 6px; border-top: 1px solid #dde0d6; }
.jev-summary { font-size: 12.5px; font-weight: 600; color: #3f5111; cursor: pointer; }
.jev-raw, .jev-raw-mini {
  margin: 6px 0 0;
  padding: 9px 10px;
  max-height: 200px;
  overflow: auto;
  background: #f6f7f2;
  border: 1px solid #d2d5cc;
  border-radius: 6px;
  font: 11.5px/1.55 var(--mono);
}

@media (max-width: 780px) {
  .jev-grid-two { grid-template-columns: 1fr; }
}
</style>
