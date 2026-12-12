<template>
  <section class="deb-root" :class="{ 'is-dark': isDark }">
    <!-- ═══════════════════════════════════════════════════════════════ -->
    <!-- LIVING COUNCIL ARENA HEADER + ANIMATED ROUNDTABLE STAGE         -->
    <!-- ═══════════════════════════════════════════════════════════════ -->
    <header class="deb-hero">
      <div class="deb-hero-top">
        <div class="deb-hero-title">
          <div class="deb-kicker">PHOENIX INTERNAL RESEARCH COMMITTEE · LIVE MULTI-MODEL COUNCIL</div>
          <h2>🏛 内部科研委员会</h2>
          <p class="deb-sub">
            让不同家族的顶级模型坐到同一张圆桌前：并发提案、互问交锋、0.5 秒 SymPy/硬约束裁判、终审收束，全过程支持 7 格式证据打包沉淀。
          </p>
        </div>
        <div class="deb-head-actions">
          <button
            type="button"
            class="deb-btn is-glass"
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
            ✨ 发起新议题
          </button>
        </div>
      </div>

      <!-- Visual 4-Station Live Roundtable Diagram -->
      <div class="deb-arena" aria-label="委员会圆桌推演流">
        <div class="deb-station" :class="{ 'is-active': activeStageIndex === 0, 'is-pulse': isActiveDebateRunning && activeStageIndex === 0 }">
          <div class="deb-st-head">
            <span class="deb-st-ico">🚀</span>
            <span class="deb-st-name">并发主攻组</span>
          </div>
          <div class="deb-st-avatars">
            <span
              v-for="(chip, ci) in stageProposerChips"
              :key="ci"
              class="deb-avatar-chip"
              :style="{ '--v-color': chip.color }"
              :title="chip.full"
            >
              <i>{{ chip.crest }}</i> {{ chip.label }}
            </span>
          </div>
        </div>

        <div class="deb-flow-arrow" :class="{ 'is-flowing': isActiveDebateRunning }" aria-hidden="true">
          <span></span>
        </div>

        <div class="deb-station is-referee" :class="{ 'is-active': activeStageIndex === 0 && isActiveDebateRunning }">
          <div class="deb-st-head">
            <span class="deb-st-ico">🔬</span>
            <span class="deb-st-name">0.5s 确定性裁判</span>
          </div>
          <div class="deb-st-avatars">
            <span class="deb-avatar-chip" style="--v-color: #818cf8"><i>∑</i> SymPy + 硬约束</span>
          </div>
        </div>

        <div class="deb-flow-arrow" :class="{ 'is-flowing': isActiveDebateRunning }" aria-hidden="true">
          <span></span>
        </div>

        <div class="deb-station" :class="{ 'is-active': activeStageIndex === 1, 'is-pulse': isActiveDebateRunning && activeStageIndex === 1 }">
          <div class="deb-st-head">
            <span class="deb-st-ico">⚔</span>
            <span class="deb-st-name">红队交叉质询</span>
          </div>
          <div class="deb-st-avatars">
            <span
              v-if="stageExaminerChip"
              class="deb-avatar-chip"
              :style="{ '--v-color': stageExaminerChip.color }"
              :title="stageExaminerChip.full"
            >
              <i>{{ stageExaminerChip.crest }}</i> {{ stageExaminerChip.label }}
            </span>
            <span v-else class="deb-avatar-chip is-muted">未启用</span>
          </div>
        </div>

        <div class="deb-flow-arrow" :class="{ 'is-flowing': isActiveDebateRunning }" aria-hidden="true">
          <span></span>
        </div>

        <div class="deb-station" :class="{ 'is-active': activeStageIndex === 2 || activeStageIndex === 3, 'is-pulse': isActiveDebateRunning && activeStageIndex === 2 }">
          <div class="deb-st-head">
            <span class="deb-st-ico">⚖</span>
            <span class="deb-st-name">终审与主人拍板</span>
          </div>
          <div class="deb-st-avatars">
            <span
              v-if="stageArbiterChip"
              class="deb-avatar-chip"
              :style="{ '--v-color': stageArbiterChip.color }"
              :title="stageArbiterChip.full"
            >
              <i>{{ stageArbiterChip.crest }}</i> {{ stageArbiterChip.label }}
            </span>
            <span class="deb-avatar-chip" style="--v-color: #c084fc"><i>🎙</i> 课题主人</span>
          </div>
        </div>
      </div>
    </header>

    <div v-if="localError || localNotice" class="deb-alerts">
      <p v-if="localError" class="deb-alert is-err" role="alert">{{ localError }}</p>
      <p v-if="localNotice" class="deb-alert is-ok" role="status">{{ localNotice }}</p>
    </div>

    <!-- Debate History Strip -->
    <div v-if="debates.length" class="deb-strip" role="tablist" aria-label="本课题内部委员会记录">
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

    <!-- ═══════════════════════════════════════════════════════════════ -->
    <!-- MODE A: VIVID COMMITTEE LINEUP & TOPIC COMPOSER                 -->
    <!-- ═══════════════════════════════════════════════════════════════ -->
    <section v-if="showComposer || !activeDebate" class="deb-card deb-composer">
      <div class="deb-card-head">
        <div class="deb-head-left">
          <h3>🎯 召集委员会阵容与议题</h3>
          <span v-if="liveModelsSummary" class="deb-meta-chip">{{ liveModelsSummary }}</span>
        </div>
        <!-- 1-Click Tactile Lineup Presets -->
        <div class="deb-presets" role="group" aria-label="快捷委员会阵容预设">
          <button type="button" class="deb-preset-btn" :class="{ 'is-picked': activePreset === 'flagship' }" @click="applyLineupPreset('flagship')">
            ⚡ 旗舰三巨头
          </button>
          <button type="button" class="deb-preset-btn" :class="{ 'is-picked': activePreset === 'fast' }" @click="applyLineupPreset('fast')">
            🔥 极速双雄
          </button>
          <button type="button" class="deb-preset-btn" :class="{ 'is-picked': activePreset === 'deep3' }" @click="applyLineupPreset('deep3')">
            💎 三路极限深研
          </button>
        </div>
      </div>

      <div class="deb-topic-wrap">
        <label class="deb-field">
          <span>本场研讨核心议题（由你出题，多模型在 Phoenix 内部独立交锋论证）</span>
          <textarea
            v-model="topicInput"
            rows="3"
            placeholder="输入想让多模型共同攻克的核心科学/工程问题，或直接点下方灵感卡片一键填入…"
          ></textarea>
        </label>
        <div class="deb-spark-row">
          <span class="deb-spark-label">💡 议题灵感：</span>
          <button
            v-for="(sp, si) in topicSparks"
            :key="si"
            type="button"
            class="deb-spark-chip"
            @click="topicInput = sp.text"
          >
            {{ sp.badge }}
          </button>
        </div>
      </div>

      <!-- Seat Group 1: Concurrent Proposers (1-3) -->
      <div class="deb-seat-section is-proposer">
        <div class="deb-seat-head">
          <strong>🚀 ① 并发提案 / 答辩主攻组（首轮同时起草，次轮正面回应红队质询）</strong>
          <button
            v-if="proposerSeats.length < 3"
            type="button"
            class="deb-mini-btn is-glow"
            @click="addProposerSeat"
          >
            ＋ 加一位并发模型（最多 3 席）
          </button>
        </div>

        <div v-for="(seat, idx) in proposerSeats" :key="seat.uid" class="deb-seat-row">
          <span class="deb-seat-avatar" :style="{ '--v-color': vendorMeta(seat.platformId).color }">
            <i>{{ vendorMeta(seat.platformId).crest }}</i> 主攻 #{{ idx + 1 }}
          </span>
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
        <div class="deb-seat-section is-examiner">
          <div class="deb-seat-head">
            <strong>⚔ ② 红队交叉质询官（专挑漏洞、提可证伪反问）</strong>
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

        <div class="deb-seat-section is-arbiter">
          <div class="deb-seat-head">
            <strong>⚖ ③ 终审仲裁官（收束共识、提炼待你拍板项）</strong>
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
          <span class="deb-launch-ico">🚀</span>
          <span>{{ busyStart ? '正在召集席位并启动后台推演…' : '敲锤开议 · 启动内部科研委员会（后台异步断点运行）' }}</span>
        </button>
      </div>
    </section>

    <!-- ═══════════════════════════════════════════════════════════════ -->
    <!-- MODE B: LIVE DEBATE ARENA, 7-FORMAT EXPORTER & TRANSCRIPT       -->
    <!-- ═══════════════════════════════════════════════════════════════ -->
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
          <strong>当前动态：</strong>{{ activeDebate.progress || activeDebate.stop_reason || '就绪' }}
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

      <!-- 7-Format Evidence & Argumentation Export Hub -->
      <section class="deb-card deb-export-card">
        <div class="deb-export-head">
          <div>
            <strong>📦 委员会成果多格式导出与证据打包</strong>
            <span class="deb-export-sub">
              含结论、完整多轮论证、公式审计与支持数据，打包命名：<code>项目名_YYYYMMDD_6位编码.zip</code>
            </span>
          </div>
          <div class="deb-export-primary-actions">
            <button
              type="button"
              class="deb-btn is-zip"
              :disabled="!!busyExport"
              @click="handleExportDebate('zip', { previewMedia: true })"
            >
              {{ busyExport === 'zip' ? '打包生成 7 格式中…' : '📦 一键打包 ZIP（全套 7 格式 + 落盘）' }}
            </button>
            <button
              type="button"
              class="deb-btn"
              :disabled="!!busyExport"
              @click="handlePreviewMedia"
            >
              {{ busyExport === 'preview' ? '渲染图表中…' : '🎞 预览 PNG 看板 & GIF 动图' }}
            </button>
          </div>
        </div>

        <div class="deb-fmt-bar" role="group" aria-label="单项格式导出">
          <button
            v-for="fmt in EXPORT_FORMAT_ITEMS"
            :key="fmt.key"
            type="button"
            class="deb-fmt-pill"
            :disabled="!!busyExport"
            :title="fmt.hint"
            @click="handleExportDebate(fmt.key)"
          >
            <span>{{ busyExport === fmt.key ? '生成中…' : fmt.label }}</span>
          </button>
        </div>

        <!-- Export Receipt Banner (shows exact zip name + local path + file sizes) -->
        <div v-if="lastExportMeta" class="deb-export-receipt">
          <div class="deb-receipt-row">
            <span class="deb-zip-tag">✓ 打包名：<code>{{ lastExportMeta.zip_filename }}</code>（{{ formatBytes(lastExportMeta.zip_size_bytes) }}）</span>
            <button
              type="button"
              class="deb-mini-btn"
              @click="copyZipName(lastExportMeta.zip_filename)"
            >
              📋 复制包名
            </button>
          </div>
          <div v-if="lastExportMeta.saved_zip_path" class="deb-receipt-path">
            本地已归档：<code>{{ lastExportMeta.saved_zip_path }}</code>
          </div>
          <div v-if="lastExportMeta.files?.length" class="deb-receipt-files">
            <span v-for="f in lastExportMeta.files" :key="f.filename" class="deb-rf-chip">
              {{ f.format.toUpperCase() }} · {{ formatBytes(f.size_bytes) }}
            </span>
          </div>
        </div>

        <!-- Inline Live PNG Dashboard & Animated GIF Preview -->
        <div v-if="previewMedia.pngUrl || previewMedia.gifUrl" class="deb-media-preview">
          <div class="deb-media-head">
            <strong>🎞 论证看板与圆桌演进动图预览</strong>
            <button type="button" class="deb-mini-btn" @click="previewMedia = { pngUrl: '', gifUrl: '' }">收起预览</button>
          </div>
          <div class="deb-media-grid">
            <figure v-if="previewMedia.pngUrl" class="deb-media-box">
              <figcaption>📊 PNG 论证看板图（耗时 / 公式 / 收束漏斗）</figcaption>
              <img :src="previewMedia.pngUrl" alt="委员会论证看板 PNG" />
            </figure>
            <figure v-if="previewMedia.gifUrl" class="deb-media-box">
              <figcaption>🎞 GIF 圆桌逐轮演进回放动画</figcaption>
              <img :src="previewMedia.gifUrl" alt="委员会动态演进 GIF" />
            </figure>
          </div>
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
            <span>🚀</span>
            <span>{{ busyAction ? '正在注入指令并续跑…' : `注入指令并继续第 ${(activeDebate.completed_rounds || 0) + 1} 轮研讨` }}</span>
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

const EXPORT_FORMAT_ITEMS = [
  { key: 'md', label: '📝 MD 报告', hint: 'Markdown 完整论证报告（含 LaTeX 公式）' },
  { key: 'json', label: '🧬 JSON 协议', hint: '全量结构化机器可读证据协议包' },
  { key: 'csv', label: '📊 CSV 台账', hint: '逐轮发言耗时、SymPy 审计与验真分数表（Excel 直开）' },
  { key: 'docx', label: '📘 Word (.docx)', hint: 'Word 正式报告（含原生可编辑 OMML 公式 + 看板图）' },
  { key: 'png', label: '🖼 PNG 看板', hint: '200-DPI 双面板科研看板图' },
  { key: 'gif', label: '🎞 GIF 动图', hint: '多帧动态回放圆桌论证与收束演进动画' },
  { key: 'py', label: '🐍 Python (.py)', hint: '可独立运行的硬约束与公式复算验证脚本' },
]

const VENDOR_VISUALS = {
  codex: { crest: '✦', color: '#38bdf8' },
  antigravity_gemini: { crest: '✧', color: '#34d399' },
  bailian_token_plan: { crest: '◈', color: '#fbbf24' },
  deepseek_official: { crest: '⚡', color: '#a3e635' },
  ollama_local: { crest: '⬢', color: '#c084fc' },
}

const debates = ref([])
const selectedDebateId = ref('')
const showComposer = ref(true)
const liveCatalog = ref(null)
const busyRefreshModels = ref(false)
const busyStart = ref(false)
const busyAction = ref(false)
const busyExport = ref('')
const localError = ref('')
const localNotice = ref('')
const lastExportMeta = ref(null)
const previewMedia = ref({ pngUrl: '', gifUrl: '' })

const topicInput = ref('')
const activePreset = ref('flagship')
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

const isActiveDebateRunning = computed(
  () => !showComposer.value && !!activeDebate.value && isRunningStatus(activeDebate.value.status),
)

const activeStageIndex = computed(() => {
  if (showComposer.value || !activeDebate.value) return -1
  const deb = activeDebate.value
  const prog = String(deb.progress || '')
  if (deb.status === 'paused_for_owner') return 3
  if (prog.includes('质询')) return 1
  if (prog.includes('仲裁') || prog.includes('收束')) return 2
  if (isRunningStatus(deb.status)) return 0
  const lastTurn = (deb.turns || [])[deb.turns.length - 1]
  if (!lastTurn) return 0
  return { propose: 0, defend: 0, cross_examine: 1, adjudicate: 2, owner_interjection: 3 }[lastTurn.phase] ?? 2
})

function vendorMeta(platformId) {
  return VENDOR_VISUALS[platformId] || { crest: '●', color: '#38bdf8' }
}

function seatToChip(seat) {
  if (!seat?.routeId && !seat?.route_id) return null
  const rid = seat.routeId || seat.route_id
  const pid = seat.platformId || seat.platform_id || allModelsById.value.get(rid)?.platform_id || ''
  const vm = vendorMeta(pid)
  const disp = seat.label || allModelsById.value.get(rid)?.display_model || rid
  const eff = seat.effort || seat.reasoning_effort_label || seat.reasoning_effort || ''
  return {
    crest: vm.crest,
    color: vm.color,
    label: shortText(disp, 16),
    full: eff ? `${disp} (${eff})` : disp,
  }
}

const stageProposerChips = computed(() => {
  const list = (!showComposer.value && activeDebate.value)
    ? (activeDebate.value.proposers || [])
    : proposerSeats.value
  return list.map(seatToChip).filter(Boolean)
})

const stageExaminerChip = computed(() => {
  if (!showComposer.value && activeDebate.value) {
    return activeDebate.value.examiner ? seatToChip(activeDebate.value.examiner) : null
  }
  return enableExaminer.value ? seatToChip(examinerSeat.value) : null
})

const stageArbiterChip = computed(() => {
  if (!showComposer.value && activeDebate.value) {
    return activeDebate.value.arbiter ? seatToChip(activeDebate.value.arbiter) : null
  }
  return enableArbiter.value ? seatToChip(arbiterSeat.value) : null
})

const topicSparks = computed(() => {
  const isStrat = props.quest?.domain === 'strategy'
  if (isStrat) {
    return [
      { badge: '🔍 排查过拟合与样本外漂移', text: '对比当前 WFO 滚动窗口下的胜率衰减与换手成本，从微观结构角度识别是否存在隐蔽的未来函数或 regime 切换退化，给出可量化证伪阈值。' },
      { badge: '⚖ 收益-回撤前沿重优化', text: '在严格维持实盘 T+1 与滑点约束下，设计一组与当前主力策略低相关的新因子/出场机制，并用定量指标证明组合夏普提升与最大回撤下降。' },
    ]
  }
  return [
    { badge: '⚖ 双向吹吸 G.5a vs G.5b 定量 PK', text: '在 11 km / Ma 0.85 与 15 mm 夹层总厚约束下，同口径对比同口双母线稳态换向（G.5a）与顺流向交错阵列（G.5b）的真实净推力、串漏损失、待机能耗与回吸短路边界。' },
    { badge: '🔬 G.3 计量闭合与局部可压缩流审计', text: '围绕 G.3 Coanda 比例阀基线，构建从引气总压、内流道摩阻到缝面有效动量与壁面压力积分的闭环守恒校验方程，并排查 2 m² 与 4 m² 铺设面积的口径一致性。' },
    { badge: '🌬 极端风场包线与四态待机净收益', text: '结合 NASA MERRA-2 实测极值大气剖面，评估工作/零差动/深待机/切换四态下的等效推进折损，推导全任务净收益变号的临界工作占空比公式。' },
  ]
})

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

function makeSeat(platformObj, preferTier = 'high', modelIndex = 0) {
  const models = platformObj?.models || []
  const picked = models[modelIndex] || models[0]
  const routeId = (modelIndex === 0 ? platformObj?.default_route_id : null) || picked?.route_id || ''
  return {
    uid: `seat_${seatUid++}`,
    platformId: platformObj?.platform_id || '',
    routeId,
    effort: defaultEffortForRoute(routeId, preferTier),
  }
}

function onSeatPlatformChange(seat) {
  userEditedSeats.value = true
  activePreset.value = ''
  const models = modelsForPlatform(seat.platformId)
  seat.routeId = models[0]?.route_id || ''
  seat.effort = defaultEffortForRoute(seat.routeId, 'high')
}

function onSeatRouteChange(seat) {
  userEditedSeats.value = true
  activePreset.value = ''
  seat.effort = defaultEffortForRoute(seat.routeId, 'high')
}

function applyLineupPreset(presetKey) {
  const plats = automaticPlatforms.value
  if (!plats.length) return
  activePreset.value = presetKey
  userEditedSeats.value = false
  const byId = Object.fromEntries(plats.map((p) => [p.platform_id, p]))
  const pCodex = byId.codex || plats[0]
  const pAgy = byId.antigravity_gemini || plats[1] || plats[0]
  const pBailian = byId.bailian_token_plan || plats[2] || plats[plats.length - 1]

  if (presetKey === 'fast') {
    proposerSeats.value = [makeSeat(pCodex, 'high'), makeSeat(pAgy, 'high', 1)]
    enableExaminer.value = true
    examinerSeat.value = { ...makeSeat(pBailian, 'high'), uid: 'examiner' }
    enableArbiter.value = true
    arbiterSeat.value = { ...makeSeat(pCodex, 'high'), uid: 'arbiter' }
    maxRounds.value = 2
    pauseEveryRounds.value = 1
    localNotice.value = '已套用「🔥 极速双雄」阵容（全员 High 档，约 1–2 分钟出一轮结果）。'
  } else if (presetKey === 'deep3') {
    const sBailian = makeSeat(pBailian, 'max', 1) // deepseek-v4-pro if present
    proposerSeats.value = [makeSeat(pCodex, 'ultra'), makeSeat(pAgy, 'xhigh'), sBailian]
    enableExaminer.value = true
    examinerSeat.value = { ...makeSeat(pBailian, 'xhigh', 0), uid: 'examiner' }
    enableArbiter.value = true
    arbiterSeat.value = { ...makeSeat(pCodex, 'xhigh'), uid: 'arbiter' }
    maxRounds.value = 3
    pauseEveryRounds.value = 1
    localNotice.value = '已套用「💎 三路极限深研」阵容（GPT + Gemini + 百炼三巨头并发主攻）。'
  } else {
    // flagship
    proposerSeats.value = pAgy !== pCodex ? [makeSeat(pCodex, 'xhigh'), makeSeat(pAgy, 'xhigh')] : [makeSeat(pCodex, 'xhigh')]
    enableExaminer.value = true
    examinerSeat.value = { ...makeSeat(pBailian, 'max', 1), uid: 'examiner' }
    enableArbiter.value = true
    arbiterSeat.value = { ...makeSeat(pCodex, 'xhigh'), uid: 'arbiter' }
    maxRounds.value = 3
    pauseEveryRounds.value = 1
  }
}

function initDefaultSeats({ upgradeFlagship = false } = {}) {
  const plats = automaticPlatforms.value
  if (!plats.length) return
  if (!proposerSeats.value.length || (upgradeFlagship && !userEditedSeats.value)) {
    applyLineupPreset(activePreset.value || 'flagship')
    localNotice.value = ''
  }
}

function addProposerSeat() {
  if (proposerSeats.value.length >= 3 || !automaticPlatforms.value.length) return
  userEditedSeats.value = true
  activePreset.value = ''
  const used = new Set(proposerSeats.value.map((s) => s.platformId))
  const nextPlat = automaticPlatforms.value.find((p) => !used.has(p.platform_id)) || automaticPlatforms.value[0]
  proposerSeats.value.push(makeSeat(nextPlat, 'high'))
}

function removeProposerSeat(idx) {
  if (proposerSeats.value.length <= 1) return
  userEditedSeats.value = true
  activePreset.value = ''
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

function formatBytes(n) {
  const v = Number(n || 0)
  if (v >= 1024 * 1024) return `${(v / (1024 * 1024)).toFixed(2)} MB`
  if (v >= 1024) return `${(v / 1024).toFixed(1)} KB`
  return `${v} B`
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
  lastExportMeta.value = null
  previewMedia.value = { pngUrl: '', gifUrl: '' }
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
    title: cp.title || '内部科研委员会共识',
    summary: cp.statement || String(cp),
    conclusion: 'committee_debate_consensus',
  })
  localNotice.value = `已将「${cp.title || '共识'}」沉淀至 Phoenix 共识与禁区库。`
}

function triggerBase64Download(base64Str, filename, mimeType) {
  if (!base64Str || typeof document === 'undefined') return
  const bin = atob(base64Str)
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i)
  const blob = new Blob([bytes], { type: mimeType || 'application/octet-stream' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename || 'committee_export.zip'
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1500)
}

async function copyZipName(name) {
  if (!name) return
  try {
    await navigator.clipboard.writeText(name)
    localNotice.value = `已复制打包文件名：${name}`
  } catch {
    localError.value = '浏览器剪贴板受限，请直接手动选中复制。'
  }
}

async function handleExportDebate(fmt, { previewMedia: wantPreview = false } = {}) {
  if (!activeDebate.value || busyExport.value) return
  localError.value = ''
  busyExport.value = fmt
  try {
    const res = await studioApi.exportDebate(activeDebate.value.debate_id, {
      format: fmt,
      save_to_local: true,
      include_preview_media: wantPreview,
    })
    lastExportMeta.value = res
    if (res.preview_png_base64) {
      previewMedia.value.pngUrl = `data:image/png;base64,${res.preview_png_base64}`
    }
    if (res.preview_gif_base64) {
      previewMedia.value.gifUrl = `data:image/gif;base64,${res.preview_gif_base64}`
    }
    triggerBase64Download(res.content_base64, res.filename, res.mime_type)
    localNotice.value = fmt === 'zip'
      ? `全套 7 格式证据已打包：${res.zip_filename}（${formatBytes(res.zip_size_bytes)}）并自动落盘本地！`
      : `已导出 ${res.filename}（${formatBytes(res.size_bytes)}）。`
  } catch (err) {
    localError.value = err?.message || `导出 ${fmt} 失败`
  } finally {
    busyExport.value = ''
  }
}

async function handlePreviewMedia() {
  if (!activeDebate.value || busyExport.value) return
  localError.value = ''
  busyExport.value = 'preview'
  try {
    const res = await studioApi.exportDebate(activeDebate.value.debate_id, {
      format: 'png',
      save_to_local: false,
      include_preview_media: true,
    })
    lastExportMeta.value = res
    previewMedia.value = {
      pngUrl: res.preview_png_base64 ? `data:image/png;base64,${res.preview_png_base64}` : '',
      gifUrl: res.preview_gif_base64 ? `data:image/gif;base64,${res.preview_gif_base64}` : '',
    }
  } catch (err) {
    localError.value = err?.message || '渲染看板与动图预览失败'
  } finally {
    busyExport.value = ''
  }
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
      lastExportMeta.value = null
      previewMedia.value = { pngUrl: '', gifUrl: '' }
      emit('debates-loaded', debates.value.length)
      localNotice.value = '内部科研委员会已开议！正在后台并发推演，每完成一棒自动存盘，可随时离开或暂停插话。'
      syncPolling()
    }
  } catch (err) {
    localError.value = err?.message || '启动内部科研委员会失败'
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
      localNotice.value = '已注入主人裁决并恢复后台多模型推演！'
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
      lastExportMeta.value = null
      previewMedia.value = { pngUrl: '', gifUrl: '' }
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
@keyframes councilPulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(56, 189, 248, 0.35); }
  50% { box-shadow: 0 0 0 8px rgba(56, 189, 248, 0); }
}

@keyframes flowShimmer {
  0% { background-position: 0% 50%; }
  100% { background-position: 200% 50%; }
}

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
  padding: 18px 24px 40px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  color: var(--d-ink);
  max-width: 1300px;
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

/* Living Hero + Roundtable Arena */
.deb-hero {
  border-radius: 16px;
  padding: 16px 18px;
  border: 1px solid color-mix(in srgb, var(--d-accent) 32%, var(--d-border));
  background: radial-gradient(circle at 12% 0%, rgba(56, 189, 248, 0.14), transparent 46%),
              radial-gradient(circle at 88% 10%, rgba(168, 85, 247, 0.12), transparent 44%),
              var(--d-surface);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.deb-hero-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
  flex-wrap: wrap;
}

.deb-kicker {
  font-size: 10.5px;
  font-weight: 800;
  letter-spacing: 0.09em;
  color: var(--d-accent);
}

.deb-hero-title h2 {
  margin: 2px 0 4px;
  font-size: 21px;
  letter-spacing: -0.01em;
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

/* 4-Station Roundtable Diagram */
.deb-arena {
  display: grid;
  grid-template-columns: minmax(170px, 1.35fr) 26px minmax(135px, 0.9fr) 26px minmax(145px, 1fr) 26px minmax(170px, 1.2fr);
  align-items: center;
  gap: 6px;
}

.deb-station {
  background: color-mix(in srgb, var(--d-surface-alt) 85%, transparent);
  border: 1px solid var(--d-border);
  border-radius: 12px;
  padding: 9px 11px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  transition: transform 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease;
}

.deb-station:hover {
  transform: translateY(-1px);
  border-color: color-mix(in srgb, var(--d-accent) 55%, var(--d-border));
}

.deb-station.is-active {
  border-color: var(--d-accent);
  background: color-mix(in srgb, var(--d-accent-soft) 65%, var(--d-surface));
}

.deb-station.is-pulse {
  animation: councilPulse 1.8s infinite;
}

.deb-st-head {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-weight: 700;
  color: var(--d-ink);
}

.deb-st-avatars {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
}

.deb-avatar-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 650;
  padding: 2px 7px;
  border-radius: 999px;
  border: 1px solid color-mix(in srgb, var(--v-color, #38bdf8) 55%, transparent);
  background: color-mix(in srgb, var(--v-color, #38bdf8) 14%, var(--d-surface));
  color: var(--d-ink);
  white-space: nowrap;
}

.deb-avatar-chip i {
  font-style: normal;
  color: var(--v-color, #38bdf8);
  font-weight: 900;
}

.deb-avatar-chip.is-muted {
  color: var(--d-muted);
  border-color: var(--d-border);
  background: transparent;
}

.deb-flow-arrow {
  display: flex;
  align-items: center;
  justify-content: center;
}

.deb-flow-arrow span {
  display: block;
  width: 100%;
  height: 3px;
  border-radius: 99px;
  background: linear-gradient(90deg, var(--d-border), var(--d-accent), var(--d-border));
  background-size: 200% 100%;
  opacity: 0.65;
}

.deb-flow-arrow.is-flowing span {
  opacity: 1;
  animation: flowShimmer 1.4s linear infinite;
}

/* Buttons & Chips */
.deb-btn,
.deb-mini-btn {
  border: 1px solid var(--d-border);
  background: var(--d-surface);
  color: var(--d-ink);
  border-radius: 9px;
  padding: 6px 12px;
  font-size: 12px;
  font-weight: 650;
  cursor: pointer;
  transition: all 0.15s ease;
}

.deb-btn:hover:not(:disabled),
.deb-mini-btn:hover:not(:disabled) {
  border-color: var(--d-accent);
  transform: translateY(-1px);
}

.deb-mini-btn {
  padding: 3px 9px;
  font-size: 11px;
}

.deb-mini-btn.is-glow {
  border-color: color-mix(in srgb, var(--d-accent) 50%, var(--d-border));
  background: var(--d-accent-soft);
  color: var(--d-accent);
}

.deb-btn.is-primary {
  background: linear-gradient(135deg, #0284c7, #2563eb);
  border-color: transparent;
  color: #ffffff;
}

.deb-btn.is-zip {
  background: linear-gradient(135deg, #059669, #0284c7);
  border-color: transparent;
  color: #ffffff;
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
  border-radius: 10px;
  font-size: 12.5px;
  font-weight: 500;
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
  padding: 6px 11px;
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

/* Composer & Cards */
.deb-card {
  background: var(--d-surface);
  border: 1px solid var(--d-border);
  border-radius: 15px;
  padding: 15px 17px;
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

.deb-head-left {
  display: inline-flex;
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
  padding: 2px 9px;
  border-radius: 999px;
  font-weight: 700;
}

/* Quick Lineup Presets */
.deb-presets {
  display: inline-flex;
  gap: 6px;
  flex-wrap: wrap;
}

.deb-preset-btn {
  border: 1px solid var(--d-border);
  background: var(--d-surface-alt);
  color: var(--d-ink);
  border-radius: 999px;
  padding: 4px 11px;
  font-size: 11.5px;
  font-weight: 650;
  cursor: pointer;
  transition: all 0.14s ease;
}

.deb-preset-btn:hover {
  border-color: var(--d-accent);
}

.deb-preset-btn.is-picked {
  background: var(--d-accent);
  border-color: var(--d-accent);
  color: #ffffff;
}

.deb-root.is-dark .deb-preset-btn.is-picked {
  color: #06101c;
}

/* Topic + Spark Chips */
.deb-topic-wrap {
  display: flex;
  flex-direction: column;
  gap: 7px;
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
  padding: 9px 12px;
  font-size: 13px;
  font-family: inherit;
  resize: vertical;
}

.deb-spark-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.deb-spark-label {
  font-size: 11.5px;
  color: var(--d-muted);
  font-weight: 600;
}

.deb-spark-chip {
  border: 1px dashed color-mix(in srgb, var(--d-accent) 48%, var(--d-border));
  background: color-mix(in srgb, var(--d-accent-soft) 45%, var(--d-surface));
  color: var(--d-ink);
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 11.5px;
  cursor: pointer;
  transition: all 0.14s ease;
}

.deb-spark-chip:hover {
  border-style: solid;
  border-color: var(--d-accent);
  color: var(--d-accent);
}

/* Seat Sections with Role Accent Stripes */
.deb-seat-section {
  background: var(--d-surface-alt);
  border: 1px solid var(--d-border);
  border-left: 3.5px solid var(--d-accent);
  border-radius: 11px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.deb-seat-section.is-examiner {
  border-left-color: var(--d-warn);
}

.deb-seat-section.is-arbiter {
  border-left-color: var(--d-ok);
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
  grid-template-columns: 82px minmax(145px, 1fr) minmax(165px, 1.15fr) minmax(115px, 0.8fr) auto;
  gap: 7px;
  align-items: center;
}

.deb-seat-row.is-compact {
  grid-template-columns: minmax(130px, 1.05fr) minmax(135px, 1.1fr) minmax(85px, 0.7fr);
}

.deb-seat-avatar {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 750;
  color: var(--v-color, var(--d-accent));
  white-space: nowrap;
}

.deb-seat-avatar i {
  font-style: normal;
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
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 11px 18px;
  border-radius: 11px;
  border: none;
  background: linear-gradient(135deg, #0284c7 0%, #0d9488 55%, #2563eb 100%);
  color: #ffffff;
  font-size: 13.5px;
  font-weight: 750;
  cursor: pointer;
  box-shadow: 0 4px 16px rgba(2, 132, 199, 0.25);
  transition: transform 0.14s ease, filter 0.14s ease;
}

.deb-launch-btn:hover:not(:disabled) {
  transform: translateY(-1px);
  filter: brightness(1.06);
}

.deb-launch-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
  box-shadow: none;
}

/* Export Hub Card */
.deb-export-card {
  border-color: color-mix(in srgb, var(--d-ok) 36%, var(--d-border));
  background: linear-gradient(135deg, color-mix(in srgb, var(--d-ok-soft) 35%, var(--d-surface)), var(--d-surface));
}

.deb-export-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.deb-export-sub {
  display: block;
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--d-muted);
}

.deb-export-primary-actions {
  display: flex;
  gap: 7px;
  flex-wrap: wrap;
}

.deb-fmt-bar {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.deb-fmt-pill {
  border: 1px solid var(--d-border);
  background: var(--d-surface);
  color: var(--d-ink);
  border-radius: 9px;
  padding: 5px 11px;
  font-size: 11.5px;
  font-weight: 650;
  cursor: pointer;
  transition: all 0.14s ease;
}

.deb-fmt-pill:hover:not(:disabled) {
  border-color: var(--d-accent);
  background: var(--d-accent-soft);
  color: var(--d-accent);
  transform: translateY(-1px);
}

.deb-export-receipt {
  padding: 9px 11px;
  border-radius: 10px;
  background: var(--d-surface-alt);
  border: 1px solid color-mix(in srgb, var(--d-ok) 38%, var(--d-border));
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 11.5px;
}

.deb-receipt-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.deb-zip-tag {
  color: var(--d-ok);
  font-weight: 700;
}

.deb-receipt-path {
  color: var(--d-muted);
  word-break: break-all;
}

.deb-receipt-files {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
}

.deb-rf-chip {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--d-surface);
  border: 1px solid var(--d-border);
  font-size: 10.5px;
  color: var(--d-muted);
}

.deb-media-preview {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px dashed var(--d-border);
}

.deb-media-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
}

.deb-media-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
  gap: 10px;
}

.deb-media-box {
  margin: 0;
  padding: 8px;
  border-radius: 10px;
  background: #0b1220;
  border: 1px solid var(--d-border);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.deb-media-box figcaption {
  font-size: 11px;
  color: #cbd5e1;
  font-weight: 600;
}

.deb-media-box img {
  width: 100%;
  border-radius: 7px;
  display: block;
}

/* Status, Summary & Transcript */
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

@media (max-width: 980px) {
  .deb-arena {
    grid-template-columns: 1fr;
  }
  .deb-flow-arrow {
    display: none;
  }
}
</style>
