import assert from 'node:assert/strict'
import test from 'node:test'
import { loadWorkspaceOverview, taskLink, taskStatusLabel } from '../src/workspaceOverview.js'

const fixture = () => ({
  taskApi: {
    projects: async () => [{ project_id: 'prj_fixture', name: 'Project' }],
    request: async (path) => {
      assert.equal(path, '/tasks')
      return [{ task_id: 'task_fixture', project_id: 'prj_fixture', status: 'planning' }]
    },
  },
  api: {
    getSummary: async () => ({ data: { runs: { total_runs: 0, success_rate: null, total_cost_usd: null }, models: [], modes: [] } }),
    listRuns: async (options) => {
      assert.deepEqual(options, { limit: 5 })
      return { data: [{ run_id: 'run_fixture', total_cost_usd: null }] }
    },
  },
})

test('matches bare collaboration arrays and Axios metrics/run response bodies', async () => {
  const result = await loadWorkspaceOverview(fixture())
  assert.equal(result.projects[0].project_id, 'prj_fixture')
  assert.equal(result.tasks[0].task_id, 'task_fixture')
  assert.equal(result.runs[0].run_id, 'run_fixture')
  assert.equal(result.summary.runs.total_runs, 0)
  assert.equal(result.summary.runs.success_rate, null)
  assert.equal(result.summary.runs.total_cost_usd, null)
  assert.deepEqual(result.errors, [])
})

test('a rejected source stays null while successful zero and empty values remain available', async () => {
  const input = fixture()
  input.taskApi.projects = async () => { throw new Error('private-storage-path or provider response') }
  input.taskApi.request = async () => []
  input.api.listRuns = async () => ({ data: [] })
  const result = await loadWorkspaceOverview(input)
  assert.equal(result.projects, null)
  assert.deepEqual(result.tasks, [])
  assert.deepEqual(result.runs, [])
  assert.equal(result.summary.runs.total_runs, 0)
  assert.deepEqual(result.errors, ['项目列表读取失败'])
  assert.ok(!JSON.stringify(result).includes('private-storage-path'))
})

test('all four reads start concurrently, including when one source throws synchronously', async () => {
  let release
  const gate = new Promise((resolve) => { release = resolve })
  const started = []
  const input = {
    taskApi: {
      projects: () => { started.push('projects'); throw new Error('sync failure') },
      request: async () => { started.push('tasks'); await gate; return [] },
    },
    api: {
      getSummary: async () => { started.push('summary'); await gate; return { data: {} } },
      listRuns: async () => { started.push('runs'); await gate; return { data: [] } },
    },
  }
  const pending = loadWorkspaceOverview(input)
  await Promise.resolve()
  assert.deepEqual(started, ['projects', 'tasks', 'summary', 'runs'])
  release()
  const result = await pending
  assert.equal(result.projects, null)
  assert.deepEqual(result.summary, {})
  assert.deepEqual(result.errors, ['项目列表读取失败'])
})

test('malformed successful responses are not silently converted into zero or empty arrays', async () => {
  const input = fixture()
  input.taskApi.projects = async () => ({ data: [] }) // Not the actual collaboration GET contract.
  input.taskApi.request = async () => ({ tasks: [] })
  input.api.getSummary = async () => ({ data: null })
  input.api.listRuns = async () => ({ data: {} })
  const result = await loadWorkspaceOverview(input)
  assert.deepEqual([result.projects, result.tasks, result.summary, result.runs], [null, null, null, null])
  assert.deepEqual(result.errors, ['项目列表返回格式无法识别', '任务列表返回格式无法识别', '运行统计返回格式无法识别', '最近运行返回格式无法识别'])
})

test('unavailable APIs return explicit independent failures without rejecting the overview', async () => {
  const result = await loadWorkspaceOverview()
  assert.deepEqual([result.projects, result.tasks, result.summary, result.runs], [null, null, null, null])
  assert.equal(result.errors.length, 4)
})

test('overview uses only the four read methods and does not acquire a write session or dispatch jobs', async () => {
  const input = fixture()
  const fail = () => { throw new Error('A presentation helper must never write') }
  input.taskApi.session = fail
  input.taskApi.createProject = fail
  input.taskApi.action = fail
  input.api.startRun = fail
  input.api.proposePatch = fail
  const result = await loadWorkspaceOverview(input)
  assert.deepEqual(result.errors, [])
})

test('task links encode identifiers without allowing them to inject query or fragment fields', () => {
  const path = taskLink({ project_id: 'group & team/中文?', task_id: 'task#run=2' })
  assert.equal(path, '/tasks?project_id=group%20%26%20team%2F%E4%B8%AD%E6%96%87%3F&task_id=task%23run%3D2')
  const parsed = new URL(path, 'http://localhost')
  assert.equal(parsed.searchParams.get('project_id'), 'group & team/中文?')
  assert.equal(parsed.searchParams.get('task_id'), 'task#run=2')
  assert.equal(parsed.hash, '')
  assert.equal(parsed.searchParams.size, 2)
})

test('a task without its project still links to its detail, and missing identifiers stay safe', () => {
  assert.equal(taskLink({ task_id: 'task_fixture' }), '/tasks?task_id=task_fixture')
  assert.equal(taskLink({ project_id: 'prj_fixture' }), '/tasks?project_id=prj_fixture')
  assert.equal(taskLink(null), '/tasks')
  assert.equal(taskLink({ project_id: {}, task_id: '  ' }), '/tasks')
})

test('known statuses use Chinese labels while future raw values remain visible', () => {
  assert.equal(taskStatusLabel('planning'), '待规划')
  assert.equal(taskStatusLabel('completed'), '已归档') // An archive is not a claim of engineering acceptance.
  assert.equal(taskStatusLabel('waiting_for_evidence_v2'), 'waiting_for_evidence_v2')
  assert.equal(taskStatusLabel('__proto__'), '__proto__')
  assert.equal(taskStatusLabel(null), '状态未知')
  assert.equal(taskStatusLabel(''), '状态未知')
})
