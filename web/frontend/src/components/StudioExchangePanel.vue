<template>
  <section class="xch" :class="{ 'is-dark': isDark }">
    <header class="xch-head">
      <div class="xch-head-row">
        <h2 class="xch-title">跨平台互证舱</h2>
        <span class="xch-head-pill">Phoenix ⇄ Bermuda · 契约 v{{ quest?.revision || 1 }}</span>
      </div>
      <p class="xch-sub">① 导回产出 → ② 归档 temp &amp; 体检 → ③ 模型红队审阅 → ④ 导出次日指令</p>
    </header>

    <!-- Daily Relay Timeline Strip (Day 1 -> Day 2 -> Day N) -->
    <section class="xch-relay-bar">
      <div class="xch-relay-left">
        <span class="xch-relay-label">日频交接轮次</span>
        <div class="xch-day-pills">
          <button
            v-for="d in dayButtons"
            :key="d.day_number"
            type="button"
            class="xch-day-pill"
            :class="{ 'is-active': activeDay === d.day_number, 'is-alert': d.drift_count > 0 }"
            @click="activeDay = d.day_number"
          >
            <strong>Day {{ d.day_number }}</strong>
            <span class="xch-day-meta">
              ↙{{ d.inbound_count }} ↗{{ d.outbound_count }}
              <template v-if="d.equation_count"> · ∑{{ d.equation_count }}</template>
            </span>
          </button>
          <button type="button" class="xch-day-add" @click="advanceNextDay">
            + 开启 Day {{ maxKnownDay + 1 }}
          </button>
        </div>
      </div>

      <!-- Daily Diff & Drift Alert Callout -->
      <div v-if="dailyRelay?.latest_diff?.summary" class="xch-diff-banner" :class="{ 'is-drift': (dailyRelay.latest_diff.drift_alerts || []).length > 0 }">
        <strong>跨日差分：</strong>
        <span>{{ dailyRelay.latest_diff.summary }}</span>
        <div v-for="(al, idx) in (dailyRelay.latest_diff.drift_alerts || []).slice(0, 2)" :key="idx" class="xch-drift-item">
          ⚠ {{ al.message }}
        </div>
      </div>
    </section>

    <p v-if="localError" class="xch-alert is-err" role="alert">{{ localError }}</p>
    <p v-if="localNotice" class="xch-alert is-ok" role="status">{{ localNotice }}</p>

    <!-- 2-Column Inbound (Multi-Format Dropzone) <-> Outbound (6-Format Next-Day Steering) -->
    <div class="xch-grid">
      <!-- LEFT: INBOUND MULTI-FORMAT FROM BERMUDA / EXTERNAL (PRIMARY AFTER QUOTA DEPLETED) -->
      <article class="xch-card">
        <div class="xch-card-head xch-card-head--inline">
          <span class="xch-dir-badge is-in">↙ Day {{ activeDay }}</span>
          <h3>导回百慕大产出</h3>
        </div>

        <div class="xch-form">
          <div class="xch-row-2">
            <label class="xch-field">
              <span>来源</span>
              <select v-model="sourcePlatform">
                <option value="alibaba_bermuda">阿里百慕大</option>
                <option value="gemini_antigravity">Gemini / Antigravity</option>
                <option value="deepseek_reasoning">DeepSeek / Qwen</option>
                <option value="external_research">其他科研文档</option>
              </select>
            </label>

            <label class="xch-field">
              <span>挂接节点（可选）</span>
              <select v-model="parentCandidateId">
                <option value="">默认 Target Lock</option>
                <option v-for="c in candidates" :key="c.candidate_id" :value="c.candidate_id" :title="c.name">
                  {{ shortLabel(c.name, 38) }}
                </option>
              </select>
            </label>
          </div>

          <!-- Multi-Format Drag-and-Drop Zone -->
          <div
            class="xch-dropzone"
            :class="{ 'is-dragging': isDragging }"
            title="支持 MD / HTML / Word (OMML公式) / Excel / PPT / PDF / JSON / PY / JPG / PNG (离线OCR)"
            @dragover.prevent="isDragging = true"
            @dragleave.prevent="isDragging = false"
            @drop.prevent="onDropFiles"
          >
            <label class="xch-file-label">
              <span>📂 拖拽或选择报告 / 脚本 / Spec（支持多格式 + 截图 OCR）</span>
              <input
                type="file"
                multiple
                accept=".md,.markdown,.txt,.py,.log,.json,.html,.htm,.docx,.xlsx,.xlsm,.csv,.pptx,.pdf,.jpg,.jpeg,.png"
                @change="onFilesPicked"
              />
            </label>
            <div v-if="queuedFiles.length" class="xch-collapsible-bar">
              <button type="button" class="xch-fold-toggle" @click="queuedFilesExpanded = !queuedFilesExpanded">
                <span>{{ queuedFilesExpanded ? '▾' : '▸' }} 已暂存 {{ queuedFiles.length }} 份文件</span>
                <span class="xch-mono">{{ queuedFilesExpanded ? '收起' : '展开' }}</span>
              </button>
              <div v-if="queuedFilesExpanded" class="xch-file-chips">
                <span v-for="(f, idx) in queuedFiles" :key="`${f.filename}-${idx}`" class="xch-file-chip">
                  <span class="xch-chip-name" :title="f.filename">{{ f.filename }} ({{ fmtBytes(f.sizeBytes) }})</span>
                  <button type="button" title="移除" @click="removeQueuedFile(idx)">×</button>
                </span>
              </div>
            </div>
          </div>

          <!-- Multi-Format Drag-and-Drop Bermuda Consensus Pool Auto-Splitter -->
          <div class="xch-cons-box">
            <div class="xch-cons-head">
              <strong>共识池自动拆分（{{ consensusEntries.length }}）</strong>
              <div class="xch-cons-head-btns">
                <button
                  v-if="consensusEntries.length"
                  type="button"
                  class="xch-mini-btn"
                  @click="toggleAllConsensusExpanded"
                >
                  {{ allConsensusExpanded ? '全折' : '全展' }}
                </button>
                <button v-if="consensusEntries.length" type="button" class="xch-mini-btn" @click="clearConsensusEntries">
                  清空
                </button>
                <button type="button" class="xch-mini-btn is-accent" @click="addConsensusEntry">
                  + 手动
                </button>
              </div>
            </div>

            <!-- Dedicated Consensus Pool Drag-and-Drop Splitter Zone -->
            <div
              class="xch-cons-drop"
              :class="{ 'is-dragging': isConsensusDragging, 'is-busy': busyConsensusParse }"
              title="支持拖入多份 #1/#2 共识 MD、HTML、Word、PDF 或截图，自动拆条并折叠收纳"
              @dragover.prevent="isConsensusDragging = true"
              @dragleave.prevent="isConsensusDragging = false"
              @drop.prevent="onDropConsensusFiles"
            >
              <label class="xch-cons-drop-label">
                <span>
                  {{ busyConsensusParse
                    ? '⏳ 正在解码拆分共识…'
                    : '📥 拖拽或上传共识文件（自动拆条 · 默认折叠）' }}
                </span>
                <input
                  type="file"
                  multiple
                  :disabled="busyConsensusParse"
                  accept=".md,.markdown,.txt,.html,.htm,.docx,.pdf,.jpg,.jpeg,.png"
                  @change="onConsensusFilesPicked"
                />
              </label>
            </div>

            <div
              v-for="(item, idx) in consensusEntries"
              :key="item.uid"
              class="xch-cons-item"
              :class="{ 'is-collapsed': !item.expanded }"
            >
              <!-- Compact 1-Line Collapsible Summary Bar (Default Collapsed for Imported Cards) -->
              <div class="xch-cons-summary" @click="item.expanded = !item.expanded">
                <span class="xch-fold-caret">{{ item.expanded ? '▾' : '▸' }}</span>
                <span class="xch-cons-tag-pill">{{ item.tag || `#${idx + 1}` }}</span>
                <span
                  v-if="item.card_type"
                  class="xch-cons-type"
                  :class="item.status_hint === 'NO_EFFECT' || item.card_type === '否定性结果' ? 'is-neg' : 'is-pos'"
                >
                  {{ item.card_type }}
                </span>
                <span class="xch-cons-sum-title" :title="item.title || item.source_filename">
                  {{ item.title || item.source_filename || '未命名共识条目（点击展开编辑）' }}
                </span>
                <span class="xch-cons-status-mini" :class="`is-${String(item.status_hint || 'auto').toLowerCase()}`">
                  {{ consensusStatusLabel(item.status_hint) }}
                </span>
                <button
                  type="button"
                  class="xch-cons-del"
                  title="删除此条"
                  @click.stop="removeConsensusEntry(idx)"
                >
                  ×
                </button>
              </div>

              <!-- Expanded Full Editable Card Body -->
              <template v-if="item.expanded">
                <div v-if="item.source_filename || item.node_ref || item.assumptions_count || item.equations_count || item.image_meta" class="xch-cons-meta">
                  <span v-if="item.node_ref" class="xch-mono">{{ item.node_ref }}</span>
                  <span v-if="item.source_format" class="xch-cons-fmt">{{ String(item.source_format).toUpperCase() }}</span>
                  <span v-if="item.source_filename" class="xch-cons-fname" :title="item.source_filename">{{ item.source_filename }}</span>
                  <span v-if="item.assumptions_count" class="xch-mono">· 假设 {{ item.assumptions_count }}</span>
                  <span v-if="item.equations_count" class="xch-mono">· ∑{{ item.equations_count }}</span>
                  <span v-if="item.image_meta" class="xch-mono">· OCR {{ item.image_meta.ocr_chars || 0 }} 字</span>
                </div>

                <div class="xch-cons-row">
                  <input v-model="item.tag" type="text" class="xch-cons-tag" placeholder="#1" title="共识编号" />
                  <input v-model="item.title" type="text" class="xch-cons-title" placeholder="共识核心标题（拖拽自动抽取，可微调）" />
                  <input v-model.number="item.round_index" type="number" min="1" max="999" class="xch-cons-round" title="推进轮次" />
                  <select v-model="item.status_hint" class="xch-cons-status" title="节点生命状态">
                    <option value="auto">自动识别</option>
                    <option value="GO">● 鲜活突破</option>
                    <option value="PENDING">推进中</option>
                    <option value="NO_EFFECT">× 枯萎末梢</option>
                    <option value="REOPEN">↻ 重激活新芽</option>
                  </select>
                </div>

                <div class="xch-cons-row-sub">
                  <input v-model="item.trunk_label" type="text" class="xch-cons-trunk" placeholder="所属彩色主干（如：空气射流·标度与波形 / M2主攻·多级逐级放大）" />
                </div>

                <div class="xch-cons-body-row" :class="{ 'has-thumb': !!item.previewDataUrl }">
                  <img v-if="item.previewDataUrl" :src="item.previewDataUrl" :alt="item.source_filename || item.tag" class="xch-cons-thumb" />
                  <textarea
                    v-model="item.text"
                    rows="3"
                    placeholder="共识详情全文（拖拽文件后自动填充并清理界面杂项，支持直接校对 OCR 文本或补充公式）…"
                  ></textarea>
                </div>
              </template>
            </div>
          </div>

          <div class="xch-collapsible-bar">
            <button type="button" class="xch-fold-toggle" @click="pasteTextExpanded = !pasteTextExpanded">
              <span>{{ pasteTextExpanded ? '▾' : '▸' }} 手动粘贴文本 / 公式 / JSON Spec{{ importRawText.trim() ? `（已填 ${importRawText.trim().length} 字）` : '' }}</span>
              <span class="xch-mono">{{ pasteTextExpanded ? '收起' : '展开' }}</span>
            </button>
            <textarea
              v-if="pasteTextExpanded"
              v-model="importRawText"
              rows="4"
              class="xch-paste-area"
              placeholder="粘贴报告正文、LaTeX 公式或 ```json spec 代码块…"
            ></textarea>
          </div>

          <div class="xch-checks-inline">
            <label>
              <input v-model="syncConsensusMemories" type="checkbox" />
              同步写入共识池
            </label>
            <label>
              <input v-model="autoCreateCandidate" type="checkbox" />
              自动上画布并验真
            </label>
          </div>

          <div class="xch-btn-row">
            <button
              type="button"
              class="xch-btn"
              :disabled="busyImport || !hasInboundPayload"
              @click="previewImport"
            >
              🔍 解析预览
            </button>
            <button
              type="button"
              class="xch-btn xch-btn--ex"
              :disabled="busyImport || !hasInboundPayload"
              @click="confirmImport"
            >
              {{ busyImport ? '入库验真中…' : `✓ 入库 Day ${activeDay}` }}
            </button>
          </div>
        </div>

        <!-- Rich Parsed Preview with KaTeX Equations + SymPy Audit + Tables (Default Collapsed) -->
        <div v-if="importPreview" class="xch-parsed">
          <div class="xch-parsed-title xch-fold-head" @click="importPreviewExpanded = !importPreviewExpanded">
            <div class="xch-fold-title">
              <span class="xch-fold-caret">{{ importPreviewExpanded ? '▾' : '▸' }}</span>
              <strong :title="importPreview.title">解析预览：{{ shortLabel(importPreview.title, 36) }}</strong>
            </div>
            <div class="xch-fold-right">
              <span class="xch-mono">
                主张 {{ (importPreview.claims || []).length }} · 公式 {{ (importPreview.equations || []).length }} · 表格 {{ (importPreview.tables || []).length }}
              </span>
              <button type="button" class="xch-mini-btn" @click.stop="importPreviewExpanded = !importPreviewExpanded">
                {{ importPreviewExpanded ? '收起' : '展开详情' }}
              </button>
            </div>
          </div>

          <template v-if="importPreviewExpanded">

          <div v-if="(importPreview.bermuda_signals?.consensus_cards || []).length || (importPreview.bermuda_signals?.dead_ends || []).length" class="xch-math-alert is-info">
            <strong>百慕大结构化信号抽取：</strong>
            <span v-if="importPreview.bermuda_signals?.consensus_cards?.length">
              共识条目 {{ importPreview.bermuda_signals.consensus_cards.length }} 条（将独立上画布）
            </span>
            <span v-if="importPreview.bermuda_signals?.dead_ends?.length">
              · 死路/证伪 {{ importPreview.bermuda_signals.dead_ends.length }} 条
            </span>
            <span v-if="importPreview.bermuda_signals?.conflicts?.length">
              · 待裁决分歧 {{ importPreview.bermuda_signals.conflicts.length }} 条
            </span>
            <span v-if="importPreview.bermuda_signals?.missing_params?.length">
              · 待补参数 {{ importPreview.bermuda_signals.missing_params.length }} 项
            </span>
          </div>

          <!-- SymPy Drift / Counterexample Alerts -->
          <div v-if="(importPreview.math_audit?.drift_alerts || []).length" class="xch-math-alert is-warn">
            <strong>⚠ 跨日符号口径漂移预警：</strong>
            <div v-for="(al, i) in importPreview.math_audit.drift_alerts" :key="i">{{ al.message }}</div>
          </div>
          <div v-if="(importPreview.math_audit?.counterexamples || []).length" class="xch-math-alert is-bad">
            <strong>✕ 边界数值反例捕获：</strong>
            <div v-for="(ce, i) in importPreview.math_audit.counterexamples" :key="i">
              公式 <code>{{ ce.latex }}</code> 存在矛盾：{{ JSON.stringify(ce.counterexample || ce) }}
            </div>
          </div>

          <!-- KaTeX Rendered Extracted Equations -->
          <div v-if="(importPreview.equations || []).length" class="xch-eq-list">
            <div class="xch-sec-mini">SymPy 已理解数学表达式（{{ importPreview.math_audit?.parsed_count || 0 }}/{{ importPreview.equations.length }} 符号解析成功）</div>
            <div v-for="(eq, idx) in importPreview.equations.slice(0, 6)" :key="idx" class="xch-eq-card">
              <MathText :latex="eq.latex" :display="true" />
              <div class="xch-eq-meta">
                <span class="xch-eq-status" :class="`is-${(eq.verification?.status || 'symbolic_only').toLowerCase()}`">
                  {{ mathStatusLabel(eq.verification?.status) }}
                </span>
                <span class="xch-mono">变量: {{ (eq.variables || []).join(', ') || '—' }}</span>
                <span class="xch-eq-detail">{{ eq.verification?.detail || eq.parse_note }}</span>
              </div>
            </div>
          </div>

          <!-- Extracted Table Sample -->
          <div v-if="(importPreview.tables || []).length" class="xch-tbl-preview">
            <div class="xch-sec-mini">抽取表格预览：{{ importPreview.tables[0].name }}（共 {{ importPreview.tables.length }} 张表）</div>
            <div class="xch-tbl-scroll">
              <table class="xch-tbl">
                <thead>
                  <tr>
                    <th v-for="(h, hi) in (importPreview.tables[0].headers || []).slice(0, 6)" :key="hi">{{ h }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(r, ri) in (importPreview.tables[0].rows || []).slice(0, 4)" :key="ri">
                    <td v-for="(c, ci) in r.slice(0, 6)" :key="ci">{{ c }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>

          <ul v-if="importPreview.claims?.length" class="xch-parsed-list">
            <li v-for="(cl, idx) in importPreview.claims.slice(0, 4)" :key="idx">
              <MathText :text="cl" />
            </li>
          </ul>
          </template>
        </div>
      </article>

      <!-- RIGHT: OUTBOUND 6-FORMAT NEXT-DAY STEERING EXPORTER -->
      <article class="xch-card">
        <div class="xch-card-head xch-card-head--inline">
          <span class="xch-dir-badge is-out">↗ Day {{ activeDay }} → Day {{ activeDay + 1 }}</span>
          <h3>红队审阅与导出次日指令</h3>
        </div>

        <div class="xch-form">
          <div class="xch-row-2">
            <label class="xch-field">
              <span>焦点节点</span>
              <select v-model="exportCandidateId">
                <option value="">整个项目（硬约束 + 基线）</option>
                <option v-for="c in candidates" :key="c.candidate_id" :value="c.candidate_id" :title="c.name">
                  [{{ c.verdict || 'PENDING' }}] {{ shortLabel(c.name, 34) }}
                </option>
              </select>
            </label>

            <label class="xch-field">
              <span>目标平台</span>
              <select v-model="targetPlatform">
                <option value="alibaba_bermuda_shared">阿里百慕大（shared/）</option>
                <option value="gemini_antigravity">Gemini / Antigravity</option>
                <option value="deepseek_reasoning">DeepSeek / 通用模型</option>
              </select>
            </label>
          </div>

          <div class="xch-checks-inline">
            <label><input v-model="includePitfalls" type="checkbox" /> 附避坑红线</label>
            <label><input v-model="includeConsensus" type="checkbox" /> 附共识机理</label>
          </div>

          <!-- Multi-Model AI Red-Team Review & Auto-Draft Box -->
          <div class="xch-ai-box">
            <div class="xch-ai-head">
              <strong>🧠 红队审阅与自动草拟</strong>
              <div class="xch-ai-head-right">
                <button
                  type="button"
                  class="xch-mini-btn xch-refresh-models-btn"
                  :disabled="busyRefreshModels || busyAiReview"
                  :title="liveModelsMetaTooltip"
                  @click="refreshLiveModels({ force: true })"
                >
                  {{ busyRefreshModels ? '刷新中…' : '🔄 刷新可用模型' }}
                </button>
                <span v-if="selectedReviewRoute" class="xch-ai-badge" :class="reviewRouteBadgeClass">
                  {{ reviewRouteStatusText }}
                </span>
              </div>
            </div>

            <!-- 2-Level Cascading Selector: Left Platform -> Right Live Available Models -->
            <div class="xch-row-2">
              <label class="xch-field">
                <span>模型平台</span>
                <select
                  v-model="selectedPlatformId"
                  :disabled="busyAiReview || !availablePlatforms.length"
                  @change="onPlatformChange"
                >
                  <option v-if="!availablePlatforms.length" value="">暂无可用平台</option>
                  <option
                    v-for="plat in availablePlatforms"
                    :key="plat.platform_id"
                    :value="plat.platform_id"
                    :title="plat.status_text || plat.label"
                  >
                    {{ formatPlatformOption(plat) }}
                  </option>
                </select>
              </label>

              <label class="xch-field">
                <span>当前可用模型</span>
                <select
                  v-model="reviewRouteId"
                  :disabled="busyAiReview || !activePlatformModels.length"
                  @change="persistSelectedRoute"
                >
                  <option v-if="!activePlatformModels.length" value="">该平台暂无可用模型</option>
                  <option
                    v-for="rt in activePlatformModels"
                    :key="rt.route_id"
                    :value="rt.route_id"
                    :title="rt.label"
                  >
                    {{ formatPlatformModelOption(rt) }}
                  </option>
                </select>
              </label>
            </div>

            <div v-if="selectedPlatform?.status_text || liveModelsMetaSummary" class="xch-plat-meta">
              <span v-if="selectedPlatform?.status_text" class="xch-plat-status">
                {{ selectedPlatform.short_label || selectedPlatform.label }}：{{ selectedPlatform.status_text }}
              </span>
              <span v-if="liveModelsMetaSummary" class="xch-plat-sync">
                {{ liveModelsMetaSummary }}
              </span>
            </div>

            <!-- Plan A: Dynamic Per-Model Reasoning Effort / Thinking Toggle Pills -->
            <div v-if="reviewEffortOptions.length" class="xch-effort-row">
              <span class="xch-effort-label">
                {{ reviewEffortControlLabel }}
                <em v-if="reviewEffortModeTag" class="xch-effort-mode">{{ reviewEffortModeTag }}</em>
              </span>
              <div class="xch-effort-pills" role="radiogroup" :aria-label="reviewEffortControlLabel">
                <button
                  v-for="opt in reviewEffortOptions"
                  :key="opt.value"
                  type="button"
                  class="xch-effort-pill"
                  :class="{
                    'is-active': reviewReasoningEffort === opt.value,
                    'is-ultra': opt.value === 'ultra',
                    'is-persistent': opt.value === 'persistent',
                  }"
                  :aria-pressed="reviewReasoningEffort === opt.value"
                  :disabled="busyAiReview || (selectedReviewRoute?.reasoning_capabilities?.mode === 'toggle_locked' && reviewEffortOptions.length === 1)"
                  :title="`${opt.label}（${opt.zh} · 超时上限 ${opt.timeout_seconds || 240}s）`"
                  @click="selectReviewEffort(opt.value)"
                >
                  {{ opt.label }}
                </button>
              </div>
            </div>

            <div class="xch-scope-hint-row">
              <select v-model="reviewScope" class="xch-scope-select" :disabled="busyAiReview" aria-label="审阅范围">
                <option value="both">Day {{ activeDay }} 台账 + 暂存</option>
                <option value="ledger">仅 Day {{ activeDay }} 台账</option>
                <option value="draft">仅左侧暂存</option>
              </select>
              <input
                v-model="reviewExtraHint"
                type="text"
                class="xch-ai-input"
                :disabled="busyAiReview"
                placeholder="可选：额外红队核查指令（如引气拥塞、迟滞、8项硬约束裕度…）"
              />
            </div>

            <!-- Pre-Flight Context Readiness Indicator & 1-Click temp/ Organizer (Default Collapsed) -->
            <div class="xch-pf-box" :class="`is-${readinessData?.status || 'idle'}`">
              <div class="xch-pf-head" @click="readinessExpanded = !readinessExpanded">
                <div class="xch-pf-title">
                  <span class="xch-fold-caret">{{ readinessExpanded ? '▾' : '▸' }}</span>
                  <span class="xch-pf-light" :class="`is-${readinessData?.status || 'idle'}`">
                    {{ readinessLightLabel }}
                  </span>
                  <span class="xch-pf-counts">
                    <template v-if="readinessData">
                      必下 {{ manifestRequiredReadyCount }}/{{ manifestRequiredCount }}
                      · 可选 {{ manifestOptionalReadyCount }}/{{ manifestOptionalCount }}
                      <template v-if="(readinessData.staged_in_temp_count || 0) > 0">
                        · <b class="is-staged">temp待移 {{ readinessData.staged_in_temp_count }}</b>
                      </template>
                      <template v-if="(readinessData.missing_consensus || []).length">
                        · <b class="is-bad">缺共识 {{ readinessData.missing_consensus.length }}</b>
                      </template>
                    </template>
                    <template v-else>
                      {{ busyReadiness ? '扫描中…' : '待体检' }}
                    </template>
                  </span>
                </div>
                <div class="xch-pf-btns" @click.stop>
                  <button
                    type="button"
                    class="xch-mini-btn"
                    :class="{ 'is-accent': (readinessData?.temp_file_count || 0) > 0 }"
                    :disabled="busyOrganize || !quest"
                    title="先扫描预检 Bermuda/temp/ 拟分发路径与缺件状态（不移动文件），核对无误后再确认分发"
                    @click="scanTempFiles"
                  >
                    {{ busyOrganize ? '处理中…' : `🔍 扫描 temp${(readinessData?.temp_file_count || 0) > 0 ? ` (${readinessData.temp_file_count})` : ''}` }}
                  </button>
                  <button
                    type="button"
                    class="xch-mini-btn"
                    :disabled="busyReadiness || busyOrganize || !quest"
                    title="刷新体检与 temp/ 待分发数量"
                    @click="refreshReadinessAndStaging"
                  >
                    {{ busyReadiness ? '…' : '↻' }}
                  </button>
                  <button type="button" class="xch-mini-btn" @click="readinessExpanded = !readinessExpanded">
                    {{ readinessExpanded ? '收起' : '详情' }}
                  </button>
                </div>
              </div>

              <!-- 2-Step Staging Pre-Check (dry_run) -> Refresh Check -> Confirm Distribute Banner -->
              <div v-if="organizeResult" class="xch-org-banner" :class="{ 'is-preview': organizeResult.dry_run, 'is-done': !organizeResult.dry_run }">
                <div class="xch-org-head">
                  <div class="xch-org-title">
                    <span class="xch-pf-light" :class="`is-${organizeResult.dry_run ? (organizeResult.projected_readiness?.status || 'ready') : (readinessData?.status || 'ready')}`">
                      {{ organizeResult.dry_run ? projectedLightLabel : '✅ 分发完成' }}
                    </span>
                    <span v-if="organizeResult.dry_run && organizeResult.projected_readiness" class="xch-org-stat">
                      预计分发后：必下 {{ organizeResult.projected_readiness.required_ready_count }}/{{ organizeResult.projected_readiness.required_total_count }}
                      · 可选 {{ organizeResult.projected_readiness.optional_ready_count }}/{{ organizeResult.projected_readiness.optional_total_count }}
                      <template v-if="organizeResult.ignored_cache_count"> · 忽略缓存 {{ organizeResult.ignored_cache_count }}</template>
                    </span>
                    <span v-else class="xch-org-stat">{{ organizeResult.summary }}</span>
                  </div>
                  <button type="button" class="xch-org-close" title="关闭面板" @click="organizeResult = null">×</button>
                </div>

                <!-- Missing Required Files Alert (before distributing) -->
                <div v-if="organizeResult.dry_run && (organizeResult.projected_readiness?.missing_required || []).length" class="xch-org-miss">
                  <strong>⚠ 分发后仍缺必下文件：</strong>
                  <code v-for="mr in organizeResult.projected_readiness.missing_required" :key="mr" class="xch-org-miss-path">{{ mr }}</code>
                  <span>（补齐放进 temp/ 后点击「刷新核对」）</span>
                </div>

                <!-- Grouped Target Directory Chips -->
                <div v-if="(organizeResult.target_groups || []).length" class="xch-org-chips">
                  <span v-for="grp in organizeResult.target_groups" :key="grp.group" class="xch-org-chip" :title="grp.group">
                    📁 {{ grp.label }} <b>{{ grp.count }}</b>
                  </span>
                </div>

                <!-- Collapsible Full File-to-Path Mapping Preview -->
                <div v-if="organizeHandledList.length" class="xch-org-detail-wrap">
                  <button type="button" class="xch-fold-toggle" @click="organizeDetailsExpanded = !organizeDetailsExpanded">
                    <span>{{ organizeDetailsExpanded ? '▾' : '▸' }} {{ organizeResult.dry_run ? '拟分发明细' : '已分发清单' }}（{{ organizeHandledList.length }} 份）</span>
                    <span class="xch-mono">{{ organizeDetailsExpanded ? '收起' : '展开核对' }}</span>
                  </button>
                  <div v-if="organizeDetailsExpanded" class="xch-org-list">
                    <div v-for="(mv, mi) in organizeHandledList" :key="mi" class="xch-org-lrow">
                      <span>{{ mv._badge }}</span>
                      <code class="xch-org-lsrc" :title="mv.filename">{{ mv.filename }}</code>
                      <span>→</span>
                      <code class="xch-org-ltgt" :title="mv.target_rel_path">{{ mv.target_rel_path }}</code>
                    </div>
                  </div>
                </div>

                <!-- Unresolved / Ambiguous Files Manual Target Picker -->
                <div v-if="(organizeResult.unresolved || []).length" class="xch-org-unres">
                  <div class="xch-sec-mini">⚠ 待确认归属（{{ organizeResult.unresolved.length }} 份，留在 temp/ 不强移）：</div>
                  <div v-for="ur in organizeResult.unresolved" :key="ur.filename" class="xch-org-urow">
                    <code class="xch-org-ufname" :title="ur.hint">{{ ur.filename }}</code>
                    <select v-model="manualTempTargets[ur.filename]" class="xch-org-usel">
                      <option value="">选择目标路径…</option>
                      <option v-for="ct in ur.candidate_targets || []" :key="ct" :value="ct">{{ ct }}</option>
                    </select>
                    <button
                      v-if="!organizeResult.dry_run"
                      type="button"
                      class="xch-mini-btn is-accent"
                      :disabled="busyOrganize || !manualTempTargets[ur.filename]"
                      @click="assignUnresolvedTempFile(ur.filename)"
                    >
                      归位
                    </button>
                  </div>
                </div>

                <!-- Two-Stage Action Bar: Refresh Re-Check vs Confirm Distribute -->
                <div v-if="organizeResult.dry_run" class="xch-org-actions">
                  <button
                    type="button"
                    class="xch-mini-btn"
                    :disabled="busyOrganize"
                    title="补齐缺失文件后再次扫描 temp/ 核对（仍不移动文件）"
                    @click="scanTempFiles"
                  >
                    {{ busyOrganize ? '核对中…' : '↻ 刷新核对' }}
                  </button>
                  <button
                    type="button"
                    class="xch-mini-btn xch-mini-btn--go"
                    :disabled="busyOrganize || (organizeResult.processed_count === 0 && !hasSelectedManualTargets)"
                    title="确认无误后将 temp/ 中的文件正式分发到各目标路径并刷新雷达"
                    @click="confirmDistributeTempFiles"
                  >
                    {{ busyOrganize ? '分发中…' : `📦 确认分发归位 (${organizeResult.processed_count || 0})` }}
                  </button>
                </div>
              </div>

              <template v-if="readinessExpanded && readinessData">
                <!-- Local Bermuda 1:1 Mirror Binding & Context Switches -->
                <div class="xch-pf-dir-row">
                  <label class="xch-field">
                    <span>本地 Bermuda 镜像目录（temp/ 位于其下）</span>
                    <input
                      v-model="localBermudaDir"
                      type="text"
                      class="xch-ai-input"
                      placeholder="例如：D:\AI_APP\02_分布式射流蒙皮可控姿态力矩\Bermuda"
                      @change="saveLocalBermudaDirAndRefresh"
                    />
                  </label>
                </div>
                <div class="xch-checks-inline xch-pf-toggles">
                  <label><input v-model="includePendingBranches" type="checkbox" @change="refreshReadiness" /> 附画布待立项分支</label>
                  <label><input v-model="includeLocalWorkspaceFiles" type="checkbox" @change="refreshReadiness" /> 自动读入本地必下文件</label>
                </div>

                <!-- 5-Gate Readiness Checklist -->
                <div class="xch-pf-checks">
                  <div
                    v-for="ck in readinessData.checks || []"
                    :key="ck.id"
                    class="xch-pf-check"
                    :class="`is-${ck.severity}`"
                  >
                    <span class="xch-pf-ck-icon">{{ ck.severity === 'ok' ? '✓' : (ck.severity === 'blocker' ? '✕' : '⚠') }}</span>
                    <div class="xch-pf-ck-body">
                      <strong>{{ ck.title }}</strong>
                      <span>{{ ck.detail }}</span>
                    </div>
                    <button
                      v-if="ck.id === 'focus_and_pending' && readinessData.focus_is_stale && readinessData.recommended_focus?.candidate_id"
                      type="button"
                      class="xch-mini-btn is-accent"
                      @click="applyRecommendedFocus"
                    >
                      ⚡ 切至最新
                    </button>
                  </div>
                </div>

                <!-- Missing Consensus Quick Callout -->
                <div v-if="(readinessData.missing_consensus || []).length" class="xch-pf-subsec">
                  <div class="xch-sec-mini">⚠ 缺失前置共识（{{ readinessData.missing_consensus.length }}）</div>
                  <div class="xch-pf-miss-cons">
                    <div v-for="mc in readinessData.missing_consensus" :key="mc.tag" class="xch-pf-mc-row">
                      <span class="xch-cons-tag-pill">{{ mc.tag }}</span>
                      <span class="xch-pf-mc-badge" :class="mc.status === 'local_only_not_imported' ? 'is-warn' : 'is-bad'">
                        {{ mc.status === 'local_only_not_imported' ? '本地已有·待导入' : '待下载' }}
                      </span>
                      <span class="xch-pf-mc-hint">{{ mc.hint }}</span>
                    </div>
                  </div>
                </div>

                <!-- Bermuda Path Missing-File Download Checklist -->
                <div v-if="(readinessData.manifest_files || []).length" class="xch-pf-subsec">
                  <button type="button" class="xch-fold-toggle" @click="manifestFilesExpanded = !manifestFilesExpanded">
                    <span>
                      {{ manifestFilesExpanded ? '▾' : '▸' }}
                      📥 路径清单（必下 {{ manifestRequiredReadyCount }}/{{ manifestRequiredCount }} · 可选 {{ manifestOptionalReadyCount }}/{{ manifestOptionalCount }}）
                    </span>
                    <span class="xch-mono">{{ manifestFilesExpanded ? '收起' : '展开' }}</span>
                  </button>
                  <div v-if="manifestFilesExpanded" class="xch-pf-filelist">
                    <div
                      v-for="mf in readinessData.manifest_files"
                      :key="mf.rel_path"
                      class="xch-pf-frow"
                      :class="`is-${mf.status}`"
                    >
                      <span class="xch-pf-fstat" :class="`is-${mf.status}`" :title="mf.staged_temp_path ? `temp/${mf.staged_temp_path}` : mf.local_path">
                        {{ mf.status === 'ready_local' ? '✅ 就绪' : (mf.status === 'ready_uploaded' ? '✅ 已传' : (mf.status === 'staged_temp' ? '📦 temp待移' : '⬜ 缺失')) }}
                      </span>
                      <span class="xch-pf-fprio" :class="`is-${mf.priority}`">
                        {{ mf.priority === 'required' ? '★ 必下' : '○ 可选' }}
                      </span>
                      <code class="xch-pf-fpath" :title="mf.path">{{ mf.rel_path }}</code>
                      <button
                        type="button"
                        class="xch-mini-btn"
                        title="复制相对路径"
                        @click="copyTextQuick(mf.rel_path, `已复制：${mf.rel_path}`)"
                      >
                        复制
                      </button>
                    </div>
                  </div>
                </div>

                <!-- Exact Context Prompt Preview Drawer -->
                <div class="xch-pf-subsec">
                  <button type="button" class="xch-fold-toggle" @click="promptPreviewExpanded = !promptPreviewExpanded">
                    <span>
                      {{ promptPreviewExpanded ? '▾' : '▸' }}
                      👁 预览发给模型的完整上下文（{{ Math.round((readinessData.context_stats?.prompt_chars || 0) / 100) / 10 }}k 字）
                    </span>
                    <span class="xch-mono">{{ promptPreviewExpanded ? '收起' : '展开' }}</span>
                  </button>
                  <pre v-if="promptPreviewExpanded" class="xch-code xch-code--short xch-pf-prompt-pre">{{ readinessData.preview_prompt }}</pre>
                </div>
              </template>
            </div>

            <div class="xch-ai-actions">
              <button
                type="button"
                class="xch-btn xch-btn--ai"
                :disabled="busyAiReview || !quest || !reviewRouteId"
                @click="runExchangeAiReview"
              >
                <template v-if="busyAiReview">
                  ⏳ {{ selectedReviewRoute?.display_model || '模型' }}（{{ selectedEffortMeta?.label || '' }}）审阅中（{{ aiReviewElapsedSec }}s）…
                </template>
                <template v-else-if="selectedReviewRoute?.dispatch_mode === 'manual_handoff'">
                  📋 生成 {{ selectedReviewRoute?.display_model }}（{{ selectedEffortMeta?.label || 'Extra High' }}）审阅提示词
                </template>
                <template v-else>
                  🧠 用 {{ selectedReviewRoute?.display_model || '指定模型' }}<template v-if="selectedEffortMeta"> · {{ selectedEffortMeta.label }}</template> 红队审阅并填草稿
                </template>
              </button>
            </div>

            <!-- Collapsible AI Red-Team Review Result Drawer -->
            <div v-if="aiReviewResult" class="xch-ai-result">
              <div class="xch-fold-head xch-ai-res-head" @click="aiReviewExpanded = !aiReviewExpanded">
                <div class="xch-fold-title">
                  <span class="xch-fold-caret">{{ aiReviewExpanded ? '▾' : '▸' }}</span>
                  <strong>
                    {{ aiReviewResult.mode === 'manual_packet'
                      ? `人工接手提示词 · ${aiReviewResult.route?.route_label || ''}`
                      : `红队审阅完成 · ${aiReviewResult.route?.route_label || ''}` }}
                  </strong>
                </div>
                <div class="xch-fold-right" @click.stop>
                  <span v-if="aiReviewResult.route?.elapsed_seconds != null" class="xch-mono">
                    {{ aiReviewResult.route.elapsed_seconds }}s
                  </span>
                  <span v-if="aiReviewResult.review?.redteam_findings?.length" class="xch-ai-count">
                    质疑 {{ aiReviewResult.review.redteam_findings.length }}
                  </span>
                  <button type="button" class="xch-mini-btn" @click="aiReviewExpanded = !aiReviewExpanded">
                    {{ aiReviewExpanded ? '折叠' : '展开' }}
                  </button>
                </div>
              </div>

              <template v-if="aiReviewExpanded">
                <div class="xch-ai-meta">
                  <span>契约 v{{ aiReviewResult.context_stats?.contract_revision }}</span>
                  <span>· 台账 {{ aiReviewResult.context_stats?.checkpoints_reviewed || 0 }} 条</span>
                  <span v-if="aiReviewResult.context_stats?.draft_files_count">· 暂存文件 {{ aiReviewResult.context_stats.draft_files_count }} 份</span>
                  <span v-if="aiReviewResult.context_stats?.consensus_items_count">· 共识 {{ aiReviewResult.context_stats.consensus_items_count }} 条</span>
                  <span v-if="aiReviewResult.route?.actual_model_display">· 回执模型：{{ aiReviewResult.route.actual_model_display }}</span>
                  <span v-if="aiReviewResult.route?.reasoning_effort_label">· 推理力度：{{ aiReviewResult.route.reasoning_effort_label }}</span>
                </div>

                <!-- Manual handoff prompt view -->
                <template v-if="aiReviewResult.mode === 'manual_packet'">
                  <div class="xch-ai-toolbar">
                    <button type="button" class="xch-mini-btn is-accent" @click="copyManualReviewPrompt">
                      📋 复制完整红队审阅提示词
                    </button>
                  </div>
                  <pre class="xch-code xch-code--short">{{ aiReviewResult.manual_prompt }}</pre>
                </template>

                <!-- Automatic structured review view -->
                <template v-else-if="aiReviewResult.review">
                  <div class="xch-ai-toolbar">
                    <button type="button" class="xch-mini-btn is-accent" @click="applyAiReviewToForm">
                      ↻ 重新回填下方 STOP / TARGET
                    </button>
                    <button type="button" class="xch-mini-btn" @click="promoteAiReviewToMemory">
                      📌 存入共识与禁区
                    </button>
                    <button type="button" class="xch-mini-btn" @click="copyAiReviewRaw">
                      📋 复制审阅原文
                    </button>
                  </div>

                  <div v-if="aiReviewResult.review.executive_summary" class="xch-ai-sec">
                    <div class="xch-sec-mini">一、核心总评与方向裁决</div>
                    <div class="xch-ai-summary">
                      <MathText :text="aiReviewResult.review.executive_summary" />
                    </div>
                  </div>

                  <div v-if="(aiReviewResult.review.redteam_findings || []).length" class="xch-ai-sec">
                    <div class="xch-sec-mini">二、红队质疑与物理隐患（{{ aiReviewResult.review.redteam_findings.length }} 项）</div>
                    <div
                      v-for="(fd, idx) in aiReviewResult.review.redteam_findings"
                      :key="idx"
                      class="xch-ai-item"
                      :class="`is-sev-${fd.severity || 'warning'}`"
                    >
                      <div class="xch-ai-item-top">
                        <span class="xch-ai-sev" :class="`is-${fd.severity || 'warning'}`">{{ severityLabel(fd.severity) }}</span>
                        <strong>{{ fd.title }}</strong>
                        <code v-if="fd.affected_metric">{{ fd.affected_metric }}</code>
                      </div>
                      <p v-if="fd.detail"><MathText :text="fd.detail" /></p>
                    </div>
                  </div>

                  <div v-if="(aiReviewResult.review.consensus_comprehension || []).length" class="xch-ai-sec">
                    <div class="xch-sec-mini">三、共识点第一性原理理解（{{ aiReviewResult.review.consensus_comprehension.length }} 条）</div>
                    <div
                      v-for="(cc, idx) in aiReviewResult.review.consensus_comprehension"
                      :key="idx"
                      class="xch-ai-cons"
                    >
                      <div class="xch-ai-item-top">
                        <span v-if="cc.tag" class="xch-cons-tag-pill">{{ cc.tag }}</span>
                        <span class="xch-ai-trust" :class="`is-${cc.trust_level || 'conditional'}`">{{ trustLabel(cc.trust_level) }}</span>
                        <strong>{{ cc.title }}</strong>
                      </div>
                      <p v-if="cc.meaning"><MathText :text="cc.meaning" /></p>
                      <span v-if="cc.evidence_note" class="xch-ai-ev">边界前提：{{ cc.evidence_note }}</span>
                    </div>
                  </div>

                  <div v-if="(aiReviewResult.review.verdict_recommendations || []).length" class="xch-ai-sec">
                    <div class="xch-sec-mini">四、台账 / 方案裁决建议</div>
                    <ul class="xch-ai-vlist">
                      <li v-for="(vr, idx) in aiReviewResult.review.verdict_recommendations" :key="idx">
                        <span class="xch-ai-vtag">{{ vr.recommended_verdict }}</span>
                        <strong>{{ vr.target }}</strong>：{{ vr.reason }}
                      </li>
                    </ul>
                  </div>
                </template>
              </template>
            </div>
          </div>

          <label class="xch-field">
            <span>STOP 剪枝令</span>
            <textarea
              v-model="stopDirectives"
              rows="2"
              placeholder="明日暂停的已证伪或低收益分支（每行一条）…"
            ></textarea>
          </label>

          <label class="xch-field">
            <span>TARGET 明日靶点（Day {{ activeDay + 1 }}）</span>
            <textarea
              v-model="customQuestion"
              rows="3"
              placeholder="明日重点求解靶点、约束与交付要求（支持 LaTeX）…"
            ></textarea>
          </label>

          <!-- Local Bundle Toggles & Primary Generate / ZIP Buttons -->
          <div class="xch-checks-inline">
            <label><input v-model="saveLocalBundle" type="checkbox" /> 落盘至 Phoenix_to_Bermuda/Day_{{ activeDay + 1 }}/</label>
            <label><input v-model="includeAtmosphereCsv" type="checkbox" /> 附 NASA MERRA-2 实测大气 CSV</label>
          </div>

          <div class="xch-btn-row">
            <button
              type="button"
              class="xch-btn xch-btn--primary"
              :disabled="busyExport || !quest"
              @click="generateExport"
            >
              {{ busyExport ? '生成中…' : `⚡ 生成 Day ${activeDay + 1} 交付包 (MD+JSON+CSV)` }}
            </button>
            <button
              type="button"
              class="xch-btn"
              :disabled="busyExport || busyFormat !== '' || !quest"
              title="写入本地交付包并下载完整 ZIP，可直接批量上传至百慕大 shared/"
              @click="downloadBundleZip"
            >
              {{ busyFormat === 'zip' ? '打包中…' : '📦 打包 ZIP' }}
            </button>
          </div>

          <!-- 6-Format Direct Download Strip -->
          <div class="xch-fmt-strip">
            <div class="xch-fmt-grid xch-fmt-grid--compact">
              <button
                v-for="fmt in EXPORT_FORMATS"
                :key="fmt.key"
                type="button"
                class="xch-fmt-btn xch-fmt-btn--compact"
                :class="{ 'is-featured': fmt.featured }"
                :title="fmt.hint"
                :disabled="busyFormat !== '' || !quest"
                @click="downloadFormattedExport(fmt.key)"
              >
                <strong>{{ busyFormat === fmt.key ? '…' : fmt.label }}</strong>
              </button>
            </div>
          </div>
        </div>

        <!-- Generated Briefing & Local Evidence Bundle Box -->
        <div v-if="exportResult" class="xch-preview">
          <div v-if="exportResult.local_bundle_dir || (exportResult.bundle_files || []).length" class="xch-bundle-box">
            <div v-if="exportResult.zip_filename" class="xch-bundle-head">
              <div class="xch-bundle-dir">
                <span>📦 压缩包：</span>
                <code :title="exportResult.zip_local_path || exportResult.zip_filename">{{ exportResult.zip_filename }}</code>
                <span v-if="exportResult.zip_size_bytes" class="xch-mono">({{ fmtBytes(exportResult.zip_size_bytes) }})</span>
              </div>
              <button
                type="button"
                class="xch-mini-btn is-accent"
                @click="copyTextQuick(exportResult.zip_filename, `已复制完整 ZIP 包名：${exportResult.zip_filename}`)"
              >
                📋 复制包名
              </button>
            </div>
            <div class="xch-bundle-head">
              <div class="xch-bundle-dir">
                <span>📁 已写入：</span>
                <code :title="exportResult.local_bundle_dir">{{ exportResult.local_bundle_dir || '本地目录未绑定' }}</code>
              </div>
              <button
                v-if="exportResult.local_bundle_dir"
                type="button"
                class="xch-mini-btn"
                @click="copyTextQuick(exportResult.local_bundle_dir, `已复制交付目录：${exportResult.local_bundle_dir}`)"
              >
                📋 复制路径
              </button>
            </div>
            <div v-if="(exportResult.bundle_files || []).length" class="xch-bundle-chips">
              <span
                v-for="bf in exportResult.bundle_files"
                :key="bf.filename"
                class="xch-bundle-chip"
                :title="`${bf.role} · ${bf.local_path || bf.filename}`"
              >
                <b>{{ String(bf.format || '').toUpperCase() }}</b> {{ bf.filename }} <em>{{ fmtBytes(bf.size_bytes) }}</em>
              </span>
            </div>
          </div>

          <div class="xch-preview-bar xch-fold-head" @click="exportPreviewExpanded = !exportPreviewExpanded">
            <div class="xch-fold-title">
              <span class="xch-fold-caret">{{ exportPreviewExpanded ? '▾' : '▸' }}</span>
              <span class="xch-mono xch-preview-fname" :title="exportResult.filename_md">
                {{ exportResult.filename_md }} · SHA {{ (exportResult.content_sha256 || '').slice(0, 8) }}
              </span>
            </div>
            <div class="xch-preview-btns" @click.stop>
              <button type="button" class="xch-mini-btn is-accent" @click="copyActiveExport">
                {{ previewMode === 'short' ? '📋 复制短引导单' : '📋 复制全文' }}
              </button>
              <button type="button" class="xch-mini-btn" @click="exportPreviewExpanded = !exportPreviewExpanded">
                {{ exportPreviewExpanded ? '收起正文' : '展开正文' }}
              </button>
            </div>
          </div>

          <template v-if="exportPreviewExpanded">
            <div class="xch-preview-mode-row">
              <button
                v-if="exportResult.bermuda_short_prompt"
                type="button"
                class="xch-mini-btn"
                :class="{ 'is-accent': previewMode === 'short' }"
                @click="previewMode = 'short'"
              >
                ⚡ 短引导单 (省Token)
              </button>
              <button
                type="button"
                class="xch-mini-btn"
                :class="{ 'is-accent': previewMode === 'rendered' }"
                @click="previewMode = 'rendered'"
              >
                ∑ 公式排版
              </button>
              <button
                type="button"
                class="xch-mini-btn"
                :class="{ 'is-accent': previewMode === 'raw' }"
                @click="previewMode = 'raw'"
              >
                MD 源码
              </button>
            </div>
            <pre v-if="previewMode === 'short' && exportResult.bermuda_short_prompt" class="xch-code xch-code--short">{{ exportResult.bermuda_short_prompt }}</pre>
            <div v-else-if="previewMode === 'rendered'" class="xch-rendered-box">
              <MathText :text="exportResult.markdown" />
            </div>
            <pre v-else class="xch-code">{{ exportResult.markdown }}</pre>
          </template>
        </div>
      </article>
    </div>

    <!-- Bottom: 4-State Daily Cross-Verification Ledger (Both Bermuda IN & Phoenix OUT Default Collapsed) -->
    <section class="xch-ledger">
      <div class="xch-ledger-head">
        <h3>互证台账（{{ filteredCheckpoints.length }}/{{ (checkpoints || []).length }}）</h3>
        <div class="xch-ledger-filters">
          <button
            v-if="filteredCheckpoints.length"
            type="button"
            class="xch-fpill"
            @click="toggleAllCheckpointsExpanded"
          >
            {{ allCheckpointsExpanded ? '全折' : '全展' }}
          </button>
          <button type="button" class="xch-fpill" :class="{ 'is-active': dayFilter === 'active' }" @click="dayFilter = 'active'">仅 Day {{ activeDay }}</button>
          <button type="button" class="xch-fpill" :class="{ 'is-active': dayFilter === 'all' }" @click="dayFilter = 'all'">全部 ({{ (checkpoints || []).length }})</button>
          <button type="button" class="xch-fpill" :class="{ 'is-active': dirFilter === 'all' }" @click="dirFilter = 'all'">双向</button>
          <button type="button" class="xch-fpill" :class="{ 'is-active': dirFilter === 'FORWARD_DERIVATION_IN' }" @click="dirFilter = 'FORWARD_DERIVATION_IN'">↙ 导回</button>
          <button type="button" class="xch-fpill" :class="{ 'is-active': dirFilter === 'REVERSE_DIAGNOSIS_OUT' }" @click="dirFilter = 'REVERSE_DIAGNOSIS_OUT'">↗ 导出</button>
        </div>
      </div>

      <div v-if="filteredCheckpoints.length" class="xch-ledger-list">
        <article
          v-for="cp in filteredCheckpoints"
          :key="cp.checkpoint_id"
          class="xch-cp"
          :class="{ 'is-collapsed': !isCheckpointExpanded(cp.checkpoint_id) }"
        >
          <div class="xch-cp-top xch-fold-head" @click="toggleCheckpointExpanded(cp.checkpoint_id)">
            <div class="xch-cp-left">
              <span class="xch-fold-caret">{{ isCheckpointExpanded(cp.checkpoint_id) ? '▾' : '▸' }}</span>
              <span class="xch-day-tag">Day {{ cp.day_number || 1 }}</span>
              <span class="xch-dir-badge" :class="cp.direction === 'REVERSE_DIAGNOSIS_OUT' ? 'is-out' : 'is-in'">
                {{ cp.direction === 'REVERSE_DIAGNOSIS_OUT' ? '↗ 导出校正' : '↙ 外部导回' }}
              </span>
              <span class="xch-verdict-pill" :class="`is-${(cp.verdict_state || '').toLowerCase()}`">
                {{ verdictShortLabel(cp.verdict_state) }}
              </span>
              <strong class="xch-cp-title" :title="cp.title">{{ cp.title }}</strong>
            </div>
            <span class="xch-mono xch-cp-meta-right">
              <template v-if="cp.attachments?.length">📎{{ cp.attachments.length }} · </template>
              <template v-if="(cp.equations || []).length">∑{{ cp.equations.length }} · </template>
              {{ (cp.content_sha256 || '').slice(0, 8) }}
            </span>
          </div>

          <template v-if="isCheckpointExpanded(cp.checkpoint_id)">
          <div v-if="cp.attachments?.length" class="xch-att-row">
            <span v-for="(att, ai) in cp.attachments" :key="ai" class="xch-att-chip">
              📎 {{ att.filename }} [{{ String(att.format || '').toUpperCase() }}]
            </span>
          </div>

          <div v-if="cp.summary" class="xch-cp-sum">
            <MathText :text="cp.summary" />
          </div>

          <!-- Inline KaTeX Equations inside Ledger Entry -->
          <div v-if="(cp.equations || []).length" class="xch-cp-eqs">
            <div v-for="(eq, ei) in cp.equations.slice(0, 3)" :key="ei" class="xch-cp-eq-pill">
              <MathText :latex="eq.latex" :display="false" />
            </div>
            <span v-if="cp.equations.length > 3" class="xch-mono">+{{ cp.equations.length - 3 }} 个公式</span>
          </div>

          <div v-if="cp.created_candidate_verdicts?.length" class="xch-cp-cands">
            <button
              v-for="cv in cp.created_candidate_verdicts"
              :key="cv.candidate_id"
              type="button"
              class="xch-cand-link"
              @click="$emit('locate-candidate', cv.candidate_id)"
            >
              ⬡ 画布定位：{{ cv.name }}（{{ cv.verdict }}）
            </button>
          </div>

          <div class="xch-cp-foot">
            <label class="xch-verdict-picker">
              <span>四态互证裁决：</span>
              <select
                :value="cp.verdict_state"
                @change="changeVerdict(cp.checkpoint_id, $event.target.value)"
              >
                <option value="PENDING_VERIFICATION">待逆向实证</option>
                <option value="CONFIRMED">🟢 双证一致（理论与实证吻合）</option>
                <option value="THEORY_FALSIFIED">🔴 理论未过实证（硬边界证伪）</option>
                <option value="EMPIRICAL_UNEXPLAINED">🟡 经验缺机理（有效但缺解释）</option>
                <option value="DEFINITION_DRIFT">🟣 口径漂移（需人工仲裁）</option>
              </select>
            </label>
            <div class="xch-cp-actions">
              <button
                v-if="cp.candidate_id"
                type="button"
                class="xch-mini-btn"
                @click="$emit('locate-candidate', cp.candidate_id)"
              >
                ⬡ 在画布中查看
              </button>
              <button type="button" class="xch-mini-btn" @click="promoteToMemory(cp)">
                ❖ 沉淀至共识/禁区
              </button>
            </div>
          </div>
          </template>
        </article>
      </div>

      <div v-else class="xch-empty">
        暂无跨平台互证检查点。百慕大今日额度耗尽后，把它的状态报告、Word/PDF、Excel 或 PPT 直接拖入左侧 Day {{ activeDay }} 上传区，即可完成首轮两平台互联！
      </div>
    </section>
  </section>
</template>

<script setup>
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import studioApi from '../studioApi.js'
import MathText from './MathText.vue'

const workspaceTheme = inject('workspaceTheme', ref('light'))
const isDark = computed(() => workspaceTheme?.value === 'dark')

const props = defineProps({
  quest: { type: Object, default: null },
  candidates: { type: Array, default: () => [] },
  checkpoints: { type: Array, default: () => [] },
  dailyRelay: { type: Object, default: null },
  routes: { type: Object, default: () => ({ primary_routes: [], alternate_routes: [] }) },
  focusCandidateId: { type: String, default: '' },
})

const emit = defineEmits(['updated', 'locate-candidate', 'promote-memory'])

const EXPORT_FORMATS = [
  { key: 'md', label: '⬇ MD', hint: 'Markdown · 拖入百慕大 shared/', featured: true },
  { key: 'docx', label: '⬇ Word', hint: 'Word (.docx) · 含原生可编辑 OMML 公式', featured: true },
  { key: 'xlsx', label: '⬇ Excel', hint: 'Excel (.xlsx) · 多表+公式+图表', featured: false },
  { key: 'pptx', label: '⬇ PPT', hint: 'PPT (.pptx) · 阶段评审幻灯片', featured: false },
  { key: 'pdf', label: '⬇ PDF', hint: 'PDF (.pdf) · 中文+高清数学排版', featured: false },
  { key: 'json', label: '⬇ JSON', hint: 'JSON (.json) · 机器协议+SHA256', featured: false },
]

const activeDay = ref(1)
const manualMaxDay = ref(1)

const exportCandidateId = ref('')
const targetPlatform = ref('alibaba_bermuda_shared')
const includePitfalls = ref(true)
const includeConsensus = ref(true)
const saveLocalBundle = ref(true)
const includeAtmosphereCsv = ref(true)
const stopDirectives = ref('')
const customQuestion = ref('')
const exportResult = ref(null)
const previewMode = ref('short')
const busyExport = ref(false)
const busyFormat = ref('')

const sourcePlatform = ref('alibaba_bermuda')
const parentCandidateId = ref('')
const queuedFiles = ref([])
const consensusEntries = ref([])
let consUidSeq = 1
const isDragging = ref(false)
const isConsensusDragging = ref(false)
const busyConsensusParse = ref(false)
const importRawText = ref('')
const autoCreateCandidate = ref(true)
const syncConsensusMemories = ref(true)
const importPreview = ref(null)
const importPreviewExpanded = ref(false)
const exportPreviewExpanded = ref(false)
const queuedFilesExpanded = ref(false)
const pasteTextExpanded = ref(false)
const expandedCheckpointIds = ref(new Set())
const busyImport = ref(false)

// Multi-Model AI Red-Team Review & Feedback Auto-Draft State
const selectedPlatformId = ref('')
const reviewRouteId = ref('')
const liveCatalog = ref(null)
const busyRefreshModels = ref(false)
try {
  selectedPlatformId.value = globalThis.localStorage?.getItem('phoenix_review_platform_v2') || ''
  reviewRouteId.value = globalThis.localStorage?.getItem('phoenix_review_route_v2') || ''
} catch { /* ignore */ }
const reviewScope = ref('both')
const reviewReasoningEffort = ref('')
const routeEffortMemory = ref({})
try {
  const savedEff = globalThis.localStorage?.getItem('phoenix_review_effort_by_route_v1')
  if (savedEff) {
    const parsed = JSON.parse(savedEff)
    if (parsed && typeof parsed === 'object') routeEffortMemory.value = parsed
  }
} catch { /* ignore */ }
const reviewExtraHint = ref('')
const busyAiReview = ref(false)
const aiReviewElapsedSec = ref(0)
let aiReviewTimer = null
const aiReviewResult = ref(null)
const aiReviewExpanded = ref(false)

// Pre-Flight Context Readiness Indicator & Bermuda Missing-Path Radar State
const localBermudaDir = ref('')
try {
  localBermudaDir.value = globalThis.localStorage?.getItem('phoenix_local_bermuda_dir_v1') || ''
} catch { /* ignore */ }
const includePendingBranches = ref(true)
const includeLocalWorkspaceFiles = ref(true)
const busyReadiness = ref(false)
const busyOrganize = ref(false)
const readinessData = ref(null)
const organizeResult = ref(null)
const organizeDetailsExpanded = ref(false)
const manualTempTargets = ref({})
const readinessExpanded = ref(false)
const manifestFilesExpanded = ref(false)
const promptPreviewExpanded = ref(false)
let readinessDebounceTimer = null

const organizeHandledList = computed(() => {
  if (!organizeResult.value) return []
  return [
    ...(organizeResult.value.moved || []).map((x) => ({ ...x, _badge: '＋' })),
    ...(organizeResult.value.updated || []).map((x) => ({ ...x, _badge: '↻' })),
    ...(organizeResult.value.deduped || []).map((x) => ({ ...x, _badge: '≡' })),
  ]
})

const hasSelectedManualTargets = computed(() =>
  Object.values(manualTempTargets.value || {}).some((v) => String(v || '').trim().length > 0),
)

const projectedLightLabel = computed(() => {
  const st = organizeResult.value?.projected_readiness?.status
  if (st === 'ready') return '🟢 预检通过 · 可分发'
  if (st === 'warning') {
    const miss = (organizeResult.value?.projected_readiness?.missing_required || []).length
    return miss > 0 ? `🟡 缺必下 (${miss})` : '🟡 有提示'
  }
  if (st === 'blocked') return '🔴 阻断'
  return '🔍 预检中'
})

const READY_FILE_STATUSES = new Set(['ready_local', 'ready_uploaded'])
const manifestRequiredCount = computed(
  () => (readinessData.value?.manifest_files || []).filter((f) => f.priority === 'required').length,
)
const manifestRequiredReadyCount = computed(
  () => (readinessData.value?.manifest_files || []).filter((f) => f.priority === 'required' && READY_FILE_STATUSES.has(f.status)).length,
)
const manifestOptionalCount = computed(
  () => (readinessData.value?.manifest_files || []).filter((f) => f.priority !== 'required').length,
)
const manifestOptionalReadyCount = computed(
  () => (readinessData.value?.manifest_files || []).filter((f) => f.priority !== 'required' && READY_FILE_STATUSES.has(f.status)).length,
)

const readinessLightLabel = computed(() => {
  const st = readinessData.value?.status
  if (st === 'ready') return '🟢 就绪 · 可开审'
  if (st === 'warning') {
    const reqMiss = manifestRequiredCount.value - manifestRequiredReadyCount.value
    return reqMiss > 0 ? `🟡 缺必下 (${reqMiss})` : '🟡 有提示'
  }
  if (st === 'blocked') return '🔴 阻断'
  return '⚪ 待体检'
})

async function organizeTempFiles({ dryRun = true, manualAssignments = null } = {}) {
  if (!props.quest?.quest_id) return
  localError.value = ''
  busyOrganize.value = true
  try {
    const res = await studioApi.organizeExchangeTemp(props.quest.quest_id, {
      day_number: activeDay.value,
      scope: reviewScope.value,
      candidate_id: exportCandidateId.value || null,
      raw_text: importRawText.value,
      consensus_items: activeConsensusPayload.value,
      files: queuedFiles.value.map((f) => ({ filename: f.filename, content_base64: f.content_base64 })),
      extra_instruction: reviewExtraHint.value.trim(),
      local_bermuda_dir: localBermudaDir.value.trim(),
      include_pending_branches: includePendingBranches.value,
      include_local_workspace_files: includeLocalWorkspaceFiles.value,
      manual_assignments: manualAssignments || {},
      dry_run: Boolean(dryRun),
    })
    organizeResult.value = res
    if (res.readiness) {
      readinessData.value = res.readiness
      if (res.readiness.local_bermuda_dir && res.readiness.local_bermuda_dir !== localBermudaDir.value.trim()) {
        localBermudaDir.value = res.readiness.local_bermuda_dir
        try {
          globalThis.localStorage?.setItem('phoenix_local_bermuda_dir_v1', res.readiness.local_bermuda_dir)
        } catch { /* ignore */ }
      }
    }
    const nextMap = {}
    for (const ur of res.unresolved || []) {
      nextMap[ur.filename] = manualTempTargets.value[ur.filename] || ur.candidate_targets?.[0] || ''
    }
    manualTempTargets.value = nextMap
    localNotice.value = res.summary || (dryRun ? 'temp/ 预检完成。' : 'temp/ 分发归位完成，已刷新雷达。')
  } catch (err) {
    localError.value = err?.message || (dryRun ? '扫描预检 temp/ 失败' : '分发归位 temp/ 失败')
  } finally {
    busyOrganize.value = false
  }
}

async function scanTempFiles() {
  await organizeTempFiles({ dryRun: true, manualAssignments: {} })
}

async function confirmDistributeTempFiles() {
  const picked = {}
  for (const [k, v] of Object.entries(manualTempTargets.value || {})) {
    if (String(v || '').trim()) picked[k] = String(v).trim()
  }
  await organizeTempFiles({ dryRun: false, manualAssignments: picked })
}

async function assignUnresolvedTempFile(filename) {
  const target = manualTempTargets.value[filename]
  if (!target) return
  await organizeTempFiles({ dryRun: false, manualAssignments: { [filename]: target } })
}

async function refreshReadinessAndStaging() {
  if (organizeResult.value?.dry_run) {
    await scanTempFiles()
  } else {
    await refreshReadiness()
  }
}

function saveLocalBermudaDirAndRefresh() {
  try {
    globalThis.localStorage?.setItem('phoenix_local_bermuda_dir_v1', localBermudaDir.value.trim())
  } catch { /* ignore */ }
  refreshReadiness()
}

function applyRecommendedFocus() {
  const rec = readinessData.value?.recommended_focus
  if (!rec?.candidate_id) return
  exportCandidateId.value = rec.candidate_id
  localNotice.value = `已将焦点节点切换至最新节点：${rec.name}`
  scheduleReadinessRefresh()
}

async function copyTextQuick(txt, okMsg) {
  if (!txt) return
  try {
    await navigator.clipboard.writeText(txt)
    localNotice.value = okMsg || '已复制到剪贴板。'
  } catch {
    localError.value = '浏览器剪贴板受限，请手动复制。'
  }
}

async function refreshReadiness() {
  if (!props.quest?.quest_id) return
  busyReadiness.value = true
  try {
    const res = await studioApi.checkExchangeReadiness(props.quest.quest_id, {
      day_number: activeDay.value,
      scope: reviewScope.value,
      candidate_id: exportCandidateId.value || null,
      raw_text: importRawText.value,
      consensus_items: activeConsensusPayload.value,
      files: queuedFiles.value.map((f) => ({ filename: f.filename, content_base64: f.content_base64 })),
      extra_instruction: reviewExtraHint.value.trim(),
      local_bermuda_dir: localBermudaDir.value.trim(),
      include_pending_branches: includePendingBranches.value,
      include_local_workspace_files: includeLocalWorkspaceFiles.value,
    })
    readinessData.value = res
    if (res.local_bermuda_dir && res.local_bermuda_dir !== localBermudaDir.value.trim()) {
      localBermudaDir.value = res.local_bermuda_dir
      try {
        globalThis.localStorage?.setItem('phoenix_local_bermuda_dir_v1', res.local_bermuda_dir)
      } catch { /* ignore */ }
    }
  } catch {
    // Non-blocking diagnostic check
  } finally {
    busyReadiness.value = false
  }
}

function scheduleReadinessRefresh() {
  if (readinessDebounceTimer) clearTimeout(readinessDebounceTimer)
  readinessDebounceTimer = setTimeout(() => {
    refreshReadiness()
  }, 260)
}

watch(
  () => [
    props.quest?.quest_id,
    activeDay.value,
    reviewScope.value,
    exportCandidateId.value,
    queuedFiles.value.length,
    consensusEntries.value.length,
    (props.checkpoints || []).length,
  ],
  ([qid]) => {
    if (qid) scheduleReadinessRefresh()
  },
  { immediate: true },
)

function synthesizePlatformsFromLegacyRoutes(routesObj) {
  const seen = new Set()
  const merged = [
    ...(routesObj?.primary_routes || []),
    ...(routesObj?.alternate_routes || []),
  ]
  const buckets = new Map()
  const ensureBucket = (pid, label, shortLabel, authMode) => {
    if (!buckets.has(pid)) {
      buckets.set(pid, {
        platform_id: pid,
        label,
        short_label: shortLabel,
        auth_mode: authMode,
        available: true,
        status_text: '',
        models: [],
      })
    }
    return buckets.get(pid)
  }
  for (const rt of merged) {
    if (!rt?.route_id || seen.has(rt.route_id)) continue
    seen.add(rt.route_id)
    if (!rt.enabled && rt.dispatch_mode !== 'manual_handoff') continue
    const rid = String(rt.route_id || '').toLowerCase()
    const runner = String(rt.runner || '').toLowerCase()
    const prov = String(rt.provider || '').toLowerCase()
    let b
    if (rt.dispatch_mode === 'manual_handoff' || runner === 'manual_handoff') {
      b = ensureBucket('antigravity_manual', 'Antigravity（人工接手）', 'Antigravity (人工)', 'manual_handoff')
    } else if (runner === 'codex_exec' || rid.startsWith('codex')) {
      b = ensureBucket('codex', 'Codex (OpenAI GPT)', 'Codex (GPT)', 'native_cli_auth')
    } else if (runner === 'qwen_headless' || prov.includes('bailian') || rid.startsWith('qwen-') || rid.startsWith('bailian-')) {
      b = ensureBucket('bailian_token_plan', '阿里云百炼 Token Plan（统一 API Key）', '阿里云百炼 Token Plan', 'unified_api_key')
    } else {
      b = ensureBucket('deepseek_official', 'DeepSeek 官方', 'DeepSeek 官方', 'native_cli_or_api_key')
    }
    b.models.push({
      ...rt,
      platform_id: b.platform_id,
      display_model: rt.display_model || rt.label || rt.route_id,
    })
  }
  const out = []
  for (const b of buckets.values()) {
    if (!b.models.length) continue
    b.status_text = `${b.models.length} 个可用`
    b.default_route_id = b.models[0].route_id
    out.push(b)
  }
  return out
}

const availablePlatforms = computed(() => {
  const fromLive = liveCatalog.value?.platforms
  if (Array.isArray(fromLive) && fromLive.length) {
    return fromLive.filter((p) => p?.available !== false && (p.models || []).length > 0)
  }
  const fromProps = props.routes?.platforms
  if (Array.isArray(fromProps) && fromProps.length) {
    return fromProps.filter((p) => p?.available !== false && (p.models || []).length > 0)
  }
  return synthesizePlatformsFromLegacyRoutes(props.routes)
})

const selectableReviewRoutes = computed(() => {
  const seen = new Set()
  const flat = []
  for (const plat of availablePlatforms.value) {
    for (const m of plat.models || []) {
      if (!m?.route_id || seen.has(m.route_id)) continue
      seen.add(m.route_id)
      flat.push(m)
    }
  }
  return flat
})

const selectedPlatform = computed(
  () => availablePlatforms.value.find((p) => p.platform_id === selectedPlatformId.value) || availablePlatforms.value[0] || null,
)

const activePlatformModels = computed(() => selectedPlatform.value?.models || [])

const liveModelsMetaSummary = computed(() => {
  const meta = liveCatalog.value || props.routes?.live_catalog_meta
  if (!meta) return ''
  const total = Number(meta.total_available || selectableReviewRoutes.value.length || 0)
  if (!total) return ''
  const liveTag = meta.allow_network ? '实时' : '本机缓存'
  return `${liveTag} · 共 ${total} 个可用`
})

const liveModelsMetaTooltip = computed(() => {
  const meta = liveCatalog.value || props.routes?.live_catalog_meta
  if (!meta) return '并发刷新 Codex / 阿里云百炼 Token Plan / DeepSeek / 本地 Ollama 当前可用模型（0 Token）'
  const sec = meta.elapsed_ms != null ? `${(meta.elapsed_ms / 1000).toFixed(1)}s` : ''
  return `上次刷新：${meta.refreshed_at || '刚刚'}（${meta.platform_count || availablePlatforms.value.length} 平台 · ${meta.total_available || selectableReviewRoutes.value.length} 个可用${sec ? ` · ${sec}` : ''} · 0 Token）`
})

function persistSelectedRoute() {
  try {
    if (selectedPlatformId.value) {
      globalThis.localStorage?.setItem('phoenix_review_platform_v2', selectedPlatformId.value)
    }
    if (reviewRouteId.value) {
      globalThis.localStorage?.setItem('phoenix_review_route_v2', reviewRouteId.value)
    }
  } catch { /* ignore */ }
}

function onPlatformChange() {
  const plat = availablePlatforms.value.find((p) => p.platform_id === selectedPlatformId.value)
  if (plat && (plat.models || []).length) {
    if (!plat.models.some((m) => m.route_id === reviewRouteId.value)) {
      reviewRouteId.value = plat.default_route_id || plat.models[0].route_id
    }
  }
  persistSelectedRoute()
}

async function refreshLiveModels({ force = false } = {}) {
  if (busyRefreshModels.value) return
  if (typeof studioApi?.refreshModels !== 'function' || typeof studioApi?.liveModels !== 'function') return
  busyRefreshModels.value = true
  if (force) localError.value = ''
  try {
    const res = force
      ? await studioApi.refreshModels()
      : await studioApi.liveModels({ refresh: false, allowNetwork: true })
    if (res && Array.isArray(res.platforms) && res.platforms.length) {
      liveCatalog.value = res
      if (force) {
        const sec = res.elapsed_ms != null ? `${(res.elapsed_ms / 1000).toFixed(1)}s` : ''
        localNotice.value = `已实时刷新 ${res.platform_count || res.platforms.length} 个平台、${res.total_available || 0} 个当前可用模型（${sec ? `${sec} · ` : ''}0 Token）。`
      }
    }
  } catch (err) {
    if (force) {
      localError.value = err?.message || '刷新可用模型失败'
    }
  } finally {
    busyRefreshModels.value = false
  }
}

watch(
  availablePlatforms,
  (plats) => {
    if (!plats.length) return
    // If current reviewRouteId already belongs to one of the available platforms, align selectedPlatformId to it
    if (reviewRouteId.value) {
      const owner = plats.find((p) => (p.models || []).some((m) => m.route_id === reviewRouteId.value))
      if (owner) {
        selectedPlatformId.value = owner.platform_id
        return
      }
    }
    // Otherwise keep selectedPlatformId if valid, or pick the first platform (Codex with GPT-6.3-Astra first)
    const curPlat = plats.find((p) => p.platform_id === selectedPlatformId.value) || plats[0]
    selectedPlatformId.value = curPlat.platform_id
    const models = curPlat.models || []
    if (models.length && !models.some((m) => m.route_id === reviewRouteId.value)) {
      reviewRouteId.value = curPlat.default_route_id || models[0].route_id
    }
  },
  { immediate: true },
)

onMounted(() => {
  // Non-blocking background live discovery so newly launched models (e.g. glm-5.4 / gpt-6.3-astra) appear automatically
  refreshLiveModels({ force: false })
})

const selectedReviewRoute = computed(
  () => selectableReviewRoutes.value.find((r) => r.route_id === reviewRouteId.value) || activePlatformModels.value[0] || null,
)

const reviewEffortControlLabel = computed(() => {
  const mode = selectedReviewRoute.value?.reasoning_capabilities?.mode
  if (mode === 'toggle' || mode === 'toggle_locked') return '思考模式'
  return '推理力度'
})

const reviewEffortModeTag = computed(() => {
  const mode = selectedReviewRoute.value?.reasoning_capabilities?.mode
  if (mode === 'prompt_guidance') return '提示词'
  if (mode === 'toggle_locked') return '常开'
  return ''
})

const reviewEffortOptions = computed(() => {
  const caps = selectedReviewRoute.value?.reasoning_capabilities
  if (caps?.supported === false) return []
  const opts = Array.isArray(caps?.options) ? caps.options : []
  if (opts.length) return opts
  // Graceful fallback if an older route payload omits reasoning_capabilities
  return [
    { value: 'low', label: 'Low', zh: '低', timeout_seconds: 120 },
    { value: 'high', label: 'High', zh: '高', timeout_seconds: 240 },
    { value: 'xhigh', label: 'Extra High', zh: '极高', timeout_seconds: 300 },
  ]
})

const selectedEffortMeta = computed(
  () => reviewEffortOptions.value.find((o) => o.value === reviewReasoningEffort.value) || reviewEffortOptions.value[reviewEffortOptions.value.length - 1] || null,
)

function selectReviewEffort(effortVal) {
  reviewReasoningEffort.value = effortVal
  const rid = reviewRouteId.value
  if (rid) {
    routeEffortMemory.value = { ...routeEffortMemory.value, [rid]: effortVal }
    try {
      globalThis.localStorage?.setItem('phoenix_review_effort_by_route_v1', JSON.stringify(routeEffortMemory.value))
    } catch { /* ignore */ }
  }
}

watch(
  [selectedReviewRoute, reviewEffortOptions],
  ([rt, opts]) => {
    if (!rt || !opts.length) {
      reviewReasoningEffort.value = ''
      return
    }
    const allowed = opts.map((o) => o.value)
    const remembered = routeEffortMemory.value[rt.route_id]
    if (remembered && allowed.includes(remembered)) {
      reviewReasoningEffort.value = remembered
      return
    }
    const cur = reviewReasoningEffort.value
    if (cur && allowed.includes(cur)) return
    // Smooth nearest-tier fallback when switching between models with different ladders
    const fallbackChain = {
      persistent: ['persistent', 'ultra', 'xhigh', 'max', 'high', 'on', 'low'],
      ultra: ['ultra', 'xhigh', 'max', 'high', 'on', 'low'],
      xhigh: ['xhigh', 'max', 'high', 'on', 'medium', 'low'],
      max: ['max', 'xhigh', 'high', 'on', 'medium', 'low'],
      high: ['high', 'xhigh', 'max', 'on', 'medium', 'low'],
      medium: ['medium', 'high', 'on', 'low'],
      low: ['low', 'medium', 'high', 'off', 'on'],
      on: ['on', 'xhigh', 'max', 'high'],
      off: ['off', 'low', 'medium'],
    }
    const chain = fallbackChain[cur] || []
    const nearest = chain.find((c) => allowed.includes(c))
    const def = rt.reasoning_capabilities?.default_effort
    reviewReasoningEffort.value = nearest || (def && allowed.includes(def) ? def : allowed[allowed.length - 1])
  },
  { immediate: true },
)

const reviewRouteStatusText = computed(() => {
  const rt = selectedReviewRoute.value
  if (!rt) return ''
  if (rt.dispatch_mode === 'manual_handoff') return '人工接手提示词'
  if (rt.is_new) return '★ 新上线 · 自动派发'
  return rt.verification_valid ? '✓ 实时可用' : '○ 自动派发'
})

const reviewRouteBadgeClass = computed(() => {
  const rt = selectedReviewRoute.value
  if (!rt) return ''
  if (rt.dispatch_mode === 'manual_handoff') return 'is-manual'
  return rt.verification_valid ? 'is-verified' : 'is-ready'
})

function formatPlatformOption(plat) {
  if (!plat) return ''
  const name = plat.short_label || plat.label || plat.platform_id
  const count = (plat.models || []).length
  return `${name} (${count})`
}

function formatPlatformModelOption(rt) {
  if (!rt) return ''
  const disp = rt.display_model || rt.model_id || rt.label || rt.route_id
  if (rt.dispatch_mode === 'manual_handoff') return `✎ ${disp}`
  if (rt.is_new) return `★ ${disp}（新）`
  return `✓ ${disp}`
}

function severityLabel(sev) {
  return { critical: '高危漏洞', warning: '警惕隐患', info: '提示建议' }[sev] || '警惕'
}

function trustLabel(tl) {
  return { verified: '已证实', conditional: '有条件成立', disputed: '存疑待核', falsified: '已证伪' }[tl] || '有条件'
}

function stopAiReviewTimer() {
  if (aiReviewTimer) {
    clearInterval(aiReviewTimer)
    aiReviewTimer = null
  }
}

onBeforeUnmount(() => {
  stopAiReviewTimer()
  if (readinessDebounceTimer) clearTimeout(readinessDebounceTimer)
})

function applyAiReviewToForm() {
  const rev = aiReviewResult.value?.review
  if (!rev) return
  if (rev.stop_directives_text) {
    stopDirectives.value = rev.stop_directives_text
  }
  if (rev.target_question) {
    customQuestion.value = rev.target_question
  }
  localNotice.value = '已将模型红队审阅产出的 STOP 剪枝令与 TARGET 靶点回填到右侧导出表单，可直接微调并导出 6 格式指令包。'
}

async function runExchangeAiReview() {
  if (!props.quest || !reviewRouteId.value) return
  localError.value = ''
  localNotice.value = ''
  busyAiReview.value = true
  aiReviewElapsedSec.value = 0
  stopAiReviewTimer()
  aiReviewTimer = setInterval(() => {
    aiReviewElapsedSec.value += 1
  }, 1000)
  try {
    const effTimeoutSec = Number(selectedEffortMeta.value?.timeout_seconds || 240)
    const res = await studioApi.aiReviewExchange(
      props.quest.quest_id,
      {
        route_id: reviewRouteId.value,
        day_number: activeDay.value,
        scope: reviewScope.value,
        candidate_id: exportCandidateId.value || null,
        raw_text: importRawText.value,
        consensus_items: activeConsensusPayload.value,
        files: queuedFiles.value.map((f) => ({ filename: f.filename, content_base64: f.content_base64 })),
        extra_instruction: reviewExtraHint.value.trim(),
        local_bermuda_dir: localBermudaDir.value.trim(),
        include_pending_branches: includePendingBranches.value,
        include_local_workspace_files: includeLocalWorkspaceFiles.value,
        reasoning_effort: reviewReasoningEffort.value || null,
        timeout_seconds: effTimeoutSec,
      },
      { timeoutMs: Math.max(180000, (effTimeoutSec + 60) * 1000) },
    )
    aiReviewResult.value = res
    if (res.readiness) {
      readinessData.value = { ...(readinessData.value || {}), ...res.readiness }
    }
    if (res.auto_temp_organize?.processed_count > 0) {
      organizeResult.value = null
    }
    aiReviewExpanded.value = true
    const autoOrgNote = res.auto_temp_organize?.processed_count
      ? `（已先自动将 temp/ 中 ${res.auto_temp_organize.processed_count} 份文件移出归位并清空 temp/）`
      : ''
    if (res.mode === 'manual_packet') {
      localNotice.value = `已为 ${res.route?.route_label || '人工路线'} 生成完整红队审阅提示词包（共 ${res.context_stats?.prompt_chars || 0} 字）${autoOrgNote}，点击下方复制按钮即可发往该模型。`
    } else {
      applyAiReviewToForm()
      const fCount = (res.review?.redteam_findings || []).length
      const cCount = (res.review?.consensus_comprehension || []).length
      localNotice.value = `${res.route?.route_label || '指定模型'} 红队审阅完成（${res.route?.elapsed_seconds ?? 0}s）：解读 ${cCount} 条共识、捕获 ${fCount} 项红队质疑${autoOrgNote}，已自动填好下方 STOP / TARGET 草稿！`
    }
  } catch (err) {
    localError.value = err?.message || '调用指定模型进行红队审阅失败'
  } finally {
    busyAiReview.value = false
    stopAiReviewTimer()
  }
}

async function copyManualReviewPrompt() {
  const txt = aiReviewResult.value?.manual_prompt
  if (!txt) return
  try {
    await navigator.clipboard.writeText(txt)
    localNotice.value = '完整红队审阅提示词已复制到剪贴板。'
  } catch {
    localError.value = '浏览器剪贴板受限，请直接手动选中复制。'
  }
}

async function copyAiReviewRaw() {
  const txt = aiReviewResult.value?.review?.raw_response
  if (!txt) return
  try {
    await navigator.clipboard.writeText(txt)
    localNotice.value = '模型红队审阅完整原文已复制到剪贴板。'
  } catch {
    localError.value = '浏览器剪贴板受限，请直接手动选中复制。'
  }
}

function promoteAiReviewToMemory() {
  const rev = aiReviewResult.value?.review
  if (!rev) return
  const modelLabel = aiReviewResult.value?.route?.route_label || '指定模型'
  const findingsText = (rev.redteam_findings || [])
    .slice(0, 6)
    .map((f) => `[${severityLabel(f.severity)}] ${f.title}${f.affected_metric ? ` (${f.affected_metric})` : ''}：${f.detail}`)
    .join('\n')
  emit('promote-memory', {
    title: `Day ${activeDay.value} 红队审阅（${modelLabel}）`,
    summary: `${rev.executive_summary || ''}${findingsText ? `\n\n${findingsText}` : ''}`.trim(),
    verdict_state: (rev.redteam_findings || []).some((f) => f.severity === 'critical') ? 'DISPUTED' : 'CONFIRMED',
    checkpoint_id: aiReviewResult.value?.route?.receipt_id || '',
  })
}

function shortLabel(raw, maxLen = 40) {
  const s = String(raw || '').trim()
  return s.length > maxLen ? `${s.slice(0, maxLen - 1)}…` : s
}

function consensusStatusLabel(hint) {
  const map = {
    GO: '● 鲜活突破',
    NO_EFFECT: '× 枯萎末梢',
    REOPEN: '↻ 重激活',
    PENDING: '推进中',
    auto: '自动识别',
  }
  return map[hint] || map[String(hint || '').toUpperCase()] || '自动识别'
}

const allConsensusExpanded = computed(
  () => consensusEntries.value.length > 0 && consensusEntries.value.every((it) => Boolean(it.expanded)),
)

function toggleAllConsensusExpanded() {
  const next = !allConsensusExpanded.value
  for (const it of consensusEntries.value) {
    it.expanded = next
  }
}

function isCheckpointExpanded(cpId) {
  return expandedCheckpointIds.value.has(cpId)
}

function toggleCheckpointExpanded(cpId) {
  const next = new Set(expandedCheckpointIds.value)
  if (next.has(cpId)) next.delete(cpId)
  else next.add(cpId)
  expandedCheckpointIds.value = next
}

const allCheckpointsExpanded = computed(
  () => filteredCheckpoints.value.length > 0 && filteredCheckpoints.value.every((c) => expandedCheckpointIds.value.has(c.checkpoint_id)),
)

function toggleAllCheckpointsExpanded() {
  if (allCheckpointsExpanded.value) {
    expandedCheckpointIds.value = new Set()
  } else {
    expandedCheckpointIds.value = new Set(filteredCheckpoints.value.map((c) => c.checkpoint_id))
  }
}

function addConsensusEntry() {
  const n = consensusEntries.value.length + 1
  consensusEntries.value.push({
    uid: `ce_${consUidSeq++}`,
    tag: `#${n}`,
    title: '',
    card_type: '',
    node_ref: '',
    trunk_label: '',
    round_index: Math.max(1, activeDay.value),
    status_hint: 'auto',
    source_filename: '',
    source_format: '',
    assumptions_count: 0,
    equations_count: 0,
    image_meta: null,
    previewDataUrl: '',
    expanded: true,
    text: '',
  })
}

function clearConsensusEntries() {
  consensusEntries.value = []
  importPreview.value = null
}

function removeConsensusEntry(idx) {
  consensusEntries.value.splice(idx, 1)
  importPreview.value = null
}

const activeConsensusPayload = computed(() =>
  consensusEntries.value
    .filter((it) => String(it.text || '').trim().length > 0)
    .map((it) => ({
      tag: String(it.tag || '').trim(),
      title: String(it.title || '').trim(),
      card_type: String(it.card_type || '').trim(),
      node_ref: String(it.node_ref || '').trim(),
      trunk_label: String(it.trunk_label || '').trim(),
      round_index: Math.max(1, Number(it.round_index || 1)),
      status_hint: it.status_hint || 'auto',
      source_filename: String(it.source_filename || '').trim(),
      source_format: String(it.source_format || '').trim(),
      text: String(it.text || '').trim(),
    })),
)

const dayFilter = ref('active')
const dirFilter = ref('all')
const localError = ref('')
const localNotice = ref('')

const maxKnownDay = computed(() => {
  const fromRelay = Number(props.dailyRelay?.current_day || 1)
  return Math.max(1, fromRelay, manualMaxDay.value)
})

const dayButtons = computed(() => {
  const byNum = new Map()
  for (const d of props.dailyRelay?.days || []) {
    byNum.set(Number(d.day_number), d)
  }
  const out = []
  for (let i = 1; i <= maxKnownDay.value; i++) {
    out.push(
      byNum.get(i) || {
        day_number: i,
        inbound_count: 0,
        outbound_count: 0,
        equation_count: 0,
        drift_count: 0,
      },
    )
  }
  return out
})

const hasInboundPayload = computed(
  () => queuedFiles.value.length > 0 || importRawText.value.trim().length > 0 || activeConsensusPayload.value.length > 0,
)

watch(
  () => props.dailyRelay?.current_day,
  (val) => {
    const n = Number(val || 1)
    if (n > manualMaxDay.value) {
      manualMaxDay.value = n
      activeDay.value = n
    }
  },
  { immediate: true },
)

watch(
  () => props.focusCandidateId,
  (val) => {
    if (val) {
      exportCandidateId.value = val
      parentCandidateId.value = val
    }
  },
  { immediate: true },
)

watch(
  () => props.quest?.quest_id,
  () => {
    exportResult.value = null
    importPreview.value = null
    queuedFiles.value = []
    localError.value = ''
    localNotice.value = ''
    activeDay.value = Number(props.dailyRelay?.current_day || 1)
    manualMaxDay.value = activeDay.value
  },
)

const filteredCheckpoints = computed(() => {
  return props.checkpoints.filter((c) => {
    if (dirFilter.value !== 'all' && c.direction !== dirFilter.value) return false
    if (dayFilter.value === 'active' && Number(c.day_number || 1) !== activeDay.value) return false
    return true
  })
})

function advanceNextDay() {
  const next = maxKnownDay.value + 1
  manualMaxDay.value = next
  activeDay.value = next
  localNotice.value = `已切换至 Day ${next} 交接槽位，可直接导回百慕大今日产出或生成明日校正包。`
}

function verdictShortLabel(state) {
  const map = {
    CONFIRMED: '双证一致',
    THEORY_FALSIFIED: '理论未过实证',
    EMPIRICAL_UNEXPLAINED: '经验缺机理',
    DEFINITION_DRIFT: '口径漂移',
    PENDING_VERIFICATION: '待逆向实证',
  }
  return map[state] || state || '待互证'
}

function mathStatusLabel(st) {
  const map = {
    VERIFIED_ON_BOUNDS: '✓ 硬边界成立',
    NUMERIC_CONSISTENCY_OK: '✓ 数值自洽',
    COUNTEREXAMPLE_FOUND: '✕ 捕获反例',
    DEFINITION_SYMBOL_DRIFT: '⚠ 口径漂移',
    SYMBOLIC_ONLY: '∑ 符号已解析',
  }
  return map[st] || '∑ 符号已解析'
}

function fmtBytes(n) {
  const b = Number(n || 0)
  if (b < 1024) return `${b} B`
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`
  return `${(b / (1024 * 1024)).toFixed(2)} MB`
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const result = String(reader.result || '')
      const comma = result.indexOf(',')
      resolve(comma >= 0 ? result.slice(comma + 1) : result)
    }
    reader.onerror = () => reject(new Error(`读取文件 ${file.name} 失败`))
    reader.readAsDataURL(file)
  })
}

async function enqueueFileList(fileList) {
  localError.value = ''
  const arr = Array.from(fileList || [])
  for (const file of arr) {
    if (queuedFiles.value.length >= 24) break
    try {
      const b64 = await fileToBase64(file)
      queuedFiles.value.push({
        filename: file.name,
        sizeBytes: file.size,
        content_base64: b64,
      })
    } catch (err) {
      localError.value = err?.message || '文件读取失败'
    }
  }
  importPreview.value = null
}

function fileToDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result || ''))
    reader.onerror = () => reject(new Error(`读取文件 ${file.name} 失败`))
    reader.readAsDataURL(file)
  })
}

async function ingestConsensusFileList(fileList) {
  if (!props.quest) return
  const arr = Array.from(fileList || []).slice(0, 24)
  if (!arr.length) return
  localError.value = ''
  localNotice.value = ''
  busyConsensusParse.value = true
  try {
    const payloadFiles = []
    const thumbByName = new Map()
    for (const file of arr) {
      const dataUrl = await fileToDataUrl(file)
      const comma = dataUrl.indexOf(',')
      const b64 = comma >= 0 ? dataUrl.slice(comma + 1) : dataUrl
      payloadFiles.push({ filename: file.name, content_base64: b64 })
      if (/\.(png|jpe?g)$/i.test(file.name) || String(file.type || '').startsWith('image/')) {
        thumbByName.set(file.name, dataUrl)
      }
    }
    const res = await studioApi.parseConsensusFiles(props.quest.quest_id, {
      files: payloadFiles,
      day_number: activeDay.value,
    })
    const items = Array.isArray(res?.items) ? res.items : []
    for (const card of items) {
      consensusEntries.value.push({
        uid: `ce_${consUidSeq++}`,
        tag: card.tag || `#${consensusEntries.value.length + 1}`,
        title: card.title || '',
        card_type: card.card_type || '',
        node_ref: card.node_ref || '',
        trunk_label: card.trunk_label || '',
        round_index: Math.max(1, Number(card.round_index || activeDay.value || 1)),
        status_hint: card.status_hint || card.verdict_hint || 'auto',
        source_filename: card.source_filename || '',
        source_format: card.source_format || '',
        assumptions_count: (card.assumptions || []).length,
        equations_count: Number(card.equations_count || 0),
        image_meta: card.image_meta || null,
        previewDataUrl: thumbByName.get(card.source_filename || '') || '',
        expanded: false,
        text: card.text || card.raw_text || '',
      })
    }
    importPreview.value = null
    importPreviewExpanded.value = false
    localNotice.value = `已从 ${res.total_files || payloadFiles.length} 份文件自动拆分为 ${items.length} 条独立共识（默认折叠，点击单条可展开微调），确认后入库同步至 Phoenix 共识池与画布。`
  } catch (err) {
    localError.value = err?.message || '解析并拆分百慕大共识文件失败'
  } finally {
    busyConsensusParse.value = false
  }
}

function onConsensusFilesPicked(ev) {
  ingestConsensusFileList(ev.target?.files)
  if (ev.target) ev.target.value = ''
}

function onDropConsensusFiles(ev) {
  isConsensusDragging.value = false
  ingestConsensusFileList(ev.dataTransfer?.files)
}

function onFilesPicked(ev) {
  enqueueFileList(ev.target?.files)
  if (ev.target) ev.target.value = ''
}

function onDropFiles(ev) {
  isDragging.value = false
  enqueueFileList(ev.dataTransfer?.files)
}

function removeQueuedFile(idx) {
  queuedFiles.value.splice(idx, 1)
  importPreview.value = null
}

async function previewImport() {
  if (!props.quest || !hasInboundPayload.value) return
  localError.value = ''
  busyImport.value = true
  try {
    const res = await studioApi.previewExchangeUpload(props.quest.quest_id, {
      files: queuedFiles.value.map((f) => ({ filename: f.filename, content_base64: f.content_base64 })),
      raw_text: importRawText.value,
      consensus_items: activeConsensusPayload.value,
      source_platform: sourcePlatform.value,
      day_number: activeDay.value,
    })
    importPreview.value = res.parsed || null
    importPreviewExpanded.value = false
    const cCards = (res.parsed?.bermuda_signals?.consensus_cards || []).length
    localNotice.value = `解析完成（默认折叠，点下方解析预览栏展开）：识别 ${(res.parsed?.equations || []).length} 个数学表达式、${(res.parsed?.tables || []).length} 张数据表${cCards ? `、${cCards} 条百慕大共识卡片` : ''}、${(res.parsed?.extracted_proposals || []).length} 个可执行 Spec。`
  } catch (err) {
    localError.value = err?.message || '解析多格式文档失败'
  } finally {
    busyImport.value = false
  }
}

async function confirmImport() {
  if (!props.quest || !hasInboundPayload.value) return
  localError.value = ''
  localNotice.value = ''
  busyImport.value = true
  try {
    const res = await studioApi.importExchangeUpload(props.quest.quest_id, {
      files: queuedFiles.value.map((f) => ({ filename: f.filename, content_base64: f.content_base64 })),
      raw_text: importRawText.value,
      consensus_items: activeConsensusPayload.value,
      source_platform: sourcePlatform.value,
      day_number: activeDay.value,
      parent_candidate_id: parentCandidateId.value,
      auto_create_candidate: autoCreateCandidate.value,
      auto_verify: autoCreateCandidate.value,
      sync_consensus_memories: syncConsensusMemories.value,
    })
    const createdN = (res.created_candidates || []).length + (res.consensus_candidates || []).length
    const memN = (res.consensus_memories || []).length
    const eqN = (res.checkpoint?.equations || []).length
    localNotice.value = `Day ${activeDay.value} 导回成功：已记录 ${eqN} 个数学表达式${memN ? `，已拆分写入 ${memN} 条 Phoenix 共识（❖ 共识与禁区）` : ''}${createdN ? `，并向双端画布生长 ${createdN} 个节点` : ''}。`
    importRawText.value = ''
    queuedFiles.value = []
    consensusEntries.value = []
    importPreview.value = null
    emit('updated')
  } catch (err) {
    localError.value = err?.message || '导回入库失败'
  } finally {
    busyImport.value = false
  }
}

async function generateExport() {
  if (!props.quest) return
  localError.value = ''
  localNotice.value = ''
  busyExport.value = true
  try {
    const res = await studioApi.exportExchange(props.quest.quest_id, {
      candidate_id: exportCandidateId.value || null,
      target_platform: targetPlatform.value,
      include_pitfalls: includePitfalls.value,
      include_consensus: includeConsensus.value,
      stop_directives: stopDirectives.value.trim(),
      custom_question: customQuestion.value.trim(),
      day_number: activeDay.value,
      persist: true,
      save_to_local_dir: saveLocalBundle.value,
      local_bermuda_dir: localBermudaDir.value.trim(),
      include_atmosphere_csv: includeAtmosphereCsv.value,
      include_zip: false,
    })
    exportResult.value = res
    exportPreviewExpanded.value = false
    previewMode.value = res.bermuda_short_prompt ? 'short' : 'rendered'
    const fileCnt = (res.bundle_files || []).length
    localNotice.value = res.local_bundle_dir
      ? `已落盘 ${fileCnt} 份文件 + ${res.zip_filename || 'ZIP'} 至 ${res.local_bundle_dir}（提示词已写明完整 ZIP 文件名）。`
      : `已生成 Day ${activeDay.value + 1} 短引导单与完整归档简报。`
    emit('updated')
  } catch (err) {
    localError.value = err?.message || '生成导出简报失败'
  } finally {
    busyExport.value = false
  }
}

async function downloadBundleZip() {
  if (!props.quest) return
  localError.value = ''
  localNotice.value = ''
  busyFormat.value = 'zip'
  try {
    const res = await studioApi.exportExchangeBundle(props.quest.quest_id, {
      candidate_id: exportCandidateId.value || null,
      target_platform: targetPlatform.value,
      include_pitfalls: includePitfalls.value,
      include_consensus: includeConsensus.value,
      stop_directives: stopDirectives.value.trim(),
      custom_question: customQuestion.value.trim(),
      day_number: activeDay.value,
      persist: !exportResult.value,
      save_to_local_dir: true,
      local_bermuda_dir: localBermudaDir.value.trim(),
      include_atmosphere_csv: includeAtmosphereCsv.value,
      include_zip: true,
    })
    exportResult.value = res
    if (res.zip_base64 && res.zip_filename) {
      triggerBase64Download(res.zip_base64, res.zip_filename, 'application/zip')
    }
    const fileCnt = (res.bundle_files || []).length
    localNotice.value = `已打包下载 ${res.zip_filename}（内含 ${fileCnt} 份 MD/TXT/JSON/CSV 证据文件）${res.local_bundle_dir ? `，并同步写入 ${res.local_bundle_dir}` : ''}。`
    emit('updated')
  } catch (err) {
    localError.value = err?.message || '打包 ZIP 交付包失败'
  } finally {
    busyFormat.value = ''
  }
}

function triggerBase64Download(b64, filename, mimeType) {
  const binStr = atob(b64)
  const bytes = new Uint8Array(binStr.length)
  for (let i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i)
  const blob = new Blob([bytes], { type: mimeType || 'application/octet-stream' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

async function downloadFormattedExport(fmt) {
  if (!props.quest) return
  localError.value = ''
  localNotice.value = ''
  busyFormat.value = fmt
  try {
    const res = await studioApi.exportExchangeFile(props.quest.quest_id, {
      format: fmt,
      candidate_id: exportCandidateId.value || null,
      target_platform: targetPlatform.value,
      include_pitfalls: includePitfalls.value,
      include_consensus: includeConsensus.value,
      stop_directives: stopDirectives.value.trim(),
      custom_question: customQuestion.value.trim(),
      day_number: activeDay.value,
      persist: !exportResult.value,
    })
    exportResult.value = {
      ...(exportResult.value || {}),
      markdown: res.markdown || exportResult.value?.markdown || '',
      bermuda_short_prompt: res.bermuda_short_prompt || exportResult.value?.bermuda_short_prompt || '',
      filename_md: res.filename,
      content_sha256: res.sha256,
    }
    triggerBase64Download(res.content_base64, res.filename, res.mime_type)
    localNotice.value = `已导出 ${res.filename}（${fmtBytes(res.size_bytes)} · SHA ${String(res.sha256 || '').slice(0, 10)}）。`
    emit('updated')
  } catch (err) {
    localError.value = err?.message || `导出 .${fmt} 失败`
  } finally {
    busyFormat.value = ''
  }
}

async function copyActiveExport() {
  const txt = previewMode.value === 'short' && exportResult.value?.bermuda_short_prompt
    ? exportResult.value.bermuda_short_prompt
    : exportResult.value?.markdown
  if (!txt) return
  try {
    await navigator.clipboard.writeText(txt)
    localNotice.value = previewMode.value === 'short'
      ? '《百慕大次日短引导单》已复制到剪贴板，可直接粘贴至百慕大底部对话框。'
      : 'Markdown 完整互证简报已复制到剪贴板。'
  } catch {
    localError.value = '剪贴板权限受限，请直接点击「⬇ Markdown (.md)」下载。'
  }
}

async function changeVerdict(checkpointId, verdictState) {
  if (!props.quest) return
  localError.value = ''
  try {
    await studioApi.updateExchangeVerdict(props.quest.quest_id, checkpointId, {
      verdict_state: verdictState,
    })
    localNotice.value = `互证状态已更新为「${verdictShortLabel(verdictState)}」。`
    emit('updated')
  } catch (err) {
    localError.value = err?.message || '更新互证状态失败'
  }
}

function promoteToMemory(cp) {
  const isPitfall = cp.verdict_state === 'THEORY_FALSIFIED' || cp.verdict_state === 'DEFINITION_DRIFT'
  emit('promote-memory', {
    kind: isPitfall ? 'pitfall' : 'confirmed',
    title: `[Day ${cp.day_number || 1}·${verdictShortLabel(cp.verdict_state)}] ${cp.title || '跨平台节点结论'}`,
    summary: cp.summary || (cp.claims || []).join('；') || '跨平台节点互证记录',
    conclusion: `来源：${cp.source_platform} → ${cp.target_platform}（SHA ${(cp.content_sha256 || '').slice(0, 10)}）`,
  })
}
</script>

<style scoped>
.xch {
  --x-surface: #ffffff;
  --x-surface-alt: #f8fafc;
  --x-border: #e2e8f0;
  --x-border-strong: #cbd5e1;
  --x-ink: #0f172a;
  --x-muted: #475569;
  --x-subtle: #64748b;
  --x-accent: #0284c7;
  --x-accent-soft: rgba(2, 132, 199, 0.1);
  --x-go: #059669;
  --x-go-soft: rgba(5, 150, 105, 0.12);
  --x-bad: #e11d48;
  --x-bad-soft: rgba(225, 29, 72, 0.1);
  --x-ex: #7c3aed;
  --x-ex-soft: rgba(124, 58, 237, 0.1);
  --x-warn: #d97706;
  --x-warn-soft: rgba(217, 119, 6, 0.12);
  padding: 22px 26px 44px;
  width: 100%;
  max-width: 1400px;
  min-width: 0;
  box-sizing: border-box;
  margin: 0 auto;
  color: var(--x-ink);
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.xch.is-dark {
  --x-surface: #0f1726;
  --x-surface-alt: #131d31;
  --x-border: rgba(148, 163, 184, 0.18);
  --x-border-strong: rgba(148, 163, 184, 0.34);
  --x-ink: #e8eef8;
  --x-muted: #9fb0c8;
  --x-subtle: #788ba6;
  --x-accent: #38bdf8;
  --x-accent-soft: rgba(56, 189, 248, 0.16);
  --x-go: #10b981;
  --x-go-soft: rgba(16, 185, 129, 0.16);
  --x-bad: #f43f5e;
  --x-bad-soft: rgba(244, 63, 94, 0.16);
  --x-ex: #a78bfa;
  --x-ex-soft: rgba(167, 139, 250, 0.16);
  --x-warn: #f59e0b;
  --x-warn-soft: rgba(245, 158, 11, 0.16);
}

.xch-kicker {
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 700;
  color: var(--x-ex);
  letter-spacing: 0.06em;
  margin-bottom: 4px;
}

.xch-title {
  margin: 0;
  font-size: 21px;
  font-weight: 750;
}

.xch-sub {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--x-muted);
}

/* Daily Relay Timeline Strip */
.xch-relay-bar {
  background: var(--x-surface);
  border: 1px solid var(--x-border);
  border-radius: 13px;
  padding: 13px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.xch-relay-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.xch-relay-label {
  font-size: 12.5px;
  font-weight: 700;
  color: var(--x-subtle);
  white-space: nowrap;
}

.xch-day-pills {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.xch-day-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface-alt);
  color: var(--x-ink);
  font-size: 12.5px;
}

.xch-day-pill.is-active {
  background: var(--x-accent-soft);
  border-color: var(--x-accent);
  color: var(--x-accent);
}

.xch-day-pill.is-alert {
  border-color: var(--x-warn);
}

.xch-day-meta {
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--x-subtle);
}

.xch-day-add {
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px dashed var(--x-ex);
  background: var(--x-ex-soft);
  color: var(--x-ex);
  font-size: 12.5px;
  font-weight: 700;
}

.xch-diff-banner {
  padding: 8px 12px;
  border-radius: 9px;
  background: var(--x-surface-alt);
  border: 1px solid var(--x-border);
  font-size: 12.5px;
  color: var(--x-muted);
}

.xch-diff-banner.is-drift {
  background: var(--x-warn-soft);
  border-color: var(--x-warn);
  color: var(--x-ink);
}

.xch-drift-item {
  margin-top: 4px;
  font-size: 12.5px;
  color: var(--x-warn);
  font-weight: 600;
}

.xch-alert {
  margin: 0;
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 600;
}

.xch-alert.is-ok {
  background: var(--x-go-soft);
  border: 1px solid var(--x-go);
  color: var(--x-go);
}

.xch-alert.is-err {
  background: var(--x-bad-soft);
  border: 1px solid var(--x-bad);
  color: var(--x-bad);
}

.xch-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  align-items: start;
  gap: 16px;
  width: 100%;
  min-width: 0;
}

.xch-card {
  background: var(--x-surface);
  border: 1px solid var(--x-border);
  border-radius: 14px;
  padding: 17px 19px;
  display: flex;
  flex-direction: column;
  gap: 13px;
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
  overflow: hidden;
}

.xch-card-head h3 {
  margin: 7px 0 0;
  font-size: 15.5px;
  font-weight: 700;
}

.xch-dir-badge {
  display: inline-flex;
  align-items: center;
  font-size: 12px;
  font-weight: 700;
  padding: 2px 9px;
  border-radius: 999px;
}

.xch-dir-badge.is-out {
  background: var(--x-accent-soft);
  color: var(--x-accent);
}

.xch-dir-badge.is-in {
  background: var(--x-ex-soft);
  color: var(--x-ex);
}

.xch-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.xch-row-2 {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 10px;
  min-width: 0;
}

.xch-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--x-muted);
  min-width: 0;
}

.xch-field select,
.xch-field textarea {
  width: 100%;
  max-width: 100%;
  min-width: 0;
  box-sizing: border-box;
  border-radius: 9px !important;
  border: 1px solid var(--x-border-strong) !important;
  background: var(--x-surface-alt) !important;
  color: var(--x-ink) !important;
  padding: 8px 10px !important;
  font-size: 13px !important;
}

.xch-field select {
  overflow: hidden;
  text-overflow: ellipsis;
}

.xch-dropzone {
  border: 1.5px dashed var(--x-ex);
  background: var(--x-ex-soft);
  border-radius: 11px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  transition: all 0.14s ease;
}

.xch-dropzone.is-dragging {
  transform: scale(1.01);
  border-style: solid;
}

.xch-file-label {
  display: inline-flex;
  align-items: center;
  color: var(--x-ex);
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
}

.xch-file-label input {
  display: none;
}

.xch-drop-hint {
  margin: 0;
  font-size: 12px;
  color: var(--x-muted);
}

.xch-file-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.xch-file-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--x-surface);
  border: 1px solid var(--x-border-strong);
  font-family: var(--mono);
  font-size: 11.5px;
}

.xch-file-chip button {
  border: none;
  background: transparent;
  color: var(--x-bad);
  font-weight: 700;
  padding: 0 2px;
}

.xch-checks-inline {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 12.5px;
  color: var(--x-ink);
}

.xch-checks-inline label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}

.xch-btn-row {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.xch-btn {
  padding: 8px 14px;
  border-radius: 10px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface-alt);
  color: var(--x-ink);
  font-size: 13px;
  font-weight: 650;
}

.xch-btn--primary {
  background: var(--x-accent);
  border-color: var(--x-accent);
  color: #ffffff;
}

.xch.is-dark .xch-btn--primary {
  color: #06101c;
}

.xch-btn--ex {
  background: var(--x-ex);
  border-color: var(--x-ex);
  color: #ffffff;
}

/* 6-Format Direct Download Grid */
.xch-fmt-strip {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-top: 6px;
  border-top: 1px solid var(--x-border);
}

.xch-fmt-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 7px;
  min-width: 0;
}

.xch-fmt-btn {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface-alt);
  color: var(--x-ink);
  text-align: left;
  transition: all 0.14s ease;
  min-width: 0;
  overflow: hidden;
}

.xch-fmt-btn strong {
  font-size: 12.5px;
}

.xch-fmt-btn span {
  font-size: 11px;
  color: var(--x-subtle);
}

.xch-fmt-btn:hover:not(:disabled) {
  border-color: var(--x-accent);
  transform: translateY(-1px);
}

.xch-fmt-btn.is-featured {
  border-color: var(--x-accent);
  background: var(--x-accent-soft);
}

/* Preview & Math Audit */
.xch-preview,
.xch-parsed {
  border-top: 1px solid var(--x-border);
  padding-top: 11px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.xch-preview-bar,
.xch-parsed-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.xch-preview-btns {
  display: flex;
  gap: 6px;
}

.xch-mini-btn {
  padding: 4px 10px;
  border-radius: 8px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface-alt);
  color: var(--x-ink);
  font-size: 12px;
  font-weight: 600;
}

.xch-mini-btn.is-accent {
  background: var(--x-accent-soft);
  border-color: var(--x-accent);
  color: var(--x-accent);
}

.xch-rendered-box {
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--x-surface-alt);
  border: 1px solid var(--x-border);
  font-size: 13px;
  max-height: 260px;
  overflow: auto;
}

.xch-code {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--x-surface-alt);
  border: 1px solid var(--x-border);
  font-family: var(--mono);
  font-size: 12px;
  max-height: 240px;
  max-width: 100%;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  overflow: auto;
}

.xch-sec-mini {
  font-size: 12px;
  font-weight: 700;
  color: var(--x-subtle);
}

.xch-math-alert {
  padding: 8px 11px;
  border-radius: 9px;
  font-size: 12.5px;
}

.xch-math-alert.is-warn {
  background: var(--x-warn-soft);
  border: 1px solid var(--x-warn);
}

.xch-math-alert.is-bad {
  background: var(--x-bad-soft);
  border: 1px solid var(--x-bad);
}

.xch-eq-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.xch-eq-card {
  background: var(--x-surface-alt);
  border: 1px solid var(--x-border);
  border-radius: 10px;
  padding: 8px 11px;
}

.xch-eq-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 4px;
  font-size: 11.5px;
}

.xch-eq-status {
  padding: 1px 7px;
  border-radius: 999px;
  font-weight: 700;
  background: var(--x-surface);
  border: 1px solid var(--x-border);
}

.xch-eq-status.is-verified_on_bounds,
.xch-eq-status.is-numeric_consistency_ok {
  background: var(--x-go-soft);
  border-color: transparent;
  color: var(--x-go);
}

.xch-eq-status.is-counterexample_found {
  background: var(--x-bad-soft);
  border-color: transparent;
  color: var(--x-bad);
}

.xch-eq-status.is-definition_symbol_drift {
  background: var(--x-warn-soft);
  border-color: transparent;
  color: var(--x-warn);
}

.xch-eq-detail {
  color: var(--x-muted);
}

.xch-tbl-scroll {
  overflow-x: auto;
  border: 1px solid var(--x-border);
  border-radius: 9px;
}

.xch-tbl {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.xch-tbl th,
.xch-tbl td {
  padding: 5px 8px;
  border-bottom: 1px solid var(--x-border);
  text-align: left;
  white-space: nowrap;
}

.xch-tbl th {
  background: var(--x-surface-alt);
  font-weight: 700;
}

.xch-parsed-list {
  margin: 0;
  padding-left: 18px;
  font-size: 12.5px;
}

.xch-mono {
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--x-subtle);
}

/* Ledger */
.xch-ledger {
  background: var(--x-surface);
  border: 1px solid var(--x-border);
  border-radius: 14px;
  padding: 17px 19px;
}

.xch-ledger-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 13px;
}

.xch-ledger-head h3 {
  margin: 0;
  font-size: 16px;
}

.xch-mini {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--x-muted);
}

.xch-ledger-filters {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.xch-fpill {
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--x-border);
  background: var(--x-surface-alt);
  color: var(--x-muted);
  font-size: 12px;
  font-weight: 600;
}

.xch-fpill.is-active {
  background: var(--x-accent-soft);
  border-color: var(--x-accent);
  color: var(--x-accent);
}

.xch-ledger-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.xch-cp {
  border: 1px solid var(--x-border);
  background: var(--x-surface-alt);
  border-radius: 12px;
  padding: 13px 15px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
}

.xch-cp-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.xch-cp-left {
  display: flex;
  align-items: center;
  gap: 7px;
  flex: 1;
  min-width: 0;
  overflow: hidden;
}

.xch-cp-left > span {
  flex-shrink: 0;
}

.xch-day-tag {
  font-family: var(--mono);
  font-size: 11.5px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--x-surface);
  border: 1px solid var(--x-border-strong);
}

.xch-att-row,
.xch-cp-eqs {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.xch-att-chip {
  font-family: var(--mono);
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--x-surface);
  border: 1px solid var(--x-border);
  color: var(--x-muted);
}

.xch-cp-eq-pill {
  padding: 3px 9px;
  border-radius: 8px;
  background: var(--x-surface);
  border: 1px solid var(--x-border);
  font-size: 12.5px;
}

.xch-verdict-pill {
  font-size: 12px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--x-surface);
  border: 1px solid var(--x-border);
}

.xch-verdict-pill.is-confirmed {
  background: var(--x-go-soft);
  border-color: transparent;
  color: var(--x-go);
}

.xch-verdict-pill.is-theory_falsified {
  background: var(--x-bad-soft);
  border-color: transparent;
  color: var(--x-bad);
}

.xch-verdict-pill.is-empirical_unexplained {
  background: var(--x-warn-soft);
  border-color: transparent;
  color: var(--x-warn);
}

.xch-verdict-pill.is-definition_drift {
  background: var(--x-ex-soft);
  border-color: transparent;
  color: var(--x-ex);
}

.xch-cp-sum {
  font-size: 13px;
  color: var(--x-muted);
}

.xch-cp-cands {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.xch-cand-link {
  padding: 4px 10px;
  border-radius: 8px;
  border: 1px solid var(--x-accent);
  background: var(--x-accent-soft);
  color: var(--x-accent);
  font-size: 12px;
  font-weight: 600;
}

.xch-cp-foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 8px;
  border-top: 1px solid var(--x-border);
}

.xch-verdict-picker {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--x-muted);
}

.xch-verdict-picker select {
  border-radius: 8px !important;
  border: 1px solid var(--x-border-strong) !important;
  background: var(--x-surface) !important;
  color: var(--x-ink) !important;
  padding: 4px 8px !important;
  font-size: 12.5px !important;
}

.xch-cp-actions {
  display: flex;
  gap: 8px;
}

.xch-empty {
  padding: 28px;
  text-align: center;
  border: 1px dashed var(--x-border-strong);
  border-radius: 11px;
  color: var(--x-muted);
  font-size: 13.5px;
}

@media (max-width: 1040px) {
  .xch-grid {
    grid-template-columns: 1fr;
  }
  .xch-fmt-grid {
    grid-template-columns: repeat(2, 1fr);
  }
}

@media (max-width: 640px) {
  .xch-row-2,
  .xch-fmt-grid {
    grid-template-columns: 1fr;
  }
}

/* Bermuda Multi-Consensus Input Slots & Short Prompt Box */
.xch-cons-box {
  border: 1px solid var(--x-border-strong);
  border-radius: 11px;
  padding: 11px 12px;
  background: var(--x-surface-alt);
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.xch-cons-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}

.xch-cons-head-btns {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}

.xch-cons-drop {
  border: 1.5px dashed var(--x-accent);
  background: var(--x-accent-soft);
  border-radius: 9px;
  padding: 9px 11px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: all 0.14s ease;
}

.xch-cons-drop.is-dragging {
  transform: scale(1.01);
  border-style: solid;
}

.xch-cons-drop.is-busy {
  opacity: 0.78;
}

.xch-cons-drop-label {
  display: inline-flex;
  align-items: center;
  color: var(--x-accent);
  font-size: 12.5px;
  font-weight: 700;
  cursor: pointer;
}

.xch-cons-drop-label input {
  display: none;
}

.xch-cons-drop-hint {
  font-size: 11px;
  color: var(--x-muted);
  line-height: 1.45;
}

.xch-cons-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--x-muted);
}

.xch-cons-type {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--x-go-soft);
  color: var(--x-go);
}

.xch-cons-type.is-neg {
  background: var(--x-bad-soft);
  color: var(--x-bad);
}

.xch-cons-fmt {
  font-family: var(--mono);
  font-size: 10px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--x-surface-alt);
  border: 1px solid var(--x-border-strong);
  color: var(--x-ink);
}

.xch-cons-fname {
  font-family: var(--mono);
  font-size: 10.5px;
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.xch-cons-row-sub input {
  width: 100%;
  border-radius: 7px !important;
  border: 1px solid var(--x-border-strong) !important;
  background: var(--x-surface-alt) !important;
  color: var(--x-ink) !important;
  padding: 5px 7px !important;
  font-size: 12px !important;
}

.xch-cons-body-row {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.xch-cons-body-row textarea {
  flex: 1;
}

.xch-cons-thumb {
  width: 84px;
  height: 84px;
  object-fit: cover;
  border-radius: 7px;
  border: 1px solid var(--x-border-strong);
  flex-shrink: 0;
}

.xch-cons-head strong {
  display: block;
  font-size: 12.5px;
}

.xch-cons-sub {
  display: block;
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--x-muted);
}

.xch-cons-item {
  border: 1px solid var(--x-border);
  border-radius: 9px;
  padding: 8px;
  background: var(--x-surface);
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.xch-cons-row {
  display: grid;
  grid-template-columns: 56px minmax(0, 1fr) 58px 112px;
  gap: 6px;
  align-items: center;
  min-width: 0;
}

.xch-collapsible-bar {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
}

.xch-fold-toggle {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface);
  color: var(--x-ink);
  font-size: 12px;
  font-weight: 650;
  cursor: pointer;
}

.xch-fold-head {
  cursor: pointer;
  user-select: none;
}

.xch-fold-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}

.xch-fold-right {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.xch-fold-caret {
  display: inline-block;
  width: 12px;
  text-align: center;
  color: var(--x-accent);
  font-weight: 700;
  flex-shrink: 0;
}

.xch-cons-summary {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  cursor: pointer;
  user-select: none;
}

.xch-cons-item.is-collapsed {
  padding: 6px 8px;
}

.xch-cons-item.is-collapsed:hover {
  border-color: var(--x-accent);
}

.xch-cons-tag-pill {
  font-family: var(--mono);
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 6px;
  background: var(--x-surface-alt);
  border: 1px solid var(--x-border-strong);
  color: var(--x-ink);
  flex-shrink: 0;
}

.xch-cons-sum-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--x-ink);
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.xch-cons-status-mini {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--x-surface-alt);
  color: var(--x-muted);
  flex-shrink: 0;
}

.xch-cons-status-mini.is-go,
.xch-cons-status-mini.is-reopen {
  background: var(--x-go-soft);
  color: var(--x-go);
}

.xch-cons-status-mini.is-no_effect {
  background: var(--x-bad-soft);
  color: var(--x-bad);
}

.xch-preview-fname {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 260px;
}

.xch-preview-mode-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.xch-chip-name {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.xch-cp.is-collapsed {
  padding-top: 10px;
  padding-bottom: 10px;
}

.xch-cp.is-collapsed:hover {
  border-color: var(--x-accent);
}

.xch-cp-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.xch-cp-meta-right {
  flex-shrink: 0;
}

.xch-cons-row input,
.xch-cons-row select,
.xch-cons-item textarea {
  border-radius: 7px !important;
  border: 1px solid var(--x-border-strong) !important;
  background: var(--x-surface-alt) !important;
  color: var(--x-ink) !important;
  padding: 5px 7px !important;
  font-size: 12px !important;
}

.xch-cons-del {
  height: 28px;
  border-radius: 7px;
  border: 1px solid var(--x-border);
  background: transparent;
  color: var(--x-muted);
  font-size: 15px;
  line-height: 1;
}

.xch-cons-del:hover {
  border-color: var(--x-bad);
  color: var(--x-bad);
}

.xch-math-alert.is-info {
  background: var(--x-accent-soft);
  border-color: var(--x-accent);
  color: var(--x-ink);
}

.xch-code--short {
  white-space: pre-wrap;
  line-height: 1.6;
  font-size: 12.5px;
}

/* Multi-Model AI Red-Team Review & Auto-Draft Box */
.xch-ai-box {
  display: flex;
  flex-direction: column;
  gap: 9px;
  padding: 11px 12px;
  border-radius: 12px;
  border: 1px solid color-mix(in srgb, var(--x-accent) 34%, var(--x-border));
  background: color-mix(in srgb, var(--x-accent-soft) 52%, var(--x-surface));
  min-width: 0;
}

.xch-ai-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.xch-ai-head-right {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.xch-refresh-models-btn {
  padding: 2px 8px;
  font-size: 11px;
}

.xch-plat-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
  color: var(--x-muted);
  padding: 0 2px;
  flex-wrap: wrap;
}

.xch-plat-sync {
  font-variant-numeric: tabular-nums;
  opacity: 0.85;
}

.xch-scope-hint-row {
  display: grid;
  grid-template-columns: minmax(145px, 0.85fr) minmax(0, 1.65fr);
  gap: 8px;
  align-items: center;
}

.xch-scope-select {
  height: 32px;
  padding: 0 8px;
  border-radius: 8px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface);
  color: var(--x-ink);
  font-size: 12px;
}

.xch-ai-head strong {
  display: block;
  font-size: 13px;
  color: var(--x-ink);
}

.xch-ai-sub {
  display: block;
  margin-top: 2px;
  font-size: 11.5px;
  color: var(--x-muted);
  line-height: 1.45;
}

.xch-ai-badge {
  flex-shrink: 0;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  white-space: nowrap;
}

.xch-ai-badge.is-verified {
  background: var(--x-go-soft);
  color: var(--x-go);
}

.xch-ai-badge.is-ready {
  background: var(--x-accent-soft);
  color: var(--x-accent);
}

.xch-ai-badge.is-manual {
  background: var(--x-surface-alt);
  color: var(--x-muted);
  border: 1px solid var(--x-border);
}

.xch-ai-input {
  width: 100%;
  min-width: 0;
  border-radius: 8px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface);
  color: var(--x-ink);
  padding: 7px 10px;
  font-size: 12px;
}

.xch-ai-actions {
  display: flex;
  gap: 8px;
}

.xch-btn--ai {
  width: 100%;
  background: linear-gradient(135deg, #0f766e, #0284c7);
  color: #ffffff;
  border-color: transparent;
  font-weight: 700;
}

.xch-btn--ai:hover:not(:disabled) {
  filter: brightness(1.06);
}

.xch-ai-result {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 11px;
  border-radius: 10px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface);
  min-width: 0;
}

.xch-ai-res-head {
  font-size: 12.5px;
}

.xch-ai-count {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--x-bad-soft);
  color: var(--x-bad);
  font-size: 11px;
  font-weight: 700;
}

.xch-ai-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 11px;
  color: var(--x-muted);
}

.xch-ai-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.xch-ai-sec {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.xch-ai-summary {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--x-surface-alt);
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--x-ink);
}

.xch-ai-item,
.xch-ai-cons {
  padding: 7px 9px;
  border-radius: 8px;
  border: 1px solid var(--x-border);
  background: var(--x-surface-alt);
  font-size: 12px;
  line-height: 1.5;
}

.xch-ai-item.is-sev-critical {
  border-color: color-mix(in srgb, var(--x-bad) 50%, var(--x-border));
  background: color-mix(in srgb, var(--x-bad-soft) 55%, var(--x-surface));
}

.xch-ai-item-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 3px;
}

.xch-ai-item p,
.xch-ai-cons p {
  margin: 0;
  color: var(--x-ink);
}

.xch-ai-ev {
  display: block;
  margin-top: 3px;
  font-size: 11px;
  color: var(--x-muted);
}

.xch-ai-sev,
.xch-ai-trust,
.xch-ai-vtag {
  padding: 1px 6px;
  border-radius: 6px;
  font-size: 10.5px;
  font-weight: 700;
}

.xch-ai-sev.is-critical,
.xch-ai-trust.is-falsified {
  background: var(--x-bad-soft);
  color: var(--x-bad);
}

.xch-ai-sev.is-warning,
.xch-ai-trust.is-disputed {
  background: rgba(217, 119, 6, 0.14);
  color: #b45309;
}

.xch.is-dark .xch-ai-sev.is-warning,
.xch.is-dark .xch-ai-trust.is-disputed {
  background: rgba(245, 158, 11, 0.2);
  color: #fbbf24;
}

.xch-ai-sev.is-info,
.xch-ai-trust.is-conditional {
  background: var(--x-accent-soft);
  color: var(--x-accent);
}

.xch-ai-trust.is-verified {
  background: var(--x-go-soft);
  color: var(--x-go);
}

.xch-ai-vlist {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.xch-ai-vtag {
  margin-right: 5px;
  background: var(--x-accent-soft);
  color: var(--x-accent);
}

/* Pre-Flight Context Readiness Indicator & Missing-Path Radar */
.xch-pf-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 9px 10px;
  border-radius: 10px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface);
  min-width: 0;
}

.xch-pf-box.is-ready {
  border-color: color-mix(in srgb, var(--x-go) 48%, var(--x-border));
}

.xch-pf-box.is-warning {
  border-color: rgba(217, 119, 6, 0.55);
}

.xch-pf-box.is-blocked {
  border-color: color-mix(in srgb, var(--x-bad) 62%, var(--x-border));
}

.xch-pf-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  cursor: pointer;
  flex-wrap: wrap;
}

.xch-pf-title {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  flex-wrap: wrap;
}

.xch-pf-light {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  white-space: nowrap;
}

.xch-pf-light.is-ready {
  background: var(--x-go-soft);
  color: var(--x-go);
}

.xch-pf-light.is-warning {
  background: rgba(217, 119, 6, 0.16);
  color: #b45309;
}

.xch.is-dark .xch-pf-light.is-warning {
  background: rgba(245, 158, 11, 0.22);
  color: #fbbf24;
}

.xch-pf-light.is-blocked {
  background: var(--x-bad-soft);
  color: var(--x-bad);
}

.xch-pf-light.is-idle {
  background: var(--x-surface-alt);
  color: var(--x-muted);
}

.xch-pf-counts {
  font-size: 11.5px;
  color: var(--x-muted);
}

.xch-pf-counts .is-bad {
  color: var(--x-bad);
}

.xch-pf-counts .is-staged {
  color: var(--x-accent);
}

.xch-pf-btns {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-shrink: 0;
}

.xch-pf-dir-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.xch-pf-toggles {
  font-size: 11.5px;
}

.xch-pf-checks {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.xch-pf-check {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  padding: 6px 8px;
  border-radius: 8px;
  border: 1px solid var(--x-border);
  background: var(--x-surface-alt);
  font-size: 11.5px;
}

.xch-pf-check.is-blocker {
  border-color: color-mix(in srgb, var(--x-bad) 45%, var(--x-border));
  background: color-mix(in srgb, var(--x-bad-soft) 50%, var(--x-surface));
}

.xch-pf-check.is-warning {
  border-color: rgba(217, 119, 6, 0.42);
}

.xch-pf-ck-icon {
  font-weight: 800;
  flex-shrink: 0;
  margin-top: 1px;
}

.xch-pf-check.is-ok .xch-pf-ck-icon {
  color: var(--x-go);
}

.xch-pf-check.is-warning .xch-pf-ck-icon {
  color: #d97706;
}

.xch-pf-check.is-blocker .xch-pf-ck-icon {
  color: var(--x-bad);
}

.xch-pf-ck-body {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  flex: 1;
}

.xch-pf-ck-body strong {
  color: var(--x-ink);
  font-size: 11.5px;
}

.xch-pf-ck-body span {
  color: var(--x-muted);
  font-size: 11px;
  line-height: 1.4;
  word-break: break-word;
}

.xch-pf-subsec {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.xch-pf-miss-cons,
.xch-pf-filelist {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 220px;
  overflow-y: auto;
}

.xch-pf-mc-row,
.xch-pf-frow {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 7px;
  border-radius: 7px;
  border: 1px solid var(--x-border);
  background: var(--x-surface-alt);
  font-size: 11px;
  min-width: 0;
}

.xch-pf-mc-badge,
.xch-pf-fstat,
.xch-pf-fprio {
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 10.5px;
  font-weight: 700;
  white-space: nowrap;
  flex-shrink: 0;
}

.xch-pf-fstat.is-ready_local,
.xch-pf-fstat.is-ready_uploaded {
  background: var(--x-go-soft);
  color: var(--x-go);
}

.xch-pf-fstat.is-staged_temp {
  background: var(--x-accent-soft);
  color: var(--x-accent);
}

.xch-pf-fstat.is-missing,
.xch-pf-mc-badge.is-bad {
  background: var(--x-bad-soft);
  color: var(--x-bad);
}

.xch-pf-mc-badge.is-warn,
.xch-pf-fprio.is-required {
  background: rgba(217, 119, 6, 0.16);
  color: #b45309;
}

.xch.is-dark .xch-pf-mc-badge.is-warn,
.xch.is-dark .xch-pf-fprio.is-required {
  color: #fbbf24;
}

.xch-pf-fprio.is-optional {
  background: var(--x-accent-soft);
  color: var(--x-accent);
}

.xch-pf-fpath {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
}

.xch-pf-fsrc,
.xch-pf-mc-hint {
  color: var(--x-muted);
  font-size: 10.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.xch-pf-prompt-pre {
  max-height: 260px;
  overflow-y: auto;
  font-size: 11px;
}

/* Compact Simplified Header, Paste Drawer, 6-Format Bar & temp/ Organizer */
.xch-head-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.xch-head-pill {
  padding: 2px 10px;
  border-radius: 999px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface-alt);
  color: var(--x-muted);
  font-size: 11.5px;
  font-weight: 600;
}

.xch-card-head--inline {
  display: flex;
  align-items: center;
  gap: 9px;
  flex-wrap: wrap;
}

.xch-card-head--inline h3 {
  margin: 0;
}

.xch-paste-area {
  width: 100%;
  margin-top: 6px;
  border-radius: 9px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface);
  color: var(--x-ink);
  padding: 8px 10px;
  font-size: 12.5px;
  font-family: var(--mono);
  resize: vertical;
}

.xch-fmt-grid--compact {
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 6px;
}

@media (max-width: 1180px) {
  .xch-fmt-grid--compact {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

.xch-fmt-btn--compact {
  align-items: center;
  justify-content: center;
  padding: 7px 6px;
  text-align: center;
}

.xch-org-banner {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid color-mix(in srgb, var(--x-accent) 42%, var(--x-border));
  background: color-mix(in srgb, var(--x-accent-soft) 55%, var(--x-surface));
  font-size: 11.5px;
}

.xch-org-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-weight: 650;
  color: var(--x-ink);
}

.xch-org-close {
  border: none;
  background: transparent;
  color: var(--x-muted);
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
}

.xch-org-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.xch-org-chip {
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--x-surface);
  border: 1px solid var(--x-border);
  font-size: 11px;
  color: var(--x-ink);
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.xch-org-unres {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding-top: 4px;
  border-top: 1px dashed var(--x-border-strong);
}

.xch-org-urow {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.xch-org-ufname {
  flex-shrink: 0;
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
}

.xch-org-usel {
  flex: 1;
  min-width: 0;
  padding: 4px 7px;
  border-radius: 7px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface);
  color: var(--x-ink);
  font-size: 11px;
}

.xch-org-title {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
  min-width: 0;
}

.xch-org-stat {
  font-size: 11.5px;
  font-weight: 500;
  color: var(--x-ink);
}

.xch-org-miss {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  padding: 5px 8px;
  border-radius: 7px;
  background: rgba(217, 119, 6, 0.14);
  color: #b45309;
  font-size: 11px;
}

.xch.is-dark .xch-org-miss {
  color: #fbbf24;
}

.xch-org-miss-path {
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--x-surface);
}

.xch-org-detail-wrap {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.xch-org-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
  max-height: 180px;
  overflow-y: auto;
  padding: 4px 0;
}

.xch-org-lrow {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 10.5px;
  color: var(--x-muted);
  min-width: 0;
}

.xch-org-lsrc {
  max-width: 130px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--x-ink);
}

.xch-org-ltgt {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.xch-org-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 7px;
  padding-top: 5px;
  border-top: 1px solid var(--x-border);
}

.xch-mini-btn--go {
  background: var(--x-go);
  border-color: var(--x-go);
  color: #ffffff;
}

.xch-mini-btn--go:hover:not(:disabled) {
  filter: brightness(1.06);
}

/* Plan A: Dynamic Per-Model Reasoning Effort Pills */
.xch-effort-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.xch-effort-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--x-muted);
  white-space: nowrap;
}

.xch-effort-mode {
  font-style: normal;
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--x-surface);
  border: 1px solid var(--x-border);
  color: var(--x-muted);
}

.xch-effort-pills {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px;
  border-radius: 9px;
  border: 1px solid var(--x-border-strong);
  background: var(--x-surface);
  flex-wrap: wrap;
}

.xch-effort-pill {
  padding: 3px 7px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--x-muted);
  font-size: 11px;
  font-weight: 650;
  cursor: pointer;
  transition: all 0.14s ease;
  white-space: nowrap;
}

.xch-effort-pill:hover:not(:disabled) {
  color: var(--x-ink);
  background: var(--x-surface-alt);
}

.xch-effort-pill.is-active {
  background: var(--x-accent);
  color: #ffffff;
  border-color: var(--x-accent);
}

.xch.is-dark .xch-effort-pill.is-active {
  background: #38bdf8;
  border-color: #38bdf8;
  color: #06101c;
}

.xch-effort-pill.is-ultra.is-active,
.xch.is-dark .xch-effort-pill.is-ultra.is-active {
  background: linear-gradient(135deg, #7c3aed, #db2777);
  border-color: transparent;
  color: #ffffff;
}

.xch-effort-pill.is-persistent.is-active,
.xch.is-dark .xch-effort-pill.is-persistent.is-active {
  background: linear-gradient(135deg, #b45309, #dc2626);
  border-color: transparent;
  color: #ffffff;
}

/* Local Evidence Bundle Delivery Box (MD + TXT + JSON + CSV + MERRA-2) */
.xch-bundle-box {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 9px 10px;
  border-radius: 9px;
  border: 1px solid color-mix(in srgb, var(--x-go) 48%, var(--x-border));
  background: color-mix(in srgb, var(--x-go-soft) 50%, var(--x-surface));
  font-size: 11.5px;
}

.xch-bundle-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}

.xch-bundle-dir {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  flex: 1;
  color: var(--x-ink);
  font-weight: 600;
}

.xch-bundle-dir code {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--x-go);
}

.xch-bundle-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.xch-bundle-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--x-surface);
  border: 1px solid var(--x-border);
  font-size: 10.5px;
  color: var(--x-ink);
}

.xch-bundle-chip b {
  font-size: 9.5px;
  padding: 0 4px;
  border-radius: 4px;
  background: var(--x-accent-soft);
  color: var(--x-accent);
}

.xch-bundle-chip em {
  font-style: normal;
  color: var(--x-muted);
}
</style>
