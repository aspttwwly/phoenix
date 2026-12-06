<template>
  <section class="icanvas-root" :class="{ 'is-dark': isDark }">
    <!-- Calm Top Filter & Scope Switcher Strip -->
    <header class="ic-toolbar">
      <div class="ic-filters" role="group" aria-label="画布层级与节点筛选">
        <!-- Panoramic Project vs Single Stage Switcher -->
        <div v-if="(projectOverview?.stages?.length || 0) > 1" class="ic-scope-switch">
          <button
            type="button"
            class="ic-scope-btn"
            :class="{ 'is-active': canvasScope === 'project' }"
            @click="setCanvasScope('project')"
          >
            ◈ 项目全景 (S1→S{{ projectOverview.stages.length }})
          </button>
          <button
            type="button"
            class="ic-scope-btn"
            :class="{ 'is-active': canvasScope === 'stage' }"
            @click="setCanvasScope('stage')"
          >
            ⬡ 当前阶段 (S{{ quest?.stage_index || 1 }})
          </button>
        </div>

        <button
          v-for="f in filterTabs"
          :key="f.key"
          type="button"
          class="ic-pill"
          :class="{ 'is-active': statusFilter === f.key }"
          @click="statusFilter = f.key"
        >
          <span>{{ f.label }}</span>
          <span class="ic-pill-n">{{ f.count }}</span>
        </button>
      </div>

      <div class="ic-toolbar-right">
        <button
          type="button"
          class="ic-action-btn ic-action-btn--ex"
          title="导出当前项目或焦点节点简报至百慕大 shared/"
          @click="$emit('open-exchange', { mode: 'export', candidateId: selectedCandidate?.candidate_id || '' })"
        >
          ↑ 导出至百慕大 shared/
        </button>
        <button
          type="button"
          class="ic-action-btn"
          title="导入百慕大或外部正向推导并逆向证伪"
          @click="$emit('open-exchange', { mode: 'import', candidateId: selectedCandidate?.candidate_id || '' })"
        >
          ↓ 导入外部推导
        </button>
        <button type="button" class="ic-action-btn" title="切换经典 3D 谱系/粒子流道仪表" @click="$emit('open-classic-lab')">
          ◈ 经典推演舱
        </button>
      </div>
    </header>

    <!-- Main Split: Infinite 2D Canvas + Progressive Right Inspector -->
    <div class="ic-body">
      <div class="ic-stage-col">
        <!-- Infinite 2D Pan/Zoom Dot-Grid Viewport -->
        <div
          ref="viewportRef"
          class="ic-viewport"
          :class="{ 'is-panning': isPanning }"
          @mousedown="startPan"
          @mousemove="onPan"
          @mouseup="endPan"
          @mouseleave="endPan"
          @wheel.prevent="onWheel"
        >
          <div class="ic-world" :style="worldStyle">
            <!-- SVG Curved Bezier Edges -->
            <svg class="ic-edges" :width="worldBounds.width" :height="worldBounds.height">
              <g v-for="edge in visibleEdges" :key="edge.id">
                <path
                  :d="edge.path"
                  fill="none"
                  class="ic-edge-path"
                  :class="`is-${edge.tone}`"
                />
                <g :transform="`translate(${edge.midX}, ${edge.midY})`">
                  <rect
                    :x="-edge.labelWidth / 2"
                    y="-10"
                    :width="edge.labelWidth"
                    height="20"
                    rx="10"
                    class="ic-edge-pill-bg"
                    :class="`is-${edge.tone}`"
                  />
                  <text text-anchor="middle" y="4" class="ic-edge-pill-txt">{{ edge.label }}</text>
                </g>
              </g>
            </svg>

            <!-- Canvas Nodes -->
            <article
              v-for="node in visibleNodes"
              :key="node.id"
              class="ic-node"
              :class="[
                `is-${node.tone}`,
                { 'is-selected': selectedNodeId === node.id, 'is-target': node.kind === 'target' },
              ]"
              :style="{ left: `${node.x}px`, top: `${node.y}px`, width: `${node.w}px` }"
              @mousedown.stop
              @click.stop="selectNode(node.id)"
            >
              <div class="ic-node-head">
                <span class="ic-node-badge" :class="`is-${node.tone}`">{{ node.badge }}</span>
                <span class="ic-node-meta">{{ node.meta }}</span>
              </div>

              <h4 class="ic-node-title">{{ node.title }}</h4>

              <p v-if="node.subtitle" class="ic-node-sub">{{ node.subtitle }}</p>

              <!-- Compact Metric Strip inside Node -->
              <div v-if="node.chips?.length" class="ic-node-chips">
                <span
                  v-for="(chip, idx) in node.chips"
                  :key="idx"
                  class="ic-chip"
                  :class="chip.tone ? `is-${chip.tone}` : ''"
                >
                  {{ chip.text }}
                </span>
              </div>
            </article>
          </div>

          <!-- Bottom-Left Floating Zoom Controls -->
          <div class="ic-zoom-dock" @mousedown.stop>
            <button type="button" class="ic-zbtn" title="缩小" @click="adjustZoom(-0.12)">−</button>
            <span class="ic-zval">{{ Math.round(scale * 100) }}%</span>
            <button type="button" class="ic-zbtn" title="放大" @click="adjustZoom(0.12)">+</button>
            <button type="button" class="ic-zbtn ic-zbtn--fit" title="重置视图居中" @click="fitToView">适配</button>
          </div>

          <!-- Bottom-Right Live SVG Minimap -->
          <div class="ic-minimap" title="点击缩略图定位画布" @mousedown.stop @click="jumpFromMinimap">
            <svg :viewBox="`0 0 ${worldBounds.width} ${worldBounds.height}`" preserveAspectRatio="xMidYMid meet">
              <rect
                v-for="node in visibleNodes"
                :key="`mm-${node.id}`"
                :x="node.x"
                :y="node.y"
                :width="node.w"
                :height="node.h"
                rx="10"
                class="ic-mm-node"
                :class="[`is-${node.tone}`, { 'is-selected': selectedNodeId === node.id }]"
              />
              <rect
                :x="viewportBox.x"
                :y="viewportBox.y"
                :width="viewportBox.w"
                :height="viewportBox.h"
                class="ic-mm-view"
              />
            </svg>
          </div>
        </div>

        <!-- Collapsible Bottom Detail Drawer (Progressive Disclosure) -->
        <section class="ic-drawer" :class="{ 'is-open': drawerOpen }">
          <div class="ic-drawer-bar">
            <div class="ic-drawer-tabs">
              <button
                type="button"
                class="ic-dtab"
                :class="{ 'is-active': drawerTab === 'mechanism' && drawerOpen }"
                @click="openDrawerTab('mechanism')"
              >
                假设与机理
              </button>
              <button
                type="button"
                class="ic-dtab"
                :class="{ 'is-active': drawerTab === 'spec' && drawerOpen }"
                @click="openDrawerTab('spec')"
              >
                可执行 Spec &amp; 核验明细
              </button>
              <button
                type="button"
                class="ic-dtab"
                :class="{ 'is-active': drawerTab === 'prompt' && drawerOpen }"
                @click="openDrawerTab('prompt')"
              >
                单节点精准推演
              </button>
            </div>
            <div class="ic-drawer-right">
              <span v-if="selectedNode" class="ic-drawer-focus">焦点：{{ selectedNode.title }}</span>
              <button type="button" class="ic-drawer-toggle" @click="drawerOpen = !drawerOpen">
                {{ drawerOpen ? '收起底部详情 ▾' : '展开底部详情 ▴' }}
              </button>
            </div>
          </div>

          <div v-if="drawerOpen" class="ic-drawer-body">
            <!-- Tab 1: Hypothesis & Mechanism -->
            <div v-if="drawerTab === 'mechanism'" class="ic-dpanel">
              <template v-if="selectedCandidate">
                <div class="ic-dgrid">
                  <div>
                    <div class="ic-dlabel">核心假设（Hypothesis）</div>
                    <MathText class="ic-dtext" :text="selectedCandidate.hypothesis || '—'" />
                    <div class="ic-dlabel" style="margin-top:10px">跨界机理（Mechanism）</div>
                    <MathText class="ic-dtext" :text="selectedCandidate.mechanism || '—'" />
                  </div>
                  <div>
                    <div class="ic-dlabel">显式失效边界（Failure Conditions）</div>
                    <p class="ic-dtext">{{ selectedCandidate.failure_conditions || '未单独声明' }}</p>
                    <div class="ic-dlabel" style="margin-top:10px">来源与跨界透镜</div>
                    <p class="ic-dtext">
                      {{ selectedCandidate.cross_domain_lens || '标准逆向探索' }}
                      · {{ selectedCandidate.provenance?.source_label || selectedCandidate.provenance?.route_id || '本地/手动导入' }}
                    </p>
                  </div>
                </div>
              </template>
              <template v-else-if="selectedCheckpoint">
                <div class="ic-dlabel">外部正向推导摘要（{{ selectedCheckpoint.source_platform }}）</div>
                <p class="ic-dtext">{{ selectedCheckpoint.summary || '—' }}</p>
                <div v-if="selectedCheckpoint.claims?.length" class="ic-dlabel" style="margin-top:10px">提取核心主张</div>
                <ul v-if="selectedCheckpoint.claims?.length" class="ic-dlist">
                  <li v-for="(cl, i) in selectedCheckpoint.claims" :key="i">{{ cl }}</li>
                </ul>
              </template>
              <template v-else-if="quest">
                <div class="ic-dlabel">课题目标（Target Lock）</div>
                <p class="ic-dtext">{{ quest.objective }}</p>
                <div class="ic-dlabel" style="margin-top:10px">不可妥协硬约束</div>
                <ul class="ic-dlist">
                  <li v-for="(hc, i) in (quest.hard_constraints || [])" :key="i">{{ hc }}</li>
                </ul>
              </template>
            </div>

            <!-- Tab 2: Executable Spec & Verifier Checks -->
            <div v-else-if="drawerTab === 'spec'" class="ic-dpanel">
              <div v-if="selectedCandidate" class="ic-dgrid">
                <div>
                  <div class="ic-dlabel">可执行 Spec JSON</div>
                  <pre class="ic-code">{{ JSON.stringify(selectedCandidate.spec || {}, null, 2) }}</pre>
                </div>
                <div>
                  <div class="ic-dlabel">确定性验真门禁与核验项</div>
                  <div v-if="selectedCandidate.evaluation?.gates?.length" class="ic-checks">
                    <div
                      v-for="(g, i) in selectedCandidate.evaluation.gates"
                      :key="`g-${i}`"
                      class="ic-check-row"
                      :class="g.passed ? 'is-ok' : 'is-bad'"
                    >
                      <span>{{ g.passed ? '✓' : '✕' }} {{ g.name }}</span>
                      <span class="ic-mono">{{ g.actual }} / {{ g.threshold }}</span>
                    </div>
                  </div>
                  <div v-if="selectedCandidate.evaluation?.checks?.length" class="ic-checks" style="margin-top:8px">
                    <div
                      v-for="(ck, i) in selectedCandidate.evaluation.checks"
                      :key="`c-${i}`"
                      class="ic-check-row"
                      :class="ck.passed ? 'is-ok' : 'is-bad'"
                    >
                      <span>{{ ck.passed ? '✓' : '✕' }} {{ ck.name }}</span>
                      <span class="ic-mono">{{ ck.detail }}</span>
                    </div>
                  </div>
                </div>
              </div>
              <pre v-else class="ic-code">{{ JSON.stringify(selectedCheckpoint || quest?.verifier_config || {}, null, 2) }}</pre>
            </div>

            <!-- Tab 3: Single-Node State-Driven AI Prompt (KV-Safe) -->
            <div v-else class="ic-dpanel">
              <div class="ic-prompt-head">
                <span class="ic-kv-pill">KV-CACHE SAFE · 静态契约前缀锁定 · 仅追加单节点 Delta</span>
                <select v-model="nodeRouteId" class="ic-route-select" aria-label="选择推演模型路线">
                  <option v-for="r in autoRoutes" :key="r.route_id" :value="r.route_id">
                    {{ r.display_model }} · {{ r.client_name }}
                  </option>
                </select>
              </div>
              <div class="ic-prompt-row">
                <input
                  v-model="nodePrompt"
                  type="text"
                  class="ic-prompt-input"
                  :placeholder="selectedCandidate
                    ? `围绕「${selectedCandidate.name}」提出定向改进指令（如：收紧换手/止损或修正越界约束）…`
                    : '输入定向发散指令（只读取当前冻结契约 + 失败红线，不拖历史闲聊）…'"
                  @keydown.enter.prevent="triggerNodeGuide"
                />
                <button
                  type="button"
                  class="ic-send-btn"
                  :disabled="!!busy || !nodeRouteId"
                  @click="triggerNodeGuide"
                >
                  {{ busy ? '推演中…' : '⚡ 单节点推演' }}
                </button>
              </div>
            </div>
          </div>
        </section>
      </div>

      <!-- Progressive Right Domain Inspector -->
      <aside v-if="inspectorOpen && selectedNode" class="ic-inspector">
        <div class="ic-ins-head">
          <div>
            <span class="ic-node-badge" :class="`is-${selectedNode.tone}`">{{ selectedNode.badge }}</span>
            <h3 class="ic-ins-title">{{ selectedNode.title }}</h3>
            <div class="ic-ins-id">{{ selectedNode.id }}</div>
          </div>
          <button type="button" class="ic-close-btn" title="收起右侧检视面板" @click="inspectorOpen = false">✕</button>
        </div>

        <div class="ic-ins-scroll">
          <!-- CASE 0: PANORAMIC STAGE NODE INSPECTOR -->
          <template v-if="selectedNode.kind === 'stage_milestone' && selectedNode.stageData">
            <div class="ic-ins-banner is-target">
              <strong>Stage {{ selectedNode.stageData.stage_index }} · {{ selectedNode.stageData.status === 'frozen' ? '契约已冻结' : '当前探索阶段' }}</strong>
              <span>验真引擎：{{ selectedNode.stageData.verifier_id }}</span>
            </div>

            <div v-if="selectedNode.stageData.stage_milestone" class="ic-ins-sec">
              <div class="ic-dlabel">✨ 本阶段演进新增机制</div>
              <p class="ic-dtext">{{ selectedNode.stageData.stage_milestone }}</p>
            </div>

            <div class="ic-kpi-grid">
              <div class="ic-kpi"><span>候选总数</span><strong>{{ selectedNode.stageData.candidate_count }}</strong></div>
              <div class="ic-kpi"><span>放行 (GO)</span><strong class="is-go">{{ selectedNode.stageData.go_count }}</strong></div>
              <div class="ic-kpi"><span>证伪淘汰</span><strong class="is-bad">{{ selectedNode.stageData.falsified_count }}</strong></div>
              <div class="ic-kpi"><span>跨平台互证</span><strong>{{ selectedNode.stageData.exchange_count }}</strong></div>
            </div>

            <div class="ic-ins-sec">
              <div class="ic-dlabel">阶段研究目标</div>
              <p class="ic-dtext">{{ selectedNode.stageData.objective || '—' }}</p>
            </div>

            <div class="ic-ins-actions">
              <button
                type="button"
                class="ic-ins-btn ic-ins-btn--ex"
                @click="enterStageFineCanvas(selectedNode.stageData.quest_id)"
              >
                ⬡ 进入 Stage {{ selectedNode.stageData.stage_index }} 精细候选画布 →
              </button>
            </div>
          </template>

          <!-- CASE 0B: PANORAMIC HIGHLIGHT CANDIDATE INSPECTOR -->
          <template v-else-if="selectedNode.kind === 'panoramic_highlight' && selectedNode.highlightData">
            <div class="ic-ins-banner" :class="`is-${selectedNode.tone}`">
              <strong>Stage {{ selectedNode.stageIndex }} 代表节点 · {{ selectedNode.highlightData.verdict }}</strong>
              <span>{{ selectedNode.highlightData.summary || selectedNode.highlightData.hypothesis || '—' }}</span>
            </div>

            <div class="ic-ins-sec">
              <div class="ic-dlabel">核心假设</div>
              <MathText class="ic-dtext" :text="selectedNode.highlightData.hypothesis || '—'" />
            </div>

            <div class="ic-ins-actions">
              <button
                type="button"
                class="ic-ins-btn ic-ins-btn--ex"
                @click="enterStageFineCanvas(selectedNode.stageQuestId, selectedNode.highlightData.candidate_id)"
              >
                ⬡ 切至 Stage {{ selectedNode.stageIndex }} 完整检视此候选 →
              </button>
            </div>
          </template>

          <!-- CASE 1: TARGET LOCK INSPECTOR -->
          <template v-else-if="selectedNode.kind === 'target' && quest">
            <div class="ic-ins-banner is-target">
              <strong>{{ quest.status === 'frozen' ? '契约已冻结 · 不可漂移' : '草稿阶段 · 可修订契约' }}</strong>
              <span>验真引擎：{{ quest.verifier_id }} · v{{ quest.revision }}</span>
            </div>

            <div class="ic-ins-sec">
              <div class="ic-dlabel">不可妥协硬边界（{{ (quest.hard_constraints || []).length }} 条）</div>
              <ul class="ic-ins-list">
                <li v-for="(hc, idx) in (quest.hard_constraints || [])" :key="idx">{{ hc }}</li>
              </ul>
            </div>

            <div v-if="activeBaselines.length" class="ic-ins-sec">
              <div class="ic-dlabel">在役基线红线（须正面超越或正交增厚）</div>
              <div v-for="b in activeBaselines" :key="b.baseline_id" class="ic-base-row">
                <div>
                  <strong>{{ b.name }}</strong>
                  <span class="ic-mono"> {{ b.strategy_uid }}</span>
                </div>
                <div class="ic-mono">Sh {{ fmtNum(b.sharpe) }} · DD {{ fmtDd(b.max_drawdown) }}</div>
              </div>
            </div>

            <div class="ic-ins-actions">
              <button
                type="button"
                class="ic-ins-btn ic-ins-btn--ex"
                @click="$emit('open-exchange', { mode: 'export', candidateId: '' })"
              >
                ↑ 导出项目简报至百慕大
              </button>
              <button type="button" class="ic-ins-btn" @click="$emit('open-contract')">
                ✎ 编辑课题契约
              </button>
            </div>
          </template>

          <!-- CASE 2: CANDIDATE NODE INSPECTOR -->
          <template v-else-if="selectedCandidate">
            <div class="ic-ins-banner" :class="`is-${selectedNode.tone}`">
              <strong>{{ verdictHeadline(selectedCandidate) }}</strong>
              <span>{{ selectedCandidate.evaluation?.summary || '待运行领域确定性验真' }}</span>
            </div>

            <!-- KPI Cards (Domain-Adaptive) -->
            <div class="ic-kpi-grid">
              <div v-for="kpi in selectedCandidateKpis" :key="kpi.label" class="ic-kpi">
                <span>{{ kpi.label }}</span>
                <strong :class="kpi.tone ? `is-${kpi.tone}` : ''">{{ kpi.value }}</strong>
              </div>
            </div>

            <!-- Inline Equity Curve Sparkline (Quant candidates with daily returns) -->
            <div v-if="selectedEquityPoints" class="ic-ins-sec">
              <div class="ic-dlabel">样本外净值轨迹（T-1 严格因果）</div>
              <div class="ic-spark-wrap">
                <svg viewBox="0 0 320 76" class="ic-spark" preserveAspectRatio="none">
                  <line x1="0" y1="68" x2="320" y2="68" class="ic-spark-axis" />
                  <polyline :points="selectedEquityPoints" fill="none" class="ic-spark-line" />
                </svg>
              </div>
            </div>

            <!-- Quant G1-G7 Graduation & Triple-Crown Chips -->
            <div v-if="selectedPipeItem" class="ic-ins-sec">
              <div class="ic-dlabel">
                工厂 6+1 准出联锁 · {{ selectedPipeItem.graduation?.verdict_label || selectedPipeItem.graduation?.status || '检验中' }}
              </div>
              <div class="ic-gate-chips">
                <span
                  v-for="(g, idx) in (selectedPipeItem.graduation?.gates || [])"
                  :key="idx"
                  class="ic-gchip"
                  :class="gateChipClass(g)"
                  :title="`${g.label || g.id}: ${g.detail || ''}`"
                >
                  {{ gateChipSymbol(g) }} {{ g.id || g.label }}
                </span>
              </div>
              <div v-if="selectedPipeItem.stage3_blind" class="ic-blind-box" :class="selectedPipeItem.stage3_blind.decay_passed ? 'is-ok' : 'is-bad'">
                <strong>盲测封存池结果：</strong>
                <span>
                  {{ selectedPipeItem.stage3_blind.sealed_pool_name }} · Sh {{ fmtNum(selectedPipeItem.stage3_blind.sharpe) }} ·
                  {{ selectedPipeItem.stage3_blind.decay_passed ? '通过' : '跨池衰减淘汰' }}
                </span>
              </div>
            </div>

            <!-- Non-Quant / General Gates Breakdown -->
            <div v-else-if="selectedCandidate.evaluation?.gates?.length" class="ic-ins-sec">
              <div class="ic-dlabel">领域硬边界逐项核验</div>
              <div class="ic-checks">
                <div
                  v-for="(g, i) in selectedCandidate.evaluation.gates"
                  :key="i"
                  class="ic-check-row"
                  :class="g.passed ? 'is-ok' : 'is-bad'"
                >
                  <span>{{ g.passed ? '✓' : '✕' }} {{ g.name }}</span>
                  <span class="ic-mono">{{ g.actual }} ({{ g.threshold }})</span>
                </div>
              </div>
            </div>

            <!-- Failure Reasons -->
            <div v-if="selectedCandidate.evaluation?.failure_reasons?.length" class="ic-fail-box">
              <div class="ic-dlabel">证伪 / 拦截原因</div>
              <ul>
                <li v-for="(fr, idx) in selectedCandidate.evaluation.failure_reasons.slice(0, 4)" :key="idx">{{ fr }}</li>
              </ul>
            </div>

            <!-- Node Actions -->
            <div class="ic-ins-actions">
              <button
                type="button"
                class="ic-ins-btn ic-ins-btn--ex"
                @click="$emit('open-exchange', { mode: 'export', candidateId: selectedCandidate.candidate_id })"
              >
                ↑ 导出此节点给百慕大
              </button>
              <button
                type="button"
                class="ic-ins-btn"
                :disabled="!!busy"
                @click="$emit('verify-candidate', selectedCandidate.candidate_id)"
              >
                ↻ 重新验真
              </button>
              <button
                type="button"
                class="ic-ins-btn"
                :disabled="!!busy"
                @click="$emit('run-jev', selectedCandidate.candidate_id)"
              >
                ⚡ JEV 核查
              </button>
              <button
                type="button"
                class="ic-ins-btn"
                :class="{ 'is-selected-btn': selectedCandidate.selected_for_delivery }"
                :disabled="!!busy"
                @click="$emit('select-delivery', selectedCandidate)"
              >
                {{ selectedCandidate.selected_for_delivery ? '★ 已选入交付' : '☆ 选入交付' }}
              </button>
            </div>
          </template>

          <!-- CASE 3: EXCHANGE CHECKPOINT INSPECTOR -->
          <template v-else-if="selectedCheckpoint">
            <div class="ic-ins-banner is-exchange">
              <strong>{{ selectedCheckpoint.verdict_label || selectedCheckpoint.verdict_state }}</strong>
              <span>{{ selectedCheckpoint.source_platform }} → {{ selectedCheckpoint.target_platform }}</span>
            </div>
            <div class="ic-ins-sec">
              <div class="ic-dlabel">互证摘要</div>
              <p class="ic-dtext">{{ selectedCheckpoint.summary || '—' }}</p>
            </div>
            <div v-if="selectedCheckpoint.claims?.length" class="ic-ins-sec">
              <div class="ic-dlabel">提取推导主张（{{ selectedCheckpoint.claims.length }} 条）</div>
              <ul class="ic-ins-list">
                <li v-for="(cl, idx) in selectedCheckpoint.claims.slice(0, 6)" :key="idx">{{ cl }}</li>
              </ul>
            </div>
            <div class="ic-ins-actions">
              <button
                type="button"
                class="ic-ins-btn ic-ins-btn--ex"
                @click="$emit('open-exchange', { mode: 'ledger', candidateId: selectedCheckpoint.candidate_id || '' })"
              >
                ⇄ 前往互证台账仲裁
              </button>
            </div>
          </template>
        </div>
      </aside>
    </div>
  </section>
</template>

<script setup>
import { computed, inject, nextTick, onMounted, ref, watch } from 'vue'
import MathText from './MathText.vue'

const workspaceTheme = inject('workspaceTheme', ref('light'))
const isDark = computed(() => workspaceTheme?.value === 'dark')

function gateChipClass(g) {
  const st = String(g?.status || '').toLowerCase()
  if (st === 'pass' || g?.passed === true) return 'is-ok'
  if (st === 'conditional' || st === 'warn') return 'is-warn'
  return 'is-bad'
}

function gateChipSymbol(g) {
  const st = String(g?.status || '').toLowerCase()
  if (st === 'pass' || g?.passed === true) return '✓'
  if (st === 'conditional' || st === 'warn') return '!'
  return '✕'
}

const props = defineProps({
  quest: { type: Object, default: null },
  projectOverview: { type: Object, default: null },
  initialCanvasScope: { type: String, default: 'stage' },
  candidates: { type: Array, default: () => [] },
  factory: { type: Object, default: null },
  exchangeCheckpoints: { type: Array, default: () => [] },
  routes: { type: Object, default: () => ({ primary_routes: [], alternate_routes: [] }) },
  initialSelectedCandidateId: { type: String, default: '' },
  busy: { type: String, default: '' },
})

const emit = defineEmits([
  'select-candidate',
  'switch-stage',
  'open-exchange',
  'open-contract',
  'open-classic-lab',
  'verify-candidate',
  'run-jev',
  'select-delivery',
  'run-node-guide',
])

const viewportRef = ref(null)
const scale = ref(0.92)
const panX = ref(36)
const panY = ref(36)
const isPanning = ref(false)
const panStart = ref({ x: 0, y: 0, ox: 0, oy: 0 })

const canvasScope = ref(props.initialCanvasScope === 'project' ? 'project' : 'stage')
const statusFilter = ref('all')
const selectedNodeId = ref('__target__')
const inspectorOpen = ref(true)
const drawerOpen = ref(false)
const drawerTab = ref('mechanism')
const nodePrompt = ref('')
const nodeRouteId = ref('')

const autoRoutes = computed(() => {
  const all = [...(props.routes?.primary_routes || []), ...(props.routes?.alternate_routes || [])]
  return all.filter((r) => r.dispatch_mode !== 'manual_handoff')
})

watch(
  autoRoutes,
  (list) => {
    if (!nodeRouteId.value && list.length) {
      nodeRouteId.value = list[0].route_id
    }
  },
  { immediate: true },
)

const pipeMap = computed(() => {
  const map = new Map()
  for (const item of props.factory?.pipeline?.items || []) {
    if (item.candidate_id) map.set(item.candidate_id, item)
  }
  return map
})

const activeBaselines = computed(() =>
  ((props.factory?.production_baselines || props.factory?.baselines || [])).filter((b) => b.enabled !== false),
)

function toneForCandidate(cand) {
  const pipe = pipeMap.value.get(cand.candidate_id)
  if (pipe?.stage3_blind && pipe.stage3_blind.decay_passed === false) return 'falsified'
  const v = String(cand.verdict || 'PENDING').toUpperCase()
  if (v === 'GO') return 'go'
  if (v === 'NO_EFFECT' || v === 'FAIL_CLOSED') return 'falsified'
  if (cand.provenance?.mode === 'research_exchange_import') return 'exchange'
  return 'pending'
}

function badgeForCandidate(cand) {
  const pipe = pipeMap.value.get(cand.candidate_id)
  if (pipe?.stage3_blind) {
    return pipe.stage3_blind.decay_passed ? '盲测放行' : '盲测衰减淘汰'
  }
  if (pipe?.graduation?.status === 'READY_FOR_PAPER_LIVE') return 'GO · 7/7 准出'
  const v = String(cand.verdict || 'PENDING').toUpperCase()
  if (v === 'GO') return 'GO · 放行'
  if (v === 'RE_ESTIMATE') return '待复测'
  if (v === 'NO_EFFECT') return '已证伪'
  if (v === 'FAIL_CLOSED') return '口径拦截'
  return '待验真'
}

function chipsForCandidate(cand) {
  const m = cand.evaluation?.metrics || {}
  const chips = []
  if (m.sharpe !== undefined && m.sharpe !== null) {
    chips.push({ text: `Sh ${fmtNum(m.sharpe)}`, tone: Number(m.sharpe) >= 0.7 ? 'go' : Number(m.sharpe) < 0 ? 'bad' : '' })
  }
  if (m.cagr_pct !== undefined && m.cagr_pct !== null) {
    chips.push({ text: `CAGR ${fmtNum(m.cagr_pct, 1)}%` })
  }
  if (m.max_drawdown !== undefined && m.max_drawdown !== null) {
    chips.push({ text: `DD ${fmtDd(m.max_drawdown)}` })
  }
  if (m.constraints_total) {
    chips.push({
      text: `约束 ${m.constraints_passed}/${m.constraints_total}`,
      tone: m.constraints_passed === m.constraints_total ? 'go' : 'bad',
    })
  }
  if (m.min_margin_pct !== undefined && m.min_margin_pct !== null) {
    chips.push({ text: `裕度 ${Number(m.min_margin_pct) >= 0 ? '+' : ''}${fmtNum(m.min_margin_pct, 1)}%` })
  }
  if (!chips.length && cand.score !== undefined) {
    chips.push({ text: `Score ${fmtNum(cand.score, 1)}` })
  }
  if (cand.provenance?.mode === 'research_exchange_import') {
    chips.push({ text: '⇄ 外部互证', tone: 'ex' })
  }
  return chips.slice(0, 4)
}

// Build Deterministic DAG Nodes + Edges (Supports BOTH Project Panoramic 5-Stage View & Single-Stage Detail View)
const graphModel = computed(() => {
  const nodes = []
  const edges = []
  if (!props.quest) return { nodes, edges }

  // ── MODE A: PROJECT PANORAMIC EVOLUTION CANVAS (S1 -> S2 -> S3 -> S4 -> S5 + Key Highlights) ──
  if (canvasScope.value === 'project' && (props.projectOverview?.stages?.length || 0) > 1) {
    const stages = props.projectOverview.stages
    const stageW = 304
    const stageGapX = 388
    const baseX = 44
    const stageY = 48

    const stageNodes = []
    stages.forEach((st, idx) => {
      const x = baseX + idx * stageGapX
      const isCurrent = st.quest_id === props.quest.quest_id
      const tone = st.go_count > 0 ? (isCurrent ? 'target' : 'go') : (st.falsified_count > 0 ? 'falsified' : 'pending')
      const chips = [
        { text: `${st.candidate_count} 候选` },
        { text: `放行 ${st.go_count}`, tone: st.go_count > 0 ? 'go' : '' },
        { text: `证伪 ${st.falsified_count}`, tone: st.falsified_count > 0 ? 'bad' : '' },
      ]
      if (st.exchange_count > 0) chips.push({ text: `互证 ${st.exchange_count}`, tone: 'ex' })

      const sNode = {
        id: `stage_${st.quest_id}`,
        kind: 'stage_milestone',
        stageData: st,
        tone: isCurrent ? 'target' : tone,
        badge: `STAGE ${st.stage_index}${isCurrent ? ' · 当前聚焦' : ''}`,
        meta: st.verifier_id || '',
        title: st.title,
        subtitle: st.stage_milestone || st.objective || '',
        chips,
        x,
        y: stageY,
        w: stageW,
        h: 168,
      }
      nodes.push(sNode)
      stageNodes.push(sNode)

      // Connect Stage i-1 -> Stage i evolution backbone
      if (idx > 0) {
        const prev = stageNodes[idx - 1]
        const x1 = prev.x + prev.w
        const y1 = prev.y + prev.h / 2
        const x2 = sNode.x
        const y2 = sNode.y + sNode.h / 2
        const dx = Math.max(42, (x2 - x1) * 0.45)
        const evoLabel = st.stage_milestone ? st.stage_milestone.split(/[·：]/)[0].slice(0, 11) : `演进至 S${st.stage_index}`
        edges.push({
          id: `evo_${prev.id}_${sNode.id}`,
          from: prev.id,
          to: sNode.id,
          tone: 'go',
          path: `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`,
          midX: (x1 + x2) / 2,
          midY: (y1 + y2) / 2,
          label: evoLabel,
          labelWidth: Math.max(76, evoLabel.length * 11 + 16),
        })
      }

      // Branch representative highlight candidates underneath each Stage Card
      ;(st.highlights || []).forEach((hl, hIdx) => {
        const v = String(hl.verdict || 'PENDING').toUpperCase()
        const hlTone = v === 'GO' ? 'go' : (v === 'NO_EFFECT' || v === 'FAIL_CLOSED' ? 'falsified' : 'pending')
        const m = hl.metrics || {}
        const hlChips = []
        if (m.sharpe !== undefined) hlChips.push({ text: `Sh ${fmtNum(m.sharpe)}`, tone: Number(m.sharpe) >= 0.7 ? 'go' : '' })
        if (m.cagr_pct !== undefined) hlChips.push({ text: `CAGR ${fmtNum(m.cagr_pct, 1)}%` })
        if (m.max_drawdown !== undefined) hlChips.push({ text: `DD ${fmtDd(m.max_drawdown)}` })
        if (m.net_pnl !== undefined && hlChips.length < 3) hlChips.push({ text: `PnL ${fmtPnl(m.net_pnl)}` })
        if (!hlChips.length) hlChips.push({ text: `Score ${fmtNum(hl.score, 1)}` })

        const hy = stageY + 230 + hIdx * 168
        const hNode = {
          id: `hl_${hl.candidate_id}`,
          kind: 'panoramic_highlight',
          highlightData: hl,
          stageIndex: st.stage_index,
          stageQuestId: st.quest_id,
          tone: hlTone,
          badge: v === 'GO' ? `S${st.stage_index} · GO 胜出` : (hlTone === 'falsified' ? `S${st.stage_index} · 证伪教训` : `S${st.stage_index} · ${v}`),
          meta: `Score ${fmtNum(hl.score, 1)}`,
          title: hl.name,
          subtitle: hl.summary || hl.hypothesis || '',
          chips: hlChips.slice(0, 3),
          x: x + 12,
          y: hy,
          w: stageW - 24,
          h: 142,
        }
        nodes.push(hNode)

        const sx1 = sNode.x + sNode.w / 2
        const sy1 = sNode.y + sNode.h
        const sx2 = hNode.x + hNode.w / 2
        const sy2 = hNode.y
        const midY = (sy1 + sy2) / 2
        edges.push({
          id: `br_${sNode.id}_${hNode.id}`,
          from: sNode.id,
          to: hNode.id,
          tone: hlTone,
          path: `M ${sx1} ${sy1} C ${sx1} ${midY}, ${sx2} ${midY}, ${sx2} ${sy2}`,
          midX: (sx1 + sx2) / 2,
          midY: hIdx === 0 ? sy1 + 26 : sy2 - 14,
          label: v === 'GO' ? '关键突破' : (hlTone === 'falsified' ? '证伪沉淀' : '试车节点'),
          labelWidth: 68,
        })
      })
    })
    return { nodes, edges }
  }

  // ── MODE B: SINGLE-STAGE FINE CANDIDATE CANVAS ──
  const colX = [36, 412, 796, 1180]
  const nodeW = 282
  const targetW = 288

  // Column 0: TARGET LOCK
  const targetChips = [
    { text: props.quest.verifier_id || 'verifier' },
    { text: `${(props.quest.hard_constraints || []).length} 条硬约束` },
  ]
  if (activeBaselines.value.length) {
    targetChips.push({ text: `${activeBaselines.value.length} 条在役基线` })
  }
  nodes.push({
    id: '__target__',
    kind: 'target',
    tone: 'target',
    badge: 'TARGET LOCK · 硬边界',
    meta: `v${props.quest.revision || 1}`,
    title: props.quest.title,
    subtitle: props.quest.objective,
    chips: targetChips,
    x: colX[0],
    y: 120,
    w: targetW,
    h: 174,
  })

  // Organize candidates into logical columns:
  // Col 1: falsified / control / base proposals
  // Col 2: external exchange imports / pending / re_estimate
  // Col 3: GO winners & blind-tested finalists
  const colBuckets = [[], [], []]
  const sorted = [...props.candidates].sort((a, b) =>
    String(a.created_at || '').localeCompare(String(b.created_at || '')),
  )

  for (const c of sorted) {
    const tone = toneForCandidate(c)
    const pipe = pipeMap.value.get(c.candidate_id)
    const isImport = c.provenance?.mode === 'research_exchange_import'
    if (tone === 'go' || pipe?.stage3_blind || c.selected_for_delivery) {
      colBuckets[2].push(c)
    } else if (isImport || tone === 'pending') {
      colBuckets[1].push(c)
    } else {
      colBuckets[0].push(c)
    }
  }

  // If Col 1 is empty and Col 3 has items, shift nicely so there's no huge blank gap
  const activeCols = []
  for (let i = 0; i < 3; i++) {
    if (colBuckets[i].length > 0) activeCols.push({ origIdx: i, items: colBuckets[i] })
  }

  const candPos = new Map()
  const rowGap = 176
  activeCols.forEach((col, cIdx) => {
    const x = colX[cIdx + 1] || (colX[0] + (cIdx + 1) * 344)
    col.items.forEach((cand, rIdx) => {
      const y = 36 + rIdx * rowGap
      const tone = toneForCandidate(cand)
      const node = {
        id: cand.candidate_id,
        kind: 'candidate',
        candidate: cand,
        tone,
        badge: badgeForCandidate(cand),
        meta: cand.provenance?.mode === 'research_exchange_import' ? '外部导回' : `Score ${fmtNum(cand.score, 1)}`,
        title: cand.name,
        subtitle: cand.hypothesis || cand.evaluation?.summary || '',
        chips: chipsForCandidate(cand),
        x,
        y,
        w: nodeW,
        h: 148,
      }
      nodes.push(node)
      candPos.set(cand.candidate_id, node)
    })
  })

  // Also add standalone inbound exchange checkpoints that didn't create a candidate
  const standaloneCps = (props.exchangeCheckpoints || [])
    .filter((cp) => cp.direction === 'FORWARD_DERIVATION_IN' && !(cp.created_candidate_ids || []).length)
    .slice(0, 6)

  const cpColX = colX[Math.min(3, activeCols.length + 1)] || (36 + (activeCols.length + 1) * 344)
  standaloneCps.forEach((cp, idx) => {
    nodes.push({
      id: cp.checkpoint_id,
      kind: 'checkpoint',
      checkpoint: cp,
      tone: 'exchange',
      badge: `⇄ ${cp.source_platform}`,
      meta: cp.verdict_state,
      title: cp.title || '外部正向推导节点',
      subtitle: cp.summary || '',
      chips: [
        { text: `${(cp.claims || []).length} 条主张`, tone: 'ex' },
        { text: cp.verdict_state === 'CONFIRMED' ? '双证一致' : '待互证', tone: cp.verdict_state === 'CONFIRMED' ? 'go' : 'ex' },
      ],
      x: cpColX,
      y: 36 + idx * rowGap,
      w: nodeW,
      h: 146,
    })
  })

  // Center Target Lock vertically relative to all other nodes
  if (nodes.length > 1) {
    const others = nodes.slice(1)
    const minY = Math.min(...others.map((n) => n.y))
    const maxY = Math.max(...others.map((n) => n.y + n.h))
    nodes[0].y = Math.max(36, Math.round((minY + maxY) / 2 - nodes[0].h / 2))
  }

  // Build Curved Bezier Edges
  const nodeById = new Map(nodes.map((n) => [n.id, n]))
  const targetNode = nodes[0]

  for (const node of nodes.slice(1)) {
    let parent = targetNode
    let label = '逆向试车'
    if (node.kind === 'candidate') {
      const parentCandId = node.candidate?.provenance?.parent_candidate_id
      if (parentCandId && nodeById.has(parentCandId)) {
        parent = nodeById.get(parentCandId)
        label = node.candidate?.provenance?.mode === 'research_exchange_import' ? '⇄ 互证演进' : '迭代精炼'
      } else if (node.tone === 'go') {
        label = '硬边界放行'
      } else if (node.tone === 'falsified') {
        label = '证伪淘汰'
      } else if (node.tone === 'exchange') {
        label = '⇄ 外部导回'
      }
    } else if (node.kind === 'checkpoint') {
      const pId = node.checkpoint?.parent_candidate_id || node.checkpoint?.candidate_id
      if (pId && nodeById.has(pId)) parent = nodeById.get(pId)
      label = '⇄ 正向推导互证'
    }

    const x1 = parent.x + parent.w
    const y1 = parent.y + parent.h / 2
    const x2 = node.x
    const y2 = node.y + node.h / 2
    const dx = Math.max(54, Math.abs(x2 - x1) * 0.48)
    const path = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`
    const midX = (x1 + x2) / 2
    const midY = (y1 + y2) / 2
    edges.push({
      id: `${parent.id}__${node.id}`,
      from: parent.id,
      to: node.id,
      tone: node.tone,
      path,
      midX,
      midY,
      label,
      labelWidth: Math.max(66, label.length * 10 + 18),
    })
  }

  return { nodes, edges }
})

const filterTabs = computed(() => {
  const all = graphModel.value.nodes.filter((n) => n.kind !== 'target' && n.kind !== 'stage_milestone')
  return [
    { key: 'all', label: '全部节点', count: all.length },
    { key: 'go', label: '🟢 放行', count: all.filter((n) => n.tone === 'go').length },
    { key: 'falsified', label: '🔴 证伪', count: all.filter((n) => n.tone === 'falsified').length },
    { key: 'exchange', label: '🟣 外部互证', count: all.filter((n) => n.tone === 'exchange').length },
  ]
})

const visibleNodes = computed(() => {
  if (statusFilter.value === 'all') return graphModel.value.nodes
  return graphModel.value.nodes.filter(
    (n) => n.kind === 'target' || n.kind === 'stage_milestone' || n.tone === statusFilter.value,
  )
})

const visibleEdges = computed(() => {
  const ids = new Set(visibleNodes.value.map((n) => n.id))
  return graphModel.value.edges.filter((e) => ids.has(e.from) && ids.has(e.to))
})

const worldBounds = computed(() => {
  let maxX = 1100
  let maxY = 580
  for (const n of graphModel.value.nodes) {
    maxX = Math.max(maxX, n.x + n.w + 140)
    maxY = Math.max(maxY, n.y + n.h + 120)
  }
  return { width: maxX, height: maxY }
})

const worldStyle = computed(() => ({
  width: `${worldBounds.value.width}px`,
  height: `${worldBounds.value.height}px`,
  transform: `translate(${panX.value}px, ${panY.value}px) scale(${scale.value})`,
}))

const viewportBox = computed(() => {
  const el = viewportRef.value
  const vw = el ? el.clientWidth : 900
  const vh = el ? el.clientHeight : 540
  return {
    x: Math.max(0, -panX.value / scale.value),
    y: Math.max(0, -panY.value / scale.value),
    w: Math.min(worldBounds.value.width, vw / scale.value),
    h: Math.min(worldBounds.value.height, vh / scale.value),
  }
})

const selectedNode = computed(() =>
  graphModel.value.nodes.find((n) => n.id === selectedNodeId.value) || graphModel.value.nodes[0] || null,
)

const selectedCandidate = computed(() =>
  selectedNode.value?.kind === 'candidate' ? selectedNode.value.candidate : null,
)

const selectedCheckpoint = computed(() =>
  selectedNode.value?.kind === 'checkpoint' ? selectedNode.value.checkpoint : null,
)

const selectedPipeItem = computed(() =>
  selectedCandidate.value ? pipeMap.value.get(selectedCandidate.value.candidate_id) || null : null,
)

const selectedCandidateKpis = computed(() => {
  const cand = selectedCandidate.value
  if (!cand) return []
  const m = cand.evaluation?.metrics || {}
  const list = []
  if (m.sharpe !== undefined && m.sharpe !== null) {
    list.push({ label: '夏普比率', value: fmtNum(m.sharpe), tone: Number(m.sharpe) >= 0.7 ? 'go' : Number(m.sharpe) < 0 ? 'bad' : '' })
  }
  if (m.cagr_pct !== undefined && m.cagr_pct !== null) {
    list.push({ label: '年化 CAGR', value: `${fmtNum(m.cagr_pct, 2)}%`, tone: Number(m.cagr_pct) > 0 ? 'go' : 'bad' })
  }
  if (m.max_drawdown !== undefined && m.max_drawdown !== null) {
    list.push({ label: '最大回撤', value: fmtDd(m.max_drawdown) })
  }
  if (m.net_pnl !== undefined && m.net_pnl !== null) {
    list.push({ label: '1.5x 净利', value: fmtPnl(m.net_pnl), tone: Number(m.net_pnl) > 0 ? 'go' : 'bad' })
  }
  if (m.constraints_total !== undefined) {
    list.push({
      label: '硬约束达标',
      value: `${m.constraints_passed}/${m.constraints_total}`,
      tone: m.constraints_passed === m.constraints_total ? 'go' : 'bad',
    })
  }
  if (m.min_margin_pct !== undefined && m.min_margin_pct !== null) {
    list.push({
      label: '最小容差裕度',
      value: `${Number(m.min_margin_pct) >= 0 ? '+' : ''}${fmtNum(m.min_margin_pct, 1)}%`,
      tone: Number(m.min_margin_pct) >= 5 ? 'go' : 'bad',
    })
  }
  if (list.length < 2) {
    list.push({ label: '综合评分', value: fmtNum(cand.score, 1) })
    list.push({ label: '判定结论', value: cand.verdict || 'PENDING' })
  }
  return list.slice(0, 6)
})

const selectedEquityPoints = computed(() => {
  const rets = selectedCandidate.value?.evaluation?.daily_returns
  if (!Array.isArray(rets) || rets.length < 5) return ''
  let eq = 1.0
  const vals = [eq]
  const step = Math.max(1, Math.floor(rets.length / 120))
  for (let i = 0; i < rets.length; i += step) {
    const r = Number(rets[i]?.ret ?? rets[i]?.return ?? rets[i])
    if (Number.isFinite(r)) {
      eq *= 1 + r
      vals.push(eq)
    }
  }
  if (vals.length < 4) return ''
  const minV = Math.min(...vals)
  const maxV = Math.max(...vals)
  const span = Math.max(maxV - minV, 1e-6)
  return vals
    .map((v, i) => {
      const x = ((i / (vals.length - 1)) * 316 + 2).toFixed(1)
      const y = (68 - ((v - minV) / span) * 58).toFixed(1)
      return `${x},${y}`
    })
    .join(' ')
})

function selectNode(id) {
  selectedNodeId.value = id
  inspectorOpen.value = true
  const found = graphModel.value.nodes.find((n) => n.id === id)
  if (found?.kind === 'candidate') {
    emit('select-candidate', found.candidate.candidate_id)
  }
}

function openDrawerTab(tab) {
  if (drawerOpen.value && drawerTab.value === tab) {
    drawerOpen.value = false
    return
  }
  drawerTab.value = tab
  drawerOpen.value = true
}

function triggerNodeGuide() {
  if (!nodeRouteId.value) return
  emit('run-node-guide', {
    candidateId: selectedCandidate.value?.candidate_id || '',
    candidateName: selectedCandidate.value?.name || '',
    routeId: nodeRouteId.value,
    userPrompt: nodePrompt.value.trim(),
  })
  nodePrompt.value = ''
}

function startPan(ev) {
  if (ev.button !== 0) return
  isPanning.value = true
  panStart.value = { x: ev.clientX, y: ev.clientY, ox: panX.value, oy: panY.value }
}

function onPan(ev) {
  if (!isPanning.value) return
  panX.value = panStart.value.ox + (ev.clientX - panStart.value.x)
  panY.value = panStart.value.oy + (ev.clientY - panStart.value.y)
}

function endPan() {
  isPanning.value = false
}

function onWheel(ev) {
  const delta = ev.deltaY > 0 ? -0.08 : 0.08
  adjustZoom(delta)
}

function adjustZoom(delta) {
  scale.value = Math.max(0.45, Math.min(1.6, Number((scale.value + delta).toFixed(2))))
}

function fitToView() {
  const el = viewportRef.value
  if (!el) {
    scale.value = 0.88
    panX.value = 28
    panY.value = 28
    return
  }
  const vw = Math.max(320, el.clientWidth - 48)
  const vh = Math.max(260, el.clientHeight - 48)
  const s = Math.min(1.02, Math.max(0.5, Math.min(vw / worldBounds.value.width, vh / worldBounds.value.height)))
  scale.value = Number(s.toFixed(2))
  panX.value = 24
  panY.value = 24
}

function jumpFromMinimap(ev) {
  const rect = ev.currentTarget.getBoundingClientRect()
  const rx = (ev.clientX - rect.left) / rect.width
  const ry = (ev.clientY - rect.top) / rect.height
  const el = viewportRef.value
  const vw = el ? el.clientWidth : 800
  const vh = el ? el.clientHeight : 500
  panX.value = Math.round(vw / 2 - rx * worldBounds.value.width * scale.value)
  panY.value = Math.round(vh / 2 - ry * worldBounds.value.height * scale.value)
}

function verdictHeadline(cand) {
  const pipe = pipeMap.value.get(cand.candidate_id)
  if (pipe?.stage3_blind && pipe.stage3_blind.decay_passed === false) {
    return 'Stage 3 盲测衰减淘汰（未晋级）'
  }
  const map = {
    GO: 'GO · 通过确定性硬边界放行',
    RE_ESTIMATE: 'RE_ESTIMATE · 需收紧稳健性复测',
    NO_EFFECT: 'NO_EFFECT · 确定性证伪淘汰',
    FAIL_CLOSED: 'FAIL_CLOSED · 缺项或口径异常拦截',
    PENDING: 'PENDING · 待运行验真引擎',
  }
  return map[String(cand.verdict || 'PENDING').toUpperCase()] || cand.verdict
}

function fmtNum(v, digits = 2) {
  const n = Number(v)
  return Number.isFinite(n) ? n.toFixed(digits) : '—'
}

function fmtDd(v) {
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  return `${(n <= 1 ? n * 100 : n).toFixed(1)}%`
}

function fmtPnl(v) {
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  return `${n >= 0 ? '+' : ''}${Math.round(n).toLocaleString()}`
}

function setCanvasScope(nextScope) {
  canvasScope.value = nextScope
  statusFilter.value = 'all'
  nextTick(() => {
    if (nextScope === 'project' && props.quest) {
      selectedNodeId.value = `stage_${props.quest.quest_id}`
    } else if (props.candidates.length) {
      const winner = props.candidates.find((c) => c.verdict === 'GO') || props.candidates[0]
      selectedNodeId.value = winner.candidate_id
    } else {
      selectedNodeId.value = '__target__'
    }
    fitToView()
  })
}

function enterStageFineCanvas(questId, candidateId = '') {
  canvasScope.value = 'stage'
  if (questId && questId !== props.quest?.quest_id) {
    emit('switch-stage', { questId, candidateId, scope: 'stage' })
  } else {
    if (candidateId) selectedNodeId.value = candidateId
    nextTick(() => fitToView())
  }
}

watch(
  () => props.initialCanvasScope,
  (val) => {
    if (val === 'project' && (props.projectOverview?.stages?.length || 0) > 1) {
      setCanvasScope('project')
    } else if (val === 'stage') {
      setCanvasScope('stage')
    }
  },
)

watch(
  () => [props.quest?.quest_id, props.initialSelectedCandidateId],
  ([, initId]) => {
    if (canvasScope.value === 'project' && (props.projectOverview?.stages?.length || 0) > 1) {
      selectedNodeId.value = `stage_${props.quest?.quest_id || ''}`
    } else if (initId && props.candidates.some((c) => c.candidate_id === initId)) {
      selectedNodeId.value = initId
    } else if (props.candidates.length) {
      const winner = props.candidates.find((c) => c.verdict === 'GO') || props.candidates[0]
      selectedNodeId.value = winner.candidate_id
    } else {
      selectedNodeId.value = '__target__'
    }
    nextTick(() => fitToView())
  },
  { immediate: true },
)

onMounted(() => {
  nextTick(() => fitToView())
})
</script>

<style scoped>
.icanvas-root {
  --ic-bg: #f4f6fa;
  --ic-dot: rgba(15, 23, 42, 0.12);
  --ic-surface: #ffffff;
  --ic-surface-alt: #f8fafc;
  --ic-border: #e2e8f0;
  --ic-border-strong: #cbd5e1;
  --ic-ink: #0f172a;
  --ic-muted: #475569;
  --ic-subtle: #64748b;
  --ic-accent: #0284c7;
  --ic-accent-soft: rgba(2, 132, 199, 0.1);
  --ic-go: #059669;
  --ic-go-soft: rgba(5, 150, 105, 0.12);
  --ic-bad: #e11d48;
  --ic-bad-soft: rgba(225, 29, 72, 0.1);
  --ic-ex: #7c3aed;
  --ic-ex-soft: rgba(124, 58, 237, 0.1);
  --ic-warn: #d97706;
  --ic-warn-soft: rgba(217, 119, 6, 0.12);
  display: flex;
  flex-direction: column;
  height: calc(100vh - 118px);
  min-height: 620px;
  color: var(--ic-ink);
  background: var(--ic-bg);
}

.icanvas-root.is-dark {
  --ic-bg: #070b12;
  --ic-dot: rgba(148, 163, 184, 0.16);
  --ic-surface: #0f1726;
  --ic-surface-alt: #131d31;
  --ic-border: rgba(148, 163, 184, 0.18);
  --ic-border-strong: rgba(148, 163, 184, 0.34);
  --ic-ink: #e8eef8;
  --ic-muted: #9fb0c8;
  --ic-subtle: #788ba6;
  --ic-accent: #38bdf8;
  --ic-accent-soft: rgba(56, 189, 248, 0.16);
  --ic-go: #10b981;
  --ic-go-soft: rgba(16, 185, 129, 0.16);
  --ic-bad: #f43f5e;
  --ic-bad-soft: rgba(244, 63, 94, 0.16);
  --ic-ex: #a78bfa;
  --ic-ex-soft: rgba(167, 139, 250, 0.16);
  --ic-warn: #f59e0b;
  --ic-warn-soft: rgba(245, 158, 11, 0.16);
}

.ic-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 10px 16px;
  background: var(--ic-surface);
  border-bottom: 1px solid var(--ic-border);
  flex-wrap: wrap;
}

.ic-filters,
.ic-toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.ic-scope-switch {
  display: inline-flex;
  padding: 2px;
  border-radius: 999px;
  background: var(--ic-surface-alt);
  border: 1px solid var(--ic-border-strong);
  margin-right: 4px;
}

.ic-scope-btn {
  padding: 4px 11px;
  border-radius: 999px;
  border: none;
  background: transparent;
  color: var(--ic-muted);
  font-size: 12px;
  font-weight: 700;
  transition: all 0.14s ease;
}

.ic-scope-btn.is-active {
  background: var(--ic-accent);
  color: #ffffff;
}

.icanvas-root.is-dark .ic-scope-btn.is-active {
  color: #06101c;
}

.ic-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 11px;
  border-radius: 999px;
  border: 1px solid var(--ic-border);
  background: var(--ic-surface-alt);
  color: var(--ic-muted);
  font-size: 12.5px;
  font-weight: 600;
  transition: all 0.14s ease;
}

.ic-pill:hover {
  border-color: var(--ic-accent);
  color: var(--ic-ink);
}

.ic-pill.is-active {
  background: var(--ic-accent-soft);
  border-color: var(--ic-accent);
  color: var(--ic-accent);
}

.ic-pill-n {
  font-family: var(--mono);
  font-size: 12px;
}

.ic-action-btn {
  padding: 6px 12px;
  border-radius: 9px;
  border: 1px solid var(--ic-border-strong);
  background: var(--ic-surface-alt);
  color: var(--ic-ink);
  font-size: 12.5px;
  font-weight: 600;
  transition: all 0.14s ease;
}

.ic-action-btn:hover {
  border-color: var(--ic-accent);
  color: var(--ic-accent);
}

.ic-action-btn--ex {
  background: var(--ic-ex-soft);
  border-color: var(--ic-ex);
  color: var(--ic-ex);
}

.ic-action-btn--ex:hover {
  filter: brightness(1.08);
}

.ic-body {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}

.ic-stage-col {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.ic-viewport {
  flex: 1;
  position: relative;
  overflow: hidden;
  cursor: grab;
  user-select: none;
  background-color: var(--ic-bg);
  background-image: radial-gradient(var(--ic-dot) 1.25px, transparent 1.25px);
  background-size: 22px 22px;
}

.ic-viewport.is-panning {
  cursor: grabbing;
}

.ic-world {
  position: absolute;
  left: 0;
  top: 0;
  transform-origin: 0 0;
}

.ic-edges {
  position: absolute;
  inset: 0;
  pointer-events: none;
}

.ic-edge-path {
  stroke: var(--ic-border-strong);
  stroke-width: 2;
}

.ic-edge-path.is-go {
  stroke: var(--ic-go);
  stroke-width: 2.4;
}

.ic-edge-path.is-falsified {
  stroke: var(--ic-bad);
  stroke-dasharray: 6 4;
}

.ic-edge-path.is-exchange {
  stroke: var(--ic-ex);
  stroke-dasharray: 4 3;
  stroke-width: 2.2;
}

.ic-edge-pill-bg {
  fill: var(--ic-surface);
  stroke: var(--ic-border-strong);
  stroke-width: 1;
}

.ic-edge-pill-bg.is-go {
  stroke: var(--ic-go);
}

.ic-edge-pill-bg.is-falsified {
  stroke: var(--ic-bad);
}

.ic-edge-pill-bg.is-exchange {
  stroke: var(--ic-ex);
}

.ic-edge-pill-txt {
  font-size: 11px;
  font-weight: 600;
  fill: var(--ic-muted);
}

.ic-node {
  position: absolute;
  background: var(--ic-surface);
  border: 1.5px solid var(--ic-border);
  border-radius: 14px;
  padding: 13px 15px;
  cursor: pointer;
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.06);
  transition: border-color 0.15s ease, box-shadow 0.15s ease, transform 0.15s ease;
}

.icanvas-root.is-dark .ic-node {
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.36);
}

.ic-node:hover {
  transform: translateY(-2px);
  border-color: var(--ic-accent);
}

.ic-node.is-target {
  border-color: var(--ic-accent);
  box-shadow: 0 0 0 2px var(--ic-accent-soft), 0 10px 26px rgba(2, 132, 199, 0.12);
}

.ic-node.is-go {
  border-color: var(--ic-go);
}

.ic-node.is-falsified {
  border-color: var(--ic-bad);
  opacity: 0.9;
}

.ic-node.is-exchange {
  border-color: var(--ic-ex);
}

.ic-node.is-selected {
  box-shadow: 0 0 0 3px var(--ic-accent-soft), 0 12px 28px rgba(2, 132, 199, 0.22);
  border-color: var(--ic-accent);
}

.ic-node-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 7px;
}

.ic-node-badge {
  font-size: 11.5px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--ic-surface-alt);
  color: var(--ic-muted);
}

.ic-node-badge.is-target {
  background: var(--ic-accent-soft);
  color: var(--ic-accent);
}

.ic-node-badge.is-go {
  background: var(--ic-go-soft);
  color: var(--ic-go);
}

.ic-node-badge.is-falsified {
  background: var(--ic-bad-soft);
  color: var(--ic-bad);
}

.ic-node-badge.is-exchange {
  background: var(--ic-ex-soft);
  color: var(--ic-ex);
}

.ic-node-meta {
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--ic-subtle);
}

.ic-node-title {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
  line-height: 1.35;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.ic-node-sub {
  margin: 5px 0 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--ic-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.ic-node-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 9px;
}

.ic-chip {
  font-family: var(--mono);
  font-size: 11.5px;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--ic-surface-alt);
  border: 1px solid var(--ic-border);
  color: var(--ic-muted);
}

.ic-chip.is-go {
  background: var(--ic-go-soft);
  border-color: transparent;
  color: var(--ic-go);
}

.ic-chip.is-bad {
  background: var(--ic-bad-soft);
  border-color: transparent;
  color: var(--ic-bad);
}

.ic-chip.is-ex {
  background: var(--ic-ex-soft);
  border-color: transparent;
  color: var(--ic-ex);
}

/* Floating Zoom & Minimap */
.ic-zoom-dock {
  position: absolute;
  left: 14px;
  bottom: 14px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px;
  border-radius: 10px;
  background: var(--ic-surface);
  border: 1px solid var(--ic-border-strong);
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.12);
}

.ic-zbtn {
  width: 28px;
  height: 26px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--ic-ink);
  font-weight: 700;
}

.ic-zbtn:hover {
  background: var(--ic-accent-soft);
  color: var(--ic-accent);
}

.ic-zbtn--fit {
  width: auto;
  padding: 0 9px;
  font-size: 12px;
}

.ic-zval {
  font-family: var(--mono);
  font-size: 12px;
  min-width: 42px;
  text-align: center;
  color: var(--ic-muted);
}

.ic-minimap {
  position: absolute;
  right: 14px;
  bottom: 14px;
  width: 170px;
  height: 98px;
  border-radius: 10px;
  background: var(--ic-surface);
  border: 1px solid var(--ic-border-strong);
  padding: 5px;
  cursor: pointer;
  opacity: 0.92;
  box-shadow: 0 6px 18px rgba(15, 23, 42, 0.14);
}

.ic-minimap svg {
  width: 100%;
  height: 100%;
  display: block;
}

.ic-mm-node {
  fill: var(--ic-border-strong);
}

.ic-mm-node.is-target {
  fill: var(--ic-accent);
}

.ic-mm-node.is-go {
  fill: var(--ic-go);
}

.ic-mm-node.is-falsified {
  fill: var(--ic-bad);
}

.ic-mm-node.is-exchange {
  fill: var(--ic-ex);
}

.ic-mm-view {
  fill: var(--ic-accent-soft);
  stroke: var(--ic-accent);
  stroke-width: 12;
}

/* Bottom Expandable Drawer */
.ic-drawer {
  background: var(--ic-surface);
  border-top: 1px solid var(--ic-border);
  display: flex;
  flex-direction: column;
}

.ic-drawer-bar {
  height: 40px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 0 14px;
  gap: 12px;
}

.ic-drawer-tabs {
  display: flex;
  align-items: center;
  gap: 6px;
}

.ic-dtab {
  border: none;
  background: transparent;
  color: var(--ic-muted);
  font-size: 12.5px;
  font-weight: 600;
  padding: 6px 10px;
  border-radius: 7px;
}

.ic-dtab:hover {
  color: var(--ic-ink);
  background: var(--ic-surface-alt);
}

.ic-dtab.is-active {
  background: var(--ic-accent-soft);
  color: var(--ic-accent);
}

.ic-drawer-right {
  display: flex;
  align-items: center;
  gap: 12px;
}

.ic-drawer-focus {
  font-size: 12px;
  color: var(--ic-subtle);
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ic-drawer-toggle {
  border: 1px solid var(--ic-border);
  border-radius: 7px;
  background: var(--ic-surface-alt);
  color: var(--ic-muted);
  font-size: 12px;
  padding: 3px 10px;
}

.ic-drawer-body {
  height: 228px;
  overflow-y: auto;
  border-top: 1px solid var(--ic-border);
  padding: 14px 16px;
}

.ic-dgrid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

.ic-dlabel {
  font-size: 12px;
  font-weight: 700;
  color: var(--ic-subtle);
  text-transform: uppercase;
  letter-spacing: 0.04em;
  margin-bottom: 5px;
}

.ic-dtext {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--ic-ink);
}

.ic-dlist {
  margin: 4px 0 0;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.55;
}

.ic-code {
  margin: 0;
  padding: 10px 12px;
  border-radius: 9px;
  background: var(--ic-surface-alt);
  border: 1px solid var(--ic-border);
  font-family: var(--mono);
  font-size: 12px;
  max-height: 170px;
  overflow: auto;
}

.ic-prompt-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.ic-kv-pill {
  font-family: var(--mono);
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--ic-go-soft);
  color: var(--ic-go);
  font-weight: 600;
}

.ic-route-select {
  border-radius: 8px !important;
  border: 1px solid var(--ic-border-strong) !important;
  background: var(--ic-surface-alt) !important;
  color: var(--ic-ink) !important;
  font-size: 12.5px !important;
  padding: 5px 10px !important;
}

.ic-prompt-row {
  display: flex;
  gap: 10px;
}

.ic-prompt-input {
  flex: 1;
  border-radius: 10px !important;
  border: 1px solid var(--ic-border-strong) !important;
  background: var(--ic-surface-alt) !important;
  color: var(--ic-ink) !important;
  padding: 10px 13px !important;
  font-size: 13.5px !important;
}

.ic-send-btn {
  padding: 0 18px;
  border-radius: 10px;
  border: none;
  background: var(--ic-accent);
  color: #ffffff;
  font-size: 13px;
  font-weight: 700;
  white-space: nowrap;
}

.icanvas-root.is-dark .ic-send-btn {
  color: #06101c;
}

/* Right Domain Inspector */
.ic-inspector {
  width: 392px;
  flex: none;
  background: var(--ic-surface);
  border-left: 1px solid var(--ic-border);
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.ic-ins-head {
  padding: 14px 16px;
  border-bottom: 1px solid var(--ic-border);
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}

.ic-ins-title {
  margin: 6px 0 2px;
  font-size: 15.5px;
  font-weight: 750;
  line-height: 1.35;
}

.ic-ins-id {
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--ic-subtle);
}

.ic-close-btn {
  border: 1px solid var(--ic-border);
  background: var(--ic-surface-alt);
  color: var(--ic-muted);
  width: 28px;
  height: 28px;
  border-radius: 8px;
}

.ic-ins-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 14px 16px 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.ic-ins-banner {
  padding: 11px 13px;
  border-radius: 11px;
  border: 1px solid var(--ic-border);
  background: var(--ic-surface-alt);
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12.5px;
}

.ic-ins-banner strong {
  font-size: 13.5px;
}

.ic-ins-banner.is-go {
  background: var(--ic-go-soft);
  border-color: var(--ic-go);
}

.ic-ins-banner.is-falsified {
  background: var(--ic-bad-soft);
  border-color: var(--ic-bad);
}

.ic-ins-banner.is-exchange {
  background: var(--ic-ex-soft);
  border-color: var(--ic-ex);
}

.ic-ins-banner.is-target {
  background: var(--ic-accent-soft);
  border-color: var(--ic-accent);
}

.ic-kpi-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 8px;
}

.ic-kpi {
  background: var(--ic-surface-alt);
  border: 1px solid var(--ic-border);
  border-radius: 10px;
  padding: 9px 11px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.ic-kpi span {
  font-size: 12px;
  color: var(--ic-subtle);
}

.ic-kpi strong {
  font-family: var(--mono);
  font-size: 16px;
  font-weight: 700;
}

.ic-kpi strong.is-go {
  color: var(--ic-go);
}

.ic-kpi strong.is-bad {
  color: var(--ic-bad);
}

.ic-ins-sec {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ic-ins-list {
  margin: 0;
  padding-left: 18px;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--ic-ink);
}

.ic-base-row {
  padding: 8px 10px;
  border-radius: 9px;
  background: var(--ic-surface-alt);
  border: 1px solid var(--ic-border);
  font-size: 12.5px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.ic-spark-wrap {
  background: var(--ic-surface-alt);
  border: 1px solid var(--ic-border);
  border-radius: 10px;
  padding: 8px;
}

.ic-spark {
  width: 100%;
  height: 76px;
  display: block;
}

.ic-spark-axis {
  stroke: var(--ic-border-strong);
  stroke-dasharray: 3 3;
}

.ic-spark-line {
  stroke: var(--ic-accent);
  stroke-width: 2;
}

.ic-gate-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.ic-gchip {
  font-family: var(--mono);
  font-size: 11.5px;
  font-weight: 700;
  padding: 3px 8px;
  border-radius: 7px;
}

.ic-gchip.is-ok {
  background: var(--ic-go-soft);
  color: var(--ic-go);
}

.ic-gchip.is-warn {
  background: var(--ic-warn-soft);
  color: var(--ic-warn);
}

.ic-gchip.is-bad {
  background: var(--ic-bad-soft);
  color: var(--ic-bad);
}

.ic-blind-box {
  margin-top: 6px;
  padding: 8px 10px;
  border-radius: 9px;
  font-size: 12.5px;
}

.ic-blind-box.is-ok {
  background: var(--ic-go-soft);
  color: var(--ic-go);
}

.ic-blind-box.is-bad {
  background: var(--ic-bad-soft);
  color: var(--ic-bad);
}

.ic-checks {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.ic-check-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  padding: 6px 9px;
  border-radius: 8px;
  font-size: 12px;
  background: var(--ic-surface-alt);
  border: 1px solid var(--ic-border);
}

.ic-check-row.is-ok {
  border-left: 3px solid var(--ic-go);
}

.ic-check-row.is-bad {
  border-left: 3px solid var(--ic-bad);
}

.ic-mono {
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--ic-subtle);
}

.ic-fail-box {
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--ic-bad-soft);
  border: 1px solid var(--ic-bad);
  font-size: 12.5px;
}

.ic-fail-box ul {
  margin: 4px 0 0;
  padding-left: 16px;
}

.ic-ins-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-top: 4px;
}

.ic-ins-btn {
  padding: 8px 10px;
  border-radius: 9px;
  border: 1px solid var(--ic-border-strong);
  background: var(--ic-surface-alt);
  color: var(--ic-ink);
  font-size: 12.5px;
  font-weight: 600;
  transition: all 0.14s ease;
}

.ic-ins-btn:hover:not(:disabled) {
  border-color: var(--ic-accent);
  color: var(--ic-accent);
}

.ic-ins-btn--ex {
  grid-column: 1 / -1;
  background: var(--ic-ex-soft);
  border-color: var(--ic-ex);
  color: var(--ic-ex);
}

.ic-ins-btn.is-selected-btn {
  background: var(--ic-go-soft);
  border-color: var(--ic-go);
  color: var(--ic-go);
}

@media (max-width: 1080px) {
  .ic-inspector {
    width: 320px;
  }
  .ic-dgrid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 820px) {
  .ic-body {
    flex-direction: column;
  }
  .ic-inspector {
    width: 100%;
    max-height: 360px;
    border-left: none;
    border-top: 1px solid var(--ic-border);
  }
}
</style>
