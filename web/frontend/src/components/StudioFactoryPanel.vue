<template>
  <div class="sf-root">
    <p v-if="errorMsg" class="sf-alert sf-alert--err" role="alert">{{ errorMsg }}</p>
    <p v-if="okMsg" class="sf-alert sf-alert--ok" role="status" aria-live="polite">{{ okMsg }}</p>

    <section v-if="!factory?.applicable" class="panel sf-empty-box">
      <h3 class="sf-h3">策略工厂闭环仅适用于量化策略课题</h3>
      <p class="sf-sub">
        当前课题（<code>{{ quest?.verifier_id }}</code>）属于非策略领域，系统仍记录试验次数，但自动跳过日收益正交门控与三阶段封存盲测流程。
      </p>
    </section>

    <template v-else>
      <!-- ── Top 3 Guardrail Gauges ──────────────────────────────── -->
      <section class="sf-kpi-grid" aria-label="策略工厂三道护栏总览">
        <!-- Card 1: Trial Budget & Anti-Overfitting Haircut -->
        <article class="panel sf-card" :class="`sf-tone--${budgetTone}`">
          <div class="sf-card-head">
            <span class="sf-tag">GUARDRAIL 01 // 试验预算防刷榜</span>
            <span class="sf-pill" :class="`sf-pill--${budgetTone}`">{{ budgetStatusZh }}</span>
          </div>
          <div class="sf-big-row">
            <strong class="sf-big-num">{{ trialBudget.trials_used }}</strong>
            <span class="sf-big-unit">/ {{ trialBudget.soft_cap }} 软上限（硬线 {{ trialBudget.hard_cap }}）</span>
          </div>
          <div class="sf-bar-track" :title="`开发池已用 ${trialBudget.trials_used} 次试验（指纹 ${trialBudget.dataset_fingerprint}）`">
            <div class="sf-bar-fill" :class="`is-${budgetTone}`" :style="{ width: `${Math.min(100, trialBudget.usage_pct || 0)}%` }"></div>
          </div>
          <div class="sf-meta-chips">
            <span>夏普扣减 <strong>-{{ Number(trialBudget.sharpe_haircut || 0).toFixed(2) }}</strong></span>
            <span>分值溢价 <strong>+{{ Number(trialBudget.score_penalty || 0).toFixed(1) }}</strong></span>
            <span>最低校正夏普 <strong>{{ Number(trialBudget.min_deflated_sharpe || 0.2).toFixed(2) }}</strong></span>
          </div>
          <p class="sf-card-note">{{ trialBudget.advice }}</p>
        </article>

        <!-- Card 2: Orthogonality & Independent Families -->
        <article class="panel sf-card">
          <div class="sf-card-head">
            <span class="sf-tag">GUARDRAIL 02 // 正交相关性门控</span>
            <span class="sf-pill sf-pill--info">红线 r ≤ {{ Number(ortho.threshold || 0.6).toFixed(2) }}</span>
          </div>
          <div class="sf-big-row">
            <strong class="sf-big-num">{{ ortho.independent_family_count ?? 0 }}</strong>
            <span class="sf-big-unit">个独立互补家族（已索引 {{ ortho.indexed_count || 0 }}/{{ ortho.nodes?.length || 0 }} 冠军）</span>
          </div>
          <div class="sf-meta-chips">
            <span>平均两两相关 <strong>{{ fmtCorr(ortho.avg_pairwise_corr) }}</strong></span>
            <span>最高相关 <strong>{{ fmtCorr(ortho.max_pairwise_corr) }}</strong></span>
            <span>同质拦截 <strong>{{ ortho.redundant_blocked_count || 0 }}</strong> 次</span>
          </div>
          <div class="sf-card-actions">
            <button
              type="button"
              class="btn-tech sf-btn-xs"
              :disabled="!!busy || !ortho.nodes?.length"
              title="为历史冠军补算严格日期对齐的日收益曲线，用于渲染真实 Pearson 相关矩阵（不改动原评分与判定）"
              @click="runBackfillReturns"
            >
              {{ busy === 'backfill' ? '补算日收益中…' : (ortho.missing_returns_count > 0 ? `↻ 补算 ${ortho.missing_returns_count} 个冠军日收益` : '↻ 刷新日收益相关矩阵') }}
            </button>
          </div>
        </article>

        <!-- Card 3: 3-Stage Closed-Loop Funnel -->
        <article class="panel sf-card">
          <div class="sf-card-head">
            <span class="sf-tag">GUARDRAIL 03 // 三阶段闭环漏斗</span>
            <span class="sf-pill sf-pill--ok">准模拟/实盘 {{ pipeline.paper_live_pool_count || 0 }}</span>
          </div>
          <div class="sf-funnel-row">
            <div class="sf-funnel-step">
              <span class="sf-funnel-n">{{ pipeline.counts?.PROTOTYPE || 0 }}</span>
              <span class="sf-funnel-l">素颜胚子</span>
            </div>
            <span class="sf-funnel-arrow">→</span>
            <div class="sf-funnel-step">
              <span class="sf-funnel-n">{{ pipeline.counts?.OPTIMIZED || 0 }}</span>
              <span class="sf-funnel-l">已精调</span>
            </div>
            <span class="sf-funnel-arrow">→</span>
            <div class="sf-funnel-step is-ok">
              <span class="sf-funnel-n">{{ (pipeline.counts?.PAPER_LIVE_READY || 0) + (pipeline.counts?.PAPER_LIVE_PROMOTED || 0) }}</span>
              <span class="sf-funnel-l">低衰减达标</span>
            </div>
            <div class="sf-funnel-step is-err">
              <span class="sf-funnel-n">{{ pipeline.counts?.DECAY_REJECTED || 0 }}</span>
              <span class="sf-funnel-l">高衰减淘汰</span>
            </div>
          </div>
          <div class="sf-meta-chips">
            <span>平均盲测夏普衰减 <strong>{{ fmtPctSigned(pipeline.avg_blind_sharpe_decay) }}</strong></span>
            <span>封存池规则 <strong>单次盲测防窥探锁</strong></span>
          </div>
        </article>
      </section>

      <!-- ── Section 0: Active Live Production Baselines (G7 Hard Gate) ── -->
      <section class="panel sf-section">
        <div class="sf-sec-head">
          <div>
            <h3 class="sf-h3">当前上线在役基线红线（G7 · 未超越者禁止移交寻优）</h3>
            <p class="sf-sub">
              锚定 M600 / quant-opt-board 当前在役策略，按同口径样本外标尺把关准出门槛（默认夏普优先；严禁拿样本内精调回放直卡素颜胚子）。随时可编辑为最新实盘/OOS 标尺。
            </p>
          </div>
          <button type="button" class="btn-tech sf-btn-xs" @click="openBaselineEditor(null)">
            + 新增上线基线
          </button>
        </div>

        <!-- Inline Baseline Editor -->
        <form v-if="baselineEditor" class="sf-editor" @submit.prevent="submitBaseline">
          <div class="sf-editor-head">
            <strong>{{ baselineEditor.baseline_id ? '编辑上线在役基线' : '新增上线在役基线' }}</strong>
            <button type="button" class="sf-close-btn" @click="baselineEditor = null">取消 ×</button>
          </div>
          <div class="sf-form-grid">
            <label class="sf-field sf-field-wide">
              <span>基线名称 *</span>
              <input v-model="baselineEditor.name" class="sf-input" required placeholder="如：线上基线 · 左侧震荡 (M600 在役)" />
            </label>
            <label class="sf-field">
              <span>适用策略方向</span>
              <select v-model="baselineEditor.style_scope" class="sf-input">
                <option value="left_osc">左侧震荡 / 均值回归</option>
                <option value="right_trend">右侧趋势 / 动量</option>
                <option value="all">全局通用（所有策略）</option>
              </select>
            </label>
            <label class="sf-field">
              <span>超越判定规则</span>
              <select v-model="baselineEditor.beat_rule" class="sf-input">
                <option value="sharpe">夏普优先（默认）</option>
                <option value="return">年化收益优先</option>
                <option value="calmar">卡玛比率优先</option>
                <option value="strict_all">全指标严格超越</option>
              </select>
            </label>
            <label class="sf-field">
              <span>基线夏普 Sharpe</span>
              <input v-model.number="baselineEditor.sharpe" type="number" step="0.01" class="sf-input" />
            </label>
            <label class="sf-field">
              <span>基线年化 CAGR (%)</span>
              <input v-model.number="baselineEditor.cagr_pct" type="number" step="0.1" class="sf-input" />
            </label>
            <label class="sf-field">
              <span>基线最大回撤 (如 0.15 或 15%)</span>
              <input v-model.number="baselineEditor.max_drawdown" type="number" step="0.01" class="sf-input" />
            </label>
            <label class="sf-field">
              <span>基线卡玛 Calmar</span>
              <input v-model.number="baselineEditor.calmar" type="number" step="0.01" class="sf-input" />
            </label>
            <label class="sf-field">
              <span>线上版本 Run ID</span>
              <input v-model="baselineEditor.live_run_id" class="sf-input" placeholder="如 l261130_69d37f2a" />
            </label>
            <label class="sf-field">
              <span>截止日期 as_of</span>
              <input v-model="baselineEditor.as_of" class="sf-input" placeholder="2026-11-30" />
            </label>
            <label class="sf-field sf-field-wide">
              <span>口径说明 / 备注</span>
              <input v-model="baselineEditor.notes" class="sf-input" placeholder="标注对应的 M600 实盘口径或样本外标尺依据" />
            </label>
          </div>
          <div class="sf-editor-foot">
            <button type="submit" class="btn-ignition sf-btn-xs" :disabled="busy === 'baseline'">
              {{ busy === 'baseline' ? '保存并重算毕业门控…' : '保存上线基线并重算准出门控' }}
            </button>
          </div>
        </form>

        <div class="sf-bl-grid">
          <article
            v-for="bl in baselines"
            :key="bl.baseline_id"
            class="sf-bl-card"
            :class="{ 'is-disabled': !bl.enabled }"
          >
            <div class="sf-bl-head">
              <div class="sf-row-gap">
                <span class="sf-pill" :class="bl.enabled ? 'sf-pill--info' : 'sf-pill--warn'">
                  {{ styleScopeZh(bl.style_scope) }}
                </span>
                <strong class="sf-bl-title">{{ bl.name }}</strong>
              </div>
              <div class="sf-row-gap">
                <button type="button" class="sf-mini-btn" @click="toggleBaselineEnabled(bl)">
                  {{ bl.enabled ? '停用' : '启用' }}
                </button>
                <button type="button" class="sf-mini-btn" @click="openBaselineEditor(bl)">编辑</button>
                <button type="button" class="sf-mini-btn" @click="removeBaseline(bl)">删</button>
              </div>
            </div>
            <div class="sf-meta-chips">
              <span>规则 <strong>{{ beatRuleZh(bl.beat_rule) }}</strong></span>
              <span>Sh <strong>&gt; {{ fmtNum(bl.sharpe) }}</strong></span>
              <span>CAGR <strong>&gt; {{ fmtNum(bl.cagr_pct, '%') }}</strong></span>
              <span>DD <strong>≤ {{ fmtDd(bl.max_drawdown) }}</strong></span>
              <span>Cal <strong>&gt; {{ fmtNum(bl.calmar) }}</strong></span>
              <span v-if="bl.live_run_id">在役 <strong>{{ bl.live_run_id }}</strong></span>
            </div>
            <p v-if="bl.notes" class="sf-bl-note">{{ bl.notes }}</p>
          </article>
        </div>
      </section>

      <!-- ── Section A: Champion Pool Daily-Return Correlation Matrix ── -->
      <section class="panel sf-section">
        <div class="sf-sec-head">
          <div>
            <h3 class="sf-h3">冠军池日收益正交矩阵（Pearson 相关系数）</h3>
            <p class="sf-sub">
              基于严格对齐交易日交集的日收益序列计算；相关度 ≤ {{ Number(ortho.threshold || 0.6).toFixed(2) }} 视为独立互补家族，超标且无显著超额评分的克隆提案会被正交门控自动降级拦截。
            </p>
          </div>
          <div v-if="ortho.families?.length" class="sf-family-pills">
            <span v-for="fam in ortho.families" :key="fam.family_id" class="sf-fam-pill" :title="fam.member_names.join(' / ')">
              <strong>{{ fam.family_id }}</strong> · {{ shortName(fam.lead_name, 14) }} ({{ fam.size }})
            </span>
          </div>
        </div>

        <div v-if="ortho.nodes?.length && ortho.indexed_count >= 2" class="overflow-x-auto">
          <table class="sf-corr-table">
            <thead>
              <tr>
                <th class="sf-corr-corner">冠军策略</th>
                <th v-for="(n, idx) in ortho.nodes" :key="`h-${n.candidate_id}`" :title="n.name">
                  <span class="sf-mono">#{{ idx + 1 }}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(rowNode, i) in ortho.nodes" :key="rowNode.candidate_id">
                <td class="sf-corr-label">
                  <button type="button" class="sf-link-btn" :title="rowNode.name" @click="emit('jump-candidate', rowNode.candidate_id)">
                    <span class="sf-mono">#{{ i + 1 }}</span> {{ shortName(rowNode.name, 22) }}
                  </button>
                  <span v-if="!rowNode.has_returns" class="sf-muted-tag">待补算</span>
                </td>
                <td
                  v-for="(colNode, j) in ortho.nodes"
                  :key="`${rowNode.candidate_id}-${colNode.candidate_id}`"
                  class="sf-corr-cell"
                  :class="corrCellClass(ortho.matrix?.[i]?.[j], i === j)"
                  :title="`${rowNode.name} × ${colNode.name}: ${fmtCorr(ortho.matrix?.[i]?.[j])}`"
                >
                  {{ fmtCorrCell(ortho.matrix?.[i]?.[j], i === j) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="sf-inline-empty">
          <span v-if="!ortho.nodes?.length">当前课题尚无 GO 冠军策略；产出至少 2 个冠军后自动构建日收益相关矩阵。</span>
          <span v-else>
            已有 {{ ortho.nodes.length }} 个冠军，当前已索引日收益曲线 {{ ortho.indexed_count || 0 }} 个；点击上方「补算冠军日收益」即可立即生成真实相关性矩阵。
          </span>
        </div>
      </section>

      <!-- ── Section B: 3-Stage Closed-Loop Lifecycle & Decay Board ── -->
      <section class="panel sf-section">
        <div class="sf-sec-head">
          <div>
            <h3 class="sf-h3">上游素颜 → 下游寻优 → 封存池盲测 · 三阶段闭环看板</h3>
            <p class="sf-sub">
              自动追踪每个“蛋糕胚子”从 Phoenix 默认周期论证、下游逐股 WFO 精调到封存池一次性盲测的收益/夏普衰减率（衰减红线 ≤ 35% 且盲测夏普 ≥ 0.45 才可晋升模拟/实盘池）。
            </p>
          </div>
          <div class="sf-legend-row">
            <span class="sf-stage-badge is-proto">素颜胚子</span>
            <span class="sf-stage-badge is-opt">已精调</span>
            <span class="sf-stage-badge is-ready">准实盘</span>
            <span class="sf-stage-badge is-live">已进模拟/实盘池</span>
            <span class="sf-stage-badge is-reject">高衰减淘汰</span>
          </div>
        </div>

        <!-- Inline Stage Input Drawer (Stage 2 or Stage 3) -->
        <form v-if="stageEditor" class="sf-editor" @submit.prevent="submitStageRecord">
          <div class="sf-editor-head">
            <strong>
              {{ stageEditor.stage === 'optimized' ? '录入阶段 2 · 下游寻优精调结果' : '录入阶段 3 · 封存池一次性盲测结果' }}
              — {{ stageEditor.name }}
            </strong>
            <button type="button" class="sf-close-btn" @click="stageEditor = null">取消 ×</button>
          </div>

          <p v-if="stageEditor.stage === 'blind'" class="sf-warn-banner">
            ⚠ 单次防窥探锁：每个策略胚子仅允许记录 1 次正式封存池盲测；禁止将盲测结果反哺 Phoenix 调参。
            <template v-if="stageEditor.blind_attempt_count >= 1">
              当前该候选已消耗过正式盲测机会，再次提交必须填写覆写原因并将永久标红为污染状态。
            </template>
          </p>

          <!-- Optional JSON quick-paste parser -->
          <div class="sf-json-paste">
            <input
              v-model="stageEditor.jsonPaste"
              class="sf-input"
              placeholder='可选：直接粘贴寻优/盲测摘要 JSON（如 {"cagr_pct": 11.2, "sharpe": 1.15, "max_drawdown": 0.11}）后点击自动解析'
            />
            <button type="button" class="btn-tech sf-btn-xs" :disabled="!stageEditor.jsonPaste.trim()" @click="applyJsonPaste">
              自动解析填充
            </button>
          </div>

          <div class="sf-form-grid">
            <label class="sf-field">
              <span>年化收益 CAGR (%) *</span>
              <input v-model.number="stageEditor.cagr_pct" type="number" step="0.01" class="sf-input" required />
            </label>
            <label class="sf-field">
              <span>夏普比率 Sharpe *</span>
              <input v-model.number="stageEditor.sharpe" type="number" step="0.01" class="sf-input" required />
            </label>
            <label class="sf-field">
              <span>最大回撤 (如 0.11 或 11%)</span>
              <input v-model.number="stageEditor.max_drawdown" type="number" step="0.001" class="sf-input" />
            </label>
            <label class="sf-field">
              <span>卡玛比率 Calmar (留空自动算)</span>
              <input v-model.number="stageEditor.calmar" type="number" step="0.01" class="sf-input" />
            </label>
            <label class="sf-field">
              <span>1.5x 成本净利 (¥)</span>
              <input v-model.number="stageEditor.net_pnl_1_5x" type="number" step="1" class="sf-input" />
            </label>
            <label class="sf-field">
              <span>平仓交易数</span>
              <input v-model.number="stageEditor.closed_trades" type="number" min="0" class="sf-input" />
            </label>
            <label v-if="stageEditor.stage === 'optimized'" class="sf-field">
              <span>寻优引擎 / 自由度参数个数</span>
              <div class="sf-split-inputs">
                <input v-model="stageEditor.optimizer_engine" class="sf-input" placeholder="optuna_wfo_v1" />
                <input v-model.number="stageEditor.param_dof" type="number" min="0" max="50" class="sf-input sf-input-num" placeholder="DoF" />
              </div>
            </label>
            <label v-else class="sf-field">
              <span>封存验证池名称</span>
              <input v-model="stageEditor.sealed_pool_name" class="sf-input" placeholder="osc-b2-sealed60" />
            </label>
            <label class="sf-field">
              <span>评估窗口</span>
              <input v-model="stageEditor.eval_window" class="sf-input" placeholder="2025-01-01..2026-08-31" />
            </label>
            <label class="sf-field sf-field-wide">
              <span>报告路径 / 备注</span>
              <input v-model="stageEditor.notes" class="sf-input" placeholder="记录寻优配置、窗口说明或盲测报告文件位置" />
            </label>
          </div>

          <div v-if="stageEditor.stage === 'blind' && stageEditor.blind_attempt_count >= 1" class="sf-override-box">
            <label class="sf-check-row">
              <input v-model="stageEditor.allow_audit_override" type="checkbox" />
              <span>确认事后审计覆写（提交后永久标记为 <strong>contaminated</strong> 并禁止晋升实盘）</span>
            </label>
            <input
              v-model="stageEditor.override_reason"
              class="sf-input"
              placeholder="必须填写覆写原因"
            />
          </div>

          <div class="sf-editor-foot">
            <button type="submit" class="btn-ignition sf-btn-xs" :disabled="busy === 'stage'">
              {{ busy === 'stage' ? '保存并重算衰减率…' : '保存阶段实测并重算衰减率' }}
            </button>
          </div>
        </form>

        <!-- Exported Handoff JSON Drawer -->
        <div v-if="handoffPreview" class="sf-handoff-box">
          <div class="sf-editor-head">
            <strong>下游寻优交接契约 ({{ handoffPreview.schema }}) — {{ handoffPreview.candidate?.name }}</strong>
            <div class="sf-row-gap">
              <span
                v-if="handoffPreview.graduation_verdict"
                class="sf-grad-badge"
                :class="gradBadgeClass(handoffPreview.graduation_verdict.status)"
              >
                {{ handoffPreview.graduation_verdict.verdict_label }}
              </span>
              <button type="button" class="btn-ignition sf-btn-xs" @click="copyHandoff">复制 JSON</button>
              <button type="button" class="sf-close-btn" @click="handoffPreview = null">关闭 ×</button>
            </div>
          </div>
          <div v-if="handoffPreview.recommended_optimizer" class="sf-contract-strip">
            <div>
              <strong>推荐寻优算法：</strong>{{ handoffPreview.recommended_optimizer.label }}
              <span class="sf-muted">（目标：{{ handoffPreview.recommended_optimizer.objective }} · 弹性自由度 {{ handoffPreview.parameter_contract?.dof_count }} 轴 · 总网格 {{ handoffPreview.parameter_contract?.total_grid_points }} 点）</span>
            </div>
            <div v-if="handoffPreview.parameter_contract?.tunable_search_space?.length" class="sf-axis-pills">
              <span
                v-for="ax in handoffPreview.parameter_contract.tunable_search_space"
                :key="ax.axis"
                class="sf-fam-pill"
                :title="ax.rationale"
              >
                {{ ax.axis }}: {{ ax.values ? `[${ax.values.join(',')}]` : `${ax.low}..${ax.high} (步长${ax.step})` }}
              </span>
            </div>
          </div>
          <pre class="sf-pre">{{ JSON.stringify(handoffPreview, null, 2) }}</pre>
        </div>

        <!-- Pipeline Lifecycle Table -->
        <div v-if="pipeline.items?.length" class="overflow-x-auto">
          <table class="sf-pipe-table">
            <thead>
              <tr>
                <th>策略胚子 / 正交度</th>
                <th>6+1 毕业准出灯 (含上线基线)</th>
                <th>阶段 1 · Phoenix 素颜</th>
                <th>阶段 2 · 下游寻优精调</th>
                <th>阶段 3 · 封存池单次盲测</th>
                <th>衰减率评估</th>
                <th>状态与闭环操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in pipeline.items" :key="item.candidate_id">
                <td class="sf-col-name">
                  <button type="button" class="sf-link-btn sf-strong-link" @click="emit('jump-candidate', item.candidate_id)">
                    {{ item.name }}
                  </button>
                  <div class="sf-sub-row">
                    <span>{{ styleScopeZh(item.style_scope) }}</span>
                    <span>· 分 {{ Number(item.score || 0).toFixed(1) }}</span>
                    <span v-if="item.stage1_raw?.max_corr !== null && item.stage1_raw?.max_corr !== undefined" class="sf-corr-mini" :class="item.stage1_raw.max_corr <= (ortho.threshold || 0.6) ? 'is-ok' : 'is-warn'">
                      max r={{ Number(item.stage1_raw.max_corr).toFixed(2) }}
                    </span>
                  </div>
                </td>

                <!-- 6+1 Graduation Gate Lights -->
                <td class="sf-col-grad">
                  <div v-if="item.graduation" class="sf-grad-wrap">
                    <span class="sf-grad-badge" :class="gradBadgeClass(item.graduation.status)">
                      {{ item.graduation.verdict_label }}
                    </span>
                    <div class="sf-light-row">
                      <span
                        v-for="g in item.graduation.gates"
                        :key="`${item.candidate_id}-${g.id}`"
                        class="sf-light-dot"
                        :class="`is-${g.status}`"
                        :title="`${g.id} ${g.label}: ${g.detail}`"
                      >
                        {{ g.id }}
                      </span>
                    </div>
                    <div v-if="item.graduation.baseline_checks?.length" class="sf-tiny sf-muted">
                      {{ item.graduation.baseline_checks[0].detail }}
                    </div>
                  </div>
                </td>

                <!-- Stage 1: Raw Phoenix -->
                <td class="sf-mono-cell">
                  <div>CAGR <strong>{{ fmtNum(item.stage1_raw?.cagr_pct, '%') }}</strong> · Sh <strong>{{ fmtNum(item.stage1_raw?.sharpe) }}</strong></div>
                  <div class="sf-muted">DD {{ fmtDd(item.stage1_raw?.max_drawdown) }} · Cal {{ fmtNum(item.stage1_raw?.calmar) }} · {{ item.stage1_raw?.closed_trades || 0 }}笔</div>
                </td>

                <!-- Stage 2: Optimized -->
                <td class="sf-mono-cell">
                  <template v-if="item.stage2_optimized">
                    <div>CAGR <strong>{{ fmtNum(item.stage2_optimized.cagr_pct, '%') }}</strong> · Sh <strong>{{ fmtNum(item.stage2_optimized.sharpe) }}</strong></div>
                    <div class="sf-muted">
                      DD {{ fmtDd(item.stage2_optimized.max_drawdown) }}
                      <span v-if="item.stage2_optimized.param_dof !== null && item.stage2_optimized.param_dof !== undefined"> · DoF {{ item.stage2_optimized.param_dof }}</span>
                      <span v-if="item.decay?.opt_sharpe_gain_pct !== null" :class="item.decay.overfit_stretch_alert ? 'sf-text-warn' : 'sf-text-ok'">
                        · Sh {{ fmtPctSigned(item.decay.opt_sharpe_gain_pct, true) }}
                      </span>
                    </div>
                  </template>
                  <span v-else class="sf-muted">待交付寻优</span>
                </td>

                <!-- Stage 3: Blind Sealed Pool -->
                <td class="sf-mono-cell">
                  <template v-if="item.stage3_blind">
                    <div>CAGR <strong>{{ fmtNum(item.stage3_blind.cagr_pct, '%') }}</strong> · Sh <strong>{{ fmtNum(item.stage3_blind.sharpe) }}</strong></div>
                    <div class="sf-muted">
                      DD {{ fmtDd(item.stage3_blind.max_drawdown) }} · {{ item.stage3_blind.sealed_pool_name }}
                      <span v-if="item.contaminated" class="sf-text-err"> · ⚠ 已污染</span>
                      <span v-else> · 🔒 {{ item.blind_attempt_count }}/1次</span>
                    </div>
                  </template>
                  <span v-else class="sf-muted">🔒 封存未拆封 (0/1)</span>
                </td>

                <!-- Decay Rate -->
                <td class="sf-mono-cell">
                  <template v-if="item.stage3_blind">
                    <div class="sf-decay-pill" :class="decayToneClass(item.decay?.worst_decay, item.contaminated)">
                      Sh衰减 {{ fmtDecay(item.decay?.effective_sharpe_decay) }} · CAGR衰减 {{ fmtDecay(item.decay?.effective_cagr_decay) }}
                    </div>
                    <div v-if="item.decay?.rejection_reasons?.length" class="sf-text-err sf-tiny">
                      {{ item.decay.rejection_reasons[0] }}
                    </div>
                  </template>
                  <span v-else-if="item.decay?.overfit_stretch_alert" class="sf-text-warn sf-tiny">
                    ⚠ 精调拉伸偏大，紧盯盲测衰减
                  </span>
                  <span v-else class="sf-muted">—</span>
                </td>

                <!-- Lifecycle Status & Actions -->
                <td class="sf-col-actions">
                  <div class="sf-row-gap">
                    <span class="sf-stage-badge" :class="stageBadgeClass(item.lifecycle_stage)">
                      {{ stageLabelZh(item.lifecycle_stage) }}
                    </span>
                  </div>
                  <div class="sf-action-btns">
                    <button type="button" class="sf-mini-btn" @click="openStageEditor(item, 'optimized')">
                      {{ item.stage2_optimized ? '改精调' : '+精调' }}
                    </button>
                    <button type="button" class="sf-mini-btn" @click="openStageEditor(item, 'blind')">
                      {{ item.stage3_blind ? '盲测记录' : '+盲测' }}
                    </button>
                    <button type="button" class="sf-mini-btn" @click="openHandoff(item)">
                      交接JSON
                    </button>
                    <button
                      v-if="item.lifecycle_stage === 'PAPER_LIVE_READY'"
                      type="button"
                      class="sf-mini-btn is-promote"
                      :disabled="busy === `promote-${item.candidate_id}`"
                      @click="togglePromote(item, true)"
                    >
                      晋升实盘池
                    </button>
                    <button
                      v-else-if="item.lifecycle_stage === 'PAPER_LIVE_PROMOTED'"
                      type="button"
                      class="sf-mini-btn"
                      :disabled="busy === `promote-${item.candidate_id}`"
                      @click="togglePromote(item, false)"
                    >
                      移出实盘池
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="sf-inline-empty">
          当前课题尚无进入闭环流水线的 GO 冠军或精选策略胚子；在「自动推演实验室」产出 GO 冠军或点「选入蓝图」后会自动出现在这里。
        </div>
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import studioApi from '../studioApi.js'
import { taskErrorText } from '../taskBoardState.js'

const props = defineProps({
  quest: { type: Object, default: null },
  factory: { type: Object, default: null },
})
const emit = defineEmits(['updated', 'jump-candidate'])

const busy = ref('')
const errorMsg = ref('')
const okMsg = ref('')
const stageEditor = ref(null)
const baselineEditor = ref(null)
const handoffPreview = ref(null)

const trialBudget = computed(() => props.factory?.trial_budget || {})
const ortho = computed(() => props.factory?.orthogonality || {})
const baselines = computed(() => props.factory?.production_baselines || [])
const pipeline = computed(() => props.factory?.pipeline || { items: [], counts: {} })

const styleScopeZh = (s) => ({ left_osc: '左侧/震荡', right_trend: '右侧/趋势', all: '全局通用' })[s] || s
const beatRuleZh = (r) => ({ sharpe: '夏普优先', return: '收益优先', calmar: '卡玛优先', strict_all: '全面超越' })[r] || r
const gradBadgeClass = (st) => ({
  READY_FOR_OPTIMIZER: 'is-ready',
  CONDITIONAL_SANDBOX: 'is-cond',
  BLOCKED_BY_LIVE_BASELINE: 'is-blocked',
  NOT_READY: 'is-fail',
})[st] || 'is-fail'

const openBaselineEditor = (bl) => {
  errorMsg.value = ''
  okMsg.value = ''
  baselineEditor.value = bl
    ? {
        baseline_id: bl.baseline_id,
        name: bl.name,
        style_scope: bl.style_scope || 'all',
        enabled: bl.enabled !== false,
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
        name: '',
        style_scope: 'right_trend',
        enabled: true,
        beat_rule: 'sharpe',
        sharpe: 0.65,
        cagr_pct: 5.5,
        max_drawdown: 0.16,
        calmar: 0.4,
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
      name: ed.name.trim(),
      style_scope: ed.style_scope,
      enabled: !!ed.enabled,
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
    okMsg.value = '上线在役基线已保存，已重新核验全部候选的 6+1 毕业准出门控。'
    emit('updated')
  } catch (err) {
    errorMsg.value = taskErrorText(err)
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
      name: bl.name,
      style_scope: bl.style_scope,
      enabled: !bl.enabled,
      beat_rule: bl.beat_rule,
      sharpe: bl.sharpe,
      cagr_pct: bl.cagr_pct,
      max_drawdown: bl.max_drawdown,
      calmar: bl.calmar,
      live_run_id: bl.live_run_id,
      as_of: bl.as_of,
      notes: bl.notes,
    })
    okMsg.value = `已${bl.enabled ? '停用' : '启用'}上线基线「${bl.name}」。`
    emit('updated')
  } catch (err) {
    errorMsg.value = taskErrorText(err)
  } finally {
    busy.value = ''
  }
}

const removeBaseline = async (bl) => {
  busy.value = `bl-del-${bl.baseline_id}`
  errorMsg.value = ''
  try {
    await studioApi.deleteFactoryBaseline(bl.baseline_id)
    okMsg.value = `已删除上线基线「${bl.name}」。`
    emit('updated')
  } catch (err) {
    errorMsg.value = taskErrorText(err)
  } finally {
    busy.value = ''
  }
}

const budgetTone = computed(() => {
  const st = trialBudget.value.budget_status
  if (st === 'exhausted') return 'err'
  if (st === 'warning') return 'warn'
  return 'ok'
})

const budgetStatusZh = computed(() => ({
  healthy: '预算健康',
  warning: '衰减预警',
  exhausted: '超硬线 · 建议换窗',
})[trialBudget.value.budget_status] || '健康')

const shortName = (name, max = 18) => {
  const s = String(name || '')
  return s.length > max ? `${s.slice(0, max - 1)}…` : s
}

const fmtCorr = (v) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(2) : '—')
const fmtCorrCell = (v, isDiag) => {
  if (isDiag) return typeof v === 'number' ? '1.00' : '—'
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(2) : '·'
}
const corrCellClass = (v, isDiag) => {
  if (isDiag) return 'is-diag'
  if (typeof v !== 'number' || !Number.isFinite(v)) return 'is-na'
  const th = Number(ortho.value.threshold || 0.6)
  if (v > th) return 'is-high'
  if (v > 0.4) return 'is-mid'
  return 'is-low'
}

const fmtNum = (v, suffix = '') => (typeof v === 'number' && Number.isFinite(v) ? `${v.toFixed(2)}${suffix}` : '—')
const fmtDd = (v) => (typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : '—')
const fmtDecay = (v) => (typeof v === 'number' && Number.isFinite(v) ? `${(v * 100).toFixed(1)}%` : '—')
const fmtPctSigned = (v, showSign = false) => {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  const pct = (v * 100).toFixed(1)
  return showSign && v > 0 ? `+${pct}%` : `${pct}%`
}

const decayToneClass = (worst, contaminated) => {
  if (contaminated) return 'is-err'
  if (typeof worst !== 'number') return 'is-mid'
  if (worst > 0.35) return 'is-err'
  if (worst > 0.2) return 'is-mid'
  return 'is-ok'
}

const stageLabelZh = (s) => ({
  PROTOTYPE: '素颜胚子',
  OPTIMIZED: '已精调待盲测',
  PAPER_LIVE_READY: '低衰减 · 准实盘',
  PAPER_LIVE_PROMOTED: '★ 已进模拟/实盘池',
  DECAY_REJECTED: '高衰减淘汰',
})[s] || s

const stageBadgeClass = (s) => ({
  PROTOTYPE: 'is-proto',
  OPTIMIZED: 'is-opt',
  PAPER_LIVE_READY: 'is-ready',
  PAPER_LIVE_PROMOTED: 'is-live',
  DECAY_REJECTED: 'is-reject',
})[s] || 'is-proto'

const runBackfillReturns = async () => {
  if (!props.quest?.quest_id) return
  busy.value = 'backfill'
  errorMsg.value = ''
  okMsg.value = ''
  try {
    const res = await studioApi.backfillFactoryReturns(props.quest.quest_id, { max_candidates: 12 })
    okMsg.value = `日收益相关矩阵已更新：新补算 ${res.indexed_count} 个冠军曲线。`
    emit('updated')
  } catch (err) {
    errorMsg.value = taskErrorText(err)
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
      if (parsed[k] !== undefined && parsed[k] !== null) {
        stageEditor.value[k] = parsed[k]
      }
    }
    okMsg.value = '已从 JSON 自动填充表单字段，请核对后保存。'
    errorMsg.value = ''
  } catch {
    errorMsg.value = '粘贴内容不是合法 JSON，请检查括号与引号格式。'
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
    errorMsg.value = taskErrorText(err)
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
    okMsg.value = promote
      ? `「${item.name}」已正式晋升至模拟/实盘候选池。`
      : `已将「${item.name}」移出模拟/实盘池。`
    emit('updated')
  } catch (err) {
    errorMsg.value = taskErrorText(err)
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
    errorMsg.value = taskErrorText(err)
  } finally {
    busy.value = ''
  }
}

const copyHandoff = async () => {
  if (!handoffPreview.value) return
  try {
    await globalThis.navigator?.clipboard?.writeText(JSON.stringify(handoffPreview.value, null, 2))
    okMsg.value = '下游寻优交接 JSON 已复制到剪贴板。'
  } catch {
    errorMsg.value = '无法写入剪贴板，请直接从下方代码块复制。'
  }
}
</script>

<style scoped>
.sf-root { display: flex; flex-direction: column; gap: 12px; }
.sf-alert { margin: 0; padding: 8px 12px; border-radius: 6px; font-size: 12.5px; border-left: 3px solid; }
.sf-alert--err { background: #fbeaea; border-color: #b83b32; color: #872018; }
.sf-alert--ok { background: #e8f5e9; border-color: #2c7a47; color: #194d2c; }
.sf-empty-box { padding: 18px; }
.sf-h3 { margin: 0; font-size: 14px; font-weight: 700; color: var(--ink); }
.sf-sub { margin: 3px 0 0; font-size: 12px; color: var(--ink-soft); }

.sf-kpi-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.sf-card { padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; background: #fafaf6; border-left: 4px solid #3c5478; }
.sf-tone--ok { border-left-color: #2c7a47; }
.sf-tone--warn { border-left-color: #c27803; }
.sf-tone--err { border-left-color: #b83b32; }
.sf-card-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap; }
.sf-tag { font: 10.5px var(--mono); font-weight: 700; color: #1f3d68; letter-spacing: 0.03em; }
.sf-pill { font: 11px var(--mono); font-weight: 700; padding: 2px 7px; border-radius: 999px; border: 1px solid; }
.sf-pill--ok { background: #e8f5e9; border-color: #8cc49e; color: #194d2c; }
.sf-pill--info { background: #e4edf8; border-color: #a6bedd; color: #1f3d68; }
.sf-pill--warn { background: #fef3dc; border-color: #e2b857; color: #875000; }
.sf-pill--err { background: #fbeaea; border-color: #dfa09b; color: #872018; }

.sf-big-row { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; }
.sf-big-num { font: 700 24px/1 var(--mono); color: var(--ink); }
.sf-big-unit { font-size: 12px; color: var(--ink-soft); }
.sf-bar-track { height: 7px; border-radius: 999px; background: #e2e5db; overflow: hidden; }
.sf-bar-fill { height: 100%; border-radius: 999px; transition: width 0.25s ease; }
.sf-bar-fill.is-ok { background: #2c7a47; }
.sf-bar-fill.is-warn { background: #d9820b; }
.sf-bar-fill.is-err { background: #c23b32; }
.sf-meta-chips { display: flex; flex-wrap: wrap; gap: 8px 12px; font-size: 11.5px; color: var(--ink-soft); font-family: var(--mono); }
.sf-meta-chips strong { color: var(--ink); }
.sf-card-note { margin: 0; font-size: 11.5px; color: var(--ink-soft); line-height: 1.45; }
.sf-card-actions { margin-top: auto; padding-top: 2px; }
.sf-btn-xs { padding: 4px 10px; font-size: 12px; }

.sf-funnel-row { display: flex; align-items: center; gap: 6px; }
.sf-funnel-step { flex: 1; background: #ffffff; border: 1px solid #d1d5cb; border-radius: 6px; padding: 6px 8px; text-align: center; }
.sf-funnel-step.is-ok { background: #eef8f1; border-color: #9ec9ab; }
.sf-funnel-step.is-err { background: #fcf1f1; border-color: #e4b4b1; }
.sf-funnel-n { display: block; font: 700 18px/1.1 var(--mono); color: var(--ink); }
.sf-funnel-l { font-size: 11px; color: var(--ink-soft); }
.sf-funnel-arrow { color: #8c9286; font-weight: 700; }

.sf-section { padding: 14px 16px; display: flex; flex-direction: column; gap: 12px; }
.sf-sec-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.sf-family-pills { display: flex; flex-wrap: wrap; gap: 6px; }
.sf-fam-pill { font: 11px var(--mono); background: #eef3fa; border: 1px solid #b6c8e0; color: #1f3d68; padding: 2px 8px; border-radius: 5px; }
.sf-legend-row { display: flex; flex-wrap: wrap; gap: 5px; }

.sf-corr-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.sf-corr-table th, .sf-corr-table td { border: 1px solid #d7dbd0; padding: 5px 7px; text-align: center; }
.sf-corr-table th { background: #f3f4ee; font-weight: 600; color: var(--ink-soft); }
.sf-corr-corner { text-align: left !important; min-width: 180px; }
.sf-corr-label { text-align: left !important; white-space: nowrap; background: #fafaf6; }
.sf-corr-cell { font: 11.5px var(--mono); min-width: 46px; }
.sf-corr-cell.is-diag { background: #ecefe7; color: #7a8076; }
.sf-corr-cell.is-na { background: #f9faf7; color: #a7ada2; }
.sf-corr-cell.is-low { background: #e6f5ec; color: #195632; font-weight: 600; }
.sf-corr-cell.is-mid { background: #e8f1fb; color: #1f4b82; }
.sf-corr-cell.is-high { background: #fde8e8; color: #9c1f1a; font-weight: 700; }

.sf-pipe-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.sf-pipe-table th, .sf-pipe-table td { border-bottom: 1px solid #dde0d7; padding: 8px 9px; text-align: left; vertical-align: top; }
.sf-pipe-table th { background: #f4f5ef; font-size: 11.5px; color: var(--ink-soft); font-weight: 700; white-space: nowrap; }
.sf-col-name { min-width: 195px; }
.sf-mono-cell { font-family: var(--mono); font-size: 11.5px; white-space: nowrap; }
.sf-mono { font-family: var(--mono); }
.sf-muted { color: var(--ink-soft); }
.sf-muted-tag { margin-left: 5px; font-size: 10.5px; color: #8c6a1a; background: #fdf3da; padding: 1px 5px; border-radius: 4px; }
.sf-sub-row { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 3px; font-size: 11px; color: var(--ink-soft); }
.sf-corr-mini { font-family: var(--mono); padding: 0 5px; border-radius: 4px; font-weight: 600; }
.sf-corr-mini.is-ok { background: #e6f5ec; color: #195632; }
.sf-corr-mini.is-warn { background: #fde8e8; color: #9c1f1a; }

.sf-decay-pill { display: inline-block; padding: 2px 7px; border-radius: 5px; font-weight: 600; font-size: 11px; }
.sf-decay-pill.is-ok { background: #e6f5ec; color: #195632; }
.sf-decay-pill.is-mid { background: #e8f1fb; color: #1f4b82; }
.sf-decay-pill.is-err { background: #fde8e8; color: #9c1f1a; }
.sf-text-ok { color: #1b7a48; font-weight: 600; }
.sf-text-warn { color: #b86800; font-weight: 600; }
.sf-text-err { color: #b83b32; font-weight: 600; }
.sf-tiny { font-size: 11px; margin-top: 3px; white-space: normal; max-width: 210px; }

.sf-stage-badge { display: inline-block; font: 11px var(--mono); font-weight: 700; padding: 2px 7px; border-radius: 5px; border: 1px solid; }
.sf-stage-badge.is-proto { background: #f3f4ee; border-color: #c8ccc0; color: #4c5249; }
.sf-stage-badge.is-opt { background: #e5effb; border-color: #9cbce2; color: #1c4a82; }
.sf-stage-badge.is-ready { background: #e6f6ec; border-color: #8bc7a0; color: #17542e; }
.sf-stage-badge.is-live { background: #1d6b3d; border-color: #165430; color: #ffffff; }
.sf-stage-badge.is-reject { background: #fde9e8; border-color: #e3a7a3; color: #96221c; }

.sf-col-actions { min-width: 175px; }
.sf-row-gap { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.sf-action-btns { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 5px; }
.sf-mini-btn {
  border: 1px solid #c2c6ba; background: #ffffff; color: var(--ink);
  border-radius: 5px; padding: 2px 7px; font-size: 11px; cursor: pointer;
}
.sf-mini-btn:hover { background: #eff2ea; }
.sf-mini-btn.is-promote { background: #1d6b3d; border-color: #165430; color: #ffffff; font-weight: 600; }
.sf-mini-btn.is-promote:hover { background: #175731; }
.sf-link-btn { border: none; background: transparent; padding: 0; color: #1f4b82; cursor: pointer; text-align: left; font-size: 12px; }
.sf-link-btn:hover { text-decoration: underline; }
.sf-strong-link { font-weight: 700; }

.sf-editor { padding: 12px 14px; background: #f8f9f4; border: 1px solid #c6cbbd; border-radius: 8px; display: flex; flex-direction: column; gap: 10px; }
.sf-editor-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 13px; }
.sf-close-btn { border: 1px solid #c0c4b8; background: #ffffff; border-radius: 5px; padding: 3px 9px; font-size: 11.5px; cursor: pointer; }
.sf-warn-banner { margin: 0; padding: 7px 10px; border-radius: 6px; background: #fef4dd; border: 1px solid #e3bd69; color: #7a4b00; font-size: 12px; }
.sf-json-paste { display: flex; gap: 8px; align-items: center; }
.sf-form-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.sf-field { display: flex; flex-direction: column; gap: 3px; font-size: 11.5px; color: var(--ink-soft); }
.sf-field-wide { grid-column: span 2; }
.sf-split-inputs { display: flex; gap: 6px; }
.sf-input { width: 100%; border: 1px solid #c6cabf; border-radius: 5px; padding: 5px 8px; font-size: 12px; background: #ffffff; color: var(--ink); }
.sf-input-num { width: 72px; flex-shrink: 0; }
.sf-override-box { display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; background: #fcebeb; border: 1px solid #dfa4a0; border-radius: 6px; font-size: 12px; }
.sf-check-row { display: flex; align-items: center; gap: 6px; color: #872018; }
.sf-editor-foot { display: flex; justify-content: flex-end; }

.sf-handoff-box { padding: 12px 14px; background: #f8f9f4; border: 1px solid #b5c6dc; border-radius: 8px; display: flex; flex-direction: column; gap: 8px; }
.sf-contract-strip { padding: 8px 10px; background: #ffffff; border: 1px solid #cfd8e5; border-radius: 6px; font-size: 12px; display: flex; flex-direction: column; gap: 6px; }
.sf-axis-pills { display: flex; flex-wrap: wrap; gap: 5px; }
.sf-pre { margin: 0; max-height: 280px; overflow: auto; font: 11.5px/1.45 var(--mono); background: #ffffff; border: 1px solid #d5d9ce; border-radius: 6px; padding: 10px; }
.sf-inline-empty { padding: 14px; text-align: center; font-size: 12.5px; color: var(--ink-soft); background: #fafaf6; border: 1px dashed #cdd1c5; border-radius: 6px; }

.sf-bl-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.sf-bl-card { padding: 10px 12px; background: #fafaf6; border: 1px solid #c9d1c2; border-left: 4px solid #1f4b82; border-radius: 7px; display: flex; flex-direction: column; gap: 6px; }
.sf-bl-card.is-disabled { opacity: 0.58; border-left-color: #9ba196; }
.sf-bl-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.sf-bl-title { font-size: 12.5px; color: var(--ink); }
.sf-bl-note { margin: 0; font-size: 11px; color: var(--ink-soft); line-height: 1.45; }

.sf-col-grad { min-width: 195px; }
.sf-grad-wrap { display: flex; flex-direction: column; gap: 4px; }
.sf-grad-badge { display: inline-block; width: fit-content; font: 11px var(--mono); font-weight: 700; padding: 2px 7px; border-radius: 5px; border: 1px solid; }
.sf-grad-badge.is-ready { background: #e6f6ec; border-color: #82c499; color: #14532d; }
.sf-grad-badge.is-cond { background: #fef4dc; border-color: #e2b857; color: #875000; }
.sf-grad-badge.is-blocked { background: #fde8e8; border-color: #e09a95; color: #991b1b; }
.sf-grad-badge.is-fail { background: #f1f3ee; border-color: #c4c8be; color: #52574f; }
.sf-light-row { display: flex; flex-wrap: wrap; gap: 3px; }
.sf-light-dot { font: 10px var(--mono); font-weight: 700; padding: 1px 4px; border-radius: 4px; border: 1px solid; cursor: help; }
.sf-light-dot.is-pass { background: #e6f6ec; border-color: #8ac9a0; color: #165630; }
.sf-light-dot.is-conditional { background: #fef3dc; border-color: #e0b75b; color: #875000; }
.sf-light-dot.is-fail { background: #fde8e8; border-color: #e29e99; color: #991b1b; }

@media (max-width: 960px) {
  .sf-kpi-grid, .sf-bl-grid { grid-template-columns: 1fr; }
  .sf-form-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>
