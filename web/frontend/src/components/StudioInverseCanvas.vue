<template>
  <section class="icanvas-root" :class="{ 'is-dark': isDark }">
    <!-- Calm Top Filter, Topology & Inverse Direction Strip -->
    <header class="ic-toolbar">
      <div class="ic-filters" role="group" aria-label="画布层级、方向与节点筛选">
        <!-- Panoramic Project vs Single Stage Breadcrumb Switcher -->
        <div v-if="(projectOverview?.stages?.length || 0) > 1" class="ic-scope-switch">
          <button
            type="button"
            class="ic-scope-btn"
            :class="{ 'is-active': canvasScope === 'project' }"
            @click="setCanvasScope('project')"
          >
            ◈ 项目全景 ({{ projectOverview.stages.length }} 方向)
          </button>
          <button
            type="button"
            class="ic-scope-btn"
            :class="{ 'is-active': canvasScope === 'stage' }"
            @click="setCanvasScope('stage')"
          >
            ↳ S{{ quest?.stage_index || 1 }} 下钻 ({{ candidates.length }})
          </button>
        </div>

        <!-- Topology Switcher in Project Panoramic Mode (non-growth modes) -->
        <div v-if="canvasScope === 'project' && layoutDir !== 'growth' && (projectOverview?.stages?.length || 0) > 1" class="ic-dir-switch" title="切换全景结构：目标辐射扩散 vs 顺序阶段演进">
          <button
            type="button"
            class="ic-dir-btn"
            :class="{ 'is-active': projectTopology === 'radial' }"
            @click="setProjectTopology('radial')"
          >
            ✦ 辐射扩散
          </button>
          <button
            type="button"
            class="ic-dir-btn"
            :class="{ 'is-active': projectTopology === 'chain' }"
            @click="setProjectTopology('chain')"
          >
            ⟶ 阶段演进
          </button>
        </div>

        <!-- Primary Layered Drill-Down vs Full Panorama Switcher (for Dual-Anchor Growth) -->
        <div v-if="layoutDir === 'growth' && !(canvasScope === 'project' && (projectOverview?.stages?.length || 0) > 1)" class="ic-dir-switch" role="group" aria-label="画布分层模式">
          <button
            type="button"
            class="ic-dir-btn"
            :class="{ 'is-active': growthViewMode === 'layered' }"
            title="L1 战略主干总览（6-8 张清晰大卡，点击任意主干平滑下钻 L2 细节脉络）"
            @click="setGrowthViewMode('layered')"
          >
            ❖ 分层下钻{{ drilldownTrunkId ? ' · L2' : ' · L1' }}
          </button>
          <button
            type="button"
            class="ic-dir-btn"
            :class="{ 'is-active': growthViewMode === 'panorama' }"
            title="一次平铺展开全部节点与跨主干连线"
            @click="setGrowthViewMode('panorama')"
          >
            ⊞ 全景 ({{ candidates.length }})
          </button>
        </div>

        <!-- Compact Layout Direction Picker (keeps top bar calm & uncluttered) -->
        <select
          class="ic-layout-select"
          :value="layoutDir"
          title="切换画布拓扑视角"
          aria-label="画布延伸方向"
          @change="setLayoutDir($event.target.value)"
        >
          <option value="growth">⇝ 双端生长</option>
          <option value="rtl">← 逆向扩散</option>
          <option value="ttb">↓ 漏斗筛选</option>
          <option value="ltr">→ 正向演进</option>
        </select>

        <!-- Detail filters only shown inside L2 Drilldown, Panorama, or non-growth modes (keeps L1 calm!) -->
        <template v-if="!isL1StrategicOverview">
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

          <button
            type="button"
            class="ic-pill ic-pill--wither"
            :class="{ 'is-active': witheredDisplay !== 'normal' }"
            title="切换已枯萎（证伪）末梢神经的视觉权重：灰显 / 极淡 / 隐藏"
            @click="cycleWitheredDisplay"
          >
            <span>{{ witheredDisplay === 'normal' ? '枯萎末梢：灰显' : (witheredDisplay === 'fade' ? '枯萎末梢：极淡' : '枯萎末梢：隐藏') }}</span>
          </button>
        </template>

        <span v-else class="ic-l1-summary-chip">
          <b>{{ allGrowthTrunkClusters.length }}</b> 条战略主干 · 共 <b>{{ candidates.length }}</b> 个节点（点击任意主干卡下钻）
        </span>
      </div>

      <div class="ic-toolbar-right">
        <button
          type="button"
          class="ic-action-btn ic-action-btn--sprout"
          title="从出发点开辟新的彩色研究主干方向"
          @click="openCreateBranchModal()"
        >
          + 开辟新主干
        </button>
        <button
          type="button"
          class="ic-action-btn ic-action-btn--ex"
          title="导出当前项目或焦点节点简报至外部平台"
          @click="$emit('open-exchange', { mode: 'export', candidateId: selectedCandidate?.candidate_id || '' })"
        >
          ↑ 导出反馈包
        </button>
        <button
          type="button"
          class="ic-action-btn"
          title="导入百慕大或外部正向推导并逆向证伪"
          @click="$emit('open-exchange', { mode: 'import', candidateId: selectedCandidate?.candidate_id || '' })"
        >
          ↓ 导入百慕大/外部进展
        </button>
        <button
          v-if="isStrategyDomain"
          type="button"
          class="ic-action-btn"
          title="切换经典 3D 谱系/粒子流道仪表"
          @click="$emit('open-classic-lab')"
        >
          ◈ 经典推演舱
        </button>
      </div>
    </header>

    <!-- L2 Drill-Down Breadcrumb Navigation Strip (when inside a specific Strategic Trunk) -->
    <div v-if="isL2TrunkDrilldown && activeDrilldownCluster" class="ic-breadcrumb-bar">
      <div class="ic-bc-left">
        <button type="button" class="ic-bc-back" @click="exitTrunkDrilldown">
          ← 返回战略总览
        </button>
        <span class="ic-bc-sep">/</span>
        <button type="button" class="ic-bc-root" @click="exitTrunkDrilldown">
          ◎ L1 战略总览 ({{ allGrowthTrunkClusters.length }} 主干)
        </button>
        <span class="ic-bc-sep">›</span>
        <span class="ic-bc-current" :style="{ '--tr-color': activeDrilldownCluster.color }">
          <i class="ic-bc-dot"></i>
          <strong>{{ activeDrilldownCluster.label }}</strong>
          <span class="ic-bc-cnt">{{ activeDrilldownCluster.totalCount }} 节点</span>
        </span>
      </div>
      <div class="ic-bc-right">
        <label class="ic-bc-jump">
          <span>切换主干</span>
          <select :value="drilldownTrunkId" @change="enterTrunkDrilldown($event.target.value)">
            <option v-for="cl in allGrowthTrunkClusters" :key="cl.trunkId" :value="cl.trunkId">
              {{ cl.label }} ({{ cl.totalCount }}节点 · {{ cl.livingCount }}活/{{ cl.witheredCount }}枯)
            </option>
          </select>
        </label>
        <button
          type="button"
          class="ic-bc-add"
          @click="openCreateBranchModal(activeDrilldownCluster.label)"
        >
          + 在本主干续写节点
        </button>
        <span class="ic-bc-esc">Esc 返回总览</span>
      </div>
    </div>

    <!-- Multi-Trunk Living Legend Strip (ONLY shown in Panorama mode to keep L1 calm & uncluttered) -->
    <div v-else-if="layoutDir === 'growth' && !isL1StrategicOverview && trunkSummaries.length" class="ic-trunk-bar">
      <div class="ic-trunk-pills" role="group" aria-label="主干方向图例">
        <span class="ic-trunk-heading">鲜活主干</span>
        <button
          v-for="tr in trunkSummaries"
          :key="tr.trunkId"
          type="button"
          class="ic-trunk-pill"
          :class="{ 'is-focused': focusedTrunkId === tr.trunkId, 'is-all-withered': tr.livingCount === 0 }"
          :style="{ '--tr-color': tr.color }"
          @click="toggleFocusTrunk(tr.trunkId)"
        >
          <span class="ic-trunk-dot" :style="{ background: tr.livingCount > 0 ? tr.color : '#94a3b8' }"></span>
          <span class="ic-trunk-name">{{ tr.label }}</span>
          <span class="ic-trunk-stat">{{ tr.livingCount }}活<template v-if="tr.witheredCount">/{{ tr.witheredCount }}枯</template></span>
        </button>
        <button
          v-if="focusedTrunkId"
          type="button"
          class="ic-trunk-clear"
          @click="focusedTrunkId = ''"
        >
          显示全部主干
        </button>
      </div>
      <div class="ic-growth-telemetry">
        <span>无限扩张</span>
        <span class="ic-gt-sep">·</span>
        <span>深度 <b>{{ growthTelemetry.maxDepth }}</b> 轮</span>
        <span class="ic-gt-sep">·</span>
        <span class="is-alive"><b>{{ growthTelemetry.livingTrunks }}</b> 条鲜活主干</span>
        <span class="ic-gt-sep">·</span>
        <span class="is-wither"><b>{{ growthTelemetry.witheredNodes }}</b> 枯萎末梢</span>
      </div>
    </div>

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
            <!-- SVG Curved Bezier Edges with Directional Arrowheads -->
            <svg class="ic-edges" :width="worldBounds.width" :height="worldBounds.height">
              <defs>
                <marker id="ic-arr-default" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" class="ic-arr-fill is-default" />
                </marker>
                <marker id="ic-arr-go" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" class="ic-arr-fill is-go" />
                </marker>
                <marker id="ic-arr-falsified" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" class="ic-arr-fill is-falsified" />
                </marker>
                <marker id="ic-arr-exchange" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" class="ic-arr-fill is-exchange" />
                </marker>
                <marker id="ic-arr-target" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" class="ic-arr-fill is-target" />
                </marker>
                <marker id="ic-arr-withered" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" class="ic-arr-fill is-withered" />
                </marker>
                <marker id="ic-arr-tether" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                  <path d="M 1 1 L 9 5 L 1 9 z" class="ic-arr-fill is-target" />
                </marker>
                <marker
                  v-for="(tp, tIdx) in TRUNK_PALETTE"
                  :key="`arr-t-${tIdx}`"
                  :id="`ic-arr-trunk-${tIdx}`"
                  viewBox="0 0 10 10"
                  refX="8"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 1 1 L 9 5 L 1 9 z" :fill="isDark ? tp.darkStroke : tp.stroke" />
                </marker>
              </defs>
              <g v-for="edge in visibleEdges" :key="edge.id">
                <path
                  :d="edge.path"
                  fill="none"
                  class="ic-edge-path"
                  :class="[
                    `is-${edge.tone}`,
                    {
                      'is-withered': edge.withered,
                      'is-withered-fade': edge.withered && witheredDisplay === 'fade',
                      'is-tether': edge.isTether,
                      'is-tether-solid': edge.isTether && edge.tetherSolid,
                      'is-reopen': edge.isReopen,
                      'is-trunk-live': !edge.withered && !edge.isTether && edge.trunkPaletteIdx !== undefined,
                      'is-dimmed': isEdgeDimmed(edge),
                    },
                  ]"
                  :style="!edge.withered && edge.trunkColor ? { stroke: edge.trunkColor } : undefined"
                  :marker-end="edgeMarkerUrl(edge)"
                />
                <g
                  v-if="edge.label"
                  :transform="`translate(${edge.midX}, ${edge.midY})`"
                  :class="{ 'is-edge-dim': isEdgeDimmed(edge) || (edge.withered && witheredDisplay === 'fade') }"
                >
                  <rect
                    :x="-edge.labelWidth / 2"
                    y="-10"
                    :width="edge.labelWidth"
                    height="20"
                    rx="10"
                    class="ic-edge-pill-bg"
                    :class="[`is-${edge.tone}`, { 'is-withered': edge.withered, 'is-reopen': edge.isReopen }]"
                    :style="!edge.withered && edge.trunkColor ? { stroke: edge.trunkColor } : undefined"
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
                {
                  'is-selected': selectedNodeId === node.id,
                  'is-origin': node.kind === 'origin',
                  'is-target': node.kind === 'target' || node.kind === 'project_root',
                  'is-trunk-hub': node.kind === 'trunk_hub',
                  'is-trunk-colored': !node.withered && !!node.trunkColor && !['origin', 'target', 'project_root'].includes(node.kind),
                  'is-withered': !!node.withered,
                  'is-withered-fade': !!node.withered && witheredDisplay === 'fade',
                  'is-dimmed': isNodeDimmed(node),
                  'is-expanded-hub': node.kind === 'stage_milestone' && expandedStageIds.includes(node.stageData?.quest_id),
                },
              ]"
              :style="nodeCardStyle(node)"
              @mousedown.stop
              @click.stop="onCanvasNodeClick(node)"
              @dblclick.stop="onCanvasNodeDblClick(node)"
            >
              <div class="ic-node-head">
                <span
                  class="ic-node-badge"
                  :class="[`is-${node.tone}`, { 'is-withered': !!node.withered }]"
                  :style="!node.withered && node.trunkColor && !['origin', 'target', 'project_root'].includes(node.kind)
                    ? { background: node.trunkSoft, color: node.trunkColor }
                    : undefined"
                >
                  {{ node.badge }}
                </span>
                <span class="ic-node-meta">{{ node.meta }}</span>
              </div>

              <h4 class="ic-node-title">{{ node.title }}</h4>

              <p v-if="node.subtitle" class="ic-node-sub">{{ node.subtitle }}</p>

              <!-- Target Lock / Project Target Explicit Standards Checklist -->
              <ul v-if="node.standards?.length" class="ic-target-standards">
                <li v-for="(std, sIdx) in node.standards" :key="sIdx">{{ std }}</li>
              </ul>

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

              <!-- L1 Strategic Trunk Hub: Progress Bar + Click-to-Drill-Down Action -->
              <template v-if="node.kind === 'trunk_hub' && node.trunkData">
                <div class="ic-thub-prog" :title="`放行 ${node.trunkData.goCount} · 推进 ${node.trunkData.pendingCount} · 证伪 ${node.trunkData.witheredCount}`">
                  <span
                    v-if="node.trunkData.goCount"
                    class="ic-thub-seg is-go"
                    :style="{ width: `${(node.trunkData.goCount / Math.max(1, node.trunkData.totalCount)) * 100}%` }"
                  ></span>
                  <span
                    v-if="node.trunkData.pendingCount"
                    class="ic-thub-seg is-pending"
                    :style="{ width: `${(node.trunkData.pendingCount / Math.max(1, node.trunkData.totalCount)) * 100}%` }"
                  ></span>
                  <span
                    v-if="node.trunkData.witheredCount"
                    class="ic-thub-seg is-dead"
                    :style="{ width: `${(node.trunkData.witheredCount / Math.max(1, node.trunkData.totalCount)) * 100}%` }"
                  ></span>
                </div>
                <div class="ic-hub-actions ic-thub-actions">
                  <button
                    type="button"
                    class="ic-hub-btn is-drill-main"
                    @click.stop="enterTrunkDrilldown(node.trunkData.trunkId)"
                  >
                    ▸ 下钻 ({{ node.trunkData.totalCount }} 节点)
                  </button>
                  <button
                    type="button"
                    class="ic-hub-btn"
                    title="在右侧查看该主干摘要与节点列表"
                    @click.stop="selectNode(node.id)"
                  >
                    ⓘ 概览
                  </button>
                </div>
              </template>

              <!-- Origin Anchor Quick Sprout & Import Actions -->
              <div v-else-if="node.kind === 'origin'" class="ic-hub-actions">
                <button
                  type="button"
                  class="ic-hub-btn is-sprout"
                  @click.stop="openCreateBranchModal()"
                >
                  + 开辟新主干
                </button>
                <button
                  type="button"
                  class="ic-hub-btn is-drill"
                  @click.stop="$emit('open-exchange', { mode: 'import', candidateId: '' })"
                >
                  ↓ 导入进展
                </button>
              </div>

              <!-- Inline Single-Point Expansion & Drill-Down Controls on Stage Hubs -->
              <div v-else-if="node.kind === 'stage_milestone' && node.stageData" class="ic-hub-actions">
                <button
                  type="button"
                  class="ic-hub-btn"
                  :class="{ 'is-expanded': expandedStageIds.includes(node.stageData.quest_id) }"
                  @click.stop="toggleExpandStage(node.stageData.quest_id)"
                >
                  {{ expandedStageIds.includes(node.stageData.quest_id)
                    ? `⊖ 收起 (${node.stageData.candidate_count})`
                    : `⊕ 原地扩散 (${node.stageData.candidate_count})` }}
                </button>
                <button
                  type="button"
                  class="ic-hub-btn is-drill"
                  @click.stop="enterStageFineCanvas(node.stageData.quest_id)"
                >
                  ↳ 下钻画布
                </button>
              </div>

              <!-- Per-Card "+" Supplement Condition / Reopen Falsified Action -->
              <div v-else-if="node.kind === 'candidate' && node.candidate" class="ic-hub-actions">
                <button
                  type="button"
                  class="ic-hub-btn"
                  :class="node.tone === 'falsified' ? 'is-reopen' : 'is-plus'"
                  :title="node.tone === 'falsified' ? '补充新前提条件重新激活此枯萎末梢（原灰卡留痕，抽出鲜活新芽）' : '在此节点基础上补充条件/修改参数向终点继续生长'"
                  @click.stop="openForkModal(node.candidate)"
                >
                  {{ node.tone === 'falsified' ? '+ 补条件重激活 ↻' : '+ 补充条件 / 生长' }}
                </button>
              </div>
              <div v-else-if="node.kind === 'panoramic_highlight' && node.highlightData" class="ic-hub-actions">
                <button
                  type="button"
                  class="ic-hub-btn"
                  :class="node.tone === 'falsified' ? 'is-reopen' : 'is-plus'"
                  @click.stop="enterStageAndFork(node.stageQuestId, node.highlightData.candidate_id)"
                >
                  {{ node.tone === 'falsified' ? '+ 补条件重激活 ↻' : '+ 补充 / 生长' }}
                </button>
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
                :class="[`is-${node.tone}`, { 'is-selected': selectedNodeId === node.id, 'is-withered': !!node.withered }]"
                :style="!node.withered && node.trunkColor ? { fill: node.trunkColor } : undefined"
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
          <!-- CASE 0O: ORIGIN ANCHOR INSPECTOR -->
          <template v-if="selectedNode.kind === 'origin'">
            <div class="ic-ins-banner is-origin">
              <strong>◉ 出发点 · ORIGIN</strong>
              <span>{{ originPlatformLabel }} · 由此分叉多条鲜活主干向右侧 Phoenix 终极目标无限生长</span>
            </div>
            <div class="ic-ins-sec">
              <div class="ic-dlabel">初始科学问题 / 探索起点</div>
              <p class="ic-dtext">{{ selectedNode.subtitle || '从初始假设或外部正向推导出发，持续向终点推进与证伪。' }}</p>
            </div>
            <div v-if="trunkSummaries.length" class="ic-ins-sec">
              <div class="ic-dlabel">已开辟主干方向（{{ trunkSummaries.length }} 条）</div>
              <div v-for="tr in trunkSummaries" :key="`ins-tr-${tr.trunkId}`" class="ic-base-row">
                <div>
                  <span class="ic-trunk-dot" :style="{ background: tr.livingCount > 0 ? tr.color : '#94a3b8', display: 'inline-block', marginRight: '6px' }"></span>
                  <strong>{{ tr.label }}</strong>
                </div>
                <div class="ic-mono">{{ tr.livingCount }} 活 · {{ tr.witheredCount }} 枯</div>
              </div>
            </div>
            <div class="ic-ins-actions">
              <button type="button" class="ic-ins-btn ic-ins-btn--plus" @click="openCreateBranchModal()">
                + 从出发点开辟新主干方向
              </button>
              <button
                type="button"
                class="ic-ins-btn ic-ins-btn--ex"
                @click="$emit('open-exchange', { mode: 'import', candidateId: '' })"
              >
                ↓ 导入百慕大 / 外部最新进展
              </button>
            </div>
          </template>

          <!-- CASE 0T: L1 STRATEGIC TRUNK HUB INSPECTOR -->
          <template v-else-if="selectedNode.kind === 'trunk_hub' && selectedNode.trunkData">
            <div class="ic-ins-banner" :class="selectedNode.withered ? 'is-falsified' : (selectedNode.trunkData.goCount ? 'is-go' : 'is-target')">
              <strong>{{ selectedNode.trunkData.label }}</strong>
              <span>{{ selectedNode.withered ? '该主干当前节点已全部证伪封存（下钻后可补条件重激活）' : `共 ${selectedNode.trunkData.totalCount} 个演进节点 · 深度 R1–R${selectedNode.trunkData.maxRound}` }}</span>
            </div>
            <div class="ic-kpi-grid">
              <div class="ic-kpi"><span>节点总数</span><strong>{{ selectedNode.trunkData.totalCount }}</strong></div>
              <div class="ic-kpi"><span>突破/放行</span><strong class="is-go">{{ selectedNode.trunkData.goCount }}</strong></div>
              <div class="ic-kpi"><span>活跃推进</span><strong>{{ selectedNode.trunkData.pendingCount }}</strong></div>
              <div class="ic-kpi"><span>证伪/枯萎</span><strong class="is-bad">{{ selectedNode.trunkData.witheredCount }}</strong></div>
            </div>
            <div v-if="selectedNode.trunkData.previewItems?.length" class="ic-ins-sec">
              <div class="ic-dlabel">主干代表节点（点击直接下钻定位）</div>
              <div class="ic-thub-list">
                <button
                  v-for="it in selectedNode.trunkData.previewItems"
                  :key="it.id"
                  type="button"
                  class="ic-thub-li"
                  @click="enterTrunkDrilldown(selectedNode.trunkData.trunkId, it.id)"
                >
                  <span class="ic-thub-li-tag" :class="`is-${it.tone}`">{{ it.verdict }}</span>
                  <span class="ic-thub-li-name">{{ it.name }}</span>
                </button>
              </div>
            </div>
            <div class="ic-ins-actions">
              <button
                type="button"
                class="ic-ins-btn ic-ins-btn--ex"
                @click="enterTrunkDrilldown(selectedNode.trunkData.trunkId)"
              >
                ↳ 下钻展开本主干全部 {{ selectedNode.trunkData.totalCount }} 个节点 →
              </button>
              <button
                type="button"
                class="ic-ins-btn"
                @click="openCreateBranchModal(selectedNode.trunkData.label)"
              >
                + 在本主干续写新节点
              </button>
            </div>
          </template>

          <!-- CASE 0R: PROJECT ROOT INSPECTOR (RADIAL / GROWTH TARGET) -->
          <template v-else-if="selectedNode.kind === 'project_root' && projectOverview">
            <div class="ic-ins-banner is-target">
              <strong>PROJECT TARGET · 逆向发起标准</strong>
              <span>所有向左扩散的 {{ projectOverview.stage_count }} 个方向与 {{ projectOverview.total_candidates }} 次尝试均以达成以下硬标准为终点</span>
            </div>
            <div v-if="(projectOverview.hard_constraints || []).length" class="ic-ins-sec">
              <div class="ic-dlabel">不可妥协硬红线（Hard Boundaries）</div>
              <ul class="ic-ins-list">
                <li v-for="(hc, idx) in projectOverview.hard_constraints" :key="idx">{{ hc }}</li>
              </ul>
            </div>
            <div v-if="(projectOverview.acceptance_criteria || []).length" class="ic-ins-sec">
              <div class="ic-dlabel">验收通过标准（Acceptance Criteria）</div>
              <ul class="ic-ins-list">
                <li v-for="(ac, idx) in projectOverview.acceptance_criteria.slice(0, 5)" :key="idx">{{ ac }}</li>
              </ul>
            </div>
            <div v-if="activeBaselines.length" class="ic-ins-sec">
              <div class="ic-dlabel">须正面超越 / 增厚的在役基线</div>
              <div v-for="b in activeBaselines" :key="b.baseline_id" class="ic-base-row">
                <div><strong>{{ b.name }}</strong> <span class="ic-mono">{{ b.strategy_uid }}</span></div>
                <div class="ic-mono">Sh {{ fmtNum(b.sharpe) }} · DD {{ fmtDd(b.max_drawdown) }}</div>
              </div>
            </div>
            <div class="ic-kpi-grid">
              <div class="ic-kpi"><span>方向/阶段</span><strong>{{ projectOverview.stage_count }}</strong></div>
              <div class="ic-kpi"><span>累计尝试</span><strong>{{ projectOverview.total_candidates }}</strong></div>
              <div class="ic-kpi"><span>累计放行</span><strong class="is-go">{{ projectOverview.total_go }}</strong></div>
              <div class="ic-kpi"><span>累计证伪</span><strong class="is-bad">{{ projectOverview.total_falsified }}</strong></div>
            </div>
          </template>

          <!-- CASE 0: PANORAMIC STAGE NODE INSPECTOR -->
          <template v-else-if="selectedNode.kind === 'stage_milestone' && selectedNode.stageData">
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
                class="ic-ins-btn"
                @click="toggleExpandStage(selectedNode.stageData.quest_id)"
              >
                {{ expandedStageIds.includes(selectedNode.stageData.quest_id)
                  ? '⊖ 收起原地扩散簇'
                  : `⊕ 原地扩散全部 ${selectedNode.stageData.candidate_count} 次尝试` }}
              </button>
              <button
                type="button"
                class="ic-ins-btn ic-ins-btn--ex"
                @click="enterStageFineCanvas(selectedNode.stageData.quest_id)"
              >
                ↳ 下钻至 Stage {{ selectedNode.stageData.stage_index }} 精细画布 →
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

            <!-- Inline Equity Curve Sparkline (Quant candidates only) -->
            <div v-if="isStrategyDomain && selectedEquityPoints" class="ic-ins-sec">
              <div class="ic-dlabel">样本外净值轨迹（T-1 严格因果）</div>
              <div class="ic-spark-wrap">
                <svg viewBox="0 0 320 76" class="ic-spark" preserveAspectRatio="none">
                  <line x1="0" y1="68" x2="320" y2="68" class="ic-spark-axis" />
                  <polyline :points="selectedEquityPoints" fill="none" class="ic-spark-line" />
                </svg>
              </div>
            </div>

            <!-- Quant G1-G7 Graduation & Triple-Crown Chips (Quant domain only) -->
            <div v-if="isStrategyDomain && selectedPipeItem" class="ic-ins-sec">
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
                class="ic-ins-btn"
                :class="selectedNode.tone === 'falsified' ? 'ic-ins-btn--reopen' : 'ic-ins-btn--plus'"
                :disabled="!!busy"
                @click="openForkModal(selectedCandidate)"
              >
                {{ selectedNode.tone === 'falsified' ? '+ 填写重开条件重激活此节点 ↻' : '+ 补充条件 / 修改 Spec 派生新分支' }}
              </button>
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

    <!-- Per-Card "+" Supplement Condition / Falsified Reactivation (↻ Reopen) Modal -->
    <div v-if="forkTarget" class="ic-modal-backdrop" @click="closeForkModal">
      <section class="ic-modal" role="dialog" aria-label="补充条件或重激活节点" @click.stop>
        <header class="ic-modal-head">
          <div>
            <span class="ic-node-badge" :class="forkIsFalsified ? 'is-falsified' : 'is-target'">
              {{ forkIsFalsified ? '↻ 已证伪节点重激活（保留原红卡留痕）' : '+ 补充条件与参数派生新分支' }}
            </span>
            <h3>基于「{{ forkTarget.name }}」派生演进</h3>
          </div>
          <button type="button" class="ic-close-btn" @click="closeForkModal">✕</button>
        </header>

        <div v-if="forkIsFalsified" class="ic-reopen-callout">
          <strong>科学证伪留痕原则：</strong>
          原枯萎灰卡将永久保留（证明旧条件下此路不通），系统会从原灰卡抽出一根带 <code>↻ 重激活</code> 标识的鲜活彩色新芽继续向终点推进。
        </div>

        <p v-if="forkError" class="ic-modal-err" role="alert">{{ forkError }}</p>

        <div class="ic-modal-body">
          <label v-if="forkIsFalsified" class="ic-mfield is-required">
            <span>重开条件 / 失效解除前提（必填 Reopen Condition）</span>
            <textarea
              v-model="forkForm.reopenCondition"
              rows="2"
              placeholder="例如：加入真实行程约束 Q_0 <= χ V_1 ω，或将蒙皮厚度压降至 2.0 mm 以内，解除原证伪前提…"
            ></textarea>
          </label>

          <div class="ic-mgrid-2">
            <label class="ic-mfield">
              <span>所属彩色主干（保留即沿当前主干生长，改名即分叉新色主干）</span>
              <input v-model="forkForm.trunkLabel" type="text" placeholder="例如：空气射流 · 行程约束主干" />
            </label>
            <label class="ic-mfield">
              <span>推进轮次（Round）</span>
              <input v-model.number="forkForm.roundIndex" type="number" min="1" max="999" />
            </label>
          </div>

          <label class="ic-mfield">
            <span>新分支节点名称</span>
            <input v-model="forkForm.name" type="text" placeholder="输入派生后的节点名称" />
          </label>

          <label class="ic-mfield">
            <span>补充条件 / 新假设（支持 LaTeX 数学公式）</span>
            <textarea
              v-model="forkForm.hypothesisAddendum"
              rows="2"
              placeholder="补充新的边界假设、约束或机理修正…"
            ></textarea>
          </label>

          <label class="ic-mfield">
            <span>可执行 Spec JSON（已预填父节点参数，可直接修改测试）</span>
            <textarea v-model="forkForm.specJson" rows="6" class="ic-mcode"></textarea>
          </label>

          <label class="ic-mcheck">
            <input v-model="forkForm.autoVerify" type="checkbox" />
            <span>派生后立即运行领域确定性验真（自动判定 GO / 待复测 / 证伪）</span>
          </label>
        </div>

        <footer class="ic-modal-foot">
          <button type="button" class="ic-action-btn" @click="closeForkModal">取消</button>
          <button
            type="button"
            class="ic-send-btn ic-modal-submit"
            :disabled="!!busy || (forkIsFalsified && !forkForm.reopenCondition.trim())"
            @click="submitFork"
          >
            {{ busy ? '验真派生中…' : (forkIsFalsified ? '↻ 确认重激活并验真' : '+ 确认派生并验真') }}
          </button>
        </footer>
      </section>
    </div>

    <!-- Sprout New Colored Trunk / Exploration Branch from Origin Modal -->
    <div v-if="createBranchOpen" class="ic-modal-backdrop" @click="closeCreateBranchModal">
      <section class="ic-modal" role="dialog" aria-label="开辟新主干探索方向" @click.stop>
        <header class="ic-modal-head">
          <div>
            <span class="ic-node-badge is-origin">◉ 从出发点开辟新主干 / 推进节点</span>
            <h3>向 Phoenix 终极目标生长新方向</h3>
          </div>
          <button type="button" class="ic-close-btn" @click="closeCreateBranchModal">✕</button>
        </header>

        <p v-if="branchError" class="ic-modal-err" role="alert">{{ branchError }}</p>

        <div class="ic-modal-body">
          <div class="ic-mgrid-2">
            <label class="ic-mfield">
              <span>主干方向名称（不同名称自动分配独立鲜活颜色）</span>
              <input v-model="branchForm.trunkLabel" type="text" placeholder="例如：空气射流·双腔行程约束 / 深空等离子体 N3" />
            </label>
            <label class="ic-mfield">
              <span>推进轮次（Round）</span>
              <input v-model.number="branchForm.roundIndex" type="number" min="1" max="999" />
            </label>
          </div>

          <div v-if="trunkSummaries.length" class="ic-quick-trunks">
            <span>或续接已有主干：</span>
            <button
              v-for="tr in trunkSummaries"
              :key="`qtr-${tr.trunkId}`"
              type="button"
              class="ic-qtr-btn"
              @click="branchForm.trunkLabel = tr.label"
            >
              <i :style="{ background: tr.color }"></i>{{ tr.label }}
            </button>
          </div>

          <label class="ic-mfield">
            <span>节点标题</span>
            <input v-model="branchForm.name" type="text" placeholder="例如：#7 行程约束下双腔低频耦合模增益下界" />
          </label>

          <label class="ic-mfield">
            <span>核心假设 / 百慕大阶段进展（支持 LaTeX 公式）</span>
            <textarea v-model="branchForm.hypothesis" rows="3" placeholder="输入核心发现、数学公式或前提条件…"></textarea>
          </label>

          <div class="ic-mgrid-2">
            <label class="ic-mfield">
              <span>当前生命状态（无 Spec JSON 时直接生效）</span>
              <select v-model="branchForm.verdictHint">
                <option value="PENDING">推进中 · 鲜活主干</option>
                <option value="GO">阶段突破 · GO 放行</option>
                <option value="NO_EFFECT">已证伪 / 剪枝 · 变灰末梢留痕</option>
              </select>
            </label>
            <label class="ic-mfield">
              <span>失效边界 / 证伪说明（可选）</span>
              <input v-model="branchForm.failureConditions" type="text" placeholder="例如：理想无损假设 R_lin=0，待验黏性损耗" />
            </label>
          </div>

          <label class="ic-mfield">
            <span>可执行 Spec JSON（可选；填写后自动运行确定性验真）</span>
            <textarea v-model="branchForm.specJson" rows="3" class="ic-mcode" placeholder="留空则按上方状态直接入画布；或填入 JSON 参数对象触发验真"></textarea>
          </label>
        </div>

        <footer class="ic-modal-foot">
          <button type="button" class="ic-action-btn" @click="closeCreateBranchModal">取消</button>
          <button
            type="button"
            class="ic-send-btn ic-modal-submit"
            :disabled="!!busy || !branchForm.name.trim()"
            @click="submitCreateBranch"
          >
            {{ busy ? '创建中…' : '+ 生长到画布 →' }}
          </button>
        </footer>
      </section>
    </div>
  </section>
</template>

<script setup>
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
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
  'fork-candidate',
  'create-branch',
  'open-exchange',
  'open-contract',
  'open-classic-lab',
  'verify-candidate',
  'run-jev',
  'select-delivery',
  'run-node-guide',
])

const TRUNK_PALETTE = [
  { id: 'sky', stroke: '#0284c7', darkStroke: '#38bdf8', soft: 'rgba(14, 165, 233, 0.14)', darkSoft: 'rgba(56, 189, 248, 0.16)' },
  { id: 'emerald', stroke: '#059669', darkStroke: '#34d399', soft: 'rgba(16, 185, 129, 0.14)', darkSoft: 'rgba(52, 211, 153, 0.16)' },
  { id: 'violet', stroke: '#7c3aed', darkStroke: '#a78bfa', soft: 'rgba(124, 58, 237, 0.14)', darkSoft: 'rgba(167, 139, 250, 0.18)' },
  { id: 'amber', stroke: '#d97706', darkStroke: '#fbbf24', soft: 'rgba(217, 119, 6, 0.14)', darkSoft: 'rgba(251, 191, 36, 0.16)' },
  { id: 'rose', stroke: '#e11d48', darkStroke: '#fb7185', soft: 'rgba(225, 29, 72, 0.13)', darkSoft: 'rgba(251, 113, 133, 0.16)' },
  { id: 'teal', stroke: '#0d9488', darkStroke: '#2dd4bf', soft: 'rgba(13, 148, 136, 0.14)', darkSoft: 'rgba(45, 212, 191, 0.16)' },
  { id: 'indigo', stroke: '#4f46e5', darkStroke: '#818cf8', soft: 'rgba(79, 70, 229, 0.14)', darkSoft: 'rgba(129, 140, 248, 0.18)' },
  { id: 'orange', stroke: '#ea580c', darkStroke: '#fb923c', soft: 'rgba(234, 88, 12, 0.14)', darkSoft: 'rgba(251, 146, 60, 0.16)' },
]

function trunkStrokeColor(idx) {
  const entry = TRUNK_PALETTE[Math.abs(idx) % TRUNK_PALETTE.length]
  return isDark.value ? entry.darkStroke : entry.stroke
}

function trunkSoftColor(idx) {
  const entry = TRUNK_PALETTE[Math.abs(idx) % TRUNK_PALETTE.length]
  return isDark.value ? entry.darkSoft : entry.soft
}

const isStrategyDomain = computed(() => (props.quest?.domain || props.projectOverview?.domain) === 'strategy')

const originPlatformLabel = computed(() => {
  const raw = String(props.quest?.origin_platform || props.projectOverview?.origin_platform || '').toLowerCase()
  if (raw.includes('bermuda')) return '百慕大科研平台 (Bermuda)'
  if (raw.includes('external')) return '外部实验 / 仿真台'
  if (isStrategyDomain.value) return '策略初始基线出发点'
  return 'Phoenix 研究出发点'
})

const viewportRef = ref(null)
const scale = ref(0.88)
const panX = ref(36)
const panY = ref(36)
const isPanning = ref(false)
const panStart = ref({ x: 0, y: 0, ox: 0, oy: 0 })

const readPref = (key, fallback, allowed) => {
  try {
    const v = globalThis.localStorage?.getItem(key)
    return allowed.includes(v) ? v : fallback
  } catch {
    return fallback
  }
}

const canvasScope = ref(props.initialCanvasScope === 'project' ? 'project' : 'stage')
const layoutDir = ref(readPref('phoenix_canvas_dir_v2', 'growth', ['growth', 'rtl', 'ttb', 'ltr']))
const growthViewMode = ref(readPref('phoenix_canvas_growth_view_v1', 'layered', ['layered', 'panorama']))
const drilldownTrunkId = ref('')
const projectTopology = ref(readPref('phoenix_canvas_topology', 'radial', ['radial', 'chain']))
const expandedStageIds = ref([])
const statusFilter = ref('all')
const witheredDisplay = ref('normal') // 'normal' | 'fade' | 'hide'
const focusedTrunkId = ref('')

const isSingleStageGrowth = computed(
  () => layoutDir.value === 'growth' && !(canvasScope.value === 'project' && (props.projectOverview?.stages?.length || 0) > 1),
)
const isL1StrategicOverview = computed(
  () => isSingleStageGrowth.value && growthViewMode.value === 'layered' && !drilldownTrunkId.value,
)
const isL2TrunkDrilldown = computed(
  () => isSingleStageGrowth.value && growthViewMode.value === 'layered' && !!drilldownTrunkId.value,
)

function setGrowthViewMode(mode) {
  growthViewMode.value = mode === 'panorama' ? 'panorama' : 'layered'
  try { globalThis.localStorage?.setItem('phoenix_canvas_growth_view_v1', growthViewMode.value) } catch { /* ignore */ }
  if (growthViewMode.value === 'layered') {
    drilldownTrunkId.value = ''
    statusFilter.value = 'all'
    inspectorOpen.value = false
  }
  nextTick(() => fitToView())
}

function enterTrunkDrilldown(trunkId, candidateId = '') {
  if (!trunkId) return
  layoutDir.value = 'growth'
  growthViewMode.value = 'layered'
  drilldownTrunkId.value = trunkId
  focusedTrunkId.value = ''
  statusFilter.value = 'all'
  if (candidateId) {
    selectedNodeId.value = candidateId
    inspectorOpen.value = true
  } else {
    inspectorOpen.value = false
  }
  nextTick(() => fitToView())
}

function exitTrunkDrilldown() {
  drilldownTrunkId.value = ''
  statusFilter.value = 'all'
  inspectorOpen.value = false
  nextTick(() => fitToView())
}

function onCanvasNodeClick(node) {
  if (!node) return
  if (node.kind === 'trunk_hub' && node.trunkData?.trunkId) {
    enterTrunkDrilldown(node.trunkData.trunkId)
    return
  }
  selectNode(node.id)
}

function onCanvasNodeDblClick(node) {
  if (!node) return
  if (node.kind === 'stage_milestone' && node.stageData?.quest_id) {
    enterStageFineCanvas(node.stageData.quest_id)
  } else if (node.kind === 'trunk_hub' && node.trunkData?.trunkId) {
    enterTrunkDrilldown(node.trunkData.trunkId)
  }
}

function onCanvasKeyDown(ev) {
  if (ev.key === 'Escape' && isL2TrunkDrilldown.value && !forkTarget.value && !createBranchOpen.value) {
    exitTrunkDrilldown()
  }
}

function cycleWitheredDisplay() {
  const order = ['normal', 'fade', 'hide']
  witheredDisplay.value = order[(order.indexOf(witheredDisplay.value) + 1) % order.length]
}

function toggleFocusTrunk(trunkId) {
  focusedTrunkId.value = focusedTrunkId.value === trunkId ? '' : trunkId
}

const createBranchOpen = ref(false)
const branchError = ref('')
const branchForm = ref({
  trunkLabel: '',
  roundIndex: 1,
  name: '',
  hypothesis: '',
  failureConditions: '',
  verdictHint: 'PENDING',
  specJson: '',
})

function openCreateBranchModal(presetTrunk = '') {
  branchError.value = ''
  const nextRound = Math.max(1, growthTelemetry.value.maxDepth || 1)
  branchForm.value = {
    trunkLabel: presetTrunk || '',
    roundIndex: nextRound,
    name: '',
    hypothesis: '',
    failureConditions: '',
    verdictHint: 'PENDING',
    specJson: '',
  }
  createBranchOpen.value = true
}

function closeCreateBranchModal() {
  createBranchOpen.value = false
  branchError.value = ''
}

function submitCreateBranch() {
  if (!branchForm.value.name.trim()) {
    branchError.value = '请填写节点标题。'
    return
  }
  let parsedSpec = undefined
  const raw = branchForm.value.specJson.trim()
  if (raw) {
    try {
      const obj = JSON.parse(raw)
      if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
        branchError.value = 'Spec 必须是 JSON 对象（{ ... }）。'
        return
      }
      parsedSpec = obj
    } catch {
      branchError.value = 'Spec JSON 格式有误，请检查语法。'
      return
    }
  }
  emit('create-branch', {
    name: branchForm.value.name.trim(),
    trunk_label: branchForm.value.trunkLabel.trim() || branchForm.value.name.trim().slice(0, 20),
    round_index: Math.max(1, Number(branchForm.value.roundIndex || 1)),
    hypothesis: branchForm.value.hypothesis.trim(),
    failure_conditions: branchForm.value.failureConditions.trim(),
    verdict_hint: branchForm.value.verdictHint,
    spec: parsedSpec,
    auto_verify: !!parsedSpec,
  })
  closeCreateBranchModal()
}

const forkTarget = ref(null)
const forkError = ref('')
const forkForm = ref({
  name: '',
  trunkLabel: '',
  roundIndex: 2,
  reopenCondition: '',
  hypothesisAddendum: '',
  specJson: '{}',
  autoVerify: true,
})
const pendingForkCandidateId = ref('')

const forkIsFalsified = computed(() => {
  const v = String(forkTarget.value?.verdict || '').toUpperCase()
  return v === 'NO_EFFECT' || v === 'FAIL_CLOSED'
})

function openForkModal(cand) {
  if (!cand) return
  forkTarget.value = cand
  forkError.value = ''
  const isBad = ['NO_EFFECT', 'FAIL_CLOSED'].includes(String(cand.verdict || '').toUpperCase())
  const parentRound = Math.max(1, Number(cand.provenance?.round_index || 1))
  forkForm.value = {
    name: `${cand.name}${isBad ? ' · 重激活' : ' · 补充演进'}`,
    trunkLabel: cand.provenance?.trunk_label || cand.cross_domain_lens || '',
    roundIndex: parentRound + 1,
    reopenCondition: '',
    hypothesisAddendum: '',
    specJson: JSON.stringify(cand.spec || {}, null, 2),
    autoVerify: Object.keys(cand.spec || {}).length > 0,
  }
}

function closeForkModal() {
  forkTarget.value = null
  forkError.value = ''
}

function submitFork() {
  if (!forkTarget.value) return
  if (forkIsFalsified.value && !forkForm.value.reopenCondition.trim()) {
    forkError.value = '重新激活已证伪节点必须明确填写「重开条件 / 失效解除前提」。'
    return
  }
  let parsedSpec = undefined
  const raw = forkForm.value.specJson.trim()
  if (raw) {
    try {
      const obj = JSON.parse(raw)
      if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
        forkError.value = '可执行 Spec 必须是 JSON 对象（{ ... }）。'
        return
      }
      parsedSpec = obj
    } catch {
      forkError.value = '可执行 Spec JSON 格式有误，请检查引号或逗号。'
      return
    }
  }
  emit('fork-candidate', {
    parentCandidateId: forkTarget.value.candidate_id,
    name: forkForm.value.name.trim(),
    trunk_label: forkForm.value.trunkLabel.trim(),
    round_index: Math.max(1, Number(forkForm.value.roundIndex || 2)),
    reopen_condition: forkForm.value.reopenCondition.trim(),
    hypothesis_addendum: forkForm.value.hypothesisAddendum.trim(),
    spec: parsedSpec,
    auto_verify: forkForm.value.autoVerify,
  })
  closeForkModal()
}

function enterStageAndFork(questId, candidateId) {
  if (questId && questId !== props.quest?.quest_id) {
    pendingForkCandidateId.value = candidateId
    enterStageFineCanvas(questId, candidateId)
  } else {
    canvasScope.value = 'stage'
    const cand = props.candidates.find((c) => c.candidate_id === candidateId)
    if (cand) openForkModal(cand)
  }
}

watch(
  () => props.candidates,
  (list) => {
    if (pendingForkCandidateId.value && list?.length) {
      const found = list.find((c) => c.candidate_id === pendingForkCandidateId.value)
      if (found) {
        pendingForkCandidateId.value = ''
        openForkModal(found)
      }
    }
  },
)

const layoutDirLabel = computed(() => ({
  growth: '⇝ 双端生长 (出发点→终点)',
  rtl: '← 逆向 (右→左)',
  ttb: '↓ 漏斗 (上→下)',
  ltr: '→ 正向 (左→右)',
})[layoutDir.value] || '⇝ 双端生长')

function setLayoutDir(dir) {
  layoutDir.value = dir
  try { globalThis.localStorage?.setItem('phoenix_canvas_dir_v2', dir) } catch { /* ignore */ }
  nextTick(() => fitToView())
}

function setProjectTopology(topo) {
  projectTopology.value = topo
  try { globalThis.localStorage?.setItem('phoenix_canvas_topology', topo) } catch { /* ignore */ }
  nextTick(() => fitToView())
}

function toggleExpandStage(questId) {
  if (!questId) return
  if (expandedStageIds.value.includes(questId)) {
    expandedStageIds.value = expandedStageIds.value.filter((id) => id !== questId)
  } else {
    expandedStageIds.value = [...expandedStageIds.value, questId]
  }
  nextTick(() => fitToView())
}
const selectedNodeId = ref('__target__')
const inspectorOpen = ref(false)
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

const activeBaselines = computed(() => {
  if (!isStrategyDomain.value) return []
  return ((props.factory?.production_baselines || props.factory?.baselines || [])).filter((b) => b.enabled !== false)
})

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

function makeBezierEdge(
  fromNode,
  toNode,
  {
    id,
    tone = 'pending',
    label = '',
    trunkId = '',
    trunkPaletteIdx = undefined,
    trunkColor = '',
    withered = false,
    isTether = false,
    tetherSolid = false,
    isReopen = false,
  },
) {
  let x1, y1, x2, y2, path, midX, midY
  const toLeft = toNode.x + toNode.w <= fromNode.x + 12
  const toRight = toNode.x >= fromNode.x + fromNode.w - 12
  const toBelow = toNode.y >= fromNode.y + fromNode.h - 12
  const toAbove = toNode.y + toNode.h <= fromNode.y + 12

  if (toLeft) {
    x1 = fromNode.x
    y1 = fromNode.y + fromNode.h / 2
    x2 = toNode.x + toNode.w
    y2 = toNode.y + toNode.h / 2
    const dx = Math.max(46, Math.abs(x1 - x2) * 0.46)
    path = `M ${x1} ${y1} C ${x1 - dx} ${y1}, ${x2 + dx} ${y2}, ${x2} ${y2}`
    midX = (x1 + x2) / 2
    midY = (y1 + y2) / 2
  } else if (toRight) {
    x1 = fromNode.x + fromNode.w
    y1 = fromNode.y + fromNode.h / 2
    x2 = toNode.x
    y2 = toNode.y + toNode.h / 2
    const dx = Math.max(46, Math.abs(x2 - x1) * 0.46)
    path = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`
    midX = (x1 + x2) / 2
    midY = (y1 + y2) / 2
  } else if (toBelow) {
    x1 = fromNode.x + fromNode.w / 2
    y1 = fromNode.y + fromNode.h
    x2 = toNode.x + toNode.w / 2
    y2 = toNode.y
    const dy = Math.max(36, Math.abs(y2 - y1) * 0.48)
    path = `M ${x1} ${y1} C ${x1} ${y1 + dy}, ${x2} ${y2 - dy}, ${x2} ${y2}`
    midX = (x1 + x2) / 2
    midY = (y1 + y2) / 2
  } else if (toAbove) {
    x1 = fromNode.x + fromNode.w / 2
    y1 = fromNode.y
    x2 = toNode.x + toNode.w / 2
    y2 = toNode.y + toNode.h
    const dy = Math.max(36, Math.abs(y1 - y2) * 0.48)
    path = `M ${x1} ${y1} C ${x1} ${y1 - dy}, ${x2} ${y2 + dy}, ${x2} ${y2}`
    midX = (x1 + x2) / 2
    midY = (y1 + y2) / 2
  } else {
    x1 = fromNode.x + fromNode.w / 2
    y1 = fromNode.y + fromNode.h / 2
    x2 = toNode.x + toNode.w / 2
    y2 = toNode.y + toNode.h / 2
    path = `M ${x1} ${y1} L ${x2} ${y2}`
    midX = (x1 + x2) / 2
    midY = (y1 + y2) / 2
  }
  return {
    id,
    from: fromNode.id,
    to: toNode.id,
    tone,
    trunkId,
    trunkPaletteIdx,
    trunkColor,
    withered,
    isTether,
    tetherSolid,
    isReopen,
    path,
    midX,
    midY,
    label,
    labelWidth: label ? Math.max(62, label.length * 10 + 18) : 0,
  }
}

function edgeMarkerUrl(edge) {
  if (edge.withered) return 'url(#ic-arr-withered)'
  if (edge.trunkPaletteIdx !== undefined && edge.trunkPaletteIdx !== null) {
    return `url(#ic-arr-trunk-${Math.abs(edge.trunkPaletteIdx) % TRUNK_PALETTE.length})`
  }
  if (edge.isTether) return 'url(#ic-arr-tether)'
  return `url(#ic-arr-${['go', 'falsified', 'exchange', 'target'].includes(edge.tone) ? edge.tone : 'default'})`
}

function nodeCardStyle(node) {
  const style = { left: `${node.x}px`, top: `${node.y}px`, width: `${node.w}px` }
  if (!node.withered && node.trunkColor) {
    style['--trunk-color'] = node.trunkColor
    style['--trunk-soft'] = node.trunkSoft || 'rgba(56, 189, 248, 0.14)'
  }
  return style
}

function isNodeDimmed(node) {
  if (!focusedTrunkId.value) return false
  if (['origin', 'target', 'project_root'].includes(node.kind)) return false
  return node.trunkId !== focusedTrunkId.value
}

function isEdgeDimmed(edge) {
  if (!focusedTrunkId.value) return false
  return edge.trunkId && edge.trunkId !== focusedTrunkId.value
}

function buildCompactHighlightNode(hl, st, { x, y, w, h, compact = false }) {
  const v = String(hl.verdict || 'PENDING').toUpperCase()
  const hlTone = v === 'GO' ? 'go' : (v === 'NO_EFFECT' || v === 'FAIL_CLOSED' ? 'falsified' : 'pending')
  const m = hl.metrics || {}
  const hlChips = []
  if (m.sharpe !== undefined) hlChips.push({ text: `Sh ${fmtNum(m.sharpe)}`, tone: Number(m.sharpe) >= 0.7 ? 'go' : '' })
  if (m.cagr_pct !== undefined) hlChips.push({ text: `CAGR ${fmtNum(m.cagr_pct, 1)}%` })
  if (m.max_drawdown !== undefined) hlChips.push({ text: `DD ${fmtDd(m.max_drawdown)}` })
  if (m.net_pnl !== undefined && hlChips.length < 3) hlChips.push({ text: `PnL ${fmtPnl(m.net_pnl)}` })
  if (!hlChips.length) hlChips.push({ text: `Score ${fmtNum(hl.score, 1)}` })
  return {
    id: `hl_${hl.candidate_id}`,
    kind: 'panoramic_highlight',
    highlightData: hl,
    stageIndex: st.stage_index,
    stageQuestId: st.quest_id,
    tone: hlTone,
    badge: v === 'GO' ? `S${st.stage_index} · GO` : (hlTone === 'falsified' ? `S${st.stage_index} · 证伪` : `S${st.stage_index} · ${v}`),
    meta: `Score ${fmtNum(hl.score, 1)}`,
    title: hl.name,
    subtitle: compact ? '' : (hl.summary || hl.hypothesis || ''),
    chips: hlChips.slice(0, 3),
    x,
    y,
    w,
    h,
  }
}

// Build Deterministic DAG Nodes + Edges
// Supports: RTL (← 逆向), TTB (↓ 漏斗), LTR (→ 正向) × Radial/Chain Panoramic + Inline Stage Expansion + Single-Stage Drill-Down
const graphModel = computed(() => {
  const nodes = []
  const edges = []
  if (!props.quest) return { nodes, edges }

  const dir = layoutDir.value

  // ── MODE A: PROJECT PANORAMIC CANVAS ──
  if (canvasScope.value === 'project' && (props.projectOverview?.stages?.length || 0) > 1) {
    const stages = props.projectOverview.stages
    const stageW = 304
    const stageH = 264
    const childW = 264
    const childHCompact = 188
    const childHFull = 256

    const makeStageNode = (st, x, y) => {
      const isCurrent = st.quest_id === props.quest.quest_id
      const tone = st.go_count > 0 ? (isCurrent ? 'target' : 'go') : (st.falsified_count > 0 ? 'falsified' : 'pending')
      const chips = [
        { text: `${st.candidate_count} 次尝试` },
        { text: `放行 ${st.go_count}`, tone: st.go_count > 0 ? 'go' : '' },
        { text: `证伪 ${st.falsified_count}`, tone: st.falsified_count > 0 ? 'bad' : '' },
      ]
      if (st.exchange_count > 0) chips.push({ text: `互证 ${st.exchange_count}`, tone: 'ex' })
      return {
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
        y,
        w: stageW,
        h: stageH,
      }
    }

    // ── A0: DUAL-ANCHOR INFINITE LIVING TRUNK GROWTH (Left ORIGIN -> Multi-Color Trunks -> Right TARGET LOCK) ──
    if (dir === 'growth') {
      const originW = 312
      const originH = 224
      const rootW = 330
      const rootStandards = [
        ...(props.projectOverview.hard_constraints || []).slice(0, 3).map((s) => `硬红线：${s}`),
        ...activeBaselines.value.slice(0, 1).map((b) => `基线对标：${b.name} (Sh ${fmtNum(b.sharpe)})`),
      ].slice(0, 3)
      const rootH = rootStandards.length ? 258 : 204

      const originNode = {
        id: '__origin__',
        kind: 'origin',
        tone: 'origin',
        badge: `◉ 出发点 · ORIGIN`,
        meta: originPlatformLabel.value,
        title: props.projectOverview.origin_title || `探索出发点 · ${props.projectOverview.title}`,
        subtitle: props.projectOverview.origin_summary || stages[0]?.objective || '由此出发沿多条鲜活主干向右侧终极目标持续生长与证伪。',
        chips: [
          { text: `${stages.length} 主干簇` },
          { text: `累计 ${props.projectOverview.total_candidates} 节点` },
        ],
        x: 44,
        y: 44,
        w: originW,
        h: originH,
      }
      nodes.push(originNode)

      const stageColX = 44 + originW + 156
      let cursorY = 44
      let maxFrontierX = stageColX + stageW
      const stageFrontierMap = []

      stages.forEach((st, sIdx) => {
        const trunkId = `stage_trunk_${st.quest_id}`
        const pIdx = sIdx % TRUNK_PALETTE.length
        const tColor = trunkStrokeColor(pIdx)
        const tSoft = trunkSoftColor(pIdx)
        const stageAllDead = st.candidate_count > 0 && st.go_count === 0 && st.falsified_count === st.candidate_count

        const isExp = expandedStageIds.value.includes(st.quest_id)
        const rawItems = isExp ? (st.candidates || st.highlights || []) : (st.highlights || []).slice(0, 3)
        // Sort living nodes above withered gray nerve endings inside each trunk band
        const items = [...rawItems].sort((a, b) => {
          const aw = ['NO_EFFECT', 'FAIL_CLOSED'].includes(String(a.verdict || '').toUpperCase()) ? 1 : 0
          const bw = ['NO_EFFECT', 'FAIL_CLOSED'].includes(String(b.verdict || '').toUpperCase()) ? 1 : 0
          if (aw !== bw) return aw - bw
          return Number(b.score || 0) - Number(a.score || 0)
        })

        const itemH = isExp ? childHCompact : childHFull
        const maxRowsPerCol = isExp ? 4 : 3
        const colsUsed = items.length ? Math.ceil(items.length / maxRowsPerCol) : 0
        const rowsUsed = items.length ? Math.min(maxRowsPerCol, items.length) : 1
        const clusterH = items.length ? rowsUsed * (itemH + 22) - 22 : stageH
        const bandH = Math.max(stageH, clusterH)
        const sy = cursorY + Math.round((bandH - stageH) / 2)

        const sNode = {
          ...makeStageNode(st, stageColX, sy),
          trunkId,
          trunkLabel: `S${st.stage_index} · ${st.title.slice(0, 12)}`,
          trunkPaletteIdx: pIdx,
          trunkColor: tColor,
          trunkSoft: tSoft,
          withered: stageAllDead,
          roundIndex: st.stage_index,
        }
        nodes.push(sNode)

        edges.push(
          makeBezierEdge(originNode, sNode, {
            id: `org_${sNode.id}`,
            tone: stageAllDead ? 'falsified' : 'go',
            label: `主干 S${st.stage_index}`,
            trunkId,
            trunkPaletteIdx: pIdx,
            trunkColor: tColor,
            withered: stageAllDead,
          }),
        )

        const livingFrontier = []
        const childMap = new Map()
        items.forEach((hl, i) => {
          const depthCol = Math.floor(i / maxRowsPerCol)
          const rowInCol = i % maxRowsPerCol
          const cx = stageColX + stageW + 124 + depthCol * (childW + 64)
          const cy = cursorY + rowInCol * (itemH + 22)
          const v = String(hl.verdict || 'PENDING').toUpperCase()
          const isWithered = v === 'NO_EFFECT' || v === 'FAIL_CLOSED'
          const hNode = {
            ...buildCompactHighlightNode(hl, st, { x: cx, y: cy, w: childW, h: itemH, compact: isExp }),
            badge: isWithered ? `× 末梢枯萎 · S${st.stage_index}` : (v === 'GO' ? `● 主干突破 · S${st.stage_index}` : `● S${st.stage_index} 推进`),
            trunkId,
            trunkLabel: sNode.trunkLabel,
            trunkPaletteIdx: pIdx,
            trunkColor: tColor,
            trunkSoft: tSoft,
            withered: isWithered,
            roundIndex: Math.max(st.stage_index, Number(hl.round_index || 1) + depthCol),
          }
          nodes.push(hNode)
          childMap.set(hl.candidate_id, hNode)
          maxFrontierX = Math.max(maxFrontierX, cx + childW)
          if (!isWithered) livingFrontier.push(hNode)
        })

        // Connect edges inside trunk cluster (honoring lineage parent -> child when expanded)
        items.forEach((hl) => {
          const hNode = childMap.get(hl.candidate_id)
          if (!hNode) return
          const parentNode = hl.parent_candidate_id && childMap.has(hl.parent_candidate_id)
            ? childMap.get(hl.parent_candidate_id)
            : sNode
          const isReopen = !!hl.reopened_from_falsified
          edges.push(
            makeBezierEdge(parentNode, hNode, {
              id: `tr_${parentNode.id}_${hNode.id}`,
              tone: hNode.tone,
              label: isReopen ? '↻ 重激活' : (isExp ? '' : (hNode.withered ? '枯萎' : (hNode.tone === 'go' ? '主干突破' : '推进'))),
              trunkId,
              trunkPaletteIdx: pIdx,
              trunkColor: tColor,
              withered: hNode.withered,
              isReopen,
            }),
          )
        })

        stageFrontierMap.push({ sNode, livingFrontier, stageAllDead, trunkId, pIdx, tColor, hasGo: st.go_count > 0 })
        cursorY += bandH + 64
      })

      const totalBandH = Math.max(originH, cursorY - 64)
      originNode.y = Math.max(44, Math.round((totalBandH - originH) / 2))

      const rootNode = {
        id: '__project_root__',
        kind: 'project_root',
        tone: 'target',
        badge: `◎ 终极目标 · TARGET LOCK`,
        meta: `${stages.length} 主干汇聚`,
        title: props.projectOverview.title,
        subtitle: props.projectOverview.objective || `累计 ${props.projectOverview.total_candidates} 次尝试`,
        standards: rootStandards,
        chips: [
          { text: `放行 ${props.projectOverview.total_go}`, tone: 'go' },
          { text: `枯萎 ${props.projectOverview.total_falsified}`, tone: 'bad' },
        ],
        x: Math.max(stageColX + stageW + 260, maxFrontierX + 190),
        y: Math.max(44, Math.round((totalBandH - rootH) / 2)),
        w: rootW,
        h: rootH,
      }
      nodes.push(rootNode)

      // Luminous convergence tethers: ONLY living frontiers reach toward TARGET LOCK!
      for (const entry of stageFrontierMap) {
        if (entry.stageAllDead) continue
        const tips = entry.livingFrontier.length
          ? [...entry.livingFrontier].sort((a, b) => (b.x - a.x) || (b.tone === 'go' ? 1 : -1)).slice(0, 2)
          : [entry.sNode]
        for (const tip of tips) {
          edges.push(
            makeBezierEdge(tip, rootNode, {
              id: `tether_${tip.id}__target`,
              tone: tip.tone === 'go' ? 'go' : 'target',
              label: tip.tone === 'go' ? '逼近目标 →' : '',
              trunkId: entry.trunkId,
              trunkPaletteIdx: entry.pIdx,
              trunkColor: entry.tColor,
              withered: false,
              isTether: true,
              tetherSolid: tip.tone === 'go',
            }),
          )
        }
      }
      return { nodes, edges }
    }

    // ── A1: RADIAL TOPOLOGY (1 Project Target Lock -> N Independent Directions + Inline Expansion) ──
    if (projectTopology.value === 'radial') {
      const rootW = 324
      const rootStandards = [
        ...(props.projectOverview.hard_constraints || []).slice(0, 3).map((s) => `硬红线：${s}`),
        ...activeBaselines.value.slice(0, 1).map((b) => `基线对标：${b.name} (Sh ${fmtNum(b.sharpe)})`),
      ].slice(0, 3)
      const rootH = rootStandards.length ? 248 : 192
      const rootNode = {
        id: '__project_root__',
        kind: 'project_root',
        tone: 'target',
        badge: `逆向终极目标 · TARGET LOCK`,
        meta: `${stages.length} 扩散方向`,
        title: props.projectOverview.title,
        subtitle: props.projectOverview.objective || `累计 ${props.projectOverview.total_candidates} 次尝试`,
        standards: rootStandards,
        chips: [
          { text: `${stages.length} 方向` },
          { text: `放行 ${props.projectOverview.total_go}`, tone: 'go' },
          { text: `证伪 ${props.projectOverview.total_falsified}`, tone: 'bad' },
        ],
        x: 40,
        y: 40,
        w: rootW,
        h: rootH,
      }
      nodes.push(rootNode)

      if (dir === 'ttb') {
        // Top-to-Bottom Radial Funnel: Root centered on top, 5 stages spread horizontally, children cascade below
        let cursorX = 40
        const stageRowY = 286
        const stageNodes = []
        stages.forEach((st) => {
          const isExp = expandedStageIds.value.includes(st.quest_id)
          const items = isExp ? (st.candidates || st.highlights || []) : (st.highlights || []).slice(0, 2)
          const subCols = isExp && items.length > 4 ? 2 : 1
          const slotW = Math.max(stageW, subCols * (childW + 18) - 18)
          const sx = cursorX + Math.round((slotW - stageW) / 2)
          const sNode = makeStageNode(st, sx, stageRowY)
          nodes.push(sNode)
          stageNodes.push(sNode)
          edges.push(makeBezierEdge(rootNode, sNode, { id: `rad_${sNode.id}`, tone: sNode.tone, label: `方向 S${st.stage_index}` }))

          const itemH = isExp ? childHCompact : childHFull
          items.forEach((hl, i) => {
            const cCol = i % subCols
            const cRow = Math.floor(i / subCols)
            const cx = cursorX + cCol * (childW + 18) + (subCols === 1 ? Math.round((slotW - childW) / 2) : 0)
            const cy = stageRowY + stageH + 54 + cRow * (itemH + 16)
            const hNode = buildCompactHighlightNode(hl, st, { x: cx, y: cy, w: childW, h: itemH, compact: isExp })
            nodes.push(hNode)
            edges.push(makeBezierEdge(sNode, hNode, { id: `exp_${sNode.id}_${hNode.id}`, tone: hNode.tone, label: isExp ? '' : (hNode.tone === 'go' ? '突破' : '证伪') }))
          })
          cursorX += slotW + 52
        })
        const totalW = Math.max(rootW + 80, cursorX - 52 + 40)
        rootNode.x = Math.max(40, Math.round((totalW - rootW) / 2))
        rootNode.y = 36
        // Recompute root->stage edges after centering root
        edges.splice(0, edges.length)
        for (const sNode of stageNodes) {
          edges.push(makeBezierEdge(rootNode, sNode, { id: `rad_${sNode.id}`, tone: sNode.tone, label: `方向 S${sNode.stageData.stage_index}` }))
        }
        // Re-add stage->child edges
        for (const n of nodes) {
          if (n.kind === 'panoramic_highlight') {
            const parentStage = stageNodes.find((s) => s.stageData.quest_id === n.stageQuestId)
            if (parentStage) {
              const isExp = expandedStageIds.value.includes(parentStage.stageData.quest_id)
              edges.push(makeBezierEdge(parentStage, n, { id: `exp_${parentStage.id}_${n.id}`, tone: n.tone, label: isExp ? '' : (n.tone === 'go' ? '突破' : '证伪') }))
            }
          }
        }
        return { nodes, edges }
      }

      // Horizontal Radial: RTL (Root on RIGHT -> Stages on LEFT -> Expanded attempts further LEFT) or LTR mirror!
      const isRtl = dir === 'rtl'
      const maxExpandedCols = Math.max(
        1,
        ...stages.map((st) => {
          const isExp = expandedStageIds.value.includes(st.quest_id)
          const cnt = (isExp ? (st.candidates || st.highlights || []) : (st.highlights || []).slice(0, 2)).length
          return isExp ? Math.min(3, Math.ceil(cnt / 4)) : (cnt > 0 ? 1 : 0)
        }),
      )
      const childSpanW = maxExpandedCols * (childW + 22) + 64
      const stageColX = isRtl ? (44 + childSpanW) : (44 + rootW + 120)
      const rootColX = isRtl ? (stageColX + stageW + 120) : 44

      let cursorY = 44
      const stageNodes = []
      stages.forEach((st) => {
        const isExp = expandedStageIds.value.includes(st.quest_id)
        const items = isExp ? (st.candidates || st.highlights || []) : (st.highlights || []).slice(0, 2)
        const itemH = isExp ? childHCompact : childHFull
        const perCol = isExp ? Math.max(3, Math.ceil(items.length / 3)) : Math.max(1, items.length)
        const clusterH = items.length ? perCol * (itemH + 14) - 14 : stageH
        const bandH = Math.max(stageH, clusterH)
        const sy = cursorY + Math.round((bandH - stageH) / 2)

        const sNode = makeStageNode(st, stageColX, sy)
        nodes.push(sNode)
        stageNodes.push(sNode)

        items.forEach((hl, i) => {
          const depthCol = Math.floor(i / perCol)
          const rowInCol = i % perCol
          const cx = isRtl
            ? (stageColX - 78 - (depthCol + 1) * childW - depthCol * 22)
            : (stageColX + stageW + 78 + depthCol * (childW + 22))
          const cy = cursorY + rowInCol * (itemH + 14)
          const hNode = buildCompactHighlightNode(hl, st, { x: cx, y: cy, w: childW, h: itemH, compact: isExp })
          nodes.push(hNode)
          edges.push(makeBezierEdge(sNode, hNode, { id: `exp_${sNode.id}_${hNode.id}`, tone: hNode.tone, label: isExp ? '' : (hNode.tone === 'go' ? '突破' : '证伪') }))
        })
        cursorY += bandH + 42
      })

      rootNode.x = rootColX
      rootNode.y = Math.max(44, Math.round((cursorY - 42 - rootH) / 2))
      for (const sNode of stageNodes) {
        edges.push(makeBezierEdge(rootNode, sNode, { id: `rad_${sNode.id}`, tone: sNode.tone, label: `S${sNode.stageData.stage_index}` }))
      }
      return { nodes, edges }
    }

    // ── A2: SEQUENTIAL CHAIN TOPOLOGY (S1 <-> S2 <-> S3 <-> S4 <-> S5) ──
    if (dir === 'ttb') {
      // Top-down evolution chain: S5 converged target at top cascading down to S1, children fan to right
      const ordered = [...stages].reverse()
      let cursorY = 44
      let prevStageNode = null
      ordered.forEach((st) => {
        const isExp = expandedStageIds.value.includes(st.quest_id)
        const items = isExp ? (st.candidates || st.highlights || []) : (st.highlights || []).slice(0, 2)
        const itemH = isExp ? childHCompact : childHFull
        const subCols = isExp ? 3 : 2
        const rows = Math.max(1, Math.ceil(items.length / subCols))
        const bandH = Math.max(stageH, rows * (itemH + 14) - 14)

        const sNode = makeStageNode(st, 44, cursorY)
        nodes.push(sNode)
        if (prevStageNode) {
          const evoLbl = prevStageNode.stageData.stage_milestone
            ? prevStageNode.stageData.stage_milestone.split(/[·：]/)[0].slice(0, 10)
            : `溯源 S${st.stage_index}`
          edges.push(makeBezierEdge(prevStageNode, sNode, { id: `evo_${prevStageNode.id}_${sNode.id}`, tone: 'go', label: evoLbl }))
        }
        items.forEach((hl, i) => {
          const cCol = i % subCols
          const cRow = Math.floor(i / subCols)
          const hNode = buildCompactHighlightNode(hl, st, {
            x: 44 + stageW + 84 + cCol * (childW + 18),
            y: cursorY + cRow * (itemH + 14),
            w: childW,
            h: itemH,
            compact: isExp,
          })
          nodes.push(hNode)
          edges.push(makeBezierEdge(sNode, hNode, { id: `br_${sNode.id}_${hNode.id}`, tone: hNode.tone, label: isExp ? '' : '' }))
        })
        prevStageNode = sNode
        cursorY += bandH + 54
      })
      return { nodes, edges }
    }

    // Horizontal Chain: LTR (S1 -> S5) or RTL (S1 <- S2 <- ... <- S5, latest target anchored right!)
    const isRtl = dir === 'rtl'
    let cursorX = 44
    const stageY = 48
    const stageNodes = []
    stages.forEach((st) => {
      const isExp = expandedStageIds.value.includes(st.quest_id)
      const items = isExp ? (st.candidates || st.highlights || []) : (st.highlights || [])
      const subCols = isExp && items.length > 4 ? 2 : 1
      const slotW = Math.max(stageW, subCols * (childW + 16) - 16)
      const sx = cursorX + Math.round((slotW - stageW) / 2)
      const sNode = makeStageNode(st, sx, stageY)
      nodes.push(sNode)
      stageNodes.push(sNode)

      const itemH = isExp ? childHCompact : childHFull
      items.forEach((hl, i) => {
        const cCol = i % subCols
        const cRow = Math.floor(i / subCols)
        const cx = cursorX + cCol * (childW + 16) + (subCols === 1 ? Math.round((slotW - childW) / 2) : 0)
        const cy = stageY + stageH + 52 + cRow * (itemH + 16)
        const hNode = buildCompactHighlightNode(hl, st, { x: cx, y: cy, w: childW, h: itemH, compact: isExp })
        nodes.push(hNode)
        edges.push(makeBezierEdge(sNode, hNode, { id: `br_${sNode.id}_${hNode.id}`, tone: hNode.tone, label: isExp ? '' : (hNode.tone === 'go' ? '突破' : '证伪') }))
      })
      cursorX += slotW + 86
    })

    for (let i = 1; i < stageNodes.length; i++) {
      const sPrev = stageNodes[i - 1]
      const sCurr = stageNodes[i]
      const evoLabel = sCurr.stageData.stage_milestone
        ? sCurr.stageData.stage_milestone.split(/[·：]/)[0].slice(0, 10)
        : `S${sPrev.stageData.stage_index}→S${sCurr.stageData.stage_index}`
      // In RTL inverse mode, arrows trace backward from S5 (right) <- to S1 (left)
      edges.push(
        isRtl
          ? makeBezierEdge(sCurr, sPrev, { id: `evo_${sCurr.id}_${sPrev.id}`, tone: 'target', label: `← ${evoLabel}` })
          : makeBezierEdge(sPrev, sCurr, { id: `evo_${sPrev.id}_${sCurr.id}`, tone: 'go', label: evoLabel }),
      )
    }
    return { nodes, edges }
  }

  // ── MODE B0: DUAL-ANCHOR INFINITE LIVING TRUNK GROWTH (Single-Stage / New Project Canvas) ──
  if (dir === 'growth') {
    const originW = 316
    const originH = 248
    const nodeW = 282
    const nodeH = 252
    const targetW = 330
    const targetStandards = [
      ...(props.quest.hard_constraints || []).slice(0, 3).map((s) => `硬红线：${s}`),
      ...(props.quest.acceptance_criteria || []).slice(0, 1).map((s) => `验收标准：${s}`),
    ].slice(0, 3)
    const targetH = targetStandards.length ? 260 : 204

    const originNode = {
      id: '__origin__',
      kind: 'origin',
      tone: 'origin',
      badge: `◉ 出发点 · ORIGIN`,
      meta: originPlatformLabel.value,
      title: props.quest.origin_title || `出发点 · ${props.quest.title}`,
      subtitle: props.quest.origin_summary || '从初始命题或百慕大正向推导出发，多条鲜活主干持续向右侧 Phoenix 终极目标无限生长。',
      chips: [
        { text: `S${props.quest.stage_index || 1}` },
        { text: `${props.candidates.length} 演化节点` },
      ],
      x: 44,
      y: 72,
      w: originW,
      h: originH,
    }
    nodes.push(originNode)

    const targetChips = [
      { text: props.quest.verifier_id || 'verifier' },
      { text: `${(props.quest.hard_constraints || []).length} 条硬红线` },
    ]
    if (activeBaselines.value.length) {
      targetChips.push({ text: `${activeBaselines.value.length} 条在役基线` })
    }
    const targetNode = {
      id: '__target__',
      kind: 'target',
      tone: 'target',
      badge: `◎ 终极目标 · TARGET LOCK`,
      meta: `S${props.quest.stage_index || 1} · v${props.quest.revision || 1}`,
      title: props.quest.title,
      subtitle: props.quest.objective,
      standards: targetStandards,
      chips: targetChips,
      x: 620,
      y: 58,
      w: targetW,
      h: targetH,
    }

    const standaloneCps = (props.exchangeCheckpoints || [])
      .filter((cp) => cp.direction === 'FORWARD_DERIVATION_IN' && !(cp.created_candidate_ids || []).length)
      .slice(0, 8)

    // Empty fresh project: show clean dual-anchor horizon ready for Round 1 sprouting!
    if (!props.candidates.length && !standaloneCps.length) {
      nodes.push(targetNode)
      edges.push(
        makeBezierEdge(originNode, targetNode, {
          id: '__origin__to__target__empty',
          tone: 'target',
          label: '点击「+ 开辟新主干」或导入百慕大进展开始生长 →',
          isTether: true,
          tetherSolid: false,
        }),
      )
      return { nodes, edges }
    }

    // Build candidate map & resolve trunk identity (inheriting parent trunk when forked)
    const candById = new Map(props.candidates.map((c) => [c.candidate_id, c]))
    const clusters = allGrowthTrunkClusters.value

    // ── MODE B0-L1: STRATEGIC TRUNK OVERVIEW (Calm 6-8 Macro Trunk Cards, ~85%-95% Readable Zoom!) ──
    if (isL1StrategicOverview.value) {
      const hubW = 316
      const hubH = 216
      const hubGapX = 64
      const hubGapY = 28
      const numCols = clusters.length > 4 ? 2 : 1
      const perCol = Math.ceil(clusters.length / numCols)
      const colStartX = 44 + originW + 116
      const gridTotalH = Math.max(originH, targetH, perCol * hubH + Math.max(0, perCol - 1) * hubGapY)

      originNode.y = Math.max(44, Math.round((gridTotalH - originH) / 2))
      targetNode.x = colStartX + numCols * hubW + Math.max(0, numCols - 1) * hubGapX + 116
      targetNode.y = Math.max(44, Math.round((gridTotalH - targetH) / 2))

      clusters.forEach((cl, clIdx) => {
        const colIdx = Math.floor(clIdx / perCol)
        const rowIdx = clIdx % perCol
        const itemsInThisCol = colIdx === numCols - 1 ? clusters.length - colIdx * perCol : perCol
        const thisColH = itemsInThisCol * hubH + Math.max(0, itemsInThisCol - 1) * hubGapY
        const yOff = Math.round((gridTotalH - thisColH) / 2)
        const hx = colStartX + colIdx * (hubW + hubGapX)
        const hy = 44 + yOff + rowIdx * (hubH + hubGapY)

        const allDead = cl.livingCount === 0
        const hasGo = cl.goCount > 0
        const statusBadge = allDead
          ? `× 已证伪封存 · R1–R${cl.maxRound}`
          : (hasGo ? `✓ 突破主干 · R1–R${cl.maxRound}` : `● 活跃推进 · R1–R${cl.maxRound}`)

        const hubChips = []
        if (cl.goCount) hubChips.push({ text: `放行 ${cl.goCount}`, tone: 'go' })
        if (cl.pendingCount) hubChips.push({ text: `推进 ${cl.pendingCount}`, tone: 'ex' })
        if (cl.witheredCount) hubChips.push({ text: `枯萎 ${cl.witheredCount}`, tone: 'bad' })

        const hubNode = {
          id: `hub_${cl.trunkId}`,
          kind: 'trunk_hub',
          tone: allDead ? 'falsified' : (hasGo ? 'go' : 'pending'),
          badge: statusBadge,
          meta: `共 ${cl.totalCount} 节点`,
          title: cl.label,
          subtitle: cl.headline,
          chips: hubChips,
          trunkId: cl.trunkId,
          trunkLabel: cl.label,
          trunkPaletteIdx: cl.pIdx,
          trunkColor: cl.color,
          trunkSoft: cl.soft,
          withered: allDead,
          roundIndex: cl.maxRound,
          trunkData: cl,
          x: hx,
          y: hy,
          w: hubW,
          h: hubH,
        }
        nodes.push(hubNode)

        edges.push(
          makeBezierEdge(originNode, hubNode, {
            id: `l1_org_${hubNode.id}`,
            tone: hubNode.tone,
            label: '',
            trunkId: cl.trunkId,
            trunkPaletteIdx: cl.pIdx,
            trunkColor: cl.color,
            withered: allDead,
          }),
        )
        if (!allDead) {
          edges.push(
            makeBezierEdge(hubNode, targetNode, {
              id: `l1_tgt_${hubNode.id}`,
              tone: hasGo ? 'go' : 'target',
              label: hasGo ? '✓ 达标逼近' : '',
              trunkId: cl.trunkId,
              trunkPaletteIdx: cl.pIdx,
              trunkColor: cl.color,
              withered: false,
              isTether: true,
              tetherSolid: hasGo,
            }),
          )
        }
      })

      nodes.push(targetNode)
      return { nodes, edges }
    }

    // ── MODE B0-L2 / PANORAMA: Render either the single drilled-down trunk OR all trunks ──
    const renderClusters = isL2TrunkDrilldown.value
      ? clusters.filter((cl) => cl.trunkId === drilldownTrunkId.value)
      : clusters

    const colStartX = 44 + originW + (isL2TrunkDrilldown.value ? 104 : 150)
    const colGap = nodeW + (isL2TrunkDrilldown.value ? 72 : 108)
    const rowGap = nodeH + 26
    let cursorY = 44
    let maxFrontierX = colStartX + nodeW
    const createdNodeById = new Map()
    const clusterFrontiers = []

    renderClusters.forEach((cl) => {
      const pIdx = cl.pIdx
      const tColor = cl.color
      const tSoft = cl.soft
      const itemSet = new Set(cl.items.map((x) => x.candidate_id))

      // Compute infinite topological depth column (0, 1, 2, ... N) for every node in this trunk
      const depthCache = new Map()
      const getDepth = (c, visiting = new Set()) => {
        if (depthCache.has(c.candidate_id)) return depthCache.get(c.candidate_id)
        const pId = c.provenance?.parent_candidate_id
        let d = Math.max(0, Number(c.provenance?.round_index || 1) - 1)
        if (pId && itemSet.has(pId) && !visiting.has(pId)) {
          visiting.add(c.candidate_id)
          d = Math.max(d, getDepth(candById.get(pId), visiting) + 1)
        }
        depthCache.set(c.candidate_id, d)
        return d
      }
      for (const c of cl.items) getDepth(c)

      // Bucket by depth & smoothly sub-wrap dense columns (> 4 items) into sequential rightward waves
      const depthGroups = new Map()
      for (const c of cl.items) {
        const d = depthCache.get(c.candidate_id) || 0
        if (!depthGroups.has(d)) depthGroups.set(d, [])
        depthGroups.get(d).push(c)
      }
      const sortedDepths = Array.from(depthGroups.keys()).sort((a, b) => a - b)

      // Build expanded horizontal column sequence for this trunk (zero overlap, unlimited expansion)
      const renderedCols = []
      for (const d of sortedDepths) {
        const grp = depthGroups.get(d).sort((a, b) => {
          const aw = toneForCandidate(a) === 'falsified' ? 1 : 0
          const bw = toneForCandidate(b) === 'falsified' ? 1 : 0
          if (aw !== bw) return aw - bw
          return floatScore(b) - floatScore(a)
        })
        for (let i = 0; i < grp.length; i += 4) {
          renderedCols.push({ kind: 'cand', roundNum: d + 1, items: grp.slice(i, i + 4) })
        }
      }
      if (cl.checkpoints?.length) {
        for (let i = 0; i < cl.checkpoints.length; i += 4) {
          renderedCols.push({ kind: 'cp', roundNum: 1, items: cl.checkpoints.slice(i, i + 4) })
        }
      }

      const maxRowsInCluster = Math.max(1, ...renderedCols.map((rc) => rc.items.length))
      const bandH = maxRowsInCluster * rowGap - 22
      const livingInCluster = []

      renderedCols.forEach((rc, colOffset) => {
        const colX = colStartX + colOffset * colGap
        const colH = rc.items.length * rowGap - 22
        const yOffset = Math.round((bandH - colH) / 2)
        rc.items.forEach((item, rIdx) => {
          const cy = cursorY + yOffset + rIdx * rowGap
          if (rc.kind === 'cp') {
            const cpNode = {
              ...makeCpNode(item, colX, cy, nodeW, nodeH),
              trunkId: cl.trunkId,
              trunkLabel: cl.label,
              trunkPaletteIdx: pIdx,
              trunkColor: tColor,
              trunkSoft: tSoft,
              withered: false,
              roundIndex: 1,
            }
            nodes.push(cpNode)
            createdNodeById.set(cpNode.id, cpNode)
            livingInCluster.push(cpNode)
          } else {
            const base = makeCandNode(item, colX, cy, nodeW, nodeH)
            const isWithered = base.tone === 'falsified'
            const rNum = Math.max(1, Number(item.provenance?.round_index || rc.roundNum || 1))
            const isReopened = !!item.provenance?.reopened_from_falsified
            const cNode = {
              ...base,
              badge: isWithered
                ? `× 末梢枯萎 · R${rNum}`
                : (isReopened ? `↻ 重激活新芽 · R${rNum}` : (base.tone === 'go' ? `● 主干突破 · R${rNum}` : `● ${cl.label.slice(0, 10)} · R${rNum}`)),
              trunkId: cl.trunkId,
              trunkLabel: cl.label,
              trunkPaletteIdx: pIdx,
              trunkColor: tColor,
              trunkSoft: tSoft,
              withered: isWithered,
              roundIndex: rNum,
            }
            nodes.push(cNode)
            createdNodeById.set(cNode.id, cNode)
            if (!isWithered) livingInCluster.push(cNode)
          }
          maxFrontierX = Math.max(maxFrontierX, colX + nodeW)
        })
      })

      clusterFrontiers.push({
        trunkId: cl.trunkId,
        label: cl.label,
        pIdx,
        tColor,
        livingInCluster,
      })
      cursorY += bandH + 52
    })

    const totalH = Math.max(originH, targetH, cursorY - 52)
    originNode.y = Math.max(44, Math.round((totalH - originH) / 2))
    targetNode.x = Math.max(colStartX + nodeW + 170, maxFrontierX + 160)
    targetNode.y = Math.max(44, Math.round((totalH - targetH) / 2))
    nodes.push(targetNode)

    // Connect neural fibers: ORIGIN -> Root Nodes -> Descendants -> (Living Frontiers) -> TARGET LOCK
    const childrenCountById = new Map()
    for (const node of createdNodeById.values()) {
      const pId = node.candidate?.provenance?.parent_candidate_id || node.checkpoint?.parent_candidate_id
      if (pId && createdNodeById.has(pId)) {
        childrenCountById.set(pId, (childrenCountById.get(pId) || 0) + 1)
      }
    }

    for (const node of createdNodeById.values()) {
      const pId = node.candidate?.provenance?.parent_candidate_id || node.checkpoint?.parent_candidate_id
      const hasParent = pId && createdNodeById.has(pId)
      const parent = hasParent ? createdNodeById.get(pId) : originNode
      const isReopen = !!node.candidate?.provenance?.reopened_from_falsified
      const label = isReopen
        ? '↻ 重激活新芽'
        : (node.withered
            ? (hasParent ? '末梢枯萎' : '证伪止步')
            : (hasParent
                ? (node.candidate?.provenance?.mode === 'supplement_fork' ? '+ 补条件推进' : '演进')
                : (node.kind === 'checkpoint' ? '⇄ 外部推导' : node.trunkLabel?.slice(0, 10) || '主干')))

      edges.push(
        makeBezierEdge(parent, node, {
          id: `${parent.id}__${node.id}`,
          tone: node.tone,
          label,
          trunkId: node.trunkId,
          trunkPaletteIdx: node.trunkPaletteIdx,
          trunkColor: node.trunkColor,
          withered: node.withered,
          isReopen,
        }),
      )
    }

    // Cast luminous target tethers ONLY from living frontier tips of each trunk toward TARGET LOCK
    for (const cf of clusterFrontiers) {
      if (!cf.livingInCluster.length) continue
      // Frontier tips = living nodes with no living children (or rightmost living tips, capped at 3 per trunk)
      const tips = cf.livingInCluster
        .filter((n) => !childrenCountById.get(n.id))
        .sort((a, b) => (b.x - a.x) || (b.tone === 'go' ? 1 : -1))
      const chosen = (tips.length ? tips : [...cf.livingInCluster].sort((a, b) => b.x - a.x)).slice(0, 3)
      for (const tip of chosen) {
        edges.push(
          makeBezierEdge(tip, targetNode, {
            id: `tether_${tip.id}__target`,
            tone: tip.tone === 'go' ? 'go' : 'target',
            label: tip.tone === 'go' ? '✓ 达标逼近' : '',
            trunkId: cf.trunkId,
            trunkPaletteIdx: cf.pIdx,
            trunkColor: cf.tColor,
            withered: false,
            isTether: true,
            tetherSolid: tip.tone === 'go',
          }),
        )
      }
    }
    return { nodes, edges }
  }

  // ── MODE B: SINGLE-STAGE FINE CANDIDATE CANVAS (Supports RTL / TTB / LTR + Auto-Wrap for 25+ Candidates) ──
  const nodeW = 278
  const nodeH = 188
  const targetW = 324
  const targetStandards = [
    ...(props.quest.hard_constraints || []).slice(0, 3).map((s) => `硬红线：${s}`),
    ...(props.quest.acceptance_criteria || []).slice(0, 1).map((s) => `验收标准：${s}`),
  ].slice(0, 3)
  const targetH = targetStandards.length ? 252 : 196

  const targetChips = [
    { text: props.quest.verifier_id || 'verifier' },
    { text: `${(props.quest.hard_constraints || []).length} 条硬约束` },
  ]
  if (activeBaselines.value.length) {
    targetChips.push({ text: `${activeBaselines.value.length} 条在役基线` })
  }
  const targetNode = {
    id: '__target__',
    kind: 'target',
    tone: 'target',
    badge: `TARGET LOCK · 逆向标准`,
    meta: `S${props.quest.stage_index || 1} · v${props.quest.revision || 1}`,
    title: props.quest.title,
    subtitle: props.quest.objective,
    standards: targetStandards,
    chips: targetChips,
    x: 40,
    y: 40,
    w: targetW,
    h: targetH,
  }
  nodes.push(targetNode)

  // Group candidates into clean semantic layers, wrapping > 5 items cleanly into sub-columns
  const buckets = { go: [], mid: [], bad: [] }
  const sorted = [...props.candidates].sort((a, b) => floatScore(b) - floatScore(a))
  for (const c of sorted) {
    const tone = toneForCandidate(c)
    const pipe = pipeMap.value.get(c.candidate_id)
    if (tone === 'go' || pipe?.stage3_blind || c.selected_for_delivery) buckets.go.push(c)
    else if (tone === 'falsified') buckets.bad.push(c)
    else buckets.mid.push(c)
  }

  // Layer order moving outward from TARGET LOCK:
  // Closest to Target Lock: GO winners -> Mid / Pending / Exchange -> Falsified / Controls
  const rawLayers = []
  if (buckets.go.length) rawLayers.push(buckets.go)
  if (buckets.mid.length) rawLayers.push(buckets.mid)
  if (buckets.bad.length) rawLayers.push(buckets.bad)

  const standaloneCps = (props.exchangeCheckpoints || [])
    .filter((cp) => cp.direction === 'FORWARD_DERIVATION_IN' && !(cp.created_candidate_ids || []).length)
    .slice(0, 6)

  // Chunk large layers (e.g. 25 candidates in Stage 1) into tidy 6-item columns so nothing stacks infinitely tall
  const layers = []
  for (const grp of rawLayers) {
    for (let i = 0; i < grp.length; i += 6) {
      layers.push({ kind: 'cand', items: grp.slice(i, i + 6) })
    }
  }
  if (standaloneCps.length) {
    layers.push({ kind: 'cp', items: standaloneCps })
  }

  if (dir === 'ttb') {
    // Top-Down Inverse Constraint Funnel: Target Lock at TOP -> layers cascade DOWNWARD
    let maxRowW = targetW
    let cursorY = 40 + targetH + 74
    layers.forEach((layer) => {
      const colsPerRow = Math.min(4, layer.items.length)
      const rowW = colsPerRow * (nodeW + 24) - 24
      maxRowW = Math.max(maxRowW, rowW)
      layer.items.forEach((item, idx) => {
        const cCol = idx % colsPerRow
        const cRow = Math.floor(idx / colsPerRow)
        const x = 44 + cCol * (nodeW + 24)
        const y = cursorY + cRow * (nodeH + 22)
        nodes.push(layer.kind === 'cp' ? makeCpNode(item, x, y, nodeW, nodeH) : makeCandNode(item, x, y, nodeW, nodeH))
      })
      const rowsUsed = Math.ceil(layer.items.length / colsPerRow)
      cursorY += rowsUsed * (nodeH + 22) + 46
    })
    targetNode.x = Math.max(44, Math.round((maxRowW - targetW) / 2 + 44))
    targetNode.y = 36
  } else {
    // Horizontal: RTL (TARGET LOCK on FAR RIGHT, extending leftward!) or LTR (TARGET LOCK on FAR LEFT)
    const isRtl = dir === 'rtl'
    const colGap = 368
    const rowGap = 196
    const totalCols = layers.length
    targetNode.x = isRtl ? (44 + totalCols * colGap) : 44

    layers.forEach((layer, lIdx) => {
      const colX = isRtl
        ? (targetNode.x - (lIdx + 1) * colGap)
        : (44 + targetW + 96 + lIdx * colGap)
      layer.items.forEach((item, rIdx) => {
        const y = 36 + rIdx * rowGap
        nodes.push(layer.kind === 'cp' ? makeCpNode(item, colX, y, nodeW, nodeH) : makeCandNode(item, colX, y, nodeW, nodeH))
      })
    })
    if (nodes.length > 1) {
      const others = nodes.slice(1)
      const minY = Math.min(...others.map((n) => n.y))
      const maxY = Math.max(...others.map((n) => n.y + n.h))
      targetNode.y = Math.max(36, Math.round((minY + maxY) / 2 - targetH / 2))
    }
  }

  // Connect Edges cleanly with directional arrowheads
  const nodeById = new Map(nodes.map((n) => [n.id, n]))
  for (const node of nodes.slice(1)) {
    let parent = targetNode
    let label = '逆向试车'
    if (node.kind === 'candidate') {
      const parentCandId = node.candidate?.provenance?.parent_candidate_id
      if (parentCandId && nodeById.has(parentCandId)) {
        parent = nodeById.get(parentCandId)
        if (node.candidate?.provenance?.reopened_from_falsified) {
          label = '↻ 重激活'
        } else if (node.candidate?.provenance?.mode === 'supplement_fork') {
          label = '+ 补充演进'
        } else {
          label = node.candidate?.provenance?.mode === 'research_exchange_import' ? '⇄ 互证演进' : '迭代精炼'
        }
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
    edges.push(makeBezierEdge(parent, node, { id: `${parent.id}__${node.id}`, tone: node.tone, label }))
  }
  return { nodes, edges }
})

function floatScore(c) {
  return Number(c?.score || 0)
}

function makeCandNode(cand, x, y, w, h) {
  const tone = toneForCandidate(cand)
  const isReopened = !!cand.provenance?.reopened_from_falsified
  const chips = chipsForCandidate(cand)
  if (isReopened && !chips.some((ch) => ch.text.includes('重激活'))) {
    chips.unshift({ text: '↻ 重激活', tone: 'ex' })
  }
  return {
    id: cand.candidate_id,
    kind: 'candidate',
    candidate: cand,
    tone,
    badge: badgeForCandidate(cand),
    meta: isReopened ? '↻ 证伪重开' : (cand.provenance?.mode === 'research_exchange_import' ? '外部导回' : `Score ${fmtNum(cand.score, 1)}`),
    title: cand.name,
    subtitle: cand.hypothesis || cand.evaluation?.summary || '',
    chips: chips.slice(0, 4),
    x,
    y,
    w,
    h,
  }
}

function makeCpNode(cp, x, y, w, h) {
  return {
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
    x,
    y,
    w,
    h,
  }
}

const allGrowthTrunkClusters = computed(() => {
  const candById = new Map(props.candidates.map((c) => [c.candidate_id, c]))
  const resolveTrunkMeta = (cand, seen = new Set()) => {
    if (cand.provenance?.trunk_label) {
      const lbl = String(cand.provenance.trunk_label).trim().slice(0, 22)
      const tid = String(cand.provenance.trunk_id || `tr_${lbl}`)
      return { trunkId: tid, label: lbl }
    }
    const pId = cand.provenance?.parent_candidate_id
    if (pId && candById.has(pId) && !seen.has(pId)) {
      seen.add(pId)
      return resolveTrunkMeta(candById.get(pId), seen)
    }
    const rawLens = String(cand.cross_domain_lens || '').split(/[\/|｜·]/)[0].trim()
    const lbl = (rawLens || (cand.provenance?.mode === 'research_exchange_import' ? '百慕大外部推导' : '核心探索主干')).slice(0, 18)
    return { trunkId: `tr_${lbl}`, label: lbl }
  }

  const standaloneCps = (props.exchangeCheckpoints || [])
    .filter((cp) => cp.direction === 'FORWARD_DERIVATION_IN' && !(cp.created_candidate_ids || []).length)
    .slice(0, 8)

  const clusterMap = new Map()
  for (const c of props.candidates) {
    const meta = resolveTrunkMeta(c)
    if (!clusterMap.has(meta.trunkId)) {
      clusterMap.set(meta.trunkId, { trunkId: meta.trunkId, label: meta.label, items: [], checkpoints: [] })
    }
    clusterMap.get(meta.trunkId).items.push(c)
  }
  if (standaloneCps.length) {
    clusterMap.set('__trunk_exchange__', {
      trunkId: '__trunk_exchange__',
      label: '外部互证线索',
      items: [],
      checkpoints: standaloneCps,
    })
  }

  const list = Array.from(clusterMap.values())
  list.sort((a, b) => {
    const aGo = a.items.filter((x) => toneForCandidate(x) === 'go').length
    const bGo = b.items.filter((x) => toneForCandidate(x) === 'go').length
    if (aGo !== bGo) return bGo - aGo
    const aLive = a.items.filter((x) => toneForCandidate(x) !== 'falsified').length + (a.checkpoints?.length || 0)
    const bLive = b.items.filter((x) => toneForCandidate(x) !== 'falsified').length + (b.checkpoints?.length || 0)
    if ((aLive > 0) !== (bLive > 0)) return bLive - aLive
    const aMaxR = Math.max(1, ...a.items.map((x) => Number(x.provenance?.round_index || 1)))
    const bMaxR = Math.max(1, ...b.items.map((x) => Number(x.provenance?.round_index || 1)))
    if (aMaxR !== bMaxR) return bMaxR - aMaxR
    return b.items.length - a.items.length
  })

  return list.map((cl, idx) => {
    const pIdx = idx % TRUNK_PALETTE.length
    const color = trunkStrokeColor(pIdx)
    const soft = trunkSoftColor(pIdx)
    const goCount = cl.items.filter((x) => toneForCandidate(x) === 'go').length
    const witheredCount = cl.items.filter((x) => toneForCandidate(x) === 'falsified').length
    const pendingCount = cl.items.length - goCount - witheredCount + (cl.checkpoints?.length || 0)
    const livingCount = goCount + pendingCount
    const totalCount = cl.items.length + (cl.checkpoints?.length || 0)
    const maxRound = Math.max(1, ...cl.items.map((x) => Number(x.provenance?.round_index || 1)))

    const sortedItems = [...cl.items].sort((a, b) => {
      const ar = Number(a.provenance?.round_index || 1)
      const br = Number(b.provenance?.round_index || 1)
      if (ar !== br) return br - ar
      return floatScore(b) - floatScore(a)
    })
    const topItem = sortedItems.find((x) => toneForCandidate(x) !== 'falsified') || sortedItems[0]
    const headline = topItem
      ? `${topItem.name}${topItem.hypothesis ? ` · ${String(topItem.hypothesis).slice(0, 56)}` : ''}`
      : (cl.checkpoints?.[0]?.title || '点击下钻查看本主干演进脉络')

    const previewItems = sortedItems.slice(0, 6).map((x) => ({
      id: x.candidate_id,
      name: x.name,
      verdict: x.verdict || 'PENDING',
      tone: toneForCandidate(x),
    }))

    return {
      ...cl,
      pIdx,
      color,
      soft,
      goCount,
      pendingCount,
      witheredCount,
      livingCount,
      totalCount,
      maxRound,
      headline,
      previewItems,
    }
  })
})

const activeDrilldownCluster = computed(
  () => allGrowthTrunkClusters.value.find((cl) => cl.trunkId === drilldownTrunkId.value) || null,
)

const trunkSummaries = computed(() => {
  const map = new Map()
  for (const n of graphModel.value.nodes) {
    if (!n.trunkId || ['origin', 'target', 'project_root'].includes(n.kind)) continue
    if (!map.has(n.trunkId)) {
      map.set(n.trunkId, {
        trunkId: n.trunkId,
        label: n.trunkLabel || n.title?.slice(0, 14) || '主干',
        color: n.trunkColor || '#38bdf8',
        livingCount: 0,
        witheredCount: 0,
      })
    }
    const entry = map.get(n.trunkId)
    if (n.withered) entry.witheredCount += 1
    else entry.livingCount += 1
  }
  return Array.from(map.values())
})

const growthTelemetry = computed(() => {
  let maxDepth = 1
  let witheredNodes = 0
  for (const n of graphModel.value.nodes) {
    if (['origin', 'target', 'project_root'].includes(n.kind)) continue
    if (n.roundIndex && n.roundIndex > maxDepth) maxDepth = n.roundIndex
    if (n.withered) witheredNodes += 1
  }
  const livingTrunks = trunkSummaries.value.filter((t) => t.livingCount > 0).length
  return { maxDepth, livingTrunks, witheredNodes }
})

const filterTabs = computed(() => {
  const all = graphModel.value.nodes.filter((n) => !['origin', 'target', 'project_root', 'stage_milestone', 'trunk_hub'].includes(n.kind))
  return [
    { key: 'all', label: '全部节点', count: all.length },
    { key: 'go', label: '● 鲜活突破', count: all.filter((n) => n.tone === 'go').length },
    { key: 'falsified', label: '× 枯萎末梢', count: all.filter((n) => n.tone === 'falsified').length },
    { key: 'exchange', label: '⇄ 外部互证', count: all.filter((n) => n.tone === 'exchange').length },
  ]
})

const visibleNodes = computed(() => {
  return graphModel.value.nodes.filter((n) => {
    if (['origin', 'target', 'project_root', 'trunk_hub'].includes(n.kind)) return true
    if (witheredDisplay.value === 'hide' && n.withered) return false
    if (statusFilter.value === 'all') return true
    if (n.kind === 'stage_milestone') return true
    return n.tone === statusFilter.value
  })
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
  scale.value = Math.max(0.15, Math.min(2.0, Number((scale.value + delta).toFixed(2))))
}

function fitToView() {
  const el = viewportRef.value
  if (!el) {
    scale.value = 0.8
    panX.value = 24
    panY.value = 24
    return
  }
  const vw = Math.max(320, el.clientWidth - 40)
  const vh = Math.max(260, el.clientHeight - 40)
  const s = Math.min(1.0, Math.max(0.18, Math.min(vw / worldBounds.value.width, vh / worldBounds.value.height)))
  scale.value = Number(s.toFixed(2))
  const renderedW = worldBounds.value.width * scale.value
  const renderedH = worldBounds.value.height * scale.value
  panX.value = Math.round((el.clientWidth - renderedW) / 2)
  panY.value = Math.max(16, Math.round((el.clientHeight - renderedH) / 2))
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
  ([newQid, initId], prev) => {
    const isInitialOrQuestSwitch = !prev || newQid !== prev[0]
    if (isInitialOrQuestSwitch) {
      drilldownTrunkId.value = ''
    }
    if (canvasScope.value === 'project' && (props.projectOverview?.stages?.length || 0) > 1) {
      selectedNodeId.value = `stage_${props.quest?.quest_id || ''}`
    } else if (isInitialOrQuestSwitch && isSingleStageGrowth.value && growthViewMode.value === 'layered') {
      // Fresh load / project switch ALWAYS lands cleanly on calm L1 Strategic Trunk Overview
      selectedNodeId.value = '__target__'
      inspectorOpen.value = false
    } else if (!isInitialOrQuestSwitch && initId && initId !== prev[1] && props.candidates.some((c) => c.candidate_id === initId)) {
      // Explicit jump from Exchange Panel ("在画布中查看") drills directly to that candidate's trunk
      const ownerCluster = allGrowthTrunkClusters.value.find((cl) =>
        cl.items.some((x) => x.candidate_id === initId),
      )
      if (isSingleStageGrowth.value && growthViewMode.value === 'layered' && ownerCluster) {
        drilldownTrunkId.value = ownerCluster.trunkId
      }
      selectedNodeId.value = initId
      inspectorOpen.value = true
    } else if (isL1StrategicOverview.value) {
      selectedNodeId.value = '__target__'
      inspectorOpen.value = false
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
  globalThis.window?.addEventListener('keydown', onCanvasKeyDown)
  nextTick(() => fitToView())
})

onBeforeUnmount(() => {
  globalThis.window?.removeEventListener('keydown', onCanvasKeyDown)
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

.ic-dir-switch {
  display: inline-flex;
  padding: 2px;
  border-radius: 999px;
  background: var(--ic-surface-alt);
  border: 1px solid var(--ic-border);
}

.ic-dir-btn {
  padding: 4px 9px;
  border-radius: 999px;
  border: none;
  background: transparent;
  color: var(--ic-muted);
  font-size: 11.5px;
  font-weight: 700;
  transition: all 0.14s ease;
}

.ic-dir-btn:hover {
  color: var(--ic-ink);
}

.ic-dir-btn.is-active {
  background: var(--ic-ex-soft);
  color: var(--ic-ex);
}

.ic-arr-fill.is-default { fill: var(--ic-border-strong); }
.ic-arr-fill.is-go { fill: var(--ic-go); }
.ic-arr-fill.is-falsified { fill: var(--ic-bad); }
.ic-arr-fill.is-exchange { fill: var(--ic-ex); }
.ic-arr-fill.is-target { fill: var(--ic-accent); }

.ic-node.is-expanded-hub {
  box-shadow: 0 0 0 2px var(--ic-ex-soft), 0 10px 24px rgba(124, 58, 237, 0.18);
}

.ic-hub-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--ic-border);
}

.ic-hub-btn {
  flex: 1;
  padding: 4px 8px;
  border-radius: 7px;
  border: 1px solid var(--ic-border-strong);
  background: var(--ic-surface-alt);
  color: var(--ic-ink);
  font-size: 11.5px;
  font-weight: 700;
  transition: all 0.14s ease;
}

.ic-hub-btn:hover {
  border-color: var(--ic-ex);
  color: var(--ic-ex);
}

.ic-hub-btn.is-expanded {
  background: var(--ic-ex-soft);
  border-color: var(--ic-ex);
  color: var(--ic-ex);
}

.ic-hub-btn.is-drill {
  flex: 0 0 auto;
  background: var(--ic-accent-soft);
  border-color: transparent;
  color: var(--ic-accent);
}

.ic-hub-btn.is-plus {
  background: var(--ic-accent-soft);
  border-color: transparent;
  color: var(--ic-accent);
}

.ic-hub-btn.is-reopen {
  background: var(--ic-warn-soft);
  border-color: var(--ic-warn);
  color: var(--ic-warn);
}

.ic-target-standards {
  margin: 7px 0 0;
  padding: 7px 9px 7px 21px;
  border-radius: 9px;
  background: var(--ic-surface-alt);
  border: 1px solid var(--ic-border);
  font-size: 11.5px;
  line-height: 1.45;
  color: var(--ic-ink);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.ic-target-standards li {
  display: -webkit-box;
  -webkit-line-clamp: 1;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.ic-ins-btn--plus {
  grid-column: 1 / -1;
  background: var(--ic-accent-soft);
  border-color: var(--ic-accent);
  color: var(--ic-accent);
}

.ic-ins-btn--reopen {
  grid-column: 1 / -1;
  background: var(--ic-warn-soft);
  border-color: var(--ic-warn);
  color: var(--ic-warn);
}

/* Fork / Reopen Modal */
.ic-modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 95;
  background: rgba(7, 11, 18, 0.56);
  backdrop-filter: blur(4px);
  display: grid;
  place-items: center;
  padding: 16px;
}

.ic-modal {
  width: min(560px, 95vw);
  max-height: 88vh;
  overflow-y: auto;
  background: var(--ic-surface);
  border: 1px solid var(--ic-border-strong);
  border-radius: 16px;
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 13px;
  box-shadow: 0 20px 50px rgba(0, 0, 0, 0.42);
}

.ic-modal-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.ic-modal-head h3 {
  margin: 6px 0 0;
  font-size: 16.5px;
}

.ic-reopen-callout {
  padding: 9px 12px;
  border-radius: 10px;
  background: var(--ic-warn-soft);
  border: 1px solid var(--ic-warn);
  font-size: 12.5px;
  line-height: 1.5;
}

.ic-modal-err {
  margin: 0;
  padding: 8px 11px;
  border-radius: 9px;
  background: var(--ic-bad-soft);
  border: 1px solid var(--ic-bad);
  color: var(--ic-bad);
  font-size: 12.5px;
  font-weight: 600;
}

.ic-modal-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ic-mfield {
  display: flex;
  flex-direction: column;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 650;
  color: var(--ic-muted);
}

.ic-mfield.is-required span {
  color: var(--ic-warn);
}

.ic-mfield input,
.ic-mfield textarea {
  border-radius: 9px !important;
  border: 1px solid var(--ic-border-strong) !important;
  background: var(--ic-surface-alt) !important;
  color: var(--ic-ink) !important;
  padding: 8px 10px !important;
  font-size: 13px !important;
}

.ic-mcode {
  font-family: var(--mono) !important;
  font-size: 12px !important;
}

.ic-mcheck {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  cursor: pointer;
}

.ic-modal-foot {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--ic-border);
}

.ic-modal-submit {
  padding: 8px 16px;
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

/* ── Dual-Anchor Living Neural-Trunk Growth Styling ── */
.ic-action-btn--sprout {
  background: rgba(99, 102, 241, 0.14);
  border-color: rgba(129, 140, 248, 0.55);
  color: #4f46e5;
}
.icanvas-root.is-dark .ic-action-btn--sprout {
  color: #a5b4fc;
}

.ic-pill--wither {
  border-style: dashed;
}

.ic-trunk-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 7px 14px;
  background: var(--ic-surface);
  border-bottom: 1px solid var(--ic-border);
  font-size: 12px;
}

.ic-trunk-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.ic-trunk-heading {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--ic-subtle);
  text-transform: uppercase;
  margin-right: 2px;
}

.ic-trunk-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid var(--ic-border-strong);
  background: var(--ic-surface-alt);
  color: var(--ic-ink);
  font-size: 11.5px;
  font-weight: 650;
  transition: all 0.15s ease;
}

.ic-trunk-pill:hover {
  border-color: var(--tr-color, var(--ic-accent));
}

.ic-trunk-pill.is-focused {
  border-color: var(--tr-color, var(--ic-accent));
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--tr-color, #38bdf8) 26%, transparent);
}

.ic-trunk-pill.is-all-withered {
  opacity: 0.58;
  border-style: dashed;
}

.ic-trunk-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.ic-trunk-stat {
  font-family: var(--mono);
  font-size: 11px;
  color: var(--ic-subtle);
}

.ic-trunk-clear {
  border: none;
  background: transparent;
  color: var(--ic-accent);
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 6px;
}

.ic-growth-telemetry {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-family: var(--mono);
  font-size: 11.5px;
  color: var(--ic-muted);
}

.ic-growth-telemetry .is-alive b {
  color: var(--ic-go);
}

.ic-growth-telemetry .is-wither b {
  color: var(--ic-subtle);
}

.ic-gt-sep {
  opacity: 0.45;
}

/* Living vs Withered Neural Edges */
.ic-arr-fill.is-withered {
  fill: #94a3b8;
}

.ic-edge-path.is-trunk-live {
  stroke-width: 3;
  transition: opacity 0.18s ease;
}

.icanvas-root.is-dark .ic-edge-path.is-trunk-live {
  filter: drop-shadow(0 0 5px rgba(56, 189, 248, 0.25));
}

.ic-edge-path.is-reopen {
  stroke-width: 3.2;
}

.ic-edge-path.is-withered {
  stroke: #94a3b8 !important;
  stroke-width: 1.5;
  stroke-dasharray: 4 4;
  opacity: 0.52;
}

.icanvas-root.is-dark .ic-edge-path.is-withered {
  stroke: #64748b !important;
  opacity: 0.48;
}

.ic-edge-path.is-withered-fade {
  opacity: 0.16 !important;
}

.ic-edge-path.is-tether {
  stroke-width: 2;
  stroke-dasharray: 7 5;
  opacity: 0.72;
}

.ic-edge-path.is-tether-solid {
  stroke-width: 3;
  stroke-dasharray: none;
  opacity: 0.92;
}

.ic-edge-path.is-dimmed,
.is-edge-dim {
  opacity: 0.14 !important;
}

.ic-edge-pill-bg.is-withered {
  stroke: #94a3b8;
  opacity: 0.65;
}

.ic-edge-pill-bg.is-reopen {
  stroke-width: 1.6;
}

/* Origin Anchor & Colored Living Trunk Cards & Withered Gray Nerve Endings */
.ic-node.is-origin {
  border-color: #6366f1;
  border-left: 4px solid #6366f1;
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.16), 0 10px 26px rgba(99, 102, 241, 0.15);
}

.icanvas-root.is-dark .ic-node.is-origin {
  border-color: #818cf8;
  border-left-color: #818cf8;
  box-shadow: 0 0 0 2px rgba(129, 140, 248, 0.22), 0 12px 28px rgba(79, 70, 229, 0.28);
}

.ic-node-badge.is-origin,
.ic-ins-banner.is-origin {
  background: rgba(99, 102, 241, 0.14);
  color: #4f46e5;
}

.icanvas-root.is-dark .ic-node-badge.is-origin,
.icanvas-root.is-dark .ic-ins-banner.is-origin {
  background: rgba(129, 140, 248, 0.18);
  color: #c7d2fe;
}

.ic-node.is-trunk-colored {
  border-color: color-mix(in srgb, var(--trunk-color, #38bdf8) 58%, var(--ic-border));
  border-left: 4px solid var(--trunk-color, #38bdf8);
  box-shadow: 0 8px 22px color-mix(in srgb, var(--trunk-color, #38bdf8) 14%, transparent);
}

.icanvas-root.is-dark .ic-node.is-trunk-colored {
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.42), 0 0 0 1px color-mix(in srgb, var(--trunk-color, #38bdf8) 26%, transparent);
}

.ic-node.is-withered {
  border-color: #94a3b8 !important;
  border-style: dashed;
  background: var(--ic-surface-alt);
  filter: grayscale(0.88);
  opacity: 0.56;
  box-shadow: none !important;
  transition: opacity 0.18s ease, filter 0.18s ease, transform 0.15s ease;
}

.icanvas-root.is-dark .ic-node.is-withered {
  border-color: #475569 !important;
  opacity: 0.52;
}

.ic-node.is-withered-fade {
  opacity: 0.22 !important;
}

.ic-node.is-withered:hover,
.ic-node.is-withered.is-selected {
  filter: grayscale(0.15);
  opacity: 0.96 !important;
  border-style: solid;
}

.ic-node-badge.is-withered {
  background: rgba(148, 163, 184, 0.18) !important;
  color: #64748b !important;
}

.icanvas-root.is-dark .ic-node-badge.is-withered {
  background: rgba(100, 116, 139, 0.24) !important;
  color: #94a3b8 !important;
}

.ic-node.is-dimmed {
  opacity: 0.2 !important;
}

.ic-mm-node.is-withered {
  fill: #64748b !important;
  opacity: 0.45;
}

.ic-hub-btn.is-sprout {
  background: rgba(99, 102, 241, 0.14);
  border-color: rgba(99, 102, 241, 0.45);
  color: #4f46e5;
}

.icanvas-root.is-dark .ic-hub-btn.is-sprout {
  color: #a5b4fc;
}

.ic-mgrid-2 {
  display: grid;
  grid-template-columns: 1.35fr 0.65fr;
  gap: 10px;
}

.ic-mfield select {
  border-radius: 9px !important;
  border: 1px solid var(--ic-border-strong) !important;
  background: var(--ic-surface-alt) !important;
  color: var(--ic-ink) !important;
  padding: 8px 10px !important;
  font-size: 13px !important;
}

.ic-quick-trunks {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 11.5px;
  color: var(--ic-muted);
}

.ic-qtr-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid var(--ic-border-strong);
  background: var(--ic-surface-alt);
  color: var(--ic-ink);
  font-size: 11.5px;
}

.ic-qtr-btn i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  display: inline-block;
}

/* Layered L1 Strategic Overview & L2 Drill-Down Breadcrumb */
.ic-layout-select {
  height: 30px;
  padding: 0 10px;
  border-radius: 9px;
  border: 1px solid var(--ic-border-strong);
  background: var(--ic-surface-alt);
  color: var(--ic-ink);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.ic-l1-summary-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 11px;
  border-radius: 999px;
  background: var(--ic-surface-alt);
  border: 1px solid var(--ic-border);
  font-size: 12px;
  color: var(--ic-muted);
}

.ic-l1-summary-chip b {
  color: var(--ic-ink);
}

.ic-breadcrumb-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 8px 16px;
  background: color-mix(in srgb, var(--ic-accent-soft) 50%, var(--ic-surface));
  border-bottom: 1px solid var(--ic-border);
}

.ic-bc-left,
.ic-bc-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.ic-bc-back {
  padding: 5px 12px;
  border-radius: 9px;
  border: 1px solid var(--ic-accent);
  background: var(--ic-accent);
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.ic-bc-back:hover {
  filter: brightness(1.06);
}

.ic-bc-root {
  background: transparent;
  border: none;
  color: var(--ic-muted);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  padding: 3px 5px;
  border-radius: 6px;
}

.ic-bc-root:hover {
  color: var(--ic-ink);
  background: var(--ic-surface-alt);
}

.ic-bc-sep {
  color: var(--ic-subtle);
  font-size: 13px;
}

.ic-bc-current {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 999px;
  background: var(--ic-surface);
  border: 1px solid color-mix(in srgb, var(--tr-color, var(--ic-accent)) 55%, var(--ic-border));
  font-size: 12.5px;
  color: var(--ic-ink);
}

.ic-bc-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--tr-color, var(--ic-accent));
  display: inline-block;
}

.ic-bc-cnt {
  font-size: 11px;
  color: var(--ic-muted);
  font-weight: 600;
}

.ic-bc-jump {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: var(--ic-muted);
}

.ic-bc-jump select {
  height: 28px;
  max-width: 240px;
  padding: 0 8px;
  border-radius: 8px;
  border: 1px solid var(--ic-border-strong);
  background: var(--ic-surface);
  color: var(--ic-ink);
  font-size: 12px;
}

.ic-bc-add {
  padding: 4px 10px;
  border-radius: 8px;
  border: 1px solid var(--ic-border-strong);
  background: var(--ic-surface);
  color: var(--ic-ink);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.ic-bc-add:hover {
  border-color: var(--ic-accent);
  color: var(--ic-accent);
}

.ic-bc-esc {
  font-size: 11px;
  color: var(--ic-subtle);
}

/* L1 Strategic Trunk Hub Card */
.ic-node.is-trunk-hub {
  cursor: pointer;
  transition: transform 0.16s ease, box-shadow 0.16s ease, border-color 0.16s ease;
  padding: 12px 14px;
}

.ic-node.is-trunk-hub:hover {
  transform: translateY(-2px);
  box-shadow: 0 12px 26px rgba(15, 23, 42, 0.12);
}

.icanvas-root.is-dark .ic-node.is-trunk-hub:hover {
  box-shadow: 0 14px 30px rgba(0, 0, 0, 0.45);
}

.ic-thub-prog {
  display: flex;
  width: 100%;
  height: 6px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--ic-border);
  margin-top: 6px;
}

.ic-thub-seg.is-go {
  background: var(--ic-go);
}

.ic-thub-seg.is-pending {
  background: var(--ic-accent);
}

.ic-thub-seg.is-dead {
  background: #94a3b8;
}

.ic-thub-actions {
  margin-top: 8px;
  justify-content: space-between;
}

.ic-hub-btn.is-drill-main {
  flex: 1;
  white-space: nowrap;
  background: color-mix(in srgb, var(--ic-accent) 14%, var(--ic-surface));
  border-color: color-mix(in srgb, var(--ic-accent) 48%, var(--ic-border));
  color: var(--ic-accent);
  font-weight: 700;
}

.ic-hub-btn.is-drill-main:hover {
  background: var(--ic-accent);
  color: #ffffff;
}

.ic-thub-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ic-thub-li {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  padding: 6px 8px;
  border-radius: 8px;
  border: 1px solid var(--ic-border);
  background: var(--ic-surface-alt);
  color: var(--ic-ink);
  text-align: left;
  font-size: 12px;
  cursor: pointer;
}

.ic-thub-li:hover {
  border-color: var(--ic-accent);
}

.ic-thub-li-tag {
  flex-shrink: 0;
  padding: 1px 6px;
  border-radius: 6px;
  font-size: 10px;
  font-weight: 700;
}

.ic-thub-li-tag.is-go {
  background: var(--ic-go-soft);
  color: var(--ic-go);
}

.ic-thub-li-tag.is-falsified {
  background: var(--ic-bad-soft);
  color: var(--ic-bad);
}

.ic-thub-li-tag.is-pending,
.ic-thub-li-tag.is-exchange {
  background: var(--ic-accent-soft);
  color: var(--ic-accent);
}

.ic-thub-li-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
