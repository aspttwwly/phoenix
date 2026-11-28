<template>
  <section class="sieve-instrument" aria-label="物理粒子筛选流道">
    <div class="sieve-bar">
      <div class="sieve-title-wrap">
        <span class="sieve-tag">
          <i class="sieve-tag-dot" :class="{ 'is-running': isRunning && !reduceMotion }" aria-hidden="true"></i>
          CHAMBER // 筛选流道
        </span>
        <span class="sieve-sub">点左侧发射源选模型 · 点光束或晶体看证伪 · 菱形节点 = 筛网通过点</span>
      </div>
      <div class="sieve-counters">
        <span v-if="hasOosGate" class="cnt cnt--audit" :title="`当前标尺 v3 拟合窗外复核（审计方：${auditorNamesText}）`">
          v3 标尺 · {{ auditorNamesText }}
        </span>
        <span v-if="hasJevV2" class="cnt cnt--jev" title="动态入库预检哨兵（JEV v2 校准）">JEV v2 哨兵</span>
        <span class="cnt cnt--go">{{ counts.go }} GO</span>
        <span v-if="counts.re > 0" class="cnt cnt--re">{{ counts.re }} 复估</span>
        <span class="cnt cnt--no">{{ counts.no }} 无增量</span>
        <span class="cnt cnt--fail">{{ counts.fail }} 红线淘汰</span>
      </div>
    </div>

    <div class="sieve-canvas-wrap">
      <svg :viewBox="`0 0 ${W} ${H}`" class="sieve-svg" role="img" aria-label="多模型候选穿透红线筛网轨迹图">
        <defs>
          <pattern id="sieve-light-grid" width="36" height="36" patternUnits="userSpaceOnUse">
            <path d="M 36 0 L 0 0 0 36" fill="none" stroke="#dbddd4" stroke-width="0.9" />
          </pattern>
          <radialGradient id="sieve-paper-glow" cx="48%" cy="46%" r="58%">
            <stop offset="0%" stop-color="#f6f7f2" stop-opacity="0.72" />
            <stop offset="100%" stop-color="#eaeaea" stop-opacity="0" />
          </radialGradient>
          <linearGradient id="sieve-scan-veil" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stop-color="#7eb316" stop-opacity="0" />
            <stop offset="65%" stop-color="#7eb316" stop-opacity="0.08" />
            <stop offset="96%" stop-color="#4c7e0a" stop-opacity="0.22" />
            <stop offset="100%" stop-color="#4c7e0a" stop-opacity="0" />
          </linearGradient>
          <filter id="sieve-card-shadow" x="-8%" y="-12%" width="118%" height="136%">
            <feDropShadow dx="0" dy="2.5" stdDeviation="2.8" flood-color="#1e241b" flood-opacity="0.09" />
          </filter>
          <filter id="sieve-spark-glow" x="-80%" y="-80%" width="260%" height="260%">
            <feGaussianBlur stdDeviation="2.4" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
          <linearGradient id="sieve-pool-bg" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#f5f8ee" />
            <stop offset="100%" stop-color="#e9eee0" />
          </linearGradient>
          <linearGradient id="sieve-crystal-sheen" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="#ffffff" />
            <stop offset="100%" stop-color="#f4f9e8" />
          </linearGradient>
        </defs>

        <!-- Seamless Page Background Grid + Soft Optical Bench Illumination -->
        <rect :width="W" :height="H" fill="url(#sieve-light-grid)" />
        <rect :width="W" :height="H" fill="url(#sieve-paper-glow)" />

        <!-- Precision Optical Bench Corner Registration Brackets -->
        <g stroke="#a6aba0" stroke-width="1.15" fill="none" opacity="0.72">
          <path d="M 6 16 L 6 6 L 16 6" />
          <path :d="`M ${W - 16} 6 L ${W - 6} 6 L ${W - 6} 16`" />
          <path :d="`M 6 ${H - 16} L 6 ${H - 6} L 16 ${H - 6}`" />
          <path :d="`M ${W - 16} ${H - 6} L ${W - 6} ${H - 6} L ${W - 6} ${H - 16}`" />
        </g>

        <!-- Sweeping Optical Gate Scanner Curtain -->
        <g v-if="!reduceMotion && tracks.length" pointer-events="none">
          <rect
            x="180"
            y="32"
            width="72"
            :height="H - 44"
            fill="url(#sieve-scan-veil)"
            :class="isRunning ? 'sieve-scan-fast' : 'sieve-scan-slow'"
          />
        </g>

        <!-- Vertical Hard-Constraint Gate Barriers -->
        <g v-for="gate in gateColumns" :key="gate.index">
          <line
            :x1="gate.x"
            y1="34"
            :x2="gate.x"
            :y2="H - 14"
            :stroke="gate.hasCrash ? '#c93b32' : gate.isOos ? '#1b5fb5' : '#aeb3a6'"
            :stroke-width="gate.hasCrash || gate.isOos ? 1.75 : 1.15"
            stroke-dasharray="4 4"
            :class="{ 'gate-alert-line': gate.hasCrash && !reduceMotion }"
          />
          <rect
            :x="gate.x - 56"
            y="6"
            width="112"
            height="22"
            rx="11"
            :fill="gate.hasCrash ? '#fdecea' : gate.isOos ? '#e7effa' : '#f6f7f2'"
            :stroke="gate.hasCrash ? '#d98a84' : gate.isOos ? '#6c98cf' : '#c2c7bc'"
            stroke-width="1"
          />
          <text
            :x="gate.x"
            y="21"
            text-anchor="middle"
            font-size="11"
            :fill="gate.hasCrash ? '#9f231b' : gate.isOos ? '#16457d' : '#363c33'"
            font-weight="700"
          >
            {{ gate.label }}
          </text>
        </g>

        <!-- Right Crystal Chamber Backdrop -->
        <rect
          :x="POOL_X - 12"
          y="28"
          :width="W - POOL_X"
          :height="H - 40"
          rx="9"
          fill="url(#sieve-pool-bg)"
          stroke="#96a687"
          stroke-width="1.2"
          stroke-dasharray="4 3"
        />
        <text :x="POOL_X" y="20" font-size="11.5" fill="#2e5610" font-weight="700" class="mono">
          精选晶体池 ({{ shortlistedTracks.length }})
        </text>

        <!-- Left Dynamic Model Nodes (Active, Probation & Historical Retired) -->
        <g
          v-for="em in emitters"
          :key="em.key"
          class="svg-hit emitter-node"
          :opacity="em.status === 'retired' ? 0.72 : 1"
          @mouseenter="hoveredEmitterKey = em.key"
          @mouseleave="hoveredEmitterKey = ''"
          @click="handleEmitterClick(em.routeId)"
        >
          <rect
            x="14"
            :y="em.y - 22"
            width="144"
            height="44"
            rx="7"
            :fill="activeRouteId && activeRouteId === em.routeId ? em.tint : (hoveredEmitterKey === em.key ? '#ffffff' : (em.status === 'retired' ? '#f2f3ee' : '#fafaf6'))"
            :stroke="activeRouteId && activeRouteId === em.routeId || hoveredEmitterKey === em.key ? em.color : (em.hasTrails ? em.border : '#c4c7bd')"
            :stroke-width="activeRouteId && activeRouteId === em.routeId ? 1.9 : 1.15"
            :stroke-dasharray="em.status === 'retired' ? '4 3' : 'none'"
            filter="url(#sieve-card-shadow)"
          />
          <!-- Left color accent strip -->
          <rect
            x="14"
            :y="em.y - 22"
            width="4.5"
            height="44"
            rx="2.2"
            :fill="em.color"
          />
          <!-- Emitter optical port socket on right edge -->
          <circle cx="158" :cy="em.y" r="3" :fill="em.hasTrails || (activeRouteId && activeRouteId === em.routeId) ? em.color : '#c0c4b9'" stroke="#fafaf6" stroke-width="1.2" />
          <!-- Radar pulse ring on active or running emitter -->
          <circle
            v-if="!reduceMotion && em.status !== 'retired' && ((activeRouteId && activeRouteId === em.routeId) || (isRunning && !em.isAuditOnly))"
            cx="29"
            :cy="em.y"
            r="4.5"
            fill="none"
            :stroke="em.color"
            stroke-width="1.4"
            class="emitter-sonar"
          />
          <circle
            cx="29"
            :cy="em.y"
            r="4.5"
            :fill="em.color"
          />
          <text x="41" :y="em.y - 3" font-size="11.5" fill="#181c17" font-weight="700">{{ em.shortName }}</text>
          <text x="41" :y="em.y + 12" font-size="10" :fill="em.status === 'probation' ? '#9a5a04' : '#5e645a'">{{ em.roleTag }}</text>
        </g>

        <!-- Dynamic Calibration Rails from Any Auditor Model into Gate 5 (v3 Out-of-Fit Audit) -->
        <g
          v-for="rail in auditRails"
          :key="rail.key"
          pointer-events="none"
          :opacity="hoveredEmitterKey === rail.key ? 1 : 0.72"
        >
          <path
            :d="rail.pathD"
            fill="none"
            :stroke="rail.color"
            :stroke-width="hoveredEmitterKey === rail.key ? 2.6 : 1.7"
            stroke-dasharray="6 4"
            stroke-linecap="round"
          />
          <polygon
            :points="`${rail.endX},${rail.endY - 5} ${rail.endX + 5},${rail.endY} ${rail.endX},${rail.endY + 5} ${rail.endX - 5},${rail.endY}`"
            :fill="rail.color"
            stroke="#ffffff"
            stroke-width="1.3"
          />
          <text
            :x="rail.endX - 10"
            :y="rail.endY - 8"
            text-anchor="end"
            font-size="10.5"
            :fill="rail.color"
            font-weight="700"
            paint-order="stroke"
            stroke="#eaeaea"
            stroke-width="4"
            stroke-linejoin="round"
          >
            {{ rail.label }}
          </text>
        </g>

        <!-- Empty state guide -->
        <g v-if="!tracks.length">
          <text :x="W / 2 + 20" :y="H / 2 - 4" text-anchor="middle" font-size="14" fill="#3a4138" font-weight="600">
            流道待机中 · 点击左侧模型源或下方「启动多轮发散-证伪」发射提案粒子
          </text>
          <text :x="W / 2 + 20" :y="H / 2 + 18" text-anchor="middle" font-size="12" fill="#686e64">
            每条候选都将穿越全部红线筛网，穿透者进入右侧晶体池，失败者精准标定撞击点
          </text>
        </g>

        <!-- Candidate Beams, Gate Refraction Diamonds, Comet Particles & Crystals -->
        <g
          v-for="tr in tracks"
          :key="tr.id"
          class="svg-hit"
          :opacity="hoveredId && hoveredId !== tr.id && selectedCandidateId !== tr.id ? 0.26 : 1"
          @mouseenter="hoveredId = tr.id"
          @mouseleave="hoveredId = ''"
          @click="handleCandidateClick(tr.id)"
        >
          <!-- Soft luminous halo rail behind active / passed beams -->
          <path
            v-if="tr.passedPool || selectedCandidateId === tr.id || hoveredId === tr.id"
            :d="tr.pathD"
            fill="none"
            :stroke="tr.stroke"
            :stroke-width="selectedCandidateId === tr.id || hoveredId === tr.id ? 9.5 : 6"
            :stroke-opacity="selectedCandidateId === tr.id || hoveredId === tr.id ? 0.22 : 0.11"
            stroke-linecap="round"
          />

          <!-- Core beam path -->
          <path
            :d="tr.pathD"
            fill="none"
            :stroke="tr.stroke"
            :stroke-width="selectedCandidateId === tr.id ? 3.3 : tr.passedPool ? 2.4 : 1.9"
            :stroke-dasharray="tr.dashed ? '6 4' : 'none'"
            stroke-linecap="round"
          />

          <!-- Animated flow shimmer dash on passed beams -->
          <path
            v-if="tr.passedPool && !reduceMotion"
            :d="tr.pathD"
            fill="none"
            stroke="#ffffff"
            stroke-width="1.6"
            stroke-opacity="0.78"
            stroke-dasharray="10 46"
            stroke-linecap="round"
            :class="isRunning ? 'beam-glint-fast' : 'beam-glint'"
          />

          <!-- Gate Refraction Diamond Nodes (exact pass-through points on each gate) -->
          <g v-if="tr.passedPool">
            <template v-for="(node, nIdx) in tr.gateNodes" :key="`gn-${nIdx}`">
              <circle
                v-if="node.blocked"
                :cx="node.x"
                :cy="node.y"
                r="4.6"
                fill="#fdf3e6"
                stroke="#c27416"
                stroke-width="1.6"
              />
              <polygon
                v-else
                :points="`${node.x},${node.y - 4.2} ${node.x + 4.2},${node.y} ${node.x},${node.y + 4.2} ${node.x - 4.2},${node.y}`"
                :fill="selectedCandidateId === tr.id || hoveredId === tr.id || node.oosPass ? tr.stroke : '#ffffff'"
                :stroke="tr.stroke"
                stroke-width="1.35"
              />
            </template>
          </g>

          <!-- Multi-Stage Photon Comet Packets along passed trajectories -->
          <template v-if="tr.passedPool && !reduceMotion">
            <circle r="4.1" :fill="tr.stroke" filter="url(#sieve-spark-glow)">
              <animateMotion
                :path="tr.pathD"
                :dur="isRunning ? '1.7s' : '3.3s'"
                :begin="`${tr.particleDelay}s`"
                repeatCount="indefinite"
              />
            </circle>
            <circle r="2.2" fill="#ffffff" opacity="0.96">
              <animateMotion
                :path="tr.pathD"
                :dur="isRunning ? '1.7s' : '3.3s'"
                :begin="`${tr.particleDelay}s`"
                repeatCount="indefinite"
              />
            </circle>
            <circle r="2.7" :fill="tr.stroke" opacity="0.58">
              <animateMotion
                :path="tr.pathD"
                :dur="isRunning ? '1.7s' : '3.3s'"
                :begin="`${(tr.particleDelay + 0.08).toFixed(2)}s`"
                repeatCount="indefinite"
              />
            </circle>
            <circle r="1.7" :fill="tr.stroke" opacity="0.32">
              <animateMotion
                :path="tr.pathD"
                :dur="isRunning ? '1.7s' : '3.3s'"
                :begin="`${(tr.particleDelay + 0.16).toFixed(2)}s`"
                repeatCount="indefinite"
              />
            </circle>
            <!-- Second staggered photon packet -->
            <circle r="2.9" :fill="tr.stroke" opacity="0.78">
              <animateMotion
                :path="tr.pathD"
                :dur="isRunning ? '1.7s' : '3.3s'"
                :begin="`${(tr.particleDelay + 1.65).toFixed(2)}s`"
                repeatCount="indefinite"
              />
            </circle>
            <!-- On-click instant test pulse burst -->
            <circle
              v-if="burstTrackId === tr.id && burstKey > 0"
              :key="`burst-${tr.id}-${burstKey}`"
              r="5.5"
              fill="#c4e817"
              stroke="#27470b"
              stroke-width="1"
              filter="url(#sieve-spark-glow)"
            >
              <animateMotion :path="tr.pathD" dur="0.72s" begin="0s" fill="freeze" />
              <animate attributeName="opacity" values="1;1;0" keyTimes="0;0.82;1" dur="0.72s" fill="freeze" />
            </circle>
          </template>

          <!-- Passed / Shortlisted Crystal Card on Right -->
          <template v-if="tr.passedPool">
            <!-- Data-driven Breathing Beacon Aura for worthy advancement candidates (T1/T2/T3) -->
            <rect
              v-if="tr.advancementTier"
              :x="POOL_X - 3"
              :y="tr.endY - 29"
              :width="W - POOL_X - 14"
              height="58"
              rx="9.5"
              fill="none"
              :stroke="tr.advancementTier === 'active_go' ? '#36941b' : '#2563eb'"
              stroke-width="2.2"
              :class="{ 'sieve-beacon-aura': !reduceMotion }"
            />
            <rect
              :x="POOL_X"
              :y="tr.endY - 26"
              :width="W - POOL_X - 20"
              height="52"
              rx="7"
              :fill="selectedCandidateId === tr.id ? 'url(#sieve-crystal-sheen)' : '#ffffff'"
              :stroke="tr.stroke"
              :stroke-width="selectedCandidateId === tr.id ? 2.1 : (tr.advancementTier ? 1.7 : 1.25)"
              filter="url(#sieve-card-shadow)"
            />
            <rect
              :x="POOL_X"
              :y="tr.endY - 26"
              width="4.5"
              height="52"
              rx="2.2"
              :fill="tr.stroke"
            />
            <!-- Receiver dock dot + pulsing halo -->
            <circle
              v-if="tr.advancementTier && !reduceMotion"
              :cx="POOL_X"
              :cy="tr.endY"
              r="7.5"
              fill="none"
              :stroke="tr.advancementTier === 'active_go' ? '#d4a11a' : '#2563eb'"
              stroke-width="1.6"
              class="sieve-beacon-pulse"
            />
            <circle :cx="POOL_X" :cy="tr.endY" r="3.2" :fill="tr.stroke" stroke="#ffffff" stroke-width="1.2" />
            <text :x="POOL_X + 11" :y="tr.endY - 8" font-size="11" :fill="tr.stroke" font-weight="700" class="mono">
              {{ tr.verdict }} · {{ tr.scoreText }}{{ tr.advancementBadge }}{{ tr.shadowRole ? (tr.shadowRole === 'primary' ? ' ★影子主线' : ' ★影子挑战') : (tr.selectedForDelivery ? ' ★' : '') }}
            </text>
            <text :x="POOL_X + 11" :y="tr.endY + 8" font-size="12" fill="#171b16" font-weight="700">
              {{ tr.shortTitle }}
            </text>
            <text :x="POOL_X + 11" :y="tr.endY + 21" font-size="10.5" fill="#4f574c" class="mono">
              {{ tr.metricHint }}
            </text>
          </template>

          <!-- Crashed / Eliminated Impact Marker at Exact Failed Gate -->
          <template v-else>
            <circle
              v-if="tr.verdict === 'FAIL_CLOSED' && !reduceMotion"
              :cx="tr.endX"
              :cy="tr.endY"
              r="9"
              fill="none"
              stroke="#c93b32"
              stroke-width="1.5"
              class="crash-pulse-ring"
            />
            <circle
              :cx="tr.endX"
              :cy="tr.endY"
              r="9.2"
              :fill="tr.verdict === 'FAIL_CLOSED' ? '#fdecea' : '#f4f5f0'"
              :stroke="tr.stroke"
              :stroke-width="selectedCandidateId === tr.id ? 2.4 : 1.7"
            />
            <text
              :x="tr.endX"
              :y="tr.endY + 4"
              text-anchor="middle"
              font-size="11"
              :fill="tr.stroke"
              font-weight="700"
            >
              {{ tr.verdict === 'FAIL_CLOSED' ? '✕' : '•' }}
            </text>
            <text
              :x="tr.failedGate >= 2 ? tr.endX - 14 : tr.endX + 14"
              :y="tr.endY + 4"
              :text-anchor="tr.failedGate >= 2 ? 'end' : 'start'"
              font-size="11"
              :fill="tr.verdict === 'FAIL_CLOSED' ? '#9f231b' : '#4f5750'"
              :font-weight="selectedCandidateId === tr.id ? 700 : 600"
              paint-order="stroke"
              stroke="#eaeaea"
              stroke-width="4.5"
              stroke-linejoin="round"
            >
              {{ tr.crashLabel }}
            </text>
          </template>
        </g>
      </svg>
    </div>

    <!-- Bottom Legend + Live Optical Telemetry Readout -->
    <div class="sieve-footer">
      <div class="sieve-legend">
        <span v-for="em in emitters" :key="`leg-${em.key}`">
          <i :style="{ background: em.color }"></i>{{ em.shortName }}<template v-if="em.status === 'retired'"> (退役)</template>
        </span>
        <span class="sieve-legend-sep">|</span>
        <span><i style="background:#c93b32"></i>撞红线淘汰</span>
        <span v-if="hasOosGate"><i style="background:#c27416"></i>未过窗外复核</span>
        <span><i style="background:#767d75"></i>无增量记入记忆</span>
        <span><i class="sieve-leg-beacon"></i>呼吸光环=值得继续推进</span>
      </div>
      <div class="sieve-telemetry" aria-live="polite">
        <span class="sieve-tel-badge">TELEMETRY</span>
        <span class="sieve-tel-text">{{ liveTelemetryText }}</span>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, inject, ref } from 'vue'
import { candidateModelHaystack, candidateModelKey, resolveModelStyle, roleLabelZh, statusLabelZh } from '../studioModelPalette.js'

const props = defineProps({
  quest: { type: Object, required: true },
  candidates: { type: Array, default: () => [] },
  shadowTracks: { type: Array, default: () => [] },
  modelGovernance: { type: Object, default: null },
  selectedCandidateId: { type: String, default: '' },
  activeRouteId: { type: String, default: '' },
  isRunning: { type: Boolean, default: false },
})
const emit = defineEmits(['select-candidate', 'select-route'])

const reduceMotion = inject('workspaceReduceMotion', ref(false))
const hoveredId = ref('')
const hoveredEmitterKey = ref('')
const burstTrackId = ref('')
const burstKey = ref(0)

const hasOosGate = computed(() => props.candidates.some((c) => c.evaluation?.oos_validation?.status === 'ok'))
const hasJevV2 = computed(() => props.candidates.some((c) => c.jev_sentinel?.sentinel_version === 'v2_calibrated'))

const W = computed(() => (hasOosGate.value ? 1140 : 1080))
const POOL_X = computed(() => (hasOosGate.value ? 842 : 782))
const gateXs = computed(() => (hasOosGate.value ? [232, 344, 456, 568, 696] : [268, 398, 528, 658]))

const defaultGatesByDomain = {
  strategy: ['① 因果截断检验', '② 参数敏感防错', '③ 两段止盈约束', '④ 成本与期望'],
  network: ['① 全网连通性', '② N-1 容错', '③ 安全域隔离', '④ 延迟与成本'],
  math: ['① 语法安全', '② 边界扫描', '③ 零数值反例', '④ 余量门槛'],
  learning: ['① 跨界来源', '② 结构同构', '③ 失效边界', '④ 迁移反例'],
}

const counts = computed(() => {
  const c = { go: 0, re: 0, no: 0, fail: 0 }
  for (const item of props.candidates) {
    if (item.verdict === 'GO') c.go += 1
    else if (item.verdict === 'RE_ESTIMATE') c.re += 1
    else if (item.verdict === 'FAIL_CLOSED') c.fail += 1
    else c.no += 1
  }
  return c
})

const shortlistedTracks = computed(() => props.candidates.filter((c) => ['GO', 'RE_ESTIMATE'].includes(c.verdict)))
const failedTracks = computed(() => props.candidates.filter((c) => !['GO', 'RE_ESTIMATE'].includes(c.verdict)))

const rawModelNodes = computed(() => {
  const govModels = props.modelGovernance?.models
  if (Array.isArray(govModels) && govModels.length) {
    // Include active/probation non-sentinel models + any historical/retired model with quest activity
    const filtered = govModels.filter((m) => {
      if (m.dispatch_mode === 'sentinel_api') return false
      return m.has_quest_activity || m.status !== 'retired'
    })
    if (filtered.length) {
      return filtered.map((m) => {
        const st = resolveModelStyle(`${m.display_name} ${m.model_key}`)
        const roles = m.observed_roles?.length ? m.observed_roles : (m.assigned_roles || [])
        const primaryRole = roleLabelZh(roles[0] || 'diverge')
        const statusSuffix = m.status === 'retired' ? ' · 退役' : m.status === 'probation' ? ' · 观察' : ''
        const isAuditOnly = roles.includes('audit') && (m.metrics?.candidates_total || 0) === 0
        return {
          key: m.model_key,
          routeId: m.route_id || '',
          shortName: truncateVisual(m.display_name, 10.5),
          fullName: m.display_name,
          roleTag: `${primaryRole}${statusSuffix}`,
          color: m.color || st.color,
          border: st.border,
          tint: st.tint,
          status: m.status || 'active',
          isAuditOnly,
          isAuditor: roles.includes('audit') && (m.metrics?.audit_actions || 0) > 0,
          snapshots: m.snapshots || [],
          driftAlerts: m.drift_alerts || [],
          hasTrails: (m.metrics?.candidates_total || 0) > 0 || (m.metrics?.audit_actions || 0) > 0,
        }
      })
    }
  }
  // Fallback: synthesize dynamically from candidates' provenance
  const seen = new Map()
  for (const c of props.candidates) {
    const key = candidateModelKey(c)
    if (seen.has(key)) continue
    const hay = candidateModelHaystack(c)
    const st = resolveModelStyle(hay)
    const label = String(c.provenance?.route_label || c.provenance?.source_label || c.provenance?.actual_model || key).split('·')[0].trim()
    seen.set(key, {
      key,
      routeId: c.provenance?.route_id || '',
      shortName: truncateVisual(label, 10.5),
      fullName: label,
      roleTag: st.shortRole,
      color: st.color,
      border: st.border,
      tint: st.tint,
      status: 'active',
      isAuditOnly: false,
      isAuditor: false,
      snapshots: [],
      driftAlerts: [],
      hasTrails: true,
    })
  }
  if (!seen.size) {
    const st = resolveModelStyle('default')
    seen.set('default', { key: 'default', routeId: '', shortName: '待接入模型', fullName: '待接入模型', roleTag: '任意路线', ...st, status: 'active', isAuditOnly: false, isAuditor: false, snapshots: [], driftAlerts: [], hasTrails: false })
  }
  return [...seen.values()]
})

const H = computed(() => {
  const rightNeeded = Math.max(4, shortlistedTracks.value.length) * 60 + 58
  const leftNeeded = Math.max(4, rawModelNodes.value.length) * 62 + 76
  const failNeeded = failedTracks.value.length * 38 + 165
  return Math.max(306, rightNeeded, leftNeeded, failNeeded)
})

const emitters = computed(() => {
  const list = rawModelNodes.value
  const topPad = 66
  const usable = Math.max(180, H.value - 132)
  const step = usable / Math.max(1, list.length - 1)
  return list.map((item, idx) => ({
    ...item,
    y: list.length === 1 ? Math.round(H.value / 2) : Math.round(topPad + idx * step),
  }))
})

const matchEmitter = (cand) => {
  const key = candidateModelKey(cand)
  const exact = emitters.value.find((e) => e.key === key || (e.routeId && e.routeId === cand.provenance?.route_id))
  if (exact) return exact
  const hay = candidateModelHaystack(cand).toLowerCase()
  const fam = resolveModelStyle(hay).key
  return emitters.value.find((e) => resolveModelStyle(`${e.fullName} ${e.key}`).key === fam) || emitters.value[0]
}

const auditRails = computed(() => {
  if (!hasOosGate.value) return []
  const auditors = emitters.value.filter((e) => e.isAuditor && e.isAuditOnly)
  const endX = gateXs.value[4]
  return auditors.map((em, idx) => {
    const startX = 158
    const startY = em.y
    const endY = H.value - 24 - idx * 24
    return {
      key: em.key,
      name: em.shortName,
      color: em.color,
      endX,
      endY,
      label: `${em.shortName} · v3 标尺审计`,
      pathD: `M ${startX} ${startY} C ${startX + 180} ${startY}, ${endX - 180} ${endY}, ${endX} ${endY}`,
    }
  })
})

const auditorNamesText = computed(() => {
  const auditors = emitters.value.filter((e) => e.isAuditor).map((e) => e.shortName)
  return auditors.length ? `${auditors.join(' / ')} 审计` : '拟合窗外审计'
})

const truncateVisual = (text, maxUnits) => {
  const s = String(text || '').trim()
  let units = 0
  let out = ''
  for (const ch of s) {
    const w = ch.charCodeAt(0) > 127 ? 1 : 0.56
    if (units + w > maxUnits) return `${out.replace(/[：:·\s(（]+$/, '')}…`
    units += w
    out += ch
  }
  return out
}

const cleanGateName = (raw) => {
  const stripped = String(raw || '').replace(/\s*[（(][^）)]*[）)]?$/g, '').trim()
  return truncateVisual(stripped || raw, 7.6)
}

const gateLabels = computed(() => {
  const sample = props.candidates.find((c) => c.evaluation?.checks?.length)
  if (sample) {
    const names = [
      ...(sample.evaluation.checks || []).map((x) => x.name),
      ...(sample.evaluation.gates || []).map((x) => x.name),
    ]
    if (names.length >= 4) {
      const base4 = names.slice(0, 4).map((n, i) => `${['①', '②', '③', '④'][i]} ${cleanGateName(n)}`)
      if (hasOosGate.value) {
        return [...base4, '⑤ 拟合窗外复核']
      }
      return base4
    }
  }
  const fallback = defaultGatesByDomain[props.quest?.domain] || defaultGatesByDomain.strategy
  return hasOosGate.value ? [...fallback, '⑤ 拟合窗外复核'] : fallback
})

const findFailedGateIndex = (cand) => {
  const ev = cand.evaluation
  if (!ev) return 0
  const checks = ev.checks || []
  const gates = ev.gates || []
  for (let i = 0; i < checks.length; i += 1) {
    if (!checks[i].passed) return Math.min(3, i)
  }
  if (hasOosGate.value && ev.oos_validation?.status === 'ok' && !ev.oos_validation.passed) {
    return 4
  }
  for (let j = 0; j < gates.length; j += 1) {
    if (!gates[j].passed) return Math.min(gateXs.value.length - 1, checks.length + j)
  }
  return gateXs.value.length - 1
}

const fmtShortMoney = (v) => {
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  const sign = n >= 0 ? '+' : '-'
  const abs = Math.abs(n)
  return abs >= 1000 ? `${sign}${(abs / 1000).toFixed(1)}k` : `${sign}${Math.round(abs)}`
}

const compactMetricHint = (cand) => {
  const ev = cand.evaluation
  if (!ev) return '待验证'
  const oos = ev.oos_validation
  if (oos && oos.status === 'ok') {
    const rob = cand.robustness_audit?.label || ''
    const jev = cand.jev_sentinel?.status === 'ok' ? (cand.jev_sentinel.verdict_tag === 'PASS' ? 'JEV✓' : 'JEV!') : ''
    return [`窗外 ${fmtShortMoney(oos.stress_1_5x_net_pnl)}`, rob, jev].filter(Boolean).join(' · ')
  }
  const inc = ev.increment || {}
  const m = ev.metrics || {}
  if (ev.verifier_id === 'walk_forward_v1') {
    const ddPct = `${((m.max_drawdown || 0) * 100).toFixed(1)}%`
    return `72月 ${fmtShortMoney(m.stress_1_5x_net_pnl)} · DD ${ddPct} · ${m.positive_years || 0}/${m.total_years || 0}正年`
  }
  if (typeof inc.net_pnl === 'number') {
    const sign = inc.net_pnl >= 0 ? '+' : ''
    return `Δ净利 ${sign}${inc.net_pnl} · 胜率 ${Math.round((m.win_rate || 0) * 100)}%`
  }
  if (typeof m.worst_latency_ms === 'number') {
    return `${m.worst_latency_ms}ms · 成本 ${m.total_cost}`
  }
  if (typeof m.tested_points === 'number') {
    return `${m.tested_points}点零反例`
  }
  return truncateVisual(cand.cross_domain_lens || cand.provenance?.route_label || '', 15)
}

// Compute exact Y on cubic Bezier at a given X (binary search over t in [0,1])
const cubicBezierYAtX = (x0, y0, cx1, cy1, cx2, cy2, x3, y3, targetX) => {
  let lo = 0
  let hi = 1
  for (let step = 0; step < 14; step += 1) {
    const t = (lo + hi) / 2
    const u = 1 - t
    const x = u * u * u * x0 + 3 * u * u * t * cx1 + 3 * u * t * t * cx2 + t * t * t * x3
    if (x < targetX) lo = t
    else hi = t
  }
  const t = (lo + hi) / 2
  const u = 1 - t
  return Math.round(u * u * u * y0 + 3 * u * u * t * cy1 + 3 * u * t * t * cy2 + t * t * t * y3)
}

const shadowRoleById = computed(() => {
  const map = {}
  for (const track of props.shadowTracks || []) {
    if (track?.status !== 'active') continue
    for (const e of track.entries || []) {
      if (e?.candidate_id && !map[e.candidate_id]) map[e.candidate_id] = e.role || 'tracked'
    }
  }
  return map
})

const tracks = computed(() => {
  const emitterByKey = Object.fromEntries(emitters.value.map((e) => [e.key, e]))
  const passList = shortlistedTracks.value
  const failList = failedTracks.value
  const result = []

  passList.forEach((cand, idx) => {
    const em = emitterByKey[matchEmitter(cand).key] || emitters.value[0]
    const startX = 158
    const startY = em.y + (idx % 3 - 1) * 5
    const endX = POOL_X.value
    const endY = Math.round(64 + idx * 60)
    const cx1 = 340
    const cx2 = hasOosGate.value ? 645 : 602
    const oos = cand.evaluation?.oos_validation
    const oosChecked = oos && oos.status === 'ok'
    const oosPassed = !oosChecked || !!oos.passed
    const gateNodes = gateXs.value.map((gx, gIdx) => ({
      x: gx,
      y: cubicBezierYAtX(startX, startY, cx1, startY, cx2, endY, endX, endY, gx),
      blocked: hasOosGate.value && gIdx === 4 && !oosPassed,
      oosPass: hasOosGate.value && gIdx === 4 && oosChecked && oosPassed,
    }))
    const ho = cand.evaluation?.holdout_validation
    const main15 = Number(cand.evaluation?.metrics?.stress_1_5x_net_pnl ?? cand.evaluation?.metrics?.net_pnl ?? 0)
    const hoOk = ho && ho.status === 'ok'
    let advancementTier = ''
    let advancementBadge = ''
    if (cand.verdict === 'GO' || shadowRoleById.value[cand.candidate_id]) {
      advancementTier = 'active_go'
      advancementBadge = ' ✦主力'
    } else if (cand.verdict === 'RE_ESTIMATE') {
      const vid = cand.evaluation?.verifier_id || ''
      const m = cand.evaluation?.metrics || {}
      if (vid === 'walk_forward_v1') {
        if (main15 > 0 && Number(m.max_drawdown || 1) <= 0.22 && (Number(m.excess_vs_511260 || 0) > 0 || Number(m.positive_years || 0) >= 4)) {
          advancementTier = 'priority_refine'
          advancementBadge = ' ✦值得攻关'
        }
      } else if (hoOk && Number(ho.stress_1_5x_net_pnl || 0) > 0 && main15 > 0 && (Number(ho.net_pnl_ex_top1 || 0) > 0 || Number(ho.max_drawdown || 1) <= 0.12)) {
        advancementTier = 'priority_refine'
        advancementBadge = ' ✦值得攻关'
      } else if (!hoOk && oosChecked && oosPassed && cand.robustness_audit?.label === 'ROBUST') {
        advancementTier = 'priority_refine'
        advancementBadge = ' ✦稳健候选'
      }
    }
    result.push({
      id: cand.candidate_id,
      fullName: cand.name,
      verdict: cand.verdict,
      scoreText: Number(cand.score || 0).toFixed(1),
      shortTitle: truncateVisual(cand.name, 20.5),
      metricHint: compactMetricHint(cand),
      selectedForDelivery: !!cand.selected_for_delivery,
      shadowRole: shadowRoleById.value[cand.candidate_id] || '',
      advancementTier,
      advancementBadge,
      passedPool: true,
      oosChecked,
      oosPassed,
      robustLabel: cand.robustness_audit?.label || '',
      dashed: false,
      stroke: cand.verdict === 'GO' ? em.color : '#1b5fb5',
      endX,
      endY,
      gateNodes,
      particleDelay: Number(((idx * 0.65) % 2.4).toFixed(2)),
      pathD: `M ${startX} ${startY} C ${cx1} ${startY}, ${cx2} ${endY}, ${endX} ${endY}`,
      failedGate: -1,
    })
  })

  const failStartY = Math.max(150, H.value - failList.length * 38 - 18)
  failList.forEach((cand, idx) => {
    const em = emitterByKey[matchEmitter(cand).key] || emitters.value[0]
    const gateIdx = findFailedGateIndex(cand)
    const startX = 158
    const startY = em.y + 6
    const endX = gateXs.value[gateIdx]
    const endY = Math.min(H.value - 26, Math.round(failStartY + idx * 36))
    const cx1 = startX + (endX - startX) * 0.45
    const cx2 = startX + (endX - startX) * 0.78
    const shortName = truncateVisual(cand.name, 11.5)
    const reasonHint = cand.verdict === 'FAIL_CLOSED' ? '撞红线' : '无增量'
    result.push({
      id: cand.candidate_id,
      fullName: cand.name,
      verdict: cand.verdict,
      scoreText: Number(cand.score || 0).toFixed(1),
      passedPool: false,
      dashed: cand.verdict !== 'FAIL_CLOSED',
      stroke: cand.verdict === 'FAIL_CLOSED' ? '#c93b32' : '#767d75',
      endX,
      endY,
      gateNodes: [],
      particleDelay: 0,
      pathD: `M ${startX} ${startY} C ${cx1} ${startY + 24}, ${cx2} ${endY - 8}, ${endX - 6} ${endY}`,
      crashLabel: `${shortName} · ${reasonHint}`,
      failedGate: gateIdx,
    })
  })
  return result
})

const gateColumns = computed(() => {
  const crashedIndices = new Set(tracks.value.filter((t) => t.verdict === 'FAIL_CLOSED').map((t) => t.failedGate))
  return gateLabels.value.map((label, index) => ({
    index,
    label,
    x: gateXs.value[index],
    hasCrash: crashedIndices.has(index),
    isOos: hasOosGate.value && index === 4,
  }))
})

const liveTelemetryText = computed(() => {
  const focusId = hoveredId.value || props.selectedCandidateId
  const tr = tracks.value.find((t) => t.id === focusId)
  if (tr) {
    if (tr.passedPool) {
      const gateText = tr.oosChecked
        ? (tr.oosPassed ? '5/5 含拟合窗外全穿透' : '4/5 通过 · 未过拟合窗外复核')
        : '4/4 红线全穿透'
      return `${truncateVisual(tr.fullName, 20)} · ${tr.verdict} (${tr.scoreText}) · ${gateText} · ${tr.metricHint}`
    }
    const gateName = gateLabels.value[tr.failedGate] || '验证门槛'
    return `${truncateVisual(tr.fullName, 20)} · 止步于 ${gateName}（${tr.verdict}）`
  }
  const em = emitters.value.find((e) => e.key === hoveredEmitterKey.value)
  if (em) {
    const snap = em.snapshots?.length ? ` · 时点 ${em.snapshots[0]}` : ''
    const alert = em.driftAlerts?.length ? ` · ⚠ ${em.driftAlerts[0]}` : ''
    return `${em.fullName}（${statusLabelZh(em.status)}）· ${em.roleTag}${snap}${alert}`
  }
  const oosPassCount = tracks.value.filter((t) => t.passedPool && t.oosChecked && t.oosPassed).length
  const oosNote = hasOosGate.value ? ` · 其中 ${oosPassCount} 条通过拟合窗外复核` : ''
  return `流道就绪 · ${shortlistedTracks.value.length} 条进入晶体池${oosNote} · ${failedTracks.value.length} 条红线淘汰`
})

const triggerPulse = (trackId) => {
  if (!trackId || reduceMotion.value) return
  burstTrackId.value = trackId
  burstKey.value += 1
}

const handleCandidateClick = (id) => {
  triggerPulse(id)
  emit('select-candidate', id)
}

const handleEmitterClick = (routeId) => {
  if (!routeId) return
  const match = tracks.value.find((t) => t.passedPool && matchEmitter(props.candidates.find((c) => c.candidate_id === t.id) || {}).routeId === routeId)
  if (match) triggerPulse(match.id)
  emit('select-route', routeId)
}
</script>

<style scoped>
.sieve-instrument {
  background: var(--bg);
  border: 1px solid var(--panel-border);
  border-radius: 0 0 10px 10px;
  color: var(--ink);
  padding: 12px 14px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.65), 0 10px 26px -18px rgba(24, 28, 22, 0.24);
}
.sieve-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid #d1d4ca;
}
.sieve-title-wrap { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.sieve-tag {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font: 11.5px var(--mono);
  font-weight: 700;
  color: #364b0d;
  background: #e4ecce;
  border: 1px solid #b6c889;
  border-radius: 5px;
  padding: 2px 9px;
  letter-spacing: .05em;
}
.sieve-tag-dot { width: 6px; height: 6px; border-radius: 50%; background: #4c7e0a; display: inline-block; }
.sieve-tag-dot.is-running { animation: sieveDotBlink 0.9s ease-in-out infinite; }
@keyframes sieveDotBlink { 0%, 100% { opacity: 1; transform: scale(1); } 50% { opacity: 0.35; transform: scale(1.35); } }

.sieve-sub { font-size: 12px; color: var(--ink-soft); }
.sieve-counters { display: flex; flex-wrap: wrap; gap: 6px; font: 11.5px var(--mono); }
.cnt { padding: 2px 9px; border: 1px solid; border-radius: 999px; font-weight: 600; }
.cnt--go { background: #e3f4ea; border-color: #6ab58d; color: #165b39; }
.cnt--re { background: #e5effa; border-color: #77a3d6; color: #184f8e; }
.cnt--no { background: #f2f3ed; border-color: #b9bdb2; color: #545b52; }
.cnt--fail { background: #fdebe9; border-color: #dc8a84; color: #9e261e; }
.cnt--audit { background: #eef2fa; border-color: #88a4cc; color: #1d3f72; }
.cnt--jev { background: #f5f0e2; border-color: #cbb275; color: #6e4e08; }

.sieve-canvas-wrap { width: 100%; overflow-x: auto; }
.sieve-svg { display: block; width: 100%; min-width: 720px; height: auto; }
.svg-hit { cursor: pointer; transition: opacity 180ms ease; }
.mono { font-family: var(--mono); }

.sieve-scan-slow { animation: sieveSweep 7.5s ease-in-out infinite; }
.sieve-scan-fast { animation: sieveSweep 2.6s ease-in-out infinite; }
@keyframes sieveSweep {
  0% { transform: translateX(0); opacity: 0; }
  12% { opacity: 1; }
  88% { opacity: 1; }
  100% { transform: translateX(528px); opacity: 0; }
}

.emitter-sonar {
  transform-box: fill-box;
  transform-origin: center;
  animation: sieveSonar 2.6s ease-out infinite;
}
.crash-pulse-ring {
  transform-box: fill-box;
  transform-origin: center;
  animation: sieveCrashPulse 2.4s ease-out infinite;
}
.beam-glint { animation: sieveDashFlow 2.2s linear infinite; }
.beam-glint-fast { animation: sieveDashFlow 1.05s linear infinite; }
.gate-alert-line { animation: sieveGatePulse 3s ease-in-out infinite; }

@keyframes sieveSonar {
  0% { transform: scale(1); opacity: 0.78; }
  100% { transform: scale(2.8); opacity: 0; }
}
@keyframes sieveCrashPulse {
  0% { transform: scale(1); opacity: 0.75; }
  100% { transform: scale(2.25); opacity: 0; }
}
@keyframes sieveDashFlow {
  from { stroke-dashoffset: 56; }
  to { stroke-dashoffset: 0; }
}
@keyframes sieveGatePulse {
  0%, 100% { stroke-opacity: 0.95; }
  50% { stroke-opacity: 0.45; }
}
.sieve-beacon-aura {
  animation: sieveBeaconBreath 2.6s ease-in-out infinite;
}
.sieve-beacon-pulse {
  transform-box: fill-box;
  transform-origin: center;
  animation: sieveBeaconRing 2.6s ease-in-out infinite;
}
@keyframes sieveBeaconBreath {
  0%, 100% { stroke-opacity: 0.22; stroke-width: 1.6; }
  50% { stroke-opacity: 0.78; stroke-width: 3.1; }
}
@keyframes sieveBeaconRing {
  0%, 100% { stroke-opacity: 0.25; transform: scale(0.85); }
  50% { stroke-opacity: 0.85; transform: scale(1.22); }
}
.sieve-leg-beacon { background: #36941b; box-shadow: 0 0 0 2px rgba(212, 161, 26, 0.45); }

.sieve-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
  padding-top: 7px;
  border-top: 1px solid #d1d4ca;
}
.sieve-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 11px;
  font-size: 11.5px;
  color: var(--ink-soft);
}
.sieve-legend span { display: inline-flex; align-items: center; gap: 5px; }
.sieve-legend i { display: inline-block; width: 8px; height: 8px; border-radius: 50%; }
.sieve-legend-sep { color: #b7bbb0; }

.sieve-telemetry {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 2px 9px 2px 5px;
  background: rgba(250, 250, 246, 0.9);
  border: 1px solid #c9cdc2;
  border-radius: 999px;
  font-size: 11.5px;
  color: var(--ink);
  max-width: 100%;
}
.sieve-tel-badge {
  font: 10px var(--mono);
  font-weight: 700;
  color: #364b0d;
  background: #e4ecce;
  border-radius: 999px;
  padding: 1px 6px;
}
.sieve-tel-text { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 440px; }
</style>
