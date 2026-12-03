<template>
  <section class="qh-root" aria-label="量化任务工作台">
    <p v-if="error" class="qh-alert qh-alert--error" role="alert">{{ error }}</p>
    <p v-if="notice" class="qh-alert qh-alert--ok" role="status" aria-live="polite">{{ notice }}</p>

    <!-- Unbound state: clean 1-step registration -->
    <section v-if="!overview.bound" class="panel p-5 space-y-4">
      <div class="qh-unbound-head">
        <h2 class="qh-h2">绑定量化项目</h2>
        <span class="qh-muted">登记一次根目录后即可直连任务卡并四客户端派发</span>
      </div>
      <form class="grid md:grid-cols-2 gap-3" @submit.prevent="submitBind">
        <label class="qh-field-label">
          项目根目录
          <input v-model="bindForm.projectRoot" class="qh-input mt-1" required :disabled="!canWrite || !!busy" />
        </label>
        <label class="qh-field-label">
          任务库路径（留空读正式库，演练填隔离 .sqlite3）
          <input
            v-model="bindForm.taskDbPath"
            class="qh-input mt-1"
            placeholder="默认 D:\quant_stock\maintenance\architecture-v1\state\tasks.sqlite3"
            :disabled="!canWrite || !!busy"
          />
        </label>
        <label class="qh-check-label md:col-span-2">
          <input v-model="bindForm.readOnlyDb" type="checkbox" :disabled="!canWrite || !!busy" />
          只读参照模式（禁止回写，适用于正式库对照）
        </label>
        <div class="md:col-span-2">
          <button type="submit" class="btn-ignition px-4 py-2 qh-btn-sm" :disabled="!canWrite || !!busy || !bindForm.projectRoot.trim()">
            {{ busy === 'bind' ? '绑定中…' : '保存绑定' }}
          </button>
        </div>
      </form>
    </section>

    <!-- Bound state: single-screen cockpit -->
    <template v-else>
      <!-- Slim 1-line status bar -->
      <div class="qh-statusbar">
        <div class="qh-status-left">
          <span
            class="qh-mono-chip"
            :title="`任务库：${overview.binding?.task_db_path || '—'}&#10;地图版本：${overview.atlas?.version || '—'}`"
          >
            {{ overview.binding?.project_root }}
          </span>
          <span class="qh-badge" :class="overview.binding?.read_only_db ? 'qh-badge--warn' : 'qh-badge--ok'">
            {{ overview.binding?.read_only_db ? '● 只读参照' : '● 隔离可写' }}
          </span>
          <span class="qh-badge" :class="overview.worker?.available ? 'qh-badge--ok' : 'qh-badge--warn'">
            {{ overview.worker?.available ? '● 执行器在线' : '● 执行器离线' }}
          </span>
        </div>

        <div class="qh-status-right">
          <button
            type="button"
            class="qh-drawer-trigger"
            :class="{ 'is-open': capabilityDrawerOpen }"
            :aria-expanded="capabilityDrawerOpen"
            @click="capabilityDrawerOpen = !capabilityDrawerOpen"
          >
            <span>四客户端 · {{ routeCountsSummary }}</span>
            <span v-if="hasReverifyNeeded" class="qh-badge qh-badge--warn qh-badge--mini">需复验</span>
            <span aria-hidden="true">{{ capabilityDrawerOpen ? '▴' : '▾' }}</span>
          </button>
          <button
            type="button"
            class="qh-refresh-btn"
            :disabled="loading || !!busy"
            :title="loading ? '读取中…' : '刷新量化任务卡'"
            @click="refreshAll"
          >
            {{ loading ? '读取中…' : '↻ 刷新' }}
          </button>
        </div>
      </div>

      <!-- Collapsible Four-Client Capability & Environment Drawer -->
      <section v-if="capabilityDrawerOpen" class="qh-cap-drawer panel">
        <div class="qh-cap-head">
          <div class="qh-cap-title-group">
            <h3 class="qh-h3">四客户端能力表</h3>
            <span class="qh-legend">
              自动可用 = 实际完成自动派发并收回结果 · 人工接手 = 复制接手指令 · 未验证 = 尚未完成实跑验收
            </span>
          </div>
          <button type="button" class="qh-link-btn" @click="capabilityDrawerOpen = false">收起 ×</button>
        </div>

        <div class="overflow-x-auto">
          <table class="qh-table">
            <thead>
              <tr>
                <th>模型 / 客户端</th>
                <th>能力状态</th>
                <th>模型回执</th>
                <th>会话能力</th>
                <th>验收回执或阻塞原因</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="route in primaryRoutes" :key="route.route_id">
                <td>
                  <div class="qh-strong">{{ route.display_model }}</div>
                  <div class="qh-sub">{{ route.client_name }} · <code>{{ route.requested_model || '未配置' }}</code></div>
                </td>
                <td>
                  <span
                    class="qh-badge"
                    :class="capabilityBadgeClass(route.capability_status)"
                    :title="route.capability_status"
                  >
                    {{ shortCapabilityStatus(route.capability_status) }}
                  </span>
                  <div v-if="route.needs_reverification" class="qh-sub qh-warn-text mt-1">
                    配置指纹已变，仅复验本路线
                  </div>
                </td>
                <td class="qh-cell-sub">{{ route.actual_model_reporting }}</td>
                <td class="qh-cell-sub">
                  <div>{{ route.new_session_handoff }}</div>
                  <div class="qh-sub">{{ route.resume_native_session }}</div>
                </td>
                <td class="qh-cell-sub">
                  <template v-if="route.verification_receipt">
                    <div class="qh-receipt-line">
                      <span>运行号：<code>{{ route.verification_receipt.run_id || route.verification_receipt.dispatch_id }}</code></span>
                      <button
                        type="button"
                        class="qh-mini-copy"
                        @click="copyText(route.verification_receipt.run_id || route.verification_receipt.dispatch_id, '运行编号已复制。')"
                      >
                        复制
                      </button>
                    </div>
                    <div class="qh-sub">
                      请求 <code>{{ route.verification_receipt.requested_model }}</code> · 实际
                      <code>{{ route.verification_receipt.actual_model_display || '未确认' }}</code> ·
                      {{ displayTime(route.verification_receipt.verified_at) }}
                    </div>
                  </template>
                  <template v-else-if="route.blocked_reasons?.length">
                    <div class="qh-warn-text">{{ route.blocked_reasons.join('；') }}</div>
                  </template>
                  <template v-else>
                    <span class="qh-sub">离线只读核验已通过，等待实跑验收</span>
                  </template>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="qh-cap-footer">
          <span class="qh-sub break-all">
            任务库：<code>{{ overview.binding?.task_db_path }}</code> · 地图：<code>{{ overview.atlas?.version || '—' }}</code>
          </span>
          <details v-if="alternateRoutes.length" class="qh-sub">
            <summary class="qh-link-summary">其他客户端 / 直接 API 路线（{{ alternateRoutes.length }}）</summary>
            <ul class="qh-alt-list">
              <li v-for="alt in alternateRoutes" :key="alt.route_id">
                <strong>{{ alt.label }}</strong>（<code>{{ alt.requested_model || '未配置' }}</code>）—
                {{ shortCapabilityStatus(alt.capability_status) }}
                <span v-if="alt.blocked_reasons?.length"> · {{ alt.blocked_reasons.join('；') }}</span>
              </li>
            </ul>
          </details>
        </div>
      </section>

      <!-- Main two-column cockpit -->
      <div class="qh-cockpit">
        <!-- Left Rail: compact 3-line task cards -->
        <aside class="qh-rail panel">
          <div class="qh-rail-head">
            <h3 class="qh-h3">任务卡 <span class="qh-count">{{ overview.cards.length }}</span></h3>
            <button
              v-if="!overview.binding?.read_only_db"
              type="button"
              class="qh-link-btn"
              @click="createCardOpen = !createCardOpen"
            >
              {{ createCardOpen ? '取消' : '+ 新建' }}
            </button>
          </div>

          <form v-if="createCardOpen && !overview.binding?.read_only_db" class="qh-new-card" @submit.prevent="submitCreateCard">
            <input v-model="newCardForm.title" class="qh-input" placeholder="任务卡标题" required :disabled="!canWrite || !!busy" />
            <input v-model="newCardForm.nodeIds" class="qh-input" placeholder="架构节点（逗号分隔）" required :disabled="!canWrite || !!busy" />
            <input v-model="newCardForm.acceptance" class="qh-input" placeholder="验收条件" required :disabled="!canWrite || !!busy" />
            <input v-model="newCardForm.nextStep" class="qh-input" placeholder="下一步" required :disabled="!canWrite || !!busy" />
            <button type="submit" class="btn-ignition px-3 py-1.5 qh-btn-sm w-full" :disabled="!canWrite || !!busy">
              {{ busy === 'create-card' ? '创建中…' : '创建隔离测试卡' }}
            </button>
          </form>

          <div class="qh-card-list">
            <button
              v-for="card in overview.cards"
              :key="card.id"
              type="button"
              class="qh-card-item"
              :class="{ 'is-selected': selectedCardId === card.id }"
              :title="`${card.id} · r${card.revision}`"
              @click="selectCard(card.id)"
            >
              <div class="qh-card-row1">
                <span class="qh-badge" :class="cardStatusClass(card.status)">{{ cardStatusLabel(card.status) }}</span>
                <span class="qh-rev">r{{ card.revision }}</span>
              </div>
              <div class="qh-card-title">{{ card.title }}</div>
              <div class="qh-card-turn">{{ cardTurnCue(card) }}</div>
            </button>

            <p v-if="!overview.cards.length" class="qh-empty">暂无任务卡</p>
          </div>
        </aside>

        <!-- Right Workspace: Card Summary + 3 Focused Tabs -->
        <div class="qh-stage">
          <div v-if="!cardDetail" class="panel p-6 qh-muted">
            点击左侧任务卡查看当前进度、派发模型并交接下一棒。
          </div>

          <template v-else>
            <!-- Compact Card Header -->
            <section class="qh-card-head panel-accent">
              <div class="qh-head-top">
                <div class="qh-head-title-wrap">
                  <span class="qh-badge" :class="cardStatusClass(cardDetail.card.status)">
                    {{ cardStatusLabel(cardDetail.card.status) }}
                  </span>
                  <h2 class="qh-card-h2">{{ cardDetail.card.title }}</h2>
                </div>
                <button
                  type="button"
                  class="qh-mono-chip qh-mono-chip--btn"
                  :title="`点击复制完整任务编号：${cardDetail.card.id}`"
                  @click="copyText(cardDetail.card.id, `已复制任务编号 ${cardDetail.card.id}`)"
                >
                  {{ shortCardId(cardDetail.card.id) }} · r{{ cardDetail.card.revision }}
                </button>
              </div>

              <!-- 3-Signal Strip: Who read what, Who's next, Nodes -->
              <div class="qh-signals">
                <div class="qh-signal">
                  <span class="qh-signal-label">最近接单</span>
                  <div class="qh-signal-val">
                    <template v-if="cardDetail.latest_dispatch">
                      <strong>{{ cardDetail.latest_dispatch.route_label }}</strong>
                      <span class="qh-mono-tag">r{{ cardDetail.latest_dispatch.read_revision }}</span>
                      <span class="qh-badge qh-badge--mini" :class="dispatchBadgeClass(cardDetail.latest_dispatch.status)">
                        {{ dispatchStatusLabel(cardDetail.latest_dispatch.status) }}
                      </span>
                      <span
                        class="qh-sub"
                        :class="cardDetail.latest_dispatch.actual_model ? '' : 'qh-warn-text'"
                      >
                        实际：{{ cardDetail.latest_dispatch.actual_model_display || '未确认' }}
                      </span>
                    </template>
                    <span v-else class="qh-sub">尚未派发（最近提交：{{ cardDetail.card.actor }}）</span>
                  </div>
                </div>

                <div class="qh-signal">
                  <span class="qh-signal-label">下一棒</span>
                  <div class="qh-signal-val">
                    <strong>{{ nextTurnInfo.label }}</strong>
                    <span v-if="nextTurnInfo.statusLabel" class="qh-badge qh-badge--mini" :class="nextTurnInfo.badgeClass">
                      {{ nextTurnInfo.statusLabel }}
                    </span>
                  </div>
                </div>

                <div class="qh-signal">
                  <span class="qh-signal-label">节点</span>
                  <div class="qh-node-list">
                    <span
                      v-for="nodeId in cardDetail.card.node_ids || []"
                      :key="nodeId"
                      class="qh-node-pill"
                      :title="cardDetail.card.node_refs?.[nodeId]?.path || nodeId"
                    >
                      {{ nodeId }}
                    </span>
                  </div>
                </div>
              </div>

              <!-- Concise 2-line Brief -->
              <div class="qh-brief">
                <div class="qh-brief-row">
                  <span class="qh-brief-k">进展</span>
                  <div class="qh-brief-v">
                    <span :class="{ 'qh-clamp-2': !expandCheckpoint }">{{ cardDetail.card.checkpoint || '尚未登记' }}</span>
                    <button
                      v-if="(cardDetail.card.checkpoint || '').length > 110"
                      type="button"
                      class="qh-inline-toggle"
                      @click="expandCheckpoint = !expandCheckpoint"
                    >
                      {{ expandCheckpoint ? '收起' : '展开' }}
                    </button>
                    <span v-if="cardDetail.card.unknowns && cardDetail.card.unknowns !== '无'" class="qh-unknown-pill">
                      未决：{{ cardDetail.card.unknowns }}
                    </span>
                  </div>
                </div>
                <div class="qh-brief-row">
                  <span class="qh-brief-k">下一步</span>
                  <div class="qh-brief-v">{{ cardDetail.card.next_step || '—' }}</div>
                </div>
              </div>
            </section>

            <!-- Partial failure recovery banner (card saved, dispatch failed) -->
            <section
              v-for="failedHandoff in retryableHandoffs"
              :key="failedHandoff.handoff_id"
              class="qh-alert qh-alert--warn space-y-2"
              role="alert"
            >
              <div class="qh-strong">
                卡片已保存为 r{{ failedHandoff.saved_revision }}（{{ cardStatusLabel(failedHandoff.saved_status) }}），下一棒派发失败
              </div>
              <div class="qh-sub">原因：{{ failedHandoff.dispatch_error }}</div>
              <div class="qh-retry-row">
                <select v-model="retryRouteOverrides[failedHandoff.handoff_id]" class="qh-input qh-select-mid">
                  <option v-for="route in allSelectableRoutes" :key="route.route_id" :value="route.route_id">
                    {{ route.label }}（{{ shortCapabilityStatus(route.capability_status) }}）
                  </option>
                </select>
                <button
                  type="button"
                  class="btn-ignition px-3 py-1.5 qh-btn-sm"
                  :disabled="!canWrite || !!busy"
                  @click="submitRetryDispatchOnly(failedHandoff)"
                >
                  {{ busy === 'retry-dispatch' ? '重试中…' : `仅重试派发（读 r${failedHandoff.saved_revision}）` }}
                </button>
              </div>
            </section>

            <!-- 3-Tab Workspace Navigation -->
            <nav class="qh-tabs" role="tablist" aria-label="任务卡操作区">
              <button
                type="button"
                role="tab"
                class="qh-tab"
                :class="{ 'is-active': activeTab === 'dispatch' }"
                :aria-selected="activeTab === 'dispatch'"
                @click="activeTab = 'dispatch'"
              >
                派发与结果
                <span class="qh-tab-badge">{{ cardDetail.dispatches.length }}</span>
              </button>
              <button
                type="button"
                role="tab"
                class="qh-tab"
                :class="{ 'is-active': activeTab === 'handoff' }"
                :aria-selected="activeTab === 'handoff'"
                @click="activeTab = 'handoff'"
              >
                交接下一棒
                <span v-if="conflictState || uncertainHandoff" class="qh-tab-dot qh-tab-dot--warn" title="待处理冲突或重试"></span>
                <span v-else-if="handoffDraft.checkpoint.trim()" class="qh-tab-dot qh-tab-dot--ok" title="草稿已就绪"></span>
              </button>
              <button
                type="button"
                role="tab"
                class="qh-tab"
                :class="{ 'is-active': activeTab === 'history' }"
                :aria-selected="activeTab === 'history'"
                @click="activeTab = 'history'"
              >
                证据与历史
                <span class="qh-tab-badge">r{{ cardDetail.card.revision }}</span>
              </button>
            </nav>

            <!-- TAB 1: Dispatch + Results -->
            <div v-if="activeTab === 'dispatch'" class="qh-tab-panel space-y-4">
              <section class="panel p-4 space-y-3">
                <div v-if="!approvedGoal" class="qh-inline-warn">
                  <span>请先批准项目目标，再派发任务。</span>
                  <button type="button" class="qh-link-btn" @click="emit('open-goal')">打开目标基线</button>
                </div>

                <!-- Primary compact 2-row dispatch form -->
                <div class="qh-dispatch-row1">
                  <label class="qh-field-label qh-grow-2">
                    模型＋客户端
                    <select v-model="dispatchForm.routeId" class="qh-input mt-1" :disabled="!canWrite || !!busy">
                      <optgroup label="四条主组合">
                        <option v-for="route in primaryRoutes" :key="route.route_id" :value="route.route_id">
                          {{ route.display_model }} · {{ route.client_name }}（{{ shortCapabilityStatus(route.capability_status) }}）
                        </option>
                      </optgroup>
                      <optgroup v-if="alternateRoutes.length" label="其他客户端 / 直接 API">
                        <option v-for="route in alternateRoutes" :key="route.route_id" :value="route.route_id">
                          {{ route.label }}（{{ shortCapabilityStatus(route.capability_status) }}）
                        </option>
                      </optgroup>
                    </select>
                  </label>

                  <label class="qh-field-label qh-grow-1">
                    本棒角色
                    <select v-model="dispatchForm.role" class="qh-input mt-1" :disabled="!canWrite || !!busy">
                      <option value="planner">规划/定位</option>
                      <option value="implementer">核查/补充</option>
                      <option value="reviewer">独立复核</option>
                      <option value="acceptor">验收核对</option>
                    </select>
                  </label>

                  <div class="qh-dispatch-cta">
                    <button
                      type="button"
                      class="btn-ignition px-4 py-2 qh-btn-sm"
                      :disabled="!canDispatch"
                      @click="submitDispatch"
                    >
                      {{
                        busy === 'dispatch'
                          ? '派发中…'
                          : selectedDispatchRoute?.dispatch_mode === 'manual_handoff'
                            ? '生成接手指令'
                            : `派发（读 r${cardDetail.card.revision}）`
                      }}
                    </button>
                  </div>
                </div>

                <div class="qh-dispatch-row2">
                  <input
                    v-model="dispatchForm.responsibility"
                    class="qh-input qh-grow-2"
                    placeholder="本棒职责（例如：核对源码行号与交接结论）"
                    :disabled="!canWrite || !!busy"
                  />
                  <button
                    type="button"
                    class="qh-link-btn qh-adv-btn"
                    :aria-expanded="advancedDispatchOpen"
                    @click="advancedDispatchOpen = !advancedDispatchOpen"
                  >
                    高级选项{{ advancedDispatchCount ? ` (${advancedDispatchCount})` : '' }} {{ advancedDispatchOpen ? '▴' : '▾' }}
                  </button>
                </div>

                <div v-if="selectedDispatchRoute?.blocked_reasons?.length" class="qh-inline-warn">
                  <span>{{ selectedDispatchRoute.blocked_reasons.join('；') }}</span>
                </div>

                <!-- Collapsible advanced options -->
                <div v-if="advancedDispatchOpen" class="qh-advanced-box">
                  <div class="grid md:grid-cols-3 gap-3">
                    <label class="qh-field-label">
                      会话策略
                      <select v-model="dispatchForm.sessionMode" class="qh-input mt-1" :disabled="!canWrite || !!busy">
                        <option value="new_session">新会话读卡接手</option>
                        <option value="resume_phoenix_session">续接 Phoenix 会话</option>
                      </select>
                    </label>
                    <label class="qh-field-label">
                      补充说明（选填）
                      <input v-model="dispatchForm.instruction" class="qh-input mt-1" placeholder="附加要求" :disabled="!canWrite || !!busy" />
                    </label>
                    <label class="qh-field-label">
                      额外指定文件（每行一条）
                      <textarea v-model="dispatchForm.targetFiles" rows="1" class="qh-input mt-1" placeholder="例如：present.py" :disabled="!canWrite || !!busy"></textarea>
                    </label>
                  </div>
                </div>
              </section>

              <!-- Dispatch Receipts Stream: latest expanded, older collapsed -->
              <section class="space-y-2.5">
                <div v-if="!cardDetail.dispatches.length" class="panel p-4 qh-muted">
                  暂无派发记录。在上方选择“模型＋客户端”即可派发。
                </div>

                <article
                  v-for="(item, index) in cardDetail.dispatches"
                  :key="item.dispatch_id"
                  class="qh-receipt panel"
                  :class="{ 'qh-receipt--latest': index === 0 }"
                >
                  <!-- Compact header (always visible; click to toggle older entries) -->
                  <div class="qh-receipt-head" @click="toggleReceipt(item.dispatch_id, index)">
                    <div class="qh-receipt-main">
                      <span class="qh-badge" :class="dispatchBadgeClass(item.status)">
                        {{ dispatchStatusLabel(item.status) }}
                      </span>
                      <strong class="qh-receipt-route">{{ item.route_label }}</strong>
                      <span class="qh-mono-tag">读 r{{ item.read_revision }}</span>
                      <span v-if="item.elapsed_seconds != null" class="qh-sub">
                        {{ Number(item.elapsed_seconds).toFixed(1) }}s
                      </span>
                      <span class="qh-sub" :class="item.actual_model ? '' : 'qh-warn-text'">
                        实际：{{ item.actual_model_display || '未确认' }}
                      </span>
                    </div>
                    <button type="button" class="qh-link-btn" @click.stop="toggleReceipt(item.dispatch_id, index)">
                      {{ isReceiptExpanded(item.dispatch_id, index) ? '收起 ▴' : '展开 ▸' }}
                    </button>
                  </div>

                  <!-- Expanded receipt body -->
                  <div v-if="isReceiptExpanded(item.dispatch_id, index)" class="qh-receipt-body">
                    <p v-if="item.error" class="qh-alert qh-alert--error">{{ item.error }}</p>

                    <div class="qh-receipt-actions">
                      <button
                        v-if="item.response_text && !overview.binding?.read_only_db"
                        type="button"
                        class="btn-ignition px-3 py-1.5 qh-btn-sm"
                        @click="applyDispatchToDraft(item, { switchTab: true })"
                      >
                        填入交接草稿 →
                      </button>
                      <button
                        v-if="item.response_text"
                        type="button"
                        class="btn-tech px-3 py-1.5 qh-btn-sm"
                        @click="copyText(item.response_text, '返回结果已复制。')"
                      >
                        复制结果
                      </button>
                      <button
                        v-if="item.manual_instruction"
                        type="button"
                        class="btn-ignition px-3 py-1.5 qh-btn-sm"
                        @click="copyText(item.manual_instruction, '接手指令已复制到剪贴板。')"
                      >
                        复制接手指令
                      </button>
                      <button
                        v-if="item.manual_instruction && !overview.binding?.read_only_db"
                        type="button"
                        class="btn-tech px-3 py-1.5 qh-btn-sm"
                        @click="openHandoffForManualPaste"
                      >
                        粘贴外部回执 →
                      </button>
                      <button
                        type="button"
                        class="qh-link-btn ml-auto"
                        @click="toggleMeta(item.dispatch_id)"
                      >
                        {{ expandedMeta[item.dispatch_id] ? '隐藏回执详情 ▴' : '回执详情 ▸' }}
                      </button>
                    </div>

                    <pre v-if="item.response_text" class="qh-output">{{ item.response_text }}</pre>
                    <pre v-else-if="item.manual_instruction" class="qh-output">{{ item.manual_instruction }}</pre>

                    <div v-if="expandedMeta[item.dispatch_id]" class="qh-meta-box">
                      <div><strong>本棒职责：</strong>{{ item.responsibility }}</div>
                      <div>
                        <strong>模型核对：</strong>请求 <code>{{ item.requested_model || '未配置' }}</code> ·
                        实际 <code>{{ item.actual_model_display || '未确认' }}</code> ·
                        {{ routeKindLabel(item.route_kind) }} ·
                        {{ item.session_mode === 'manual_handoff' ? '人工接手' : item.session_mode === 'new_session' ? '新会话读卡' : '续接会话' }}
                      </div>
                      <div class="qh-receipt-line">
                        <span>
                          派发号 <code>{{ item.dispatch_id }}</code>
                          <template v-if="item.phoenix_run_id"> · 运行号 <code>{{ item.phoenix_run_id }}</code></template>
                          <template v-if="item.phoenix_job_id"> · 作业号 <code>{{ item.phoenix_job_id }}</code></template>
                          <template v-if="item.native_session_id"> · 原生会话 <code>{{ item.native_session_id }}</code></template>
                        </span>
                        <button
                          v-if="item.phoenix_run_id || item.dispatch_id"
                          type="button"
                          class="qh-mini-copy"
                          @click="copyText(item.phoenix_run_id || item.dispatch_id, '编号已复制。')"
                        >
                          复制编号
                        </button>
                      </div>
                      <div>根目录 <code>{{ item.project_root }}</code> · 起始目录 <code>{{ item.dispatch_origin_cwd }}</code></div>
                    </div>
                  </div>
                </article>
              </section>
            </div>

            <!-- TAB 2: One-Action Handoff -->
            <div v-if="activeTab === 'handoff'" class="qh-tab-panel space-y-4">
              <section class="panel p-4 space-y-3">
                <div class="qh-handoff-head">
                  <div class="qh-handoff-meta">
                    <span class="qh-mono-chip">基于 r{{ handoffDraft.expectedRevision }} 提交</span>
                    <span
                      v-if="handoffDraft.expectedRevision !== cardDetail.card.revision"
                      class="qh-badge qh-badge--warn"
                    >
                      当前最新 r{{ cardDetail.card.revision }}
                    </span>
                  </div>
                  <button
                    v-if="!overview.binding?.read_only_db"
                    type="button"
                    class="qh-link-btn"
                    @click="pasteJsonOpen = !pasteJsonOpen"
                  >
                    {{ pasteJsonOpen ? '收起 JSON 粘贴' : '粘贴外部 JSON ▾' }}
                  </button>
                </div>

                <p v-if="overview.binding?.read_only_db" class="qh-inline-warn">
                  <span>只读参照库，禁止回写；如需交接演练请切换到隔离库。</span>
                </p>

                <!-- Conflict preservation banner -->
                <div v-if="conflictState" class="qh-alert qh-alert--warn space-y-2" role="alert">
                  <div class="qh-strong">
                    版本冲突：草稿基于 r{{ conflictState.expectedRevision }}，卡片已更新至 r{{ conflictState.currentRevision }}（草稿已保留）
                  </div>
                  <div v-if="conflictState.currentCard" class="qh-conflict-diff">
                    <div><strong>最新 r{{ conflictState.currentCard.revision }}</strong> · {{ conflictState.currentCard.actor }}（{{ cardStatusLabel(conflictState.currentCard.status) }}）</div>
                    <div class="mt-1 whitespace-pre-wrap">{{ conflictState.currentCard.checkpoint }}</div>
                  </div>
                  <button type="button" class="btn-tech px-3 py-1.5 qh-btn-sm" @click="rebaseDraftAfterConflict">
                    对齐到最新 r{{ conflictState.currentRevision }}（保留草稿）
                  </button>
                </div>

                <!-- Uncertain / idempotent retry banner -->
                <div v-if="uncertainHandoff" class="qh-alert qh-alert--warn space-y-2" role="alert">
                  <div class="qh-strong">本次交接回执未确认，未自动重发。</div>
                  <div class="qh-sub">请求号：<code>{{ uncertainHandoff.cardRequestId }}</code></div>
                  <button type="button" class="btn-tech px-3 py-1.5 qh-btn-sm" :disabled="!!busy" @click="retryUncertainHandoff">
                    原样重试（找回原回执）
                  </button>
                </div>

                <!-- External JSON paste (Antigravity manual handoff) -->
                <div v-if="pasteJsonOpen && !overview.binding?.read_only_db" class="qh-advanced-box space-y-2">
                  <textarea
                    v-model="pasteJsonText"
                    rows="3"
                    class="qh-input"
                    placeholder="粘贴 Antigravity 等外部客户端返回的 JSON 对象"
                  ></textarea>
                  <div class="flex gap-2">
                    <button type="button" class="btn-tech px-3 py-1 qh-btn-sm" @click="applyPastedJson">解析并填入草稿</button>
                    <button type="button" class="qh-link-btn" @click="pasteJsonOpen = false">取消</button>
                  </div>
                </div>

                <fieldset :disabled="!canWrite || !!busy || overview.binding?.read_only_db" class="space-y-3">
                  <div class="grid md:grid-cols-2 gap-3">
                    <label class="qh-field-label">
                      本棒提交者
                      <input v-model="handoffDraft.cardActor" class="qh-input mt-1" required />
                    </label>
                    <label class="qh-field-label">
                      下一棒（模型＋客户端）
                      <select v-model="handoffDraft.targetRouteId" class="qh-input mt-1">
                        <option value="">仅保存卡片，不立即派发</option>
                        <optgroup label="四条主组合">
                          <option v-for="route in primaryRoutes" :key="route.route_id" :value="route.route_id">
                            {{ route.display_model }} · {{ route.client_name }}（{{ shortCapabilityStatus(route.capability_status) }}）
                          </option>
                        </optgroup>
                        <optgroup v-if="alternateRoutes.length" label="其他客户端 / 直接 API">
                          <option v-for="route in alternateRoutes" :key="route.route_id" :value="route.route_id">
                            {{ route.label }}
                          </option>
                        </optgroup>
                      </select>
                    </label>
                  </div>

                  <label class="qh-field-label">
                    本棒结论（checkpoint）
                    <textarea v-model="handoffDraft.checkpoint" rows="4" class="qh-input mt-1" required></textarea>
                  </label>

                  <label class="qh-field-label">
                    下一步（next_step）
                    <textarea v-model="handoffDraft.nextStep" rows="2" class="qh-input mt-1" required></textarea>
                  </label>

                  <div>
                    <button type="button" class="qh-link-btn" @click="handoffExtraOpen = !handoffExtraOpen">
                      证据引用（{{ draftEvidenceCount }}）与未决问题 {{ handoffExtraOpen ? '▴' : '▾' }}
                    </button>
                    <div v-if="handoffExtraOpen" class="grid md:grid-cols-2 gap-3 mt-2">
                      <label class="qh-field-label">
                        证据引用（每行一条）
                        <textarea v-model="handoffDraft.evidenceText" rows="3" class="qh-input mt-1"></textarea>
                      </label>
                      <label class="qh-field-label">
                        未决问题 / 阻塞
                        <textarea v-model="handoffDraft.unknowns" rows="3" class="qh-input mt-1"></textarea>
                      </label>
                    </div>
                  </div>

                  <div class="qh-handoff-actions">
                    <button
                      type="button"
                      class="btn-tech px-4 py-2 qh-btn-sm"
                      :disabled="!canSubmitHandoff"
                      @click="submitHandoff('return_to_previous')"
                    >
                      {{ busy === 'handoff-return_to_previous' ? '交还中…' : '交还上一位补充（→ 进行中）' }}
                    </button>
                    <button
                      type="button"
                      class="btn-ignition px-4 py-2 qh-btn-sm"
                      :disabled="!canSubmitHandoff"
                      @click="submitHandoff('submit_for_review')"
                    >
                      {{ busy === 'handoff-submit_for_review' ? '提交中…' : '提交下一位复核（→ 待复核）' }}
                    </button>
                  </div>
                </fieldset>

                <details v-if="cardDetail.handoffs?.length" class="qh-handoff-history">
                  <summary class="qh-link-summary">历史交接回执（{{ cardDetail.handoffs.length }}）</summary>
                  <ul class="qh-history-list mt-2">
                    <li v-for="h in cardDetail.handoffs" :key="h.handoff_id" class="qh-history-row">
                      <div class="qh-history-top">
                        <strong>{{ h.action_label }}</strong>
                        <span class="qh-mono-tag">r{{ h.saved_revision }}</span>
                        <span class="qh-badge qh-badge--mini" :class="cardStatusClass(h.saved_status)">
                          {{ cardStatusLabel(h.saved_status) }}
                        </span>
                        <span class="qh-sub">{{ handoffStatusLabel(h.handoff_status) }}</span>
                      </div>
                      <div class="qh-sub break-all">
                        交接号 <code>{{ h.handoff_id }}</code> · 请求号 <code>{{ h.card_request_id }}</code>
                        <template v-if="h.dispatch_id"> · 下一棒 <code>{{ h.dispatch_id }}</code>（{{ h.target_route_label }}）</template>
                      </div>
                    </li>
                  </ul>
                </details>
              </section>
            </div>

            <!-- TAB 3: Evidence & Revision History -->
            <div v-if="activeTab === 'history'" class="qh-tab-panel space-y-3">
              <section class="panel p-4 space-y-3">
                <div class="grid md:grid-cols-2 gap-4">
                  <div>
                    <h4 class="qh-h4">任务目标</h4>
                    <p class="qh-body mt-1 whitespace-pre-wrap">{{ cardDetail.card.goal || cardDetail.card.title }}</p>
                  </div>
                  <div>
                    <h4 class="qh-h4">验收条件</h4>
                    <p class="qh-body mt-1 whitespace-pre-wrap">{{ cardDetail.card.acceptance || '—' }}</p>
                  </div>
                </div>

                <div class="qh-divider"></div>

                <div>
                  <h4 class="qh-h4">关联架构节点</h4>
                  <div class="qh-node-table mt-2">
                    <div v-for="nodeId in cardDetail.card.node_ids || []" :key="nodeId" class="qh-node-row">
                      <code>{{ nodeId }}</code>
                      <span class="qh-sub">{{ cardDetail.card.node_refs?.[nodeId]?.path || '—' }}</span>
                    </div>
                  </div>
                </div>

                <div class="qh-divider"></div>

                <div>
                  <h4 class="qh-h4">证据引用（{{ (cardDetail.card.evidence || []).length }}）</h4>
                  <ul v-if="(cardDetail.card.evidence || []).length" class="qh-bullet mt-2">
                    <li v-for="(ev, idx) in cardDetail.card.evidence || []" :key="idx">{{ ev }}</li>
                  </ul>
                  <p v-else class="qh-sub mt-1">暂无证据引用</p>
                </div>

                <div class="qh-divider"></div>

                <div>
                  <h4 class="qh-h4">修订历史（{{ (cardDetail.card.history || []).length }}）</h4>
                  <ul class="qh-history-list mt-2">
                    <li v-for="h in cardDetail.card.history || []" :key="h.revision" class="qh-history-row">
                      <div class="qh-history-top">
                        <span class="qh-mono-tag">r{{ h.revision }}</span>
                        <strong>{{ h.actor }}</strong>
                        <span class="qh-sub">{{ displayTime(h.updated_at) }}</span>
                      </div>
                      <div class="qh-sub">
                        变更：{{ (h.changed_fields || []).join(', ') || '—' }} · <code>{{ h.request_id }}</code>
                      </div>
                    </li>
                  </ul>
                </div>

                <div class="qh-divider"></div>

                <details>
                  <summary class="qh-link-summary">交接 Markdown 原文</summary>
                  <div class="mt-2 space-y-2">
                    <button type="button" class="btn-tech px-3 py-1 qh-btn-sm" @click="copyText(cardDetail.handoff_markdown, '交接 Markdown 已复制。')">
                      复制 Markdown
                    </button>
                    <pre class="qh-output">{{ cardDetail.handoff_markdown }}</pre>
                  </div>
                </details>
              </section>
            </div>
          </template>
        </div>
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import quantApi from '../quantApi.js'
import { displayTime, splitLines, taskErrorText } from '../taskBoardState.js'

const props = defineProps({
  project: { type: Object, required: true },
  approvedGoal: { type: Object, default: null },
  canWrite: { type: Boolean, default: false },
})
const emit = defineEmits(['bound', 'status', 'open-goal'])

const overview = ref({ bound: false, binding: null, atlas: null, cards: [], routes: { primary_routes: [], alternate_routes: [] }, worker: {} })
const selectedCardId = ref('')
const cardDetail = ref(null)
const loading = ref(false)
const busy = ref('')
const error = ref('')
const notice = ref('')
const conflictState = ref(null)
const uncertainHandoff = ref(null)
const pasteJsonText = ref('')
const retryRouteOverrides = ref({})

// Focused UI disclosure states
const capabilityDrawerOpen = ref(false)
const createCardOpen = ref(false)
const activeTab = ref('dispatch')
const expandCheckpoint = ref(false)
const advancedDispatchOpen = ref(false)
const pasteJsonOpen = ref(false)
const handoffExtraOpen = ref(false)
const receiptToggles = ref({})
const expandedMeta = ref({})

const bindForm = ref({
  projectRoot: 'D:\\quant_stock',
  taskDbPath: '',
  readOnlyDb: true,
})
const newCardForm = ref({
  title: '',
  nodeIds: 'pool.naming,pool.deliver',
  acceptance: '返回精确源码路径、行号与 SHA-256 依据',
  nextStep: '核对 present.py 与 runner.py 的命名规则调用关系',
})
const dispatchForm = ref({
  routeId: 'codex-astra-discussion',
  role: 'reviewer',
  sessionMode: 'new_session',
  responsibility: '独立核对所读修订对应的源码文件定位依据与结论',
  instruction: '',
  targetFiles: '',
})
const handoffDraft = ref({
  expectedRevision: 1,
  cardActor: '',
  checkpoint: '',
  evidenceText: '',
  unknowns: '',
  nextStep: '',
  targetRouteId: 'qwen-qwen4-max',
  sourceDispatchId: '',
})

let pollTimer = null
let alive = true

const primaryRoutes = computed(() => overview.value.routes?.primary_routes || [])
const alternateRoutes = computed(() => overview.value.routes?.alternate_routes || [])
const allSelectableRoutes = computed(() => [...primaryRoutes.value, ...alternateRoutes.value])
const selectedDispatchRoute = computed(() => allSelectableRoutes.value.find((r) => r.route_id === dispatchForm.value.routeId) || null)

const shortCapabilityStatus = (status) => ({
  实际完成自动派发并收回结果: '自动可用',
  人工接手: '人工接手',
  未验证: '未验证',
})[status] || status || '未验证'

const routeCountsSummary = computed(() => {
  const routes = primaryRoutes.value
  const autoCount = routes.filter((r) => r.capability_status === '实际完成自动派发并收回结果').length
  const manualCount = routes.filter((r) => r.capability_status === '人工接手').length
  const unverifiedCount = routes.length - autoCount - manualCount
  const parts = [`${autoCount} 自动`, `${manualCount} 人工`]
  if (unverifiedCount > 0) parts.push(`${unverifiedCount} 未验证`)
  return parts.join(' / ')
})
const hasReverifyNeeded = computed(() => primaryRoutes.value.some((r) => r.needs_reverification))

const advancedDispatchCount = computed(() => {
  let n = 0
  if (dispatchForm.value.sessionMode !== 'new_session') n += 1
  if (dispatchForm.value.instruction.trim()) n += 1
  if (dispatchForm.value.targetFiles.trim()) n += 1
  return n
})
const draftEvidenceCount = computed(() => splitLines(handoffDraft.value.evidenceText).length)

const retryableHandoffs = computed(() => (cardDetail.value?.handoffs || []).filter((item) => item.can_retry_dispatch_only))
const canDispatch = computed(() => {
  if (!props.canWrite || !!busy.value || !props.approvedGoal || !selectedDispatchRoute.value) return false
  if (!dispatchForm.value.responsibility.trim()) return false
  return selectedDispatchRoute.value.dispatch_mode === 'manual_handoff' || selectedDispatchRoute.value.enabled === true
})
const canSubmitHandoff = computed(() => (
  props.canWrite
  && !busy.value
  && !overview.value.binding?.read_only_db
  && !!handoffDraft.value.cardActor.trim()
  && !!handoffDraft.value.checkpoint.trim()
  && !!handoffDraft.value.nextStep.trim()
))

const nextTurnInfo = computed(() => {
  const detail = cardDetail.value
  if (!detail) return { label: '—', statusLabel: '', badgeClass: '' }
  if (detail.latest_dispatch && detail.latest_dispatch.read_revision === detail.card.revision) {
    return {
      label: detail.latest_dispatch.route_label,
      statusLabel: dispatchStatusLabel(detail.latest_dispatch.status),
      badgeClass: dispatchBadgeClass(detail.latest_dispatch.status),
    }
  }
  const latestHandoff = detail.handoffs?.[0]
  if (latestHandoff && latestHandoff.saved_revision === detail.card.revision && latestHandoff.target_route_label) {
    return { label: latestHandoff.target_route_label, statusLabel: '', badgeClass: '' }
  }
  return { label: detail.card.status === 'done' ? '已完成' : '待指定', statusLabel: '', badgeClass: '' }
})

const shortCardId = (id) => {
  const value = String(id || '')
  return value.length > 16 ? `${value.slice(0, 12)}…` : value
}

const shortLabel = (text) => {
  if (!text) return ''
  return String(text).replace(/\s*\(.*?\)\s*/g, '').trim()
}

const cardTurnCue = (card) => {
  if (card.latest_dispatch && ['queued', 'claimed', 'dispatching', 'running'].includes(card.latest_dispatch.status)) {
    return `● 执行中 · ${shortLabel(card.latest_dispatch.route_label)}`
  }
  if (card.next_assignee) return `下一棒：${shortLabel(card.next_assignee)}`
  if (card.latest_dispatch) return `${shortLabel(card.latest_dispatch.route_label)} · 读 r${card.latest_dispatch.read_revision}`
  return `提交：${card.actor}`
}

const isReceiptExpanded = (dispatchId, index) => {
  if (Object.hasOwn(receiptToggles.value, dispatchId)) return receiptToggles.value[dispatchId]
  return index === 0
}
const toggleReceipt = (dispatchId, index) => {
  receiptToggles.value = {
    ...receiptToggles.value,
    [dispatchId]: !isReceiptExpanded(dispatchId, index),
  }
}
const toggleMeta = (dispatchId) => {
  expandedMeta.value = {
    ...expandedMeta.value,
    [dispatchId]: !expandedMeta.value[dispatchId],
  }
}

const cardStatusLabel = (status) => ({
  open: '待排查',
  in_progress: '进行中',
  review: '待复核',
  done: '已完成',
})[status] || status || '未知'

const cardStatusClass = (status) => ({
  open: 'qh-badge--neutral',
  in_progress: 'qh-badge--warn',
  review: 'qh-badge--info',
  done: 'qh-badge--ok',
})[status] || 'qh-badge--neutral'

const dispatchStatusLabel = (status) => ({
  queued: '已排队',
  claimed: '已领取',
  dispatching: '派发中',
  running: '执行中',
  completed: '已收回',
  failed: '派发失败',
  cancelled: '已取消',
  dispatch_unknown: '结果未知',
  blocked: '已阻塞',
  manual_handoff: '人工接手',
})[status] || status || '未知'

const dispatchBadgeClass = (status) => ({
  completed: 'qh-badge--ok',
  manual_handoff: 'qh-badge--info',
  failed: 'qh-badge--error',
  blocked: 'qh-badge--error',
  dispatch_unknown: 'qh-badge--warn',
  queued: 'qh-badge--warn',
  running: 'qh-badge--info',
})[status] || 'qh-badge--neutral'

const capabilityBadgeClass = (status) => ({
  实际完成自动派发并收回结果: 'qh-badge--ok',
  人工接手: 'qh-badge--info',
  未验证: 'qh-badge--warn',
})[status] || 'qh-badge--neutral'

const handoffStatusLabel = (status) => ({
  completed: '已保存并派发',
  manual_handoff_ready: '已保存，待人工接手',
  saved_dispatch_failed: '已保存，派发失败',
})[status] || status

const routeKindLabel = (kind) => ({
  native_client: '原生客户端',
  manual_handoff: '人工接手',
  direct_api: '直接 API',
  alternate_client: '其他客户端',
})[kind] || kind

const syncDraftFromCard = (detail, { preserveIfDirty = false } = {}) => {
  if (!detail?.card) return
  if (preserveIfDirty && (handoffDraft.value.checkpoint.trim() || conflictState.value)) return
  const card = detail.card
  handoffDraft.value = {
    expectedRevision: card.revision,
    cardActor: detail.latest_dispatch?.route_label || card.actor || 'local_owner',
    checkpoint: '',
    evidenceText: (card.evidence || []).join('\n'),
    unknowns: card.unknowns || '',
    nextStep: card.next_step || '',
    targetRouteId: detail.latest_dispatch?.route_id === 'codex-astra-discussion' ? 'qwen-qwen4-max' : 'codex-astra-discussion',
    sourceDispatchId: detail.latest_dispatch?.dispatch_id || '',
  }
}

const loadOverview = async ({ preserveSelection = true } = {}) => {
  if (!props.project?.project_id) return
  loading.value = true
  try {
    const data = await quantApi.project(props.project.project_id)
    if (!alive) return
    overview.value = data
    emit('status', { bound: !!data.bound })
    if (data.bound) {
      const targetId = preserveSelection && selectedCardId.value && data.cards.some((c) => c.id === selectedCardId.value)
        ? selectedCardId.value
        : (data.cards[0]?.id || '')
      selectedCardId.value = targetId
      if (targetId) await loadCard(targetId, { preserveDraft: preserveSelection })
      else cardDetail.value = null
    } else {
      selectedCardId.value = ''
      cardDetail.value = null
    }
  } catch (failure) {
    if (alive) error.value = taskErrorText(failure)
  } finally {
    if (alive) loading.value = false
  }
}

const loadCard = async (externalTaskId, { preserveDraft = false } = {}) => {
  if (!props.project?.project_id || !externalTaskId) return
  const detail = await quantApi.card(props.project.project_id, externalTaskId)
  if (!alive || selectedCardId.value !== externalTaskId) return
  cardDetail.value = detail
  for (const h of detail.handoffs || []) {
    if (h.can_retry_dispatch_only && !retryRouteOverrides.value[h.handoff_id]) {
      retryRouteOverrides.value[h.handoff_id] = h.target_route_id || 'codex-astra-discussion'
    }
  }
  syncDraftFromCard(detail, { preserveIfDirty: preserveDraft })
}

const selectCard = async (externalTaskId) => {
  selectedCardId.value = externalTaskId
  conflictState.value = null
  uncertainHandoff.value = null
  expandCheckpoint.value = false
  receiptToggles.value = {}
  expandedMeta.value = {}
  error.value = ''
  notice.value = ''
  try {
    await loadCard(externalTaskId, { preserveDraft: false })
  } catch (failure) {
    error.value = taskErrorText(failure)
  }
}

const refreshAll = async () => {
  error.value = ''
  await loadOverview({ preserveSelection: true })
}

const submitBind = async () => {
  if (!props.canWrite || busy.value) return
  busy.value = 'bind'
  error.value = ''
  notice.value = ''
  try {
    const payload = {
      expected_version: props.project.version,
      project_root: bindForm.value.projectRoot.trim(),
      read_only_db: bindForm.value.readOnlyDb,
      ...(bindForm.value.taskDbPath.trim() ? { task_db_path: bindForm.value.taskDbPath.trim() } : {}),
    }
    await quantApi.bind(props.project.project_id, payload)
    notice.value = '已绑定量化项目根目录。'
    emit('bound')
    await loadOverview({ preserveSelection: false })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const submitCreateCard = async () => {
  if (!props.canWrite || busy.value) return
  busy.value = 'create-card'
  error.value = ''
  notice.value = ''
  try {
    const nodeIds = newCardForm.value.nodeIds.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean)
    const res = await quantApi.createCard(props.project.project_id, {
      actor: 'local_owner',
      title: newCardForm.value.title.trim(),
      goal: newCardForm.value.title.trim(),
      node_ids: nodeIds,
      acceptance: newCardForm.value.acceptance.trim(),
      next_step: newCardForm.value.nextStep.trim(),
      boundaries: '隔离测试卡；仅读指定源码和隔离任务库。',
    })
    const createdId = res?.data?.card?.id
    newCardForm.value.title = ''
    createCardOpen.value = false
    notice.value = `已创建任务卡 ${createdId}（r1）。`
    selectedCardId.value = createdId || ''
    await loadOverview({ preserveSelection: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const submitDispatch = async () => {
  if (!canDispatch.value || !cardDetail.value) return
  busy.value = 'dispatch'
  error.value = ''
  notice.value = ''
  try {
    const res = await quantApi.dispatch(props.project.project_id, cardDetail.value.card.id, {
      route_id: dispatchForm.value.routeId,
      role: dispatchForm.value.role,
      responsibility: dispatchForm.value.responsibility.trim(),
      read_revision: cardDetail.value.card.revision,
      instruction: dispatchForm.value.instruction.trim(),
      target_files: splitLines(dispatchForm.value.targetFiles),
      session_mode: dispatchForm.value.sessionMode,
    })
    const dispatch = res?.data?.dispatch
    notice.value = dispatch?.dispatch_mode === 'manual_handoff'
      ? `已生成 ${dispatch.route_label} 接手指令（读 r${dispatch.read_revision}）。`
      : `已派发给 ${dispatch?.route_label}（读 r${dispatch?.read_revision}）。`
    receiptToggles.value = {}
    await loadOverview({ preserveSelection: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const applyDispatchToDraft = (item, { switchTab = false } = {}) => {
  const suggestion = item.suggested_update || {}
  const existingEvidence = splitLines(handoffDraft.value.evidenceText)
  const suggestedEvidence = Array.isArray(suggestion.evidence) ? suggestion.evidence : []
  const mergedEvidence = [...new Set([...existingEvidence, ...suggestedEvidence])]
  handoffDraft.value = {
    ...handoffDraft.value,
    expectedRevision: cardDetail.value?.card?.revision || item.read_revision,
    cardActor: suggestion.actor || `${item.requested_model || item.route_label} (${item.client_name})`,
    checkpoint: suggestion.checkpoint || item.response_text,
    evidenceText: mergedEvidence.join('\n'),
    unknowns: suggestion.unknowns ?? handoffDraft.value.unknowns,
    nextStep: suggestion.next_step || handoffDraft.value.nextStep,
    sourceDispatchId: item.dispatch_id,
  }
  if (suggestedEvidence.length || suggestion.unknowns) handoffExtraOpen.value = true
  if (switchTab) activeTab.value = 'handoff'
  notice.value = `已填入 ${item.route_label}（r${item.read_revision}）的返回结果，确认后可交接。`
}

const openHandoffForManualPaste = () => {
  activeTab.value = 'handoff'
  pasteJsonOpen.value = true
}

const applyPastedJson = () => {
  error.value = ''
  try {
    const parsed = JSON.parse(pasteJsonText.value)
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('请粘贴 JSON 对象')
    if (parsed.task_id && cardDetail.value && parsed.task_id !== cardDetail.value.card.id) {
      throw new Error(`task_id (${parsed.task_id}) 与当前卡片 (${cardDetail.value.card.id}) 不一致`)
    }
    const evidenceList = Array.isArray(parsed.evidence) ? parsed.evidence : splitLines(handoffDraft.value.evidenceText)
    handoffDraft.value = {
      ...handoffDraft.value,
      expectedRevision: Number.isInteger(parsed.expected_revision) ? parsed.expected_revision : handoffDraft.value.expectedRevision,
      cardActor: parsed.actor || handoffDraft.value.cardActor || 'Gemini 4 Neon (Antigravity)',
      checkpoint: parsed.checkpoint || handoffDraft.value.checkpoint,
      evidenceText: evidenceList.join('\n'),
      unknowns: parsed.unknowns ?? handoffDraft.value.unknowns,
      nextStep: parsed.next_step || handoffDraft.value.nextStep,
    }
    pasteJsonText.value = ''
    pasteJsonOpen.value = false
    if (evidenceList.length || parsed.unknowns) handoffExtraOpen.value = true
    notice.value = '已解析外部 JSON 并填入交接草稿。'
  } catch (failure) {
    error.value = `JSON 解析失败：${failure.message}`
  }
}

const executeHandoff = async ({ action, payload, idempotencyKey, cardRequestId }) => {
  busy.value = `handoff-${action}`
  error.value = ''
  notice.value = ''
  try {
    const res = await quantApi.handoff(
      props.project.project_id,
      cardDetail.value.card.id,
      payload,
      { idempotencyKey },
    )
    conflictState.value = null
    uncertainHandoff.value = null
    const handoff = res?.data?.handoff
    const card = res?.data?.card
    const replayTag = res?.replayed ? '（已找回原回执）' : ''
    if (handoff?.handoff_status === 'saved_dispatch_failed') {
      notice.value = ''
      error.value = `已保存 r${card.revision}（${cardStatusLabel(card.status)}），但派发下一棒失败：${handoff.dispatch_error}`
    } else if (handoff?.handoff_status === 'manual_handoff_ready') {
      notice.value = `交接成功${replayTag}：r${card.revision}（${cardStatusLabel(card.status)}），已生成 ${handoff.target_route_label} 接手指令。`
      activeTab.value = 'dispatch'
    } else {
      const targetInfo = handoff?.dispatch_id ? ` → 已派发 ${handoff.target_route_label}` : ''
      notice.value = `交接成功${replayTag}：r${card.revision}（${cardStatusLabel(card.status)}）${targetInfo}`
      if (handoff?.dispatch_id) activeTab.value = 'dispatch'
    }
    receiptToggles.value = {}
    await loadOverview({ preserveSelection: true })
    if (cardDetail.value) syncDraftFromCard(cardDetail.value, { preserveIfDirty: false })
  } catch (failure) {
    if (failure?.code === 'quant_revision_conflict') {
      conflictState.value = {
        expectedRevision: failure.detail?.expected_revision ?? payload.expected_revision,
        currentRevision: failure.detail?.current_revision ?? null,
        currentCard: failure.detail?.current_card ?? null,
        message: failure.message,
      }
      error.value = `版本冲突：${failure.message} 草稿已保留。`
    } else if (failure?.uncertain) {
      uncertainHandoff.value = { action, payload, idempotencyKey, cardRequestId }
      error.value = taskErrorText(failure)
    } else {
      error.value = taskErrorText(failure)
    }
  } finally {
    busy.value = ''
  }
}

const submitHandoff = async (action) => {
  if (!canSubmitHandoff.value || !cardDetail.value) return
  const idempotencyKey = globalThis.crypto.randomUUID()
  const cardRequestId = `phoenix-handoff-${idempotencyKey}`
  const payload = {
    action,
    expected_revision: handoffDraft.value.expectedRevision,
    card_actor: handoffDraft.value.cardActor.trim(),
    checkpoint: handoffDraft.value.checkpoint.trim(),
    evidence: splitLines(handoffDraft.value.evidenceText),
    unknowns: handoffDraft.value.unknowns.trim(),
    next_step: handoffDraft.value.nextStep.trim(),
    card_request_id: cardRequestId,
    ...(handoffDraft.value.targetRouteId ? { target_route_id: handoffDraft.value.targetRouteId } : {}),
    ...(handoffDraft.value.sourceDispatchId ? { source_dispatch_id: handoffDraft.value.sourceDispatchId } : {}),
  }
  await executeHandoff({ action, payload, idempotencyKey, cardRequestId })
}

const retryUncertainHandoff = async () => {
  if (!uncertainHandoff.value || busy.value) return
  await executeHandoff(uncertainHandoff.value)
}

const rebaseDraftAfterConflict = async () => {
  if (!conflictState.value) return
  const latestRev = conflictState.value.currentRevision
  conflictState.value = null
  error.value = ''
  await loadOverview({ preserveSelection: true })
  if (latestRev) handoffDraft.value.expectedRevision = latestRev
  notice.value = `草稿基线已对齐到 r${handoffDraft.value.expectedRevision}，内容已保留。`
}

const submitRetryDispatchOnly = async (handoff) => {
  if (!props.canWrite || busy.value) return
  busy.value = 'retry-dispatch'
  error.value = ''
  notice.value = ''
  try {
    await quantApi.retryDispatch(props.project.project_id, handoff.handoff_id, {
      override_route_id: retryRouteOverrides.value[handoff.handoff_id] || handoff.target_route_id,
    })
    notice.value = `已重试派发（沿用已保存修订 r${handoff.saved_revision}）。`
    activeTab.value = 'dispatch'
    receiptToggles.value = {}
    await loadOverview({ preserveSelection: true })
  } catch (failure) {
    error.value = taskErrorText(failure)
  } finally {
    busy.value = ''
  }
}

const copyText = async (content, successMessage = '已复制到剪贴板。') => {
  try {
    await globalThis.navigator?.clipboard?.writeText(content)
    notice.value = successMessage
  } catch {
    notice.value = '浏览器未授予剪贴板权限，请手动选择复制。'
  }
}

const hasActiveDispatches = computed(() => (cardDetail.value?.dispatches || []).some(
  (item) => ['queued', 'claimed', 'dispatching', 'running'].includes(item.status),
))

watch(() => props.project?.project_id, () => {
  selectedCardId.value = ''
  cardDetail.value = null
  conflictState.value = null
  uncertainHandoff.value = null
  capabilityDrawerOpen.value = false
  createCardOpen.value = false
  activeTab.value = 'dispatch'
  receiptToggles.value = {}
  expandedMeta.value = {}
  error.value = ''
  notice.value = ''
  loadOverview({ preserveSelection: false })
}, { immediate: true })

onMounted(() => {
  pollTimer = setInterval(() => {
    if (!alive || busy.value || loading.value || globalThis.document?.visibilityState === 'hidden') return
    if (overview.value.bound && hasActiveDispatches.value && selectedCardId.value) {
      loadCard(selectedCardId.value, { preserveDraft: true }).catch(() => {})
    }
  }, 2000)
})

onUnmounted(() => {
  alive = false
  clearInterval(pollTimer)
})
</script>

<style scoped>
.qh-root { display: flex; flex-direction: column; gap: 12px; }
.qh-unbound-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; }
.qh-h2 { font-size: 18px; font-weight: 700; color: var(--ink); margin: 0; }
.qh-h3 { font-size: 14px; font-weight: 700; color: var(--ink); margin: 0; display: inline-flex; align-items: center; gap: 6px; }
.qh-h4 { font-size: 13px; font-weight: 700; color: var(--ink-soft); margin: 0; }
.qh-strong { font-size: 14px; font-weight: 600; color: var(--ink); }
.qh-body { font-size: 14px; line-height: 1.65; color: var(--ink); margin: 0; }
.qh-muted { font-size: 13.5px; color: var(--ink-soft); }
.qh-sub { font-size: 12.5px; line-height: 1.5; color: var(--ink-faint); }
.qh-warn-text { color: #7a520f; }

/* Slim 1-line quant status bar */
.qh-statusbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 14px; padding: 8px 12px; background: #eff0e8; border: 1px solid var(--panel-border); }
.qh-status-left, .qh-status-right { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.qh-mono-chip { display: inline-flex; align-items: center; padding: 3px 8px; font: 12.5px/1.4 var(--mono); background: var(--paper); border: 1px solid var(--panel-border); color: var(--ink); }
.qh-mono-chip--btn:hover { border-color: var(--ink); background: var(--accent); }
.qh-mono-tag { font: 12px/1.3 var(--mono); color: var(--ink-soft); background: #eaebe3; padding: 2px 6px; border: 1px solid #cfd1c8; }
.qh-drawer-trigger { display: inline-flex; align-items: center; gap: 7px; padding: 4px 10px; font-size: 13px; font-weight: 600; background: var(--paper); border: 1px solid var(--panel-border); color: var(--ink); }
.qh-drawer-trigger:hover, .qh-drawer-trigger.is-open { border-color: var(--ink); background: var(--accent); }
.qh-refresh-btn { padding: 4px 10px; font-size: 13px; background: var(--paper); border: 1px solid var(--panel-border); color: var(--ink); }
.qh-refresh-btn:not(:disabled):hover { border-color: var(--ink); background: var(--accent); }

/* Capability Drawer */
.qh-cap-drawer { padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; border-top: 2px solid var(--ink); }
.qh-cap-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.qh-cap-title-group { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; }
.qh-legend { font-size: 12px; color: var(--ink-faint); }
.qh-table { width: 100%; min-width: 720px; border-collapse: collapse; font-size: 13px; }
.qh-table th, .qh-table td { border: 1px solid var(--panel-border); padding: 8px 10px; text-align: left; vertical-align: top; }
.qh-table th { background: #eceee4; font-size: 12.5px; font-weight: 600; color: var(--ink-soft); white-space: nowrap; }
.qh-table td:nth-child(2) { white-space: nowrap; }
.qh-cell-sub { font-size: 12.5px; line-height: 1.5; color: var(--ink-soft); }
.qh-cap-footer { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding-top: 6px; border-top: 1px solid var(--panel-border); }
.qh-alt-list { margin: 6px 0 0; padding-left: 18px; display: flex; flex-direction: column; gap: 4px; }

/* Main 2-column cockpit */
.qh-cockpit { display: grid; grid-template-columns: 276px minmax(0, 1fr); gap: 16px; align-items: start; }
.qh-rail { padding: 12px; display: flex; flex-direction: column; gap: 10px; position: sticky; top: 16px; }
.qh-rail-head { display: flex; align-items: center; justify-content: space-between; padding-bottom: 8px; border-bottom: 1px solid var(--panel-border); }
.qh-count { font: 12px var(--mono); color: var(--ink-soft); background: #e8e9e1; padding: 1px 6px; }
.qh-new-card { display: flex; flex-direction: column; gap: 7px; padding: 10px; background: var(--paper); border: 1px solid var(--panel-border); }
.qh-card-list { display: flex; flex-direction: column; gap: 8px; }
.qh-card-item { display: flex; flex-direction: column; gap: 5px; width: 100%; text-align: left; padding: 10px 11px; background: var(--paper); border: 1px solid var(--panel-border); transition: background .14s, border-color .14s; }
.qh-card-item:hover { border-color: var(--ink); background: #f2f4e4; }
.qh-card-item.is-selected { background: #edf2d9; border-color: var(--ink); border-left: 4px solid var(--ink); }
.qh-card-row1 { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.qh-rev { font: 12px var(--mono); color: var(--ink-faint); }
.qh-card-title { font-size: 14px; font-weight: 600; color: var(--ink); line-height: 1.4; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.qh-card-turn { font-size: 12.5px; color: var(--ink-soft); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.qh-empty { font-size: 13px; color: var(--ink-faint); text-align: center; padding: 16px 0; margin: 0; }

/* Right Workspace Stage */
.qh-stage { min-width: 0; display: flex; flex-direction: column; gap: 12px; }
.qh-card-head { padding: 14px 16px; display: flex; flex-direction: column; gap: 10px; }
.qh-head-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px 12px; }
.qh-head-title-wrap { display: flex; flex-wrap: wrap; align-items: center; gap: 9px; min-width: 0; flex: 1; }
.qh-card-h2 { font-size: 18px; font-weight: 700; color: var(--ink); margin: 0; line-height: 1.3; }

.qh-signals { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr) minmax(0, 1fr); gap: 8px; }
.qh-signal { padding: 8px 10px; background: var(--paper); border: 1px solid var(--panel-border); display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.qh-signal-label { font-size: 11.5px; font-weight: 600; color: var(--ink-faint); text-transform: uppercase; letter-spacing: .04em; }
.qh-signal-val { display: flex; flex-wrap: wrap; align-items: center; gap: 5px 7px; font-size: 13.5px; color: var(--ink); line-height: 1.4; }
.qh-node-list { display: flex; flex-wrap: wrap; gap: 4px; }
.qh-node-pill { padding: 1px 6px; font: 12px/1.4 var(--mono); background: #eef0e7; border: 1px solid var(--panel-border); color: var(--ink); }

.qh-brief { display: flex; flex-direction: column; gap: 5px; padding-top: 8px; border-top: 1px solid #d2d4c8; font-size: 13.5px; }
.qh-brief-row { display: grid; grid-template-columns: 48px minmax(0, 1fr); gap: 8px; align-items: baseline; }
.qh-brief-k { font-size: 12px; font-weight: 600; color: var(--ink-faint); }
.qh-brief-v { color: var(--ink); line-height: 1.5; min-width: 0; }
.qh-clamp-2 { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.qh-inline-toggle { margin-left: 6px; font-size: 12px; color: #3f5111; text-decoration: underline; background: none; border: 0; padding: 0; }
.qh-unknown-pill { display: inline-block; margin-left: 8px; padding: 1px 7px; font-size: 12px; background: #f7eed5; border: 1px solid #b48a28; color: #6e4f0e; }

/* 3-Tab bar */
.qh-tabs { display: flex; gap: 0; border-bottom: 1px solid var(--ink); }
.qh-tab { display: inline-flex; align-items: center; gap: 7px; padding: 9px 16px; font-size: 14px; font-weight: 600; color: var(--ink-soft); background: var(--panel); border: 1px solid var(--panel-border); border-bottom: 0; margin-right: -1px; transition: background .14s; }
.qh-tab:hover { background: var(--paper); color: var(--ink); }
.qh-tab.is-active { background: var(--ink); color: var(--paper); border-color: var(--ink); z-index: 1; }
.qh-tab-badge { font: 11.5px var(--mono); padding: 1px 6px; background: #00000014; }
.qh-tab.is-active .qh-tab-badge { background: #ffffff26; color: var(--paper); }
.qh-tab-dot { width: 7px; height: 7px; border-radius: 50%; }
.qh-tab-dot--ok { background: #6a8e36; }
.qh-tab-dot--warn { background: #d08c17; }
.qh-tab-panel { min-width: 0; }

/* Dispatch Form */
.qh-dispatch-row1 { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 10px; }
.qh-dispatch-row2 { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.qh-grow-2 { flex: 2 1 260px; min-width: 0; }
.qh-grow-1 { flex: 1 1 140px; min-width: 0; }
.qh-dispatch-cta { flex: none; }
.qh-adv-btn { white-space: nowrap; flex: none; }
.qh-advanced-box { padding: 10px 12px; background: var(--paper); border: 1px solid var(--panel-border); }
.qh-inline-warn { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 10px; background: #f7efda; border-left: 3px solid #b38320; font-size: 13px; color: #6a490c; }

/* Receipts */
.qh-receipt { overflow: hidden; }
.qh-receipt--latest { border-color: var(--ink); }
.qh-receipt-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; padding: 10px 14px; background: var(--paper); cursor: pointer; }
.qh-receipt-head:hover { background: #f1f3e5; }
.qh-receipt-main { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-width: 0; }
.qh-receipt-route { font-size: 14px; color: var(--ink); }
.qh-receipt-body { padding: 12px 14px; border-top: 1px solid var(--panel-border); display: flex; flex-direction: column; gap: 10px; background: var(--panel); }
.qh-receipt-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.qh-output { margin: 0; max-height: 340px; overflow: auto; padding: 12px; background: var(--paper); border: 1px solid var(--panel-border); font: 13px/1.65 var(--mono); color: var(--ink); white-space: pre-wrap; overflow-wrap: anywhere; }
.qh-meta-box { padding: 9px 11px; background: #edeee6; border: 1px solid var(--panel-border); font-size: 12.5px; line-height: 1.6; color: var(--ink-soft); display: flex; flex-direction: column; gap: 4px; overflow-wrap: anywhere; }
.qh-receipt-line { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.qh-mini-copy { padding: 1px 6px; font-size: 11.5px; border: 1px solid var(--panel-border); background: var(--paper); color: var(--ink); }
.qh-mini-copy:hover { border-color: var(--ink); background: var(--accent); }

/* Handoff & History */
.qh-handoff-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
.qh-handoff-meta { display: flex; align-items: center; gap: 8px; }
.qh-handoff-actions { display: flex; flex-wrap: wrap; gap: 10px; padding-top: 4px; }
.qh-handoff-history { padding-top: 10px; border-top: 1px solid var(--panel-border); }
.qh-conflict-diff { padding: 8px 10px; background: #fffdf7; border: 1px solid #d5b462; font-size: 12.5px; color: var(--ink); }
.qh-retry-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.qh-select-mid { max-width: 340px; }
.qh-divider { border-top: 1px solid var(--panel-border); }
.qh-node-table { display: flex; flex-direction: column; gap: 5px; }
.qh-node-row { display: flex; flex-wrap: wrap; align-items: baseline; gap: 10px; font-size: 13px; }
.qh-bullet { margin: 0; padding-left: 18px; font-size: 13.5px; color: var(--ink); line-height: 1.65; }
.qh-history-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 7px; }
.qh-history-row { padding: 8px 10px; background: var(--paper); border: 1px solid var(--panel-border); display: flex; flex-direction: column; gap: 3px; }
.qh-history-top { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 13px; }

/* Shared Controls & Badges */
.qh-field-label { display: block; font-size: 13px; font-weight: 500; color: var(--ink-soft); }
.qh-check-label { display: inline-flex; align-items: center; gap: 8px; font-size: 13.5px; color: var(--ink-soft); }
.qh-input { display: block; width: 100%; padding: 7px 10px !important; border: 1px solid #a7aa9e; background: var(--paper); color: var(--ink); font-size: 14px; line-height: 1.45; }
select.qh-input { display: inline-flex; align-items: center; width: 100%; height: 38px; line-height: 1.3; }
.qh-input:focus { outline: 2px solid var(--ink); outline-offset: 1px; }
.qh-btn-sm { font-size: 13.5px; gap: 8px; padding: 7px 14px; }
.qh-link-btn { font-size: 12.5px; font-weight: 600; color: #3f5111; background: transparent; border: 0; padding: 3px 6px; }
.qh-link-btn:hover { background: var(--accent); color: var(--ink); }
.qh-link-summary { font-size: 13px; font-weight: 600; color: #3f5111; cursor: pointer; }
.qh-badge { display: inline-block; padding: 2px 8px; font-size: 12px; font-weight: 600; line-height: 1.4; border: 1px solid transparent; white-space: nowrap; }
.qh-badge--mini { padding: 1px 6px; font-size: 11.5px; }
.qh-badge--ok { background: #e3f1d3; border-color: #6a8e36; color: #2b4a0f; }
.qh-badge--info { background: #e3edf9; border-color: #4a78b5; color: #1b4172; }
.qh-badge--warn { background: #f7eed5; border-color: #b48a28; color: #6e4f0e; }
.qh-badge--error { background: #f7e4e2; border-color: #b34237; color: #7f2219; }
.qh-badge--neutral { background: #e9eae3; border-color: #a7aa9e; color: #494b45; }
.qh-alert { padding: 10px 13px; border-left: 4px solid; font-size: 13.5px; margin: 0; }
.qh-alert--error { background: #f7e6e4; border-color: #a9372d; color: #7e2119; }
.qh-alert--ok { background: #e7f3da; border-color: #5c8427; color: #26420d; }
.qh-alert--warn { background: #f7efda; border-color: #b38320; color: #6a490c; }

@media (max-width: 980px) {
  .qh-cockpit { grid-template-columns: 1fr; }
  .qh-rail { position: static; }
  .qh-signals { grid-template-columns: 1fr; }
}
</style>
