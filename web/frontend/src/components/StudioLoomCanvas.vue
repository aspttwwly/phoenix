<template>
  <section class="loom-instrument" aria-label="跨界同构织机">
    <div class="loom-bar">
      <div class="loom-title-wrap">
        <span class="loom-tag">ISOMORPHIC LOOM // 跨界同构织机</span>
        <span class="loom-sub">悬停任意学科或候选点亮跨界血统连线 · 绿枝存活 · 红虚线剪枝避坑 · 金卡沉淀可迁移规律</span>
      </div>
      <div class="loom-counts">
        <span class="lcnt lcnt--gold">✦ {{ knowledgeCards.length }} 知识晶体</span>
        <span class="lcnt lcnt--ok">{{ liveBranches.length }} 有效支路</span>
        <span class="lcnt lcnt--fail">{{ failureCount }} 避坑边界</span>
      </div>
    </div>

    <div class="loom-canvas-wrap">
      <svg :viewBox="`0 0 ${W} ${H}`" class="loom-svg" role="img" aria-label="源学科、候选演化树与跨界知识晶体同构图">
        <defs>
          <pattern id="loom-dot-bg" width="24" height="24" patternUnits="userSpaceOnUse">
            <circle cx="12" cy="12" r="1" fill="#c9ccc2" />
          </pattern>
          <radialGradient id="loom-paper-glow" cx="50%" cy="50%" r="58%">
            <stop offset="0%" stop-color="#f7f7f2" stop-opacity="0.72" />
            <stop offset="100%" stop-color="#eaeaea" stop-opacity="0" />
          </radialGradient>
          <filter id="loom-card-shadow" x="-8%" y="-12%" width="118%" height="136%">
            <feDropShadow dx="0" dy="2.5" stdDeviation="2.6" flood-color="#1e241b" flood-opacity="0.09" />
          </filter>
          <linearGradient id="loom-bridge-fill" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="#fffef8" />
            <stop offset="100%" stop-color="#fbf2d3" />
          </linearGradient>
          <linearGradient id="loom-gold-card" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="#fffdf4" />
            <stop offset="100%" stop-color="#f7e9bd" />
          </linearGradient>
          <linearGradient id="loom-gold-shimmer" x1="-100%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stop-color="#ffffff" stop-opacity="0" />
            <stop offset="50%" stop-color="#fff9db" stop-opacity="0.72" />
            <stop offset="100%" stop-color="#ffffff" stop-opacity="0" />
            <animate v-if="!reduceMotion" attributeName="x1" values="-120%;220%" dur="4.6s" repeatCount="indefinite" />
            <animate v-if="!reduceMotion" attributeName="x2" values="-20%;320%" dur="4.6s" repeatCount="indefinite" />
          </linearGradient>
        </defs>

        <!-- Seamless Page Background with Subtle Editorial Dots + Paper Light -->
        <rect :width="W" :height="H" fill="url(#loom-dot-bg)" />
        <rect :width="W" :height="H" fill="url(#loom-paper-glow)" />

        <!-- Precision Corner Registration Brackets -->
        <g stroke="#a6aba0" stroke-width="1.15" fill="none" opacity="0.7">
          <path d="M 6 16 L 6 6 L 16 6" />
          <path :d="`M ${W - 16} 6 L ${W - 6} 6 L ${W - 6} 16`" />
          <path :d="`M 6 ${H - 16} L 6 ${H - 6} L 16 ${H - 6}`" />
          <path :d="`M ${W - 16} ${H - 6} L ${W - 6} ${H - 6} L ${W - 6} ${H - 16}`" />
        </g>

        <!-- Column Headers -->
        <text x="20" y="20" font-size="11.5" fill="#464d44" font-weight="700">跨界源学科星座</text>
        <text x="412" y="20" font-size="11.5" fill="#464d44" font-weight="700">课题演化支路与剪枝</text>
        <text x="688" y="20" font-size="11.5" fill="#8b5d04" font-weight="700">金色知识晶体</text>

        <!-- Soft Highlight Underlay Aura on Focused Threads -->
        <path
          v-for="edge in threads"
          :key="`aura-${edge.id}`"
          v-show="isEdgeHighlighted(edge)"
          :d="edge.d"
          fill="none"
          :stroke="edge.color"
          stroke-width="8.5"
          stroke-opacity="0.2"
          stroke-linecap="round"
        />

        <!-- Cross-domain Silk Threads -->
        <path
          v-for="edge in threads"
          :key="edge.id"
          :d="edge.d"
          fill="none"
          :stroke="edge.color"
          :stroke-width="isEdgeHighlighted(edge) ? 2.8 : 1.75"
          :stroke-dasharray="edge.dashed ? '5 4' : 'none'"
          :opacity="focusKey ? (isEdgeHighlighted(edge) ? 1 : 0.14) : (edge.dashed ? 0.72 : 0.86)"
          stroke-linecap="round"
        />

        <!-- Traveling Silk Sparks on Active Isomorphic Threads -->
        <template v-if="!reduceMotion">
          <g v-for="(edge, idx) in liveThreads" :key="`spark-${edge.id}`" :opacity="focusKey && !isEdgeHighlighted(edge) ? 0.14 : 0.94">
            <circle r="3.3" :fill="edge.color">
              <animateMotion
                :path="edge.d"
                :dur="`${(3.4 + (idx % 3) * 0.65).toFixed(1)}s`"
                :begin="`${(idx * 0.52).toFixed(2)}s`"
                repeatCount="indefinite"
              />
            </circle>
            <circle r="1.6" fill="#ffffff">
              <animateMotion
                :path="edge.d"
                :dur="`${(3.4 + (idx % 3) * 0.65).toFixed(1)}s`"
                :begin="`${(idx * 0.52).toFixed(2)}s`"
                repeatCount="indefinite"
              />
            </circle>
          </g>
        </template>

        <!-- Center Isomorphic Examiner Bridge with Subtle Rotating Gyro Rings -->
        <g>
          <circle
            cx="306"
            :cy="H / 2"
            r="52"
            fill="none"
            stroke="#c28c14"
            stroke-width="1"
            stroke-opacity="0.22"
            stroke-dasharray="4 6"
            :class="{ 'loom-gyro-cw': !reduceMotion }"
          />
          <circle
            cx="306"
            :cy="H / 2"
            r="41"
            fill="none"
            stroke="#157a4c"
            stroke-width="1"
            stroke-opacity="0.18"
            stroke-dasharray="2 7"
            :class="{ 'loom-gyro-ccw': !reduceMotion }"
          />
          <rect
            x="236"
            :y="H / 2 - 36"
            width="140"
            height="72"
            rx="10"
            fill="none"
            stroke="#c59116"
            stroke-width="1.25"
            stroke-opacity="0.38"
            :class="{ 'loom-bridge-halo': !reduceMotion }"
          />
          <rect
            x="242"
            :y="H / 2 - 30"
            width="128"
            height="60"
            rx="8"
            fill="url(#loom-bridge-fill)"
            stroke="#c28c14"
            stroke-width="1.5"
            stroke-dasharray="5 3"
            filter="url(#loom-card-shadow)"
          />
          <text x="306" :y="H / 2 - 6" text-anchor="middle" font-size="12" fill="#7d5404" font-weight="700">同构映射桥</text>
          <text x="306" :y="H / 2 + 13" text-anchor="middle" font-size="10.5" fill="#525951">{{ bridgeSubtitle }}</text>
        </g>

        <!-- Left Discipline Constellation Nodes -->
        <g
          v-for="disc in disciplines"
          :key="disc.id"
          class="svg-hit"
          :opacity="focusKey && focusKey !== disc.id && !connectedToFocus(disc.id) ? 0.34 : 1"
          @mouseenter="focusKey = disc.id"
          @mouseleave="focusKey = ''"
          @click="emit('filter-lens', disc.label)"
        >
          <rect
            x="18"
            :y="disc.y - 19"
            width="164"
            height="38"
            rx="19"
            :fill="disc.active ? '#ffffff' : '#f4f5ef'"
            :stroke="disc.color"
            :stroke-width="focusKey === disc.id ? 2.1 : disc.active ? 1.45 : 1.1"
            filter="url(#loom-card-shadow)"
          />
          <circle cx="34" :cy="disc.y" r="4.2" :fill="disc.color" />
          <text x="106" :y="disc.y + 4" text-anchor="middle" font-size="12" fill="#1b201a" font-weight="600">
            {{ disc.shortLabel }}
          </text>
        </g>

        <!-- Middle-Right Evolution Branches (Live + Pruned) -->
        <g
          v-for="br in branchNodes"
          :key="br.id"
          class="svg-hit"
          :opacity="focusKey && focusKey !== br.id && !connectedToFocus(br.id) ? 0.32 : 1"
          @mouseenter="focusKey = br.id"
          @mouseleave="focusKey = ''"
          @click="br.candidateId && emit('select-candidate', br.candidateId)"
        >
          <rect
            x="412"
            :y="br.y - 24"
            width="216"
            height="48"
            rx="7"
            :fill="br.pruned ? '#fdf4f3' : '#ffffff'"
            :stroke="br.color"
            :stroke-width="focusKey === br.id ? 2.1 : br.pruned ? 1.2 : 1.45"
            :stroke-dasharray="br.pruned ? '4 3' : 'none'"
            filter="url(#loom-card-shadow)"
          />
          <rect
            v-if="!br.pruned"
            x="412"
            :y="br.y - 24"
            width="4.5"
            height="48"
            rx="2.2"
            :fill="br.color"
          />
          <text x="424" :y="br.y - 4" font-size="12" :fill="br.pruned ? '#7e221b' : '#171c16'" font-weight="700">
            {{ br.shortTitle }}
          </text>
          <text x="424" :y="br.y + 13" font-size="10.5" :fill="br.pruned ? '#a8362d' : br.subColor" class="mono">
            {{ br.subText }}
          </text>
        </g>

        <!-- Rightmost Crystallized Gold Knowledge Cards (with Gold Foil Shimmer) -->
        <g
          v-for="card in crystalNodes"
          :key="card.id"
          class="svg-hit"
          @mouseenter="focusKey = card.id"
          @mouseleave="focusKey = ''"
          @click="emit('select-memory', card.memoryId)"
        >
          <rect
            x="686"
            :y="card.y - 28"
            width="196"
            height="56"
            rx="8"
            fill="url(#loom-gold-card)"
            stroke="#c28c14"
            :stroke-width="focusKey === card.id ? 2.2 : 1.5"
            filter="url(#loom-card-shadow)"
          />
          <rect
            v-if="!reduceMotion"
            x="686"
            :y="card.y - 28"
            width="196"
            height="56"
            rx="8"
            fill="url(#loom-gold-shimmer)"
            pointer-events="none"
          />
          <text x="698" :y="card.y - 8" font-size="10.5" fill="#8b5d04" font-weight="700">✦ 跨界知识卡</text>
          <text x="698" :y="card.y + 9" font-size="12" fill="#1a1c17" font-weight="700">{{ card.shortTitle }}</text>
          <text x="698" :y="card.y + 22" font-size="10" fill="#6b5827">{{ card.domainPair }}</text>
        </g>

        <!-- Empty crystal slot call-to-action (with subtle gold shimmer) -->
        <g v-if="!crystalNodes.length" class="svg-hit" @click="emit('create-card')">
          <rect
            x="686"
            :y="H / 2 - 48"
            width="196"
            height="96"
            rx="9"
            fill="#faf6e8"
            stroke="#c28c14"
            stroke-width="1.4"
            stroke-dasharray="5 3"
            filter="url(#loom-card-shadow)"
          />
          <rect
            v-if="!reduceMotion"
            x="686"
            :y="H / 2 - 48"
            width="196"
            height="96"
            rx="9"
            fill="url(#loom-gold-shimmer)"
            pointer-events="none"
          />
          <text x="784" :y="H / 2 - 14" text-anchor="middle" font-size="11.5" fill="#855804" font-weight="700">✦ 待沉淀知识晶体</text>
          <text x="784" :y="H / 2 + 8" text-anchor="middle" font-size="11.5" fill="#2c312b" font-weight="600">通过下方反诘考官验收</text>
          <text x="784" :y="H / 2 + 28" text-anchor="middle" font-size="11" fill="#686d63">或点击此处直接新建卡片</text>
        </g>
      </svg>
    </div>

    <!-- Bottom Live Bloodline Resonance Readout -->
    <div class="loom-footer">
      <span class="loom-res-tag">RESONANCE</span>
      <span class="loom-res-text">{{ resonanceText }}</span>
    </div>
  </section>
</template>

<script setup>
import { computed, inject, ref } from 'vue'

const props = defineProps({
  quest: { type: Object, required: true },
  candidates: { type: Array, default: () => [] },
  memories: { type: Array, default: () => [] },
})
const emit = defineEmits(['select-candidate', 'select-memory', 'create-card', 'filter-lens'])

const reduceMotion = inject('workspaceReduceMotion', ref(false))
const focusKey = ref('')
const W = 900

const knowledgeCards = computed(() => props.memories.filter((m) => m.kind === 'knowledge_card'))
const failureCount = computed(() => props.memories.filter((m) => m.kind === 'failure').length)
const liveBranches = computed(() => props.candidates.filter((c) => ['GO', 'RE_ESTIMATE'].includes(c.verdict)))
const bridgeSubtitle = computed(() =>
  props.candidates.some((c) => c.evaluation?.oos_validation?.status === 'ok')
    ? 'v3 拟合窗外 + JEV v2'
    : '验证器 + 反诘考官'
)

const H = computed(() => {
  const prunedCount = props.candidates.some((c) => !['GO', 'RE_ESTIMATE'].includes(c.verdict)) || failureCount.value > 0 ? 1 : 0
  const branchRows = Math.max(4, liveBranches.value.length + prunedCount)
  const cardRows = Math.max(3, knowledgeCards.value.length)
  return Math.max(300, branchRows * 58 + 56, cardRows * 68 + 64)
})

const palette = ['#b86d04', '#1b5fb5', '#157a4c', '#7b3e9d']

const disciplines = computed(() => {
  const raw = []
  for (const l of props.quest?.cross_domain_lenses || []) raw.push(l)
  for (const c of props.candidates) {
    if (c.cross_domain_lens) raw.push(c.cross_domain_lens.split(/[+＋/×]/)[0].trim())
  }
  for (const m of knowledgeCards.value) {
    if (m.source_domain) raw.push(m.source_domain)
  }
  const unique = [...new Set(raw.filter(Boolean))].slice(0, 6)
  if (!unique.length) unique.push('控制论 · 阻尼反馈', '统计物理 · 相变', '信息论 · 信噪比', '图论 · 2-边连通')
  const step = (H.value - 96) / Math.max(1, unique.length - 1)
  return unique.map((label, idx) => ({
    id: `disc-${idx}`,
    label,
    shortLabel: label.length > 10 ? `${label.slice(0, 9)}…` : label,
    y: unique.length === 1 ? H.value / 2 : Math.round(58 + idx * step),
    color: palette[idx % palette.length],
    active: idx < 2 || props.candidates.some((c) => (c.cross_domain_lens || '').includes(label.slice(0, 2))),
  }))
})

const branchNodes = computed(() => {
  const items = []
  liveBranches.value.forEach((c) => {
    items.push({
      id: `br-${c.candidate_id}`,
      candidateId: c.candidate_id,
      fullTitle: c.name,
      shortTitle: c.name.length > 16 ? `${c.name.slice(0, 15).replace(/[：:·\s]+$/, '')}…` : c.name,
      subText: `${c.verdict} · ${Number(c.score || 0).toFixed(1)}${c.robustness_audit?.label ? ` · ${c.robustness_audit.label}` : ''}`,
      lens: c.cross_domain_lens || '',
      color: c.verdict === 'GO' ? '#1c7c4a' : '#1b5fb5',
      subColor: c.verdict === 'GO' ? '#17633b' : '#184f8e',
      pruned: false,
    })
  })
  const pruned = props.candidates.filter((c) => !['GO', 'RE_ESTIMATE'].includes(c.verdict))
  if (pruned.length || failureCount.value > 0) {
    const sample = pruned[0]
    items.push({
      id: 'br-pruned',
      candidateId: sample?.candidate_id || '',
      fullTitle: sample ? `剪枝：${sample.name}` : `历史剪枝避坑 (${failureCount.value})`,
      shortTitle: sample ? `剪枝：${sample.name.slice(0, 11)}…` : `历史剪枝避坑 (${failureCount.value})`,
      subText: `已拦截 ${pruned.length} 候选 · 避坑库 ${failureCount.value} 条`,
      lens: sample?.cross_domain_lens || '',
      color: '#c94c44',
      subColor: '#a8362d',
      pruned: true,
    })
  }
  const count = items.length
  const step = count > 1 ? (H.value - 96) / (count - 1) : 0
  return items.map((item, idx) => ({
    ...item,
    y: count === 1 ? H.value / 2 : Math.round(58 + idx * step),
  }))
})

const crystalNodes = computed(() => {
  const list = knowledgeCards.value
  const step = list.length > 1 ? (H.value - 110) / (list.length - 1) : 0
  return list.map((m, idx) => ({
    id: `cry-${m.memory_id}`,
    memoryId: m.memory_id,
    fullTitle: m.title,
    shortTitle: m.title.length > 13 ? `${m.title.slice(0, 12)}…` : m.title,
    domainPair: `${m.source_domain || '跨界'} → ${m.target_domain || props.quest?.domain || '通用'}`.slice(0, 20),
    y: list.length === 1 ? H.value / 2 : Math.round(72 + idx * step),
  }))
})

const threads = computed(() => {
  const out = []
  branchNodes.value.forEach((br, bIdx) => {
    const matched = disciplines.value.filter((d) => br.lens && br.lens.includes(d.label.slice(0, 2)))
    const sources = matched.length ? matched : [disciplines.value[bIdx % disciplines.value.length]]
    sources.forEach((d) => {
      out.push({
        id: `${d.id}->${br.id}`,
        from: d.id,
        to: br.id,
        color: br.pruned ? '#c45b54' : d.color,
        dashed: br.pruned,
        d: `M 182 ${d.y} C 290 ${d.y}, 316 ${br.y}, 412 ${br.y}`,
      })
    })
  })
  crystalNodes.value.forEach((cry, cIdx) => {
    const live = branchNodes.value.filter((b) => !b.pruned)
    const src = live[cIdx % Math.max(1, live.length)] || branchNodes.value[0]
    if (src) {
      out.push({
        id: `${src.id}->${cry.id}`,
        from: src.id,
        to: cry.id,
        color: '#c28c14',
        dashed: false,
        d: `M 628 ${src.y} C 655 ${src.y}, 660 ${cry.y}, 686 ${cry.y}`,
      })
    }
  })
  return out
})

const liveThreads = computed(() => threads.value.filter((e) => !e.dashed))
const isEdgeHighlighted = (edge) => focusKey.value && (edge.from === focusKey.value || edge.to === focusKey.value)
const connectedToFocus = (nodeId) => threads.value.some((e) => (e.from === focusKey.value && e.to === nodeId) || (e.to === focusKey.value && e.from === nodeId))

const resonanceText = computed(() => {
  if (!focusKey.value) {
    return `已编织 ${disciplines.value.length} 个跨界源学科 ⟶ ${liveBranches.value.length} 条有效演化支路 ⟶ ${knowledgeCards.value.length} 枚知识晶体（点击左侧学科可按谱系筛选下方记忆库）`
  }
  const disc = disciplines.value.find((d) => d.id === focusKey.value)
  if (disc) {
    const targets = threads.value
      .filter((e) => e.from === disc.id)
      .map((e) => branchNodes.value.find((b) => b.id === e.to)?.shortTitle)
      .filter(Boolean)
    return `源学科「${disc.label}」 ⟶ 同构映射桥 ⟶ ${targets.length ? targets.join(' / ') : '等待新候选探索'}`
  }
  const br = branchNodes.value.find((b) => b.id === focusKey.value)
  if (br) {
    const srcs = threads.value
      .filter((e) => e.to === br.id)
      .map((e) => disciplines.value.find((d) => d.id === e.from)?.label)
      .filter(Boolean)
    return `${srcs.join(' + ') || '跨界源'} ⟶ ${br.fullTitle}（${br.subText} · 点击直跳实验室详情）`
  }
  const cry = crystalNodes.value.find((c) => c.id === focusKey.value)
  if (cry) return `知识晶体「${cry.fullTitle}」 · ${cry.domainPair}（点击定位下方记忆卡）`
  return ''
})
</script>

<style scoped>
.loom-instrument {
  background: var(--bg);
  border: 1px solid var(--panel-border);
  border-radius: 10px;
  color: var(--ink);
  padding: 12px 14px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.65), 0 10px 26px -18px rgba(24, 28, 22, 0.24);
}
.loom-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid #d1d4ca;
}
.loom-title-wrap { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.loom-tag {
  font: 11.5px var(--mono);
  font-weight: 700;
  color: #7c5404;
  background: #f8efd0;
  border: 1px solid #d9bc6b;
  border-radius: 5px;
  padding: 2px 9px;
  letter-spacing: .05em;
}
.loom-sub { font-size: 12px; color: var(--ink-soft); }
.loom-counts { display: flex; flex-wrap: wrap; gap: 6px; font: 11.5px var(--mono); }
.lcnt { padding: 2px 9px; border: 1px solid; border-radius: 999px; font-weight: 600; }
.lcnt--gold { background: #fbf3d7; border-color: #cfa94b; color: #7e5504; }
.lcnt--ok { background: #e3f4ea; border-color: #6ab58d; color: #165b39; }
.lcnt--fail { background: #fdebe9; border-color: #dc8a84; color: #9e261e; }

.loom-canvas-wrap { width: 100%; overflow-x: auto; }
.loom-svg { display: block; width: 100%; min-width: 720px; height: auto; }
.svg-hit { cursor: pointer; transition: opacity 180ms ease; }
.mono { font-family: var(--mono); }

.loom-bridge-halo { animation: loomBreath 3.2s ease-in-out infinite; }
.loom-gyro-cw { transform-box: fill-box; transform-origin: center; animation: loomSpin 26s linear infinite; }
.loom-gyro-ccw { transform-box: fill-box; transform-origin: center; animation: loomSpinReverse 20s linear infinite; }

@keyframes loomBreath {
  0%, 100% { stroke-opacity: 0.22; }
  50% { stroke-opacity: 0.68; }
}
@keyframes loomSpin { to { transform: rotate(360deg); } }
@keyframes loomSpinReverse { to { transform: rotate(-360deg); } }

.loom-footer {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-top: 7px;
  border-top: 1px solid #d1d4ca;
  font-size: 12px;
  color: var(--ink-soft);
}
.loom-res-tag {
  font: 10px var(--mono);
  font-weight: 700;
  color: #7c5404;
  background: #f8efd0;
  border: 1px solid #dcc072;
  border-radius: 999px;
  padding: 1px 7px;
  flex-shrink: 0;
}
.loom-res-text { color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
</style>
