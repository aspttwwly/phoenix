<template>
  <div class="workspace-page task-board-page">
    <!-- Single-row compact command bar: project, mode, goal drawer, utilities -->
    <header class="tb-topbar">
      <div class="tb-topbar-left">
        <label class="tb-project-picker" :aria-label="$t('当前项目')">
          <span class="tb-picker-label">{{ $t('项目') }}</span>
          <select
            :value="projectId"
            class="tb-project-select"
            :disabled="busy || loading || selecting"
            @change="changeProject($event.target.value)"
          >
            <option v-if="!board.projects?.length" value="">{{ $t('尚未创建项目') }}</option>
            <option v-for="project in board.projects || []" :key="project.project_id" :value="project.project_id">
              {{ project.name }}
            </option>
          </select>
        </label>

        <div v-if="currentProject" class="tb-mode-switch" role="tablist" :aria-label="$t('工作视图切换')">
          <button
            type="button"
            role="tab"
            class="tb-mode-tab"
            :class="{ 'is-active': workspaceMode === 'quant' }"
            :aria-selected="workspaceMode === 'quant'"
            @click="selectWorkspaceMode('quant')"
          >
            {{ quantBound ? '量化任务' : '接入量化' }}
          </button>
          <button
            type="button"
            role="tab"
            class="tb-mode-tab"
            :class="{ 'is-active': workspaceMode === 'legacy' }"
            :aria-selected="workspaceMode === 'legacy'"
            @click="selectWorkspaceMode('legacy')"
          >
            {{ $t('传统看板') }}<span v-if="board.tasks?.length" class="tb-tab-count">{{ board.tasks.length }}</span>
          </button>
        </div>
      </div>

      <div class="tb-topbar-right">
        <button
          v-if="currentProject"
          type="button"
          class="tb-pill"
          :class="approvedGoal ? 'tb-pill--ok' : 'tb-pill--warn'"
          :aria-expanded="goalDrawerOpen"
          @click="toggleDrawer('goal')"
        >
          <span class="tb-dot" aria-hidden="true"></span>
          <span>{{ approvedGoal ? `目标 v${approvedGoal.revision}` : '待批准目标' }}</span>
          <span class="tb-caret" aria-hidden="true">{{ goalDrawerOpen ? '▴' : '▾' }}</span>
        </button>

        <button
          type="button"
          class="tb-pill"
          :aria-expanded="projectDrawerOpen"
          @click="toggleDrawer('project')"
        >
          + {{ $t('新项目') }}
        </button>

        <RouterLink
          :to="selectedTask ? `/operations?task_id=${encodeURIComponent(selectedTask.task_id)}` : '/operations'"
          class="tb-pill"
        >
          {{ $t('运行与恢复 ↗') }}
        </RouterLink>

        <button
          type="button"
          class="tb-icon-btn"
          :disabled="busy || loading"
          :aria-busy="loading"
          :title="$t('刷新记录')"
          :aria-label="$t('刷新记录')"
          @click="refresh"
        >
          <span class="refresh-symbol" :class="{ 'is-loading': loading }" aria-hidden="true">↻</span>
        </button>
      </div>
    </header>

    <!-- Status banners: only shown when relevant -->
    <p v-if="error" class="tb-banner tb-banner--error" role="alert">{{ uiText(error) }}</p>
    <p v-if="notice" class="tb-banner tb-banner--ok" role="status" aria-live="polite">{{ uiText(notice) }}</p>
    <p v-if="readFailed" class="tb-banner tb-banner--warn">
      {{ $t('服务读取失败，以下可能是上次读取的记录。写入已暂停，请刷新核对。') }}
    </p>
    <p v-if="sessionInfo.recovery?.writable === false" class="tb-banner tb-banner--warn" role="status">
      {{ $t('当前为只读恢复副本，请进入“运行与恢复”核验后人工启用。') }}
    </p>

    <!-- Collapsible Goal Drawer (on demand; zero first-screen clutter) -->
    <section v-if="goalDrawerOpen && currentProject" class="tb-drawer panel-accent" aria-labelledby="approved-goal-title">
      <div class="tb-drawer-head">
        <div>
          <h3 id="approved-goal-title" class="tb-drawer-title">
            {{ approvedGoal ? `当前已批准目标 · v${approvedGoal.revision}` : '目标基线（尚未批准）' }}
          </h3>
        </div>
        <button type="button" class="tb-close-btn" @click="goalDrawerOpen = false">收起 ×</button>
      </div>

      <template v-if="approvedGoal">
        <p class="tb-goal-objective">{{ approvedGoal.content?.objective }}</p>
        <div class="tb-goal-columns">
          <div>
            <h4 class="tb-subhead">{{ $t('成功标准') }}</h4>
            <ul class="tb-bullet-list">
              <li v-for="(item, index) in approvedGoal.content?.success_criteria || []" :key="index">{{ item }}</li>
            </ul>
          </div>
          <div>
            <h4 class="tb-subhead">{{ $t('边界与禁止事项') }}</h4>
            <ul class="tb-bullet-list">
              <li v-for="(item, index) in approvedGoal.content?.constraints || []" :key="index">{{ item }}</li>
            </ul>
          </div>
        </div>
      </template>
      <p v-else class="tb-muted">先提出并批准目标，再派发任务。</p>

      <div class="tb-drawer-actions">
        <details>
          <summary class="tb-summary-link">{{ $t('目标版本与审批（') }}{{ goalRevisions.length }}{{ $t('）') }}</summary>
          <div class="space-y-3 mt-3">
            <article v-for="revision in goalRevisions" :key="revision.goal_revision_id" class="record-box space-y-2">
              <div class="flex flex-wrap justify-between gap-2 tb-small">
                <strong>{{ $t('目标版本') }} {{ revision.revision }}</strong>
                <span class="text-faint">{{ revisionLabel(revision) }}</span>
              </div>
              <p class="tb-small text-soft whitespace-pre-wrap">{{ revision.content?.objective }}</p>
              <details class="tb-meta">
                <summary class="cursor-pointer">{{ $t('查看完整内容') }}</summary>
                <pre class="raw-record mt-2">{{ JSON.stringify(revision.content, null, 2) }}</pre>
              </details>
              <div v-if="revision.decision === 'pending'" class="flex flex-wrap gap-2">
                <button type="button" class="btn-tech px-3 py-1.5 tb-small" :disabled="!canWrite" @click="decideRevision('goal', revision.goal_revision_id, 'approve')">
                  {{ $t('批准此目标') }}
                </button>
                <button type="button" class="btn-tech px-3 py-1.5 tb-small" :disabled="!canWrite || !goalDecisionReason.trim()" @click="decideRevision('goal', revision.goal_revision_id, 'reject')">
                  {{ $t('驳回此目标') }}
                </button>
              </div>
            </article>
            <label class="block tb-small text-soft">
              {{ $t('审批理由（驳回时必填）') }}
              <input v-model="goalDecisionReason" class="task-field mt-1" :disabled="!canWrite" />
            </label>
          </div>
        </details>

        <details>
          <summary class="tb-summary-link">{{ $t('提出新目标版本') }}</summary>
          <form class="space-y-3 mt-3" @submit.prevent="createGoal">
            <label class="block tb-small text-soft">
              {{ $t('目标') }}
              <textarea v-model="goalForm.objective" rows="2" class="task-field mt-1" required :disabled="!canWrite"></textarea>
            </label>
            <div class="grid md:grid-cols-2 gap-3">
              <label class="tb-small text-soft">
                {{ $t('成功标准（每行一项）') }}
                <textarea v-model="goalForm.successCriteria" rows="3" class="task-field mt-1" required :disabled="!canWrite"></textarea>
              </label>
              <label class="tb-small text-soft">
                {{ $t('边界与禁止事项（每行一项）') }}
                <textarea v-model="goalForm.constraints" rows="3" class="task-field mt-1" :disabled="!canWrite"></textarea>
              </label>
            </div>
            <button type="submit" class="btn-tech px-4 py-1.5 tb-small" :disabled="!canWrite || !goalForm.objective.trim() || !splitLines(goalForm.successCriteria).length">
              {{ $t('保存提议，等待批准') }}
            </button>
          </form>
        </details>
      </div>
    </section>

    <!-- Collapsible Create Project Drawer -->
    <section v-if="projectDrawerOpen || !board.projects?.length" class="tb-drawer panel">
      <div class="tb-drawer-head">
        <h3 class="tb-drawer-title">{{ $t('创建项目') }}</h3>
        <button v-if="board.projects?.length" type="button" class="tb-close-btn" @click="projectDrawerOpen = false">收起 ×</button>
      </div>
      <form class="grid md:grid-cols-3 gap-3 items-end" @submit.prevent="createProject">
        <label class="tb-small text-soft">
          {{ $t('项目名') }}
          <input v-model="projectForm.name" class="task-field mt-1" required maxlength="200" :disabled="!canWrite" />
        </label>
        <label class="tb-small text-soft">
          {{ $t('说明') }}
          <input v-model="projectForm.description" class="task-field mt-1" :disabled="!canWrite" />
        </label>
        <button type="submit" class="btn-ignition px-4 py-2 tb-small justify-self-start" :disabled="!canWrite || !projectForm.name.trim()">
          {{ $t('保存项目') }}
        </button>
      </form>
    </section>

    <!-- PRIMARY VIEW 1: Quant Architecture Task Hub (keeps mounted via v-show to preserve drafts & state) -->
    <div v-if="currentProject" v-show="workspaceMode === 'quant'" class="tb-section-body">
      <QuantTaskHub
        :project="currentProject"
        :approved-goal="approvedGoal"
        :can-write="canWrite"
        @bound="refresh"
        @status="handleQuantStatus"
        @open-goal="goalDrawerOpen = true"
      />
    </div>

    <!-- PRIMARY VIEW 2: Legacy Phoenix Task Board (isolated behind secondary tab) -->
    <div v-if="currentProject && workspaceMode === 'legacy'" class="tb-section-body space-y-5">
      <section class="panel p-4">
        <details>
          <summary class="tb-summary-link font-semibold">{{ $t('新建传统任务') }}</summary>
          <form class="grid md:grid-cols-3 gap-3 mt-3 items-end" @submit.prevent="createTask">
            <label class="tb-small text-soft">
              {{ $t('任务标题') }}
              <input v-model="taskForm.title" class="task-field mt-1" required :disabled="!canWrite || !approvedGoal" />
            </label>
            <label class="tb-small text-soft">
              {{ $t('原始需求') }}
              <input v-model="taskForm.description" class="task-field mt-1" :disabled="!canWrite || !approvedGoal" />
            </label>
            <button type="submit" class="btn-ignition px-4 py-2 tb-small justify-self-start" :disabled="!canWrite || !approvedGoal || !taskForm.title.trim()">
              {{ $t('创建待规划任务') }}
            </button>
          </form>
        </details>
      </section>

      <section class="space-y-3" aria-labelledby="task-board-title">
        <div class="flex items-center justify-between gap-2">
          <h2 id="task-board-title" class="tb-drawer-title">{{ $t('传统任务看板') }}</h2>
          <span class="tb-meta">{{ sessionInfo.actor_id || $t('尚未核验') }}</span>
        </div>
        <div class="overflow-x-auto pb-2">
          <div class="board-grid">
            <section v-for="column in columns" :key="column.status" class="panel p-3 space-y-2">
              <h4 class="tb-small font-semibold text-soft">{{ column.label }} <span class="text-faint">{{ column.tasks.length }}</span></h4>
              <button
                v-for="task in column.tasks"
                :key="task.task_id"
                type="button"
                class="task-card w-full text-left"
                :class="selectedTask?.task_id === task.task_id ? 'selected-card' : ''"
                :disabled="busy || loading || selecting"
                @click="chooseTask(task.task_id)"
              >
                <strong class="block tb-small text-ink break-words">{{ task.title }}</strong>
                <span class="block tb-meta mt-1">{{ taskStatusLabel(task) }} · {{ engineeringResultLabel(task) }}</span>
                <span class="block tb-meta mt-1">{{ taskGoalVersionLabel(task) }} · {{ displayTime(task.updated_at) }}</span>
                <span v-if="task.blocked_reasons?.length" class="block tb-meta text-amber-700 mt-1">
                  {{ task.blocked_reasons.map(blockerLabel).join('；') }}
                </span>
              </button>
              <p v-if="!column.tasks.length" class="tb-meta py-3 text-center">{{ $t('暂无任务') }}</p>
            </section>
          </div>
        </div>
      </section>

      <div class="task-workspace-layout">
        <section class="task-detail-column space-y-5">
          <p v-if="selecting" class="tb-small text-faint" role="status">{{ $t('正在读取任务详情…') }}</p>
          <div v-if="!selectedTask && !selecting" class="panel p-5 tb-small text-faint">
            {{ $t('选择上方任务卡片查看详情。') }}
          </div>
          <template v-if="selectedTask">
            <section class="panel-accent p-5 space-y-3">
              <div class="flex flex-wrap justify-between gap-2">
                <h3 class="font-bold text-lg text-ink">{{ selectedTask.title }}</h3>
                <span class="tb-small text-faint">{{ taskStatusLabel(selectedTask) }}</span>
              </div>
              <p class="tb-small text-soft whitespace-pre-wrap">{{ selectedTask.description || $t('尚未填写原始需求') }}</p>
              <p class="tb-meta break-all">
                {{ selectedTask.task_id }} · v{{ selectedTask.version }} · 返工 {{ selectedTask.rework_count ?? $t('未知') }} 轮 · {{ engineeringResultLabel(selectedTask) }}
              </p>
              <p v-if="selectedTask.status === 'completed'" class="tb-small text-faint">
                {{ selectedTask.completion_kind === 'engineering_delivery' ? $t('工程交付已归档，记录只读。') : $t('此任务已归档，记录只读；继续工作请新建任务。') }}
              </p>
              <ul v-if="selectedTask.blocked_reasons?.length" class="list-disc pl-5 tb-small text-amber-700">
                <li v-for="(reason, index) in selectedTask.blocked_reasons" :key="index">{{ blockerLabel(reason) }}</li>
              </ul>
              <p class="tb-small text-soft">{{ $t('下一步：') }}{{ nextStepLabel(selectedTask) }}</p>
              <details v-if="selectedTask.goal_revision" class="tb-small text-soft">
                <summary class="cursor-pointer text-blue-700">{{ $t('查看绑定目标版本') }} {{ selectedTask.goal_revision.revision }}</summary>
                <p class="whitespace-pre-wrap mt-2">{{ selectedTask.goal_revision.content?.objective }}</p>
                <ul class="list-disc pl-5 mt-2">
                  <li v-for="(item, index) in selectedTask.goal_revision.content?.success_criteria || []" :key="index">{{ item }}</li>
                </ul>
              </details>
            </section>

            <TaskConversation :key="selectedTask.task_id" :task-id="selectedTask.task_id" :task-version="selectedTask.version" :archived="selectedTask.status === 'completed'" :disabled="!canWrite" @updated="syncConversationTask" />

            <EngineeringWorkflow :key="`engineering-${selectedTask.task_id}`" :task-id="selectedTask.task_id" :task-version="selectedTask.version" :completion-kind="selectedTask.completion_kind || ''" :archived="selectedTask.status === 'completed'" :disabled="!canWrite" @updated="syncConversationTask" />

            <fieldset :disabled="!canWrite || selectedTask.status === 'completed'" class="contents space-y-5">
              <section class="panel p-5 space-y-4">
                <h3 class="font-semibold text-gradient-tech">{{ $t('计划版本与审批') }}</h3>
                <p v-if="!selectedTask.plan_revisions?.length" class="tb-small text-faint">{{ $t('尚无计划。') }}</p>
                <article v-for="revision in selectedTask.plan_revisions || []" :key="revision.plan_revision_id" class="record-box space-y-2">
                  <div class="flex flex-wrap justify-between gap-2 tb-small"><strong>{{ $t('计划版本') }} {{ revision.revision }}</strong><span class="text-faint">{{ revisionLabel(revision) }}</span></div>
                  <p class="tb-small text-soft whitespace-pre-wrap">{{ revision.content?.objective }}</p>
                  <div class="tb-meta space-y-1"><p>{{ $t('允许路径：') }}{{ revision.content?.allowed_paths?.join('、') || $t('尚未提供') }}</p><p>{{ $t('禁止路径：') }}{{ revision.content?.forbidden_paths?.join('、') || $t('无记录') }}</p></div>
                  <ul class="list-disc pl-5 tb-small text-soft"><li v-for="(item, index) in revision.content?.acceptance_criteria || []" :key="index">{{ item }}</li></ul>
                  <details class="tb-meta"><summary class="cursor-pointer">{{ $t('查看全部计划内容') }}</summary><pre class="raw-record mt-2">{{ JSON.stringify(revision.content, null, 2) }}</pre></details>
                  <div v-if="revision.decision === 'pending'" class="flex flex-wrap gap-2"><button type="button" class="btn-tech px-3 py-1.5 tb-small" :disabled="!canWrite" @click="decideRevision('plan', revision.plan_revision_id, 'approve')">{{ $t('批准此计划') }}</button><button type="button" class="btn-tech px-3 py-1.5 tb-small" :disabled="!canWrite || !planDecisionReason.trim()" @click="decideRevision('plan', revision.plan_revision_id, 'reject')">{{ $t('驳回此计划') }}</button></div>
                </article>
                <label class="block tb-small text-soft">{{ $t('计划审批理由（驳回时必填）') }}<input v-model="planDecisionReason" class="task-field mt-1" :disabled="!canWrite" /></label>
                <details>
                  <summary class="tb-small text-blue-700 cursor-pointer">{{ $t('提出计划新版本') }}</summary>
                  <form class="space-y-3 mt-3" @submit.prevent="createPlan">
                    <label class="block tb-small text-soft">{{ $t('任务目标') }}<textarea v-model="planForm.objective" rows="2" class="task-field mt-1" required :disabled="!canWrite"></textarea></label>
                    <div class="grid md:grid-cols-2 gap-3"><label class="tb-small text-soft">{{ $t('允许路径（每行一项）') }}<textarea v-model="planForm.allowedPaths" rows="3" class="task-field mt-1" required :disabled="!canWrite"></textarea></label><label class="tb-small text-soft">{{ $t('禁止路径（每行一项）') }}<textarea v-model="planForm.forbiddenPaths" rows="3" class="task-field mt-1" :disabled="!canWrite"></textarea></label></div>
                    <label class="block tb-small text-soft">{{ $t('验收标准（每行一项）') }}<textarea v-model="planForm.acceptanceCriteria" rows="3" class="task-field mt-1" required :disabled="!canWrite"></textarea></label>
                    <label class="block tb-small text-soft">{{ $t('实施步骤（每行一项）') }}<textarea v-model="planForm.steps" rows="3" class="task-field mt-1" :disabled="!canWrite"></textarea></label>
                    <button type="submit" class="btn-tech px-4 py-2 tb-small" :disabled="!canWrite || !planForm.objective.trim() || !splitLines(planForm.allowedPaths).length || !splitLines(planForm.acceptanceCriteria).length">{{ $t('保存计划提议') }}</button>
                  </form>
                </details>
              </section>

              <section class="panel p-5 space-y-3">
                <h3 class="font-semibold text-gradient-tech">{{ $t('人工协作状态与返工') }}</h3>
                <label class="block tb-small text-soft">{{ $t('动作理由（返工、改用目标和归档时必填）') }}<textarea v-model="actionReason" rows="2" class="task-field mt-1" :disabled="!canWrite"></textarea></label>
                <label class="block tb-small text-soft">{{ $t('归档类型') }}<select v-model="completionKind" class="task-field mt-1" :disabled="!canWrite"><option value="manual_record">{{ $t('人工记录归档 · 工程未验证') }}</option><option value="negative_research">{{ $t('否定性研究归档 · 工程未验证') }}</option><option value="stopped">{{ $t('停止归档 · 工程未验证') }}</option></select></label>
                <div class="flex flex-wrap gap-2"><button v-for="action in actions" :key="action" type="button" class="btn-tech px-3 py-2 tb-small" :disabled="!canWrite || (['request_rework', 'adopt_current_goal', 'archive'].includes(action) && !actionReason.trim())" @click="taskAction(action)">{{ manualActionLabels[action] }}</button></div>
                <p v-if="!actions.length" class="tb-small text-faint">{{ $t('当前没有可用人工动作。') }}</p>
              </section>

              <section class="panel p-5 space-y-4">
                <h3 class="font-semibold text-gradient-tech">{{ $t('人工报告与证据引用') }}</h3>
                <article v-for="report in selectedTask.reports || []" :key="report.report_id" class="record-box space-y-2">
                  <div class="flex flex-wrap justify-between gap-2 tb-small"><strong>{{ reportKindLabel(report.kind) }}</strong><span class="text-faint">{{ manualReportLabel(report) }}</span></div>
                  <p class="tb-meta">{{ declaredVerdictLabel(report.declared_verdict) }} · {{ displayTime(report.created_at) }}</p>
                  <p v-if="report.stale || report.is_stale" class="tb-small text-amber-700">{{ $t('该报告已过期。') }}</p>
                  <details><summary class="tb-small text-blue-700 cursor-pointer">{{ $t('展开原始报告') }}</summary><pre class="raw-record mt-2">{{ report.text }}</pre></details>
                  <ul class="space-y-1"><li v-for="artifact in report.artifacts || []" :key="artifact.artifact_id" class="tb-meta text-soft break-all">{{ artifact.label }}：{{ artifact.reference }}<span v-if="artifact.sha256"> · {{ artifact.sha256 }}</span></li></ul>
                </article>
                <details>
                  <summary class="tb-small text-blue-700 cursor-pointer">{{ $t('登记人工报告') }}</summary>
                  <form class="space-y-3 mt-3" @submit.prevent="importReport">
                    <div class="grid md:grid-cols-2 gap-3"><label class="tb-small text-soft">{{ $t('报告类型') }}<select v-model="reportForm.kind" class="task-field mt-1" :disabled="!canWrite"><option value="implementation">{{ $t('实施报告') }}</option><option value="review">{{ $t('复核报告') }}</option><option value="acceptance">{{ $t('验收意见记录') }}</option><option value="research">{{ $t('研究报告') }}</option></select></label><label class="tb-small text-soft">{{ $t('自述结论') }}<select v-model="reportForm.declaredVerdict" class="task-field mt-1" :disabled="!canWrite"><option value="unverified">{{ $t('未验证') }}</option><option value="pass">{{ $t('自述通过（仍未验证）') }}</option><option value="rework">{{ $t('要求返工') }}</option><option value="needs_decision">{{ $t('要求决策') }}</option></select></label></div>
                    <label class="block tb-small text-soft">{{ $t('来源说明') }}<input v-model="reportForm.source" class="task-field mt-1" :disabled="!canWrite" /></label>
                    <label class="block tb-small text-soft">{{ $t('关联报告（可选）') }}<select v-model="reportForm.subjectReportId" class="task-field mt-1" :disabled="!canWrite"><option value="">{{ $t('自动关联上一阶段报告') }}</option><option v-for="report in reportSubjects" :key="report.report_id" :value="report.report_id">{{ reportKindLabel(report.kind) }} · {{ report.report_id }}</option></select></label>
                    <label class="block tb-small text-soft">{{ $t('原始报告') }}<textarea v-model="reportForm.text" rows="5" class="task-field mt-1" required :disabled="!canWrite"></textarea></label>
                    <div v-for="(artifact, index) in reportForm.artifacts" :key="index" class="record-box space-y-2">
                      <label class="block tb-meta text-soft">{{ $t('引用名称') }}<input v-model="artifact.label" class="task-field mt-1" :disabled="!canWrite" /></label>
                      <label class="block tb-meta text-soft">{{ $t('路径或引用') }}<input v-model="artifact.reference" class="task-field mt-1" :disabled="!canWrite" /></label>
                      <label class="block tb-meta text-soft">{{ $t('SHA-256（可选）') }}<input v-model="artifact.sha256" class="task-field mt-1" :disabled="!canWrite" /></label>
                      <button type="button" class="tb-meta text-faint" :disabled="!canWrite" @click="reportForm.artifacts.splice(index, 1)">{{ $t('移除此引用') }}</button>
                    </div>
                    <div class="flex flex-wrap gap-2"><button type="button" class="btn-tech px-3 py-1.5 tb-small" :disabled="!canWrite" @click="reportForm.artifacts.push({ label: '', reference: '', sha256: '' })">{{ $t('添加引用') }}</button><button type="submit" class="btn-tech px-4 py-2 tb-small" :disabled="!canWrite || !reportForm.text.trim()">{{ $t('保存人工报告') }}</button></div>
                  </form>
                </details>
              </section>

              <section class="panel p-5 space-y-4">
                <h3 class="font-semibold text-gradient-tech">{{ $t('任务讨论与交接消息') }}</h3>
                <article v-for="message in selectedTask.messages || []" :key="message.message_id" class="record-box"><p class="tb-meta">{{ roleLabel(message.role) }} · {{ displayTime(message.created_at) }}</p><p class="tb-small text-soft whitespace-pre-wrap mt-1">{{ message.text }}</p></article>
                <form class="space-y-3" @submit.prevent="saveMessage"><label class="block tb-small text-soft">{{ $t('角色归档') }}<select v-model="messageForm.role" class="task-field mt-1" :disabled="!canWrite"><option value="planner">{{ $t('规划记录') }}</option><option value="implementer">{{ $t('实施记录') }}</option><option value="reviewer">{{ $t('复核记录') }}</option><option value="acceptor">{{ $t('验收记录') }}</option></select></label><label class="block tb-small text-soft">{{ $t('消息') }}<textarea v-model="messageForm.text" rows="3" class="task-field mt-1" required :disabled="!canWrite"></textarea></label><button type="submit" class="btn-tech px-4 py-2 tb-small" :disabled="!canWrite || !messageForm.text.trim()">{{ $t('保存消息（不发送给模型）') }}</button></form>
              </section>
            </fieldset>

            <section class="panel p-5 space-y-3">
              <div class="flex flex-wrap justify-between gap-2"><h3 class="font-semibold text-gradient-tech">{{ $t('人工记录交接包') }}</h3><button type="button" class="btn-tech px-3 py-1.5 tb-small" :disabled="!canWrite" @click="prepareHandoff">{{ $t('生成交接预览') }}</button></div>
              <template v-if="handoffText"><pre class="raw-record">{{ handoffText }}</pre><a :href="handoffUrl" :download="`MANUAL_HANDOFF_${selectedTask.task_id.replace(/[^a-zA-Z0-9_-]/g, '_')}.md`" class="tb-small text-blue-700 underline">{{ $t('下载人工记录快照') }}</a></template>
            </section>

            <section class="panel p-5 space-y-3">
              <h3 class="font-semibold text-gradient-tech">{{ $t('决策与事件时间线') }}</h3>
              <article v-for="event in events" :key="event.event_id || event.seq" class="record-box"><p class="tb-meta">#{{ event.seq }} · {{ displayTime(event.created_at) }} · {{ event.actor || $t('身份未知') }}</p><p class="tb-small text-soft mt-1">{{ eventLabel(event.event_type) }}</p><details class="mt-2"><summary class="tb-meta text-blue-700 cursor-pointer">{{ $t('查看事件记录') }}</summary><pre class="raw-record mt-2">{{ JSON.stringify(event.payload, null, 2) }}</pre></details></article>
              <p v-if="!events.length" class="tb-small text-faint">{{ $t('暂无可显示事件。') }}</p>
              <button v-if="eventsMayHaveMore" type="button" class="btn-tech px-3 py-1.5 tb-small" :disabled="!canWrite" @click="loadMoreEvents">{{ $t('读取后续事件') }}</button>
            </section>
          </template>
        </section>

        <aside class="panel idea-inbox p-4 space-y-3">
          <h3 class="font-semibold text-gradient-tech">{{ $t('想法收件箱') }}</h3>
          <form class="space-y-2" @submit.prevent="saveIdea"><textarea v-model="ideaText" rows="2" class="task-field" :placeholder="$t('随手记下新想法')" required :disabled="!canWrite"></textarea><button type="submit" class="btn-tech px-3 py-1.5 tb-small" :disabled="!canWrite || !ideaText.trim()">{{ $t('保存想法') }}</button></form>
          <article v-for="idea in board.inbox || []" :key="idea.inbox_id" class="record-box space-y-1.5"><p class="tb-small text-soft whitespace-pre-wrap">{{ idea.text }}</p><p class="tb-meta">{{ idea.status === 'promoted' ? $t('已转为任务') : idea.status === 'open' ? $t('收件箱') : $t('状态未知') }} · {{ displayTime(idea.updated_at || idea.created_at) }}</p><button v-if="idea.status === 'open'" type="button" class="btn-tech px-2.5 py-1 tb-meta" :disabled="!canWrite || !approvedGoal" @click="promoteIdea(idea)">{{ $t('转为任务') }}</button><button v-if="idea.promoted_task_id" type="button" class="tb-meta text-blue-700 underline" :disabled="busy || loading || selecting" @click="chooseTask(idea.promoted_task_id)">{{ $t('查看任务') }}</button></article>
          <p v-if="!board.inbox?.length" class="tb-meta">{{ $t('暂无想法记录。') }}</p>
        </aside>
      </div>
    </div>
  </div>
</template>

<script setup>
import { t } from '../i18n.js'
import { uiText } from '../taskBoardState.js'

import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import taskApi from '../taskApi.js'
import TaskConversation from '../components/TaskConversation.vue'
import EngineeringWorkflow from '../components/EngineeringWorkflow.vue'
import QuantTaskHub from '../components/QuantTaskHub.vue'
import { engineeringResultLabel } from '../engineeringState.js'
import { approvedGoalFromBoard, availableManualActions, blockerLabel, declaredVerdictLabel, displayTime, eventLabel, groupTasks,
  manualActionLabels, manualReportLabel, nextStepLabel, parseTaskBoardDeepLink, revisionLabel, splitLines, taskErrorText, taskGoalVersionLabel, taskStatusLabel } from '../taskBoardState.js'

const route = useRoute()
const board = ref({ projects: [], current_project: null, tasks: [], inbox: [], goal_revisions: [] })
const sessionInfo = ref({})
const sessionReady = ref(false)
const projectId = ref('')
const selectedTask = ref(null)
const events = ref([])
const eventCursor = ref(0)
const eventsMayHaveMore = ref(false)
const loading = ref(false)
const selecting = ref(false)
const busy = ref('')
const readFailed = ref(false)
const error = ref('')
const notice = ref('')
const handoffText = ref('')
const handoffUrl = ref('')

const quantBound = ref(false)
const workspaceMode = ref('quant')
const userChoseMode = ref(false)
const goalDrawerOpen = ref(false)
const projectDrawerOpen = ref(false)

const currentProject = computed(() => board.value.current_project)
const approvedGoal = computed(() => approvedGoalFromBoard(board.value))
const goalRevisions = computed(() => board.value.goal_revisions || currentProject.value?.goal_revisions || [])
const columns = computed(() => groupTasks(board.value.tasks))
const actions = computed(() => availableManualActions(selectedTask.value))
const canWrite = computed(() => sessionReady.value && sessionInfo.value.recovery?.writable !== false && !readFailed.value && !loading.value && !selecting.value && !busy.value)

const projectForm = ref({ name: '', description: '' })
const goalForm = ref({ objective: '', successCriteria: '', constraints: '' })
const goalDecisionReason = ref('')
const taskForm = ref({ title: '', description: '' })
const planForm = ref({ objective: '', allowedPaths: '', forbiddenPaths: '', acceptanceCriteria: '', steps: '' })
const planDecisionReason = ref('')
const reportForm = ref({ kind: 'implementation', text: '', source: '', declaredVerdict: 'unverified', subjectReportId: '', artifacts: [] })
const reportSubjects = computed(() => {
  const expectedKind = { review: 'implementation', acceptance: 'review' }[reportForm.value.kind]
  return (selectedTask.value?.reports || []).filter((report) => !expectedKind || report.kind === expectedKind)
})
watch(() => reportForm.value.kind, () => { reportForm.value.subjectReportId = '' })
const messageForm = ref({ role: 'planner', text: '' })
const actionReason = ref('')
const completionKind = ref('manual_record')
const ideaText = ref('')
const reportKindLabel = (kind) => ({ implementation: t('实施报告'), review: t('复核报告'), acceptance: t('验收意见记录'), research: t('研究报告') })[kind] || t('报告类型未知')
const roleLabel = (role) => ({ planner: t('规划记录'), implementer: t('实施记录'), reviewer: t('复核记录'), acceptor: t('验收记录') })[role] || t('角色未知')

const selectWorkspaceMode = (mode) => {
  userChoseMode.value = true
  workspaceMode.value = mode
}
const toggleDrawer = (kind) => {
  if (kind === 'goal') {
    goalDrawerOpen.value = !goalDrawerOpen.value
    if (goalDrawerOpen.value) projectDrawerOpen.value = false
  } else {
    projectDrawerOpen.value = !projectDrawerOpen.value
    if (projectDrawerOpen.value) goalDrawerOpen.value = false
  }
}
const handleQuantStatus = ({ bound }) => {
  quantBound.value = !!bound
  const hasLegacyTaskLink = !!parseTaskBoardDeepLink(route.query).taskId
  if (!userChoseMode.value) {
    workspaceMode.value = bound && !hasLegacyTaskLink ? 'quant' : 'legacy'
  }
}

const clearHandoff = () => {
  if (handoffUrl.value) URL.revokeObjectURL(handoffUrl.value)
  handoffUrl.value = ''; handoffText.value = ''
}
const clearTaskForms = () => {
  planForm.value = { objective: '', allowedPaths: '', forbiddenPaths: '', acceptanceCriteria: '', steps: '' }
  planDecisionReason.value = ''; actionReason.value = ''
  reportForm.value = { kind: 'implementation', text: '', source: '', declaredVerdict: 'unverified', subjectReportId: '', artifacts: [] }
  messageForm.value = { role: 'planner', text: '' }
}
const readTask = async (taskId) => {
  clearHandoff()
  const [task, timeline] = await Promise.all([taskApi.task(taskId), taskApi.events(taskId)])
  selectedTask.value = task
  events.value = Array.isArray(timeline?.events) ? timeline.events : []
  eventCursor.value = timeline?.next_seq || 0
  eventsMayHaveMore.value = events.value.length === 100
}
const loadBoard = async (targetProject = projectId.value, targetTask = selectedTask.value?.task_id) => {
  const snapshot = await taskApi.board(targetProject)
  board.value = snapshot
  projectId.value = snapshot.current_project?.project_id || ''
  if (targetTask && snapshot.tasks?.some((task) => task.task_id === targetTask)) await readTask(targetTask)
  else { selectedTask.value = null; events.value = []; clearHandoff() }
  readFailed.value = false
}
const refresh = async (initialSelection = null) => {
  if (busy.value || loading.value || selecting.value) return
  loading.value = true; error.value = ''; notice.value = ''
  try {
    sessionInfo.value = await taskApi.session(); sessionReady.value = true
    if (initialSelection?.projectId || initialSelection?.taskId) {
      let targetProject = initialSelection.projectId
      if (!targetProject && initialSelection.taskId) targetProject = (await taskApi.task(initialSelection.taskId)).project_id
      if (initialSelection.taskId) {
        workspaceMode.value = 'legacy'
        userChoseMode.value = true
      }
      await loadBoard(targetProject, initialSelection.taskId || null)
    } else await loadBoard()
  }
  catch (failure) { error.value = () => (taskErrorText(failure)); readFailed.value = true }
  finally { loading.value = false }
}
const syncConversationTask = async ({ taskId, taskVersion }) => {
  if (selectedTask.value?.task_id !== taskId || taskVersion <= selectedTask.value.version) return
  await refresh()
}
const changeProject = async (value) => {
  if (busy.value || loading.value || selecting.value) return
  loading.value = true; error.value = ''; notice.value = ''; clearTaskForms()
  userChoseMode.value = false
  goalDrawerOpen.value = false
  try { await loadBoard(value, null) }
  catch (failure) { error.value = () => (taskErrorText(failure)); readFailed.value = true }
  finally { loading.value = false }
}
const chooseTask = async (taskId) => {
  if (busy.value || loading.value || selecting.value) return
  selecting.value = true; error.value = ''; notice.value = ''; selectedTask.value = null; events.value = []; clearTaskForms()
  try {
    await readTask(taskId)
    if (selectedTask.value.project_id !== projectId.value) await loadBoard(selectedTask.value.project_id, taskId)
  }
  catch (failure) { error.value = () => (taskErrorText(failure)) }
  finally { selecting.value = false }
}
const mutate = async (label, operation, after = () => {}) => {
  if (!canWrite.value) return
  busy.value = label; error.value = ''; notice.value = ''
  let saved = false
  try {
    const result = await operation()
    saved = true
    const data = result?.data || {}
    after()
    const targetProject = data.project?.project_id || data.task?.project_id || projectId.value
    const targetTask = data.task?.task_id || selectedTask.value?.task_id
    await loadBoard(targetProject, targetTask)
    notice.value = () => (t('{p0}已保存{p1}。', { p0: uiText(label), p1: result?.replayed ? t('（已识别为同一次操作）') : '' }))
  } catch (failure) {
    error.value = () => (`${saved ? t('操作已保存，但刷新未完成，请勿重复创建。') : ''}${taskErrorText(failure)}`)
    if (saved || failure.status === 409) {
      try { await loadBoard() } catch { readFailed.value = true }
    }
  } finally { busy.value = '' }
}
const createProject = () => mutate('项目', () => taskApi.createProject({ name: projectForm.value.name.trim(), description: projectForm.value.description.trim() }), () => { projectForm.value = { name: '', description: '' }; projectDrawerOpen.value = false; clearTaskForms() })
const createGoal = () => mutate('目标提议', () => taskApi.createGoal(projectId.value, {
  expected_version: currentProject.value.version,
  content: { objective: goalForm.value.objective.trim(), success_criteria: splitLines(goalForm.value.successCriteria), constraints: splitLines(goalForm.value.constraints) },
}), () => { goalForm.value = { objective: '', successCriteria: '', constraints: '' } })
const createTask = () => mutate('任务', () => taskApi.createTask({ project_id: projectId.value, title: taskForm.value.title.trim(), description: taskForm.value.description.trim() }), () => { taskForm.value = { title: '', description: '' }; clearTaskForms() })
const createPlan = () => mutate('计划提议', () => taskApi.createPlan(selectedTask.value.task_id, {
  expected_version: selectedTask.value.version,
  content: { objective: planForm.value.objective.trim(), allowed_paths: splitLines(planForm.value.allowedPaths), forbidden_paths: splitLines(planForm.value.forbiddenPaths), acceptance_criteria: splitLines(planForm.value.acceptanceCriteria), steps: splitLines(planForm.value.steps) },
}), () => { planForm.value = { objective: '', allowedPaths: '', forbiddenPaths: '', acceptanceCriteria: '', steps: '' } })
const decideRevision = (subjectType, revisionId, decision) => mutate(decision === 'approve' ? '批准决定' : '驳回决定', () => taskApi.approve({
  subject_type: subjectType, revision_id: revisionId, decision,
  reason: (subjectType === 'goal' ? goalDecisionReason.value : planDecisionReason.value).trim(),
  expected_version: subjectType === 'goal' ? currentProject.value.version : selectedTask.value.version,
}), () => { if (subjectType === 'goal') goalDecisionReason.value = ''; else planDecisionReason.value = '' })
const taskAction = (action) => mutate(() => manualActionLabels[action], () => taskApi.action(selectedTask.value.task_id, {
  expected_version: selectedTask.value.version, action, reason: actionReason.value.trim(),
  ...(action === 'archive' ? { completion_kind: completionKind.value } : {}),
}), () => { actionReason.value = '' })
const importReport = () => mutate('人工报告', () => {
  const artifacts = reportForm.value.artifacts.map((artifact) => ({ label: artifact.label.trim(), reference: artifact.reference.trim(), ...(artifact.sha256.trim() ? { sha256: artifact.sha256.trim() } : {}) }))
  if (artifacts.some((artifact) => !artifact.label || !artifact.reference)) throw new Error('每个证据引用须填写名称和路径/引用，或先移除空白行。')
  return taskApi.importReport(selectedTask.value.task_id, {
    expected_version: selectedTask.value.version, kind: reportForm.value.kind, text: reportForm.value.text.trim(),
    source: reportForm.value.source.trim() || '人工导入', declared_verdict: reportForm.value.declaredVerdict,
    ...(reportForm.value.subjectReportId ? { subject_report_id: reportForm.value.subjectReportId } : {}), artifacts,
  })
}, () => { reportForm.value.text = ''; reportForm.value.artifacts = []; reportForm.value.subjectReportId = '' })
const saveMessage = () => mutate('任务消息', () => taskApi.message(selectedTask.value.task_id, { expected_version: selectedTask.value.version, role: messageForm.value.role, text: messageForm.value.text.trim() }), () => { messageForm.value.text = '' })
const saveIdea = () => mutate('想法', () => taskApi.createIdea({ text: ideaText.value.trim(), ...(projectId.value ? { project_id: projectId.value } : {}) }), () => { ideaText.value = '' })
const promoteIdea = (idea) => mutate('想法转任务', () => taskApi.promoteIdea(idea.inbox_id, { project_id: projectId.value, expected_version: idea.version }), clearTaskForms)
const prepareHandoff = async () => {
  if (!canWrite.value || !selectedTask.value) return
  busy.value = '交接预览'; error.value = ''; notice.value = ''; clearHandoff()
  try {
    const data = await taskApi.handoff(selectedTask.value.task_id)
    if (typeof data?.markdown !== 'string' || !data.markdown.trim()) throw new Error('服务未返回可用的交接正文。')
    handoffText.value = data.markdown
    handoffUrl.value = URL.createObjectURL(new Blob([data.markdown], { type: 'text/markdown;charset=utf-8' }))
  } catch (failure) { error.value = () => (taskErrorText(failure)) }
  finally { busy.value = '' }
}
const loadMoreEvents = async () => {
  if (!canWrite.value || !selectedTask.value) return
  busy.value = '读取时间线'; error.value = ''
  try {
    const page = await taskApi.events(selectedTask.value.task_id, eventCursor.value)
    const rows = Array.isArray(page?.events) ? page.events : []
    const known = new Set(events.value.map((event) => event.seq))
    events.value.push(...rows.filter((event) => !known.has(event.seq)))
    eventCursor.value = page?.next_seq || eventCursor.value
    eventsMayHaveMore.value = rows.length === 100
  } catch (failure) { error.value = () => (taskErrorText(failure)) }
  finally { busy.value = '' }
}
onMounted(() => refresh(parseTaskBoardDeepLink(route.query)))
onUnmounted(clearHandoff)
</script>

<style scoped>
.task-board-page { max-width: 1460px; padding-top: 18px; padding-bottom: 40px; }
.tb-topbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px 14px; padding: 10px 14px; background: var(--panel); border: 1px solid var(--ink); margin-bottom: 14px; }
.tb-topbar-left, .tb-topbar-right { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-width: 0; }
.tb-project-picker { display: inline-flex; align-items: center; gap: 8px; min-width: 0; }
.tb-picker-label { font-size: 13px; color: var(--ink-soft); font-weight: 600; white-space: nowrap; }
.tb-project-select { padding: 5px 10px !important; font-size: 13.5px; font-weight: 600; min-width: 190px; max-width: 380px; height: 34px; line-height: 1.3; }
.tb-mode-switch { display: inline-flex; border: 1px solid var(--panel-border); background: var(--paper); }
.tb-mode-tab { display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px; font-size: 13px; font-weight: 600; color: var(--ink-soft); background: transparent; border: 0; border-right: 1px solid var(--panel-border); height: 32px; white-space: nowrap; }
.tb-mode-tab:last-child { border-right: 0; }
.tb-mode-tab:hover { background: #eceee4; color: var(--ink); }
.tb-mode-tab.is-active { background: var(--ink); color: var(--paper); }
.tb-tab-count { font-family: var(--mono); font-size: 11px; padding: 0 5px; background: #ffffff26; }
.tb-pill { display: inline-flex; align-items: center; gap: 6px; padding: 5px 11px; height: 34px; font-size: 13px; font-weight: 500; border: 1px solid var(--panel-border); background: var(--paper); color: var(--ink); white-space: nowrap; transition: background .15s, border-color .15s; }
.tb-pill:hover { border-color: var(--ink); background: var(--accent); }
.tb-pill--ok .tb-dot { background: #4c7c1f; }
.tb-pill--warn .tb-dot { background: #b48a28; }
.tb-dot { width: 7px; height: 7px; border-radius: 50%; flex: none; }
.tb-caret { font-size: 11px; color: var(--ink-soft); }
.tb-icon-btn { display: inline-flex; align-items: center; justify-content: center; width: 34px; height: 34px; border: 1px solid var(--panel-border); background: var(--paper); color: var(--ink); font-size: 16px; }
.tb-icon-btn:not(:disabled):hover { border-color: var(--ink); background: var(--accent); }

.tb-banner { padding: 9px 13px; font-size: 13.5px; margin-bottom: 12px; border-left: 4px solid; }
.tb-banner--error { background: #f7e6e4; border-color: #a9372d; color: #7e2119; }
.tb-banner--ok { background: #e7f3da; border-color: #5c8427; color: #26420d; }
.tb-banner--warn { background: #f7efda; border-color: #b38320; color: #6a490c; }

.tb-drawer { padding: 14px 16px; margin-bottom: 14px; space-y: 10px; }
.tb-drawer-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 8px; }
.tb-drawer-title { font-size: 15px; font-weight: 700; color: var(--ink); margin: 0; }
.tb-close-btn { font-size: 12.5px; color: var(--ink-soft); padding: 2px 8px; border: 1px solid var(--panel-border); background: var(--paper); }
.tb-close-btn:hover { border-color: var(--ink); color: var(--ink); }
.tb-goal-objective { font-size: 14.5px; color: var(--ink); margin: 0 0 10px; white-space: pre-wrap; }
.tb-goal-columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; margin-bottom: 10px; }
.tb-subhead { font-size: 13px; font-weight: 600; color: var(--ink-soft); margin: 0 0 4px; }
.tb-bullet-list { margin: 0; padding-left: 18px; font-size: 13.5px; color: var(--ink-soft); line-height: 1.6; }
.tb-drawer-actions { display: flex; flex-direction: column; gap: 6px; padding-top: 8px; border-top: 1px solid var(--panel-border); }
.tb-summary-link { font-size: 13px; color: #3f5111; cursor: pointer; }
.tb-small { font-size: 13.5px; line-height: 1.5; }
.tb-meta { font-size: 12.5px; line-height: 1.5; color: var(--ink-faint); }
.tb-muted { font-size: 13.5px; color: var(--ink-soft); margin: 0 0 8px; }
.tb-section-body { min-width: 0; }

.task-field { display: block; width: 100%; padding: 7px 10px; border: 1px solid #a7aa9e; border-radius: 0; background: var(--paper); color: var(--ink); font-size: 14px; line-height: 1.5; }
select.task-field { display: inline-flex; align-items: center; width: 100%; }
.task-field:focus { outline: 2px solid var(--ink); outline-offset: 1px; }
.task-field:disabled { background: #e1e2db; color: #6b6e62; }
.board-grid { display: grid; grid-template-columns: repeat(6, minmax(165px, 1fr)); gap: 0; min-width: 1020px; border: 1px solid var(--panel-border); }
.board-grid > section { border: 0; border-right: 1px solid var(--panel-border); background: transparent; padding: 12px 10px; }
.board-grid > section:last-child { border-right: 0; }
.board-grid h4 { padding-bottom: 8px; border-bottom: 1px solid var(--panel-border); display: flex; justify-content: space-between; }
.board-grid h4 > span { font: 12px var(--mono); border: 1px solid var(--panel-border); padding: 0 5px; }
.task-card { display: block; padding: 10px; background: var(--paper); border: 1px solid var(--panel-border); transition: background .15s, border-color .15s; }
.task-card:not(:disabled):hover { border-color: var(--ink); background: #f2f4e4; }
.selected-card { background: #edf2d9; border-left: 3px solid var(--ink); }
.task-workspace-layout { display: grid; grid-template-columns: minmax(0, 1fr) 240px; gap: 20px; align-items: start; }
.task-detail-column { min-width: 0; }
.idea-inbox { position: sticky; top: 20px; }
.record-box { border: 1px solid var(--panel-border); padding: 11px 13px; background: #f9f9f4; overflow-wrap: anywhere; }
.raw-record { max-height: 360px; overflow: auto; padding: 12px; background: #e5e6df; color: var(--ink); border: 1px solid var(--panel-border); font: 13px/1.65 var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; }

@media (min-width: 1440px) { .task-board-page { padding-inline: 36px; } }
@media (max-width: 960px) { .tb-goal-columns { grid-template-columns: 1fr; } .task-workspace-layout { grid-template-columns: 1fr; } .idea-inbox { position: static; } }
</style>
