<template>
  <section class="conversation-workspace" aria-labelledby="conversation-title">
    <div class="conversation-heading">
      <div>
        <p class="conversation-eyebrow">/ DISCUSSION <span>Fig. 02</span></p>
        <h3 id="conversation-title" class="conversation-title">{{ $t("角色会话") }}</h3>
        <p class="conversation-intro">{{ $t("各角色独立保存会话。只有点击发送才排队调用模型；本区不自动改代码、运行回测、改变批准目标或宣布工程通过。") }}</p>
      </div>
      <button class="btn-tech conversation-refresh" :disabled="loading || !!busy" :aria-busy="loading" @click="reload"><span class="refresh-symbol" :class="{ 'is-loading': loading }" aria-hidden="true">↻</span> {{ $t("刷新状态") }}</button>
    </div>
    <p class="conversation-worker" :class="snapshot.worker?.available === true ? 'text-blue-700' : 'text-amber-700'" role="status">{{ workerLabel }}</p>
    <p v-if="archived" class="text-sm text-faint">{{ $t("任务已归档，本区仅供查看，不再建立会话或发送消息。") }}</p>
    <p v-if="error" class="text-sm text-red-600" role="alert">{{ uiText(error) }}</p>
    <p v-if="notice" class="text-sm text-blue-700" role="status" aria-live="polite">{{ uiText(notice) }}</p>
    <p v-if="readFailed" class="text-xs text-amber-700">{{ $t("当前状态未核清，写入暂时关闭；已有记录继续保留。") }}</p>
    <div v-if="uncertainAction" class="conversation-alert conversation-alert--warning">
      <p class="text-sm text-amber-700">{{ uiText(uncertainAction.label) }}{{ $t("是否已保存尚不确定。不会自动重试或重新调用模型；可刷新核对，或沿用原操作编号请求原结果。") }}</p>
      <button class="btn-tech px-3 py-1.5 rounded text-sm" :disabled="!!busy || disabled" @click="retryUncertain">{{ $t("原样核对这一次请求") }}</button>
    </div>

    <p v-if="snapshot.jobs.some((job) => unresolvedUnknown(job))" class="conversation-task-warning">{{ $t("此任务有派发结果未知的讨论轮；相关会话需要核查，系统不会自动重派。") }}</p>
    <div class="conversation-roles" role="group" :aria-label="$t(&quot;讨论角色&quot;)">
      <button v-for="item in conversationRoles" :key="item.value" class="btn-tech conversation-role" :class="role === item.value ? 'conversation-selected' : ''" :aria-pressed="role === item.value" :disabled="!!busy" @click="changeRole(item.value)">{{ item.label }}</button>
    </div>
    <div class="conversation-layout">
      <aside class="conversation-sidebar">
    <div class="conversation-settings">
      <label class="text-sm text-soft">{{ $t("该角色的会话记录") }} <select v-model="sessionId" class="conversation-field mt-1" :disabled="!!busy">
          <option value="">{{ $t("尚未建立会话") }}</option>
          <option v-for="session in roleSessions" :key="session.session_id" :value="session.session_id">{{ sessionStateLabel(session.state) }} · {{ session.profile_id }} · {{ shortId(session.session_id) }}</option>
        </select>
      </label>
      <label class="text-sm text-soft">{{ $t("新建或接续时使用的调用方案") }} <select v-model="profileId" class="conversation-field mt-1" :disabled="!writeReady">
          <option value="">{{ $t("请选择方案") }}</option>
          <option v-for="profile in roleProfiles" :key="profile.profile_id" :value="profile.profile_id" :disabled="profile.enabled !== true">{{ profileLabel(profile) }}{{ profile.enabled !== true ? $t("（尚不可用）") : '' }}</option>
        </select>
      </label>
    </div>
    <p v-if="selectedProfile" class="text-xs text-faint">{{ $t("期望模型：") }}{{ selectedProfile.model || $t("未知") }} {{ $t("· 提供方：") }}{{ selectedProfile.provider || $t("未知") }}<span v-if="selectedProfile.blocked_reasons?.length"> · {{ selectedProfile.blocked_reasons.map(reason => $t(reason)).join(' · ') }}</span></p>
    <p v-if="!roleProfiles.length" class="text-xs text-amber-700">{{ $t("此角色暂无配置方案。完成本机工具、鉴权及只读能力核验后再调用；人工记录区仍可使用。") }}</p>
    <button v-if="!currentSession" class="btn-tech px-3 py-2 rounded text-sm" :disabled="!writeReady || selectedProfile?.enabled !== true" @click="createSession">{{ $t("建立该角色会话（暂不调用模型）") }}</button>

    <div class="conversation-jobs">
      <div class="conversation-rail-heading"><h4>{{ $t("运行记录") }}</h4><span>{{ sessionJobs.length.toString().padStart(2, '0') }}</span></div>
      <details v-for="job in sessionJobs" :key="job.job_id" class="conversation-job" :open="unresolvedUnknown(job) || canCancelConversationJob(job) || job.status === 'cancel_requested'">
        <summary class="conversation-job-summary"><strong>{{ conversationStatusLabel(job.status) }}</strong><span>{{ displayTime(job.updated_at || job.created_at) }}</span></summary>
        <div class="conversation-job-body">
        <p v-if="job.status === 'queued' && snapshot.worker?.available !== true" class="text-xs text-amber-700">{{ $t("后台离线或状态未确认；消息已排队，尚未运行。") }}</p>
        <p v-if="job.reason" class="text-xs text-amber-700 whitespace-pre-wrap">{{ job.reason }}</p>
        <p class="text-xs text-faint break-all">{{ job.job_id }} {{ $t("· 是否已派发执行：") }}{{ job.executed === true ? $t("执行器已登记派发") : job.executed === false ? $t("未执行") : $t("未知") }}</p>
        <button v-if="canCancelConversationJob(job)" class="btn-tech px-3 py-1.5 rounded text-xs" :disabled="!writeReady" @click="cancelJob(job)">{{ $t("请求停止本轮") }}</button>
        <p v-if="job.status === 'cancel_requested'" class="text-xs text-amber-700">{{ $t("停止请求已登记，尚不能认定执行已结束。") }}</p>
        <div v-if="unresolvedUnknown(job)" class="space-y-2">
          <p class="text-xs text-amber-700">{{ $t("本轮是否已发出无法确认。请先核查原生进程和记录；不自动重派，也不据此宣称远端已停止。") }}</p>
          <label class="block text-xs text-soft">{{ $t("核查说明") }}<input v-model="resolutionReasons[job.job_id]" class="conversation-field mt-1" :disabled="!writeReady" /></label>
          <button class="btn-tech px-3 py-1.5 rounded text-xs" :disabled="!writeReady || !resolutionReasons[job.job_id]?.trim()" @click="resolveJob(job)">{{ $t("记录核查结果，不再重派此轮") }}</button>
        </div>
        </div>
      </details>
      <p v-if="!sessionJobs.length" class="text-xs text-faint">{{ $t("尚无当前会话的执行记录。") }}</p>
    </div>
      </aside>
      <div class="conversation-main">
    <template v-if="currentSession">
      <div class="conversation-session-meta">
        <p class="text-sm text-soft">{{ sessionStateLabel(currentSession.state) }} · {{ currentSession.profile_id }}</p>
        <p class="text-xs text-faint break-all">{{ modelIdentity(currentSession) }} · {{ nativeSessionLabel(currentSession) }}</p>
        <p v-if="currentSession.replaces_session_id" class="text-xs text-amber-700 break-all">{{ $t("这是依据交接包建立的新会话，替代") }} {{ currentSession.replaces_session_id }}{{ $t("；不声称恢复了原生历史。") }}</p>
        <p v-if="currentSession.handoff_reason" class="text-xs text-faint whitespace-pre-wrap">{{ $t("接续说明：") }}{{ currentSession.handoff_reason }}</p>
      </div>
      <div class="conversation-thread" :aria-label="$t(&quot;当前角色对话记录&quot;)">
        <article v-for="message in sessionMessages" :key="message.message_id" class="conversation-message" :class="message.role === 'assistant' ? 'is-assistant' : 'is-user'">
          <div class="flex flex-wrap justify-between gap-2 text-xs text-faint"><strong>{{ message.role === 'assistant' ? $t("模型回复（非批准决定）") : $t("用户消息") }}</strong><span>{{ displayTime(message.created_at) }}</span></div>
          <p class="text-xs text-faint mt-1">{{ message.status === 'dispatched' && message.delivery_status === 'native_accepted' ? $t("已派发，原生已确认接收") : conversationStatusLabel(message.status) }}</p>
          <p class="text-xs text-faint mt-1">{{ $t("投递记录：") }}{{ messageDeliveryLabel(message.delivery_status) }}</p>
          <pre class="conversation-text mt-2">{{ message.text }}</pre>
        </article>
        <p v-if="!sessionMessages.length" class="text-sm text-faint">{{ $t("此会话尚无消息。建立会话不会自动调用模型。") }}</p>
      </div>
      <form class="conversation-composer" @submit.prevent="sendMessage">
        <label class="block text-sm text-soft">{{ $t("本轮讨论内容") }}<textarea v-model="draft" class="conversation-field mt-1" rows="4" :disabled="!writeReady || !canSend" :placeholder="$t(&quot;追问、讨论方案或解释结果；目标和权限变更仍需单独批准。&quot;)"></textarea></label>
        <div class="flex flex-wrap items-center gap-3"><button class="btn-ignition px-4 py-2 rounded text-sm" :disabled="!writeReady || !canSend || !draft.trim()">{{ busy === '发送讨论' ? $t("正在登记…") : $t("发送讨论并排队") }}</button><span class="text-xs text-faint">{{ $t("正在运行时，后续消息等待本轮结束；不假装已进入模型当前轮。") }}</span></div>
      </form>
      <details class="conversation-recovery">
        <summary class="text-sm text-blue-700 cursor-pointer">{{ $t("会话丢失或需要更换方案：依据交接包新建") }}</summary>
        <p class="text-xs text-faint">{{ $t("保留旧会话与未知结果。新会话从当前任务工作包接手；不是盲目恢复或重新执行旧轮。") }}</p>
        <label class="block text-sm text-soft">{{ $t("核查与接续说明") }}<textarea v-model="recoveryReason" class="conversation-field mt-1" rows="2" :disabled="!writeReady"></textarea></label>
        <button class="btn-tech px-3 py-2 rounded text-sm" :disabled="!writeReady || !recoveryReason.trim() || selectedProfile?.enabled !== true || currentSession.state === 'replaced'" @click="recoverSession">{{ $t("依据交接包建立新会话") }}</button>
      </details>
    </template>

      <div v-else class="conversation-empty">
        <span class="conversation-empty-mark" aria-hidden="true">[ &nbsp; ]</span>
        <p class="conversation-eyebrow">READY WHEN YOU ARE</p>
        <h4>{{ $t("把讨论留在任务里。") }}</h4>
        <p>{{ $t("选择角色和调用方案，建立会话后再发送。创建会话只保存记录，不会自动调用模型。") }}</p>
      </div>
      </div>
    </div>
    <p class="conversation-budget">{{ $t("任务累计限额：已登记") }} {{ snapshot.budget?.runs_used ?? $t("未知") }} / {{ snapshot.budget?.max_runs ?? $t("未知") }} {{ $t("轮；剩余") }} {{ snapshot.budget?.remaining_seconds ?? $t("未知") }} {{ $t("秒。额度和实际费用以可获得的工具记录为准。") }}</p>
    <div class="conversation-evidence">
    <details>
      <summary class="text-sm text-blue-700 cursor-pointer">{{ $t("导出包含模型讨论的会话交接") }}</summary>
      <p class="text-xs text-faint mt-2">{{ $t("导出当前目标、计划与会话记录的快照。导出不会恢复原生会话，不会自动续发消息，也不能回写覆盖批准内容。") }}</p>
      <button class="btn-tech px-3 py-1.5 rounded text-sm mt-2" :disabled="loading || !!busy" @click="prepareHandoff">{{ $t("生成只读交接预览") }}</button>
      <template v-if="handoff">
        <p class="text-xs text-faint mt-2">{{ $t("任务记录版本") }} {{ handoff.task_version }} · {{ displayTime(handoff.generated_at) }}</p>
        <div class="flex flex-wrap gap-3 mt-2 text-sm"><a class="text-blue-700 underline" :href="handoffMarkdownUrl" :download="`CONVERSATION_HANDOFF_${taskId}.md`">{{ $t("下载 Markdown") }}</a><a class="text-blue-700 underline" :href="handoffJsonUrl" :download="`CONVERSATION_HANDOFF_${taskId}.json`">{{ $t("下载 JSON") }}</a></div>
        <pre class="conversation-text mt-2">{{ handoff.markdown }}</pre>
      </template>
    </details>
    <details v-if="events.length">
      <summary class="text-sm text-blue-700 cursor-pointer">{{ $t("最近事件与原生接收记录") }}</summary>
      <article v-for="event in events.slice(-20)" :key="event.seq" class="conversation-record mt-2"><p class="text-xs text-faint">#{{ event.seq }} · {{ event.event_type }} · {{ displayTime(event.created_at) }}</p><pre class="conversation-text mt-1">{{ JSON.stringify(event.payload, null, 2) }}</pre></article>
    </details>
    </div>
  </section>
</template>

<script setup>
import { t } from '../i18n.js'
import { uiText } from '../taskBoardState.js'

import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import conversationApi from '../conversationApi.js'
import { conversationCanSend, conversationRoles, conversationStatusLabel, canCancelConversationJob,
  mergeConversationEvents, modelIdentity, nativeSessionLabel, profileLabel, sessionStateLabel,
  unresolvedUnknown, validConversationSnapshot } from '../conversationState.js'
import { displayTime, taskErrorText } from '../taskBoardState.js'

const props = defineProps({ taskId: { type: String, required: true }, taskVersion: { type: Number, default: 0 }, archived: Boolean, disabled: Boolean })
const emit = defineEmits(['updated'])
const snapshot = ref({ sessions: [], messages: [], jobs: [], worker: {}, budget: {} })
const profiles = ref([])
const role = ref('planner')
const sessionId = ref('')
const profileId = ref('')
const draft = ref('')
const recoveryReason = ref('')
const resolutionReasons = ref({})
const events = ref([])
const cursor = ref(0)
const loading = ref(false)
const busy = ref('')
const error = ref('')
const notice = ref('')
const readFailed = ref(true)
const uncertainAction = ref(null)
const handoff = ref(null)
const handoffMarkdownUrl = ref('')
const handoffJsonUrl = ref('')
let live = true
let generation = 0
let timer = null
let reading = null

const roleSessions = computed(() => snapshot.value.sessions.filter((session) => session.role === role.value))
const currentSession = computed(() => roleSessions.value.find((session) => session.session_id === sessionId.value) || null)
const roleProfiles = computed(() => profiles.value.filter((profile) => !Array.isArray(profile.roles) || profile.roles.includes(role.value)))
const selectedProfile = computed(() => roleProfiles.value.find((profile) => profile.profile_id === profileId.value))
const sessionMessages = computed(() => snapshot.value.messages.filter((message) => message.session_id === sessionId.value))
const sessionJobs = computed(() => snapshot.value.jobs.filter((job) => job.session_id === sessionId.value).slice().reverse())
const writeReady = computed(() => !props.disabled && !props.archived && !busy.value && !loading.value && !readFailed.value && !uncertainAction.value)
const canSend = computed(() => conversationCanSend(snapshot.value, currentSession.value))
const workerLabel = computed(() => snapshot.value.worker?.available === true ? t("后台在线；只有已确认的事件才代表派发或收到回复。")
  : snapshot.value.worker?.available === false ? t("后台离线；可保存排队请求，恢复前不会显示为已运行。") : t("后台状态未知；以执行记录为准。"))
const shortId = (value) => typeof value === 'string' ? value.slice(-8) : t("未知")
const messageDeliveryLabel = (status) => ({
  queued: t("已排队，尚未派发"), dispatch_intent: t("派发意图已登记，尚未确认发出"),
  sent_unconfirmed: t("已发出，原生接收尚未确认"), native_accepted: t("原生工具已确认接收"),
  response_observed: t("已取得回复；本轮结果以执行状态为准"), dispatch_unknown: t("是否已发出未知，需核查"),
  needs_confirmation: t("需核对当前版本后再决定"), cancelled: t("本轮已取消"),
  blocked: t("本轮已阻塞"), failed: t("本轮失败"),
})[status] || t("未取得明确投递记录")
const clearHandoff = () => {
  if (handoffMarkdownUrl.value) URL.revokeObjectURL(handoffMarkdownUrl.value)
  if (handoffJsonUrl.value) URL.revokeObjectURL(handoffJsonUrl.value)
  handoff.value = null; handoffMarkdownUrl.value = ''; handoffJsonUrl.value = ''
}

const chooseSession = () => {
  if (!roleSessions.value.some((session) => session.session_id === sessionId.value)) {
    const preferred = roleSessions.value.slice().reverse().find((session) => session.state !== 'replaced') || roleSessions.value.at(-1)
    sessionId.value = preferred?.session_id || ''
  }
  if (!roleProfiles.value.some((profile) => profile.profile_id === profileId.value)) {
    profileId.value = currentSession.value?.profile_id || roleProfiles.value.find((profile) => profile.enabled === true)?.profile_id || ''
  }
}
const changeRole = (value) => { role.value = value; sessionId.value = ''; profileId.value = ''; chooseSession() }

const read = async ({ initial = false } = {}) => {
  if (!live || !props.taskId || reading) return
  const turn = generation
  const taskId = props.taskId
  const controller = new AbortController()
  reading = controller
  if (initial) loading.value = true
  try {
    const page = await conversationApi.events(taskId, cursor.value, { signal: controller.signal })
    const state = await conversationApi.task(taskId, { signal: controller.signal })
    if (!live || controller.signal.aborted || turn !== generation || taskId !== props.taskId) return
    if (!validConversationSnapshot(state, taskId)) throw new Error('服务未返回完整的只读会话状态；写入保持关闭。')
    if (snapshot.value.task_id === taskId && state.task_version < snapshot.value.task_version) return
    if (handoff.value && handoff.value.task_version !== state.task_version) clearHandoff()
    snapshot.value = state
    if (Array.isArray(state.profiles)) profiles.value = state.profiles
    else if (!profiles.value.length) {
      const listed = await conversationApi.profiles({ signal: controller.signal })
      if (!Array.isArray(listed)) throw new Error('调用方案列表无法核验；写入保持关闭。')
      profiles.value = listed
    }
    if (!live || controller.signal.aborted || turn !== generation || taskId !== props.taskId) return
    events.value = mergeConversationEvents(events.value, page?.events)
    if (Number.isSafeInteger(page?.next_seq) && page.next_seq >= cursor.value) cursor.value = page.next_seq
    readFailed.value = false
    chooseSession()
    if (state.task_version > props.taskVersion) {
      emit('updated', { taskId, taskVersion: state.task_version })
    }
  } catch (failure) {
    if (live && turn === generation && !controller.signal.aborted) { readFailed.value = true; error.value = () => (taskErrorText(failure)) }
  } finally {
    if (reading === controller) {
      reading = null
      if (live && turn === generation) loading.value = false
    }
  }
}
const reload = async () => { error.value = ''; await read({ initial: true }) }
const refreshAfterWrite = async () => {
  if (reading) { reading.abort(); reading = null }
  await read({ initial: true })
}
const perform = async (label, operation, onSuccess = () => {}) => {
  if (busy.value) return
  busy.value = label; error.value = ''; notice.value = ''
  let saved = false
  try {
    const result = await operation()
    saved = true
    uncertainAction.value = null
    onSuccess(result)
    notice.value = () => (t("{p0}请求已登记{p1}。请以执行状态为准，工程仍未验证。", { p0: uiText(label), p1: result?.replayed ? t('（已识别为同一次操作）') : '' }))
    await refreshAfterWrite()
  } catch (failure) {
    if (!live) return
    error.value = () => (`${saved ? t("请求已受理，但刷新未完成，请勿重复创建。") : ''}${taskErrorText(failure)}`)
    if (failure.uncertain && !saved) uncertainAction.value = { label, operation, onSuccess }
    if (saved || failure.status === 409) await refreshAfterWrite()
  } finally { if (live) busy.value = '' }
}
const command = (label, operation, onSuccess) => {
  if (!writeReady.value) return
  const idempotencyKey = globalThis.crypto.randomUUID()
  perform(label, () => operation({ idempotencyKey }), onSuccess)
}
const createSession = () => {
  const body = { expected_version: snapshot.value.task_version, role: role.value, profile_id: profileId.value }
  const taskId = props.taskId
  command('建立角色会话', (options) => conversationApi.createSession(taskId, body, options), (result) => {
    sessionId.value = result?.data?.session?.session_id || ''
  })
}
const sendMessage = () => {
  if (!canSend.value || !draft.value.trim()) return
  const body = { expected_version: snapshot.value.task_version, session_id: sessionId.value, text: draft.value.trim() }
  const taskId = props.taskId
  command('发送讨论', (options) => conversationApi.send(taskId, body, options), () => { draft.value = '' })
}
const recoverSession = () => {
  const taskId = props.taskId; const previous = sessionId.value
  const body = { expected_version: snapshot.value.task_version, profile_id: profileId.value, reason: recoveryReason.value.trim() }
  command('依据交接包建立新会话', (options) => conversationApi.recover(taskId, previous, body, options), (result) => {
    sessionId.value = result?.data?.session?.session_id || ''; recoveryReason.value = ''
  })
}
const cancelJob = (job) => {
  const body = { expected_version: snapshot.value.task_version, reason: '用户请求停止本轮只读讨论。' }
  command('请求停止', (options) => conversationApi.cancel(job.job_id, body, options))
}
const resolveJob = (job) => {
  const body = { expected_version: snapshot.value.task_version, decision: 'abandon', reason: resolutionReasons.value[job.job_id]?.trim() || '' }
  command('记录未知派发处置', (options) => conversationApi.resolve(job.job_id, body, options))
}
const retryUncertain = () => {
  const pending = uncertainAction.value
  if (!pending || busy.value || props.disabled || props.archived) return
  perform(pending.label, pending.operation, pending.onSuccess)
}
const prepareHandoff = async () => {
  if (busy.value || loading.value) return
  const taskId = props.taskId
  busy.value = '生成交接预览'; error.value = ''
  try {
    const result = await conversationApi.handoff(taskId)
    if (!live || props.taskId !== taskId) return
    if (typeof result?.markdown !== 'string' || !result.markdown.trim()) throw new Error('服务未返回可用的会话交接正文。')
    clearHandoff()
    handoff.value = result
    handoffMarkdownUrl.value = URL.createObjectURL(new Blob([result.markdown], { type: 'text/markdown;charset=utf-8' }))
    handoffJsonUrl.value = URL.createObjectURL(new Blob([JSON.stringify(result, null, 2)], { type: 'application/json;charset=utf-8' }))
  } catch (failure) { if (live) error.value = () => (taskErrorText(failure)) }
  finally { if (live) busy.value = '' }
}
watch(() => props.taskVersion, (version) => { if (version > (snapshot.value.task_version || 0)) read() })
watch(() => props.taskId, () => {
  generation += 1
  reading?.abort(); reading = null
  snapshot.value = { sessions: [], messages: [], jobs: [], worker: {}, budget: {} }
  events.value = []; cursor.value = 0; sessionId.value = ''; profileId.value = ''; draft.value = ''; uncertainAction.value = null
  clearHandoff()
  readFailed.value = true; read({ initial: true })
})
onMounted(() => {
  read({ initial: true })
  timer = setInterval(() => { if (globalThis.document?.visibilityState !== 'hidden') read() }, 2000)
})
onUnmounted(() => { live = false; generation += 1; clearInterval(timer); reading?.abort(); clearHandoff() })
</script>

<style scoped>
.conversation-workspace button { white-space: normal; overflow-wrap: anywhere; }
.conversation-workspace select { max-width: 100%; }
.conversation-workspace { min-width: 0; border: 1px solid var(--panel-border, #c2c4bc); background: var(--paper, #f8f8f4); color: var(--ink, #1e1e1e); animation: conversation-enter 220ms ease-out both; }
.conversation-heading { display: flex; justify-content: space-between; align-items: flex-start; gap: 24px; padding: 28px 28px 22px; }
.conversation-eyebrow { display: flex; gap: 20px; align-items: center; margin: 0 0 12px; font: 14px/1.4 Consolas, 'Courier New', monospace; letter-spacing: .09em; color: var(--ink-faint, #62645e); }
.conversation-eyebrow span { letter-spacing: 0; }
.conversation-title { margin: 0; font-size: clamp(23px, 3vw, 31px); line-height: 1.12; letter-spacing: -.045em; font-weight: 650; }
.conversation-intro { max-width: 640px; margin-top: 12px; font-size: 15px; line-height: 1.75; color: var(--ink-soft, #595b56); }
.conversation-refresh { flex: 0 0 auto; display: inline-flex; gap: 16px; align-items: center; padding: 9px 12px; font-size: 14px; }
.conversation-refresh span { font-size: 17px; transition: transform 180ms ease; }
.conversation-refresh:hover span { transform: rotate(45deg); }
.conversation-workspace > p { margin: 0 28px 12px; font-size: 15px; line-height: 1.65; }
.conversation-worker { padding: 11px 13px; border: 1px solid var(--panel-border, #c2c4bc); font-family: Consolas, monospace; }
.conversation-workspace > p[role='alert'] { padding: 12px 14px; border-left: 3px solid #9f3c34; background: #f4e9e5; color: #8d302a; }
.conversation-workspace > p[role='status']:not(.conversation-worker) { padding: 10px 13px; background: #eeefe9; color: var(--ink, #1e1e1e); }
.conversation-alert, .conversation-task-warning { margin: 12px 28px; padding: 14px; background: #f4eedc; border-left: 3px solid #987026; font-size: 15px; }
.conversation-alert p { margin: 0 0 10px; }
.conversation-workspace > .conversation-task-warning { padding: 12px 14px; margin-bottom: 20px; color: #795719; }
.conversation-roles { display: flex; flex-wrap: wrap; border-top: 1px solid var(--panel-border, #c2c4bc); border-bottom: 1px solid var(--panel-border, #c2c4bc); }
.conversation-role { flex: 1 1 140px; padding: 14px 12px; border: 0; border-right: 1px solid var(--panel-border, #c2c4bc); background: transparent; font-size: 15px; box-shadow: none; }
.conversation-role:last-child { border-right: 0; }
.conversation-role.conversation-selected { color: var(--ink, #1e1e1e); background: var(--accent, #c4e817); outline: 0; }
.conversation-layout { display: flex; flex-wrap: wrap; min-width: 0; }
.conversation-sidebar { flex: 1 1 240px; min-width: 0; padding: 24px 20px; border-right: 1px solid var(--panel-border, #c2c4bc); }
.conversation-workspace :where(p, label, details, summary, article) { min-width: 0; overflow-wrap: anywhere; }
.conversation-main { flex: 3 1 420px; min-width: 0; padding: 24px; }
.conversation-settings { display: grid; gap: 17px; }
.conversation-sidebar label { color: var(--ink, #1e1e1e); font-size: 14px; line-height: 1.6; }
.conversation-sidebar > p { margin-top: 12px; font-size: 14px; line-height: 1.7; overflow-wrap: anywhere; }
.conversation-sidebar > button { width: 100%; margin-top: 14px; font-size: 14px; }
.conversation-field { width: 100%; min-width: 0; padding: 10px 11px; border: 1px solid var(--panel-border, #c2c4bc); border-radius: 0; background: #fff; color: var(--ink, #1e1e1e); font: 15px/1.6 'Segoe UI', Arial, sans-serif; transition: border-color 140ms ease, background 140ms ease; }
.conversation-field:hover:not(:disabled) { border-color: var(--ink-soft, #595b56); }
.conversation-field:focus { outline: 2px solid var(--accent, #c4e817); outline-offset: 1px; border-color: var(--ink, #1e1e1e); }
.conversation-field:disabled { color: #777a73; background: #eeefe9; opacity: .72; }
.conversation-session-meta { padding: 0 0 18px; margin-bottom: 22px; border-bottom: 1px solid var(--panel-border, #c2c4bc); }
.conversation-session-meta p { line-height: 1.65; }
.conversation-session-meta p:first-child { font-size: 15px; font-weight: 600; }
.conversation-session-meta p:nth-child(2) { margin-top: 6px; font: 13px/1.7 Consolas, monospace; }
.conversation-thread { display: grid; gap: 14px; }
.conversation-message { min-width: 0; padding: 17px 18px; border: 1px solid var(--panel-border, #c2c4bc); animation: conversation-enter 180ms ease-out both; }
.conversation-message.is-assistant { background: #fff; border-left: 3px solid var(--ink, #1e1e1e); }
.conversation-message.is-user { background: #eeefe9; }
.conversation-message > div:first-child { gap: 12px; font: 13px/1.6 Consolas, monospace; }
.conversation-message strong { color: var(--ink, #1e1e1e); font-weight: 600; }
.conversation-message > p { font-size: 13px; line-height: 1.5; }
.conversation-text { min-width: 0; max-width: 100%; margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font: 15px/1.8 Consolas, 'Courier New', monospace; max-height: 28rem; overflow: auto; color: var(--ink-soft, #595b56); }
.conversation-message .conversation-text { margin-top: 14px; color: var(--ink, #1e1e1e); }
.conversation-composer { display: grid; gap: 14px; padding-top: 24px; }
.conversation-composer label { font-size: 15px; font-weight: 600; }
.conversation-composer textarea { min-height: 118px; margin-top: 9px; font-weight: 400; }
.conversation-composer button { padding: 11px 18px; font-size: 15px; }
.conversation-composer span { max-width: 390px; font-size: 13px; line-height: 1.6; }
.conversation-recovery { margin-top: 24px; border-top: 1px solid var(--panel-border, #c2c4bc); padding-top: 14px; }
.conversation-recovery > p, .conversation-recovery > label, .conversation-recovery > button { margin-top: 12px; }
.conversation-jobs { margin-top: 28px; }
.conversation-rail-heading { display: flex; justify-content: space-between; align-items: center; padding-bottom: 12px; border-bottom: 1px solid var(--ink, #1e1e1e); }
.conversation-rail-heading h4 { font-size: 15px; font-weight: 600; }
.conversation-rail-heading span { font: 14px Consolas, monospace; }
.conversation-job { border-bottom: 1px solid var(--panel-border, #c2c4bc); }
.conversation-job-summary { padding: 13px 18px 13px 0; display: grid; gap: 5px; }
.conversation-job-summary strong { font-size: 14px; font-weight: 600; }
.conversation-job-summary span { font: 12px/1.5 Consolas, monospace; color: var(--ink-faint, #62645e); }
.conversation-job-body { padding: 0 0 15px; display: grid; gap: 10px; }
.conversation-job-body p { font-size: 13px; line-height: 1.65; }
.conversation-job-body > p:last-of-type { font-family: Consolas, monospace; }
.conversation-job-body button { width: 100%; padding: 8px; font-size: 13px; }
.conversation-job-body input { margin-top: 7px; }
.conversation-sidebar > .conversation-jobs > p { padding-top: 14px; font-size: 14px; }
.conversation-workspace > .conversation-budget { margin: 0; padding: 13px 24px; border-top: 1px solid var(--panel-border, #c2c4bc); font: 13px/1.7 Consolas, monospace; }
.conversation-evidence { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr)); border-top: 1px solid var(--panel-border, #c2c4bc); }
.conversation-evidence > details { min-width: 0; padding: 18px 24px; border-right: 1px solid var(--panel-border, #c2c4bc); }
.conversation-evidence > details:last-child { border-right: 0; }
.conversation-evidence details > p { margin-top: 10px; line-height: 1.7; }
.conversation-evidence .conversation-text { margin-top: 14px; padding: 12px; border: 1px solid var(--panel-border, #c2c4bc); background: #fff; }
.conversation-evidence .conversation-record { padding: 12px 0; border-bottom: 1px solid var(--panel-border, #c2c4bc); }
.conversation-workspace summary { position: relative; list-style: none; cursor: pointer; color: var(--ink, #1e1e1e); font-size: 14px; line-height: 1.6; }
.conversation-workspace summary::-webkit-details-marker { display: none; }
.conversation-workspace summary::after { content: '+'; position: absolute; right: 0; top: 0; font: 17px/1.3 Consolas, monospace; }
.conversation-workspace details[open] > summary::after { content: '−'; }
.conversation-workspace details[open] > :not(summary) { animation: conversation-enter 160ms ease-out; }
.conversation-workspace summary:focus-visible, .conversation-workspace button:focus-visible, .conversation-workspace a:focus-visible { outline: 2px solid var(--ink, #1e1e1e); outline-offset: 3px; }
.conversation-workspace a { color: var(--ink, #1e1e1e); text-underline-offset: 3px; }
.conversation-workspace a:hover { background: var(--accent, #c4e817); }
.conversation-workspace .text-amber-700 { color: #85601b; }
.conversation-workspace .text-red-600 { color: #9f3c34; }
.conversation-empty { min-height: 360px; display: flex; align-items: flex-start; justify-content: center; flex-direction: column; padding: 22px 28px; background-image: linear-gradient(var(--panel-border, #c2c4bc) 1px, transparent 1px); background-size: 100% 42px; }
.conversation-empty-mark { display: inline-block; padding: 8px 12px; margin-bottom: 28px; background: var(--accent, #c4e817); font: 25px Consolas, monospace; }
.conversation-empty h4 { max-width: 360px; margin: 0 0 12px; font-size: clamp(24px, 4vw, 36px); letter-spacing: -.05em; font-weight: 650; }
.conversation-empty > p:last-child { max-width: 380px; font-size: 15px; line-height: 1.8; color: var(--ink-soft, #595b56); }
@keyframes conversation-enter { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: translateY(0); } }
@media (max-width: 780px) { .conversation-heading { padding: 22px 18px 16px; gap: 14px; } .conversation-workspace > p { margin-left: 18px; margin-right: 18px; } .conversation-sidebar { flex-basis: 100%; max-width: none; border-right: 0; border-bottom: 1px solid var(--panel-border, #c2c4bc); padding: 18px; } .conversation-main { padding: 20px 18px; } .conversation-jobs { margin-top: 20px; } .conversation-empty { min-height: 260px; padding: 16px; } .conversation-alert { margin-left: 18px; margin-right: 18px; } }
@media (prefers-reduced-motion: reduce) { .conversation-workspace, .conversation-workspace *, .conversation-workspace *::after { animation: none !important; transition: none !important; } }
</style>
