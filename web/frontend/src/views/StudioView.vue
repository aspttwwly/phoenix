<template>
  <div class="workspace-page studio-page" :class="{ 'is-workbench': viewMode === 'workbench' }">
    <!-- ═══════════════════════════════════════════════════════════════ -->
    <!-- MODE 0: DOMAIN-AGNOSTIC PROJECT HUB (← 项目大厅)                -->
    <!-- ═══════════════════════════════════════════════════════════════ -->
    <StudioProjectHub
      v-if="viewMode === 'hub'"
      :projects="projects"
      :quests="quests"
      :templates="templates"
      :active-quest-id="activeQuestId"
      :busy="busy"
      :notice="notice"
      :error="error"
      @select-quest="handleSelectQuestFromHub"
      @create-quest="handleCreateQuestFromHub"
      @update-project-lifecycle="handleUpdateProjectLifecycle"
    />

    <!-- ═══════════════════════════════════════════════════════════════ -->
    <!-- MODE 1: CALM SLIM PROJECT-RAIL WORKBENCH SHELL                  -->
    <!-- ═══════════════════════════════════════════════════════════════ -->
    <div v-else class="st-shell" :class="{ 'is-dark': isDark }">
      <!-- Slim Left Project Rail (232px) -->
      <aside class="st-proj-rail" aria-label="项目与工作区导航">
        <div class="st-rail-top">
          <button type="button" class="st-hub-back" @click="viewMode = 'hub'">
            <span>← 项目大厅</span>
            <span class="st-rail-count">{{ projects.length || 1 }}</span>
          </button>
          <button type="button" class="st-rail-refresh" :disabled="loading" title="刷新当前项目" @click="refreshAll">
            <span class="refresh-symbol" :class="{ 'is-loading': loading }">↻</span>
          </button>
        </div>

        <!-- Active Project Identity + Multi-Stage Continuity Card -->
        <div v-if="quest" class="st-proj-card">
          <div class="st-proj-card-head">
            <span class="st-proj-domain" :class="`is-${quest.domain}`">{{ domainBadge(quest.domain) }}</span>
            <span
              v-if="projectOverview?.is_concluded"
              class="st-proj-state"
              :class="projectOverview.closure_outcome === 'completed' ? 'is-concluded-ok' : 'is-concluded-bad'"
            >
              <i aria-hidden="true"></i>
              {{ projectOverview.closure_label || '已完结' }}
            </span>
            <span v-else class="st-proj-state" :class="quest.status === 'frozen' ? 'is-frozen' : 'is-draft'">
              <i aria-hidden="true"></i>
              {{ quest.status === 'frozen' ? '已冻结' : '探索中' }}
            </span>
          </div>
          <h2 class="st-proj-title" :title="quest.project_title || quest.title">{{ quest.project_title || quest.title }}</h2>

          <!-- Stage Continuity Strip (S1..S5) -->
          <div v-if="(projectOverview?.stages?.length || 0) > 1" class="st-stage-strip" aria-label="当前项目演进阶段">
            <button
              v-for="st in projectOverview.stages"
              :key="st.quest_id"
              type="button"
              class="st-stage-chip"
              :class="{ 'is-active': st.quest_id === activeQuestId }"
              :title="`Stage ${st.stage_index}: ${st.title}${st.stage_milestone ? ' · ' + st.stage_milestone : ''}`"
              @click="selectQuest(st.quest_id)"
            >
              S{{ st.stage_index }}
            </button>
          </div>
          <div v-if="quest.stage_milestone" class="st-stage-note" :title="quest.stage_milestone">
            S{{ quest.stage_index || 1 }} · {{ quest.stage_milestone }}
          </div>

          <select
            v-if="projects.length > 1"
            :value="quest.project_id"
            class="st-proj-switcher"
            aria-label="切换研究项目"
            :disabled="loading"
            @change="switchProjectById($event.target.value)"
          >
            <option v-for="p in projects" :key="p.project_id" :value="p.project_id">
              {{ p.is_concluded ? `[${p.closure_label || '已完结'}] ` : '' }}{{ domainBadge(p.domain) }} · {{ p.title }} (S{{ p.stage_count }})
            </option>
          </select>

          <div class="st-proj-pulse">
            <div class="st-pp-item is-go"><span>放行</span><strong>{{ goCount }}</strong></div>
            <div class="st-pp-item is-bad"><span>证伪</span><strong>{{ falsifiedCount }}</strong></div>
            <div class="st-pp-item is-ex"><span>互证</span><strong>{{ exchangeCheckpoints.length }}</strong></div>
          </div>
        </div>

        <!-- 4 Clean Primary Workspaces -->
        <nav v-if="quest" class="st-rail-nav" role="tablist" aria-label="主工作区切换">
          <button
            type="button"
            role="tab"
            class="st-nav-item"
            :class="{ 'is-active': activeTab === 'canvas' }"
            :aria-selected="activeTab === 'canvas'"
            @click="activeTab = 'canvas'"
          >
            <span class="st-nav-ico" aria-hidden="true">⬡</span>
            <span class="st-nav-txt">逆向画布</span>
            <span class="st-nav-cnt">{{ candidates.length }}</span>
          </button>

          <button
            type="button"
            role="tab"
            class="st-nav-item"
            :class="{ 'is-active': activeTab === 'exchange' }"
            :aria-selected="activeTab === 'exchange'"
            @click="activeTab = 'exchange'"
          >
            <span class="st-nav-ico" aria-hidden="true">⇄</span>
            <span class="st-nav-txt">跨平台互证</span>
            <span class="st-nav-cnt">{{ exchangeCheckpoints.length }}</span>
          </button>

          <button
            type="button"
            role="tab"
            class="st-nav-item"
            :class="{ 'is-active': activeTab === 'debate' }"
            :aria-selected="activeTab === 'debate'"
            @click="activeTab = 'debate'"
          >
            <span class="st-nav-ico" aria-hidden="true">🏛</span>
            <span class="st-nav-txt">内部科研委员会</span>
            <span v-if="debatesCount !== null" class="st-nav-cnt">{{ debatesCount }}</span>
          </button>

          <button
            v-if="quest.domain === 'strategy'"
            type="button"
            role="tab"
            class="st-nav-item"
            :class="{ 'is-active': activeTab === 'factory' || activeTab === 'lab' }"
            :aria-selected="activeTab === 'factory' || activeTab === 'lab'"
            @click="activeTab = 'factory'"
          >
            <span class="st-nav-ico" aria-hidden="true">◈</span>
            <span class="st-nav-txt">方案对抗</span>
            <span class="st-nav-cnt">{{ factory?.pipeline?.total_prototypes || candidates.length }}</span>
          </button>

          <button
            type="button"
            role="tab"
            class="st-nav-item"
            :class="{ 'is-active': activeTab === 'memory' }"
            :aria-selected="activeTab === 'memory'"
            @click="activeTab = 'memory'"
          >
            <span class="st-nav-ico" aria-hidden="true">❖</span>
            <span class="st-nav-txt">共识与禁区</span>
            <span class="st-nav-cnt">{{ memories.length }}</span>
          </button>

          <button
            type="button"
            role="tab"
            class="st-nav-item"
            :class="{ 'is-active': activeTab === 'diary' }"
            :aria-selected="activeTab === 'diary'"
            @click="activeTab = 'diary'"
          >
            <span class="st-nav-ico" aria-hidden="true">✎</span>
            <span class="st-nav-txt">研发日记</span>
            <span v-if="diaryDaysCount !== null" class="st-nav-cnt">{{ diaryDaysCount }}d</span>
          </button>
        </nav>

        <!-- Quiet Secondary Shortcuts (active when inside Contract or Classic Lab) -->
        <div v-if="quest && (activeTab === 'contract' || activeTab === 'lab')" class="st-rail-subnote">
          <span>当前视图：{{ activeTab === 'contract' ? '课题契约编辑' : '经典推演舱' }}</span>
          <button type="button" @click="activeTab = 'canvas'">返回逆向画布</button>
        </div>

        <!-- Bottom Pinned Infrastructure Trigger (Tucked Ops) -->
        <div class="st-rail-foot">
          <button
            type="button"
            class="st-infra-trigger"
            :aria-expanded="infraModalOpen"
            @click="infraModalOpen = !infraModalOpen"
          >
            <span>⚙ 引擎与模型槽</span>
            <span class="st-infra-dots" aria-hidden="true">
              <i class="is-di" :class="{ 'is-on': deepInferTelemetry?.deepseek_route?.available }" title="DeepInfer"></i>
              <i class="is-jev" :class="{ 'is-on': jevStatus.configured }" title="JEV"></i>
            </span>
          </button>
        </div>
      </aside>

      <!-- Main Clean Research Stage -->
      <main class="st-stage">
        <!-- Global Status Alerts -->
        <div v-if="error || notice" class="st-stage-alerts">
          <p v-if="error" class="st-alert st-alert--error" role="alert">{{ error }}</p>
          <p v-if="notice" class="st-alert st-alert--ok" role="status" aria-live="polite">{{ notice }}</p>
        </div>

        <!-- Tucked Infrastructure Slide-Over Modal (⚙ 引擎与模型槽) -->
        <div v-if="infraModalOpen" class="st-infra-backdrop" @click="infraModalOpen = false">
          <section class="st-infra-drawer" role="dialog" aria-label="引擎与模型槽" @click.stop>
            <header class="st-infra-head">
              <div>
                <div class="st-infra-kicker">PHOENIX INFRASTRUCTURE &amp; GOVERNANCE</div>
                <h3>引擎、模型槽与课题契约</h3>
              </div>
              <button type="button" class="st-infra-close" @click="infraModalOpen = false">✕</button>
            </header>

            <div class="st-infra-grid">
              <button type="button" class="st-infra-tile" @click="infraModalOpen = false; openDeepInferPanel()">
                <div class="st-it-top">
                  <strong>DeepInfer 引擎与 KV 缓存</strong>
                  <span class="st-it-tag" :class="deepInferTelemetry?.deepseek_route?.available ? 'is-ok' : ''">
                    {{ (deepInferTelemetry?.summary?.total_calls || 0) > 0
                      ? `缓存 ${Math.round((deepInferTelemetry.summary.overall_cache_hit_rate || 0) * 100)}%`
                      : '探针就绪' }}
                  </span>
                </div>
                <p>查看前缀缓存命中率、确定性 Seed 控制、成本节省与两轮缓存实测探针。</p>
              </button>

              <button type="button" class="st-infra-tile" @click="infraModalOpen = false; govPanelOpen = true">
                <div class="st-it-top">
                  <strong>模型治理与生命周期</strong>
                  <span class="st-it-tag">{{ modelGovernance?.counts?.active || 0 }} 活跃</span>
                </div>
                <p>管理接入路由（Qwen / DeepSeek / GPT / Gemini）、金丝雀检验与模型退场标记。</p>
              </button>

              <button type="button" class="st-infra-tile" @click="infraModalOpen = false; openJevPanel()">
                <div class="st-it-top">
                  <strong>JEV System One 哨兵</strong>
                  <span class="st-it-tag" :class="jevStatus.configured ? 'is-ok' : ''">
                    {{ jevStatus.configured ? '已配置' : '未配置' }}
                  </span>
                </div>
                <p>配置外部规则与定义一致性审查 API 密钥，对候选假设进行预检拦截。</p>
              </button>

              <button type="button" class="st-infra-tile" @click="infraModalOpen = false; activeTab = 'contract'">
                <div class="st-it-top">
                  <strong>课题契约与硬边界</strong>
                  <span class="st-it-tag">v{{ quest?.revision || 1 }}</span>
                </div>
                <p>查看、解锁修订或冻结研究目标、不可妥协硬约束、验真门禁与探索预算。</p>
              </button>

              <button type="button" class="st-infra-tile" @click="infraModalOpen = false; activeTab = 'lab'">
                <div class="st-it-top">
                  <strong>经典自动推演与多轮循环舱</strong>
                  <span class="st-it-tag">3D / 流道</span>
                </div>
                <p>打开经典粒子筛选流道、3D 谱系舱、多轮自动发散循环与影子账本视图。</p>
              </button>

              <button type="button" class="st-infra-tile" :disabled="!!busy || !quest" @click="infraModalOpen = false; openBlueprint()">
                <div class="st-it-top">
                  <strong>导出可落地交付蓝图 (.md)</strong>
                  <span class="st-it-tag">交付包</span>
                </div>
                <p>将精选放行候选汇总为标准化 Markdown 交付蓝图并支持一键下载。</p>
              </button>
            </div>

            <div class="st-infra-sys">
              <span>系统运维直达</span>
              <div class="st-infra-sys-links">
                <RouterLink to="/metrics" @click="infraModalOpen = false">调用指标 ↗</RouterLink>
                <RouterLink to="/operations" @click="infraModalOpen = false">运行与恢复 ↗</RouterLink>
                <RouterLink to="/settings" @click="infraModalOpen = false">系统设置 ↗</RouterLink>
              </div>
            </div>
          </section>
        </div>

        <!-- Existing Tucked Tool Modals (100% Preserved) -->
        <StudioJevPanel
          v-if="jevPanelOpen"
          :status="jevStatus"
          :quest="quest"
          :selected-candidate="selectedCandidate"
          @close="jevPanelOpen = false"
          @status-updated="jevStatus = $event"
        />

        <StudioModelGovPanel
          v-if="govPanelOpen"
          :quest="quest"
          :governance="modelGovernance"
          @close="govPanelOpen = false"
          @updated="refreshAll"
        />

        <StudioDeepSeekPanel
          v-if="deepInferPanelOpen"
          :quest="quest"
          :deterministic="deterministicMode"
          :seed="deterministicSeed"
          @close="deepInferPanelOpen = false"
          @update:deterministic="setDeterministicMode"
          @update:seed="setDeterministicSeed"
          @telemetry-updated="deepInferTelemetry = $event"
        />

        <!-- Blueprint Export Drawer -->
        <section v-if="blueprintData" class="panel-accent st-drawer st-stage-padded">
          <div class="st-drawer-head">
            <h3 class="st-h3">可落地交付蓝图（{{ blueprintData.winners_count }} 项精选候选）</h3>
            <div class="st-row-gap">
              <button type="button" class="btn-ignition st-btn-sm" @click="copyText(blueprintData.markdown, '交付蓝图已复制。')">复制 Markdown</button>
              <button type="button" class="btn-tech st-btn-sm" @click="downloadBlueprint">下载 .md</button>
              <button type="button" class="st-link-btn" @click="blueprintData = null">关闭 ×</button>
            </div>
          </div>
          <pre class="st-output">{{ blueprintData.markdown }}</pre>
        </section>

        <!-- ═══════════════════════════════════════════════════════════════ -->
        <!-- WORKSPACE 1 (DEFAULT): INFINITE 2D INVERSE FALSIFICATION CANVAS -->
        <!-- ═══════════════════════════════════════════════════════════════ -->
        <StudioInverseCanvas
          v-if="quest && activeTab === 'canvas'"
          :quest="quest"
          :project-overview="projectOverview"
          :initial-canvas-scope="canvasScope"
          :candidates="candidates"
          :factory="factory"
          :exchange-checkpoints="exchangeCheckpoints"
          :routes="routes"
          :initial-selected-candidate-id="selectedCandidateId"
          :busy="busy"
          @select-candidate="selectedCandidateId = $event"
          @switch-stage="handleSwitchStageFromCanvas"
          @fork-candidate="handleForkCandidateFromCanvas"
          @create-branch="handleCreateManualBranchFromCanvas"
          @open-exchange="handleOpenExchange"
          @open-contract="activeTab = 'contract'"
          @open-classic-lab="activeTab = 'lab'"
          @verify-candidate="reverifyCandidateById"
          @run-jev="runCandidateJevById"
          @select-delivery="toggleSelectForDelivery"
          @run-node-guide="handleRunNodeGuide"
        />

        <!-- ═══════════════════════════════════════════════════════════════ -->
        <!-- WORKSPACE 2: BIDIRECTIONAL CROSS-PLATFORM RESEARCH EXCHANGE     -->
        <!-- ═══════════════════════════════════════════════════════════════ -->
        <StudioExchangePanel
          v-else-if="quest && activeTab === 'exchange'"
          :quest="quest"
          :candidates="candidates"
          :checkpoints="exchangeCheckpoints"
          :daily-relay="dailyRelay"
          :routes="routes"
          :focus-candidate-id="exchangeFocusCandidateId"
          @updated="refreshAll"
          @locate-candidate="jumpToCandidate"
          @promote-memory="handlePromoteExchangeMemory"
        />

        <!-- ═══════════════════════════════════════════════════════════════ -->
        <!-- WORKSPACE 2A: INTERNAL MULTI-MODEL COMMITTEE DEBATE COCKPIT     -->
        <!-- ═══════════════════════════════════════════════════════════════ -->
        <StudioDebatePanel
          v-else-if="quest && activeTab === 'debate'"
          :quest="quest"
          :routes="routes"
          @updated="refreshAll"
          @locate-candidate="jumpToCandidate"
          @promote-memory="handlePromoteExchangeMemory"
          @debates-loaded="debatesCount = $event"
        />

        <!-- ═══════════════════════════════════════════════════════════════ -->
        <!-- WORKSPACE 2B: EMBEDDED LIVING RESEARCH DIARY (MARKDOWN + KATEX) -->
        <!-- ═══════════════════════════════════════════════════════════════ -->
        <StudioDiaryPanel
          v-else-if="quest && activeTab === 'diary'"
          :quest="quest"
          @days-loaded="diaryDaysCount = $event"
        />

        <!-- ═══════════════════════════════════════════════════════════════ -->
        <!-- WORKSPACE 3 (CLASSIC LAB): MULTI-MODEL DIVERGE / AUTO-LOOP      -->
        <!-- ═══════════════════════════════════════════════════════════════ -->
        <div v-if="quest && activeTab === 'lab'" class="st-stack st-stage-padded">
          <div class="st-subbar">
            <div class="st-subbar-tabs">
              <button type="button" class="st-subpill" @click="activeTab = 'factory'">◈ 策略工厂对抗舱 (F1/Pareto/ICU/M600)</button>
              <button type="button" class="st-subpill is-active" @click="activeTab = 'lab'">◎ 经典推演与多轮自动循环舱</button>
            </div>
            <button type="button" class="st-link-btn" @click="activeTab = 'canvas'">← 返回 2D 逆向画布</button>
          </div>
      <!-- Visual Instrument Deck (Concept A Sieve <-> Concept B Blueprint) -->
      <div v-if="visualFullscreen" class="st-canvas-backdrop" @click="visualFullscreen = false"></div>
      <div class="st-instrument-deck" :class="{ 'is-fullscreen': visualFullscreen }">
        <div class="st-instrument-head" :class="{ 'is-collapsed': !visualExpanded }">
          <div class="st-mode-switch" role="group" aria-label="实验室视觉仪表切换">
            <span
              class="st-mode-slider"
              :class="{
                'is-second': labVisualMode === 'lineage3d',
                'is-third': labVisualMode === 'blueprint',
              }"
              aria-hidden="true"
            ></span>
            <button
              type="button"
              class="st-mode-btn"
              :class="{ 'is-active': labVisualMode === 'sieve' }"
              @click="setLabVisualMode('sieve')"
            >
              A · 粒子筛选流道
            </button>
            <button
              type="button"
              class="st-mode-btn"
              :class="{ 'is-active': labVisualMode === 'lineage3d' }"
              @click="setLabVisualMode('lineage3d')"
            >
              B · 3D 推演舱
            </button>
            <button
              type="button"
              class="st-mode-btn"
              :class="{ 'is-active': labVisualMode === 'blueprint' }"
              @click="setLabVisualMode('blueprint')"
            >
              C · 解空间靶区蓝图
            </button>
          </div>

          <div class="st-row-gap">
            <span v-if="selectedGuideRoute" class="st-sub">
              当前引导源：<strong>{{ selectedGuideRoute.display_model }}</strong>
            </span>
            <button
              v-if="visualExpanded"
              type="button"
              class="st-pill st-pill--compact"
              :title="visualFullscreen ? '退出全屏展开（Esc）' : '铺满整个窗口查看全部候选轨迹'"
              @click="visualFullscreen = !visualFullscreen"
            >
              {{ visualFullscreen ? '✕ 退出全屏' : '⛶ 全屏展开' }}
            </button>
            <button type="button" class="st-link-btn" @click="toggleVisualExpanded">
              {{ visualExpanded ? '收起画布 ▴' : '展开画布 ▾' }}
            </button>
          </div>
        </div>

        <Transition name="st-canvas-swap" mode="out-in">
          <StudioSieveCanvas
            v-if="visualExpanded && labVisualMode === 'sieve'"
            key="sieve"
            :quest="quest"
            :candidates="candidates"
            :shadow-tracks="shadowTracks"
            :model-governance="modelGovernance"
            :selected-candidate-id="selectedCandidate?.candidate_id || ''"
            :active-route-id="guideRouteId"
            :is-running="isLoopRunning"
            @select-candidate="handleSelectCandidateFromCanvas"
            @select-route="handleSelectRouteFromCanvas"
          />

          <StudioLineage3DCanvas
            v-else-if="visualExpanded && labVisualMode === 'lineage3d'"
            key="lineage3d"
            :graph="lineageGraph"
            :scope="lineageScope"
            :selected-candidate-id="selectedCandidate?.candidate_id || ''"
            @change-scope="changeLineageScope"
            @locate-candidate="handleLocateFromLineage"
          />

          <StudioBlueprintCanvas
            v-else-if="visualExpanded && labVisualMode === 'blueprint'"
            key="blueprint"
            :quest="quest"
            :candidates="candidates"
            :memories="memories"
            :shadow-tracks="shadowTracks"
            :selected-candidate-id="selectedCandidate?.candidate_id || ''"
            @select-candidate="handleSelectCandidateFromCanvas"
          />
        </Transition>
      </div>

      <!-- Compact 2-Row Multi-Model Control Cockpit -->
      <section class="panel st-control-bar">
        <!-- Row 1: Equal Guidance by ANY model or external platform -->
        <div class="st-ctrl-row">
          <span class="st-ctrl-tag">开局 / 跨界引导</span>
          <select v-model="guideRouteId" class="st-select st-select-wide" :disabled="!!busy">
            <optgroup label="四条主模型路线（均可平等引导）">
              <option v-for="r in primaryRoutes" :key="r.route_id" :value="r.route_id">
                {{ r.display_model }} · {{ r.client_name }}（{{ shortCap(r.capability_status) }}）
              </option>
            </optgroup>
            <optgroup v-if="alternateRoutes.length" label="其他模型 / API 路线">
              <option v-for="r in alternateRoutes" :key="r.route_id" :value="r.route_id">
                {{ r.label }}
              </option>
            </optgroup>
          </select>
          <input
            v-model="focusNote"
            class="st-input st-grow"
            placeholder="本轮方向聚焦提示（可选，如：重点探索 2c z收敛或控制论阻尼判据）"
            :disabled="!!busy"
          />
          <button type="button" class="btn-tech st-btn-sm" :disabled="!!busy" @click="triggerSingleGuidance">
            {{
              busy === 'guide'
                ? '引导中…'
                : selectedGuideRoute?.dispatch_mode === 'manual_handoff'
                  ? '生成跨界引导包'
                  : '单轮引导发散'
            }}
          </button>
          <button type="button" class="st-link-btn" @click="externalDrawerOpen = !externalDrawerOpen">
            {{ externalDrawerOpen ? '收起导入 ▴' : '导入外部提案 ▾' }}
          </button>
        </div>

        <!-- Row 2: Bounded Multi-Round Auto-Loop -->
        <div class="st-ctrl-row st-ctrl-row--loop">
          <span class="st-ctrl-tag">多轮自动实验</span>
          <div class="st-route-checks">
            <label v-for="r in automaticRoutes" :key="r.route_id" class="st-check-chip" :class="{ 'is-checked': loopForm.divergerRouteIds.includes(r.route_id) }">
              <input v-model="loopForm.divergerRouteIds" type="checkbox" :value="r.route_id" :disabled="isLoopRunning" />
              <span>{{ r.display_model }}</span>
            </label>
          </div>

          <select v-model="loopForm.reviewerRouteId" class="st-select st-select-mid" :disabled="isLoopRunning" title="红队审查模型（可选）">
            <option value="">红队：仅内置验证器</option>
            <option v-for="r in automaticRoutes" :key="r.route_id" :value="r.route_id">
              红队：{{ r.display_model }}
            </option>
          </select>

          <select v-model.number="loopForm.maxRounds" class="st-select st-select-xs" :disabled="isLoopRunning" title="自动迭代轮次">
            <option :value="1">1 轮</option>
            <option :value="2">2 轮</option>
            <option :value="3">3 轮</option>
            <option :value="4">4 轮</option>
          </select>

          <label
            class="st-check-chip"
            :class="{ 'is-checked': deterministicMode }"
            title="开启 DeepInfer 确定性复现模式（temperature=0 + 固定 seed + 记录 system_fingerprint）"
          >
            <input
              type="checkbox"
              :checked="deterministicMode"
              :disabled="isLoopRunning"
              @change="setDeterministicMode($event.target.checked)"
            />
            <span>🔒 复现模式</span>
          </label>

          <button
            v-if="!isLoopRunning"
            type="button"
            class="btn-ignition st-btn-sm st-launch-btn"
            :disabled="!!busy || !loopForm.divergerRouteIds.length"
            @click="startAutoLoop"
          >
            {{ busy === 'loop' ? '启动中…' : '▶ 启动多轮发散-证伪' }}
          </button>
          <button v-else type="button" class="btn-tech st-btn-sm st-stop-btn" @click="stopAutoLoop">
            ■ 停止实验
          </button>
        </div>

        <!-- Live Run Progress Strip -->
        <div v-if="latestRun" class="st-run-strip" :class="`st-run-strip--${latestRun.status}`">
          <div class="st-run-head">
            <span class="st-badge" :class="runBadgeClass(latestRun.status)">{{ runStatusLabel(latestRun.status) }}</span>
            <strong class="st-small">{{ latestRun.progress }}</strong>
            <span class="st-sub">
              轮次 {{ latestRun.current_round }}/{{ latestRun.max_rounds }} · 模型调用 {{ latestRun.model_calls }} · 已证伪评估 {{ latestRun.candidates_evaluated }}
            </span>
          </div>
          <div v-if="latestRun.round_logs?.length" class="st-round-logs">
            <div v-for="(lg, idx) in latestRun.round_logs" :key="idx" class="st-round-log">
              <span class="st-mono-tag">R{{ lg.round }}</span>
              <span v-if="lg.route" class="st-sub">{{ lg.route }}（实际：{{ lg.actual_model || '未确认' }}）</span>
              <span>{{ lg.summary }}</span>
              <span v-if="lg.reviewer_note" class="st-sub">· 红队：{{ lg.reviewer_note }}</span>
            </div>
          </div>
          <p v-if="latestRun.error" class="st-err-inline">{{ latestRun.error }}</p>
        </div>
      </section>

      <!-- Forward Shadow Tracking Panel (Plan 1: Hash-Locked Forward Paper Book) -->
      <section v-if="activeShadowTrack" class="panel p-4 st-shadow-panel">
        <div class="st-drawer-head">
          <div class="st-row-gap">
            <span class="st-oos-tag">FORWARD SHADOW</span>
            <select
              v-if="shadowTracks.length > 1"
              :value="activeShadowTrack.track_id"
              class="st-select-mid"
              aria-label="切换前向影子账本"
              @change="selectedShadowTrackId = $event.target.value"
            >
              <option v-for="t in shadowTracks" :key="t.track_id" :value="t.track_id">
                {{ t.label }}
              </option>
            </select>
            <h3 v-else class="st-h3">{{ activeShadowTrack.label }}</h3>
            <span class="st-badge st-badge--go">锁定自 {{ activeShadowTrack.start_date }}</span>
          </div>
          <div class="st-row-gap">
            <span v-if="activeShadowTrack.last_refresh" class="st-sub">
              快照 {{ activeShadowTrack.last_refresh.snapshot_date }} · 最新行情 {{ activeShadowTrack.last_refresh.last_data_day }} · 前向 {{ activeShadowTrack.last_refresh.forward_days }} 交易日
            </span>
            <button
              type="button"
              class="btn-tech st-btn-xs"
              :disabled="!!busy"
              @click="refreshShadowTrack(activeShadowTrack)"
            >
              {{ busy === 'shadow' ? '记账中…' : '↻ 刷新影子记账' }}
            </button>
            <button
              type="button"
              class="btn-ignition st-btn-xs"
              :disabled="!!busy"
              title="从 Orange Pi 5 Plus 拉取最新日线并自动刷新前向影子账本"
              @click="syncShadowData(activeShadowTrack)"
            >
              {{ busy === 'shadow-sync' ? '更新数据中…' : '更新数据' }}
            </button>
          </div>
        </div>

        <p v-if="activeShadowTrack.last_refresh?.status_note" class="st-sub">
          {{ activeShadowTrack.last_refresh.status_note }}
        </p>

        <div v-if="activeShadowTrack.last_refresh" class="overflow-x-auto">
          <table class="st-table">
            <thead>
              <tr>
                <th>跟踪策略（SHA-256 锁定）</th>
                <th>前向净利</th>
                <th>收益率</th>
                <th>最大回撤</th>
                <th>已平仓 / 胜率</th>
                <th>在持仓</th>
                <th>次日开盘指令</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="entry in activeShadowTrack.last_refresh.entries || []"
                :key="entry.candidate_id"
              >
                <td>
                  <span class="st-badge" :class="entry.role === 'primary' ? 'st-badge--go' : 'st-badge--re'">
                    {{ entry.role === 'primary' ? '主线' : '挑战者' }}
                  </span>
                  <strong class="st-small" style="margin-left:6px">{{ entry.name }}</strong>
                  <span class="st-sub" style="margin-left:6px">
                    <code>{{ shadowEntryHash(activeShadowTrack, entry.candidate_id) }}</code>
                  </span>
                </td>
                <td class="st-mono" :class="entry.net_pnl >= 0 ? 'st-pos' : 'st-neg'">{{ fmtSigned(entry.net_pnl) }}</td>
                <td class="st-mono">{{ ((entry.net_return || 0) * 100).toFixed(2) }}%</td>
                <td class="st-mono">{{ ((entry.max_drawdown || 0) * 100).toFixed(2) }}%</td>
                <td class="st-mono">{{ entry.closed_trades }} 笔 / {{ Math.round((entry.win_rate || 0) * 100) }}%</td>
                <td class="st-mono">{{ (entry.open_positions || []).length }} 只</td>
                <td class="st-sub">{{ formatPendingOrders(entry.pending_orders) }}</td>
              </tr>
              <tr v-if="activeShadowTrack.last_refresh.baseline" class="st-shadow-base-row">
                <td><strong class="st-small">{{ activeShadowTrack.last_refresh.baseline.name }}</strong> <span class="st-sub">（对照）</span></td>
                <td class="st-mono" :class="activeShadowTrack.last_refresh.baseline.net_pnl >= 0 ? 'st-pos' : 'st-neg'">
                  {{ fmtSigned(activeShadowTrack.last_refresh.baseline.net_pnl) }}
                </td>
                <td class="st-mono">{{ ((activeShadowTrack.last_refresh.baseline.net_return || 0) * 100).toFixed(2) }}%</td>
                <td class="st-mono">{{ ((activeShadowTrack.last_refresh.baseline.max_drawdown || 0) * 100).toFixed(2) }}%</td>
                <td class="st-mono">
                  {{ activeShadowTrack.last_refresh.baseline.closed_trades }} 笔 / {{ Math.round((activeShadowTrack.last_refresh.baseline.win_rate || 0) * 100) }}%
                </td>
                <td class="st-mono">{{ (activeShadowTrack.last_refresh.baseline.open_positions || []).length }} 只</td>
                <td class="st-sub">{{ formatPendingOrders(activeShadowTrack.last_refresh.baseline.pending_orders) }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <details v-if="activeShadowTrack.last_refresh" class="st-details">
          <summary class="st-link-summary">查看锁定规则、当前在持仓位与已平仓流水</summary>
          <div class="st-stack-sm mt-2">
            <ul class="st-bullet">
              <li v-for="(rule, i) in activeShadowTrack.rules || []" :key="i">{{ rule }}</li>
            </ul>
            <div v-for="entry in activeShadowTrack.last_refresh.entries || []" :key="`pos-${entry.candidate_id}`" class="st-sub">
              <strong>{{ entry.name }}：</strong>
              <span v-if="(entry.open_positions || []).length">
                持仓 {{ entry.open_positions.map((p) => `${p.symbol} ${p.qty}股(入${p.entry}/现${p.mark}/浮盈${fmtSigned(p.unrealized_pnl)})`).join('；') }}
              </span>
              <span v-else>当前空仓</span>
              <span v-if="(entry.trades || []).length">
                ｜近期平仓：{{ entry.trades.slice(-5).map((t) => `${t.day} ${t.symbol} ${fmtSigned(t.pnl)}${t.is_stop ? '[止损]' : ''}`).join('；') }}
              </span>
            </div>
          </div>
        </details>
      </section>

      <!-- External Guidance Packet + Universal Import Drawer (Antigravity Gemini 4 Neon / Any Model) -->
      <section v-if="externalDrawerOpen" class="panel st-drawer st-two-col">
        <div class="st-stack-sm">
          <div class="st-drawer-head">
            <h4 class="st-h4">跨界发散提示包（可交给 Antigravity · Gemini 4 Neon 或任意外部模型）</h4>
            <div class="st-row-gap">
              <button type="button" class="btn-tech st-btn-xs" :disabled="!!busy" @click="generateExternalPacket">刷新提示包</button>
              <button v-if="guidancePacket" type="button" class="btn-ignition st-btn-xs" @click="copyText(guidancePacket.prompt, '跨界引导包已复制。')">复制提示包</button>
            </div>
          </div>
          <pre v-if="guidancePacket" class="st-output st-output--short">{{ guidancePacket.prompt }}</pre>
          <p v-else class="st-sub">点击「刷新提示包」生成带契约硬约束与 20 条避坑记忆的标准跨界发散提示。</p>
        </div>

        <div class="st-stack-sm">
          <h4 class="st-h4">导入外部模型提案（JSON / ```json 代码块，自动进入验证器证伪）</h4>
          <div class="st-row-gap">
            <input v-model="importForm.sourceLabel" class="st-input st-grow" placeholder="必填：来源模型/平台标签（如 Claude Opus 5.5 / Gemini 4 Neon）" />
            <input v-model="importForm.actualModel" class="st-input st-select-mid" placeholder="实际模型名（可选）" />
          </div>
          <textarea
            v-model="importForm.rawText"
            rows="6"
            class="st-input"
            placeholder='粘贴外部模型返回的 JSON（{"hypotheses": [...]}），导入后立即由本机验证器打分并可继续多轮自动迭代'
          ></textarea>
          <div class="st-row-gap">
            <button type="button" class="btn-ignition st-btn-sm" :disabled="!!busy || !importForm.sourceLabel.trim() || !importForm.rawText.trim()" @click="submitExternalImport">
              {{ busy === 'import' ? '验证中…' : '导入并自动证伪' }}
            </button>
            <button type="button" class="st-link-btn" @click="externalDrawerOpen = false">收起</button>
          </div>
        </div>
      </section>

      <!-- Two-Column Shortlist + Candidate Diagnostic Panel -->
      <div class="st-cockpit">
        <!-- Left Rail: Curated Shortlist / All Candidates -->
        <aside class="panel st-rail">
          <div class="st-rail-head">
            <div class="st-filter-tabs">
              <button type="button" class="st-filter-btn" :class="{ 'is-active': candidateFilter === 'shortlist' }" @click="candidateFilter = 'shortlist'">
                精选 {{ shortlist.length }}
              </button>
              <button type="button" class="st-filter-btn" :class="{ 'is-active': candidateFilter === 'all' }" @click="candidateFilter = 'all'">
                全部 {{ candidates.length }}
              </button>
            </div>
          </div>

          <div class="st-cand-list">
            <button
              v-for="cand in visibleCandidates"
              :key="cand.candidate_id"
              type="button"
              class="st-cand-item"
              :class="{ 'is-selected': selectedCandidateId === cand.candidate_id }"
              @click="selectedCandidateId = cand.candidate_id"
            >
              <div class="st-cand-row1">
                <span class="st-badge st-badge--mini" :class="verdictBadgeClass(cand.verdict)">{{ verdictLabel(cand.verdict) }}</span>
                <span
                  v-if="cand.jev_sentinel?.status === 'ok'"
                  class="st-jev-mini"
                  :class="cand.jev_sentinel.verdict_tag === 'PASS' ? 'is-pass' : 'is-warn'"
                  :title="cand.jev_sentinel.summary"
                >
                  {{ cand.jev_sentinel.verdict_tag === 'PASS' ? '⚡JEV✓' : '⚡JEV!' }}
                </span>
                <span
                  v-if="factoryOrthoTag(cand)"
                  class="st-factory-mini"
                  :class="factoryOrthoTone(cand)"
                  :title="cand.evaluation?.factory_gates?.orthogonality?.summary || ''"
                >
                  {{ factoryOrthoTag(cand) }}
                </span>
                <span v-if="cand.selected_for_delivery" class="st-star" title="已选入交付蓝图">★</span>
                <span class="st-score">{{ Number(cand.score || 0).toFixed(1) }}</span>
              </div>
              <div class="st-cand-name">{{ cand.name }}</div>
              <div class="st-cand-sub">{{ cand.provenance?.route_label || '外部导入' }} · {{ cand.cross_domain_lens || cand.verdict }}</div>
            </button>

            <div v-if="!visibleCandidates.length" class="st-empty">
              <p class="st-sub">
                {{ candidates.length ? '当前无精选通过项，可点「全部」查看已证伪候选与原因。' : '尚无候选方案。选择上方任意模型点击「单轮引导发散」或「启动多轮发散-证伪」。' }}
              </p>
            </div>
          </div>
        </aside>

        <!-- Right Panel: Visual Candidate Diagnostic & Actions -->
        <div class="st-stage">
          <div v-if="!selectedCandidate" class="panel p-5 st-stack-sm">
            <h3 class="st-h3">{{ quest.title }}</h3>
            <p class="st-body">{{ quest.objective }}</p>
            <div class="st-lens-row">
              <span v-for="lens in quest.cross_domain_lenses || []" :key="lens" class="st-lens-pill">{{ lens }}</span>
            </div>
            <p class="st-sub">
              选择上方任意模型（GPT 6.2 Astra / Qwen 4 Max / DeepSeek Flash / Gemini 4 Neon）引导开局，或直接启动多轮自动发散-证伪循环，系统将在硬约束与预算内自动淘汰无效方向并呈现精选结果。
            </p>
          </div>

          <template v-else>
            <section class="panel-accent st-cand-head">
              <div class="st-head-row">
                <div class="st-cand-title-group">
                  <!-- Precision SVG Radial Score Dial -->
                  <div class="st-score-dial" :title="`综合评估分 ${scoreGauge.scoreText}`" aria-hidden="true">
                    <svg viewBox="0 0 58 58" class="st-dial-svg">
                      <circle cx="29" cy="29" r="23" fill="#ffffff" stroke="#d5d9cc" stroke-width="4.5" />
                      <circle
                        cx="29"
                        cy="29"
                        r="23"
                        fill="none"
                        :stroke="scoreGauge.color"
                        stroke-width="4.5"
                        stroke-linecap="round"
                        :stroke-dasharray="scoreGauge.circumference"
                        :stroke-dashoffset="scoreGauge.dashOffset"
                        transform="rotate(-90 29 29)"
                        class="st-dial-arc"
                      />
                    </svg>
                    <span class="st-dial-val" :style="{ color: scoreGauge.color }">{{ scoreGauge.scoreText }}</span>
                  </div>

                  <div class="st-title-meta">
                    <div class="st-row-gap">
                      <span class="st-badge" :class="verdictBadgeClass(selectedCandidate.verdict)">
                        {{ verdictLabel(selectedCandidate.verdict) }}
                      </span>
                      <span v-if="selectedCandidate.cross_domain_lens" class="st-lens-pill">{{ selectedCandidate.cross_domain_lens }}</span>
                    </div>
                    <h2 class="st-h2">{{ selectedCandidate.name }}</h2>
                  </div>
                </div>

                <div class="st-row-gap">
                  <button
                    type="button"
                    class="btn-tech st-btn-xs"
                    :disabled="!!busy"
                    @click="toggleSelectForDelivery(selectedCandidate)"
                  >
                    {{ selectedCandidate.selected_for_delivery ? '★ 已选入蓝图' : '☆ 选入蓝图' }}
                  </button>
                  <button type="button" class="btn-tech st-btn-xs" :disabled="!!busy" @click="reverifyCandidate(selectedCandidate)">
                    ↻ 重验
                  </button>
                  <button
                    type="button"
                    class="btn-tech st-btn-xs"
                    :disabled="!!busy || !jevStatus.configured"
                    :title="jevStatus.configured ? '调用 JEV System One 做定义一致性与避坑查重预检' : '请先在顶栏 JEV API 配置密钥'"
                    @click="runCandidateJevSentinel(selectedCandidate)"
                  >
                    {{ busy === 'jev-cand' ? '预检中…' : '⚡ JEV 预检' }}
                  </button>
                  <button type="button" class="btn-tech st-btn-xs" @click="promoteCandidateToCard(selectedCandidate)">
                    沉淀知识卡
                  </button>
                </div>
              </div>

              <div class="st-prov-line">
                <span>来源：<strong>{{ selectedCandidate.provenance?.route_label || '外部导入' }}</strong></span>
                <span>请求：<code>{{ selectedCandidate.provenance?.requested_model || '—' }}</code></span>
                <span :class="selectedCandidate.provenance?.actual_model ? '' : 'st-warn-text'">
                  实际：<strong>{{ selectedCandidate.provenance?.actual_model_display || '未确认' }}</strong>
                </span>
                <span v-if="selectedCandidate.provenance?.receipt_id">回执：<code>{{ selectedCandidate.provenance.receipt_id }}</code></span>
              </div>

              <!-- JEV Pre-Flight Sentinel Telemetry Strip -->
              <div
                v-if="selectedCandidate.jev_sentinel?.status === 'ok'"
                class="st-jev-sentinel-bar"
                :class="selectedCandidate.jev_sentinel.verdict_tag === 'PASS' ? 'is-pass' : 'is-warn'"
              >
                <span class="st-jev-s-tag">⚡ JEV 哨兵 · {{ selectedCandidate.jev_sentinel.model }}{{ selectedCandidate.jev_sentinel.sentinel_version ? ` · ${selectedCandidate.jev_sentinel.sentinel_version}` : ' · v1' }}</span>
                <template v-if="selectedCandidate.jev_sentinel.parts && Object.keys(selectedCandidate.jev_sentinel.parts).length">
                  <span class="st-jev-s-pill" :class="riskClass(selectedCandidate.jev_sentinel.parts.numeric_mismatch)">
                    数值不一致 {{ Math.round((selectedCandidate.jev_sentinel.parts.numeric_mismatch || 0) * 100) }}%
                  </span>
                  <span class="st-jev-s-pill" :class="riskClass(selectedCandidate.jev_sentinel.parts.unimplemented_rule)">
                    未实现规则 {{ Math.round((selectedCandidate.jev_sentinel.parts.unimplemented_rule || 0) * 100) }}%
                  </span>
                </template>
                <span v-else class="st-jev-s-pill" :class="riskClass(selectedCandidate.jev_sentinel.contradiction_risk)">
                  定义漂移 {{ Math.round((selectedCandidate.jev_sentinel.contradiction_risk || 0) * 100) }}%
                </span>
                <span
                  v-if="selectedCandidate.jev_sentinel.deterministic?.unknown_fields?.length"
                  class="st-jev-s-pill is-high"
                >
                  未知字段 {{ selectedCandidate.jev_sentinel.deterministic.unknown_fields.join(', ') }}
                </span>
                <span class="st-jev-s-pill" :class="riskClass(selectedCandidate.jev_sentinel.repeat_failure_risk)">
                  踩坑重复 {{ Math.round((selectedCandidate.jev_sentinel.repeat_failure_risk || 0) * 100) }}%
                </span>
                <span class="st-jev-s-pill is-info">
                  可证伪度 {{ Number(selectedCandidate.jev_sentinel.falsifiability_score || 0).toFixed(2) }}/2.0
                </span>
                <span v-if="selectedCandidate.jev_sentinel.latency_ms" class="st-sub">
                  {{ selectedCandidate.jev_sentinel.latency_ms }}ms
                </span>
              </div>

              <!-- Strategy Factory Guardrail Telemetry Strip (Orthogonality + Trial Budget) -->
              <div
                v-if="selectedCandidate.evaluation?.factory_gates?.orthogonality?.applicable || selectedCandidate.evaluation?.factory_gates?.trial_budget?.applicable"
                class="st-factory-bar"
                :class="selectedCandidate.evaluation?.factory_gates?.downgraded_from_go ? 'is-warn' : 'is-ok'"
              >
                <span class="st-oos-tag">FACTORY GUARDRAILS</span>
                <span v-if="selectedCandidate.evaluation.factory_gates.orthogonality?.max_corr !== null && selectedCandidate.evaluation.factory_gates.orthogonality?.max_corr !== undefined" class="st-sub">
                  正交度：<strong>max r={{ Number(selectedCandidate.evaluation.factory_gates.orthogonality.max_corr).toFixed(2) }}</strong>
                  （{{ selectedCandidate.evaluation.factory_gates.orthogonality.status }}）
                </span>
                <span v-else-if="selectedCandidate.evaluation.factory_gates.orthogonality?.status === 'SEED_CHAMPION'" class="st-sub">
                  正交度：<strong>开山种子家族</strong>
                </span>
                <span v-if="selectedCandidate.evaluation.factory_gates.trial_budget?.effective_trial_index" class="st-sub">
                  · 第 <strong>{{ selectedCandidate.evaluation.factory_gates.trial_budget.effective_trial_index }}</strong> 次试验
                  <template v-if="selectedCandidate.evaluation.factory_gates.trial_budget.deflated_sharpe !== null && selectedCandidate.evaluation.factory_gates.trial_budget.deflated_sharpe !== undefined">
                    · 校正夏普 <strong>{{ Number(selectedCandidate.evaluation.factory_gates.trial_budget.deflated_sharpe).toFixed(2) }}</strong>
                    （扣减 -{{ Number(selectedCandidate.evaluation.factory_gates.trial_budget.sharpe_haircut || 0).toFixed(2) }}）
                  </template>
                </span>
                <button type="button" class="st-link-btn ml-auto" @click="activeTab = 'factory'">打开工厂闭环看板 →</button>
              </div>

              <p v-if="selectedCandidate.evaluation?.summary" class="st-summary-box">
                {{ selectedCandidate.evaluation.summary }}
              </p>
            </section>

            <!-- Visual 4-Tile KPI Telemetry Cards + Witness & Gate Chips -->
            <section v-if="selectedCandidate.evaluation" class="panel p-4 st-stack-sm">
              <div v-if="kpiTiles.length" class="st-kpi-strip">
                <div v-for="tile in kpiTiles" :key="tile.key" class="st-kpi-card">
                  <div class="st-kpi-top">
                    <span class="st-kpi-label">{{ tile.label }}</span>
                    <span v-if="tile.deltaText" class="st-kpi-delta" :class="tile.deltaClass">{{ tile.deltaText }}</span>
                  </div>
                  <div class="st-kpi-val">{{ tile.displayVal }}</div>
                  <div class="st-kpi-bar-track" :title="`基线 ${tile.baseText} → 候选 ${tile.displayVal}`">
                    <div class="st-kpi-bar-fill" :class="tile.barClass" :style="{ width: `${tile.candPct}%` }"></div>
                    <span v-if="tile.basePct !== null" class="st-kpi-base-tick" :style="{ left: `${tile.basePct}%` }"></span>
                  </div>
                  <div class="st-kpi-foot">基线 {{ tile.baseText }}</div>
                </div>
              </div>

              <div class="st-chip-grid">
                <div
                  v-for="(chk, idx) in selectedCandidate.evaluation.checks || []"
                  :key="`chk-${idx}`"
                  class="st-check-card"
                  :class="chk.passed ? 'is-pass' : 'is-fail'"
                >
                  <span class="st-check-icon">{{ chk.passed ? '✓' : '✗' }}</span>
                  <div>
                    <div class="st-strong">{{ chk.name }}</div>
                    <div class="st-sub">{{ chk.detail }}</div>
                  </div>
                </div>
                <div
                  v-for="(g, idx) in selectedCandidate.evaluation.gates || []"
                  :key="`gate-${idx}`"
                  class="st-check-card"
                  :class="g.passed ? 'is-pass' : 'is-fail'"
                >
                  <span class="st-check-icon">{{ g.passed ? '✓' : '○' }}</span>
                  <div>
                    <div class="st-strong">{{ g.name }}</div>
                    <div class="st-sub">实测 {{ g.actual }} · 门槛 {{ g.threshold }}</div>
                  </div>
                </div>
              </div>

              <!-- Multi-Regime Sub-Window Strip (W1..W4) -->
              <div v-if="selectedCandidate.evaluation.subwindows?.length" class="st-subwin-strip">
                <div
                  v-for="sw in selectedCandidate.evaluation.subwindows"
                  :key="sw.id"
                  class="st-subwin-card"
                  :class="sw.net_pnl > 0 ? 'is-pos' : 'is-neg'"
                >
                  <div class="st-subwin-top">
                    <span class="st-mono-tag">{{ sw.id }}</span>
                    <span class="st-sub">{{ sw.period }}</span>
                    <span v-if="sw.beat_baseline" class="st-subwin-beat">胜基线</span>
                  </div>
                  <div class="st-subwin-val" :class="sw.net_pnl >= 0 ? 'st-pos' : 'st-neg'">
                    {{ sw.net_pnl >= 0 ? '+' : '' }}{{ sw.net_pnl }}
                  </div>
                  <div class="st-sub">
                    基线 {{ sw.baseline_net_pnl >= 0 ? '+' : '' }}{{ sw.baseline_net_pnl }} · {{ sw.closed_trades }} 笔 · 胜率 {{ Math.round((sw.win_rate || 0) * 100) }}%
                  </div>
                </div>
              </div>

              <!-- v3 Out-of-Fit Validation Block (pre baseline-fit window) -->
              <div
                v-if="selectedCandidate.evaluation.oos_validation?.status === 'ok'"
                class="st-oos-block"
                :class="selectedCandidate.evaluation.oos_validation.passed ? 'is-pass' : 'is-fail'"
              >
                <div class="st-oos-head">
                  <span class="st-oos-tag">OUT-OF-FIT</span>
                  <strong class="st-small">{{ selectedCandidate.evaluation.oos_validation.label }}</strong>
                  <span class="st-oos-verdict">{{ selectedCandidate.evaluation.oos_validation.passed ? '✓ 通过' : '✗ 未通过' }}</span>
                </div>
                <div class="st-sub">
                  净利 {{ fmtSigned(selectedCandidate.evaluation.oos_validation.net_pnl) }}（基线 {{ fmtSigned(selectedCandidate.evaluation.oos_validation.baseline_net_pnl) }}）·
                  1.5x {{ fmtSigned(selectedCandidate.evaluation.oos_validation.stress_1_5x_net_pnl) }} ·
                  {{ selectedCandidate.evaluation.oos_validation.closed_trades }} 笔 · 胜率 {{ Math.round((selectedCandidate.evaluation.oos_validation.win_rate || 0) * 100) }}% ·
                  期望 {{ selectedCandidate.evaluation.oos_validation.closed_expectancy }} ·
                  回撤 {{ ((selectedCandidate.evaluation.oos_validation.max_drawdown || 0) * 100).toFixed(1) }}% ·
                  Top1 {{ Math.round((selectedCandidate.evaluation.oos_validation.top1_profit_share || 0) * 100) }}% ·
                  t 值 {{ selectedCandidate.evaluation.oos_validation.trade_t_stat ?? '—' }}
                </div>
                <div class="st-subwin-strip">
                  <div
                    v-for="sw in selectedCandidate.evaluation.oos_validation.subwindows"
                    :key="`oos-${sw.id}`"
                    class="st-subwin-card"
                    :class="sw.net_pnl > 0 ? 'is-pos' : 'is-neg'"
                  >
                    <div class="st-subwin-top">
                      <span class="st-mono-tag">O{{ sw.id.slice(1) }}</span>
                      <span class="st-sub">{{ sw.period }}</span>
                      <span v-if="sw.beat_baseline" class="st-subwin-beat">胜基线</span>
                    </div>
                    <div class="st-subwin-val" :class="sw.net_pnl >= 0 ? 'st-pos' : 'st-neg'">{{ fmtSigned(sw.net_pnl) }}</div>
                    <div class="st-sub">基线 {{ fmtSigned(sw.baseline_net_pnl) }} · {{ sw.closed_trades }} 笔</div>
                  </div>
                </div>
              </div>

              <!-- Independent Validation Holdout Pool (Three-Pool Protocol) -->
              <div
                v-if="selectedCandidate.evaluation.holdout_validation?.status === 'ok'"
                class="st-oos-block"
                :class="selectedCandidate.evaluation.holdout_validation.passed ? 'is-pass' : 'is-fail'"
              >
                <div class="st-oos-head">
                  <span class="st-oos-tag">HOLDOUT · 三池盲测</span>
                  <strong class="st-small">{{ selectedCandidate.evaluation.holdout_validation.label }}</strong>
                  <span class="st-oos-verdict">{{ selectedCandidate.evaluation.holdout_validation.passed ? '✓ 通过' : '✗ 未通过' }}</span>
                </div>
                <div class="st-sub">
                  6年 1.5x {{ fmtSigned(selectedCandidate.evaluation.holdout_validation.stress_1_5x_net_pnl) }}（基线 {{ fmtSigned(selectedCandidate.evaluation.holdout_validation.baseline_1_5x_net_pnl) }}）·
                  20-24 OOS {{ fmtSigned(selectedCandidate.evaluation.holdout_validation.oos_20_24_1_5x) }} ·
                  24-26 主窗 {{ fmtSigned(selectedCandidate.evaluation.holdout_validation.main_24_26_1_5x) }} ·
                  回撤 {{ ((selectedCandidate.evaluation.holdout_validation.max_drawdown || 0) * 100).toFixed(1) }}% ·
                  {{ selectedCandidate.evaluation.holdout_validation.closed_trades }} 笔 ·
                  剔Top1 {{ fmtSigned(selectedCandidate.evaluation.holdout_validation.net_pnl_ex_top1) }}
                </div>
              </div>

              <!-- Robustness Audit Summary (scripts/osc_robustness_audit.py) -->
              <div
                v-if="selectedCandidate.robustness_audit?.summary"
                class="st-robust-bar"
                :class="`is-${String(selectedCandidate.robustness_audit.label || '').toLowerCase()}`"
              >
                <span class="st-oos-tag">ROBUSTNESS · {{ selectedCandidate.robustness_audit.label }}</span>
                <span class="st-sub">{{ selectedCandidate.robustness_audit.summary }}</span>
              </div>

              <!-- Numeric Baseline vs Candidate Table -->
              <div v-if="metricRows.length" class="overflow-x-auto">
                <table class="st-table">
                  <thead>
                    <tr>
                      <th>关键指标</th>
                      <th>基线 / 门槛</th>
                      <th>候选实测</th>
                      <th>增量 / 裕度</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="row in metricRows" :key="row.key">
                      <td>{{ row.label }}</td>
                      <td><code>{{ row.base }}</code></td>
                      <td><strong><code>{{ row.cand }}</code></strong></td>
                      <td :class="row.tone"><code>{{ row.delta }}</code></td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </section>

            <!-- Mechanism, Failure Conditions & Negative Definition Review -->
            <section class="panel p-4 st-stack-sm">
              <div class="st-two-col">
                <div>
                  <h4 class="st-h4">核心假设与机制</h4>
                  <p class="st-body mt-1">{{ selectedCandidate.hypothesis || '—' }}</p>
                  <p v-if="selectedCandidate.mechanism && selectedCandidate.mechanism !== selectedCandidate.hypothesis" class="st-sub mt-1">
                    {{ selectedCandidate.mechanism }}
                  </p>
                </div>
                <div>
                  <h4 class="st-h4">失效条件（证伪边界）</h4>
                  <p class="st-body mt-1">{{ selectedCandidate.failure_conditions || '—' }}</p>
                </div>
              </div>

              <details class="st-details">
                <summary class="st-link-summary">查看可执行 spec 规则</summary>
                <pre class="st-output st-output--short mt-2">{{ JSON.stringify(selectedCandidate.spec || {}, null, 2) }}</pre>
              </details>

              <details v-if="selectedCandidate.status !== 'failed_definition'" class="st-details">
                <summary class="st-link-summary st-warn-text">定义不一致拦截（文字机制与可执行 spec 矛盾）</summary>
                <div class="st-row-gap mt-2">
                  <input v-model="rejectReason" class="st-input st-grow" placeholder="说明哪里矛盾（原提案将保留并自动写入失败记忆）" />
                  <button type="button" class="btn-tech st-btn-xs" :disabled="!!busy || !rejectReason.trim()" @click="submitRejectDefinition(selectedCandidate)">
                    标记定义未通过
                  </button>
                </div>
              </details>
            </section>
          </template>
        </div>
      </div>
    </div>

    <!-- ═══════════════════════════════════════════════════════════════ -->
    <!-- TAB 2: QUEST TARGET, HARD CONSTRAINTS & FREEDOM SPACE           -->
    <!-- ═══════════════════════════════════════════════════════════════ -->
    <div v-if="quest && activeTab === 'contract'" class="st-stage-padded st-stack">
      <div class="st-subbar">
        <span class="st-strong">课题契约与不可妥协硬边界（v{{ quest.revision }}）</span>
        <button type="button" class="st-link-btn" @click="activeTab = 'canvas'">← 返回 2D 逆向画布</button>
      </div>
      <div class="st-two-col">
      <section class="panel p-4 st-stack-sm">
        <div class="st-drawer-head">
          <h3 class="st-h3">锁死两端：目标与硬约束</h3>
          <div class="st-row-gap">
            <button v-if="quest.status !== 'frozen'" type="button" class="btn-ignition st-btn-xs" :disabled="!!busy" @click="freezeCurrentQuest">
              冻结契约
            </button>
            <button v-else type="button" class="btn-tech st-btn-xs" :disabled="!!busy" @click="unfreezeCurrentQuest">
              解锁编辑
            </button>
          </div>
        </div>

        <template v-if="!editingContract">
          <div>
            <h4 class="st-h4">研究目标</h4>
            <p class="st-body mt-1">{{ quest.objective }}</p>
          </div>
          <div>
            <h4 class="st-h4">验收标准</h4>
            <ul class="st-bullet mt-1">
              <li v-for="(item, i) in quest.acceptance_criteria || []" :key="i">{{ item }}</li>
            </ul>
          </div>
          <div class="st-redline-box">
            <h4 class="st-h4">不可违背硬约束（防作弊 / 防跑偏红线）</h4>
            <ul class="st-bullet mt-1">
              <li v-for="(item, i) in quest.hard_constraints || []" :key="i">{{ item }}</li>
            </ul>
          </div>
          <div class="st-meta-grid">
            <div><span class="st-sub">绑定验证器</span><strong><code>{{ quest.verifier_id }}</code></strong></div>
            <div><span class="st-sub">契约指纹</span><code>{{ quest.contract_sha256 ? quest.contract_sha256.slice(0, 16) + '…' : '未冻结' }}</code></div>
            <div><span class="st-sub">预算上限</span><code>{{ quest.budget?.max_rounds }} 轮 · {{ quest.budget?.max_candidates }} 候选 · {{ quest.budget?.max_model_calls }} 调用 · {{ quest.budget?.wall_seconds }}s</code></div>
          </div>
          <button v-if="quest.status !== 'frozen'" type="button" class="btn-tech st-btn-xs self-start" @click="startEditContract">
            编辑目标与约束
          </button>
        </template>

        <form v-else class="st-stack-sm" @submit.prevent="saveContractEdits">
          <label class="st-label">课题标题<input v-model="contractForm.title" class="st-input mt-1" required /></label>
          <label class="st-label">研究目标<textarea v-model="contractForm.objective" rows="3" class="st-input mt-1" required></textarea></label>
          <label class="st-label">验收标准（每行一条）<textarea v-model="contractForm.acceptanceText" rows="3" class="st-input mt-1"></textarea></label>
          <label class="st-label">硬约束红线（每行一条）<textarea v-model="contractForm.constraintsText" rows="3" class="st-input mt-1"></textarea></label>
          <label class="st-label">允许自由探索空间（每行一条）<textarea v-model="contractForm.freedomText" rows="3" class="st-input mt-1"></textarea></label>
          <div class="st-row-gap">
            <button type="submit" class="btn-ignition st-btn-sm" :disabled="!!busy">保存草稿</button>
            <button type="button" class="st-link-btn" @click="editingContract = false">取消</button>
          </div>
        </form>
      </section>

      <section class="panel p-4 st-stack-sm">
        <h3 class="st-h3">释放中间自由度与跨界视角</h3>
        <div>
          <h4 class="st-h4">允许模型自由拓展的解空间</h4>
          <ul class="st-bullet mt-1">
            <li v-for="(item, i) in quest.freedom_space || []" :key="i">{{ item }}</li>
          </ul>
        </div>
        <div>
          <h4 class="st-h4">跨界同构启发视角</h4>
          <div class="st-lens-row mt-1">
            <span v-for="lens in quest.cross_domain_lenses || []" :key="lens" class="st-lens-pill">{{ lens }}</span>
          </div>
        </div>
        <div>
          <h4 class="st-h4">验证门槛（Gates）</h4>
          <pre class="st-output st-output--short mt-1">{{ JSON.stringify(quest.gates || {}, null, 2) }}</pre>
        </div>
        <details class="st-details">
          <summary class="st-link-summary">可执行候选 spec 字段说明</summary>
          <pre class="st-output st-output--short mt-2">{{ JSON.stringify(quest.spec_schema_hint || {}, null, 2) }}</pre>
        </details>
      </section>
      </div>
    </div>

    <!-- ═══════════════════════════════════════════════════════════════ -->
    <!-- TAB 3: CROSS-DOMAIN LEARNING EXAMINER & MEMORY LIBRARY          -->
    <!-- ═══════════════════════════════════════════════════════════════ -->
    <div v-if="quest && activeTab === 'memory'" class="st-stack st-stage-padded">
      <!-- Concept C: Cross-Domain Isomorphic Loom -->
      <StudioLoomCanvas
        :quest="quest"
        :candidates="candidates"
        :memories="memories"
        @select-candidate="jumpToCandidate"
        @select-memory="focusMemory"
        @create-card="openNewCardForm"
        @filter-lens="applyLensFilter"
      />

      <div class="st-learning-grid">
      <!-- Left: New Learning Mode Adversarial Examiner -->
      <section class="panel p-4 st-stack-sm">
        <div class="st-drawer-head">
          <h3 class="st-h3">新型学习模式 · 反诘考官</h3>
          <span class="st-sub">用边界反例 + 跨界迁移验收真实理解</span>
        </div>

        <div class="st-row-gap">
          <select v-model="examinerRouteId" class="st-select st-grow">
            <option v-for="r in primaryRoutes" :key="r.route_id" :value="r.route_id">
              考官：{{ r.display_model }} · {{ r.client_name }}（{{ shortCap(r.capability_status) }}）
            </option>
          </select>
          <button type="button" class="btn-ignition st-btn-sm" :disabled="!!busy" @click="triggerLearningExam">
            {{ busy === 'exam' ? '出题中…' : '生成反诘迁移题' }}
          </button>
        </div>

        <div v-if="manualExamPacket" class="st-stack-sm st-box">
          <div class="st-drawer-head">
            <strong class="st-small">外部考官出题提示包（Antigravity · Gemini 4 Neon）</strong>
            <button type="button" class="btn-tech st-btn-xs" @click="copyText(manualExamPacket.prompt, '考官提示包已复制。')">复制提示</button>
          </div>
          <pre class="st-output st-output--short">{{ manualExamPacket.prompt }}</pre>
        </div>

        <template v-if="activeExam">
          <div class="st-box st-stack-sm">
            <div class="st-drawer-head">
              <strong class="st-small">{{ activeExam.title }}</strong>
              <span class="st-badge st-badge--mini" :class="activeExam.status === 'passed' ? 'st-badge--ok' : 'st-badge--info'">
                {{ activeExam.status === 'passed' ? '验收通过' : activeExam.status === 'rework' ? '需补强' : '待作答' }}
              </span>
            </div>
            <ol class="st-exam-qs">
              <li v-for="q in activeExam.questions || []" :key="q.id">
                <span class="st-mono-tag">{{ q.kind === 'cross_domain_transfer' ? '跨界迁移' : '边界反例' }}</span>
                <p class="st-body mt-1">{{ q.prompt }}</p>
              </li>
            </ol>

            <textarea
              v-model="examAnswer"
              rows="5"
              class="st-input"
              placeholder="写下你的推导、失效边界判断和跨学科迁移回答，提交后由考官严格核验"
            ></textarea>
            <button type="button" class="btn-ignition st-btn-sm self-start" :disabled="!!busy || examAnswer.trim().length < 4" @click="submitExamAnswer">
              {{ busy === 'grade' ? '考官核验中…' : '提交考官核验' }}
            </button>

            <div v-if="activeExam.grading" class="st-grade-box">
              <div class="st-drawer-head">
                <strong>裁决：{{ activeExam.grading.verdict }}（{{ activeExam.grading.score }} 分）</strong>
                <button
                  v-if="activeExam.grading.suggested_knowledge_card"
                  type="button"
                  class="btn-ignition st-btn-xs"
                  @click="saveSuggestedKnowledgeCard(activeExam.grading.suggested_knowledge_card)"
                >
                  一键沉淀为跨界知识卡
                </button>
              </div>
              <div v-if="activeExam.grading.strengths?.length" class="st-sub">
                亮点：{{ activeExam.grading.strengths.join('；') }}
              </div>
              <div v-if="activeExam.grading.blind_spots?.length" class="st-warn-text st-sub">
                盲区：{{ activeExam.grading.blind_spots.join('；') }}
              </div>
            </div>
          </div>
        </template>
      </section>

      <!-- Right: Cross-Domain Knowledge & Failure Memory Library -->
      <section class="panel p-4 st-stack-sm">
        <div class="st-drawer-head">
          <div class="st-filter-tabs">
            <button type="button" class="st-filter-btn" :class="{ 'is-active': memoryFilter === 'all' }" @click="memoryFilter = 'all'">
              全部 {{ memories.length }}
            </button>
            <button type="button" class="st-filter-btn" :class="{ 'is-active': memoryFilter === 'knowledge_card' }" @click="memoryFilter = 'knowledge_card'">
              跨界知识卡
            </button>
            <button type="button" class="st-filter-btn" :class="{ 'is-active': memoryFilter === 'finding' }" @click="memoryFilter = 'finding'">
              有效发现
            </button>
            <button type="button" class="st-filter-btn" :class="{ 'is-active': memoryFilter === 'failure' }" @click="memoryFilter = 'failure'">
              避坑失败
            </button>
          </div>
          <div class="st-row-gap">
            <button type="button" class="st-link-btn" @click="activeTab = 'exchange'">
              📥 批量导入百慕大共识
            </button>
            <button type="button" class="st-link-btn" @click="newCardOpen = !newCardOpen">
              {{ newCardOpen ? '取消' : '+ 新建知识卡' }}
            </button>
            <button v-if="inverseDbAvailable" type="button" class="st-link-btn" :disabled="!!busy" @click="syncInverseMemories">
              同步 Inverse 记忆
            </button>
          </div>
        </div>

        <form v-if="newCardOpen" class="st-box st-stack-sm" @submit.prevent="submitNewKnowledgeCard">
          <div class="st-row-gap">
            <select v-model="memoryForm.kind" class="st-select st-select-mid">
              <option value="knowledge_card">跨界知识卡</option>
              <option value="finding">有效发现</option>
              <option value="failure">避坑失败记忆</option>
            </select>
            <input v-model="memoryForm.title" class="st-input st-grow" placeholder="卡片标题" required />
          </div>
          <div class="st-row-gap">
            <input v-model="memoryForm.sourceDomain" class="st-input st-grow" placeholder="源学科（如：控制论）" />
            <input v-model="memoryForm.targetDomain" class="st-input st-grow" placeholder="目标领域（如：震荡交易 / 网络容错）" />
          </div>
          <textarea v-model="memoryForm.isomorphicMapping" rows="2" class="st-input" placeholder="结构同构映射（变量与机制如何对应）"></textarea>
          <textarea v-model="memoryForm.summary" rows="2" class="st-input" placeholder="核心结论与沉淀要点" required></textarea>
          <input v-model="memoryForm.failureBoundary" class="st-input" placeholder="失效边界 / 重开条件（何时类比崩塌）" />
          <button type="submit" class="btn-ignition st-btn-sm self-start" :disabled="!!busy">保存卡片</button>
        </form>

        <div v-if="lensFilter" class="st-lens-active-bar">
          <span class="st-sub">已按织机学科筛选：<strong>{{ lensFilter }}</strong></span>
          <button type="button" class="st-link-btn" @click="lensFilter = ''">清除筛选 ×</button>
        </div>

        <div class="st-mem-list">
          <article
            v-for="mem in filteredMemories"
            :id="`studio-mem-${mem.memory_id}`"
            :key="mem.memory_id"
            class="st-mem-card"
            :class="{ 'is-highlighted': highlightedMemoryId === mem.memory_id }"
          >
            <div class="st-mem-top">
              <span class="st-badge st-badge--mini" :class="memoryBadgeClass(mem.kind)">{{ memoryKindLabel(mem.kind) }}</span>
              <strong class="st-small">{{ mem.title }}</strong>
              <span v-if="mem.source_domain && mem.target_domain" class="st-lens-pill">
                {{ mem.source_domain }} → {{ mem.target_domain }}
              </span>
            </div>
            <p v-if="mem.isomorphic_mapping" class="st-mapping">{{ mem.isomorphic_mapping }}</p>
            <p class="st-sub st-mem-summary">{{ mem.summary }}</p>
            <div v-if="mem.failure_boundary || mem.reopen_conditions" class="st-sub st-warn-text">
              边界/重开：{{ mem.failure_boundary || mem.reopen_conditions }}
            </div>
          </article>
          <p v-if="!filteredMemories.length" class="st-sub text-center py-4">
            {{ lensFilter ? `当前记忆库中暂无匹配「${lensFilter}」的卡片，可点上方清除筛选或新建知识卡。` : '当前分类暂无记忆卡片。' }}
          </p>
        </div>
      </section>
      </div>
    </div>

    <!-- ═══════════════════════════════════════════════════════════════ -->
    <!-- TAB 4: STRATEGY FACTORY CLOSED-LOOP & ARENA                     -->
    <!-- ═══════════════════════════════════════════════════════════════ -->
    <div v-if="quest && activeTab === 'factory'" class="st-stack st-stage-padded">
      <div class="st-subbar">
        <div class="st-subbar-tabs">
          <button type="button" class="st-subpill is-active" @click="activeTab = 'factory'">◈ 策略工厂对抗舱 (F1/Pareto/ICU/M600)</button>
          <button type="button" class="st-subpill" @click="activeTab = 'lab'">◎ 经典推演与多轮自动循环舱</button>
        </div>
        <button type="button" class="st-link-btn" @click="activeTab = 'canvas'">← 返回 2D 逆向画布</button>
      </div>
      <StudioFactoryPanel
        :quest="quest"
        :factory="factory"
        @updated="refreshAll"
        @jump-candidate="jumpToCandidate"
      />
    </div>
      </main>
    </div>
  </div>
</template>

<script setup>
import { computed, inject, nextTick, onMounted, onUnmounted, ref } from 'vue'
import studioApi from '../studioApi.js'

const workspaceTheme = inject('workspaceTheme', ref('light'))
const isDark = computed(() => workspaceTheme?.value === 'dark')
import { taskErrorText } from '../taskBoardState.js'
import StudioSieveCanvas from '../components/StudioSieveCanvas.vue'
import StudioLineage3DCanvas from '../components/StudioLineage3DCanvas.vue'
import StudioBlueprintCanvas from '../components/StudioBlueprintCanvas.vue'
import StudioLoomCanvas from '../components/StudioLoomCanvas.vue'
import StudioJevPanel from '../components/StudioJevPanel.vue'
import StudioModelGovPanel from '../components/StudioModelGovPanel.vue'
import StudioFactoryPanel from '../components/StudioFactoryPanel.vue'
import StudioDeepSeekPanel from '../components/StudioDeepSeekPanel.vue'
import StudioProjectHub from '../components/StudioProjectHub.vue'
import StudioInverseCanvas from '../components/StudioInverseCanvas.vue'
import StudioExchangePanel from '../components/StudioExchangePanel.vue'
import StudioDebatePanel from '../components/StudioDebatePanel.vue'
import StudioDiaryPanel from '../components/StudioDiaryPanel.vue'

const loading = ref(false)
const busy = ref('')
const error = ref('')
const notice = ref('')

const templates = ref([])
const routes = ref({ primary_routes: [], alternate_routes: [] })
const quests = ref([])
const projects = ref([])
const activeQuestId = ref('')
const detail = ref(null)
const allMemoriesCount = ref(0)
const inverseDbAvailable = ref(false)

const viewMode = ref('workbench')
const activeTab = ref('canvas')
const diaryDaysCount = ref(null)
const debatesCount = ref(null)
const canvasScope = ref('project')
const infraModalOpen = ref(false)
const exchangeFocusCandidateId = ref('')
const labVisualMode = ref('sieve')
const lineageScope = ref('all')
const lineageGraph = ref(null)
const visualExpanded = ref(true)
const visualFullscreen = ref(false)
const toggleVisualExpanded = () => {
  visualExpanded.value = !visualExpanded.value
  if (!visualExpanded.value) visualFullscreen.value = false
}
const templatePickerOpen = ref(false)
const externalDrawerOpen = ref(false)
const candidateFilter = ref('all')
const selectedCandidateId = ref('')
const memoryFilter = ref('all')
const lensFilter = ref('')
const highlightedMemoryId = ref('')
const newCardOpen = ref(false)
const editingContract = ref(false)
const blueprintData = ref(null)
const jevPanelOpen = ref(false)
const govPanelOpen = ref(false)
const deepInferPanelOpen = ref(false)
const deepInferTelemetry = ref(null)
const DET_KEY = 'phoenix_studio_deterministic'
const SEED_KEY = 'phoenix_studio_seed'
const readDetPref = () => {
  try {
    return window?.localStorage?.getItem(DET_KEY) === '1'
  } catch {
    return false
  }
}
const readSeedPref = () => {
  try {
    const rawStr = window?.localStorage?.getItem(SEED_KEY)
    if (rawStr === null || rawStr === '') return 42
    const raw = Number(rawStr)
    return Number.isInteger(raw) && raw >= 0 ? raw : 42
  } catch {
    return 42
  }
}
const deterministicMode = ref(readDetPref())
const deterministicSeed = ref(readSeedPref())
const setDeterministicMode = (val) => {
  deterministicMode.value = !!val
  try {
    window?.localStorage?.setItem(DET_KEY, deterministicMode.value ? '1' : '0')
  } catch {
    // ignore storage failures
  }
}
const setDeterministicSeed = (val) => {
  const n = Number.isInteger(Number(val)) && Number(val) >= 0 ? Number(val) : 42
  deterministicSeed.value = n
  try {
    window?.localStorage?.setItem(SEED_KEY, String(n))
  } catch {
    // ignore storage failures
  }
}
const jevStatus = ref({
  configured: false,
  env_var: 'TYPESAFE_API_KEY',
  source: 'none',
  masked_key: '',
  endpoint: 'https://api.typesafe.ai/v1/systemone',
  default_model: 'jev-latest',
  models: ['jev-latest', 'jev-1.14.0', 'jev-1.13.0', 'jev-preview'],
  windows_env_supported: true,
})

const guideRouteId = ref('antigravity-gemini-4-neon')
const focusNote = ref('')
const guidancePacket = ref(null)
const rejectReason = ref('')
const examinerRouteId = ref('codex-astra-discussion')
const manualExamPacket = ref(null)
const examAnswer = ref('')

const loopForm = ref({
  divergerRouteIds: ['dsh-deepseek-flash', 'codex-astra-discussion'],
  reviewerRouteId: '',
  maxRounds: 2,
})
const importForm = ref({
  sourceLabel: '',
  actualModel: '',
  rawText: '',
})
const contractForm = ref({
  title: '',
  objective: '',
  acceptanceText: '',
  constraintsText: '',
  freedomText: '',
})
const memoryForm = ref({
  kind: 'knowledge_card',
  title: '',
  sourceDomain: '',
  targetDomain: '',
  isomorphicMapping: '',
  summary: '',
  failureBoundary: '',
})

let pollTimer = null
let alive = true

const quest = computed(() => detail.value?.quest || null)
const candidates = computed(() => detail.value?.candidates || [])
const shortlist = computed(() => detail.value?.shortlist || [])
const memories = computed(() => detail.value?.memories || [])
const exams = computed(() => detail.value?.exams || [])
const shadowTracks = computed(() => detail.value?.shadow_tracks || [])
const selectedShadowTrackId = ref('')
const modelGovernance = computed(() => detail.value?.model_governance || null)
const factory = computed(() => detail.value?.factory || null)
const exchangeCheckpoints = computed(() => detail.value?.exchange_checkpoints || [])
const dailyRelay = computed(() => detail.value?.daily_relay || null)
const projectOverview = computed(() => detail.value?.project_overview || null)
const goCount = computed(() => candidates.value.filter((c) => c.verdict === 'GO').length)
const falsifiedCount = computed(() => candidates.value.filter((c) => c.verdict === 'NO_EFFECT' || c.verdict === 'FAIL_CLOSED').length)

const factoryOrthoTag = (cand) => {
  const ortho = cand?.evaluation?.factory_gates?.orthogonality
  if (!ortho || !ortho.applicable) return ''
  if (ortho.status === 'ORTHOGONAL_NEW_FAMILY' && typeof ortho.max_corr === 'number') return `正交 r=${ortho.max_corr.toFixed(2)}`
  if (ortho.status === 'SAME_FAMILY_UPGRADE' && typeof ortho.max_corr === 'number') return `同族升级 r=${ortho.max_corr.toFixed(2)}`
  if (ortho.status === 'REDUNDANT_CORRELATED' && typeof ortho.max_corr === 'number') return `高相关拦截 r=${ortho.max_corr.toFixed(2)}`
  if (ortho.status === 'SEED_CHAMPION') return '种子家族'
  return ''
}
const factoryOrthoTone = (cand) => {
  const st = cand?.evaluation?.factory_gates?.orthogonality?.status
  if (st === 'REDUNDANT_CORRELATED') return 'is-err'
  if (st === 'SAME_FAMILY_UPGRADE') return 'is-info'
  return 'is-ok'
}
const retiredModelKeys = computed(() =>
  new Set((modelGovernance.value?.models || []).filter((m) => m.status === 'retired').map((m) => m.model_key)),
)
const activeShadowTrack = computed(
  () => shadowTracks.value.find((t) => t.track_id === selectedShadowTrackId.value) || shadowTracks.value[0] || null,
)
const runs = computed(() => detail.value?.runs || [])
const latestRun = computed(() => runs.value[0] || null)
const isLoopRunning = computed(() => ['queued', 'running'].includes(latestRun.value?.status))
const activeExam = computed(() => exams.value[0] || null)

const primaryRoutes = computed(() => routes.value.primary_routes || [])
const alternateRoutes = computed(() => routes.value.alternate_routes || [])
const allRoutes = computed(() => [...primaryRoutes.value, ...alternateRoutes.value])
const automaticRoutes = computed(() =>
  primaryRoutes.value.filter((r) => r.dispatch_mode !== 'manual_handoff' && r.enabled && !retiredModelKeys.value.has(r.route_id)),
)
const selectedGuideRoute = computed(() => allRoutes.value.find((r) => r.route_id === guideRouteId.value) || null)

const visibleCandidates = computed(() => (candidateFilter.value === 'shortlist' ? shortlist.value : candidates.value))
const selectedCandidate = computed(() => candidates.value.find((c) => c.candidate_id === selectedCandidateId.value) || visibleCandidates.value[0] || null)

const filteredMemories = computed(() => {
  let list = memoryFilter.value === 'all' ? memories.value : memories.value.filter((m) => m.kind === memoryFilter.value)
  if (lensFilter.value) {
    const token = lensFilter.value.split(/[·\s/]/)[0].trim().toLowerCase()
    list = list.filter((m) => {
      const hay = `${m.title || ''} ${m.source_domain || ''} ${m.target_domain || ''} ${m.isomorphic_mapping || ''} ${m.summary || ''}`.toLowerCase()
      return hay.includes(token)
    })
  }
  return list
})

const loadLineage = async () => {
  try {
    const res = await studioApi.lineage(activeQuestId.value || '', lineageScope.value)
    if (alive) lineageGraph.value = res
  } catch {
    // Keep studio interactive even if lineage fetch fails transiently
  }
}

const changeLineageScope = async (nextScope) => {
  lineageScope.value = nextScope
  await loadLineage()
}

const handleLocateFromLineage = async ({ candidateId, questId }) => {
  if (!candidateId) return
  visualFullscreen.value = false
  if (questId && questId !== activeQuestId.value) {
    await selectQuest(questId)
  }
  handleSelectCandidateFromCanvas(candidateId)
}

const setLabVisualMode = (mode) => {
  labVisualMode.value = mode
  visualExpanded.value = true
  if (mode === 'lineage3d') {
    loadLineage()
  }
  try {
    globalThis.localStorage?.setItem('phoenix_studio_visual_mode', mode)
  } catch {
    // ignore storage restriction
  }
}

const handleSelectCandidateFromCanvas = (candidateId) => {
  if (!candidateId) return
  selectedCandidateId.value = candidateId
  if (candidateFilter.value === 'shortlist' && !shortlist.value.some((c) => c.candidate_id === candidateId)) {
    candidateFilter.value = 'all'
  }
}

const handleSelectRouteFromCanvas = (routeId) => {
  if (!routeId) return
  guideRouteId.value = routeId
  const route = allRoutes.value.find((r) => r.route_id === routeId)
  if (route) {
    notice.value = route.dispatch_mode === 'manual_handoff'
      ? `已切换引导源：${route.display_model}（点击下方「生成跨界引导包」可交由外部平台发散）。`
      : `已切换引导源：${route.display_model}（点击下方「单轮引导发散」即可直连发射）。`
  }
}

const jumpToCandidate = (candidateId) => {
  if (!candidateId) return
  viewMode.value = 'workbench'
  activeTab.value = 'canvas'
  handleSelectCandidateFromCanvas(candidateId)
}

const handleSelectQuestFromHub = async (selection) => {
  const questId = typeof selection === 'string' ? selection : selection?.questId
  const scope = typeof selection === 'object' && selection?.scope ? selection.scope : 'stage'
  if (!questId) return
  canvasScope.value = scope
  viewMode.value = 'workbench'
  activeTab.value = 'canvas'
  await selectQuest(questId)
}

const handleSwitchStageFromCanvas = async ({ questId, candidateId = '', scope = 'stage' } = {}) => {
  if (!questId) return
  canvasScope.value = scope
  await selectQuest(questId)
  if (candidateId) selectedCandidateId.value = candidateId
}

const switchProjectById = async (projectId) => {
  const proj = projects.value.find((p) => p.project_id === projectId)
  if (proj?.latest_quest_id) {
    canvasScope.value = proj.stage_count > 1 ? 'project' : 'stage'
    await selectQuest(proj.latest_quest_id)
  }
}

const handleCreateQuestFromHub = async (payload) => {
  busy.value = 'create'
  error.value = ''
  notice.value = ''
  try {
    const res = await studioApi.createQuest(payload)
    const created = res.quest
    activeQuestId.value = created.quest_id
    canvasScope.value = 'stage'
    viewMode.value = 'workbench'
    activeTab.value = 'canvas'
    notice.value = `已创建逆向设计项目「${created.title}」，双端生长画布已就绪。`
    await loadBootstrap({ preserveQuest: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const handleUpdateProjectLifecycle = async ({ projectId, lifecycle_state, closure_outcome = '', closed_at = null, closure_reason = '' } = {}) => {
  if (!projectId) return
  busy.value = 'project-lifecycle'
  error.value = ''
  notice.value = ''
  try {
    const res = await studioApi.updateProjectLifecycle(projectId, {
      lifecycle_state,
      closure_outcome,
      ...(closed_at ? { closed_at } : {}),
      closure_reason,
    })
    if (res?.projects) projects.value = res.projects
    if (activeQuestId.value) await loadQuest(activeQuestId.value)
    const proj = res?.project
    notice.value = lifecycle_state === 'concluded'
      ? `项目「${proj?.title || projectId}」已归档至已完结列表（${proj?.closure_label || '已完结'}）。`
      : `项目「${proj?.title || projectId}」已恢复为进行中。`
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const handleOpenExchange = ({ candidateId = '' } = {}) => {
  exchangeFocusCandidateId.value = candidateId || ''
  activeTab.value = 'exchange'
}

const reverifyCandidateById = async (candidateId) => {
  const cand = candidates.value.find((c) => c.candidate_id === candidateId)
  if (cand) await reverifyCandidate(cand)
}

const runCandidateJevById = async (candidateId) => {
  const cand = candidates.value.find((c) => c.candidate_id === candidateId)
  if (cand) await runCandidateJevSentinel(cand)
}

const handleRunNodeGuide = async ({ candidateId = '', candidateName = '', routeId = '', userPrompt = '' } = {}) => {
  if (!quest.value) return
  if (routeId) guideRouteId.value = routeId
  const prefix = candidateName ? `[围绕节点 ${candidateName} (${candidateId}) 定向演进] ` : ''
  focusNote.value = `${prefix}${userPrompt}`.trim()
  await triggerSingleGuidance()
}

const handleForkCandidateFromCanvas = async (payload) => {
  if (!quest.value || !payload?.parentCandidateId) return
  busy.value = 'fork'
  error.value = ''
  notice.value = ''
  try {
    const res = await studioApi.forkCandidate(quest.value.quest_id, payload.parentCandidateId, {
      name: payload.name || '',
      trunk_label: payload.trunk_label || '',
      round_index: payload.round_index || undefined,
      reopen_condition: payload.reopen_condition || '',
      hypothesis_addendum: payload.hypothesis_addendum || '',
      spec: payload.spec,
      auto_verify: payload.auto_verify !== false,
    })
    const created = res?.candidate
    notice.value = res?.reopened_from_falsified
      ? `已保留枯萎灰卡留痕，并抽出重激活新芽「${created?.name || ''}」（裁决：${created?.verdict || 'PENDING'}）。`
      : `已补充条件继续向前生长「${created?.name || ''}」（裁决：${created?.verdict || 'PENDING'}）。`
    await loadBootstrap({ preserveQuest: true })
    if (created?.candidate_id) selectedCandidateId.value = created.candidate_id
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const handleCreateManualBranchFromCanvas = async (payload) => {
  if (!quest.value || !payload?.name) return
  busy.value = 'branch'
  error.value = ''
  notice.value = ''
  try {
    const res = await studioApi.createManualCandidate(quest.value.quest_id, payload)
    const created = res?.candidate
    notice.value = `已从出发点开辟主干节点「${created?.name || payload.name}」（主干：${payload.trunk_label || '主干'} · Round ${payload.round_index || 1}）。`
    await loadBootstrap({ preserveQuest: true })
    if (created?.candidate_id) selectedCandidateId.value = created.candidate_id
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const handlePromoteExchangeMemory = async (payload) => {
  if (!quest.value) return
  busy.value = 'mem'
  error.value = ''
  try {
    await studioApi.createMemory({
      kind: payload.kind === 'pitfall' ? 'failure' : 'finding',
      domain: quest.value.domain || 'general',
      quest_id: quest.value.quest_id,
      title: payload.title,
      summary: payload.summary,
      failure_boundary: payload.conclusion || '',
    })
    notice.value = '已将互证结论沉淀至共识与禁区库。'
    await loadBootstrap({ preserveQuest: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const focusMemory = async (memoryId) => {
  if (!memoryId) return
  memoryFilter.value = 'all'
  lensFilter.value = ''
  highlightedMemoryId.value = memoryId
  await nextTick()
  const el = globalThis.document?.getElementById(`studio-mem-${memoryId}`)
  el?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
}

const openNewCardForm = () => {
  newCardOpen.value = true
  memoryForm.value.kind = 'knowledge_card'
}

const applyLensFilter = (label) => {
  lensFilter.value = lensFilter.value === label ? '' : label
}

const fmtSigned = (v) => {
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  return `${n >= 0 ? '+' : ''}${Math.round(n).toLocaleString('en-US')}`
}

const scoreGauge = computed(() => {
  const cand = selectedCandidate.value
  const raw = Number(cand?.score || 0)
  const circumference = 2 * Math.PI * 23
  const norm = Math.max(0.06, Math.min(1, (raw + 100) / 300))
  const colorMap = { GO: '#1b7a48', RE_ESTIMATE: '#1b5fb5', NO_EFFECT: '#69726b', FAIL_CLOSED: '#c23b32', PENDING: '#b8760b' }
  return {
    scoreText: raw.toFixed(1),
    circumference: circumference.toFixed(1),
    dashOffset: (circumference * (1 - norm)).toFixed(1),
    color: colorMap[cand?.verdict] || '#3f5111',
  }
})

const kpiTiles = computed(() => {
  const ev = selectedCandidate.value?.evaluation
  if (!ev || !ev.metrics) return []
  const m = ev.metrics
  const b = ev.baseline_metrics || {}
  const inc = ev.increment || {}
  const specs = [
    { key: 'net_pnl', label: '净损益', fmt: (v) => Number(v).toFixed(2), higherBetter: true },
    { key: 'win_rate', label: '胜率', fmt: (v) => `${Math.round(Number(v) * 100)}%`, higherBetter: true, maxHint: 1 },
    { key: 'closed_expectancy', label: '已平仓期望', fmt: (v) => Number(v).toFixed(1), higherBetter: true },
    { key: 'max_drawdown', label: '最大回撤', fmt: (v) => `${(Number(v) * 100).toFixed(2)}%`, higherBetter: false, maxHint: 0.12 },
    { key: 'realized_payoff', label: '实现盈亏比', fmt: (v) => Number(v).toFixed(2), higherBetter: true, maxHint: 2.2 },
    { key: 'worst_latency_ms', label: '最差延迟', fmt: (v) => `${v} ms`, higherBetter: false },
    { key: 'total_cost', label: '总成本', fmt: (v) => `¥${v}`, higherBetter: false },
    { key: 'tested_points', label: '扫描点数', fmt: (v) => String(v), higherBetter: true },
    { key: 'min_margin', label: '最小余量', fmt: (v) => String(v), higherBetter: true },
  ]
  const out = []
  for (const sp of specs) {
    if (typeof m[sp.key] !== 'number') continue
    const val = m[sp.key]
    const baseVal = typeof b[sp.key] === 'number' ? b[sp.key] : null
    const d = typeof inc[sp.key] === 'number' ? inc[sp.key] : (baseVal !== null ? Number((val - baseVal).toFixed(4)) : null)
    const improved = d === null ? true : (sp.higherBetter ? d >= 0 : d <= 0)
    const deltaText = d === null ? '' : (sp.key === 'win_rate' ? `${d >= 0 ? '+' : ''}${Math.round(d * 100)}%` : sp.key === 'max_drawdown' ? `${d >= 0 ? '+' : ''}${(d * 100).toFixed(2)}%` : `${d > 0 ? '+' : ''}${Number(d).toFixed(2).replace(/\.00$/, '')}`)
    const scaleMax = sp.maxHint || Math.max(Math.abs(val), Math.abs(baseVal || 0), 1) * 1.18
    const candPct = Math.max(8, Math.min(100, Math.round((Math.max(0, val) / scaleMax) * 100)))
    const basePct = baseVal !== null ? Math.max(4, Math.min(96, Math.round((Math.max(0, baseVal) / scaleMax) * 100))) : null
    out.push({
      key: sp.key,
      label: sp.label,
      displayVal: sp.fmt(val),
      baseText: baseVal !== null ? sp.fmt(baseVal) : '—',
      deltaText,
      deltaClass: d === 0 ? 'is-flat' : improved ? 'is-up' : 'is-down',
      barClass: improved ? 'is-good' : 'is-bad',
      candPct,
      basePct,
    })
    if (out.length >= 4) break
  }
  return out
})

const metricRows = computed(() => {
  const ev = selectedCandidate.value?.evaluation
  if (!ev || !ev.metrics) return []
  const m = ev.metrics
  const b = ev.baseline_metrics || {}
  const inc = ev.increment || {}
  const labels = {
    net_pnl: '净损益',
    net_pnl_1x: '1x 成本净利',
    net_return: '净收益率',
    cagr_pct: '年化收益 (%)',
    sharpe: '夏普比率',
    calmar: 'Calmar 收益回撤比',
    win_rate: '胜率',
    realized_payoff: '实现盈亏比',
    closed_expectancy: '已平仓期望',
    max_drawdown: '最大回撤',
    closed_trades: '完整平仓数',
    stress_1_5x_net_pnl: '1.5x 成本净利',
    eval_days: '评估交易日数',
    reopt_folds: '滚动重训期数',
    partial_tail_days: '近端尾期交易日',
    positive_lookback_windows: '三窗正收益数',
    wfo_12m_net: '12月回看净利',
    wfo_18m_net: '18月回看净利',
    wfo_24m_net: '24月回看净利',
    positive_years: '盈利年份数',
    total_years: '评估总年份',
    bear_20_24_net: '20-24 熊震期净利',
    bull_24_26_net: '24-26 结构牛净利',
    avg_pool_turnover: '月均换股率',
    etf_hibernation_pct: '511260 休眠占比',
    benchmark_511260_net: '纯持 511260 净利',
    excess_vs_511260: '超额收益 vs 511260',
    top1_profit_share: 'Top1 单股利润占比',
    net_pnl_ex_top1: '剔除 Top1 后净利',
    positive_subwindows: '盈利子窗数',
    beat_baseline_subwindows: '胜基线子窗数',
    worst_subwindow_pnl: '最差子窗净利',
    blocked_fills: '涨跌停/未知开盘阻断',
    worst_latency_ms: '最差延迟 (ms)',
    n1_worst_latency_ms: 'N-1 最差延迟 (ms)',
    total_cost: '总链路成本',
    tested_points: '数值扫描点数',
    min_margin: '最小不等式余量',
  }
  return Object.entries(m)
    .filter(([k, v]) => typeof v === 'number' || typeof v === 'boolean')
    .slice(0, 24)
    .map(([k, v]) => {
      const d = inc[k]
      const deltaText = typeof d === 'number' ? (d > 0 ? `+${d}` : String(d)) : '—'
      const tone = typeof d === 'number' ? (d > 0 ? 'st-pos' : d < 0 ? 'st-neg' : '') : ''
      return {
        key: k,
        label: labels[k] || k,
        base: b[k] !== undefined ? String(b[k]) : '—',
        cand: typeof v === 'boolean' ? (v ? '通过' : '未通过') : String(v),
        delta: deltaText,
        tone,
      }
    })
})

const domainBadge = (domain) => ({ strategy: '量化策略', physics: '物理工程', network: '网络拓扑', math: '数学反例', learning: '跨界学习', custom: '自定义域' })[domain] || '通用逆向'
const shortCap = (status) => ({ 实际完成自动派发并收回结果: '自动可用', 人工接手: '人工接手', 未验证: '未验证' })[status] || status || '未验证'
const verdictLabel = (v) => ({ GO: 'GO 通过', RE_ESTIMATE: '复估候选', NO_EFFECT: '无增量', FAIL_CLOSED: '红线淘汰', PENDING: '待验证' })[v] || v
const verdictBadgeClass = (v) => ({ GO: 'st-badge--ok', RE_ESTIMATE: 'st-badge--info', NO_EFFECT: 'st-badge--neutral', FAIL_CLOSED: 'st-badge--error', PENDING: 'st-badge--warn' })[v] || 'st-badge--neutral'
const runStatusLabel = (s) => ({ queued: '排队中', running: '运行中', completed: '已完成', cancelled: '已停止', failed: '异常中断' })[s] || s
const runBadgeClass = (s) => ({ running: 'st-badge--info', queued: 'st-badge--warn', completed: 'st-badge--ok', cancelled: 'st-badge--neutral', failed: 'st-badge--error' })[s] || 'st-badge--neutral'
const memoryKindLabel = (k) => ({ knowledge_card: '跨界知识卡', finding: '有效发现', failure: '避坑失败' })[k] || k
const memoryBadgeClass = (k) => ({ knowledge_card: 'st-badge--ok', finding: 'st-badge--info', failure: 'st-badge--error' })[k] || 'st-badge--neutral'

const loadBootstrap = async ({ preserveQuest = true } = {}) => {
  loading.value = true
  error.value = ''
  try {
    const boot = await studioApi.bootstrap()
    if (!alive) return
    templates.value = boot.templates || []
    routes.value = boot.routes || { primary_routes: [], alternate_routes: [] }
    quests.value = boot.quests || []
    projects.value = boot.projects || []
    allMemoriesCount.value = boot.memory_count || 0
    inverseDbAvailable.value = !!boot.inverse_db_available
    const autoIds = automaticRoutes.value.map((r) => r.route_id)
    loopForm.value.divergerRouteIds = loopForm.value.divergerRouteIds.filter((id) => autoIds.includes(id))
    if (!loopForm.value.divergerRouteIds.length && autoIds.length) {
      loopForm.value.divergerRouteIds = autoIds.slice(0, 2)
    }
    const preferredActiveQuestId = projects.value.find((p) => !p.is_concluded)?.latest_quest_id || ''
    const targetId = preserveQuest && activeQuestId.value && quests.value.some((q) => q.quest_id === activeQuestId.value)
      ? activeQuestId.value
      : (preferredActiveQuestId || quests.value[0]?.quest_id || '')
    activeQuestId.value = targetId
    if (targetId) await loadQuest(targetId)
  } catch (failure) {
    if (alive) error.value = taskErrorText(failure)
  } finally {
    if (alive) loading.value = false
  }
}

const loadQuest = async (questId) => {
  if (!questId) return
  const data = await studioApi.quest(questId)
  if (!alive || activeQuestId.value !== questId) return
  detail.value = data
  routes.value = data.routes || routes.value
  if (data.candidates?.length && !data.candidates.some((c) => c.candidate_id === selectedCandidateId.value)) {
    selectedCandidateId.value = data.shortlist?.[0]?.candidate_id || data.candidates[0].candidate_id
  } else if (!data.candidates?.length) {
    selectedCandidateId.value = ''
  }
  if (labVisualMode.value === 'lineage3d') loadLineage()
}

const selectQuest = async (questId) => {
  activeQuestId.value = questId
  selectedCandidateId.value = ''
  guidancePacket.value = null
  manualExamPacket.value = null
  blueprintData.value = null
  editingContract.value = false
  error.value = ''
  notice.value = ''
  try {
    await loadQuest(questId)
  } catch (failure) {
    error.value = taskErrorText(failure)
  }
}

const loadJevStatus = async () => {
  try {
    const res = await studioApi.jevStatus()
    if (alive && res?.jev) jevStatus.value = res.jev
  } catch {
    // Optional integration status; keep Studio interactive even if unavailable
  }
}

const loadDeepInferTelemetry = async () => {
  try {
    const res = await studioApi.deepseekTelemetry(activeQuestId.value || '')
    if (alive && res) deepInferTelemetry.value = res
  } catch {
    // Optional telemetry read
  }
}

const openDeepInferPanel = () => {
  deepInferPanelOpen.value = true
  loadDeepInferTelemetry()
}

const openJevPanel = () => {
  jevPanelOpen.value = true
  loadJevStatus()
}

const refreshAll = async () => {
  await Promise.all([loadBootstrap({ preserveQuest: true }), loadJevStatus(), loadDeepInferTelemetry()])
}

const createFromTemplate = async (templateId) => {
  busy.value = 'create'
  error.value = ''
  notice.value = ''
  try {
    const res = await studioApi.createQuest({ template_id: templateId })
    const created = res.quest
    templatePickerOpen.value = false
    activeQuestId.value = created.quest_id
    notice.value = `已创建课题「${created.title}」。`
    await loadBootstrap({ preserveQuest: true })
    activeTab.value = 'contract'
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const startEditContract = () => {
  if (!quest.value) return
  contractForm.value = {
    title: quest.value.title || '',
    objective: quest.value.objective || '',
    acceptanceText: (quest.value.acceptance_criteria || []).join('\n'),
    constraintsText: (quest.value.hard_constraints || []).join('\n'),
    freedomText: (quest.value.freedom_space || []).join('\n'),
  }
  editingContract.value = true
}

const saveContractEdits = async () => {
  if (!quest.value) return
  busy.value = 'save-contract'
  error.value = ''
  try {
    await studioApi.updateQuest(quest.value.quest_id, {
      title: contractForm.value.title.trim(),
      objective: contractForm.value.objective.trim(),
      acceptance_criteria: contractForm.value.acceptanceText.split('\n').map((s) => s.trim()).filter(Boolean),
      hard_constraints: contractForm.value.constraintsText.split('\n').map((s) => s.trim()).filter(Boolean),
      freedom_space: contractForm.value.freedomText.split('\n').map((s) => s.trim()).filter(Boolean),
    })
    editingContract.value = false
    notice.value = '契约草稿已更新。'
    await loadBootstrap({ preserveQuest: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const freezeCurrentQuest = async () => {
  if (!quest.value) return
  busy.value = 'freeze'
  error.value = ''
  try {
    await studioApi.freezeQuest(quest.value.quest_id)
    notice.value = '契约已冻结，目标与硬约束已锁定。'
    await loadBootstrap({ preserveQuest: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const unfreezeCurrentQuest = async () => {
  if (!quest.value) return
  const reason = (globalThis.window?.prompt?.('请输入解锁契约的修订原因（必填，将记入不可篡改契约审计日志）：', '') || '').trim()
  if (!reason) {
    error.value = '已取消解锁：冻结契约修订必须填写修订原因。'
    return
  }
  busy.value = 'unfreeze'
  error.value = ''
  try {
    await studioApi.updateQuest(quest.value.quest_id, { unfreeze: true, revision_reason: reason })
    notice.value = '已解锁为草稿并记入契约审计日志，可修改目标与约束。'
    await loadBootstrap({ preserveQuest: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const generateExternalPacket = async () => {
  if (!quest.value) return
  busy.value = 'packet'
  error.value = ''
  try {
    guidancePacket.value = await studioApi.guidancePacket(quest.value.quest_id, {
      role: 'diverge',
      target_route_id: guideRouteId.value,
      focus_note: focusNote.value.trim(),
    })
    externalDrawerOpen.value = true
    notice.value = `已生成 ${guidancePacket.value.route_label} 跨界引导包，点击复制后交给该模型即可。`
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const triggerSingleGuidance = async () => {
  if (!quest.value) return
  if (selectedGuideRoute.value?.dispatch_mode === 'manual_handoff') {
    await generateExternalPacket()
    return
  }
  busy.value = 'guide'
  error.value = ''
  notice.value = ''
  try {
    const res = await studioApi.guide(quest.value.quest_id, {
      route_id: guideRouteId.value,
      role: 'diverge',
      focus_note: focusNote.value.trim(),
      auto_verify: true,
      deterministic: deterministicMode.value,
      seed: deterministicMode.value ? deterministicSeed.value : null,
    })
    if (res.mode === 'manual_packet') {
      guidancePacket.value = res.packet
      externalDrawerOpen.value = true
    } else {
      notice.value = `${res.receipt?.route_label} 已产出 ${res.candidates?.length || 0} 个候选并完成验证。`
      await loadBootstrap({ preserveQuest: true })
    }
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const submitExternalImport = async () => {
  if (!quest.value || !importForm.value.rawText.trim()) return
  const srcLabel = importForm.value.sourceLabel.trim()
  if (!srcLabel) {
    error.value = '请先填写外部提案的来源模型/平台标签。'
    return
  }
  busy.value = 'import'
  error.value = ''
  notice.value = ''
  try {
    const res = await studioApi.importProposals(quest.value.quest_id, {
      raw_text: importForm.value.rawText,
      source_label: srcLabel,
      route_id: guideRouteId.value,
      requested_model: selectedGuideRoute.value?.requested_model || 'external',
      actual_model: importForm.value.actualModel.trim() || null,
      auto_verify: true,
    })
    importForm.value.rawText = ''
    externalDrawerOpen.value = false
    notice.value = `已导入并证伪评估 ${res.imported_count} 个外部候选。`
    await loadBootstrap({ preserveQuest: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const startAutoLoop = async () => {
  if (!quest.value || !loopForm.value.divergerRouteIds.length) return
  busy.value = 'loop'
  error.value = ''
  notice.value = ''
  try {
    await studioApi.startAutoLoop(quest.value.quest_id, {
      diverger_route_ids: loopForm.value.divergerRouteIds,
      reviewer_route_id: loopForm.value.reviewerRouteId || null,
      max_rounds: loopForm.value.maxRounds,
      focus_note: focusNote.value.trim(),
      deterministic: deterministicMode.value,
      seed: deterministicMode.value ? deterministicSeed.value : null,
      prefix_affinity: true,
    })
    notice.value = '多轮自动发散-证伪实验已启动，结果将自动刷新。'
    await loadQuest(quest.value.quest_id)
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const stopAutoLoop = async () => {
  if (!latestRun.value) return
  try {
    await studioApi.cancelRun(latestRun.value.run_id)
    notice.value = '已发送停止信号。'
    await loadQuest(quest.value.quest_id)
  } catch (failure) {
    error.value = taskErrorText(failure)
  }
}

const reverifyCandidate = async (cand) => {
  busy.value = 'verify'
  error.value = ''
  try {
    await studioApi.verifyCandidate(quest.value.quest_id, cand.candidate_id)
    notice.value = `已重跑验证：${cand.name}`
    await loadQuest(quest.value.quest_id)
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const riskClass = (prob) => {
  const p = Number(prob || 0)
  if (p >= 0.5) return 'is-high'
  if (p >= 0.3) return 'is-mid'
  return 'is-low'
}

const shadowEntryHash = (track, candidateId) => {
  const found = (track?.entries || []).find((e) => e.candidate_id === candidateId)
  return found?.spec_sha256 ? found.spec_sha256.slice(0, 8) : '—'
}

const formatPendingOrders = (orders) => {
  if (!Array.isArray(orders) || !orders.length) return '无待执行指令'
  return orders
    .map((o) => `${o.side === 'buy' ? '买' : '卖'} ${o.symbol}${o.is_stop ? '(止损)' : ''} [${o.signal_day}]`)
    .join('；')
}

const refreshShadowTrack = async (track) => {
  if (!quest.value || !track) return
  busy.value = 'shadow'
  error.value = ''
  try {
    const res = await studioApi.refreshShadow(quest.value.quest_id, track.track_id)
    const note = res?.track?.last_refresh?.status_note
    notice.value = note ? `影子记账已刷新：${note}` : '影子记账已刷新。'
    await loadQuest(quest.value.quest_id)
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const syncShadowData = async (track) => {
  if (!quest.value || !track) return
  busy.value = 'shadow-sync'
  error.value = ''
  try {
    const res = await studioApi.syncShadowData(quest.value.quest_id, track.track_id)
    const latest = res?.pull?.latest_trade_date || res?.track?.last_refresh?.last_data_day || ''
    const pkgCount = Array.isArray(res?.pull?.packages_verified) ? res.pull.packages_verified.length : 0
    const note = res?.track?.last_refresh?.status_note || ''
    const failedSiblings = (res?.sibling_refreshes || []).filter((s) => s && s.ok === false)
    notice.value = `数据已更新至 ${latest}（校验 ${pkgCount} 个交付包）${note ? ` · ${note}` : ''}`
    if (failedSiblings.length) {
      error.value = `部分其他影子账本刷新失败：${failedSiblings.map((s) => `${s.track_id} (${s.error || '未知错误'})`).join('；')}`
    }
    await loadQuest(quest.value.quest_id)
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const runCandidateJevSentinel = async (cand) => {
  busy.value = 'jev-cand'
  error.value = ''
  try {
    const res = await studioApi.runJevSentinel(quest.value.quest_id, cand.candidate_id)
    const sent = res?.candidate?.jev_sentinel
    notice.value = sent?.summary || `已完成 JEV 预检：${cand.name}`
    await loadQuest(quest.value.quest_id)
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const toggleSelectForDelivery = async (cand) => {
  busy.value = 'select'
  error.value = ''
  try {
    await studioApi.selectCandidate(quest.value.quest_id, cand.candidate_id, { selected: !cand.selected_for_delivery })
    await loadQuest(quest.value.quest_id)
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const submitRejectDefinition = async (cand) => {
  busy.value = 'reject'
  error.value = ''
  try {
    await studioApi.rejectDefinition(quest.value.quest_id, cand.candidate_id, { reason: rejectReason.value.trim() })
    rejectReason.value = ''
    notice.value = '已标记为定义不一致，并自动记入失败记忆库。'
    await loadBootstrap({ preserveQuest: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const promoteCandidateToCard = (cand) => {
  memoryForm.value = {
    kind: 'knowledge_card',
    title: `${cand.name} · 跨界模式沉淀`,
    sourceDomain: cand.cross_domain_lens || quest.value.domain,
    targetDomain: quest.value.domain,
    isomorphicMapping: cand.mechanism || cand.hypothesis || '',
    summary: cand.evaluation?.summary || cand.hypothesis || '',
    failureBoundary: cand.failure_conditions || '',
  }
  activeTab.value = 'memory'
  newCardOpen.value = true
}

const submitNewKnowledgeCard = async () => {
  busy.value = 'mem'
  error.value = ''
  try {
    await studioApi.createMemory({
      kind: memoryForm.value.kind,
      domain: quest.value?.domain || 'general',
      quest_id: quest.value?.quest_id || null,
      title: memoryForm.value.title.trim(),
      source_domain: memoryForm.value.sourceDomain.trim(),
      target_domain: memoryForm.value.targetDomain.trim(),
      isomorphic_mapping: memoryForm.value.isomorphicMapping.trim(),
      summary: memoryForm.value.summary.trim(),
      failure_boundary: memoryForm.value.failureBoundary.trim(),
    })
    memoryForm.value = { kind: 'knowledge_card', title: '', sourceDomain: '', targetDomain: '', isomorphicMapping: '', summary: '', failureBoundary: '' }
    newCardOpen.value = false
    notice.value = '已沉淀到跨界知识与记忆库。'
    await loadBootstrap({ preserveQuest: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const syncInverseMemories = async () => {
  busy.value = 'sync-mem'
  error.value = ''
  try {
    const res = await studioApi.importInverseMemories(quest.value?.quest_id || '')
    notice.value = `只读同步完成：新导入 ${res.imported_count} 条，跳过已有 ${res.skipped_existing} 条。`
    await loadBootstrap({ preserveQuest: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const triggerLearningExam = async () => {
  if (!quest.value) return
  busy.value = 'exam'
  error.value = ''
  manualExamPacket.value = null
  try {
    const res = await studioApi.generateExam(quest.value.quest_id, {
      examiner_route_id: examinerRouteId.value,
      focus_note: focusNote.value.trim(),
    })
    if (res.mode === 'manual_packet') {
      manualExamPacket.value = res.packet
      notice.value = '已生成外部考官提示包，可复制交给 Gemini 4 Neon (Antigravity)。'
    } else {
      notice.value = '反诘迁移题已生成，请在下方作答。'
      await loadQuest(quest.value.quest_id)
    }
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const submitExamAnswer = async () => {
  if (!quest.value || !activeExam.value) return
  busy.value = 'grade'
  error.value = ''
  try {
    const res = await studioApi.submitExamAnswer(quest.value.quest_id, activeExam.value.exam_id, {
      user_answer: examAnswer.value.trim(),
      examiner_route_id: examinerRouteId.value,
    })
    notice.value = res.exam?.grading ? `考官核验完成：${res.exam.grading.verdict}（${res.exam.grading.score} 分）。` : '作答已保存。'
    await loadQuest(quest.value.quest_id)
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const saveSuggestedKnowledgeCard = async (card) => {
  memoryForm.value = {
    kind: 'knowledge_card',
    title: card.title || '反诘验收知识卡',
    sourceDomain: card.source_domain || '',
    targetDomain: card.target_domain || quest.value?.domain || '',
    isomorphicMapping: card.isomorphic_mapping || '',
    summary: card.summary || '',
    failureBoundary: card.failure_boundary || '',
  }
  await submitNewKnowledgeCard()
}

const openBlueprint = async () => {
  if (!quest.value) return
  busy.value = 'bp'
  error.value = ''
  try {
    blueprintData.value = await studioApi.blueprint(quest.value.quest_id)
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const downloadBlueprint = () => {
  if (!blueprintData.value) return
  const blob = new Blob([blueprintData.value.markdown], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = blueprintData.value.filename || 'PHOENIX_BLUEPRINT.md'
  a.click()
  URL.revokeObjectURL(url)
}

const copyText = async (content, successMessage = '已复制。') => {
  try {
    await globalThis.navigator?.clipboard?.writeText(content)
    notice.value = successMessage
  } catch {
    notice.value = '浏览器未授予剪贴板权限，请手动复制。'
  }
}

const onWindowKeydown = (event) => {
  if (event.key === 'Escape') {
    if (infraModalOpen.value) infraModalOpen.value = false
    if (visualFullscreen.value) visualFullscreen.value = false
  }
}

onMounted(() => {
  try {
    const savedMode = globalThis.localStorage?.getItem('phoenix_studio_visual_mode')
    if (savedMode === 'sieve' || savedMode === 'lineage3d' || savedMode === 'blueprint') labVisualMode.value = savedMode
  } catch {
    // ignore storage restriction
  }
  globalThis.window?.addEventListener('keydown', onWindowKeydown)
  loadBootstrap({ preserveQuest: false })
  loadJevStatus()
  loadDeepInferTelemetry()
  pollTimer = setInterval(() => {
    if (!alive || !isLoopRunning.value || !activeQuestId.value || globalThis.document?.visibilityState === 'hidden') return
    loadQuest(activeQuestId.value).catch(() => {})
  }, 2000)
})
onUnmounted(() => {
  alive = false
  clearInterval(pollTimer)
  globalThis.window?.removeEventListener('keydown', onWindowKeydown)
})
</script>

<style scoped>
.studio-page {
  max-width: 1460px;
  padding-top: 18px;
  padding-bottom: 44px;
  display: flex;
  flex-direction: column;
  gap: 13px;
}

.studio-page.is-workbench {
  max-width: none !important;
  padding: 0 !important;
  gap: 0;
}

/* ── Slim Project-Rail Workbench Shell (Calm Light & Obsidian Dark) ── */
.st-shell {
  --sr-bg: #f8fafc;
  --sr-surface: #ffffff;
  --sr-surface-alt: #f1f5f9;
  --sr-border: #e2e8f0;
  --sr-border-strong: #cbd5e1;
  --sr-ink: #0f172a;
  --sr-muted: #475569;
  --sr-subtle: #64748b;
  --sr-accent: #0284c7;
  --sr-accent-soft: rgba(2, 132, 199, 0.1);
  --sr-go: #059669;
  --sr-go-soft: rgba(5, 150, 105, 0.12);
  --sr-bad: #e11d48;
  --sr-bad-soft: rgba(225, 29, 72, 0.1);
  --sr-ex: #7c3aed;
  --sr-ex-soft: rgba(124, 58, 237, 0.1);
  --sr-warn: #d97706;
  --sr-warn-soft: rgba(217, 119, 6, 0.12);
  display: flex;
  min-height: calc(100vh - 110px);
  background: var(--sr-bg);
  color: var(--sr-ink);
}

.st-shell.is-dark {
  --sr-bg: #070b12;
  --sr-surface: #0b111d;
  --sr-surface-alt: #121c2e;
  --sr-border: rgba(148, 163, 184, 0.18);
  --sr-border-strong: rgba(148, 163, 184, 0.34);
  --sr-ink: #e8eef8;
  --sr-muted: #9fb0c8;
  --sr-subtle: #788ba6;
  --sr-accent: #38bdf8;
  --sr-accent-soft: rgba(56, 189, 248, 0.16);
  --sr-go: #10b981;
  --sr-go-soft: rgba(16, 185, 129, 0.16);
  --sr-bad: #f43f5e;
  --sr-bad-soft: rgba(244, 63, 94, 0.16);
  --sr-ex: #a78bfa;
  --sr-ex-soft: rgba(167, 139, 250, 0.16);
  --sr-warn: #f59e0b;
  --sr-warn-soft: rgba(245, 158, 11, 0.16);
}

.st-proj-rail {
  width: 234px;
  flex: none;
  background: var(--sr-surface);
  border-right: 1px solid var(--sr-border);
  display: flex;
  flex-direction: column;
  padding: 12px 11px;
  gap: 12px;
}

.st-rail-top {
  display: flex;
  align-items: center;
  gap: 6px;
}

.st-hub-back {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 7px 10px;
  border-radius: 9px;
  border: 1px solid var(--sr-border);
  background: var(--sr-surface-alt);
  color: var(--sr-ink);
  font-size: 13px;
  font-weight: 700;
  transition: all 0.14s ease;
}

.st-hub-back:hover {
  border-color: var(--sr-accent);
  color: var(--sr-accent);
}

.st-rail-count {
  font-family: var(--mono);
  font-size: 11.5px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--sr-surface);
  color: var(--sr-subtle);
}

.st-rail-refresh {
  width: 34px;
  height: 34px;
  border-radius: 9px;
  border: 1px solid var(--sr-border);
  background: var(--sr-surface-alt);
  color: var(--sr-muted);
  display: grid;
  place-items: center;
}

.st-rail-refresh:hover {
  border-color: var(--sr-accent);
  color: var(--sr-accent);
}

.st-proj-card {
  background: var(--sr-surface-alt);
  border: 1px solid var(--sr-border);
  border-radius: 12px;
  padding: 11px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.st-proj-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
}

.st-proj-domain {
  font-size: 11.5px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--sr-accent-soft);
  color: var(--sr-accent);
}

.st-proj-domain.is-physics {
  background: var(--sr-ex-soft);
  color: var(--sr-ex);
}

.st-proj-state {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-weight: 600;
}

.st-proj-state i {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.st-proj-state.is-frozen { color: var(--sr-go); }
.st-proj-state.is-frozen i { background: var(--sr-go); }
.st-proj-state.is-draft { color: var(--sr-warn); }
.st-proj-state.is-draft i { background: var(--sr-warn); }
.st-proj-state.is-concluded-bad { color: var(--sr-bad); }
.st-proj-state.is-concluded-bad i { background: var(--sr-bad); }
.st-proj-state.is-concluded-ok { color: var(--sr-go); }
.st-proj-state.is-concluded-ok i { background: var(--sr-go); }

.st-proj-title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 750;
  line-height: 1.4;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.st-stage-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.st-stage-chip {
  font-family: var(--mono);
  font-size: 11px;
  font-weight: 700;
  padding: 2px 7px;
  border-radius: 6px;
  border: 1px solid var(--sr-border-strong);
  background: var(--sr-surface);
  color: var(--sr-muted);
  transition: all 0.14s ease;
}

.st-stage-chip:hover {
  border-color: var(--sr-accent);
  color: var(--sr-accent);
}

.st-stage-chip.is-active {
  background: var(--sr-accent);
  border-color: var(--sr-accent);
  color: #ffffff;
}

.st-shell.is-dark .st-stage-chip.is-active {
  color: #06101c;
}

.st-stage-note {
  font-size: 11.5px;
  line-height: 1.4;
  color: var(--sr-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.st-proj-switcher {
  width: 100%;
  font-size: 12px !important;
  padding: 5px 7px !important;
  border-radius: 7px !important;
  border: 1px solid var(--sr-border-strong) !important;
  background: var(--sr-surface) !important;
  color: var(--sr-muted) !important;
  overflow: hidden;
  text-overflow: ellipsis;
}

.st-proj-pulse {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 5px;
}

.st-pp-item {
  background: var(--sr-surface);
  border: 1px solid var(--sr-border);
  border-radius: 8px;
  padding: 4px 6px;
  text-align: center;
  display: flex;
  flex-direction: column;
}

.st-pp-item span {
  font-size: 11px;
  color: var(--sr-subtle);
}

.st-pp-item strong {
  font-family: var(--mono);
  font-size: 13.5px;
  font-weight: 700;
}

.st-pp-item.is-go strong { color: var(--sr-go); }
.st-pp-item.is-bad strong { color: var(--sr-bad); }
.st-pp-item.is-ex strong { color: var(--sr-ex); }

.st-rail-nav {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.st-nav-item {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 10px;
  border-radius: 10px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--sr-muted);
  font-size: 13.5px;
  font-weight: 650;
  text-align: left;
  transition: all 0.14s ease;
}

.st-nav-item:hover {
  background: var(--sr-surface-alt);
  color: var(--sr-ink);
}

.st-nav-item.is-active {
  background: var(--sr-accent-soft);
  border-color: rgba(56, 189, 248, 0.35);
  color: var(--sr-accent);
}

.st-nav-ico {
  font-size: 15px;
  width: 18px;
  text-align: center;
}

.st-nav-txt {
  flex: 1;
}

.st-nav-cnt {
  font-family: var(--mono);
  font-size: 11.5px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--sr-surface-alt);
  color: var(--sr-subtle);
}

.st-nav-item.is-active .st-nav-cnt {
  background: var(--sr-surface);
  color: var(--sr-accent);
}

.st-rail-subnote {
  padding: 8px 10px;
  border-radius: 9px;
  background: var(--sr-surface-alt);
  border: 1px solid var(--sr-border);
  font-size: 12px;
  color: var(--sr-muted);
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.st-rail-subnote button {
  align-self: flex-start;
  border: none;
  background: transparent;
  padding: 0;
  color: var(--sr-accent);
  font-weight: 700;
  font-size: 12px;
}

.st-rail-foot {
  margin-top: auto;
  padding-top: 10px;
  border-top: 1px solid var(--sr-border);
}

.st-infra-trigger {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 9px 11px;
  border-radius: 10px;
  border: 1px solid var(--sr-border);
  background: var(--sr-surface-alt);
  color: var(--sr-muted);
  font-size: 13px;
  font-weight: 650;
  transition: all 0.14s ease;
}

.st-infra-trigger:hover {
  border-color: var(--sr-accent);
  color: var(--sr-ink);
}

.st-infra-dots {
  display: inline-flex;
  gap: 5px;
}

.st-infra-dots i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--sr-border-strong);
}

.st-infra-dots i.is-on {
  background: var(--sr-go);
}

/* Main Stage */
.st-stage {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  position: relative;
}

.st-stage-alerts {
  padding: 10px 16px 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.st-stage-padded {
  padding: 18px 22px 36px;
}

.st-subbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 8px 12px;
  border-radius: 11px;
  background: var(--sr-surface);
  border: 1px solid var(--sr-border);
  margin-bottom: 12px;
}

.st-subbar-tabs {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.st-subpill {
  padding: 6px 12px;
  border-radius: 8px;
  border: 1px solid var(--sr-border);
  background: var(--sr-surface-alt);
  color: var(--sr-muted);
  font-size: 12.5px;
  font-weight: 650;
}

.st-subpill.is-active {
  background: var(--sr-accent-soft);
  border-color: var(--sr-accent);
  color: var(--sr-accent);
}

/* Tucked Infrastructure Slide-Over Modal */
.st-infra-backdrop {
  position: fixed;
  inset: 0;
  z-index: 90;
  background: rgba(7, 11, 18, 0.52);
  backdrop-filter: blur(4px);
  display: flex;
  justify-content: flex-end;
}

.st-infra-drawer {
  width: min(460px, 94vw);
  height: 100%;
  background: var(--sr-surface);
  border-left: 1px solid var(--sr-border-strong);
  padding: 20px 22px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
  box-shadow: -16px 0 40px rgba(0, 0, 0, 0.3);
}

.st-infra-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--sr-border);
}

.st-infra-kicker {
  font-family: var(--mono);
  font-size: 11.5px;
  font-weight: 700;
  color: var(--sr-accent);
  letter-spacing: 0.06em;
}

.st-infra-head h3 {
  margin: 4px 0 0;
  font-size: 18px;
}

.st-infra-close {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  border: 1px solid var(--sr-border);
  background: var(--sr-surface-alt);
  color: var(--sr-muted);
}

.st-infra-grid {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.st-infra-tile {
  text-align: left;
  padding: 13px 15px;
  border-radius: 12px;
  border: 1px solid var(--sr-border);
  background: var(--sr-surface-alt);
  color: var(--sr-ink);
  transition: all 0.14s ease;
}

.st-infra-tile:hover:not(:disabled) {
  border-color: var(--sr-accent);
  transform: translateY(-1px);
}

.st-it-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.st-it-tag {
  font-family: var(--mono);
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--sr-surface);
  border: 1px solid var(--sr-border);
  color: var(--sr-subtle);
}

.st-it-tag.is-ok {
  background: var(--sr-go-soft);
  border-color: transparent;
  color: var(--sr-go);
}

.st-infra-tile p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--sr-muted);
}

.st-infra-sys {
  margin-top: 6px;
  padding-top: 12px;
  border-top: 1px solid var(--sr-border);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--sr-subtle);
}

.st-infra-sys-links {
  display: flex;
  gap: 12px;
}

.st-infra-sys-links a {
  color: var(--sr-muted);
  font-weight: 600;
}

.st-infra-sys-links a:hover {
  color: var(--sr-accent);
}

@media (max-width: 900px) {
  .st-shell {
    flex-direction: column;
  }
  .st-proj-rail {
    width: 100%;
    border-right: none;
    border-bottom: 1px solid var(--sr-border);
  }
  .st-rail-nav {
    flex-direction: row;
    flex-wrap: wrap;
  }
  .st-nav-item {
    flex: 1 1 44%;
  }
}

.studio-page :deep(.panel),
.studio-page :deep(.panel-accent) {
  border-radius: 8px !important;
  box-shadow: 0 1px 2px rgba(24, 28, 22, 0.04), 0 8px 20px -16px rgba(24, 28, 22, 0.16);
  transition: border-color 180ms ease, box-shadow 180ms ease;
}
.st-topbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px 14px;
  padding: 10px 14px;
  background: linear-gradient(180deg, #fafaf6 0%, #f1f2ea 100%);
  border: 1px solid #aeb2a5;
  border-radius: 8px;
  box-shadow: 0 1px 2px rgba(24, 28, 22, 0.05), 0 8px 18px -15px rgba(24, 28, 22, 0.2);
}
.st-top-left, .st-top-right, .st-row-gap { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-width: 0; }
.st-picker { display: inline-flex; align-items: center; gap: 8px; min-width: 0; max-width: 100%; }
.st-picker-label { font-size: 13px; font-weight: 600; color: var(--ink-soft); white-space: nowrap; }
.st-quest-select {
  padding: 5px 10px !important;
  font-size: 13.5px;
  font-weight: 600;
  width: 310px !important;
  min-width: 190px;
  max-width: 310px !important;
  height: 34px;
  border-radius: 6px !important;
  box-sizing: border-box;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.st-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  height: 34px;
  font-size: 13px;
  font-weight: 500;
  border: 1px solid #babeb2;
  border-radius: 6px;
  background: #ffffff;
  color: var(--ink);
  white-space: nowrap;
  transition: background 160ms ease, border-color 160ms ease, transform 160ms ease, box-shadow 160ms ease;
}
.st-pill:hover { border-color: var(--ink); background: var(--accent); transform: translateY(-1px); box-shadow: 0 3px 8px -4px rgba(24, 28, 22, 0.22); }
.st-jev-dot { width: 7px; height: 7px; border-radius: 50%; background: #b48a28; display: inline-block; }
.st-jev-dot.is-ready { background: #1d8a52; box-shadow: 0 0 0 2px rgba(29, 138, 82, 0.18); }
.st-gov-dot { width: 7px; height: 7px; border-radius: 50%; background: #2c64a0; display: inline-block; }
.st-gov-dot.is-alert { background: #c46a18; box-shadow: 0 0 0 2px rgba(196, 106, 24, 0.25); }
.st-di-dot { width: 7px; height: 7px; border-radius: 50%; background: #64748b; display: inline-block; }
.st-di-dot.is-ready { background: #0284c7; box-shadow: 0 0 0 2px rgba(2, 132, 199, 0.22); }
.st-mono-num { font: 11.5px var(--mono); padding: 1px 6px; background: #e8eae0; border-radius: 999px; }
.st-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border: 1px solid #babeb2;
  border-radius: 6px;
  background: #ffffff;
  font-size: 16px;
  transition: background 160ms ease, border-color 160ms ease, transform 160ms ease;
}
.st-icon-btn:hover { border-color: var(--ink); background: var(--accent); transform: translateY(-1px); }

.st-status-pill { display: inline-flex; align-items: center; gap: 6px; border-radius: 999px; padding: 3px 10px; }
.st-live-dot { width: 7px; height: 7px; border-radius: 50%; background: #b48a28; position: relative; display: inline-block; }
.st-live-dot.is-frozen { background: #26733b; box-shadow: 0 0 0 0 rgba(38, 115, 59, 0.45); animation: stDotPulse 2.6s ease-out infinite; }
@keyframes stDotPulse {
  0% { box-shadow: 0 0 0 0 rgba(38, 115, 59, 0.45); }
  70% { box-shadow: 0 0 0 6px rgba(38, 115, 59, 0); }
  100% { box-shadow: 0 0 0 0 rgba(38, 115, 59, 0); }
}

.st-alert { padding: 9px 13px; border-left: 4px solid; border-radius: 6px; font-size: 13.5px; margin: 0; animation: stFadeSlide 220ms ease-out both; }
.st-alert--error { background: #f9e8e6; border-color: #a9372d; color: #7e2119; }
.st-alert--ok { background: #eaf4de; border-color: #558021; color: #24400c; }
.st-err-inline { color: #7e2119; font-size: 12.5px; margin: 4px 0 0; }
@keyframes stFadeSlide { from { opacity: 0; transform: translateY(-4px); } to { opacity: 1; transform: none; } }

.st-drawer { padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; animation: stFadeSlide 200ms ease-out both; }
.st-drawer-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.st-template-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 10px; }
.st-template-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  text-align: left;
  padding: 12px;
  background: #ffffff;
  border: 1px solid var(--panel-border);
  border-radius: 7px;
  transition: background 160ms ease, border-color 160ms ease, transform 160ms ease, box-shadow 160ms ease;
}
.st-template-card.is-default-protocol {
  border-color: #2c7a4b;
  background: linear-gradient(180deg, #f6fbf5 0%, #ffffff 100%);
  box-shadow: 0 2px 10px -6px rgba(29, 138, 82, 0.35);
}
.st-template-card:hover { border-color: var(--ink); background: #f4f7e8; transform: translateY(-2px); box-shadow: 0 8px 18px -12px rgba(24, 28, 22, 0.25); }
.st-tpl-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.st-tpl-badges { display: inline-flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.st-tpl-title { font-size: 14px; color: var(--ink); }

.st-tabs { display: flex; gap: 4px; border-bottom: 1px solid var(--ink); padding-bottom: 0; }
.st-tab {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 9px 17px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ink-soft);
  background: #f2f3ec;
  border: 1px solid #c0c4b8;
  border-bottom: 0;
  border-radius: 7px 7px 0 0;
  transition: background 160ms ease, color 160ms ease, transform 160ms ease;
}
.st-tab:hover { background: #ffffff; color: var(--ink); }
.st-tab.is-active { background: var(--ink); color: var(--paper); border-color: var(--ink); z-index: 1; box-shadow: 0 -2px 10px -6px rgba(24, 28, 22, 0.35); }
.st-tab-badge { font: 11.5px var(--mono); padding: 1px 7px; border-radius: 999px; background: #00000012; }
.st-tab.is-active .st-tab-badge { background: rgba(196, 232, 23, 0.24); color: #d8f658; }

.st-stack { display: flex; flex-direction: column; gap: 13px; }
.st-stack-sm { display: flex; flex-direction: column; gap: 9px; min-width: 0; }
.st-two-col { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; align-items: start; }
.st-learning-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr); gap: 14px; align-items: start; }

/* Visual Instrument Deck */
.st-canvas-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(18, 22, 16, 0.48);
  backdrop-filter: blur(3px);
  z-index: 65;
}
.st-instrument-deck { display: flex; flex-direction: column; gap: 0; }
.st-instrument-deck.is-fullscreen {
  position: fixed;
  inset: 14px;
  z-index: 70;
  overflow-y: auto;
  background: var(--bg);
  border-radius: 12px;
  box-shadow: 0 26px 68px -18px rgba(15, 20, 14, 0.45);
}
.st-instrument-deck.is-fullscreen .st-instrument-head {
  position: sticky;
  top: 0;
  z-index: 2;
}
.st-pill--compact {
  padding: 3px 10px;
  font-size: 12px;
}
.st-instrument-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 12px;
  background: linear-gradient(180deg, #fafaf6 0%, #f1f2ea 100%);
  border: 1px solid var(--panel-border);
  border-bottom: 0;
  border-radius: 8px 8px 0 0;
}
.st-instrument-head.is-collapsed { border-bottom: 1px solid var(--panel-border); border-radius: 8px; }
.st-mode-switch {
  position: relative;
  display: inline-grid;
  grid-template-columns: 1fr 1fr 1fr;
  padding: 3px;
  border: 1px solid #b5b9ad;
  border-radius: 7px;
  background: #e3e5dc;
}
.st-mode-slider {
  position: absolute;
  top: 3px;
  left: 3px;
  width: calc(33.333% - 2px);
  height: calc(100% - 6px);
  background: var(--ink);
  border-radius: 5px;
  box-shadow: 0 2px 8px -2px rgba(24, 28, 22, 0.38);
  transition: transform 280ms cubic-bezier(0.22, 1, 0.36, 1);
  pointer-events: none;
}
.st-mode-slider.is-second { transform: translateX(100%); }
.st-mode-slider.is-third { transform: translateX(200%); }
.st-instrument-deck.is-fullscreen :deep(.l3d-canvas-wrap) { height: calc(100vh - 155px); }
.st-instrument-deck.is-fullscreen :deep(.l3d-drawer) { max-height: calc(100vh - 155px); }
.st-mode-btn {
  position: relative;
  z-index: 1;
  padding: 4px 14px;
  font-size: 12.5px;
  font-weight: 600;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--ink-soft);
  cursor: pointer;
  white-space: nowrap;
  transition: color 220ms ease;
}
.st-mode-btn:hover { color: var(--ink); }
.st-mode-btn.is-active { color: var(--paper); }

.st-canvas-swap-enter-active,
.st-canvas-swap-leave-active { transition: opacity 210ms ease, transform 220ms cubic-bezier(0.22, 1, 0.36, 1); }
.st-canvas-swap-enter-from { opacity: 0; transform: translateY(5px); }
.st-canvas-swap-leave-to { opacity: 0; transform: translateY(-4px); }

.st-launch-btn { position: relative; overflow: hidden; }
.st-launch-btn::after {
  content: '';
  position: absolute;
  inset: 0;
  background: linear-gradient(110deg, transparent 22%, rgba(255, 255, 255, 0.36) 48%, transparent 72%);
  transform: translateX(-130%);
  transition: transform 520ms cubic-bezier(0.22, 1, 0.36, 1);
  pointer-events: none;
}
.st-launch-btn:not(:disabled):hover::after { transform: translateX(130%); }

.st-cand-title-group { display: flex; align-items: center; gap: 12px; min-width: 0; }
.st-title-meta { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.st-score-dial { position: relative; width: 56px; height: 56px; flex: none; display: grid; place-items: center; }
.st-dial-svg { width: 56px; height: 56px; display: block; filter: drop-shadow(0 2px 4px rgba(24, 28, 22, 0.08)); }
.st-dial-arc { transition: stroke-dashoffset 480ms cubic-bezier(0.22, 1, 0.36, 1), stroke 240ms ease; }
.st-dial-val { position: absolute; font: 11.5px var(--mono); font-weight: 700; letter-spacing: -0.02em; }

.st-kpi-strip { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 9px; }
.st-kpi-card {
  padding: 9px 11px;
  background: linear-gradient(180deg, #ffffff 0%, #f8f9f5 100%);
  border: 1px solid #cfd3c9;
  border-radius: 7px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: transform 160ms ease, border-color 160ms ease, box-shadow 160ms ease;
}
.st-kpi-card:hover { transform: translateY(-2px); border-color: #9ba38f; box-shadow: 0 6px 14px -10px rgba(24, 28, 22, 0.25); }
.st-kpi-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.st-kpi-label { font-size: 11.5px; font-weight: 600; color: var(--ink-soft); }
.st-kpi-delta { font: 10.5px var(--mono); font-weight: 700; padding: 1px 6px; border-radius: 999px; }
.st-kpi-delta.is-up { background: #e3f4ea; color: #165b39; }
.st-kpi-delta.is-down { background: #fdebe9; color: #9e261e; }
.st-kpi-delta.is-flat { background: #eceee6; color: #5c6158; }
.st-kpi-val { font: 18px/1.2 var(--mono); font-weight: 700; color: var(--ink); letter-spacing: -0.03em; }
.st-kpi-bar-track { position: relative; height: 5px; background: #e4e6dd; border-radius: 999px; overflow: visible; margin-top: 2px; }
.st-kpi-bar-fill { height: 100%; border-radius: 999px; transition: width 460ms cubic-bezier(0.22, 1, 0.36, 1); }
.st-kpi-bar-fill.is-good { background: linear-gradient(90deg, #4c7e0a, #1d8a52); }
.st-kpi-bar-fill.is-bad { background: linear-gradient(90deg, #c93b32, #e06a5f); }
.st-kpi-base-tick { position: absolute; top: -2px; width: 2px; height: 9px; background: #1e1e1e; border-radius: 1px; opacity: 0.65; }
.st-kpi-foot { font: 10.5px var(--mono); color: var(--ink-faint); }

.st-subwin-strip { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.st-subwin-card { padding: 8px 10px; background: #ffffff; border: 1px solid #cfd3c9; border-radius: 6px; display: flex; flex-direction: column; gap: 3px; }
.st-subwin-card.is-pos { border-top: 3px solid #4c8225; }
.st-subwin-card.is-neg { border-top: 3px solid #c23b32; background: #fdf5f4; }
.st-subwin-top { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
.st-subwin-beat { margin-left: auto; font: 10px var(--mono); font-weight: 700; padding: 1px 6px; border-radius: 999px; background: #e3f4ea; color: #165b39; }
.st-subwin-val { font: 15px/1.2 var(--mono); font-weight: 700; }
.st-oos-block { display: flex; flex-direction: column; gap: 7px; padding: 10px 12px; border: 1px solid #b7c3d4; border-left: 4px solid #1b5fb5; border-radius: 7px; background: #f4f7fb; }
.st-oos-block.is-pass { border-left-color: #1b7a48; background: #f2f8f1; }
.st-oos-block.is-fail { border-left-color: #c23b32; background: #fbf3f2; }
.st-oos-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.st-oos-tag { font: 10px var(--mono); font-weight: 700; letter-spacing: .05em; padding: 1px 7px; border-radius: 999px; background: #e3e9f3; color: #1f3f6b; }
.st-oos-verdict { margin-left: auto; font-size: 12px; font-weight: 700; }
.st-oos-block.is-pass .st-oos-verdict { color: #17633b; }
.st-oos-block.is-fail .st-oos-verdict { color: #9e261e; }
.st-robust-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 7px 11px; border-radius: 7px; border: 1px solid #cfd3c9; background: #fafaf6; }
.st-robust-bar.is-robust { border-color: #6ab58d; background: #eef7f1; }
.st-robust-bar.is-partial { border-color: #deb168; background: #fdf6e9; }
.st-robust-bar.is-fragile { border-color: #dc8a84; background: #fdf0ee; }
.st-factory-mini { font: 10px var(--mono); font-weight: 700; padding: 1px 5px; border-radius: 4px; border: 1px solid; }
.st-factory-mini.is-ok { background: #e6f5ec; border-color: #93c9a6; color: #165630; }
.st-factory-mini.is-info { background: #e6f0fb; border-color: #9fbce2; color: #1d4a80; }
.st-factory-mini.is-err { background: #fde9e8; border-color: #e2a4a0; color: #96221c; }
.st-factory-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; padding: 7px 11px; border-radius: 7px; border: 1px solid #cfd3c9; background: #f5f8f5; }
.st-factory-bar.is-warn { border-color: #df9e99; background: #fdf2f1; }
.st-shadow-panel { display: flex; flex-direction: column; gap: 10px; border-left: 4px solid #1b7a48; }
.st-shadow-base-row { background: #f4f5ef; }

.st-lens-active-bar { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 6px 10px; border-radius: 6px; background: #eef4e5; border: 1px solid #9db47d; }
.st-mem-card.is-highlighted { border-color: #9a6b00; border-left: 4px solid #c69116; background: #fdf9ea; }

/* Multi-Model Control Bar */
.st-control-bar { padding: 12px 14px; display: flex; flex-direction: column; gap: 10px; background: #f8f8f4 !important; }
.st-ctrl-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.st-ctrl-row--loop { padding-top: 9px; border-top: 1px solid #dcdfd5; }
.st-ctrl-tag { font: 11.5px var(--mono); font-weight: 700; color: #394136; padding: 3px 9px; background: #e8eae0; border: 1px solid #c6cac0; border-radius: 5px; white-space: nowrap; }
.st-route-checks { display: flex; flex-wrap: wrap; gap: 6px; }
.st-check-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 10px;
  font-size: 13px;
  border: 1px solid #bfc3b8;
  border-radius: 999px;
  background: #ffffff;
  cursor: pointer;
  user-select: none;
  transition: background 150ms ease, border-color 150ms ease, transform 150ms ease;
}
.st-check-chip:hover { border-color: var(--ink); transform: translateY(-1px); }
.st-check-chip.is-checked { border-color: #466517; background: #ecf4d6; color: #24390a; font-weight: 600; }
.st-stop-btn { border-color: #a9372d; color: #7e2119; }

.st-run-strip { padding: 9px 12px; background: #ffffff; border: 1px solid #d5d8ce; border-left: 4px solid var(--ink); border-radius: 6px; display: flex; flex-direction: column; gap: 6px; position: relative; overflow: hidden; }
.st-run-strip--running { border-left-color: #2f6db8; background: linear-gradient(90deg, #f2f7fd 0%, #e7f1fb 50%, #f2f7fd 100%); background-size: 200% 100%; animation: stRunShimmer 2.8s linear infinite; }
.st-run-strip--completed { border-left-color: #4d7b21; background: #f3f8ec; }
.st-run-strip--failed { border-left-color: #a9372d; background: #faf0ee; }
@keyframes stRunShimmer { from { background-position: 200% 0; } to { background-position: -200% 0; } }
.st-run-head { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.st-round-logs { display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; }
.st-round-log { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px; }

/* Cockpit */
.st-cockpit { display: grid; grid-template-columns: 280px minmax(0, 1fr); gap: 14px; align-items: start; }
.st-rail { padding: 12px; display: flex; flex-direction: column; gap: 10px; position: sticky; top: 16px; }
.st-rail-head { display: flex; align-items: center; justify-content: space-between; padding-bottom: 8px; border-bottom: 1px solid #d5d8ce; }
.st-filter-tabs { display: inline-flex; padding: 2px; gap: 2px; border: 1px solid #c2c5ba; border-radius: 6px; background: #e8eae2; }
.st-filter-btn { padding: 4px 10px; font-size: 12.5px; font-weight: 600; border: 0; border-radius: 4px; background: transparent; color: var(--ink-soft); transition: background 140ms ease, color 140ms ease; }
.st-filter-btn.is-active { background: var(--ink); color: var(--paper); }

.st-cand-list { display: flex; flex-direction: column; gap: 7px; }
.st-cand-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  text-align: left;
  width: 100%;
  padding: 9px 11px;
  background: #ffffff;
  border: 1px solid #cfd2c8;
  border-radius: 7px;
  transition: background 150ms ease, border-color 150ms ease, transform 150ms ease, box-shadow 150ms ease;
}
.st-cand-item:hover { border-color: var(--ink); background: #f6f8ec; transform: translateX(2px); }
.st-cand-item.is-selected { background: #eff5dc; border-color: #3f5111; border-left: 4px solid #3f5111; box-shadow: 0 4px 12px -8px rgba(47, 74, 15, 0.35); }
.st-cand-row1 { display: flex; align-items: center; gap: 6px; }
.st-star { color: #b67d00; font-size: 13px; }
.st-score { margin-left: auto; font: 12px var(--mono); font-weight: 600; color: var(--ink-soft); }
.st-cand-name { font-size: 13.5px; font-weight: 600; color: var(--ink); line-height: 1.35; }
.st-cand-sub { font-size: 12px; color: var(--ink-faint); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.st-empty { padding: 14px 4px; }

.st-stage { min-width: 0; display: flex; flex-direction: column; gap: 12px; }
.st-cand-head { padding: 14px 16px; display: flex; flex-direction: column; gap: 9px; background: linear-gradient(180deg, #f5f8ea 0%, #eef2e2 100%) !important; }
.st-head-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.st-prov-line { display: flex; flex-wrap: wrap; gap: 6px 14px; font-size: 12.5px; color: var(--ink-soft); }
.st-jev-mini { font: 10px var(--mono); font-weight: 700; padding: 1px 5px; border-radius: 4px; border: 1px solid; }
.st-jev-mini.is-pass { background: #e3f4ea; border-color: #7bbf99; color: #165b39; }
.st-jev-mini.is-warn { background: #fdf0dd; border-color: #d69c46; color: #8c4d05; }
.st-jev-sentinel-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
  padding: 6px 10px;
  border-radius: 6px;
  border: 1px solid #c3d5e7;
  background: #f2f7fc;
  font-size: 12px;
}
.st-jev-sentinel-bar.is-warn { border-color: #deb168; background: #fdf6e9; }
.st-jev-s-tag { font: 11px var(--mono); font-weight: 700; color: #184f8e; }
.st-jev-s-pill { font: 11px var(--mono); font-weight: 700; padding: 1px 8px; border-radius: 999px; }
.st-jev-s-pill.is-low { background: #e3f4ea; color: #165b39; }
.st-jev-s-pill.is-mid { background: #fdf0d8; color: #8c5206; }
.st-jev-s-pill.is-high { background: #fdebe9; color: #9e261e; }
.st-jev-s-pill.is-info { background: #e4eef9; color: #184f8e; }
.st-summary-box { margin: 0; padding: 9px 12px; background: #ffffff; border: 1px solid #d1d5c8; border-radius: 6px; font-size: 13.5px; color: var(--ink); }

.st-chip-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 8px; }
.st-check-card {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 9px 11px;
  border: 1px solid #cfd2c8;
  border-radius: 6px;
  background: #ffffff;
  transition: transform 150ms ease, box-shadow 150ms ease;
}
.st-check-card:hover { transform: translateY(-1px); box-shadow: 0 4px 10px -8px rgba(24, 28, 22, 0.22); }
.st-check-card.is-pass { border-left: 3.5px solid #4c8225; }
.st-check-card.is-fail { border-left: 3.5px solid #c23b32; background: #fdf3f2; }
.st-check-icon { font-weight: 700; font-size: 14px; line-height: 1.2; }
.st-check-card.is-pass .st-check-icon { color: #255a16; }
.st-check-card.is-fail .st-check-icon { color: #9c241c; }

.st-table { width: 100%; border-collapse: separate; border-spacing: 0; font-size: 13px; border: 1px solid #cfd2c8; border-radius: 6px; overflow: hidden; }
.st-table th, .st-table td { border-bottom: 1px solid #dde0d6; border-right: 1px solid #dde0d6; padding: 7px 10px; text-align: left; }
.st-table th:last-child, .st-table td:last-child { border-right: 0; }
.st-table tr:last-child td { border-bottom: 0; }
.st-table th { background: #eceee4; font-size: 12.5px; font-weight: 600; color: var(--ink-soft); }
.st-table tbody tr { background: #ffffff; transition: background 130ms ease; }
.st-table tbody tr:hover { background: #f6f8ef; }
.st-pos { color: #1d5d1a; font-weight: 600; }
.st-neg { color: #9c241c; font-weight: 600; }

/* Contract & Learning */
.st-redline-box { padding: 10px 12px; background: #fbf4ef; border-left: 4px solid #b83c32; border-radius: 0 6px 6px 0; }
.st-meta-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; padding: 9px 11px; background: #ffffff; border: 1px solid #cfd2c8; border-radius: 6px; font-size: 12.5px; }
.st-meta-grid > div { display: flex; flex-direction: column; gap: 2px; }
.st-lens-row { display: flex; flex-wrap: wrap; gap: 6px; }
.st-lens-pill { padding: 2px 9px; font-size: 12px; background: #eef1e6; border: 1px solid #c5cab9; border-radius: 999px; color: var(--ink); }
.st-box { padding: 12px; background: #ffffff; border: 1px solid #cfd2c8; border-radius: 7px; }
.st-exam-qs { margin: 0; padding-left: 18px; display: flex; flex-direction: column; gap: 8px; }
.st-grade-box { padding: 10px 12px; background: #f1f7ea; border-left: 4px solid #558021; border-radius: 0 6px 6px 0; display: flex; flex-direction: column; gap: 5px; }
.st-mem-list { display: flex; flex-direction: column; gap: 8px; max-height: 620px; overflow-y: auto; padding-right: 4px; }
.st-mem-card {
  padding: 10px 12px;
  background: #ffffff;
  border: 1px solid #cfd2c8;
  border-radius: 7px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  transition: border-color 150ms ease, box-shadow 150ms ease, transform 150ms ease;
}
.st-mem-card:hover { border-color: #9ba192; box-shadow: 0 4px 12px -9px rgba(24, 28, 22, 0.22); transform: translateY(-1px); }
.st-mem-top { display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }
.st-mapping { margin: 0; font-size: 13px; color: var(--ink); padding: 6px 9px; border-radius: 5px; background: #eef4de; }
.st-mem-summary { margin: 0; white-space: pre-wrap; }

/* Shared micro typography & inputs */
.st-h2 { font-size: 18px; font-weight: 700; color: var(--ink); margin: 0; }
.st-h3 { font-size: 15px; font-weight: 700; color: var(--ink); margin: 0; }
.st-h4 { font-size: 13px; font-weight: 700; color: var(--ink-soft); margin: 0; }
.st-strong { font-size: 13.5px; font-weight: 600; color: var(--ink); }
.st-small { font-size: 13.5px; color: var(--ink); }
.st-body { font-size: 14px; line-height: 1.6; color: var(--ink); margin: 0; }
.st-sub { font-size: 12.5px; line-height: 1.5; color: var(--ink-faint); }
.st-warn-text { color: #7a520f; }
.st-bullet { margin: 0; padding-left: 18px; font-size: 13.5px; color: var(--ink); line-height: 1.65; }
.st-label { display: block; font-size: 13px; font-weight: 500; color: var(--ink-soft); }
.st-input { width: 100%; padding: 6px 10px !important; border: 1px solid #adb1a4; border-radius: 6px !important; background: #ffffff !important; color: var(--ink); font-size: 13.5px; line-height: 1.45; }
.st-select { padding: 5px 10px !important; border: 1px solid #adb1a4; border-radius: 6px !important; background: #ffffff !important; color: var(--ink); font-size: 13.5px; height: 34px; }
.st-select-wide { min-width: 240px; max-width: 310px; }
.st-select-mid { min-width: 150px; max-width: 210px; }
.st-select-xs { width: 76px; }
.st-grow { flex: 1 1 200px; min-width: 0; }
.st-btn-sm { font-size: 13px; padding: 6px 13px; gap: 6px; white-space: nowrap; border-radius: 6px !important; }
.st-btn-xs { font-size: 12.5px; padding: 4px 10px; gap: 5px; white-space: nowrap; border-radius: 5px !important; }
.st-link-btn { font-size: 12.5px; font-weight: 600; color: #3f5111; background: transparent; border: 0; border-radius: 5px; padding: 3px 7px; white-space: nowrap; transition: background 140ms ease, color 140ms ease; }
.st-link-btn:hover { background: var(--accent); color: var(--ink); }
.st-link-summary { font-size: 13px; font-weight: 600; color: #3f5111; cursor: pointer; }
.st-details { padding-top: 6px; border-top: 1px solid #d7dad0; }
.st-mono-tag { font: 11.5px var(--mono); padding: 1px 6px; border-radius: 4px; background: #eaebe3; border: 1px solid #cfd1c8; color: var(--ink-soft); }
.st-output { margin: 0; max-height: 360px; overflow: auto; padding: 11px; background: #ffffff; border: 1px solid #cfd2c8; border-radius: 6px; font: 12.5px/1.6 var(--mono); color: var(--ink); white-space: pre-wrap; overflow-wrap: anywhere; }
.st-output--short { max-height: 220px; }
.st-badge { display: inline-block; padding: 2px 9px; font-size: 12px; font-weight: 600; border: 1px solid transparent; border-radius: 999px; white-space: nowrap; }
.st-badge--mini { padding: 1px 7px; font-size: 11.5px; }
.st-badge--ok { background: #e3f2da; border-color: #6a9440; color: #24480e; }
.st-badge--info { background: #e3eef9; border-color: #5483bc; color: #194173; }
.st-badge--warn { background: #f8efd7; border-color: #be9432; color: #6e4f0e; }
.st-badge--error { background: #f9e6e4; border-color: #be4d42; color: #822219; }
.st-badge--neutral { background: #eceee6; border-color: #adb1a4; color: #494d45; }

@media (max-width: 1100px) { .st-template-grid, .st-kpi-strip, .st-subwin-strip { grid-template-columns: repeat(2, 1fr); } .st-cockpit, .st-two-col, .st-learning-grid { grid-template-columns: 1fr; } .st-rail { position: static; } .st-meta-grid { grid-template-columns: 1fr; } }
@media (max-width: 640px) { .st-template-grid, .st-kpi-strip, .st-subwin-strip { grid-template-columns: 1fr; } }
</style>
