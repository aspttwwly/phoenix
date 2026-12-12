<template>
  <section class="deb-root" :class="{ 'is-dark': isDark }">
    <!-- Header -->
    <header class="deb-header">
      <div>
        <div class="deb-kicker">PHOENIX INTERNAL RESEARCH COMMITTEE · ASYNC CHECKPOINTED DEBATE</div>
        <h2>🏛 内部科研委员会辩论舱</h2>
        <p class="deb-sub">
          多模型并发提案 → SymPy / 硬约束 0.5 秒裁判 → 红队交叉质询 → 终审收束。每棒自动落盘断点，关网页不丢进度，随时暂停插话拍板。
        </p>
      </div>
      <div class="deb-head-actions">
        <button
          type="button"
          class="deb-btn"
          :disabled="busyRefreshModels"
          @click="refreshLiveModels({ force: true })"
        >
          {{ busyRefreshModels ? '刷新中…' : '🔄 刷新可用模型' }}
        </button>
        <button
          type="button"
          class="deb-btn is-primary"
          @click="showComposer = true; selectedDebateId = ''"
        >
          ＋ 开新内部研讨
        </button>
      </div>
    </header>

    <div v-if="localError || localNotice" class="deb-alerts">
      <p v-if="localError" class="deb-alert is-err" role="alert">{{ localError }}</p>
      <p v-if="localNotice" class="deb-alert is-ok" role="status">{{ localNotice }}</p>
    </div>

    <!-- Debate History Strip -->
    <div v-if="debates.length" class="deb-strip" role="tablist" aria-label="本课题内部研讨记录">
      <button
        v-for="d in debates"
        :key="d.debate_id"
        type="button"
        class="deb-pill"
        :class="{ 'is-active': !showComposer && selectedDebateId === d.debate_id, [`is-${d.status}`]: true }"
        @click="selectDebate(d.debate_id)"
      >
        <i class="deb-dot" :class="`is-${d.status}`" aria-hidden="true"></i>
        <span class="deb-pill-title">{{ shortText(d.topic, 26) }}</span>
        <span class="deb-pill-meta">R{{ d.completed_rounds || 0 }}/{{ d.max_rounds }} · {{ statusLabel(d.status) }}</span>
      </button>
    </div>

    <!-- MODE A: NEW INTERNAL COMMITTEE COMPOSER -->
    <section v-if="showComposer || !activeDebate" class="deb-card deb-composer">
      <div class="deb-card-head">
        <h3>组建多模型科研委员会</h3>
        <span v-if="liveModelsSummary" class="deb-meta-chip">{{ liveModelsSummary }}</span>
      </div>

      <label class="deb-field">
        <span>本场研讨核心议题（由你主导，完全在 Phoenix 内部闭环推演）</span>
        <textarea
          v-model="topicInput"
          rows="3"
          placeholder="例如：在 11 km / Ma 0.85 及 15 mm 夹层总厚约束下，对比同口双母线稳态换向（G.5a）与顺流向交错阵列（G.5b）的真实净推力、串漏与待机能耗边界，给出可量化证伪方程…"
        ></textarea>
      </label>

      <!-- Seat Group 1: Concurrent Proposers (1-3) -->
      <div class="deb-seat-section">
        <div class="deb-seat-head">
          <strong>① 并发提案 / 答辩主攻手（首轮并发起草，次轮正面答辩）</strong>
          <button
            v-if="proposerSeats.length < 3"
            type="button"
            class="deb-mini-btn"
            @click="addProposerSeat"
          >
            ＋ 增加并发模型（最多 3 个）
          </button>
        </div>

        <div v-for="(seat, idx) in proposerSeats" :key="seat.uid" class="deb-seat-row">
          <span class="deb-seat-tag">主攻 #{{ idx + 1 }}</span>
          <select
            v-model="seat.platformId"
            aria-label="主攻模型平台"
            @change="onSeatPlatformChange(seat)"
          >
            <option v-for="p in automaticPlatforms" :key="p.platform_id" :value="p.platform_id">
              {{ p.short_label || p.label }} ({{ (p.models || []).length }})
            </option>
          </select>
          <select
            v-model="seat.routeId"
            aria-label="主攻可用模型"
            @change="onSeatRouteChange(seat)"
          >
            <option v-for="m in modelsForPlatform(seat.platformId)" :key="m.route_id" :value="m.route_id">
              {{ formatModelOption(m) }}
            </option>
          </select>
          <select
            v-if="effortsForRoute(seat.routeId).length"
            v-model="seat.effort"
            class="deb-effort-sel"
            aria-label="主攻思考力度"
          >
            <option v-for="e in effortsForRoute(seat.routeId)" :key="e.value" :value="e.value">
              {{ e.label }}（{{ e.timeout_seconds }}s）
            </option>
          </select>
          <button
            v-if="proposerSeats.length > 1"
            type="button"
            class="deb-mini-btn is-danger"
            title="移除该席位"
            @click="removeProposerSeat(idx)"
          >
            ✕
          </button>
        </div>
      </div>

      <!-- Seat Group 2 & 3: Cross-Examiner + Arbiter -->
      <div class="deb-seat-grid-2">
        <div class="deb-seat-section">
          <div class="deb-seat-head">
            <strong>② 红队交叉质询官（专门挑漏洞、提可证伪反问）</strong>
            <label class="deb-toggle"><input v-model="enableExaminer" type="checkbox" /> 启用</label>
          </div>
          <div v-if="enableExaminer" class="deb-seat-row is-compact">
            <select v-model="examinerSeat.platformId" aria-label="质询官平台" @change="onSeatPlatformChange(examinerSeat)">
              <option v-for="p in automaticPlatforms" :key="p.platform_id" :value="p.platform_id">
                {{ p.short_label || p.label }} ({{ (p.models || []).length }})
              </option>
            </select>
            <select v-model="examinerSeat.routeId" aria-label="质询官模型" @change="onSeatRouteChange(examinerSeat)">
              <option v-for="m in modelsForPlatform(examinerSeat.platformId)" :key="m.route_id" :value="m.route_id">
                {{ formatModelOption(m) }}
              </option>
            </select>
            <select
              v-if="effortsForRoute(examinerSeat.routeId).length"
              v-model="examinerSeat.effort"
              class="deb-effort-sel"
              aria-label="质询官思考力度"
            >
              <option v-for="e in effortsForRoute(examinerSeat.routeId)" :key="e.value" :value="e.value">
                {{ e.label }}
              </option>
            </select>
          </div>
        </div>

        <div class="deb-seat-section">
          <div class="deb-seat-head">
            <strong>③ 终审仲裁官（收束硬共识、提炼待你拍板项）</strong>
            <label class="deb-toggle"><input v-model="enableArbiter" type="checkbox" /> 启用</label>
          </div>
          <div v-if="enableArbiter" class="deb-seat-row is-compact">
            <select v-model="arbiterSeat.platformId" aria-label="仲裁官平台" @change="onSeatPlatformChange(arbiterSeat)">
              <option v-for="p in automaticPlatforms" :key="p.platform_id" :value="p.platform_id">
                {{ p.short_label || p.label }} ({{ (p.models || []).length }})
              </option>
            </select>
            <select v-model="arbiterSeat.routeId" aria-label="仲裁官模型" @change="onSeatRouteChange(arbiterSeat)">
              <option v-for="m in modelsForPlatform(arbiterSeat.platformId)" :key="m.route_id" :value="m.route_id">
                {{ formatModelOption(m) }}
              </option>
            </select>
            <select
              v-if="effortsForRoute(arbiterSeat.routeId).length"
              v-model="arbiterSeat.effort"
              class="deb-effort-sel"
              aria-label="仲裁官思考力度"
            >
              <option v-for="e in effortsForRoute(arbiterSeat.routeId)" :key="e.value" :value="e.value">
                {{ e.label }}
              </option>
            </select>
          </div>
        </div>
      </div>

      <!-- Pacing & Safety Controls -->
      <div class="deb-controls-row">
        <label class="deb-inline-field">
          <span>计划轮次</span>
          <select v-model.number="maxRounds">
            <option :value="1">1 轮（快速闭环）</option>
            <option :value="2">2 轮（提案 + 答辩）</option>
            <option :value="3">3 轮（深度研讨）</option>
            <option :value="5">5 轮（长程深研）</option>
          </select>
        </label>

        <label class="deb-inline-field">
          <span>人机停靠节奏</span>
          <select v-model.number="pauseEveryRounds">
            <option :value="1">每 1 轮停靠等我拍板（推荐）</option>
            <option :value="2">每 2 轮停靠</option>
            <option :value="0">全自动连续跑完（可随时暂停）</option>
          </select>
        </label>

        <label class="deb-toggle"><input v-model="autoVerifySpecs" type="checkbox" /> 自动抽取 Spec 上画布验真</label>
        <label class="deb-toggle"><input v-model="stopOnGo" type="checkbox" /> 达成 GO 自动收官</label>
      </div>

      <div class="deb-submit-bar">
        <button
          type="button"
          class="deb-launch-btn"
          :disabled="busyStart || !topicInput.trim() || !automaticPlatforms.length"
          @click="handleStartDebate"
        >
          {{ busyStart ? '正在组建委员会并启动后台推演…' : '▶ 启动多模型内部委员会研讨（后台异步运行）' }}
        </button>
      </div>
    </section>

    <!-- MODE B: ACTIVE / SELECTED DEBATE VIEW -->
    <template v-if="!showComposer && activeDebate">
      <!-- Live Status Banner -->
      <section class="deb-card deb-status-card" :class="`is-${activeDebate.status}`">
        <div class="deb-status-top">
          <div class="deb-status-title-wrap">
            <span class="deb-status-badge" :class="`is-${activeDebate.status}`">
              <i class="deb-dot" :class="`is-${activeDebate.status}`" aria-hidden="true"></i>
              {{ statusLabel(activeDebate.status) }}
            </span>
            <h3>{{ activeDebate.topic }}</h3>
          </div>
          <div class="deb-status-actions">
            <button
              v-if="isRunningStatus(activeDebate.status)"
              type="button"
              class="deb-btn"
              :disabled="busyAction"
              @click="handlePause(false)"
            >
              ⏸ 暂停并保断点
            </button>
            <button
              v-if="isRunningStatus(activeDebate.status)"
              type="button"
              class="deb-btn is-danger"
              :disabled="busyAction"
              @click="handlePause(true)"
            >
              ⏹ 终止
            </button>
            <button type="button" class="deb-btn" @click="refreshActiveDebate">↻ 刷新状态</button>
          </div>
        </div>

        <p class="deb-progress-line">
          <strong>当前进度：</strong>{{ activeDebate.progress || activeDebate.stop_reason || '就绪' }}
        </p>
        <p v-if="activeDebate.error" class="deb-err-inline">错误详情：{{ activeDebate.error }}</p>

        <div class="deb-metrics-strip">
          <span>轮次：<b>{{ activeDebate.completed_rounds || 0 }} / {{ activeDebate.max_rounds }}</b></span>
          <span>模型调用：<b>{{ activeDebate.model_calls || 0 }}</b> 次</span>
          <span>累计模型耗时：<b>{{ Number(activeDebate.total_elapsed_seconds || 0).toFixed(1) }}s</b></span>
          <span v-if="activeDebate.created_candidate_ids?.length">上画布候选：<b>{{ activeDebate.created_candidate_ids.length }}</b> 个</span>
          <span>席位：{{ formatSeatsSummary(activeDebate) }}</span>
        </div>
      </section>

      <!-- Distilled Consensus, Disputes & Owner Decision Prompts -->
      <section
        v-if="activeDebate.latest_consensus?.length || activeDebate.latest_disputes?.length || activeDebate.latest_owner_prompts?.length"
        class="deb-summary-grid"
      >
        <article v-if="activeDebate.latest_consensus?.length" class="deb-card deb-sum-box is-consensus">
          <h4>✓ 已收束共识（{{ activeDebate.latest_consensus.length }}）</h4>
          <ul class="deb-list">
            <li v-for="(cp, ci) in activeDebate.latest_consensus" :key="ci">
              <div class="deb-cons-item">
                <div>
                  <strong>{{ cp.title || `共识 #${ci + 1}` }}</strong>
                  <MathText :text="cp.statement || String(cp)" />
                </div>
                <button
                  type="button"
                  class="deb-mini-btn"
                  title="沉淀至 Phoenix 共识与禁区"
                  @click="promoteConsensus(cp)"
                >
                  ❖ 入库
                </button>
              </div>
            </li>
          </ul>
        </article>

        <article v-if="activeDebate.latest_disputes?.length" class="deb-card deb-sum-box is-dispute">
          <h4>⚡ 未决核心分歧（{{ activeDebate.latest_disputes.length }}）</h4>
          <ul class="deb-list">
            <li v-for="(dp, di) in activeDebate.latest_disputes" :key="di">
              <strong>{{ dp.topic || `分歧 #${di + 1}` }}</strong>
              <p v-if="dp.positions">{{ dp.positions }}</p>
              <p v-if="dp.what_resolves_it" class="deb-hint">破局检验：{{ dp.what_resolves_it }}</p>
            </li>
          </ul>
        </article>

        <article v-if="activeDebate.latest_owner_prompts?.length" class="deb-card deb-sum-box is-owner">
          <h4>🎙 待你拍板（{{ activeDebate.latest_owner_prompts.length }}）</h4>
          <ul class="deb-list">
            <li v-for="(op, oi) in activeDebate.latest_owner_prompts" :key="oi">
              <strong>{{ op.question }}</strong>
              <div v-if="op.options?.length" class="deb-opt-chips">
                <button
                  v-for="(opt, oidx) in op.options"
                  :key="oidx"
                  type="button"
                  class="deb-opt-chip"
                  title="点击填入下方主人裁决框"
                  @click="appendOwnerDecision(op.question, opt)"
                >
                  选用：{{ opt }}
                </button>
              </div>
              <p v-if="op.recommendation" class="deb-hint">委员会建议：{{ op.recommendation }}</p>
            </li>
          </ul>
        </article>
      </section>

      <!-- Debate Transcript Timeline -->
      <section class="deb-turns">
        <article
          v-for="t in activeDebate.turns || []"
          :key="t.turn_id"
          class="deb-turn"
          :class="[`is-${t.phase}`, { 'is-err': !!t.error }]"
        >
          <header class="deb-turn-head" @click="toggleTurn(t.turn_id)">
            <div class="deb-turn-left">
              <span class="deb-phase-badge" :class="`is-${t.phase}`">{{ phaseLabel(t.phase) }}</span>
              <span class="deb-round-tag">R{{ t.round_index }}</span>
              <strong>{{ t.speaker_label }}</strong>
              <span v-if="t.actual_model" class="deb-model-tag">
                {{ t.actual_model }}<template v-if="t.reasoning_effort_label"> · {{ t.reasoning_effort_label }}</template>
              </span>
            </div>
            <div class="deb-turn-right">
              <span v-if="t.verifier_result?.verdict" class="deb-verdict-pill" :class="`is-${String(t.verifier_result.verdict).toLowerCase()}`">
                {{ t.verifier_result.verdict }} ({{ t.verifier_result.score ?? '-' }})
              </span>
              <span v-if="t.math_audit?.equation_count" class="deb-math-pill">
                ∑{{ t.math_audit.equation_count }}
              </span>
              <span v-if="t.elapsed_seconds" class="deb-time-tag">{{ Number(t.elapsed_seconds).toFixed(1) }}s</span>
              <span class="deb-caret">{{ isTurnExpanded(t) ? '▾' : '▸' }}</span>
            </div>
          </header>

          <div v-if="isTurnExpanded(t)" class="deb-turn-body">
            <p v-if="t.error" class="deb-err-inline">{{ t.error }}</p>

            <!-- Proposal / Defense Structured Rendering -->
            <template v-if="t.phase === 'propose' || t.phase === 'defend'">
              <h4 v-if="t.structured?.headline" class="deb-turn-headline">{{ t.structured.headline }}</h4>
              <div class="deb-prose">
                <MathText :text="t.structured?.position_summary || t.raw_text || t.summary" />
              </div>

              <div v-if="t.structured?.key_equations?.length" class="deb-eq-row">
                <span v-for="(eq, ei) in t.structured.key_equations.slice(0, 4)" :key="ei" class="deb-eq-chip">
                  <MathText :latex="eq" :display="false" />
                </span>
              </div>

              <div v-if="t.structured?.rebuttals?.length" class="deb-subblock">
                <strong>逐条答辩：</strong>
                <ul>
                  <li v-for="(rb, ri) in t.structured.rebuttals" :key="ri">
                    <span class="deb-rb-tag">{{ rb.status || 'revised' }}</span>
                    <b>{{ rb.question_ref }}</b> — <MathText :text="rb.response || ''" />
                  </li>
                </ul>
              </div>

              <div v-if="t.structured?.conceded_dead_ends?.length" class="deb-subblock is-dead">
                <strong>本轮确认放弃的死路：</strong>
                {{ t.structured.conceded_dead_ends.join('；') }}
              </div>

              <div v-if="t.structured?.questions_for_peers?.length" class="deb-subblock">
                <strong>向其他模型的反问：</strong>
                <ul>
                  <li v-for="(pq, pi) in t.structured.questions_for_peers" :key="pi">
                    <MathText :text="String(pq)" />
                  </li>
                </ul>
              </div>

              <div v-if="t.verifier_result?.candidate_id" class="deb-cand-foot">
                <span>已自动入库并验证候选：<b>{{ t.verifier_result.candidate_name }}</b> → {{ t.verifier_result.verdict }}</span>
                <button
                  type="button"
                  class="deb-mini-btn"
                  @click="$emit('locate-candidate', t.verifier_result.candidate_id)"
                >
                  ⬡ 在画布中定位
                </button>
              </div>
            </template>

            <!-- Cross-Examination Rendering -->
            <template v-else-if="t.phase === 'cross_examine'">
              <div class="deb-prose">
                <MathText :text="t.structured?.critique_summary || t.raw_text || t.summary" />
              </div>
              <div v-if="t.structured?.questions?.length" class="deb-q-list">
                <div v-for="(q, qi) in t.structured.questions" :key="qi" class="deb-q-card" :class="`is-${q.severity || 'major'}`">
                  <div class="deb-q-head">
                    <span class="deb-sev-tag">{{ q.id || `Q${qi + 1}` }} · {{ q.severity || 'major' }}</span>
                    <span class="deb-q-target">→ {{ q.target_speaker || '全体' }}</span>
                  </div>
                  <div class="deb-q-txt"><MathText :text="q.question || ''" /></div>
                  <div v-if="q.falsification_test" class="deb-q-test">证伪门槛：{{ q.falsification_test }}</div>
                </div>
              </div>
            </template>

            <!-- Adjudication Rendering -->
            <template v-else-if="t.phase === 'adjudicate'">
              <div class="deb-prose">
                <MathText :text="t.structured?.round_summary || t.raw_text || t.summary" />
              </div>
              <p v-if="t.structured?.next_round_focus" class="deb-hint">
                <strong>下轮核心靶点：</strong>{{ t.structured.next_round_focus }}
              </p>
            </template>

            <!-- Owner Interjection Rendering -->
            <template v-else>
              <div class="deb-prose">
                <MathText :text="t.raw_text || t.summary" />
              </div>
            </template>
          </div>
        </article>
      </section>

      <!-- Owner Interjection & Resume Control Bar -->
      <section v-if="!isRunningStatus(activeDebate.status)" class="deb-card deb-resume-bar">
        <div class="deb-card-head">
          <strong>🎙 课题主人插话 / 拍板裁决并续跑</strong>
          <label class="deb-inline-field">
            <span>追加轮次</span>
            <select v-model.number="resumeExtraRounds">
              <option :value="0">按计划继续（若已满自动 +1 轮）</option>
              <option :value="1">+1 轮</option>
              <option :value="2">+2 轮</option>
              <option :value="3">+3 轮</option>
            </select>
          </label>
        </div>
        <textarea
          v-model="ownerInterjectionInput"
          rows="2"
          placeholder="输入你的方向裁决、新增硬边界、或对某位模型的追问（留空则直接让委员会继续下一轮答辩与收束）…"
        ></textarea>
        <div class="deb-resume-actions">
          <button
            type="button"
            class="deb-launch-btn"
            :disabled="busyAction"
            @click="handleResumeDebate"
          >
            {{ busyAction ? '正在注入指令并续跑…' : `▶ 注入并继续第 ${(activeDebate.completed_rounds || 0) + 1} 轮研讨` }}
          </button>
        </div>
      </section>
    </template>
  </section>
</template>

<script setup>
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import studioApi from '../studioApi.js'
import MathText from './MathText.vue'

const workspaceTheme = inject('workspaceTheme', ref('light'))
const isDark = computed(() => workspaceTheme.value === 'dark')

const props = defineProps({
  quest: { type: Object, default: null },
  routes: { type: Object, default: () => ({ primary_routes: [], alternate_routes: [], platforms: [] }) },
})

const emit = defineEmits(['updated', 'locate-candidate', 'promote-memory', 'debates-loaded'])

const debates = ref([])
const selectedDebateId = ref('')
const showComposer = ref(true)
const liveCatalog = ref(null)
const busyRefreshModels = ref(false)
const busyStart = ref(false)
const busyAction = ref(false)
const localError = ref('')
const localNotice = ref('')

const topicInput = ref('')
const maxRounds = ref(3)
const pauseEveryRounds = ref(1)
const autoVerifySpecs = ref(true)
const stopOnGo = ref(false)

let seatUid = 1
const userEditedSeats = ref(false)
const proposerSeats = ref([])
const enableExaminer = ref(true)
const examinerSeat = ref({ uid: 'examiner', platformId: '', routeId: '', effort: '' })
const enableArbiter = ref(true)
const arbiterSeat = ref({ uid: 'arbiter', platformId: '', routeId: '', effort: '' })

const ownerInterjectionInput = ref('')
const resumeExtraRounds = ref(0)
const collapsedTurns = ref(new Set())
let pollTimer = null

const automaticPlatforms = computed(() => {
  const src = liveCatalog.value?.platforms?.length
    ? liveCatalog.value.platforms
    : (props.routes?.platforms || [])
  return src
    .map((p) => ({
      ...p,
      models: (p.models || []).filter((m) => m.dispatch_mode !== 'manual_handoff' && m.enabled !== false),
    }))
    .filter((p) => p.available !== false && p.models.length > 0)
})

const allModelsById = computed(() => {
  const map = new Map()
  for (const p of automaticPlatforms.value) {
    for (const m of p.models || []) {
      map.set(m.route_id, m)
    }
  }
  return map
})

const liveModelsSummary = computed(() => {
  const count = allModelsById.value.size
  if (!count) return ''
  return `${automaticPlatforms.value.length} 个自动平台 · ${count} 个可用模型`
})

const activeDebate = computed(
  () => debates.value.find((d) => d.debate_id === selectedDebateId.value) || null,
)

function modelsForPlatform(platformId) {
  const p = automaticPlatforms.value.find((x) => x.platform_id === platformId)
  return p?.models || []
}

function effortsForRoute(routeId) {
  const m = allModelsById.value.get(routeId)
  return m?.reasoning_capabilities?.options || []
}

function defaultEffortForRoute(routeId, preferTier = 'high') {
  const opts = effortsForRoute(routeId)
  if (!opts.length) return ''
  const vals = opts.map((o) => o.value)
  if (vals.includes(preferTier)) return preferTier
  const def = allModelsById.value.get(routeId)?.reasoning_capabilities?.default_effort
  if (def && vals.includes(def)) return def
  return vals[vals.length - 1]
}

function makeSeat(platformObj, preferTier = 'high') {
  const models = platformObj?.models || []
  const routeId = platformObj?.default_route_id || models[0]?.route_id || ''
  return {
    uid: `seat_${seatUid++}`,
    platformId: platformObj?.platform_id || '',
    routeId,
    effort: defaultEffortForRoute(routeId, preferTier),
  }
}

function onSeatPlatformChange(seat) {
  userEditedSeats.value = true
  const models = modelsForPlatform(seat.platformId)
  seat.routeId = models[0]?.route_id || ''
  seat.effort = defaultEffortForRoute(seat.routeId, 'high')
}

function onSeatRouteChange(seat) {
  userEditedSeats.value = true
  seat.effort = defaultEffortForRoute(seat.routeId, 'high')
}

function initDefaultSeats({ upgradeFlagship = false } = {}) {
  const plats = automaticPlatforms.value
  if (!plats.length) return
  if (!proposerSeats.value.length || (upgradeFlagship && !userEditedSeats.value)) {
    // Pick 2 heterogeneous platforms by default (e.g. Codex GPT-6.3-Astra + Antigravity Gemini 4 Neon)
    const p1 = plats[0]
    const p2 = plats.length > 1 ? plats[1] : null
    proposerSeats.value = p2 ? [makeSeat(p1, 'xhigh'), makeSeat(p2, 'xhigh')] : [makeSeat(p1, 'xhigh')]
  }
  if (!examinerSeat.value.routeId || (upgradeFlagship && !userEditedSeats.value)) {
    const pEx = plats.length > 2 ? plats[2] : (plats.length > 1 ? plats[1] : plats[0])
    const s = makeSeat(pEx, 'high')
    examinerSeat.value = { ...examinerSeat.value, ...s, uid: 'examiner' }
  }
  if (!arbiterSeat.value.routeId || (upgradeFlagship && !userEditedSeats.value)) {
    const pArb = plats[0]
    const s = makeSeat(pArb, 'xhigh')
    arbiterSeat.value = { ...arbiterSeat.value, ...s, uid: 'arbiter' }
  }
}

function addProposerSeat() {
  if (proposerSeats.value.length >= 3 || !automaticPlatforms.value.length) return
  const used = new Set(proposerSeats.value.map((s) => s.platformId))
  const nextPlat = automaticPlatforms.value.find((p) => !used.has(p.platform_id)) || automaticPlatforms.value[0]
  proposerSeats.value.push(makeSeat(nextPlat, 'high'))
}

function removeProposerSeat(idx) {
  if (proposerSeats.value.length <= 1) return
  proposerSeats.value.splice(idx, 1)
}

function formatModelOption(m) {
  if (!m) return ''
  const disp = m.display_model || m.model_id || m.route_id
  return m.is_new ? `★ ${disp}（新）` : disp
}

function shortText(str, maxLen = 28) {
  const s = String(str || '').trim()
  return s.length > maxLen ? `${s.slice(0, maxLen)}…` : s
}

function statusLabel(st) {
  return {
    queued: '排队中',
    running: '研讨进行中',
    paused_for_owner: '停靠待拍板',
    paused: '已暂停（有断点）',
    completed: '已完结',
    cancelled: '已终止',
    failed: '中断',
  }[st] || st
}

function phaseLabel(ph) {
  return {
    propose: '🚀 并发提案',
    defend: '🛡 答辩修正',
    cross_examine: '⚔ 红队交叉质询',
    adjudicate: '⚖ 终审收束',
    owner_interjection: '🎙 主人裁决',
  }[ph] || ph
}

function isRunningStatus(st) {
  return st === 'queued' || st === 'running'
}

function formatSeatsSummary(deb) {
  const propsStr = (deb.proposers || []).map((p) => `${p.label}(${p.reasoning_effort_label || p.reasoning_effort})`).join(' + ')
  const parts = [`主攻: ${propsStr}`]
  if (deb.examiner) parts.push(`质询: ${deb.examiner.label}`)
  if (deb.arbiter) parts.push(`仲裁: ${deb.arbiter.label}`)
  return parts.join(' ｜ ')
}

function isTurnExpanded(t) {
  return !collapsedTurns.value.has(t.turn_id)
}

function toggleTurn(turnId) {
  const next = new Set(collapsedTurns.value)
  if (next.has(turnId)) next.delete(turnId)
  else next.add(turnId)
  collapsedTurns.value = next
}

function selectDebate(debateId) {
  selectedDebateId.value = debateId
  showComposer.value = false
  syncPolling()
}

function appendOwnerDecision(q, opt) {
  const line = `关于「${shortText(q, 24)}」我拍板采用：${opt}。`
  ownerInterjectionInput.value = ownerInterjectionInput.value
    ? `${ownerInterjectionInput.value}\n${line}`
    : line
}

function promoteConsensus(cp) {
  emit('promote-memory', {
    kind: 'finding',
    title: cp.title || '内部委员会研讨共识',
    summary: cp.statement || String(cp),
    conclusion: 'committee_debate_consensus',
  })
  localNotice.value = `已将「${cp.title || '共识'}」发送至 Phoenix 共识与禁区库。`
}

async function refreshLiveModels({ force = false } = {}) {
  if (busyRefreshModels.value) return
  if (typeof studioApi?.refreshModels !== 'function') return
  busyRefreshModels.value = true
  try {
    const res = force
      ? await studioApi.refreshModels()
      : await studioApi.liveModels({ refresh: false, allowNetwork: true })
    if (res?.platforms?.length) {
      liveCatalog.value = res
      initDefaultSeats({ upgradeFlagship: true })
      if (force) {
        localNotice.value = `已实时刷新 ${res.platform_count || res.platforms.length} 个平台、${res.total_available || 0} 个可用模型（0 Token）。`
      }
    }
  } catch (err) {
    if (force) localError.value = err?.message || '刷新可用模型失败'
  } finally {
    busyRefreshModels.value = false
  }
}

async function loadDebates() {
  if (!props.quest?.quest_id || typeof studioApi?.listDebates !== 'function') return
  try {
    const res = await studioApi.listDebates(props.quest.quest_id)
    debates.value = Array.isArray(res?.debates) ? res.debates : []
    emit('debates-loaded', debates.value.length)
    if (debates.value.length && !selectedDebateId.value && !showComposer.value) {
      selectedDebateId.value = debates.value[0].debate_id
    }
    syncPolling()
  } catch { /* non-blocking */ }
}

async function refreshActiveDebate() {
  if (!selectedDebateId.value || typeof studioApi?.getDebate !== 'function') return
  try {
    const res = await studioApi.getDebate(selectedDebateId.value)
    if (res?.debate) {
      const idx = debates.value.findIndex((d) => d.debate_id === res.debate.debate_id)
      if (idx >= 0) debates.value[idx] = res.debate
      else debates.value.unshift(res.debate)
      if (!isRunningStatus(res.debate.status)) {
        stopPolling()
        emit('updated')
      }
    }
  } catch { /* ignore transient poll errors */ }
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

function syncPolling() {
  stopPolling()
  if (activeDebate.value && isRunningStatus(activeDebate.value.status)) {
    pollTimer = setInterval(() => {
      refreshActiveDebate()
    }, 2500)
  }
}

function seatPayload(seat) {
  const m = allModelsById.value.get(seat.routeId)
  return {
    route_id: seat.routeId,
    platform_id: seat.platformId,
    label: m?.display_model || seat.routeId,
    reasoning_effort: seat.effort || null,
  }
}

async function handleStartDebate() {
  if (!props.quest?.quest_id || !topicInput.value.trim()) return
  localError.value = ''
  localNotice.value = ''
  busyStart.value = true
  try {
    const res = await studioApi.startDebate(props.quest.quest_id, {
      topic: topicInput.value.trim(),
      proposers: proposerSeats.value.filter((s) => s.routeId).map(seatPayload),
      examiner: enableExaminer.value && examinerSeat.value.routeId ? seatPayload(examinerSeat.value) : null,
      arbiter: enableArbiter.value && arbiterSeat.value.routeId ? seatPayload(arbiterSeat.value) : null,
      max_rounds: maxRounds.value,
      pause_every_rounds: pauseEveryRounds.value,
      auto_verify_specs: autoVerifySpecs.value,
      stop_on_go: stopOnGo.value,
    })
    if (res?.debate) {
      debates.value.unshift(res.debate)
      selectedDebateId.value = res.debate.debate_id
      showComposer.value = false
      emit('debates-loaded', debates.value.length)
      localNotice.value = '内部科研委员会研讨已在后台启动，每完成一棒自动保存断点，可随时离开或暂停插话。'
      syncPolling()
    }
  } catch (err) {
    localError.value = err?.message || '启动内部委员会研讨失败'
  } finally {
    busyStart.value = false
  }
}

async function handlePause(cancel = false) {
  if (!activeDebate.value) return
  busyAction.value = true
  localError.value = ''
  try {
    const res = await studioApi.pauseDebate(activeDebate.value.debate_id, { cancel })
    if (res?.debate) {
      const idx = debates.value.findIndex((d) => d.debate_id === res.debate.debate_id)
      if (idx >= 0) debates.value[idx] = res.debate
      localNotice.value = cancel ? '已请求终止本场研讨。' : '已请求暂停并保存断点。'
    }
  } catch (err) {
    localError.value = err?.message || '操作失败'
  } finally {
    busyAction.value = false
  }
}

async function handleResumeDebate() {
  if (!activeDebate.value) return
  busyAction.value = true
  localError.value = ''
  localNotice.value = ''
  try {
    const res = await studioApi.resumeDebate(activeDebate.value.debate_id, {
      owner_note: ownerInterjectionInput.value.trim(),
      additional_rounds: resumeExtraRounds.value,
      resume: true,
    })
    if (res?.debate) {
      const idx = debates.value.findIndex((d) => d.debate_id === res.debate.debate_id)
      if (idx >= 0) debates.value[idx] = res.debate
      ownerInterjectionInput.value = ''
      resumeExtraRounds.value = 0
      localNotice.value = '已注入指令并恢复后台多模型研讨！'
      syncPolling()
    }
  } catch (err) {
    localError.value = err?.message || '续跑失败'
  } finally {
    busyAction.value = false
  }
}

watch(automaticPlatforms, () => initDefaultSeats(), { immediate: true })
watch(
  () => props.quest?.quest_id,
  (qid) => {
    if (qid) {
      selectedDebateId.value = ''
      loadDebates()
    }
  },
  { immediate: true },
)

onMounted(() => {
  refreshLiveModels({ force: false })
})

onBeforeUnmount(() => {
  stopPolling()
})
</script>

<style scoped>
.deb-root {
  --d-bg: #f8fafc;
  --d-surface: #ffffff;
  --d-surface-alt: #f1f5f9;
  --d-ink: #0f172a;
  --d-muted: #475569;
  --d-border: #e2e8f0;
  --d-accent: #0284c7;
  --d-accent-soft: rgba(2, 132, 199, 0.1);
  --d-ok: #059669;
  --d-ok-soft: rgba(5, 150, 105, 0.12);
  --d-warn: #d97706;
  --d-warn-soft: rgba(217, 119, 6, 0.12);
  --d-bad: #dc2626;
  --d-bad-soft: rgba(220, 38, 38, 0.12);
  --d-owner: #7c3aed;
  --d-owner-soft: rgba(124, 58, 237, 0.12);
  padding: 20px 24px 36px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  color: var(--d-ink);
  max-width: 1280px;
  margin: 0 auto;
  width: 100%;
  box-sizing: border-box;
}

.deb-root.is-dark {
  --d-bg: #0b1220;
  --d-surface: #111b2e;
  --d-surface-alt: #18243b;
  --d-ink: #e2e8f0;
  --d-muted: #94a3b8;
  --d-border: #253451;
  --d-accent: #38bdf8;
  --d-accent-soft: rgba(56, 189, 248, 0.16);
  --d-ok: #34d399;
  --d-ok-soft: rgba(52, 211, 153, 0.15);
  --d-warn: #fbbf24;
  --d-warn-soft: rgba(251, 191, 36, 0.16);
  --d-bad: #f87171;
  --d-bad-soft: rgba(248, 113, 113, 0.16);
  --d-owner: #c084fc;
  --d-owner-soft: rgba(192, 132, 252, 0.16);
}

.deb-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
  flex-wrap: wrap;
}

.deb-kicker {
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 0.08em;
  color: var(--d-accent);
}

.deb-header h2 {
  margin: 2px 0 4px;
  font-size: 20px;
}

.deb-sub {
  margin: 0;
  font-size: 12.5px;
  color: var(--d-muted);
}

.deb-head-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.deb-btn,
.deb-mini-btn {
  border: 1px solid var(--d-border);
  background: var(--d-surface);
  color: var(--d-ink);
  border-radius: 8px;
  padding: 6px 11px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.deb-mini-btn {
  padding: 3px 8px;
  font-size: 11px;
}

.deb-btn.is-primary {
  background: var(--d-accent);
  border-color: var(--d-accent);
  color: #fff;
}

.deb-root.is-dark .deb-btn.is-primary {
  color: #06101c;
}

.deb-btn.is-danger,
.deb-mini-btn.is-danger {
  color: var(--d-bad);
  border-color: color-mix(in srgb, var(--d-bad) 45%, var(--d-border));
}

.deb-alerts {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.deb-alert {
  margin: 0;
  padding: 8px 12px;
  border-radius: 9px;
  font-size: 12.5px;
}

.deb-alert.is-err {
  background: var(--d-bad-soft);
  color: var(--d-bad);
}

.deb-alert.is-ok {
  background: var(--d-ok-soft);
  color: var(--d-ok);
}

.deb-strip {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.deb-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 10px;
  border-radius: 999px;
  border: 1px solid var(--d-border);
  background: var(--d-surface);
  color: var(--d-ink);
  font-size: 12px;
  cursor: pointer;
}

.deb-pill.is-active {
  border-color: var(--d-accent);
  background: var(--d-accent-soft);
}

.deb-pill-meta {
  font-size: 11px;
  color: var(--d-muted);
}

.deb-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--d-muted);
  display: inline-block;
}

.deb-dot.is-running,
.deb-dot.is-queued {
  background: var(--d-ok);
  box-shadow: 0 0 0 3px var(--d-ok-soft);
}

.deb-dot.is-paused_for_owner,
.deb-dot.is-paused {
  background: var(--d-warn);
}

.deb-dot.is-completed {
  background: var(--d-accent);
}

.deb-dot.is-failed,
.deb-dot.is-cancelled {
  background: var(--d-bad);
}

.deb-card {
  background: var(--d-surface);
  border: 1px solid var(--d-border);
  border-radius: 14px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.deb-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.deb-card-head h3 {
  margin: 0;
  font-size: 15px;
}

.deb-meta-chip {
  font-size: 11.5px;
  color: var(--d-accent);
  background: var(--d-accent-soft);
  padding: 3px 9px;
  border-radius: 999px;
  font-weight: 600;
}

.deb-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
}

.deb-field textarea,
.deb-resume-bar textarea {
  width: 100%;
  box-sizing: border-box;
  border-radius: 10px;
  border: 1px solid var(--d-border);
  background: var(--d-surface-alt);
  color: var(--d-ink);
  padding: 9px 11px;
  font-size: 13px;
  font-family: inherit;
  resize: vertical;
}

.deb-seat-section {
  background: var(--d-surface-alt);
  border: 1px solid var(--d-border);
  border-radius: 11px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.deb-seat-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.deb-seat-grid-2 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 10px;
}

.deb-seat-row {
  display: grid;
  grid-template-columns: 62px minmax(140px, 1fr) minmax(160px, 1.15fr) minmax(110px, 0.8fr) auto;
  gap: 7px;
  align-items: center;
}

.deb-seat-row.is-compact {
  grid-template-columns: minmax(125px, 1fr) minmax(140px, 1.15fr) minmax(90px, 0.75fr);
}

.deb-seat-row select,
.deb-inline-field select {
  height: 32px;
  border-radius: 8px;
  border: 1px solid var(--d-border);
  background: var(--d-surface);
  color: var(--d-ink);
  padding: 0 8px;
  font-size: 12px;
  min-width: 0;
}

.deb-seat-tag {
  font-size: 11px;
  font-weight: 700;
  color: var(--d-accent);
}

.deb-controls-row {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.deb-inline-field {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--d-muted);
}

.deb-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--d-muted);
  cursor: pointer;
}

.deb-launch-btn {
  width: 100%;
  padding: 10px 16px;
  border-radius: 10px;
  border: none;
  background: linear-gradient(135deg, #0284c7, #0d9488);
  color: #fff;
  font-size: 13.5px;
  font-weight: 700;
  cursor: pointer;
}

.deb-launch-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.deb-status-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}

.deb-status-title-wrap {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.deb-status-title-wrap h3 {
  margin: 0;
  font-size: 15.5px;
}

.deb-status-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  width: fit-content;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 700;
  background: var(--d-surface-alt);
}

.deb-status-badge.is-running,
.deb-status-badge.is-queued {
  background: var(--d-ok-soft);
  color: var(--d-ok);
}

.deb-status-badge.is-paused_for_owner,
.deb-status-badge.is-paused {
  background: var(--d-warn-soft);
  color: var(--d-warn);
}

.deb-status-actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.deb-progress-line {
  margin: 0;
  font-size: 12.5px;
  color: var(--d-ink);
}

.deb-err-inline {
  margin: 0;
  color: var(--d-bad);
  font-size: 12px;
}

.deb-metrics-strip {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  font-size: 11.5px;
  color: var(--d-muted);
}

.deb-summary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
  gap: 12px;
}

.deb-sum-box h4 {
  margin: 0;
  font-size: 13px;
}

.deb-sum-box.is-consensus {
  border-color: color-mix(in srgb, var(--d-ok) 40%, var(--d-border));
}

.deb-sum-box.is-dispute {
  border-color: color-mix(in srgb, var(--d-warn) 40%, var(--d-border));
}

.deb-sum-box.is-owner {
  border-color: color-mix(in srgb, var(--d-owner) 45%, var(--d-border));
}

.deb-list {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 12px;
}

.deb-cons-item {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}

.deb-opt-chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 4px;
}

.deb-opt-chip {
  border: 1px solid var(--d-owner);
  background: var(--d-owner-soft);
  color: var(--d-owner);
  border-radius: 999px;
  padding: 2px 9px;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.deb-hint {
  margin: 3px 0 0;
  font-size: 11.5px;
  color: var(--d-muted);
}

.deb-turns {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.deb-turn {
  background: var(--d-surface);
  border: 1px solid var(--d-border);
  border-left: 4px solid var(--d-accent);
  border-radius: 12px;
  overflow: hidden;
}

.deb-turn.is-cross_examine {
  border-left-color: var(--d-warn);
}

.deb-turn.is-adjudicate {
  border-left-color: var(--d-ok);
}

.deb-turn.is-owner_interjection {
  border-left-color: var(--d-owner);
}

.deb-turn-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  cursor: pointer;
  background: var(--d-surface-alt);
  flex-wrap: wrap;
}

.deb-turn-left,
.deb-turn-right {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
  font-size: 12.5px;
}

.deb-phase-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--d-accent-soft);
  color: var(--d-accent);
}

.deb-phase-badge.is-cross_examine {
  background: var(--d-warn-soft);
  color: var(--d-warn);
}

.deb-phase-badge.is-adjudicate {
  background: var(--d-ok-soft);
  color: var(--d-ok);
}

.deb-phase-badge.is-owner_interjection {
  background: var(--d-owner-soft);
  color: var(--d-owner);
}

.deb-round-tag,
.deb-model-tag,
.deb-time-tag,
.deb-math-pill {
  font-size: 11px;
  color: var(--d-muted);
}

.deb-verdict-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--d-surface);
  border: 1px solid var(--d-border);
}

.deb-verdict-pill.is-go {
  background: var(--d-ok-soft);
  color: var(--d-ok);
  border-color: transparent;
}

.deb-verdict-pill.is-fail_closed {
  background: var(--d-bad-soft);
  color: var(--d-bad);
  border-color: transparent;
}

.deb-turn-body {
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 9px;
  font-size: 13px;
  line-height: 1.6;
}

.deb-turn-headline {
  margin: 0;
  font-size: 14px;
}

.deb-eq-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.deb-eq-chip {
  padding: 3px 9px;
  border-radius: 7px;
  background: var(--d-surface-alt);
  border: 1px solid var(--d-border);
}

.deb-subblock {
  font-size: 12px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--d-surface-alt);
}

.deb-subblock.is-dead {
  background: var(--d-bad-soft);
  color: var(--d-bad);
}

.deb-rb-tag {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--d-accent-soft);
  color: var(--d-accent);
  margin-right: 5px;
}

.deb-q-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.deb-q-card {
  padding: 9px 11px;
  border-radius: 9px;
  background: var(--d-surface-alt);
  border-left: 3px solid var(--d-warn);
  font-size: 12.5px;
}

.deb-q-card.is-critical {
  border-left-color: var(--d-bad);
}

.deb-q-head {
  display: flex;
  gap: 8px;
  font-size: 11px;
  font-weight: 700;
  color: var(--d-warn);
  margin-bottom: 3px;
}

.deb-q-card.is-critical .deb-q-head {
  color: var(--d-bad);
}

.deb-q-test {
  margin-top: 4px;
  font-size: 11.5px;
  color: var(--d-muted);
}

.deb-cand-foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px dashed var(--d-border);
  font-size: 12px;
}
</style>
