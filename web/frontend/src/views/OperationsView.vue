<template>
  <div class="workspace-page operations-page" :aria-busy="loading || !!busy">
    <header class="page-heading">
      <div><p class="page-kicker">/ OPERATIONS & CONTINUITY</p><h1 class="page-title">{{ $t("运行与恢复") }}</h1><p class="page-description">{{ $t("核对任务预算、保全证据，再从明确的状态继续。每一项恢复与关联操作均由你单独触发。") }}</p></div>
      <button type="button" class="btn-tech" :disabled="loading || !!busy" @click="refreshAll">{{ loading ? $t("正在读取…") : $t("刷新核对") }} <span aria-hidden="true">↻</span></button>
    </header>

    <p v-if="queryWarning" class="read-warning">{{ $t("任务链接不完整，当前显示全部任务。") }}</p>
    <p v-if="readErrors.length" class="read-warning" role="status">{{ readErrors.map(uiText).join(' · ') }}{{ $t("。未核实的内容显示“—”，相关写入保持关闭。") }}</p>
    <p v-if="error" class="operation-error" role="alert">{{ uiText(error) }}</p>
    <p v-if="notice" class="operation-notice" role="status" aria-live="polite">{{ uiText(notice) }}</p>
    <section v-if="uncertainAction" class="operation-uncertain" role="alert">
      <strong>{{ $t("{action}的保存结果尚不确定。", { action: $t(uncertainAction.label) }) }}</strong><p>{{ $t("已锁住本页的新写入。请先刷新查看记录；需要核对本次结果时，以下按钮沿用原操作编号与原内容，不创建新的恢复或关联请求。") }}</p>
      <p class="mono-label break-anywhere">{{ $t("操作编号：") }}{{ uncertainAction.key }}</p>
      <div class="inline-actions"><button type="button" class="btn-tech" :disabled="loading || !!busy" @click="refreshAll">{{ $t("刷新记录") }}</button><button type="button" class="btn-tech" :disabled="loading || !!busy || readFailed" @click="retryUncertain">{{ $t("沿用原编号核对本次操作") }}</button></div>
    </section>

    <section class="panel operation-section" aria-labelledby="runtime-title">
      <header class="operation-heading"><div><span class="mono-label">01 / WORKSPACE STATUS</span><h2 id="runtime-title">{{ $t("当前工作空间") }}</h2></div><span class="mode-label">{{ $t("人工触发 / 本机") }}</span></header>
      <div class="section-body">
        <dl class="workspace-facts"><div><dt>{{ $t("工作数据目录") }}</dt><dd class="path-text">{{ status?.data_root || '—' }}</dd></div><div><dt>{{ $t("恢复状态") }}</dt><dd>{{ $t(recoveryLabel) }}</dd></div><div><dt>{{ $t("模型对话后台") }}</dt><dd>{{ workerLabel(status?.workers?.conversation) }}</dd></div><div><dt>{{ $t("工程执行后台") }}</dt><dd>{{ workerLabel(status?.workers?.engineering) }}</dd></div></dl>
        <p class="support-copy">{{ $t("后台连接状态与任务验收结果分别记录。未知执行结果保留原记录，需进入任务核查后再继续。") }}</p>
        <label class="filter-field">{{ $t("查看项目") }}<select v-model="projectFilter" :disabled="loading || !!busy || projects === null"><option value="">{{ $t("全部项目") }}</option><option v-for="project in projects || []" :key="project.project_id" :value="project.project_id">{{ project.name }}</option></select></label>
        <p v-if="queryTaskId" class="support-copy">{{ $t("当前按任务链接查看。") }}<RouterLink to="/operations" class="text-link">{{ $t("查看全部任务 ↗") }}</RouterLink></p>
        <div class="budget-list">
          <article v-for="task in visibleBudgets" :key="task.task_id" class="budget-task">
            <header><div><h3>{{ task.title }}</h3><p class="mono-label break-anywhere">{{ projectName(task.project_id) }} / {{ task.task_id }}</p></div><RouterLink :to="taskLink(task)" class="text-link">{{ $t("进入任务 ↗") }}</RouterLink></header>
            <div class="budget-pair"><div v-for="kind in budgetKinds" :key="kind.key" class="budget-card"><div class="budget-card-heading"><h4>{{ $t(kind.label) }}</h4><span v-if="budgetExhausted(task[kind.key])" class="warning-text">{{ $t("已到上限") }}</span><span v-else-if="!task[kind.key]" class="warning-text">{{ $t("尚未核实") }}</span></div><dl><div><dt>{{ $t("已用次数 / 上限") }}</dt><dd>{{ number(task[kind.key]?.runs_used) }} / {{ number(task[kind.key]?.max_runs) }}</dd></div><div><dt>{{ $t("已用时间") }}</dt><dd>{{ seconds(task[kind.key]?.seconds_used) }}</dd></div><div><dt>{{ $t("保留中的时间额度") }}</dt><dd>{{ seconds(task[kind.key]?.reserved_seconds) }}</dd></div><div><dt>{{ $t("剩余次数 / 时间") }}</dt><dd>{{ number(task[kind.key]?.remaining_runs) }} / {{ seconds(task[kind.key]?.remaining_seconds) }}</dd></div></dl></div></div>
            <p v-if="task.unknown_discussions?.length || task.unknown_engineering?.length" class="unknown-warning">{{ $t("有待核查作业：讨论 {discussion} 项、工程 {engineering} 项。不会自动重派，累计预算保留。", { discussion: task.unknown_discussions?.length ?? '—', engineering: task.unknown_engineering?.length ?? '—' }) }}</p>
            <details v-if="task.unknown_discussions?.length || task.unknown_engineering?.length"><summary>{{ $t("查看待核查作业编号") }}</summary><pre class="raw-record">{{ JSON.stringify({ discussion: task.unknown_discussions, engineering: task.unknown_engineering }, null, 2) }}</pre></details>
          </article>
          <p v-if="!visibleBudgets.length" class="empty-copy">{{ status === null ? $t("运行状态尚未读取。") : $t("当前筛选下没有任务。") }}</p>
        </div>
      </div>
    </section>

    <section class="panel operation-section" aria-labelledby="backup-title">
      <header class="operation-heading"><div><span class="mono-label">02 / BACKUP & RESTORE</span><h2 id="backup-title">{{ $t("备份与恢复演练") }}</h2></div><span class="mono-label">{{ packages?.length ?? '—' }} BACKUPS</span></header>
      <div class="section-body split-grid">
        <form @submit.prevent="submitBackup" class="operation-form"><h3>{{ $t("保存一致性备份") }}</h3><p class="support-copy">{{ $t("保存当前权威记录与受管证据。存在未核清的在途写入时，服务会拒绝创建一致性备份。") }}</p><label>{{ $t("本次备份说明") }}<textarea v-model="backupReason" rows="3" maxlength="2000" :disabled="!canWrite" :placeholder="$t(&quot;例如：开始实例试用前的完整保全&quot;)"></textarea></label><button class="btn-ignition" :disabled="!canWrite || !backupReason.trim() || packages === null">{{ $t("创建备份") }} <span aria-hidden="true">↗</span></button></form>
        <div class="operation-form"><h3>{{ $t("选择备份并核验") }}</h3><label>{{ $t("已登记备份") }}<select v-model="selectedBackupId" :disabled="loading || !!busy || packages === null" @change="clearBackupVerification"><option value="">{{ $t("请选择备份") }}</option><option v-for="item in packages || []" :key="item.package_id" :value="item.package_id">{{ displayTime(item.created_at) }} · {{ item.reason }}</option></select></label><dl v-if="selectedPackage" class="stacked-facts"><div><dt>{{ $t("原工作空间") }}</dt><dd class="path-text">{{ selectedPackage.source_data_root }}</dd></div><div><dt>{{ $t("备份指纹") }}</dt><dd class="path-text">{{ selectedPackage.manifest_sha256 }}</dd></div></dl><button type="button" class="btn-tech" :disabled="!selectedPackage || verifyingBackup || !!busy" @click="verifySelectedBackup">{{ verifyingBackup ? $t("正在核验…") : $t("核验所选备份") }}</button><p v-if="backupVerification" class="operation-notice">{{ $t("所选备份指纹和内容已核验。事件序号 {sequence}；文件数 {files}。", { sequence: backupVerification.manifest?.event_seq ?? '—', files: Object.keys(backupVerification.manifest?.files || {}).length }) }}</p><details v-if="backupVerification"><summary>{{ $t("查看备份清单") }}</summary><pre class="raw-record">{{ JSON.stringify(backupVerification, null, 2) }}</pre></details>
          <form @submit.prevent="submitRestore" class="restore-form"><label>{{ $t("恢复演练说明") }}<textarea v-model="restoreReason" rows="2" maxlength="2000" :disabled="!canWrite"></textarea></label><p class="support-copy">{{ $t("将恢复到服务生成的新目录，初始只读，不覆盖当前工作空间。恢复不会启动后台或重放原作业。") }}</p><button class="btn-tech" :disabled="!canWrite || !verifiedPackage || !restoreReason.trim()">{{ $t("恢复到新目录（只读）") }}</button></form>
        </div>
      </div>
      <div v-if="restoreReceipt" class="section-body receipt-panel"><span class="mono-label">RESTORE RECEIPT</span><h3>{{ $t("恢复副本已生成") }}</h3><dl class="stacked-facts"><div><dt>{{ $t("新目录") }}</dt><dd class="path-text">{{ restoreReceipt.target_root }}</dd></div><div><dt>{{ $t("初始状态") }}</dt><dd>{{ restoreReceipt.recovery?.state === 'quarantined' ? $t("只读核查，后台未启用") : restoreReceipt.recovery?.state || $t("以回执为准") }}</dd></div></dl><p class="support-copy">{{ $t("如需查看该副本，可在项目目录按以下参数单独启动；端口占用时选择空闲端口。这里不会替你启动。") }}</p><pre class="raw-record launch-command">{{ restoreCommand }}</pre><details><summary>{{ $t("查看完整恢复回执") }}</summary><pre class="raw-record">{{ JSON.stringify(restoreReceipt, null, 2) }}</pre></details></div>
    </section>

    <section class="panel operation-section" aria-labelledby="activation-title">
      <header class="operation-heading"><div><span class="mono-label">03 / MANUAL RECOVERY GATE</span><h2 id="activation-title">{{ $t("恢复副本核查与启用") }}</h2></div><span class="mode-label">{{ $t(recoveryLabel) }}</span></header>
      <div class="section-body">
        <template v-if="status?.recovery?.state === 'quarantined'"><p class="unknown-warning">{{ $t("当前正在查看恢复副本。写入与后台执行保持关闭，请核对恢复清单和未决作业后再明确启用。") }}</p><dl class="stacked-facts"><div><dt>{{ $t("备份指纹") }}</dt><dd class="path-text">{{ status.recovery.manifest_sha256 }}</dd></div><div><dt>{{ $t("原目录 / 当前副本") }}</dt><dd class="path-text">{{ status.recovery.source_root }}<br>{{ status.data_root }}</dd></div></dl><details><summary>{{ $t("查看当前副本的恢复登记与未决作业") }}</summary><pre class="raw-record">{{ JSON.stringify(status.recovery, null, 2) }}</pre></details><form class="operation-form activation-form" @submit.prevent="submitActivation"><label>{{ $t("核查说明") }}<textarea v-model="activationReason" rows="3" maxlength="2000" :disabled="!canActivate" :placeholder="$t(&quot;说明已核对的目录、证据和未决作业&quot;)"></textarea></label><button class="btn-ignition" :disabled="!canActivate || !activationReason.trim()">{{ $t("明确启用当前恢复副本") }}</button></form><p class="support-copy">{{ $t("启用后仍不会重放作业或自动启动后台。后续阶段继续由人工选择与触发。") }}</p></template>
        <template v-else><p class="support-copy">{{ status?.recovery?.state === 'active' ? $t("当前恢复副本已由人工核查启用。后台状态见上方；需要执行时仍须使用明确的任务按钮。") : status?.recovery?.state === 'original' ? $t("当前是原工作空间。新恢复目录的启用，需从该副本独立启动后的此页面操作。") : $t("恢复状态尚未核实。") }}</p><details v-if="status?.recovery"><summary>{{ $t("查看恢复登记") }}</summary><pre class="raw-record">{{ JSON.stringify(status.recovery, null, 2) }}</pre></details></template>
      </div>
    </section>

    <section class="panel operation-section" aria-labelledby="project-title">
      <header class="operation-heading"><div><span class="mono-label">04 / RESEARCH PROJECT CONNECTION</span><h2 id="project-title">{{ $t("真实研究项目接入") }}</h2></div><span class="mode-label">{{ $t("原控制器负责执行") }}</span></header>
      <div class="section-body"><p class="support-copy">{{ $t("连接服务端已登记的研究来源，查看旧运行并明确关联证据。Phoenix 仅观察，不能从这里启动或停止旧项目作业；关联记录不会自动变为工程验收通过。") }}</p>
        <div class="split-grid"><form class="operation-form" @submit.prevent="submitConnect"><h3>{{ $t("登记项目来源") }}</h3><label>{{ $t("Phoenix 项目") }}<select v-model="connectionProjectId" :disabled="!canWrite || projects === null"><option value="">{{ $t("请选择项目") }}</option><option v-for="project in projects || []" :key="project.project_id" :value="project.project_id">{{ project.name }}</option></select></label><label>{{ $t("已登记研究来源") }}<select v-model="adapterId" :disabled="!canWrite || catalog === null"><option value="">{{ $t("请选择研究来源") }}</option><option v-for="source in catalog || []" :key="source.adapter_id" :value="source.adapter_id" :disabled="source.available !== true">{{ $t(source.label) }}{{ source.available !== true ? $t(" · 尚不可用") : '' }}</option></select></label><p v-if="selectedAdapter" class="path-text support-copy">{{ selectedAdapter.source_root || selectedAdapter.error || $t("路径尚未核实") }}</p><button class="btn-tech" :disabled="!canWrite || !connectableProject || selectedAdapter?.available !== true">{{ $t("登记只读连接") }}</button><p v-if="connectionProjectId && !connectableProject" class="support-copy">{{ $t("此项目已连接研究来源，请在右侧选择原连接。") }}</p></form>
          <div class="operation-form"><h3>{{ $t("观察原控制器") }}</h3><label>{{ $t("项目连接") }}<select v-model="selectedConnectionId" :disabled="loading || !!busy || connections === null" @change="clearObservation"><option value="">{{ $t("请选择连接") }}</option><option v-for="connection in connections || []" :key="connection.connection_id" :value="connection.connection_id">{{ projectName(connection.project_id) }} · {{ connection.adapter_id }}</option></select></label><dl v-if="selectedConnection" class="stacked-facts"><div><dt>{{ $t("执行所有者") }}</dt><dd>{{ $t("原 4173 控制器；Phoenix 不执行") }}</dd></div><div><dt>{{ $t("来源版本") }}</dt><dd>{{ selectedConnection.version }}</dd></div><div><dt>{{ $t("来源目录") }}</dt><dd class="path-text">{{ selectedConnection.source?.source_root }}</dd></div></dl><div class="inline-actions"><button type="button" class="btn-tech" :disabled="!selectedConnection || observing || !!busy" @click="observeSelected">{{ observing ? $t("正在观察…") : $t("读取原控制器状态") }}</button><button type="button" class="btn-tech" :disabled="!canWrite || !selectedConnection" @click="submitConnectionRefresh">{{ $t("重新核对并登记源版本") }}</button></div></div></div>
        <div v-if="observation" class="observation-panel"><h3>{{ $t("原控制器观察结果") }}</h3><p :class="observation.live?.available === true ? 'operation-notice' : 'unknown-warning'">{{ observation.live?.available === true ? $t("已读取原控制器；当前活动运行 {v0} 项。", { v0: number(observation.live.active_run_count) }) : $t("原控制器状态尚未核实：{v0}", { v0: observation.live?.error || $t("未知原因") }) }}</p><div class="table-scroll"><table><thead><tr><th>{{ $t("原登记作业") }}</th><th>{{ $t("旧入口状态") }}</th><th>{{ $t("Phoenix 执行权") }}</th></tr></thead><tbody><tr v-for="job in observation.jobs || []" :key="job.id"><td>{{ job.title || job.id }}</td><td>{{ job.legacy_can_run === true ? $t("旧控制器允许人工申请") : $t("旧控制器未开放") }}</td><td>{{ $t("只观察") }}</td></tr><tr v-if="!observation.jobs?.length"><td colspan="3">{{ $t("尚无可核实作业。") }}</td></tr></tbody></table></div></div>
        <div class="attachment-grid"><div class="operation-form"><h3>{{ $t("关联已有运行证据") }}</h3><label>{{ $t("目标任务") }}<select v-model="selectedTaskId" :disabled="loading || !!busy || status === null" @change="loadTask()"><option value="">{{ $t("请选择任务") }}</option><option v-for="task in visibleBudgets" :key="task.task_id" :value="task.task_id">{{ task.title }} · {{ projectName(task.project_id) }}</option></select></label><p v-if="taskReading" class="support-copy" role="status">{{ $t("正在读取任务和证据关联…") }}</p><p v-if="taskErrors.length" class="unknown-warning">{{ taskErrors.map(uiText).join(' · ') }}</p><label>{{ $t("原控制器中已结束的运行") }}<select v-model="externalRunId" :disabled="!canWrite || !observation || observing"><option value="">{{ $t("先读取原控制器状态，再选择运行") }}</option><option v-for="run in completedExternalRuns" :key="run.id" :value="run.id">{{ run.id }} · {{ run.stage || run.controlJobId }} · {{ run.status }} {{ $t("· 退出码") }} {{ run.exitCode }}</option></select></label><label>{{ $t("本任务交付版本（可选）") }}<select v-model="deliveryId" :disabled="!canWrite || !selectedTask || taskReading"><option value="">{{ $t("仅绑定当前任务目标和计划") }}</option><option v-for="delivery in taskEngineering?.deliveries || []" :key="delivery.delivery_id" :value="delivery.delivery_id">{{ delivery.delivery_id }}</option></select></label><p v-if="selectedTask" class="support-copy">{{ $t("记录版本") }} {{ selectedTask.version }} · {{ selectedTask.status === 'completed' ? $t("任务已归档，不能新增关联。") : $t("关联时固定当前目标、计划及所选交付。") }}</p><p v-if="selectedTask && selectedConnection && selectedTask.project_id !== selectedConnection.project_id" class="unknown-warning">{{ $t("所选任务与连接不属于同一项目，不能关联。") }}</p><button type="button" class="btn-tech" :disabled="!canAttach" @click="submitAttach">{{ $t("核验清单并关联已有运行") }}</button><p class="support-copy">{{ $t("只复制并核验原运行已登记的证据。缺少完成清单、文件或匹配哈希时，关联会被拒绝。") }}</p></div>
          <div class="linked-records"><h3>{{ $t("本任务的来源关联") }}</h3><article v-for="link in taskLinks || []" :key="link.link_id" class="linked-record"><div class="linked-heading"><strong>{{ link.external_run_id }}</strong><span class="mono-label">{{ $t("EXTERNAL / 未作工程验收") }}</span></div><p class="path-text">{{ link.link_id }}</p><p class="support-copy">{{ link.external_run?.stage }} · {{ link.external_declaration?.status || link.external_run?.status || $t("原结论未记录") }}</p><p class="support-copy">{{ $t("证据 {count} 项 · 发布未授权", { count: link.artifacts?.length ?? '—' }) }}</p><button type="button" class="text-link" :disabled="!!busy || verifyingLinkId === link.link_id" @click="verifyTaskLink(link)">{{ verifyingLinkId === link.link_id ? $t("正在核验…") : $t("核验本地证据与版本绑定") }}</button><p v-if="linkChecks[link.link_id]" :class="linkChecks[link.link_id].artifact_integrity === 'verified' && linkChecks[link.link_id].binding_current === true ? 'operation-notice' : 'unknown-warning'">{{ linkCheckLabel(linkChecks[link.link_id]) }}</p><details><summary>{{ $t("查看来源、绑定和证据清单") }}</summary><pre class="raw-record">{{ JSON.stringify({ link, verification: linkChecks[link.link_id] || null }, null, 2) }}</pre></details></article><p v-if="!taskLinks?.length" class="empty-copy">{{ !selectedTaskId ? $t("选择任务后查看已关联记录。") : taskLinks === null ? $t("关联记录尚未核实。") : $t("本任务尚未关联外部运行。") }}</p></div></div>
      </div>
    </section>
    <details v-if="lastReceipt" class="last-receipt"><summary>{{ $t("查看最近一次人工操作回执") }}</summary><pre class="raw-record">{{ JSON.stringify(lastReceipt, null, 2) }}</pre></details>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { t, getLocale } from '../i18n.js'
import { useRoute } from 'vue-router'
import taskApi from '../taskApi.js'
import engineeringApi from '../engineeringApi.js'
import operationsApi from '../operationsApi.js'
import { taskLink } from '../workspaceOverview.js'
import { displayTime, taskErrorText } from '../taskBoardState.js'

const route = useRoute()
const uiText = value => typeof value === 'function' ? value() : t(value || '')
const status = ref(null), packages = ref(null), projects = ref(null), catalog = ref(null), connections = ref(null)
const loading = ref(false), busy = ref(''), readFailed = ref(true), readErrors = ref([]), error = ref(''), notice = ref('')
const uncertainAction = ref(null), lastReceipt = ref(null), projectFilter = ref('')
const backupReason = ref(''), selectedBackupId = ref(''), backupVerification = ref(null), verifyingBackup = ref(false)
const restoreReason = ref(''), restoreReceipt = ref(null), activationReason = ref('')
const connectionProjectId = ref(''), adapterId = ref(''), selectedConnectionId = ref(''), observation = ref(null), observing = ref(false)
const selectedTaskId = ref(''), selectedTask = ref(null), taskEngineering = ref(null), taskLinks = ref(null), taskErrors = ref([]), taskReading = ref(false)
const externalRunId = ref(''), deliveryId = ref(''), linkChecks = ref({}), verifyingLinkId = ref('')
let alive = true, readGeneration = 0, taskGeneration = 0, observationGeneration = 0, backupGeneration = 0
const queryTaskId = computed(() => typeof route.query.task_id === 'string' && /^task_[a-f0-9]{32}$/.test(route.query.task_id) ? route.query.task_id : '')
const queryWarning = computed(() => route.query.task_id !== undefined && !queryTaskId.value)
const budgetKinds = [{ key: 'discussion', label: '模型讨论累计预算' }, { key: 'engineering', label: '工程阶段累计预算' }]
const visibleBudgets = computed(() => (status.value?.budgets || []).filter(task => !projectFilter.value || task.project_id === projectFilter.value))
const canWrite = computed(() => !loading.value && !busy.value && !readFailed.value && !uncertainAction.value && status.value?.recovery?.writable === true)
const canActivate = computed(() => !loading.value && !busy.value && !readFailed.value && !uncertainAction.value && status.value?.recovery?.state === 'quarantined' && /^[a-f0-9]{64}$/.test(status.value.recovery.manifest_sha256 || ''))
const recoveryLabel = computed(() => t({ original: '原工作空间', quarantined: '恢复副本 · 只读核查', active: '恢复副本 · 已人工启用' }[status.value?.recovery?.state] || '尚未核实'))
const selectedPackage = computed(() => packages.value?.find(item => item.package_id === selectedBackupId.value) || null)
const verifiedPackage = computed(() => selectedPackage.value && backupVerification.value?.verified === true && backupVerification.value.package_id === selectedPackage.value.package_id && backupVerification.value.manifest_sha256 === selectedPackage.value.manifest_sha256 ? selectedPackage.value : null)
const selectedAdapter = computed(() => catalog.value?.find(item => item.adapter_id === adapterId.value) || null)
const selectedConnection = computed(() => connections.value?.find(item => item.connection_id === selectedConnectionId.value) || null)
const connectableProject = computed(() => connections.value === null ? null : projects.value?.find(item => item.project_id === connectionProjectId.value && !connections.value.some(connection => connection.project_id === item.project_id)) || null)
const completedExternalRuns = computed(() => (observation.value?.runs || []).filter(run => run.finishedAt && Number.isInteger(run.exitCode)))
const canAttach = computed(() => canWrite.value && !taskReading.value && selectedTask.value?.status !== 'completed' && selectedTask.value && selectedConnection.value && selectedTask.value.project_id === selectedConnection.value.project_id && completedExternalRuns.value.some(run => run.id === externalRunId.value))
const restoreCommand = computed(() => restoreReceipt.value ? `start_phoenix.bat ${(restoreReceipt.value.launch_arguments || []).map(value => /[\s"]/.test(String(value)) ? '"' + String(value).replaceAll('"', '\\"') + '"' : String(value)).join(' ')}` : '')
const number = value => typeof value === 'number' && Number.isFinite(value) ? value.toLocaleString(getLocale() === 'en' ? 'en-US' : 'zh-CN') : '—'
const seconds = value => typeof value === 'number' && Number.isFinite(value) ? t('{v0} 秒', { v0: value.toLocaleString(getLocale() === 'en' ? 'en-US' : 'zh-CN', { maximumFractionDigits: 2 }) }) : '—'
const budgetExhausted = budget => budget?.exhausted === true || budget?.remaining_runs === 0 || budget?.remaining_seconds === 0
const workerLabel = worker => worker?.available === true ? t('在线{v0}', { v0: t(worker.active_job_id ? ' · 有在途作业' : ' · 等待人工任务') }) : worker?.available === false ? t('离线或尚未核实') : '—'
const projectName = projectId => projects.value?.find(project => project.project_id === projectId)?.name || projectId || t('项目未读取')
const linkCheckLabel = check => t('{v0}；{v1}。该核验不代表工程验收通过。', { v0: t(check.artifact_integrity === 'verified' ? '本地证据哈希匹配' : '本地证据未通过核验'), v1: t(check.binding_current === true ? '目标/计划绑定仍有效' : '版本绑定已变化或未核实') })

const clearBackupVerification = () => { backupGeneration += 1; backupVerification.value = null }
const clearObservation = () => { observationGeneration += 1; observation.value = null; externalRunId.value = '' }
const refreshAll = async () => {
  const generation = ++readGeneration
  loading.value = true
  const sources = [
    { target: status, label: '运行状态', read: () => operationsApi.status(queryTaskId.value), valid: value => value && Array.isArray(value.budgets) && value.recovery && value.workers },
    { target: packages, label: '备份列表', read: () => operationsApi.backups(), valid: Array.isArray },
    { target: projects, label: '项目列表', read: () => taskApi.projects(), valid: Array.isArray },
    { target: catalog, label: '研究来源', read: () => operationsApi.projectCatalog(), valid: Array.isArray },
    { target: connections, label: '研究连接', read: () => operationsApi.connections(), valid: Array.isArray },
  ]
  const results = await Promise.allSettled(sources.map(source => Promise.resolve().then(source.read)))
  if (!alive || generation !== readGeneration) return
  const failures = []
  results.forEach((result, index) => {
    const source = sources[index]
    if (result.status === 'fulfilled' && source.valid(result.value)) source.target.value = result.value
    else { source.target.value = null; failures.push(() => t('{source}：{result}', { source: t(source.label), result: t(result.status === 'fulfilled' ? '返回格式无法识别' : '读取失败') })) }
  })
  readErrors.value = failures
  readFailed.value = status.value === null
  if (selectedBackupId.value && !selectedPackage.value) { selectedBackupId.value = ''; clearBackupVerification() }
  if (selectedConnectionId.value && !selectedConnection.value) { selectedConnectionId.value = ''; clearObservation() }
  if (!selectedTaskId.value && queryTaskId.value) selectedTaskId.value = queryTaskId.value
  loading.value = false
  if (selectedTaskId.value) await loadTask()
}

const loadTask = async () => {
  const taskId = selectedTaskId.value, generation = ++taskGeneration
  selectedTask.value = null; taskEngineering.value = null; taskLinks.value = null; taskErrors.value = []; deliveryId.value = ''; linkChecks.value = {}
  if (!taskId) { taskReading.value = false; return }
  taskReading.value = true
  const sources = [
    { target: selectedTask, label: '任务记录', read: () => taskApi.task(taskId), valid: value => value?.task_id === taskId && Number.isInteger(value.version) },
    { target: taskLinks, label: '来源关联', read: () => operationsApi.taskLinks(taskId), valid: Array.isArray },
    { target: taskEngineering, label: '交付列表', read: () => engineeringApi.task(taskId), valid: value => value?.task_id === taskId && Array.isArray(value.deliveries) },
  ]
  const results = await Promise.allSettled(sources.map(source => Promise.resolve().then(source.read)))
  if (!alive || generation !== taskGeneration || selectedTaskId.value !== taskId) return
  results.forEach((result, index) => { const source = sources[index]; if (result.status === 'fulfilled' && source.valid(result.value)) source.target.value = result.value; else taskErrors.value.push(() => t('{v0}尚未核实', { v0: t(source.label) })) })
  taskReading.value = false
}

const verifySelectedBackup = async () => {
  const item = selectedPackage.value
  if (!item || verifyingBackup.value || busy.value) return
  const generation = ++backupGeneration
  verifyingBackup.value = true; backupVerification.value = null; error.value = ''
  try {
    const result = await operationsApi.verifyBackup(item.package_id)
    if (!alive || generation !== backupGeneration || selectedBackupId.value !== item.package_id) return
    if (result?.verified !== true || result.manifest_sha256 !== item.manifest_sha256 || result.package_id !== item.package_id) throw Error('备份核验回执与所选指纹不一致。')
    backupVerification.value = result
  } catch (failure) { if (alive && generation === backupGeneration) error.value = () => t(taskErrorText(failure)) }
  finally { if (alive) verifyingBackup.value = false }
}
const observeSelected = async () => {
  const connectionId = selectedConnectionId.value
  if (!connectionId || observing.value || busy.value) return
  const generation = ++observationGeneration
  observing.value = true; observation.value = null; externalRunId.value = ''; error.value = ''
  try {
    const result = await operationsApi.observeConnection(connectionId)
    if (!alive || generation !== observationGeneration || selectedConnectionId.value !== connectionId) return
    if (result?.connection?.connection_id !== connectionId || !Array.isArray(result.runs) || !Array.isArray(result.jobs)) throw Error('研究控制器的观察回执不完整。')
    observation.value = result
  } catch (failure) { if (alive && generation === observationGeneration) error.value = () => t(taskErrorText(failure)) }
  finally { if (alive) observing.value = false }
}
const verifyTaskLink = async link => {
  if (busy.value || verifyingLinkId.value) return
  const taskId = selectedTaskId.value
  verifyingLinkId.value = link.link_id; error.value = ''
  try {
    const result = await operationsApi.verifyLink(link.link_id)
    if (alive && selectedTaskId.value === taskId && result?.link_id === link.link_id) linkChecks.value = { ...linkChecks.value, [link.link_id]: result }
  } catch (failure) { if (alive) error.value = () => t(taskErrorText(failure)) }
  finally { if (alive) verifyingLinkId.value = '' }
}

const executePending = async pending => {
  if (busy.value) return
  busy.value = pending.label; error.value = ''; notice.value = ''
  try {
    const result = await pending.operation()
    if (!alive) return
    if (!result?.data || typeof result.data !== 'object' || Array.isArray(result.data)) throw Object.assign(Error('服务回执不完整，请刷新核对原操作结果。'), { uncertain: true })
    lastReceipt.value = result; uncertainAction.value = null
    pending.onSuccess?.(result.data)
    notice.value = () => t('{v0}已登记{v1}。后续阶段等待人工触发。', { v0: t(pending.label), v1: result.replayed ? t('（沿用同一次操作）') : '' })
    await refreshAll()
  } catch (failure) {
    if (!alive) return
    error.value = () => t(taskErrorText(failure))
    if (failure.uncertain) uncertainAction.value = pending
    if (failure.status === 409) await refreshAll()
  } finally { if (alive) busy.value = '' }
}
const performWrite = (label, operation, onSuccess, activation = false) => {
  if (activation ? !canActivate.value : !canWrite.value) return
  const key = crypto.randomUUID()
  return executePending({ label, key, operation: () => operation({ idempotencyKey: key }), onSuccess })
}
const retryUncertain = () => { if (uncertainAction.value && !loading.value && !readFailed.value && !busy.value) return executePending(uncertainAction.value) }
const requireReceipt = (condition, message) => { if (!condition) throw Object.assign(Error(message), { uncertain: true }) }
const submitBackup = () => {
  const reason = backupReason.value.trim()
  if (!reason || packages.value === null) return
  return performWrite('创建一致性备份', options => operationsApi.createBackup(reason, options), data => { requireReceipt(data.package?.package_id && /^[a-f0-9]{64}$/.test(data.package.manifest_sha256 || ''), '备份回执缺少编号或固定指纹，请刷新核对。'); selectedBackupId.value = data.package.package_id; backupReason.value = ''; clearBackupVerification() })
}
const submitRestore = () => {
  const selected = verifiedPackage.value, reason = restoreReason.value.trim()
  if (!selected || !reason) return
  const data = { manifest_sha256: selected.manifest_sha256, reason }
  return performWrite('恢复到新目录', options => operationsApi.restoreBackup(selected.package_id, data, options), result => { requireReceipt(typeof result.target_root === 'string' && result.recovery?.state === 'quarantined' && result.recovery.complete === true && result.automatic_replay === false, '恢复回执未确认新目录、只读状态或完整性，请核对原请求。'); restoreReceipt.value = result; restoreReason.value = '' })
}
const submitActivation = () => {
  const reason = activationReason.value.trim(), manifest = status.value?.recovery?.manifest_sha256
  if (!reason || !manifest) return
  return performWrite('启用当前恢复副本', options => operationsApi.activateRecovery({ manifest_sha256: manifest, reason }, options), result => { requireReceipt(result.recovery?.state === 'active' && result.recovery.manifest_sha256 === manifest, '启用回执与当前恢复指纹不一致，请核对原请求。'); activationReason.value = '' }, true)
}
const submitConnect = () => {
  const project = connectableProject.value, source = selectedAdapter.value
  if (!project || source?.available !== true || connections.value === null) return
  const data = { project_id: project.project_id, adapter_id: source.adapter_id, expected_version: project.version }
  return performWrite('登记只读项目连接', options => operationsApi.connectProject(data, options), result => { requireReceipt(result.connection?.connection_id && result.connection.project_id === data.project_id && result.connection.can_execute === false, '项目连接回执不完整或执行权未核清，请刷新核对。'); selectedConnectionId.value = result.connection.connection_id; clearObservation() })
}
const submitConnectionRefresh = () => {
  const connection = selectedConnection.value
  if (!connection) return
  const data = { expected_version: connection.version }
  return performWrite('人工重登记研究来源版本', options => operationsApi.refreshConnection(connection.connection_id, data, options), result => { requireReceipt(result.connection?.connection_id === connection.connection_id && result.connection.can_execute === false, '来源版本回执不一致，请刷新核对。'); clearObservation() })
}
const submitAttach = () => {
  if (!canAttach.value) return
  const connectionId = selectedConnection.value.connection_id
  const data = { task_id: selectedTask.value.task_id, external_run_id: externalRunId.value, delivery_id: deliveryId.value || null, expected_version: selectedTask.value.version }
  return performWrite('关联已有运行证据', options => operationsApi.attachRun(connectionId, data, options), result => { requireReceipt(result.link?.task_id === data.task_id && result.link.external_run_id === data.external_run_id && result.link.engineering_result === 'unverified' && result.link.release_authorized === false, '来源关联回执缺少匹配身份或结果边界，请核对原请求。'); externalRunId.value = '' })
}
watch(() => route.query.task_id, () => { selectedTaskId.value = ''; projectFilter.value = ''; refreshAll() })
watch(projectFilter, () => { if (selectedTaskId.value && !visibleBudgets.value.some(task => task.task_id === selectedTaskId.value)) { selectedTaskId.value = ''; loadTask() } })
onMounted(refreshAll)
onUnmounted(() => { alive = false; readGeneration += 1; taskGeneration += 1; observationGeneration += 1; backupGeneration += 1 })
</script>

<style scoped>
.operations-page{display:grid;gap:24px}.operations-page>.page-heading{margin-bottom:4px}.operation-section{min-width:0}.operation-heading{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:24px 26px;border-bottom:1px solid var(--panel-border)}.operation-heading h2{font-size:23px;font-weight:550;letter-spacing:-.6px;margin:9px 0 0}.mode-label{max-width:100%;overflow-wrap:anywhere;border:1px solid var(--panel-border);padding:6px 9px;font-size:13px;color:var(--ink-soft);white-space:normal}.section-body{padding:25px 26px}.section-body+.section-body{border-top:1px solid var(--panel-border)}.workspace-facts{display:grid;grid-template-columns:1.7fr 1fr 1fr 1fr;gap:22px}.workspace-facts dt,.stacked-facts dt{font-size:14px;color:var(--ink-soft);margin-bottom:8px}.workspace-facts dd{font-size:15px;line-height:1.8}.path-text,.break-anywhere{overflow-wrap:anywhere;word-break:break-word}.path-text{font:13px/1.9 var(--mono)}.support-copy{font-size:14px;line-height:1.9;color:var(--ink-soft);margin:12px 0 16px}.filter-field,.operation-form label{display:flex;flex-direction:column;gap:8px;font-size:15px;color:var(--ink-soft)}.filter-field{max-width:400px;margin:22px 0}.operation-form select,.operation-form textarea,.filter-field select{width:100%;min-width:0}.budget-list{display:grid;gap:18px;margin-top:22px}.budget-task{padding:20px;border:1px solid var(--panel-border);background:#f8f8f3}.budget-task>header{display:flex;align-items:flex-start;justify-content:space-between;gap:18px;margin-bottom:20px}.budget-task h3{font-size:15px;font-weight:550;margin:0 0 9px}.budget-task>header .text-link{white-space:nowrap;font-size:13px}.budget-pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.budget-card{border-top:1px solid var(--panel-border);padding-top:15px}.budget-card-heading{display:flex;flex-wrap:wrap;justify-content:space-between;gap:10px}.budget-card h4{font-size:15px;font-weight:500}.budget-card dl{margin-top:13px;display:grid;gap:9px}.budget-card dl>div{display:flex;flex-wrap:wrap;justify-content:space-between;gap:18px;font-size:14px}.budget-card dt{color:var(--ink-soft)}.budget-card dd{font:13px/1.7 var(--mono);text-align:right}.warning-text{color:var(--warning);font-size:13px}.unknown-warning,.operation-uncertain{border-left:3px solid var(--warning);background:#eee9db;padding:13px 16px;font-size:15px;line-height:1.9;color:#70501e}.unknown-warning{margin:16px 0}.operation-uncertain p{font-size:15px;margin:9px 0}.operation-error{padding:15px 18px;border:1px solid #bc8b7f;color:var(--danger);background:#f4e9e5;font-size:15px;line-height:1.9}.operation-notice{padding:10px 0;font-size:15px;color:var(--success);line-height:1.9}.inline-actions{display:flex;flex-wrap:wrap;gap:10px;margin:16px 0 0}.inline-actions .btn-tech,.operation-form .btn-tech,.operation-form .btn-ignition{font-size:15px}.split-grid,.attachment-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:32px}.split-grid>*+*{border-left:1px solid var(--panel-border);padding-left:32px}.operation-form{min-width:0;display:flex;align-items:flex-start;flex-direction:column;gap:16px}.operation-form h3,.receipt-panel h3,.observation-panel h3,.linked-records>h3{font-size:17px;font-weight:550;letter-spacing:-.3px;margin:0}.operation-form>label{width:100%}.operation-form>.support-copy{margin:0}.stacked-facts{display:grid;gap:14px;width:100%}.stacked-facts dd{font-size:15px;line-height:1.8}.stacked-facts dd.path-text{font-size:13px}.restore-form{width:100%;padding-top:24px;border-top:1px solid var(--panel-border)}.restore-form>label{display:flex;flex-direction:column;gap:8px;font-size:15px}.receipt-panel{background:#eaf0d5;display:grid;gap:16px}.receipt-panel .support-copy{margin:0}.activation-form{max-width:680px;margin-top:24px}.observation-panel{margin-top:30px;padding-top:25px;border-top:1px solid var(--panel-border)}.table-scroll{overflow-x:auto}.table-scroll table{width:100%;min-width:500px;text-align:left;font-size:14px}.table-scroll th{padding:12px 14px;background:#e5e6dd;font:13px var(--mono)}.table-scroll td{padding:14px}.attachment-grid{margin-top:32px;padding-top:28px;border-top:1px solid var(--panel-border)}.linked-records{min-width:0}.linked-record{padding:18px;margin-top:18px;border:1px solid var(--panel-border);background:#f8f8f3}.linked-heading{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;margin-bottom:9px}.linked-heading strong{font:15px var(--mono)}.linked-heading .mono-label{font-size:11px}.linked-record .support-copy{margin:8px 0}.linked-record .text-link{font-size:14px}.raw-record{max-height:360px;overflow:auto;padding:14px;background:#e3e5dc;border:1px solid var(--panel-border);font:13px/1.9 var(--mono);white-space:pre-wrap;overflow-wrap:anywhere;color:var(--ink)}.launch-command{max-height:none}.empty-copy{font-size:15px;color:var(--ink-soft);line-height:1.9;padding:24px 0}.last-receipt{border-top:1px solid var(--panel-border);padding-top:18px;font-size:15px}.operations-page details{width:100%;font-size:14px}.operations-page details>.raw-record{margin-top:12px}
@media(max-width:1000px){.workspace-facts{grid-template-columns:repeat(2,minmax(0,1fr))}.split-grid,.attachment-grid{gap:24px}.split-grid>*+*{padding-left:24px}}
@media(max-width:760px){.split-grid,.attachment-grid,.budget-pair{grid-template-columns:minmax(0,1fr)}.split-grid>*+*{border-left:0;border-top:1px solid var(--panel-border);padding:24px 0 0}.operation-heading,.section-body{padding:22px}.budget-task{padding:17px}.operation-heading{align-items:flex-start;flex-direction:column;gap:13px}.operation-heading h2{font-size:22px}.budget-task>header{flex-direction:column;gap:8px}.budget-pair{gap:20px}.linked-record{padding:15px}}
@media(max-width:450px){.workspace-facts{grid-template-columns:minmax(0,1fr);gap:18px}.operation-heading,.section-body{padding:18px}.budget-card dl>div{gap:12px}.budget-card dt,.budget-card dd{font-size:13px}.mode-label{white-space:normal}.raw-record{padding:11px;font-size:12px}}
</style>
