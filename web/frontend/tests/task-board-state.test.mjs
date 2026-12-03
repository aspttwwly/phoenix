import assert from 'node:assert/strict'
import test from 'node:test'
import { createTaskApi, TaskApiError } from '../src/taskApi.js'
import { approvedGoalFromBoard, availableManualActions, blockerLabel, declaredVerdictLabel, displayTime, eventLabel, groupTasks,
  manualReportLabel, nextStepLabel, parseTaskBoardDeepLink, revisionLabel, splitLines, taskErrorText, taskGoalVersionLabel, taskRoleLabel, taskStatusLabel } from '../src/taskBoardState.js'

const jsonResponse = (payload, status = 200) => new Response(JSON.stringify(payload), {
  status, headers: { 'Content-Type': 'application/json' },
})
const mockApi = (handler, options = {}) => {
  const calls = []
  let sequence = 0
  const api = createTaskApi({
    fetchImpl: async (url, init) => { calls.push({ url, ...init }); return handler(url, init, calls) },
    getApiKey: () => '', makeId: () => `operation-${++sequence}`, ...options,
  })
  return { api, calls }
}
const sessionOr = (handler) => (url, init, calls) => url.endsWith('/session')
  ? jsonResponse({ actor_id: 'local_owner', csrf_token: 'test-csrf', execution_available: false })
  : handler(url, init, calls)

test('task board deep links accept only singular generated project and task IDs', () => {
  const projectId = 'prj_d44fe126febd4ebd9d5343de28d17ff3'
  const taskId = 'task_144fcfe85f5146ceb04bdd1a0af0d0fd'
  assert.deepEqual(parseTaskBoardDeepLink({ project_id: projectId, task_id: taskId, action: 'apply_proposal' }), { projectId, taskId })
  assert.deepEqual(parseTaskBoardDeepLink({ task_id: taskId }), { projectId: '', taskId })
  assert.deepEqual(parseTaskBoardDeepLink({ project_id: projectId }), { projectId, taskId: '' })
  assert.deepEqual(parseTaskBoardDeepLink(), { projectId: '', taskId: '' })
  for (const invalid of ['../task', 'task_<script>', 'project?actor=owner', 'x'.repeat(200), null, [projectId, projectId]]) {
    assert.deepEqual(parseTaskBoardDeepLink({ project_id: invalid, task_id: invalid }), { projectId: '', taskId: '' })
  }
})

test('loading a valid deep-link selection only reads its project, task and events', async () => {
  const selection = parseTaskBoardDeepLink({ project_id: 'prj_d44fe126febd4ebd9d5343de28d17ff3', task_id: 'task_144fcfe85f5146ceb04bdd1a0af0d0fd' })
  const { api, calls } = mockApi(() => jsonResponse({}))
  await api.board(selection.projectId)
  await api.task(selection.taskId)
  await api.events(selection.taskId)
  assert.equal(calls.length, 3)
  assert.ok(calls.every((call) => call.method === 'GET' && !call.headers['X-Phoenix-CSRF']))
  assert.match(calls[0].url, /board\?project_id=prj_d44fe126febd4ebd9d5343de28d17ff3$/)
})

test('the board keeps six lifecycle columns and separates unknown states', () => {
  const tasks = [{ task_id: 'a', status: 'planning' }, { task_id: 'b', status: 'completed' }, { task_id: 'c', status: 'RUNNING' }]
  const columns = groupTasks(tasks)
  assert.equal(columns.length, 7)
  assert.equal(columns[0].tasks[0].task_id, 'a')
  assert.equal(columns[5].label, '已归档')
  assert.equal(columns[6].status, 'unknown')
  assert.deepEqual(tasks.map((task) => task.status), ['planning', 'completed', 'RUNNING'])
})

test('administrative completion and a report claiming pass never mean engineering acceptance', () => {
  assert.equal(taskStatusLabel({ status: 'completed', completion_kind: 'negative_research' }), '否定性研究归档')
  assert.equal(taskStatusLabel({ status: 'completed', completion_kind: 'manual_record' }), '人工记录归档')
  assert.match(declaredVerdictLabel('pass'), /自述通过.*未验证/)
  assert.match(manualReportLabel({ verification_status: 'unverified', executed: false }), /工程未验证/)
  assert.match(manualReportLabel({ verification_status: 'verified', executed: true }), /需核查/)
  assert.match(taskStatusLabel({ status: 'success' }), /未知/)
  assert.match(nextStepLabel({ status: 'completed' }), /归档只读/)
  assert.match(nextStepLabel({ status: 'planning', blocked_reasons: ['goal_changed'] }), /重新规划/)
})

test('only known manual actions are offered, never an engineering acceptance action', () => {
  assert.deepEqual(availableManualActions({ allowed_actions: ['begin_manual_work', 'engineering_accept', 'archive', 'run_model'] }), ['begin_manual_work', 'archive'])
  assert.deepEqual(availableManualActions({}), [])
})

test('task cards show human-readable goal versions without inventing a missing revision', () => {
  assert.equal(taskGoalVersionLabel({ goal_revision_id: 'opaque-id', goal_revision: { revision: 3 } }), '目标版本 3')
  assert.equal(taskGoalVersionLabel({ goal_revision_id: 'opaque-id' }), '目标版本未知')
  assert.equal(taskGoalVersionLabel({ goal_revision: { revision: '3' } }), '目标版本未知')
})

test('missing role bindings are explicitly derived from the manual workflow stage', () => {
  for (const [status, role] of [['planning', '规划'], ['ready', '实施'], ['implementing', '实施'], ['review_pending', '复核'], ['acceptance_pending', '验收']]) {
    assert.equal(taskRoleLabel({ status }), `下一角色：${role}（人工，按阶段推导）`)
  }
  assert.equal(taskRoleLabel({ current_role: 'reviewer', status: 'planning' }), '已登记责任角色：复核')
  assert.equal(taskRoleLabel({ status: 'completed' }), '归档只读，无下一执行角色')
  assert.match(taskRoleLabel({ status: 'unknown' }), /未知/)
})

test('the approved goal header requires the approved decision and current server pointer', () => {
  const goal = { goal_revision_id: 'g1', decision: 'approved', revision: 1 }
  const board = { current_project: { current_goal_revision_id: 'g1' }, approved_goal: goal }
  assert.equal(approvedGoalFromBoard(board), goal)
  assert.equal(approvedGoalFromBoard({ ...board, approved_goal: { ...goal, decision: 'pending' } }), null)
  assert.equal(approvedGoalFromBoard({ ...board, current_project: { current_goal_revision_id: 'g2' } }), null)
  assert.equal(approvedGoalFromBoard({ goal_revisions: [goal] }), null)
  assert.equal(revisionLabel({ decision: 'approved' }), '已批准')
  assert.match(revisionLabel({ decision: 'ok' }), /未知/)
})

test('line inputs preserve items and dates use the Shanghai timezone without inventing missing values', () => {
  assert.deepEqual(splitLines(' src/one.py\r\n\n src/two.py '), ['src/one.py', 'src/two.py'])
  assert.equal(displayTime(null), '时间未知')
  assert.equal(displayTime('not-a-date'), '时间未知')
  assert.match(displayTime('2026-10-27T00:00:00Z'), /08:00:00/)
})

test('known blockers and timeline events explain manual provenance without declaring success', () => {
  assert.match(blockerLabel('evidence_unverified'), /不能宣称工程通过/)
  assert.match(blockerLabel('goal_changed'), /重新规划/)
  assert.match(eventLabel('report.imported'), /未验证/)
  assert.match(eventLabel('message.recorded'), /未投递/)
  assert.equal(eventLabel('task.begin_manual_work'), '登记开始人工实施')
  assert.equal(eventLabel('unexpected.event'), 'unexpected.event')
})

test('writes establish a cookie session and send CSRF, idempotency and expected-version contracts', async () => {
  const { api, calls } = mockApi(sessionOr(() => jsonResponse({ data: {}, event_seq: 1 })), { getApiKey: () => 'test-only-key' })
  await api.createPlan('task/one', { expected_version: 4, content: { objective: 'Review' } })
  assert.equal(calls.length, 2)
  assert.equal(calls[0].url, '/api/collaboration/session')
  const write = calls[1]
  assert.equal(write.url, '/api/collaboration/tasks/task%2Fone/plans')
  assert.equal(write.credentials, 'same-origin')
  assert.equal(write.headers['X-Phoenix-CSRF'], 'test-csrf')
  assert.equal(write.headers['Idempotency-Key'], 'operation-1')
  assert.equal(write.headers.Authorization, 'Bearer test-only-key')
  assert.deepEqual(JSON.parse(write.body), { expected_version: 4, content: { objective: 'Review' } })
  assert.equal(Object.hasOwn(JSON.parse(write.body), 'actor'), false)
})

test('GET endpoints do not attach write headers or perform hidden writes', async () => {
  const { api, calls } = mockApi(() => jsonResponse({ tasks: [] }))
  await api.board('project/one')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, '/api/collaboration/board?project_id=project%2Fone')
  assert.equal(calls[0].method, 'GET')
  assert.equal(calls[0].headers['X-Phoenix-CSRF'], undefined)
  assert.equal(calls[0].headers['Idempotency-Key'], undefined)
})

test('a missing CSRF token closes the write path', async () => {
  const { api, calls } = mockApi(() => jsonResponse({ actor_id: 'local_owner' }))
  await assert.rejects(api.createProject({ name: 'one' }), (error) => error.code === 'invalid_session')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].method, 'GET')
})

test('a version conflict is surfaced with blockers and is not automatically retried', async () => {
  const { api, calls } = mockApi(sessionOr(() => jsonResponse({ detail: {
    code: 'version_conflict', message: '版本已变化', blockers: ['计划已更新'], current_version: 7,
  } }, 409)))
  await assert.rejects(api.action('task1', { expected_version: 3, action: 'archive' }), (error) => {
    assert.ok(error instanceof TaskApiError)
    assert.equal(error.currentVersion, 7)
    assert.match(taskErrorText(error), /计划已更新.*未自动重试/)
    return true
  })
  assert.equal(calls.length, 2)
})

test('an uncertain network result preserves the operation key for an explicit identical retry', async () => {
  let attempts = 0
  const { api, calls } = mockApi(sessionOr(() => {
    if (++attempts === 1) throw new TypeError('connection lost')
    return jsonResponse({ data: {}, event_seq: 2, replayed: true })
  }))
  const body = { expected_version: 2, role: 'planner', text: 'A manual note' }
  await assert.rejects(api.message('task1', body), (error) => error.uncertain === true)
  assert.equal(attempts, 1)
  const response = await api.message('task1', body)
  assert.equal(response.replayed, true)
  assert.equal(calls[1].headers['Idempotency-Key'], calls[2].headers['Idempotency-Key'])
  await api.message('task1', body)
  assert.notEqual(calls[2].headers['Idempotency-Key'], calls[3].headers['Idempotency-Key'])
})

test('server errors also retain the same operation key without an automatic retry', async () => {
  let attempts = 0
  const { api, calls } = mockApi(sessionOr(() => ++attempts === 1
    ? jsonResponse({ detail: { code: 'server_error', message: '保存结果待核对' } }, 500)
    : jsonResponse({ data: {}, replayed: true })))
  await assert.rejects(api.createIdea({ text: 'an idea' }), (error) => error.status === 500)
  assert.equal(attempts, 1)
  await api.createIdea({ text: 'an idea' })
  assert.equal(calls[1].headers['Idempotency-Key'], calls[2].headers['Idempotency-Key'])
})

test('HTTP structured errors remain readable and the next user action renews invalid CSRF', async () => {
  let posts = 0
  const { api, calls } = mockApi(sessionOr(() => ++posts === 1
    ? jsonResponse({ detail: { code: 'csrf_failed', message: '请刷新会话' } }, 403)
    : jsonResponse({ data: {} })))
  await assert.rejects(api.createProject({ name: 'one' }), (error) => error.message === '请刷新会话')
  await api.createProject({ name: 'one' })
  assert.equal(calls.filter((call) => call.url.endsWith('/session')).length, 2)
})

test('an unreadable write response is uncertain and never automatically repeated', async () => {
  const { api, calls } = mockApi(sessionOr(() => new Response('<html>error</html>', { status: 200 })))
  await assert.rejects(api.createIdea({ text: 'idea' }), (error) => error.code === 'invalid_response' && error.uncertain)
  assert.equal(calls.length, 2)
})

test('the page API routes stay inside manual collaboration, including explicit inbox promotion', async () => {
  const { api, calls } = mockApi(sessionOr(() => jsonResponse({ data: {} })))
  await api.approve({ subject_type: 'goal', revision_id: 'g1', decision: 'approve', expected_version: 1 })
  await api.importReport('t1', { expected_version: 2, kind: 'review', text: 'Manual report', artifacts: [] })
  await api.promoteIdea('i/1', { project_id: 'p1', expected_version: 1 })
  await api.events('t1', 7)
  await api.handoff('t1')
  assert.deepEqual(calls.slice(1).map((call) => call.url), [
    '/api/collaboration/approvals', '/api/collaboration/tasks/t1/reports/import',
    '/api/collaboration/inbox/i%2F1/promote', '/api/collaboration/tasks/t1/events?after_seq=7',
    '/api/collaboration/tasks/t1/handoff',
  ])
  assert.ok(calls.every((call) => call.url.startsWith('/api/collaboration/')))
})
