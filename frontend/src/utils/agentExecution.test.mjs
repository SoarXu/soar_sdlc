import test from 'node:test'
import assert from 'node:assert/strict'
import { initialRoutes, libraryRoutes, setNode, routeProblem, payloadFor, resultText, environmentResults } from './agentExecution.js'

const nodes = [{ id: 1, online: true }, { id: 2, online: false }]
const accounts = [{ id: 7, node_id: 1 }]
const cases = [{ case_id: 11, title: '查询' }, { case_id: 12, title: '通知' }]

test('one environment can be preselected, multiple systems require an explicit choice', () => {
  assert.equal(initialRoutes(cases, nodes.slice(0, 1), [])[0].node_id, 1)
  const rows = initialRoutes(cases, nodes, [{ case_id: 12, node_id: 1, account_id: 7 }])
  assert.equal(rows[0].node_id, null)
  assert.equal(rows[1].account_id, 7)
  assert.equal(routeProblem(rows[1], nodes, accounts), '')
  setNode(rows[1], 2)
  assert.equal(rows[1].account_id, null)
  assert.match(routeProblem(rows[1], nodes, accounts), /不可用/)
})

test('stale environments and accounts never silently fall back to another login', () => {
  const rows = initialRoutes(cases, nodes, [{ case_id: 11, node_id: 9 }, { case_id: 12, node_id: 1, account_id: 8 }])
  assert.match(routeProblem(rows[0], nodes, accounts), /环境/)
  assert.match(routeProblem(rows[1], nodes, accounts), /账号/)
  assert.match(routeProblem({ node_id: 1, account_id: 7 }, nodes, [{ id: 7, node_id: 2 }]), /账号/)
})

test('library selection is prechecked in its original order with only the matching project defaults', () => {
  const selection = [{ id: 12, title: '会议' }, { id: 11, title: '档案' }, { id: 13, title: '报表' }]
  const projects = [
    { id: 1, case_ids: [11], nodes, accounts, preferences: [{ case_id: 11, node_id: 1, account_id: 7 }] },
    { id: 2, case_ids: [12], nodes: [{ id: 3, online: true }], accounts: [], preferences: [] },
    { id: 3, case_ids: [13], nodes: [], accounts: [], preferences: [] },
  ]
  const rows = libraryRoutes(selection, projects)
  assert.deepEqual(rows.map(r => [r.case_id, r.project_id, r.node_id, r.account_id, r.selected]), [
    [12, 2, 3, null, true], [11, 1, 1, 7, true], [13, 3, null, null, true],
  ])
  assert.match(routeProblem(rows[2], [], []), /未配置测试环境/)
  assert.equal(selection[0].selected, undefined)
})

test('one request keeps exactly the chosen cases and their own routes', () => {
  const rows = initialRoutes(cases, nodes, [{ case_id: 11, node_id: 1, account_id: 7 }, { case_id: 12, node_id: 2 }])
  assert.deepEqual(payloadFor(rows, 53, 'headless', false), {
    run_id: 53, mode: 'headless', remember: false, case_ids: [11, 12],
    routes: [{ case_id: 11, node_id: 1, account_id: 7 }, { case_id: 12, node_id: 2, account_id: null }],
  })
  assert.deepEqual(payloadFor(rows.slice(1), 53, 'headed', true).case_ids, [12])
})

test('review is distinct from confirmed failure', () => {
  const text = resultText({ passed: 1, review: 1, blocked: 1, cancelled: 0 })
  assert.match(text, /通过 1.*需复核 1.*阻塞 1/)
  assert.doesNotMatch(text, /失败|取消/)
})

test('environment summaries keep same-name systems separate', () => {
  const results = environmentResults([
    { node_id: 1, node_name: 'QA', state: 'review' },
    { node_id: 1, node_name: 'QA', state: 'passed' },
    { node_id: 2, node_name: 'QA', state: 'blocked' },
  ])
  assert.equal(results.length, 2)
  assert.equal(results[0].text, 'AI 通过 1 · 需复核 1')
  assert.equal(results[1].text, '执行阻塞 1')
  assert.notEqual(results[0].name, results[1].name)
})
