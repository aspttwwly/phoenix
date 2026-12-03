import assert from 'node:assert/strict'
import test from 'node:test'
import { engineeringAdapterId, engineeringBlockerLabel, engineeringCanAction } from '../src/engineeringState.js'
import { nextStepLabel, taskErrorText } from '../src/taskBoardState.js'

test('explicit unsupported or unplanned scopes never silently use the synthetic adapter', () => {
  for (const status of ['unsupported', 'not_planned']) {
    const state = { adapter_status: status, selected_adapter_id: null,
      workspace: { adapter_id: 'recoverable_sample_v1' }, allowed_actions: ['prepare_workspace', 'run_tests'], jobs: [] }
    assert.equal(engineeringAdapterId(state), null)
    assert.equal(engineeringCanAction(state, 'prepare_workspace'), false)
    assert.equal(engineeringCanAction(state, 'run_tests'), false)
  }
  assert.equal(engineeringAdapterId({ selected_adapter_id: null }), null)
  assert.equal(engineeringAdapterId({ adapter_status: 'unsupported', selected_adapter_id: 'recoverable_sample_v1' }), null)
})

test('registered adapters and legacy snapshots preserve their existing server-gated behavior', () => {
  const legacy = { allowed_actions: ['prepare_workspace'], jobs: [] }
  assert.equal(engineeringAdapterId(legacy), 'recoverable_sample_v1')
  assert.equal(engineeringCanAction(legacy, 'prepare_workspace'), true)
  for (const id of ['recoverable_sample_v1', 'research_integrity_pilot_v1']) {
    const state = { ...legacy, adapter_status: 'registered', selected_adapter_id: id }
    assert.equal(engineeringAdapterId(state), id)
    assert.equal(engineeringCanAction(state, 'run_tests'), false)
    assert.equal(engineeringCanAction({ ...state, jobs: [{ status: 'state_unknown' }] }, 'prepare_workspace'), false)
  }
})

test('pending and rejected plans suggest the actual approval step without inventing a decision from a board summary', () => {
  const task = { status: 'planning', proposed_plan_revision_id: 'plan_next', plan_revision_id: null,
    plan_revisions: [{ plan_revision_id: 'plan_next', decision: 'pending' }] }
  assert.match(nextStepLabel(task), /已提交.*审批/)
  assert.match(nextStepLabel(task), /不会自动执行/)
  assert.match(nextStepLabel({ ...task, plan_revisions: [{ plan_revision_id: 'plan_next', decision: 'rejected' }] }), /驳回理由/)
  assert.match(nextStepLabel({ ...task, plan_revisions: undefined }), /核对.*审批状态/)
  assert.match(nextStepLabel({ ...task, blocked_reasons: ['goal_changed'] }), /最新目标/)
  assert.equal(nextStepLabel({ ...task, next_step: 'Explicit recorded instruction' }), 'Explicit recorded instruction')
})

test('static capability and budget rejections do not pretend that refreshing resolves them', () => {
  for (const code of ['pilot_scope_required', 'adapter_not_registered', 'backtest_not_applicable', 'engineering_budget_exhausted', 'discussion_budget_exhausted']) {
    const text = taskErrorText({ status: 409, code, message: 'Blocked by registered policy' })
    assert.doesNotMatch(text, /记录版本.*改变|刷新/)
    assert.match(text, code.includes('budget') ? /累计预算/ : code === 'backtest_not_applicable' ? /工程检查/ : /登记.*适配/)
  }
  assert.match(taskErrorText({ status: 409, code: 'version_conflict', message: 'Changed', blockers: ['新计划'] }), /新计划.*刷新.*未自动重试/)
  assert.doesNotMatch(taskErrorText({ status: 409, code: 'unknown_policy', message: 'Unknown policy' }), /版本.*改变/)
})

test('changed engineering approval preserves the old evidence and gives a manual path without pretending to rebuild', () => {
  const notice = engineeringBlockerLabel('approval_binding_changed')
  assert.match(notice, /旧副本和证据.*保留/)
  assert.match(notice, /核查在途执行.*新建任务.*不支持.*原任务重建/)
  assert.doesNotMatch(notice, /刷新|重新批准/)
  const state = { adapter_status: 'registered', selected_adapter_id: 'research_integrity_pilot_v1',
    allowed_actions: [], blocked_reasons: ['approval_binding_changed'], jobs: [] }
  assert.equal(engineeringCanAction(state, 'prepare_workspace'), false)
  assert.equal(engineeringCanAction(state, 'run_tests'), false)
  for (const code of ['approval_binding_changed', 'engineering_binding_changed']) {
    assert.match(taskErrorText({ status: 409, code, message: 'Changed approval' }), /旧副本.*新建任务/)
    assert.doesNotMatch(taskErrorText({ status: 409, code, message: 'Changed approval' }), /刷新/)
  }
})
