<template>
  <div class="ck-shell" :class="`ck-theme--${theme}`">
    <p v-if="errorMsg" class="ck-banner is-err" role="alert">
      <span>{{ errorMsg }}</span>
      <button type="button" class="ck-banner-x" @click="errorMsg = ''">×</button>
    </p>
    <p v-if="okMsg" class="ck-banner is-ok" role="status" aria-live="polite">
      <span>{{ okMsg }}</span>
      <button type="button" class="ck-banner-x" @click="okMsg = ''">×</button>
    </p>

    <section v-if="!factory?.applicable" class="ck-empty-panel">
      <h3 class="ck-h3">策略工厂驾驶舱仅适用于量化策略课题</h3>
      <p class="ck-sub">
        当前课题（<code>{{ quest?.verifier_id }}</code>）属于非策略领域，系统仍记录试验次数，但自动跳过日收益正交门控与三阶段封存盲测流程。
      </p>
    </section>

    <template v-else>
      <!-- ══════════════════════════════════════════════════════════════ -->
      <!-- TOP COCKPIT HEADER: Readiness Counters + Theme + Baseline Dock -->
      <!-- ══════════════════════════════════════════════════════════════ -->
      <header class="ck-topbar" aria-label="策略工厂航电指挥条">
        <div class="ck-top-left">
          <div class="ck-brand">
            <span class="ck-live-dot" :class="topLeadDotClass"></span>
            <span class="ck-mono ck-brand-txt">PHOENIX FACTORY // COCKPIT</span>
          </div>

          <div class="ck-readiness-strip">
            <span class="ck-rcount" :class="{ 'is-go': (gradCounts.READY_FOR_OPTIMIZER || 0) > 0 }">
              GO <strong>{{ gradCounts.READY_FOR_OPTIMIZER || 0 }}</strong>
            </span>
            <span class="ck-rcount" :class="{ 'is-warn': (gradCounts.CONDITIONAL_SANDBOX || 0) > 0 }">
              HOLD <strong>{{ gradCounts.CONDITIONAL_SANDBOX || 0 }}</strong>
            </span>
            <span class="ck-rcount" :class="{ 'is-err': blockedTotal > 0 }">
              BLOCK <strong>{{ blockedTotal }}</strong>
            </span>
            <span class="ck-rcount" :class="`is-budget-${budgetTone}`" :title="trialBudget.advice">
              预算 <strong>{{ trialBudget.trials_used || 0 }}/{{ trialBudget.soft_cap || 20 }}</strong>
            </span>
            <span class="ck-rcount" title="独立互补策略家族数 / 已索引冠军日收益曲线数">
              家族 <strong>{{ ortho.independent_family_count ?? 0 }}</strong>
              <small>({{ ortho.indexed_count || 0 }}/{{ ortho.nodes?.length || 0 }})</small>
            </span>
          </div>
        </div>

        <div class="ck-top-right">
          <!-- Light / Dark Cockpit Theme Switcher -->
          <div class="ck-seg-group" role="group" aria-label="驾驶舱明暗主题切换">
            <button
              type="button"
              class="ck-seg-btn"
              :class="{ 'is-active': theme === 'obsidian' }"
              @click="setTheme('obsidian')"
            >
              🌙 深空航电
            </button>
            <button
              type="button"
              class="ck-seg-btn"
              :class="{ 'is-active': theme === 'linear' }"
              @click="setTheme('linear')"
            >
              ☀ 高定冷白
            </button>
          </div>

          <button
            type="button"
            class="ck-top-btn is-accent"
            @click="openBaselineDrawer"
          >
            ⚙ M600 基线库 <strong class="ck-mono">{{ trackedBaselineCount }}/{{ enabledBaselineCount }}</strong>
          </button>

          <button
            type="button"
            class="ck-top-btn"
            :disabled="!!busy || !ortho.nodes?.length"
            :title="ortho.missing_returns_count > 0 ? '为历史冠军补算日收益曲线以激活夏普、相关度与遥测图' : '刷新冠军日收益与正交矩阵'"
            @click="runBackfillReturns"
          >
            {{ busy === 'backfill' ? '补算中…' : (ortho.missing_returns_count > 0 ? `↻ 补算 ${ortho.missing_returns_count} 曲线` : '↻ 刷新曲线') }}
          </button>
        </div>
      </header>

      <!-- ══════════════════════════════════════════════════════════════ -->
      <!-- MAIN 3-COLUMN SINGLE-SCREEN COCKPIT                            -->
      <!-- ══════════════════════════════════════════════════════════════ -->
      <div v-if="pipeline.items?.length" class="ck-grid">
        <!-- ── LEFT RAIL: Compact Strategy Radar ── -->
        <aside class="ck-left" aria-label="候选策略雷达">
          <div class="ck-rail-head">
            <span class="ck-rail-lbl">候选策略雷达 ({{ pipeline.items.length }})</span>
            <span class="ck-mono ck-tiny-dim">点选联动</span>
          </div>
          <div class="ck-radar-list">
            <button
              v-for="item in pipeline.items"
              :key="item.candidate_id"
              type="button"
              class="ck-radar-card"
              :class="{ 'is-active': selectedItem?.candidate_id === item.candidate_id }"
              @click="selectCandidate(item)"
            >
              <div class="ck-rc-main">
                <div class="ck-rc-top">
                  <span class="ck-led" :class="gradToneClass(item.graduation?.status)"></span>
                  <span class="ck-rc-name">{{ item.name }}</span>
                </div>
                <div class="ck-rc-sub">
                  <span>{{ styleScopeZh(item.style_scope) }}</span>
                  <span>· {{ stageShortZh(item.lifecycle_stage) }}</span>
                  <span v-if="item.stage1_raw?.max_corr !== null && item.stage1_raw?.max_corr !== undefined">
                    · r={{ Number(item.stage1_raw.max_corr).toFixed(2) }}
                  </span>
                </div>
              </div>
              <div class="ck-rc-num">
                <strong class="ck-rc-sh">{{ fmtNum(item.stage1_raw?.sharpe) }}</strong>
                <span class="ck-rc-delta" :class="deltaTone(itemDeltaSharpe(item))">
                  {{ fmtDelta(itemDeltaSharpe(item)) }}
                </span>
              </div>
            </button>
          </div>
        </aside>

        <!-- ── CENTER STAGE: Primary Telemetry / Pareto / Decay / Matrix ── -->
        <main class="ck-center" aria-label="主遥测视窗">
          <div class="ck-stage-bar">
            <div class="ck-seg-group" role="tablist" aria-label="中心视窗模式">
              <button
                type="button"
                role="tab"
                class="ck-seg-btn"
                :class="{ 'is-active': centerView === 'telemetry' }"
                :aria-selected="centerView === 'telemetry'"
                @click="centerView = 'telemetry'"
              >
                📡 F1 分段遥测
              </button>
              <button
                type="button"
                role="tab"
                class="ck-seg-btn"
                :class="{ 'is-active': centerView === 'pareto' }"
                :aria-selected="centerView === 'pareto'"
                @click="centerView = 'pareto'"
              >
                🎯 W&amp;B 帕累托靶场
              </button>
              <button
                type="button"
                role="tab"
                class="ck-seg-btn"
                :class="{ 'is-active': centerView === 'decay' }"
                :aria-selected="centerView === 'decay'"
                @click="centerView = 'decay'"
              >
                🧪 ICU 衰减走廊
              </button>
              <button
                type="button"
                role="tab"
                class="ck-seg-btn"
                :class="{ 'is-active': centerView === 'ortho' }"
                :aria-selected="centerView === 'ortho'"
                @click="centerView = 'ortho'"
              >
                🧬 正交矩阵
              </button>
            </div>

            <div v-if="activeBaselineForStage" class="ck-bl-chip" @click="openBaselineDrawer" title="点击打开 M600 基线库">
              <code>{{ activeBaselineForStage.strategy_uid }}</code>
              <span>红线 Sh&gt;{{ fmtNum(activeBaselineForStage.sharpe) }}</span>
            </div>
          </div>

          <!-- VIEW 1: F1 Dual-Deck Segmented Telemetry -->
          <div v-if="centerView === 'telemetry'" class="ck-stage-body">
            <!-- Inline Baseline Switcher (Same-Style + Cross-Style) -->
            <div v-if="compareData?.comparisons?.length" class="ck-cmp-tabs">
              <button
                v-for="cmp in compareData.comparisons"
                :key="cmp.baseline_id"
                type="button"
                class="ck-cmp-pill"
                :class="{ 'is-active': activeCompare?.baseline_id === cmp.baseline_id }"
                @click="selectedCompareBaselineId = cmp.baseline_id"
              >
                <code>{{ cmp.strategy_uid }}</code>
                <em class="ck-tag-mini" :class="cmp.is_matched_style ? 'is-same' : 'is-cross'">
                  {{ cmp.is_matched_style ? '同赛道' : '跨流派' }}
                </em>
                <em v-if="cmp.passed_channels?.length" class="ck-tag-pass">通道{{ cmp.passed_channels.join('/') }}✓</em>
              </button>
            </div>

            <div v-if="compareLoading" class="ck-loading-box">正在加载严格日期对齐遥测轨…</div>
            <BaselineTrackChart
              v-else
              mode="telemetry"
              :series="activeCompare?.chart?.series || []"
              :chart-mode="activeCompare?.chart?.chart_mode || ''"
            />

            <div class="ck-stage-foot">
              <span v-if="activeCompare?.comparison_mode === 'aligned_track'">
                重叠对齐 <strong>{{ activeCompare.overlap_days }} 交易日</strong>（{{ activeCompare.overlap_window }}）
                · 相关度 <strong>ρ={{ Number(activeCompare.corr_with_baseline || 0).toFixed(2) }}</strong>
                · 滚动胜率 <strong>{{ ((activeCompare.rolling_beat_rate || 0) * 100).toFixed(1) }}%</strong>
              </span>
              <span v-else>
                当前基线尚未导入分段日收益轨（走标量兜底）；
                <button type="button" class="ck-inline-link" @click="openImporterForMatchedBaseline">
                  立即给基线导入日收益解锁三通道对比 →
                </button>
              </span>
              <span class="ck-mono ck-tiny-dim">滑动十字准星实时读数</span>
            </div>
          </div>

          <!-- VIEW 2: W&B Pareto Target Starfield -->
          <div v-else-if="centerView === 'pareto'" class="ck-stage-body">
            <FactoryParetoChart
              :items="pipeline.items"
              :selected-id="selectedItem?.candidate_id || ''"
              :baseline="matchedPrimaryBaseline"
              @select="selectCandidateById"
            />
            <div class="ck-stage-foot">
              <span>点击星图中任意节点即可实时切换左侧雷达与右侧 Go/No-Go 发射联锁</span>
              <span class="ck-mono ck-tiny-dim">左上绿色区域 = 胜率更高且回撤更小</span>
            </div>
          </div>

          <!-- VIEW 3: ICU 3-Stage Decay Corridor -->
          <div v-else-if="centerView === 'decay'" class="ck-stage-body">
            <FactoryDecayChart
              :items="pipeline.items"
              :selected-id="selectedItem?.candidate_id || ''"
              @select="selectCandidateById"
            />
            <div v-if="selectedItem" class="ck-decay-strip">
              <div class="ck-ds-cell">
                <span class="ck-ds-k">阶段 1 · 素颜</span>
                <strong>Sh {{ fmtNum(selectedItem.stage1_raw?.sharpe) }} · {{ fmtNum(selectedItem.stage1_raw?.cagr_pct, '%') }}</strong>
              </div>
              <div class="ck-ds-cell">
                <span class="ck-ds-k">阶段 2 · 9950 精调</span>
                <strong>{{ selectedItem.stage2_optimized ? `Sh ${fmtNum(selectedItem.stage2_optimized.sharpe)} · DoF ${selectedItem.stage2_optimized.param_dof ?? '—'}` : '待录入' }}</strong>
              </div>
              <div class="ck-ds-cell">
                <span class="ck-ds-k">阶段 3 · 封存盲测</span>
                <strong>{{ selectedItem.stage3_blind ? `Sh ${fmtNum(selectedItem.stage3_blind.sharpe)} (${selectedItem.blind_attempt_count}/1)` : '🔒 未拆封 (0/1)' }}</strong>
              </div>
              <div class="ck-ds-actions">
                <button type="button" class="ck-btn-sm" @click="openStageEditor(selectedItem, 'optimized')">
                  {{ selectedItem.stage2_optimized ? '改精调' : '+录精调' }}
                </button>
                <button type="button" class="ck-btn-sm" @click="openStageEditor(selectedItem, 'blind')">
                  {{ selectedItem.stage3_blind ? '盲测记录' : '+录盲测' }}
                </button>
                <button
                  v-if="selectedItem.lifecycle_stage === 'PAPER_LIVE_READY'"
                  type="button"
                  class="ck-btn-sm is-go"
                  :disabled="busy === `promote-${selectedItem.candidate_id}`"
                  @click="togglePromote(selectedItem, true)"
                >
                  晋升实盘池
                </button>
                <button
                  v-else-if="selectedItem.lifecycle_stage === 'PAPER_LIVE_PROMOTED'"
                  type="button"
                  class="ck-btn-sm"
                  :disabled="busy === `promote-${selectedItem.candidate_id}`"
                  @click="togglePromote(selectedItem, false)"
                >
                  移出实盘池
                </button>
              </div>
            </div>
          </div>

          <!-- VIEW 4: Compact Orthogonality Matrix -->
          <div v-else class="ck-stage-body">
            <div class="ck-ortho-head">
              <span>冠军池日收益 Pearson 相关矩阵（红线 r ≤ {{ Number(ortho.threshold || 0.6).toFixed(2) }}）</span>
              <div v-if="ortho.families?.length" class="ck-fam-row">
                <span v-for="fam in ortho.families" :key="fam.family_id" class="ck-fam-chip">
                  {{ fam.family_id }} · {{ shortName(fam.lead_name, 12) }} ({{ fam.size }})
                </span>
              </div>
            </div>
            <div v-if="ortho.nodes?.length && ortho.indexed_count >= 2" class="ck-matrix-wrap">
              <table class="ck-matrix">
                <thead>
                  <tr>
                    <th class="is-left">冠军策略</th>
                    <th v-for="(n, idx) in ortho.nodes" :key="`h-${n.candidate_id}`" :title="n.name">#{{ idx + 1 }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(rn, i) in ortho.nodes" :key="rn.candidate_id">
                    <td class="is-left">
                      <button type="button" class="ck-inline-link" @click="selectCandidateById(rn.candidate_id)">
                        #{{ i + 1 }} {{ shortName(rn.name, 20) }}
                      </button>
                    </td>
                    <td
                      v-for="(cn, j) in ortho.nodes"
                      :key="`${rn.candidate_id}-${cn.candidate_id}`"
                      class="ck-mcell"
                      :class="corrCellClass(ortho.matrix?.[i]?.[j], i === j)"
                      :title="`${rn.name} × ${cn.name}: ${fmtCorr(ortho.matrix?.[i]?.[j])}`"
                    >
                      {{ fmtCorrCell(ortho.matrix?.[i]?.[j], i === j) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div v-else class="ck-empty-inner">
              已有 {{ ortho.nodes?.length || 0 }} 个冠军（已索引 {{ ortho.indexed_count || 0 }} 个）；点击右上「↻ 补算曲线」后即可生成相关矩阵。
            </div>
          </div>
        </main>

        <!-- ── RIGHT RAIL: Go/No-Go Launch Interlock Bay ── -->
        <aside v-if="selectedItem" class="ck-right" aria-label="Go/No-Go 发射联锁舱">
          <!-- 1-Second Hero Verdict Plate -->
          <div class="ck-verdict" :class="gradToneClass(selectedItem.graduation?.status)">
            <div class="ck-v-eyebrow">{{ verdictCode(selectedItem.graduation?.status) }}</div>
            <strong class="ck-v-title">{{ selectedItem.name }}</strong>
            <div class="ck-v-sub">
              {{ selectedItem.graduation?.verdict_label }}
              · {{ stageLabelZh(selectedItem.lifecycle_stage) }}
            </div>
          </div>

          <!-- 3 Giant Tabular Hero Metrics -->
          <div class="ck-hero-kpis">
            <div class="ck-hk">
              <span class="ck-hk-l">SHARPE</span>
              <strong class="ck-hk-v">{{ fmtNum(selectedItem.stage1_raw?.sharpe) }}</strong>
              <span class="ck-hk-s" :class="deltaTone(itemDeltaSharpe(selectedItem))">
                {{ fmtDelta(itemDeltaSharpe(selectedItem)) }} vs基线
              </span>
            </div>
            <div class="ck-hk">
              <span class="ck-hk-l">MAX DD</span>
              <strong class="ck-hk-v">{{ fmtDd(selectedItem.stage1_raw?.max_drawdown) }}</strong>
              <span class="ck-hk-s">Cal {{ fmtNum(selectedItem.stage1_raw?.calmar) }}</span>
            </div>
            <div class="ck-hk">
              <span class="ck-hk-l">CAGR</span>
              <strong class="ck-hk-v">{{ fmtNum(selectedItem.stage1_raw?.cagr_pct, '%') }}</strong>
              <span class="ck-hk-s">{{ selectedItem.stage1_raw?.closed_trades || 0 }} 笔平仓</span>
            </div>
          </div>

          <!-- G7 3-Channel Progress Gauges -->
          <div class="ck-box">
            <div class="ck-box-head">
              <span>G7 三通道裁决</span>
              <span class="ck-mono ck-tiny-dim">
                {{ activeCompare?.comparison_mode === 'aligned_track' ? `重叠 ${activeCompare.overlap_days}日` : '标量兜底' }}
              </span>
            </div>

            <template v-if="activeCompare?.channels">
              <div
                v-for="chKey in ['A', 'B', 'C']"
                :key="chKey"
                class="ck-ch-row"
              >
                <div class="ck-ch-top">
                  <span :class="{ 'is-pass-txt': activeCompare.channels[chKey].passed }">
                    {{ channelShortLabel(chKey) }}
                  </span>
                  <strong class="ck-mono" :class="activeCompare.channels[chKey].passed ? 'is-go-txt' : 'ck-tiny-dim'">
                    {{ activeCompare.channels[chKey].passed ? '✓ ' : '' }}{{ channelMetricReadout(chKey, activeCompare.channels[chKey]) }}
                  </strong>
                </div>
                <div class="ck-bar-track">
                  <div
                    class="ck-bar-fill"
                    :class="activeCompare.channels[chKey].passed ? 'is-go' : 'is-dim'"
                    :style="{ width: `${channelBarPct(chKey, activeCompare.channels[chKey])}%` }"
                  ></div>
                </div>
              </div>
              <div v-if="activeCompare.challenger_trial" class="ck-fault is-warn">
                ⚡ 素颜试训区 (85%–100%)：允许进 9950 打磨，盲测须 100% 超越。
              </div>
            </template>

            <div v-else class="ck-scalar-box">
              <p class="ck-scalar-txt">{{ selectedItem.graduation?.baseline_checks?.[0]?.detail || '尚未启用匹配基线' }}</p>
              <button type="button" class="ck-btn-sm is-accent" @click="openImporterForMatchedBaseline">
                📈 导基线日收益 · 解锁三通道
              </button>
            </div>
          </div>

          <!-- 6+1 Quiet-Until-Anomaly Interlock Checklist -->
          <div class="ck-box">
            <div class="ck-box-head">
              <span>6+1 航电联锁</span>
              <strong class="ck-mono" :class="gradToneClass(selectedItem.graduation?.status)">
                {{ selectedItem.graduation?.passed_count || 0 }}/{{ selectedItem.graduation?.total_gates || 7 }} PASS
              </strong>
            </div>
            <div class="ck-gate-grid">
              <div
                v-for="g in selectedItem.graduation?.gates || []"
                :key="`${selectedItem.candidate_id}-${g.id}`"
                class="ck-gate-chip"
                :class="`is-${g.status}`"
                :title="`${g.id} ${g.label}: ${g.detail}`"
              >
                {{ g.id }}
              </div>
            </div>
            <div class="ck-fault-list">
              <div
                v-for="g in nonPassGates(selectedItem)"
                :key="`f-${g.id}`"
                class="ck-fault"
                :class="g.status === 'fail' ? 'is-err' : 'is-warn'"
              >
                <strong class="ck-mono">{{ g.id }}</strong> · {{ g.detail }}
              </div>
              <div v-if="!nonPassGates(selectedItem).length" class="ck-fault is-go">
                ✓ 7 项航空联锁全部绿灯，可正式移交 9950 寻优。
              </div>
            </div>
          </div>

          <!-- Bottom Fixed Launch Controls -->
          <div class="ck-launch-deck">
            <button
              type="button"
              class="ck-launch-btn"
              :class="gradToneClass(selectedItem.graduation?.status)"
              :disabled="busy === `handoff-${selectedItem.candidate_id}`"
              @click="openHandoff(selectedItem)"
            >
              {{ launchButtonLabel(selectedItem.graduation) }}
            </button>
            <div class="ck-sub-actions">
              <button type="button" class="ck-btn-sm" @click="openStageEditor(selectedItem, 'optimized')">
                {{ selectedItem.stage2_optimized ? '改精调' : '+精调' }}
              </button>
              <button type="button" class="ck-btn-sm" @click="openStageEditor(selectedItem, 'blind')">
                {{ selectedItem.stage3_blind ? '盲测' : '+盲测' }}
              </button>
              <button type="button" class="ck-btn-sm" @click="emit('jump-candidate', selectedItem.candidate_id)">
                实验室详情 ↗
              </button>
            </div>
          </div>
        </aside>
      </div>

      <section v-else class="ck-empty-panel">
        <h3 class="ck-h3">当前课题尚无进入策略工厂的 GO 冠军</h3>
        <p class="ck-sub">
          请在「自动推演实验室」运行多轮发散-证伪产出 GO 冠军，或点击右上「⚙ M600 基线库」先行配置在役基线红线。
        </p>
      </section>

      <!-- ══════════════════════════════════════════════════════════════ -->
      <!-- SLIDE-OVER DRAWER 1: M600 Baselines & Segmented Track Manager  -->
      <!-- (0 pixels wasted on main screen when closed!)                  -->
      <!-- ══════════════════════════════════════════════════════════════ -->
      <div v-if="baselineDrawerOpen" class="ck-overlay" @click.self="baselineDrawerOpen = false">
        <section class="ck-drawer" aria-label="M600 在役基线库抽屉">
          <div class="ck-drawer-head">
            <div>
              <div class="ck-mono ck-tiny-dim">M600 READ-ONLY // BASELINE REGISTRY</div>
              <h3 class="ck-h3">上线在役基线库（永久编号 + 分段日收益轨）</h3>
            </div>
            <div class="ck-row-gap">
              <button type="button" class="ck-btn-sm is-accent" :disabled="busy === 'm600'" @click="openM600Discovery">
                {{ busy === 'm600' ? '扫描中…' : '↻ M600 只读发现' }}
              </button>
              <button type="button" class="ck-btn-sm" @click="openBaselineEditor(null)">+ 新增</button>
              <button type="button" class="ck-btn-sm" @click="baselineDrawerOpen = false">关闭 ×</button>
            </div>
          </div>

          <div class="ck-drawer-body">
            <!-- M600 Read-Only Discovery Results -->
            <div v-if="m600Discovery" class="ck-subpanel">
              <div class="ck-subpanel-head">
                <strong>M600 只读发现（不改动 D:\quant_stock 任何文件）</strong>
                <button type="button" class="ck-btn-sm" @click="m600Discovery = null">收起 ×</button>
              </div>
              <p class="ck-sub">
                {{ m600Discovery.available ? `观测 ${m600Discovery.observed_at || '—'} · 前向模拟记录 ${m600Discovery.shadow_record_dates?.length || 0} 日` : m600Discovery.message }}
              </p>
              <div v-if="m600Discovery.discovered?.length" class="ck-disc-list">
                <div v-for="d in m600Discovery.discovered" :key="d.strategy_uid" class="ck-disc-row">
                  <div>
                    <div class="ck-row-gap">
                      <code class="ck-uid">{{ d.strategy_uid }}</code>
                      <span class="ck-pill-sm">{{ styleScopeZh(d.style_scope) }}</span>
                      <span v-if="d.already_registered" class="ck-pill-sm is-go">已纳管</span>
                    </div>
                    <div class="ck-disc-name">{{ d.name }}</div>
                    <div class="ck-mono ck-tiny-dim">
                      最新 {{ d.latest_run_id }} · {{ d.release_count }} 版 · as_of {{ d.as_of || '—' }}
                      <template v-if="d.publish_count"> · {{ d.publish_count }} 股</template>
                    </div>
                  </div>
                  <button
                    type="button"
                    class="ck-btn-sm is-accent"
                    :disabled="busy === `sync-${d.strategy_uid}`"
                    @click="syncM600Discovered(d)"
                  >
                    {{ busy === `sync-${d.strategy_uid}` ? '同步中…' : (d.already_registered ? '↻ 同步版本链' : '+ 纳管') }}
                  </button>
                </div>
              </div>
            </div>

            <!-- Inline Baseline Metadata Editor -->
            <form v-if="baselineEditor" class="ck-subpanel" @submit.prevent="submitBaseline">
              <div class="ck-subpanel-head">
                <strong>{{ baselineEditor.baseline_id ? '编辑上线在役基线' : '新增上线在役基线' }}</strong>
                <button type="button" class="ck-btn-sm" @click="baselineEditor = null">取消 ×</button>
              </div>
              <div class="ck-form-2">
                <label class="ck-field">
                  <span>永久策略编号 strategy_uid *</span>
                  <input v-model="baselineEditor.strategy_uid" class="ck-input ck-mono" placeholder="STRAT-OSC-NEXTOPEN-01" />
                </label>
                <label class="ck-field">
                  <span>适用策略方向</span>
                  <select v-model="baselineEditor.style_scope" class="ck-input">
                    <option value="osc">震荡 / 均值回归</option>
                    <option value="left_trend">左侧反转趋势</option>
                    <option value="right_trend">右侧动量趋势</option>
                    <option value="all">全局通用</option>
                  </select>
                </label>
                <label class="ck-field ck-span2">
                  <span>基线名称 *</span>
                  <input v-model="baselineEditor.name" class="ck-input" required placeholder="如：线上基线 · 原生震荡策略" />
                </label>
                <label class="ck-field">
                  <span>夏普红线 Sharpe</span>
                  <input v-model.number="baselineEditor.sharpe" type="number" step="0.01" class="ck-input" />
                </label>
                <label class="ck-field">
                  <span>年化红线 CAGR (%)</span>
                  <input v-model.number="baselineEditor.cagr_pct" type="number" step="0.1" class="ck-input" />
                </label>
                <label class="ck-field">
                  <span>最大回撤 (如 0.15)</span>
                  <input v-model.number="baselineEditor.max_drawdown" type="number" step="0.01" class="ck-input" />
                </label>
                <label class="ck-field">
                  <span>标量兜底规则</span>
                  <select v-model="baselineEditor.beat_rule" class="ck-input">
                    <option value="sharpe">夏普优先</option>
                    <option value="return">年化优先</option>
                    <option value="calmar">卡玛优先</option>
                    <option value="strict_all">全面超越</option>
                  </select>
                </label>
                <label class="ck-field">
                  <span>当前在役 Run ID</span>
                  <input v-model="baselineEditor.live_run_id" class="ck-input ck-mono" placeholder="u261202_4bdf4105" />
                </label>
                <label class="ck-field">
                  <span>成本口径 / 闲置国债</span>
                  <div class="ck-row-gap">
                    <select v-model="baselineEditor.cost_basis" class="ck-input">
                      <option value="1.5x">1.5x 压力</option>
                      <option value="1.0x">1.0x 常规</option>
                      <option value="live_actual">实盘真实</option>
                    </select>
                    <label class="ck-chk"><input v-model="baselineEditor.includes_idle_etf" type="checkbox" />511260</label>
                  </div>
                </label>
                <label class="ck-field ck-span2">
                  <span>口径备注</span>
                  <input v-model="baselineEditor.notes" class="ck-input" />
                </label>
              </div>
              <div class="ck-form-foot">
                <button type="submit" class="ck-btn-sm is-go" :disabled="busy === 'baseline'">
                  {{ busy === 'baseline' ? '保存中…' : '保存并重算毕业联锁' }}
                </button>
              </div>
            </form>

            <!-- Inline Segmented Daily Track Importer -->
            <form v-if="trackImporter" class="ck-subpanel is-accent-border" @submit.prevent="submitTrackImport">
              <div class="ck-subpanel-head">
                <strong>导入分段日收益轨 — <code>{{ trackImporter.strategy_uid }}</code></strong>
                <button type="button" class="ck-btn-sm" @click="trackImporter = null">取消 ×</button>
              </div>

              <div class="ck-seg-group">
                <button type="button" class="ck-seg-btn" :class="{ 'is-active': trackImporter.inputMode === 'csv' }" @click="trackImporter.inputMode = 'csv'">
                  粘贴 CSV / JSON
                </button>
                <button type="button" class="ck-seg-btn" :class="{ 'is-active': trackImporter.inputMode === 'candidate' }" @click="trackImporter.inputMode = 'candidate'">
                  从本课题 WFO 冠军一键导入
                </button>
              </div>

              <div class="ck-form-2">
                <label class="ck-field">
                  <span>分段来源 segment *</span>
                  <select v-model="trackImporter.default_segment" class="ck-input">
                    <option value="STRICT_WFO_OOS">STRICT_WFO_OOS (模拟实盘WFO)</option>
                    <option value="PAPER_SHADOW">PAPER_SHADOW (冻结前向模拟)</option>
                    <option value="LIVE_REAL">LIVE_REAL (实盘真实净值)</option>
                    <option value="IN_SAMPLE_REPLAY">IN_SAMPLE_REPLAY (重放·自动禁裁决)</option>
                  </select>
                </label>
                <label class="ck-field">
                  <span>合并方式</span>
                  <select v-model="trackImporter.merge_mode" class="ck-input">
                    <option value="append">追加拼接（保留WFO叠加新实盘日）</option>
                    <option value="replace">全量替换整条轨道</option>
                  </select>
                </label>
              </div>

              <div v-if="trackImporter.default_segment === 'IN_SAMPLE_REPLAY'" class="ck-fault is-warn">
                ⚠ 仅含样本内重放的轨道会被反过拟合协议自动锁定，禁止开启 G7 拦截裁决。
              </div>

              <div v-if="trackImporter.inputMode === 'csv'" class="ck-field">
                <div class="ck-row-between">
                  <span>CSV（<code>date,daily_return,segment,release_id</code> 或 <code>date,nav/总资产</code>，支持 BOM &amp; 1 日增量追加）</span>
                  <div class="ck-row-gap">
                    <label class="ck-btn-sm is-accent" style="cursor: pointer;">
                      📁 选择本地 CSV
                      <input
                        type="file"
                        accept=".csv,.tsv,.txt,.json"
                        style="display: none;"
                        @change="handleTrackCsvFile"
                      />
                    </label>
                    <button type="button" class="ck-btn-sm" @click="downloadTrackTemplate">⬇ 模板 CSV</button>
                  </div>
                </div>
                <div v-if="trackImporter.loadedFileName" class="ck-mono ck-tiny-dim">
                  已载入文件：{{ trackImporter.loadedFileName }}（约 {{ trackImporter.rawText.trim().split(/\r?\n/).length }} 行）
                </div>
                <textarea
                  v-model="trackImporter.rawText"
                  rows="5"
                  class="ck-textarea ck-mono"
                  placeholder="date,daily_return,segment,release_id&#10;2026-12-01,0.0042,LIVE_REAL,u261202_4bdf4105&#10;2026-12-02,-0.0018,LIVE_REAL,u261202_4bdf4105"
                ></textarea>
              </div>
              <label v-else class="ck-field">
                <span>选择已回填日收益的严格 WFO 候选作为历史基准段</span>
                <select v-model="trackImporter.source_candidate_id" class="ck-input">
                  <option value="">— 请选择候选策略 —</option>
                  <option v-for="it in pipeline.items" :key="`imp-${it.candidate_id}`" :value="it.candidate_id">
                    {{ it.name }}（Sh {{ fmtNum(it.stage1_raw?.sharpe) }} · CAGR {{ fmtNum(it.stage1_raw?.cagr_pct, '%') }}）
                  </option>
                </select>
              </label>

              <div class="ck-form-foot">
                <button type="submit" class="ck-btn-sm is-go" :disabled="busy === 'track-import'">
                  {{ busy === 'track-import' ? '校验准入并重算…' : '导入并开启三通道对齐裁决' }}
                </button>
              </div>
            </form>

            <!-- Registered Baselines List -->
            <div class="ck-bl-list">
              <article
                v-for="bl in baselines"
                :key="bl.baseline_id"
                class="ck-bl-card"
                :class="{
                  'is-disabled': !bl.enabled,
                  'is-locked': bl.verdict_eligible === false,
                  'is-tracked': bl.track_summary?.has_track && bl.verdict_eligible !== false,
                }"
              >
                <div class="ck-bl-top">
                  <div class="ck-row-gap">
                    <code class="ck-uid">{{ bl.strategy_uid || bl.baseline_id }}</code>
                    <span class="ck-pill-sm">{{ styleScopeZh(bl.style_scope) }}</span>
                    <span class="ck-pill-sm" :class="tierTone(bl.track_summary?.confidence_tier)">
                      {{ bl.track_summary?.confidence_label || '静态标尺' }}
                    </span>
                  </div>
                  <div class="ck-row-gap">
                    <button type="button" class="ck-btn-sm is-accent" @click="openTrackImporter(bl)">📈 导日收益</button>
                    <button
                      type="button"
                      class="ck-btn-sm"
                      :disabled="bl.verdict_eligible === false"
                      @click="toggleBaselineEnabled(bl)"
                    >
                      {{ bl.enabled ? '停用' : '启用' }}
                    </button>
                    <button type="button" class="ck-btn-sm" @click="openBaselineEditor(bl)">编辑</button>
                    <button type="button" class="ck-btn-sm" @click="removeBaseline(bl)">删</button>
                  </div>
                </div>
                <div class="ck-bl-name">{{ bl.name }}</div>
                <div class="ck-bl-kpis">
                  <span>SH <strong>{{ fmtNum(bl.sharpe) }}</strong></span>
                  <span>CAGR <strong>{{ fmtNum(bl.cagr_pct, '%') }}</strong></span>
                  <span>DD <strong>{{ fmtDd(bl.max_drawdown) }}</strong></span>
                  <span>CAL <strong>{{ fmtNum(bl.calmar) }}</strong></span>
                  <span v-if="bl.live_run_id">{{ bl.live_run_id }}</span>
                </div>
                <BaselineTrackChart
                  v-if="bl.track_summary?.sparkline?.length >= 2"
                  mode="sparkline"
                  :series="bl.track_summary.sparkline"
                />
                <p v-if="bl.notes" class="ck-bl-note">{{ bl.notes }}</p>
              </article>
            </div>
          </div>
        </section>
      </div>

      <!-- ══════════════════════════════════════════════════════════════ -->
      <!-- SLIDE-OVER DRAWER 2: Stage 2 / Stage 3 Record Input            -->
      <!-- ══════════════════════════════════════════════════════════════ -->
      <div v-if="stageEditor" class="ck-overlay" @click.self="stageEditor = null">
        <form class="ck-drawer" @submit.prevent="submitStageRecord">
          <div class="ck-drawer-head">
            <div>
              <div class="ck-mono ck-tiny-dim">{{ stageEditor.stage === 'optimized' ? 'STAGE 2 // OPTIMIZED' : 'STAGE 3 // SEALED BLIND TEST' }}</div>
              <h3 class="ck-h3">{{ stageEditor.name }}</h3>
            </div>
            <button type="button" class="ck-btn-sm" @click="stageEditor = null">关闭 ×</button>
          </div>
          <div class="ck-drawer-body">
            <div v-if="stageEditor.stage === 'blind'" class="ck-fault is-warn">
              ⚠ 单次防窥探锁：每个策略胚子仅允许记录 1 次正式封存池盲测；禁止将盲测结果反哺 Phoenix 调参。
              <template v-if="stageEditor.blind_attempt_count >= 1">
                该候选已消耗过正式机会，再次提交须填写覆写原因并将永久标记污染。
              </template>
            </div>
            <div class="ck-row-gap">
              <input
                v-model="stageEditor.jsonPaste"
                class="ck-input"
                placeholder='可选：粘贴摘要 JSON（如 {"cagr_pct": 11.2, "sharpe": 1.15, "max_drawdown": 0.11}）'
              />
              <button type="button" class="ck-btn-sm" :disabled="!stageEditor.jsonPaste.trim()" @click="applyJsonPaste">解析</button>
            </div>
            <div class="ck-form-2">
              <label class="ck-field"><span>年化 CAGR (%) *</span><input v-model.number="stageEditor.cagr_pct" type="number" step="0.01" class="ck-input" required /></label>
              <label class="ck-field"><span>夏普 Sharpe *</span><input v-model.number="stageEditor.sharpe" type="number" step="0.01" class="ck-input" required /></label>
              <label class="ck-field"><span>最大回撤 (如 0.11)</span><input v-model.number="stageEditor.max_drawdown" type="number" step="0.001" class="ck-input" /></label>
              <label class="ck-field"><span>卡玛 Calmar</span><input v-model.number="stageEditor.calmar" type="number" step="0.01" class="ck-input" /></label>
              <label class="ck-field"><span>1.5x 成本净利 (¥)</span><input v-model.number="stageEditor.net_pnl_1_5x" type="number" step="1" class="ck-input" /></label>
              <label class="ck-field"><span>平仓交易数</span><input v-model.number="stageEditor.closed_trades" type="number" min="0" class="ck-input" /></label>
              <label v-if="stageEditor.stage === 'optimized'" class="ck-field"><span>寻优引擎</span><input v-model="stageEditor.optimizer_engine" class="ck-input" /></label>
              <label v-if="stageEditor.stage === 'optimized'" class="ck-field"><span>自由度参数 DoF</span><input v-model.number="stageEditor.param_dof" type="number" min="0" max="50" class="ck-input" /></label>
              <label v-else class="ck-field"><span>封存池名称</span><input v-model="stageEditor.sealed_pool_name" class="ck-input" /></label>
              <label class="ck-field"><span>评估窗口</span><input v-model="stageEditor.eval_window" class="ck-input" /></label>
              <label class="ck-field ck-span2"><span>备注 / 报告路径</span><input v-model="stageEditor.notes" class="ck-input" /></label>
            </div>
            <div v-if="stageEditor.stage === 'blind' && stageEditor.blind_attempt_count >= 1" class="ck-subpanel">
              <label class="ck-chk"><input v-model="stageEditor.allow_audit_override" type="checkbox" /> 确认事后审计覆写（将永久标记 contaminated）</label>
              <input v-model="stageEditor.override_reason" class="ck-input" placeholder="必须填写覆写原因" />
            </div>
            <div class="ck-form-foot">
              <button type="submit" class="ck-btn-sm is-go" :disabled="busy === 'stage'">
                {{ busy === 'stage' ? '保存中…' : '保存阶段实测并重算衰减走廊' }}
              </button>
            </div>
          </div>
        </form>
      </div>

      <!-- ══════════════════════════════════════════════════════════════ -->
      <!-- SLIDE-OVER DRAWER 3: v3 Handoff Contract Inspector             -->
      <!-- ══════════════════════════════════════════════════════════════ -->
      <div v-if="handoffPreview" class="ck-overlay" @click.self="handoffPreview = null">
        <section class="ck-drawer" aria-label="v3 下游寻优交接契约">
          <div class="ck-drawer-head">
            <div>
              <div class="ck-mono ck-tiny-dim">{{ handoffPreview.schema }}</div>
              <h3 class="ck-h3">{{ handoffPreview.candidate?.name }}</h3>
            </div>
            <div class="ck-row-gap">
              <button type="button" class="ck-btn-sm is-go" @click="copyHandoff">复制 JSON</button>
              <button type="button" class="ck-btn-sm" @click="handoffPreview = null">关闭 ×</button>
            </div>
          </div>
          <div class="ck-drawer-body">
            <div v-if="handoffPreview.graduation_verdict" class="ck-fault" :class="gradToneClass(handoffPreview.graduation_verdict.status)">
              {{ handoffPreview.graduation_verdict.verdict_label }}
            </div>
            <div v-if="handoffPreview.recommended_optimizer" class="ck-subpanel">
              <strong>推荐寻优算法：{{ handoffPreview.recommended_optimizer.label }}</strong>
              <div class="ck-mono ck-tiny-dim">
                目标 {{ handoffPreview.recommended_optimizer.objective }} · 弹性轴 {{ handoffPreview.parameter_contract?.dof_count }} 个 · 总网格 {{ handoffPreview.parameter_contract?.total_grid_points }} 点
              </div>
              <div v-if="handoffPreview.parameter_contract?.tunable_search_space?.length" class="ck-fam-row">
                <span
                  v-for="ax in handoffPreview.parameter_contract.tunable_search_space"
                  :key="ax.axis"
                  class="ck-fam-chip"
                  :title="ax.rationale"
                >
                  {{ ax.axis }}: {{ ax.values ? `[${ax.values.join(',')}]` : `${ax.low}..${ax.high} (步长${ax.step})` }}
                </span>
              </div>
            </div>
            <pre class="ck-pre">{{ JSON.stringify(handoffPreview, null, 2) }}</pre>
          </div>
        </section>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import studioApi from '../studioApi.js'
import { taskErrorText } from '../taskBoardState.js'
import BaselineTrackChart from './BaselineTrackChart.vue'
import FactoryParetoChart from './FactoryParetoChart.vue'
import FactoryDecayChart from './FactoryDecayChart.vue'

const props = defineProps({
  quest: { type: Object, default: null },
  factory: { type: Object, default: null },
})
const emit = defineEmits(['updated', 'jump-candidate'])

const THEME_KEY = 'phoenix_factory_theme'
const theme = ref('obsidian')
const centerView = ref('telemetry')
const selectedCandidateId = ref('')
const selectedCompareBaselineId = ref('')
const compareData = ref(null)
const compareLoading = ref(false)
const baselineDrawerOpen = ref(false)

const busy = ref('')
const errorMsg = ref('')
const okMsg = ref('')
const stageEditor = ref(null)
const baselineEditor = ref(null)
const trackImporter = ref(null)
const m600Discovery = ref(null)
const handoffPreview = ref(null)

const onGlobalThemeChange = (evt) => {
  const next = evt?.detail?.theme === 'dark' ? 'obsidian' : 'linear'
  theme.value = next
  try { globalThis.localStorage?.setItem(THEME_KEY, next) } catch { /* ignore */ }
}

onMounted(() => {
  try {
    const globalMode = globalThis.document?.documentElement?.getAttribute('data-theme')
    const saved = globalThis.localStorage?.getItem(THEME_KEY)
    if (saved === 'obsidian' || saved === 'linear') theme.value = saved
    else if (globalMode === 'dark' || globalMode === 'light') theme.value = globalMode === 'dark' ? 'obsidian' : 'linear'
  } catch { /* ignore storage restrictions */ }
  globalThis.window?.addEventListener('phoenix-theme-change', onGlobalThemeChange)
})

onUnmounted(() => {
  globalThis.window?.removeEventListener('phoenix-theme-change', onGlobalThemeChange)
})

const setTheme = (mode) => {
  theme.value = mode
  try { globalThis.localStorage?.setItem(THEME_KEY, mode) } catch { /* ignore */ }
}

const trialBudget = computed(() => props.factory?.trial_budget || {})
const ortho = computed(() => props.factory?.orthogonality || {})
const baselines = computed(() => props.factory?.production_baselines || [])
const pipeline = computed(() => props.factory?.pipeline || { items: [], counts: {}, graduation_counts: {} })
const gradCounts = computed(() => pipeline.value.graduation_counts || {})
const blockedTotal = computed(() => (gradCounts.value.BLOCKED_BY_LIVE_BASELINE || 0) + (gradCounts.value.NOT_READY || 0))
const enabledBaselineCount = computed(() => baselines.value.filter((b) => b.enabled).length)
const trackedBaselineCount = computed(() => baselines.value.filter((b) => b.enabled && b.track_summary?.has_track).length)

const selectedItem = computed(() => {
  const list = pipeline.value.items || []
  if (!list.length) return null
  return list.find((x) => x.candidate_id === selectedCandidateId.value) || list[0]
})

const activeCompare = computed(() => {
  const list = compareData.value?.comparisons || []
  if (!list.length) return null
  return list.find((x) => x.baseline_id === selectedCompareBaselineId.value) || list[0]
})

const matchedPrimaryBaseline = computed(() => {
  const style = selectedItem.value?.style_scope || (props.quest?.verifier_id === 'osc_e2a2b1c_lab' ? 'osc' : 'right_trend')
  const norm = (s) => (s === 'left_osc' ? 'osc' : s)
  const enabled = baselines.value.filter((b) => b.enabled)
  return enabled.find((b) => norm(b.style_scope) === norm(style))
    || enabled.find((b) => b.style_scope === 'all')
    || baselines.value[0]
    || null
})

const activeBaselineForStage = computed(() => {
  if (centerView.value === 'telemetry' && activeCompare.value) {
    return baselines.value.find((b) => b.baseline_id === activeCompare.value.baseline_id) || matchedPrimaryBaseline.value
  }
  return matchedPrimaryBaseline.value
})

const topLeadDotClass = computed(() => {
  if ((gradCounts.value.READY_FOR_OPTIMIZER || 0) > 0) return 'is-go'
  if ((gradCounts.value.CONDITIONAL_SANDBOX || 0) > 0) return 'is-warn'
  if (blockedTotal.value > 0) return 'is-err'
  return 'is-go'
})

const budgetTone = computed(() => {
  const st = trialBudget.value.budget_status
  if (st === 'exhausted') return 'err'
  if (st === 'warning') return 'warn'
  return 'go'
})

const friendlyErr = (err) => {
  const txt = taskErrorText(err)
  if (/API endpoint not found/i.test(txt)) {
    return `${txt}（检测到后台为旧版进程，请双击根目录 restart_phoenix.bat 自动重启后刷新页面）`
  }
  return txt
}

const loadCompareFor = async (candidateId) => {
  if (!props.quest?.quest_id || !candidateId) {
    compareData.value = null
    return
  }
  compareLoading.value = true
  try {
    const res = await studioApi.compareFactoryCandidate(props.quest.quest_id, candidateId)
    compareData.value = res
    const keep = res.comparisons?.find((x) => x.baseline_id === selectedCompareBaselineId.value)
    selectedCompareBaselineId.value = keep ? keep.baseline_id : (res.comparisons?.[0]?.baseline_id || '')
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    compareLoading.value = false
  }
}

watch(
  () => [props.quest?.quest_id, pipeline.value.items?.map((x) => x.candidate_id).join(','), baselines.value.map((b) => `${b.baseline_id}:${b.updated_at}`).join(',')],
  () => {
    const list = pipeline.value.items || []
    if (!list.length) {
      selectedCandidateId.value = ''
      compareData.value = null
      return
    }
    if (!list.some((x) => x.candidate_id === selectedCandidateId.value)) {
      selectedCandidateId.value = list[0].candidate_id
    }
    loadCompareFor(selectedCandidateId.value)
  },
  { immediate: true },
)

const selectCandidate = (item) => {
  if (!item) return
  selectedCandidateId.value = item.candidate_id
  loadCompareFor(item.candidate_id)
}

const selectCandidateById = (cid) => {
  const it = (pipeline.value.items || []).find((x) => x.candidate_id === cid)
  if (it) selectCandidate(it)
}

const styleScopeZh = (s) => ({
  osc: '震荡/均值回归',
  left_osc: '震荡/均值回归',
  left_trend: '左侧趋势',
  right_trend: '右侧趋势',
  all: '全局通用',
})[s] || s

const gradToneClass = (st) => ({
  READY_FOR_OPTIMIZER: 'is-go',
  CONDITIONAL_SANDBOX: 'is-warn',
  BLOCKED_BY_LIVE_BASELINE: 'is-err',
  NOT_READY: 'is-err',
})[st] || 'is-err'

const verdictCode = (st) => ({
  READY_FOR_OPTIMIZER: 'GO // 7/7 准出放行',
  CONDITIONAL_SANDBOX: 'HOLD // 条件 · 沙盒准出',
  BLOCKED_BY_LIVE_BASELINE: 'NO-GO // G7 在役基线拦截',
  NOT_READY: 'ABORT // 毕业硬门控拦截',
})[st] || 'CHECK // 待核验'

const launchButtonLabel = (grad) => {
  if (!grad) return '导出 v3 寻优契约'
  if (grad.status === 'READY_FOR_OPTIMIZER') return '🚀 导出正式 v3 寻优契约 → 9950'
  if (grad.status === 'CONDITIONAL_SANDBOX') return '⚡ 导出沙盒 / 试训 v3 契约'
  const ids = (grad.failed_ids || []).join('/')
  return `🔒 联锁告警 (${ids || 'G7'}) · 仅预览契约`
}

const stageLabelZh = (s) => ({
  PROTOTYPE: '素颜胚子',
  OPTIMIZED: '已精调待盲测',
  PAPER_LIVE_READY: '低衰减 · 准实盘',
  PAPER_LIVE_PROMOTED: '★ 模拟/实盘池',
  DECAY_REJECTED: '高衰减淘汰',
})[s] || s

const stageShortZh = (s) => ({
  PROTOTYPE: '素颜',
  OPTIMIZED: '已精调',
  PAPER_LIVE_READY: '准实盘',
  PAPER_LIVE_PROMOTED: '★实盘池',
  DECAY_REJECTED: '淘汰',
})[s] || s

const tierTone = (tier) => ({
  LIVE_MATURE: 'is-go',
  LIVE_MIXED: 'is-go',
  LIVE_EARLY_WFO_PRIMARY: 'is-warn',
  WFO_OOS_ONLY: 'is-accent',
  REPLAY_LOCKED: 'is-err',
})[tier] || ''

const itemDeltaSharpe = (item) => {
  const chk = item?.graduation?.baseline_checks?.[0]
  if (typeof chk?.delta_sharpe === 'number') return chk.delta_sharpe
  const sh = item?.stage1_raw?.sharpe
  const bsh = matchedPrimaryBaseline.value?.sharpe
  if (typeof sh === 'number' && typeof bsh === 'number') return +(sh - bsh).toFixed(2)
  return null
}

const deltaTone = (v) => {
  if (typeof v !== 'number') return ''
  if (v > 0) return 'is-go-txt'
  if (v < 0) return 'is-err-txt'
  return ''
}

const fmtDelta = (v) => (typeof v === 'number' ? `${v >= 0 ? '+' : ''}${v.toFixed(2)}` : '—')
const fmtNum = (v, suffix = '') => (typeof v === 'number' && Number.isFinite(v) ? `${v.toFixed(2)}${suffix}` : '—')
const fmtDd = (v) => (typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : '—')
const fmtCorr = (v) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(2) : '—')
const fmtCorrCell = (v, isDiag) => (isDiag ? (typeof v === 'number' ? '1.00' : '—') : (typeof v === 'number' ? v.toFixed(2) : '·'))
const corrCellClass = (v, isDiag) => {
  if (isDiag) return 'is-diag'
  if (typeof v !== 'number') return 'is-na'
  const th = Number(ortho.value.threshold || 0.6)
  if (v > th) return 'is-high'
  if (v > 0.4) return 'is-mid'
  return 'is-low'
}

const nonPassGates = (item) => (item?.graduation?.gates || []).filter((g) => g.status !== 'pass')
const shortName = (name, max = 18) => {
  const s = String(name || '')
  return s.length > max ? `${s.slice(0, max - 1)}…` : s
}

const channelShortLabel = (k) => ({
  A: '通道 A · 全面胜出',
  B: '通道 B · 痛苦期统治',
  C: '通道 C · 70/30增厚',
})[k] || k

const channelMetricReadout = (k, ch) => {
  if (!ch) return '—'
  if (k === 'A') return `滚胜 ${((ch.rolling_beat_rate || 0) * 100).toFixed(0)}% · ΔSh ${fmtDelta(ch.delta_sharpe)}`
  if (k === 'B') return `超额 ${ch.pain_excess_ann_pct >= 0 ? '+' : ''}${Number(ch.pain_excess_ann_pct || 0).toFixed(1)}%/年`
  return `ρ=${Number(ch.corr_with_baseline || 0).toFixed(2)} · ΔSh ${fmtDelta(ch.blend_delta_sharpe)}`
}

const channelBarPct = (k, ch) => {
  if (!ch) return 6
  if (k === 'A') return Math.min(100, Math.max(8, (ch.rolling_beat_rate || 0) * 100))
  if (k === 'B') return Math.min(100, Math.max(8, ((ch.pain_excess_ann_pct || 0) + 5) * 6.5))
  return Math.min(100, Math.max(8, ((ch.blend_delta_sharpe || 0) + 0.05) * 320))
}

// ── Drawer & Action Handlers ──
const openBaselineDrawer = () => {
  baselineDrawerOpen.value = true
}

const openImporterForMatchedBaseline = () => {
  baselineDrawerOpen.value = true
  const bl = activeBaselineForStage.value || baselines.value[0]
  if (bl) openTrackImporter(bl)
}

const openM600Discovery = async () => {
  busy.value = 'm600'
  errorMsg.value = ''
  try {
    m600Discovery.value = await studioApi.discoverM600Baselines()
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    busy.value = ''
  }
}

const syncM600Discovered = async (d) => {
  busy.value = `sync-${d.strategy_uid}`
  errorMsg.value = ''
  okMsg.value = ''
  try {
    const existing = baselines.value.find((b) => b.strategy_uid === d.strategy_uid || b.baseline_id === d.suggested_baseline_id)
    await studioApi.saveFactoryBaseline({
      baseline_id: existing?.baseline_id || d.suggested_baseline_id,
      strategy_uid: d.strategy_uid,
      name: existing?.name || d.name,
      style_scope: existing?.style_scope || d.style_scope,
      enabled: existing ? !!existing.enabled : true,
      source_system: d.source_system,
      live_run_id: d.latest_run_id,
      live_release_id: d.latest_release_id,
      as_of: d.as_of,
      cost_basis: existing?.cost_basis || '1.5x',
      includes_idle_etf: existing?.includes_idle_etf ?? false,
      beat_rule: existing?.beat_rule || 'sharpe',
      sharpe: existing?.sharpe ?? d.default_metrics.sharpe,
      cagr_pct: existing?.cagr_pct ?? d.default_metrics.cagr_pct,
      max_drawdown: existing?.max_drawdown ?? d.default_metrics.max_drawdown,
      calmar: existing?.calmar ?? null,
      release_history: d.release_history,
      notes: existing?.notes || `从 M600 只读同步（${d.strategy_uid} · 最新发版 ${d.latest_run_id} · 共 ${d.release_count} 版）。`,
    })
    okMsg.value = `已从 M600 只读同步「${d.strategy_uid}」版本链（${d.latest_run_id}）。`
    emit('updated')
    m600Discovery.value = await studioApi.discoverM600Baselines()
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    busy.value = ''
  }
}

const openBaselineEditor = (bl) => {
  errorMsg.value = ''
  okMsg.value = ''
  const defaultScope = props.quest?.verifier_id === 'osc_e2a2b1c_lab' ? 'osc' : 'right_trend'
  baselineEditor.value = bl
    ? {
        baseline_id: bl.baseline_id,
        strategy_uid: bl.strategy_uid || '',
        name: bl.name,
        style_scope: bl.style_scope === 'left_osc' ? 'osc' : (bl.style_scope || 'all'),
        enabled: bl.enabled !== false,
        cost_basis: bl.cost_basis || '1.5x',
        includes_idle_etf: !!bl.includes_idle_etf,
        beat_rule: bl.beat_rule || 'sharpe',
        sharpe: bl.sharpe ?? null,
        cagr_pct: bl.cagr_pct ?? null,
        max_drawdown: bl.max_drawdown ?? null,
        calmar: bl.calmar ?? null,
        live_run_id: bl.live_run_id || '',
        as_of: bl.as_of || '',
        notes: bl.notes || '',
      }
    : {
        baseline_id: null,
        strategy_uid: '',
        name: '',
        style_scope: defaultScope,
        enabled: true,
        cost_basis: '1.5x',
        includes_idle_etf: false,
        beat_rule: 'sharpe',
        sharpe: defaultScope === 'osc' ? 0.55 : 0.65,
        cagr_pct: defaultScope === 'osc' ? 4.0 : 5.5,
        max_drawdown: 0.15,
        calmar: 0.35,
        live_run_id: '',
        as_of: '2026-11-30',
        notes: '',
      }
}

const submitBaseline = async () => {
  if (!baselineEditor.value) return
  busy.value = 'baseline'
  errorMsg.value = ''
  okMsg.value = ''
  try {
    const ed = baselineEditor.value
    await studioApi.saveFactoryBaseline({
      ...(ed.baseline_id ? { baseline_id: ed.baseline_id } : {}),
      ...(ed.strategy_uid?.trim() ? { strategy_uid: ed.strategy_uid.trim() } : {}),
      name: ed.name.trim(),
      style_scope: ed.style_scope,
      enabled: !!ed.enabled,
      cost_basis: ed.cost_basis,
      includes_idle_etf: !!ed.includes_idle_etf,
      beat_rule: ed.beat_rule,
      sharpe: ed.sharpe,
      cagr_pct: ed.cagr_pct,
      max_drawdown: ed.max_drawdown,
      calmar: ed.calmar,
      live_run_id: ed.live_run_id,
      as_of: ed.as_of,
      notes: ed.notes,
    })
    baselineEditor.value = null
    okMsg.value = '在役基线已保存，全场 6+1 联锁已实时重算。'
    emit('updated')
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    busy.value = ''
  }
}

const openTrackImporter = (bl) => {
  errorMsg.value = ''
  okMsg.value = ''
  const hasTrack = !!bl.track_summary?.has_track
  trackImporter.value = {
    baseline_id: bl.baseline_id,
    baseline_name: bl.name,
    strategy_uid: bl.strategy_uid || bl.baseline_id,
    inputMode: 'csv',
    default_segment: hasTrack ? 'LIVE_REAL' : 'STRICT_WFO_OOS',
    default_release_id: bl.live_run_id || '',
    merge_mode: hasTrack ? 'append' : 'replace',
    rawText: '',
    loadedFileName: '',
    source_candidate_id: '',
  }
}

const handleTrackCsvFile = (evt) => {
  const file = evt?.target?.files?.[0]
  if (!file || !trackImporter.value) return
  const reader = new FileReader()
  reader.onload = () => {
    if (!trackImporter.value) return
    trackImporter.value.rawText = String(reader.result || '')
    trackImporter.value.loadedFileName = file.name
    okMsg.value = `已读取本地文件「${file.name}」，核对分段标签与合并方式后点击导入即可。`
  }
  reader.onerror = () => {
    errorMsg.value = `无法读取文件「${file.name}」。`
  }
  reader.readAsText(file, 'utf-8')
  if (evt?.target) evt.target.value = ''
}

const downloadTrackTemplate = () => {
  if (!trackImporter.value) return
  const uid = trackImporter.value.strategy_uid || trackImporter.value.baseline_id
  const rel = trackImporter.value.default_release_id || 'live_release_id'
  const seg = trackImporter.value.default_segment || 'LIVE_REAL'
  const csv = [
    'date,daily_return,nav,segment,release_id',
    `# 说明: 填写 daily_return (如 0.0042 或 0.42%) 或 nav/总资产 任选其一即可; 支持 1 日起增量追加 (${uid})`,
    `2026-12-01,0.0042,,${seg},${rel}`,
    `2026-12-02,-0.0018,,${seg},${rel}`,
  ].join('\n')
  const blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${uid.toLowerCase()}_${seg.toLowerCase()}_template.csv`
  a.click()
  URL.revokeObjectURL(url)
}

const submitTrackImport = async () => {
  if (!trackImporter.value) return
  busy.value = 'track-import'
  errorMsg.value = ''
  okMsg.value = ''
  try {
    const ed = trackImporter.value
    const payload = {
      default_segment: ed.default_segment,
      default_release_id: ed.default_release_id || '',
      merge_mode: ed.merge_mode,
    }
    if (ed.inputMode === 'candidate') {
      if (!ed.source_candidate_id) {
        errorMsg.value = '请选择一个已回填日收益的候选策略。'
        busy.value = ''
        return
      }
      payload.source_candidate_id = ed.source_candidate_id
    } else {
      const txt = String(ed.rawText || '').trim()
      if (!txt) {
        errorMsg.value = '请粘贴 CSV 文本或 JSON 数组。'
        busy.value = ''
        return
      }
      if (txt.startsWith('[')) {
        try { payload.records = JSON.parse(txt) } catch { errorMsg.value = 'JSON 数组格式有误。'; busy.value = ''; return }
      } else {
        payload.csv_text = txt
      }
    }
    const res = await studioApi.importFactoryBaselineTrack(ed.baseline_id, payload)
    trackImporter.value = null
    okMsg.value = res.warning
      ? `已导入 ${res.imported_points} 日（累计 ${res.total_points} 日）。⚠ ${res.warning}`
      : `已导入 ${res.imported_points} 日分段收益轨（累计 ${res.total_points} 日），三通道对齐裁决已生效。`
    emit('updated')
    if (selectedItem.value) loadCompareFor(selectedItem.value.candidate_id)
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    busy.value = ''
  }
}

const toggleBaselineEnabled = async (bl) => {
  busy.value = `bl-${bl.baseline_id}`
  errorMsg.value = ''
  try {
    await studioApi.saveFactoryBaseline({
      baseline_id: bl.baseline_id,
      strategy_uid: bl.strategy_uid,
      name: bl.name,
      style_scope: bl.style_scope,
      enabled: !bl.enabled,
      cost_basis: bl.cost_basis,
      includes_idle_etf: !!bl.includes_idle_etf,
      beat_rule: bl.beat_rule,
      sharpe: bl.sharpe,
      cagr_pct: bl.cagr_pct,
      max_drawdown: bl.max_drawdown,
      calmar: bl.calmar,
      live_run_id: bl.live_run_id,
      as_of: bl.as_of,
      notes: bl.notes,
    })
    okMsg.value = `已${bl.enabled ? '停用' : '启用'}基线「${bl.name}」。`
    emit('updated')
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    busy.value = ''
  }
}

const removeBaseline = async (bl) => {
  busy.value = `bl-del-${bl.baseline_id}`
  errorMsg.value = ''
  try {
    await studioApi.deleteFactoryBaseline(bl.baseline_id)
    okMsg.value = `已删除基线「${bl.name}」。`
    emit('updated')
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    busy.value = ''
  }
}

const runBackfillReturns = async () => {
  if (!props.quest?.quest_id) return
  busy.value = 'backfill'
  errorMsg.value = ''
  okMsg.value = ''
  try {
    const res = await studioApi.backfillFactoryReturns(props.quest.quest_id, { max_candidates: 12 })
    okMsg.value = `已补算 ${res.indexed_count} 个冠军日收益曲线，遥测图与正交矩阵已更新。`
    emit('updated')
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    busy.value = ''
  }
}

const openStageEditor = (item, stage) => {
  errorMsg.value = ''
  okMsg.value = ''
  const existing = stage === 'optimized' ? item.stage2_optimized : item.stage3_blind
  stageEditor.value = {
    candidate_id: item.candidate_id,
    name: item.name,
    stage,
    blind_attempt_count: item.blind_attempt_count || 0,
    cagr_pct: existing?.cagr_pct ?? null,
    sharpe: existing?.sharpe ?? null,
    max_drawdown: existing?.max_drawdown ?? null,
    calmar: existing?.calmar ?? null,
    net_pnl_1_5x: existing?.net_pnl_1_5x ?? null,
    closed_trades: existing?.closed_trades ?? 0,
    optimizer_engine: existing?.optimizer_engine || 'wfo_per_stock_optimizer',
    param_dof: existing?.param_dof ?? 4,
    sealed_pool_name: existing?.sealed_pool_name || 'osc-b2-sealed60',
    eval_window: existing?.eval_window || '2025-01-01..2026-08-31',
    notes: existing?.notes || '',
    allow_audit_override: false,
    override_reason: '',
    jsonPaste: '',
  }
}

const applyJsonPaste = () => {
  if (!stageEditor.value?.jsonPaste) return
  try {
    const parsed = JSON.parse(stageEditor.value.jsonPaste)
    for (const k of ['cagr_pct', 'sharpe', 'max_drawdown', 'calmar', 'net_pnl_1_5x', 'closed_trades', 'param_dof', 'optimizer_engine', 'sealed_pool_name', 'eval_window', 'notes']) {
      if (parsed[k] !== undefined && parsed[k] !== null) stageEditor.value[k] = parsed[k]
    }
    okMsg.value = '已从 JSON 自动填充表单字段。'
  } catch {
    errorMsg.value = '粘贴内容不是合法 JSON。'
  }
}

const submitStageRecord = async () => {
  if (!props.quest?.quest_id || !stageEditor.value) return
  busy.value = 'stage'
  errorMsg.value = ''
  okMsg.value = ''
  try {
    const ed = stageEditor.value
    const payload = {
      stage: ed.stage,
      cagr_pct: ed.cagr_pct,
      sharpe: ed.sharpe,
      max_drawdown: ed.max_drawdown,
      calmar: ed.calmar,
      net_pnl_1_5x: ed.net_pnl_1_5x,
      closed_trades: ed.closed_trades,
      eval_window: ed.eval_window,
      notes: ed.notes,
    }
    if (ed.stage === 'optimized') {
      payload.optimizer_engine = ed.optimizer_engine
      payload.param_dof = ed.param_dof
    } else {
      payload.sealed_pool_name = ed.sealed_pool_name
      payload.allow_audit_override = !!ed.allow_audit_override
      payload.override_reason = ed.override_reason || undefined
    }
    const res = await studioApi.recordFactoryStage(props.quest.quest_id, ed.candidate_id, payload)
    stageEditor.value = null
    okMsg.value = `已保存「${res.item?.name}」阶段实测，当前状态：${stageLabelZh(res.item?.lifecycle_stage)}。`
    emit('updated')
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    busy.value = ''
  }
}

const togglePromote = async (item, promote) => {
  if (!props.quest?.quest_id) return
  busy.value = `promote-${item.candidate_id}`
  errorMsg.value = ''
  okMsg.value = ''
  try {
    await studioApi.promoteFactoryCandidate(props.quest.quest_id, item.candidate_id, {
      promote,
      note: promote ? '封存池低衰减达标，准入模拟/实盘池' : '从模拟/实盘池移回观察',
    })
    okMsg.value = promote ? `「${item.name}」已正式晋升模拟/实盘池。` : `已移出模拟/实盘池。`
    emit('updated')
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    busy.value = ''
  }
}

const openHandoff = async (item) => {
  if (!props.quest?.quest_id) return
  busy.value = `handoff-${item.candidate_id}`
  errorMsg.value = ''
  try {
    handoffPreview.value = await studioApi.exportFactoryHandoff(props.quest.quest_id, item.candidate_id)
  } catch (err) {
    errorMsg.value = friendlyErr(err)
  } finally {
    busy.value = ''
  }
}

const copyHandoff = async () => {
  if (!handoffPreview.value) return
  try {
    await globalThis.navigator?.clipboard?.writeText(JSON.stringify(handoffPreview.value, null, 2))
    okMsg.value = 'v3 寻优交接 JSON 已复制到剪贴板。'
  } catch {
    errorMsg.value = '无法写入剪贴板，请直接从代码块复制。'
  }
}
</script>

<style scoped>
/* ══════════════════════════════════════════════════════════════════════ */
/* DUAL-THEME TOKENS: Obsidian SpaceX/F1 Cockpit <-> Linear Crisp Light   */
/* ══════════════════════════════════════════════════════════════════════ */
.ck-shell {
  border-radius: 12px;
  overflow: hidden;
  border: 1px solid var(--c-line);
  background: var(--c-bg-page);
  color: var(--c-txt-main);
  position: relative;
  transition: background-color 0.22s ease, color 0.22s ease, border-color 0.22s ease;
}

.ck-theme--obsidian {
  --c-bg-page: #060913;
  --c-bg-panel: #0c1220;
  --c-bg-elev: #121b2e;
  --c-bg-hover: #18243d;
  --c-line: #1e2d47;
  --c-line-strong: #2d4266;
  --c-txt-main: #f1f5f9;
  --c-txt-sub: #94a3b8;
  --c-txt-dim: #64748b;
  --c-accent: #38bdf8;
  --c-accent-bg: rgba(56, 189, 248, 0.14);
  --c-go: #10b981;
  --c-go-bg: rgba(16, 185, 129, 0.15);
  --c-warn: #f59e0b;
  --c-warn-bg: rgba(245, 158, 11, 0.16);
  --c-err: #ef4444;
  --c-err-bg: rgba(239, 68, 68, 0.17);
  --c-grid: rgba(148, 163, 184, 0.12);
  --c-zone-wfo: rgba(56, 189, 248, 0.06);
  --c-zone-shadow: rgba(245, 158, 11, 0.10);
  --c-zone-live: rgba(16, 185, 129, 0.12);
  --c-pain-band: rgba(239, 68, 68, 0.17);
  --c-base-line: #94a3b8;
  --c-cand-line: #38bdf8;
  --c-blend-line: #34d399;
  --c-cand-glow: drop-shadow(0 0 5px rgba(56, 189, 248, 0.45));
  --c-cta-ink: #04130d;
  box-shadow: 0 12px 32px rgba(2, 6, 23, 0.35);
}

.ck-theme--linear {
  --c-bg-page: #f5f7fa;
  --c-bg-panel: #ffffff;
  --c-bg-elev: #f1f5f9;
  --c-bg-hover: #e7eef7;
  --c-line: #e2e8f0;
  --c-line-strong: #cbd5e1;
  --c-txt-main: #0f172a;
  --c-txt-sub: #475569;
  --c-txt-dim: #64748b;
  --c-accent: #2563eb;
  --c-accent-bg: rgba(37, 99, 235, 0.10);
  --c-go: #059669;
  --c-go-bg: rgba(5, 150, 105, 0.11);
  --c-warn: #d97706;
  --c-warn-bg: rgba(217, 119, 6, 0.12);
  --c-err: #dc2626;
  --c-err-bg: rgba(220, 38, 38, 0.11);
  --c-grid: rgba(100, 116, 139, 0.15);
  --c-zone-wfo: rgba(37, 99, 235, 0.05);
  --c-zone-shadow: rgba(217, 119, 6, 0.08);
  --c-zone-live: rgba(5, 150, 105, 0.09);
  --c-pain-band: rgba(220, 38, 38, 0.11);
  --c-base-line: #475569;
  --c-cand-line: #2563eb;
  --c-blend-line: #059669;
  --c-cand-glow: none;
  --c-cta-ink: #ffffff;
  box-shadow: 0 6px 20px rgba(15, 23, 42, 0.07);
}

.ck-mono { font-family: var(--mono); font-variant-numeric: tabular-nums; }
.ck-tiny-dim { font-size: 11px; color: var(--c-txt-dim); }
.ck-h3 { margin: 0; font-size: 14px; font-weight: 700; color: var(--c-txt-main); }
.ck-sub { margin: 3px 0 0; font-size: 12px; color: var(--c-txt-sub); }
.ck-row-gap { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }

.ck-banner {
  margin: 0; padding: 8px 14px; font-size: 12.5px; display: flex; align-items: center; justify-content: space-between;
  border-bottom: 1px solid var(--c-line);
}
.ck-banner.is-err { background: var(--c-err-bg); color: var(--c-err); }
.ck-banner.is-ok { background: var(--c-go-bg); color: var(--c-go); }
.ck-banner-x { border: none; background: transparent; color: inherit; font-size: 16px; cursor: pointer; }

.ck-empty-panel { padding: 28px 22px; background: var(--c-bg-panel); }

/* ── Topbar ── */
.ck-topbar {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 10px 14px; background: var(--c-bg-panel); border-bottom: 1px solid var(--c-line);
}
.ck-top-left, .ck-top-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.ck-brand { display: inline-flex; align-items: center; gap: 7px; }
.ck-brand-txt { font-size: 11.5px; font-weight: 700; letter-spacing: 0.1em; color: var(--c-txt-main); }
.ck-live-dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; }
.ck-live-dot.is-go { background: var(--c-go); box-shadow: 0 0 8px var(--c-go); }
.ck-live-dot.is-warn { background: var(--c-warn); box-shadow: 0 0 8px var(--c-warn); }
.ck-live-dot.is-err { background: var(--c-err); box-shadow: 0 0 8px var(--c-err); }

.ck-readiness-strip { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.ck-rcount {
  font: 11px var(--mono); font-variant-numeric: tabular-nums;
  padding: 3px 8px; border-radius: 6px; background: var(--c-bg-elev);
  border: 1px solid var(--c-line); color: var(--c-txt-dim);
}
.ck-rcount strong { color: var(--c-txt-main); margin-left: 3px; }
.ck-rcount small { opacity: 0.75; margin-left: 2px; }
.ck-rcount.is-go { background: var(--c-go-bg); border-color: var(--c-go); color: var(--c-go); }
.ck-rcount.is-go strong { color: var(--c-go); }
.ck-rcount.is-warn, .ck-rcount.is-budget-warn { background: var(--c-warn-bg); border-color: var(--c-warn); color: var(--c-warn); }
.ck-rcount.is-warn strong { color: var(--c-warn); }
.ck-rcount.is-err, .ck-rcount.is-budget-err { background: var(--c-err-bg); border-color: var(--c-err); color: var(--c-err); }
.ck-rcount.is-err strong { color: var(--c-err); }

.ck-seg-group {
  display: inline-flex; align-items: center; gap: 2px; padding: 2px;
  border-radius: 8px; background: var(--c-bg-elev); border: 1px solid var(--c-line);
}
.ck-seg-btn {
  border: 1px solid transparent; background: transparent; color: var(--c-txt-sub);
  padding: 4px 10px; border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer; white-space: nowrap;
}
.ck-seg-btn:hover { color: var(--c-txt-main); }
.ck-seg-btn.is-active { background: var(--c-accent-bg); border-color: var(--c-accent); color: var(--c-accent); }

.ck-top-btn {
  border: 1px solid var(--c-line-strong); background: var(--c-bg-elev); color: var(--c-txt-main);
  padding: 5px 11px; border-radius: 7px; font-size: 12px; font-weight: 600; cursor: pointer; white-space: nowrap;
}
.ck-top-btn:hover { background: var(--c-bg-hover); }
.ck-top-btn.is-accent { background: var(--c-accent-bg); border-color: var(--c-accent); color: var(--c-accent); }
.ck-top-btn:disabled { opacity: 0.45; cursor: not-allowed; }

/* ── Main 3-Column Cockpit Grid ── */
.ck-grid {
  display: grid;
  grid-template-columns: 265px minmax(0, 1fr) 312px;
  min-height: 540px;
}

/* ── Left Rail: Strategy Radar ── */
.ck-left {
  background: var(--c-bg-panel); border-right: 1px solid var(--c-line);
  padding: 12px; display: flex; flex-direction: column; gap: 8px; min-width: 0;
}
.ck-rail-head {
  display: flex; align-items: center; justify-content: space-between;
  padding-bottom: 7px; border-bottom: 1px solid var(--c-line);
}
.ck-rail-lbl { font: 700 11px var(--mono); letter-spacing: 0.06em; text-transform: uppercase; color: var(--c-txt-sub); }
.ck-radar-list { display: flex; flex-direction: column; gap: 6px; max-height: 560px; overflow-y: auto; }
.ck-radar-card {
  width: 100%; text-align: left; padding: 9px 10px; border-radius: 8px;
  border: 1px solid transparent; background: transparent; color: var(--c-txt-main);
  display: flex; align-items: center; justify-content: space-between; gap: 8px; cursor: pointer;
  transition: background-color 0.14s ease, border-color 0.14s ease;
}
.ck-radar-card:hover { background: var(--c-bg-hover); }
.ck-radar-card.is-active {
  background: var(--c-bg-elev); border-color: var(--c-accent);
  box-shadow: inset 3px 0 0 var(--c-accent);
}
.ck-rc-main { min-width: 0; flex: 1; }
.ck-rc-top { display: flex; align-items: center; gap: 6px; }
.ck-led { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.ck-led.is-go { background: var(--c-go); box-shadow: 0 0 6px var(--c-go); }
.ck-led.is-warn { background: var(--c-warn); }
.ck-led.is-err { background: var(--c-err); }
.ck-rc-name { font-size: 12.5px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ck-rc-sub { font-size: 11px; color: var(--c-txt-dim); margin-top: 3px; padding-left: 14px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ck-rc-num { text-align: right; flex-shrink: 0; font-family: var(--mono); font-variant-numeric: tabular-nums; }
.ck-rc-sh { display: block; font-size: 15px; font-weight: 700; line-height: 1.1; }
.ck-rc-delta { font-size: 11px; font-weight: 700; color: var(--c-txt-dim); }
.is-go-txt { color: var(--c-go) !important; }
.is-err-txt { color: var(--c-err) !important; }
.is-pass-txt { color: var(--c-txt-main); font-weight: 600; }

/* ── Center Stage ── */
.ck-center {
  padding: 12px 14px; display: flex; flex-direction: column; gap: 10px; min-width: 0;
  background: var(--c-bg-page);
}
.ck-stage-bar { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.ck-bl-chip {
  display: inline-flex; align-items: center; gap: 7px; padding: 4px 10px; border-radius: 7px;
  background: var(--c-bg-elev); border: 1px solid var(--c-line); font: 11.5px var(--mono); color: var(--c-txt-sub); cursor: pointer;
}
.ck-bl-chip code { color: var(--c-accent); font-weight: 700; }
.ck-bl-chip:hover { border-color: var(--c-accent); }

.ck-stage-body { display: flex; flex-direction: column; gap: 9px; min-width: 0; }
.ck-cmp-tabs { display: flex; flex-wrap: wrap; gap: 6px; }
.ck-cmp-pill {
  display: inline-flex; align-items: center; gap: 6px; padding: 4px 9px; border-radius: 6px;
  border: 1px solid var(--c-line); background: var(--c-bg-panel); color: var(--c-txt-sub);
  font: 11.5px var(--mono); cursor: pointer;
}
.ck-cmp-pill.is-active { background: var(--c-bg-elev); border-color: var(--c-accent); color: var(--c-txt-main); }
.ck-tag-mini { font-style: normal; font-size: 10px; padding: 1px 5px; border-radius: 4px; font-weight: 700; }
.ck-tag-mini.is-same { background: var(--c-accent-bg); color: var(--c-accent); }
.ck-tag-mini.is-cross { background: var(--c-bg-elev); color: var(--c-txt-sub); }
.ck-tag-pass { font-style: normal; font-weight: 700; color: var(--c-go); font-size: 10.5px; }

.ck-loading-box, .ck-empty-inner {
  padding: 32px 16px; text-align: center; font-size: 12.5px; color: var(--c-txt-sub);
  background: var(--c-bg-panel); border: 1px dashed var(--c-line-strong); border-radius: 8px;
}
.ck-stage-foot {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  font-size: 12px; color: var(--c-txt-sub); padding: 2px 2px;
}
.ck-stage-foot strong { color: var(--c-txt-main); }
.ck-inline-link { border: none; background: transparent; padding: 0; color: var(--c-accent); font-weight: 600; cursor: pointer; font-size: 12px; }
.ck-inline-link:hover { text-decoration: underline; }

.ck-decay-strip {
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  padding: 10px 12px; border-radius: 8px; background: var(--c-bg-panel); border: 1px solid var(--c-line);
}
.ck-ds-cell { display: flex; flex-direction: column; gap: 2px; font-family: var(--mono); font-size: 12px; }
.ck-ds-k { font-size: 10.5px; color: var(--c-txt-dim); }
.ck-ds-actions { display: flex; gap: 6px; flex-wrap: wrap; }

/* Orthogonality Matrix */
.ck-ortho-head {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  font-size: 12px; font-weight: 600; color: var(--c-txt-main);
}
.ck-fam-row { display: flex; flex-wrap: wrap; gap: 5px; }
.ck-fam-chip {
  font: 11px var(--mono); padding: 2px 8px; border-radius: 5px;
  background: var(--c-accent-bg); border: 1px solid var(--c-line-strong); color: var(--c-accent);
}
.ck-matrix-wrap { overflow-x: auto; border: 1px solid var(--c-line); border-radius: 8px; background: var(--c-bg-panel); }
.ck-matrix { width: 100%; border-collapse: collapse; font: 12px var(--mono); }
.ck-matrix th, .ck-matrix td { padding: 6px 8px; text-align: center; border-bottom: 1px solid var(--c-line); border-right: 1px solid var(--c-line); }
.ck-matrix th { background: var(--c-bg-elev); color: var(--c-txt-sub); font-weight: 700; }
.ck-matrix .is-left { text-align: left; white-space: nowrap; }
.ck-mcell.is-diag { background: var(--c-bg-elev); color: var(--c-txt-dim); }
.ck-mcell.is-na { color: var(--c-txt-dim); }
.ck-mcell.is-low { background: var(--c-go-bg); color: var(--c-go); font-weight: 700; }
.ck-mcell.is-mid { background: var(--c-accent-bg); color: var(--c-accent); }
.ck-mcell.is-high { background: var(--c-err-bg); color: var(--c-err); font-weight: 700; }

/* ── Right Rail: Go/No-Go Launch Interlock Bay ── */
.ck-right {
  background: var(--c-bg-panel); border-left: 1px solid var(--c-line);
  padding: 12px; display: flex; flex-direction: column; gap: 10px; min-width: 0;
}
.ck-verdict { padding: 11px 12px; border-radius: 9px; border: 1px solid; }
.ck-verdict.is-go { background: var(--c-go-bg); border-color: var(--c-go); }
.ck-verdict.is-warn { background: var(--c-warn-bg); border-color: var(--c-warn); }
.ck-verdict.is-err { background: var(--c-err-bg); border-color: var(--c-err); }
.ck-v-eyebrow { font: 700 11px var(--mono); letter-spacing: 0.06em; }
.ck-verdict.is-go .ck-v-eyebrow { color: var(--c-go); }
.ck-verdict.is-warn .ck-v-eyebrow { color: var(--c-warn); }
.ck-verdict.is-err .ck-v-eyebrow { color: var(--c-err); }
.ck-v-title { display: block; font-size: 13.5px; margin-top: 3px; color: var(--c-txt-main); }
.ck-v-sub { font-size: 11.5px; color: var(--c-txt-sub); margin-top: 2px; }

.ck-hero-kpis { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px; }
.ck-hk {
  padding: 8px 9px; border-radius: 8px; background: var(--c-bg-elev); border: 1px solid var(--c-line);
  display: flex; flex-direction: column; gap: 2px;
}
.ck-hk-l { font: 700 10px var(--mono); color: var(--c-txt-dim); letter-spacing: 0.05em; }
.ck-hk-v { font: 700 17px/1.15 var(--mono); font-variant-numeric: tabular-nums; color: var(--c-txt-main); }
.ck-hk-s { font: 600 10.5px var(--mono); color: var(--c-txt-sub); }

.ck-box {
  padding: 10px 11px; border-radius: 8px; background: var(--c-bg-elev); border: 1px solid var(--c-line);
  display: flex; flex-direction: column; gap: 8px;
}
.ck-box-head { display: flex; align-items: center; justify-content: space-between; font-size: 11.5px; font-weight: 700; color: var(--c-txt-sub); }
.ck-box-head .is-go { color: var(--c-go); }
.ck-box-head .is-warn { color: var(--c-warn); }
.ck-box-head .is-err { color: var(--c-err); }

.ck-ch-row { display: flex; flex-direction: column; gap: 4px; font-size: 11.5px; color: var(--c-txt-sub); }
.ck-ch-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.ck-bar-track { height: 5px; border-radius: 999px; background: var(--c-bg-panel); overflow: hidden; }
.ck-bar-fill { height: 100%; border-radius: 999px; }
.ck-bar-fill.is-go { background: var(--c-go); }
.ck-bar-fill.is-dim { background: var(--c-txt-dim); opacity: 0.55; }

.ck-scalar-box { display: flex; flex-direction: column; gap: 7px; }
.ck-scalar-txt { margin: 0; font-size: 11.5px; color: var(--c-txt-sub); line-height: 1.45; }

/* Quiet-Until-Anomaly 7-Gate Interlock */
.ck-gate-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 4px; }
.ck-gate-chip {
  text-align: center; padding: 4px 0; border-radius: 5px; font: 700 11px var(--mono); cursor: help;
}
.ck-gate-chip.is-pass { background: var(--c-bg-panel); border: 1px solid var(--c-line); color: var(--c-txt-dim); }
.ck-gate-chip.is-conditional { background: var(--c-warn-bg); border: 1px solid var(--c-warn); color: var(--c-warn); }
.ck-gate-chip.is-fail { background: var(--c-err-bg); border: 1px solid var(--c-err); color: var(--c-err); }

.ck-fault-list { display: flex; flex-direction: column; gap: 5px; }
.ck-fault { padding: 6px 8px; border-radius: 6px; font-size: 11.5px; line-height: 1.4; }
.ck-fault.is-go { background: var(--c-go-bg); color: var(--c-go); }
.ck-fault.is-warn { background: var(--c-warn-bg); color: var(--c-warn); }
.ck-fault.is-err { background: var(--c-err-bg); color: var(--c-err); }

.ck-launch-deck { margin-top: auto; display: flex; flex-direction: column; gap: 7px; padding-top: 4px; }
.ck-launch-btn {
  width: 100%; padding: 9px 12px; border-radius: 8px; font-size: 12.5px; font-weight: 700; cursor: pointer; border: 1px solid;
}
.ck-launch-btn.is-go { background: var(--c-go); border-color: var(--c-go); color: var(--c-cta-ink); }
.ck-launch-btn.is-warn { background: var(--c-warn); border-color: var(--c-warn); color: var(--c-cta-ink); }
.ck-launch-btn.is-err { background: var(--c-err-bg); border-color: var(--c-err); color: var(--c-err); }
.ck-sub-actions { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 5px; }

.ck-btn-sm {
  border: 1px solid var(--c-line-strong); background: var(--c-bg-elev); color: var(--c-txt-main);
  padding: 5px 9px; border-radius: 6px; font-size: 11.5px; font-weight: 600; cursor: pointer; white-space: nowrap;
}
.ck-btn-sm:hover { background: var(--c-bg-hover); }
.ck-btn-sm:disabled { opacity: 0.45; cursor: not-allowed; }
.ck-btn-sm.is-accent { background: var(--c-accent-bg); border-color: var(--c-accent); color: var(--c-accent); }
.ck-btn-sm.is-go { background: var(--c-go); border-color: var(--c-go); color: var(--c-cta-ink); }

/* ── Slide-Over Drawers ── */
.ck-overlay {
  position: fixed; inset: 0; z-index: 60;
  background: rgba(2, 6, 23, 0.56); backdrop-filter: blur(3px);
  display: flex; justify-content: flex-end;
}
.ck-drawer {
  width: min(560px, 95vw); height: 100%;
  background: var(--c-bg-panel); color: var(--c-txt-main);
  border-left: 1px solid var(--c-line-strong);
  display: flex; flex-direction: column;
  box-shadow: -12px 0 36px rgba(2, 6, 23, 0.45);
}
.ck-drawer-head {
  padding: 14px 16px; border-bottom: 1px solid var(--c-line);
  display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
}
.ck-drawer-body { padding: 14px 16px; overflow-y: auto; flex: 1; display: flex; flex-direction: column; gap: 12px; }

.ck-subpanel {
  padding: 12px; border-radius: 8px; background: var(--c-bg-elev); border: 1px solid var(--c-line);
  display: flex; flex-direction: column; gap: 9px;
}
.ck-subpanel.is-accent-border { border-color: var(--c-accent); }
.ck-subpanel-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 12.5px; }

.ck-disc-list, .ck-bl-list { display: flex; flex-direction: column; gap: 8px; }
.ck-disc-row {
  padding: 9px 10px; border-radius: 7px; background: var(--c-bg-panel); border: 1px solid var(--c-line);
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
}
.ck-disc-name { font-size: 12.5px; font-weight: 600; margin: 3px 0 2px; }
.ck-uid {
  font: 700 10.5px var(--mono); padding: 2px 6px; border-radius: 4px;
  background: var(--c-accent-bg); color: var(--c-accent);
}
.ck-pill-sm {
  font: 700 10.5px var(--mono); padding: 1px 6px; border-radius: 999px;
  background: var(--c-bg-elev); border: 1px solid var(--c-line-strong); color: var(--c-txt-sub);
}
.ck-pill-sm.is-go { background: var(--c-go-bg); border-color: var(--c-go); color: var(--c-go); }
.ck-pill-sm.is-warn { background: var(--c-warn-bg); border-color: var(--c-warn); color: var(--c-warn); }
.ck-pill-sm.is-accent { background: var(--c-accent-bg); border-color: var(--c-accent); color: var(--c-accent); }
.ck-pill-sm.is-err { background: var(--c-err-bg); border-color: var(--c-err); color: var(--c-err); }

.ck-bl-card {
  padding: 11px 12px; border-radius: 8px; background: var(--c-bg-elev);
  border: 1px solid var(--c-line); border-left: 3px solid var(--c-accent);
  display: flex; flex-direction: column; gap: 7px;
}
.ck-bl-card.is-tracked { border-left-color: var(--c-go); }
.ck-bl-card.is-locked { border-left-color: var(--c-err); }
.ck-bl-card.is-disabled { opacity: 0.56; border-left-color: var(--c-txt-dim); }
.ck-bl-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }
.ck-bl-name { font-size: 13px; font-weight: 700; }
.ck-bl-kpis { display: flex; flex-wrap: wrap; gap: 8px 14px; font: 11.5px var(--mono); color: var(--c-txt-sub); }
.ck-bl-kpis strong { color: var(--c-txt-main); }
.ck-bl-note { margin: 0; font-size: 11.5px; color: var(--c-txt-dim); line-height: 1.45; }

.ck-form-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.ck-field { display: flex; flex-direction: column; gap: 4px; font-size: 11.5px; color: var(--c-txt-sub); }
.ck-span2 { grid-column: span 2; }
.ck-input, .ck-textarea {
  width: 100%; padding: 6px 9px; border-radius: 6px; font-size: 12px;
  border: 1px solid var(--c-line-strong); background: var(--c-bg-panel); color: var(--c-txt-main);
}
.ck-chk { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: var(--c-txt-main); white-space: nowrap; }
.ck-form-foot { display: flex; justify-content: flex-end; }
.ck-pre {
  margin: 0; padding: 11px; border-radius: 8px; font: 11.5px/1.45 var(--mono);
  background: var(--c-bg-page); border: 1px solid var(--c-line); color: var(--c-txt-main);
  max-height: 420px; overflow: auto;
}

@media (max-width: 1120px) {
  .ck-grid { grid-template-columns: 1fr; }
  .ck-left { border-right: none; border-bottom: 1px solid var(--c-line); }
  .ck-right { border-left: none; border-top: 1px solid var(--c-line); }
}
</style>
