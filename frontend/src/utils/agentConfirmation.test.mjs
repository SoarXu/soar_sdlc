import test from 'node:test'
import assert from 'node:assert/strict'
import { actualText, canDecide, selectPassing, pendingDecisions, writeDecisions } from './agentConfirmation.js'

const row = (id, state, decision = null) => ({ id, case_id: id + 10, state, decision })
const tasks = [row(1, 'passed'), row(2, 'review'), row(3, 'blocked'), row(4, 'running'),
  row(5, 'queued'), row(6, 'cancelled'), row(7, 'passed', 'failed'), row(8, 'passed')]
const batch = { tasks }

test('render concrete result evidence without leaking structured checks as the only explanation', () => {
  const sample = '结构化预期已由当前页面事实验证：'
  assert.equal(actualText({ actual: sample + '[{"type":"visible","name":"项目详情"}]' }), '页面显示“项目详情”')
  assert.equal(actualText({ actual: '控件定位失败', reason: '核对账号' }), '控件定位失败')
  assert.equal(actualText({ state: 'blocked', reason: '计划被拒绝' }), '计划被拒绝')
  assert.equal(actualText({ state: 'review', actual: sample + '[不完整' }), sample + '[不完整')
})

test('only pending completed rows can be confirmed, including a manual pass for an AI issue', () => {
  for (const result of ['passed', 'failed', 'blocked']) {
    assert.deepEqual(tasks.filter(t => canDecide(t, result)).map(t => t.id), [1, 2, 3, 8])
  }
  assert.equal(canDecide(tasks[0], 'review'), false)
})

test('select AI passes affects only displayed eligible rows without changing manual choices', () => {
  const drafts = { 1: { result: 'failed', note: '人工发现问题' }, 2: { result: 'blocked', note: '其他环境' } }
  const visible = tasks.slice(0, -1)
  assert.deepEqual(selectPassing(visible, {}), { 1: { result: 'passed', note: '' } })
  assert.deepEqual(selectPassing(tasks, drafts), { ...drafts, 8: { result: 'passed', note: '' } })
  assert.equal(drafts[8], undefined)
})

test('a refresh drops stale or forbidden decisions and keeps drafts keyed by task rather than case', () => {
  const drafts = { 1: { result: 'passed', note: '旧原因' }, 2: { result: 'invalid' },
    3: { result: 'blocked', note: '  无权限  ' }, 7: { result: 'failed', note: '过期' } }
  const entries = pendingDecisions(batch, drafts)
  assert.deepEqual(entries.map(({ row, result, note }) => [row.id, result, note]), [[1, 'passed', ''], [3, 'blocked', '无权限']])
  assert.deepEqual(pendingDecisions({ ...batch, run_closed: true }, drafts), [])
  assert.deepEqual(pendingDecisions({ tasks: [{ ...tasks[0], id: 19 }, { ...tasks[2], decision: 'failed' }] }, drafts), [])
})

test('blank failure reasons prevent all writes and invalid decisions cannot reach the API', async () => {
  let calls = 0
  const valid = { row: tasks[0], result: 'passed', note: '' }
  for (const invalid of [{ row: tasks[1], result: 'failed', note: '   ' },
    { row: tasks[3], result: 'passed', note: '' }, valid]) {
    await assert.rejects(() => writeDecisions([valid, invalid], () => { calls++ }))
  }
  assert.equal(calls, 0)
})

test('manual overrides are explicitly identified and preserve review notes', async () => {
  const drafts = { 2: { result: 'passed', note: '已人工验证' }, 3: { result: 'passed', note: '' } }
  const entries = pendingDecisions(batch, drafts)
  const calls = []
  await writeDecisions(entries, async (id, payload) => {
    calls.push(payload)
    return { id, decision: payload.result }
  })
  assert.deepEqual(calls, [{ result: 'passed', note: '已人工验证', manual_override: true },
    { result: 'passed', note: '', manual_override: true }])
  assert.deepEqual(selectPassing(tasks.slice(1, 3), {}), {})
})

test('individual conflicts do not lose other writes or hide automatic Bug results', async () => {
  const entries = pendingDecisions(batch, { 1: { result:'passed' }, 2: { result:'failed', note:'登录失败' },
    3: { result:'blocked' }, 8: { result:'failed', note:'数据错误' } })
  const calls = [], progress = []
  const outcomes = await writeDecisions(entries, async (id, payload) => {
    calls.push([id, payload])
    if (id === 3) throw { response:{ status:409, data:{ detail:'用例已变化' } } }
    return { id, decision: payload.result, bug_id: id === 2 ? 9 : null, bug_error: id === 8 ? '自动提单异常' : null }
  }, count => progress.push(count))
  assert.deepEqual(calls.map(call => call[0]), [1, 2, 3, 8])
  assert.deepEqual(calls[1][1], { result:'failed', note:'登录失败' })
  assert.deepEqual(progress, [1, 2, 3, 4])
  assert.equal(outcomes[2].bug_id, 9)
  assert.equal(outcomes[3].error, '用例已变化')
  assert.equal(outcomes[8].bug_error, '自动提单异常')
})

test('on unknown network outcome stop without replaying or attempting the rest', async () => {
  const entries = pendingDecisions(batch, selectPassing(tasks, {}))
  const attempts = []
  const outcomes = await writeDecisions(entries, async id => { attempts.push(id); throw new Error('timeout') })
  assert.deepEqual(attempts, [1])
  assert.match(outcomes[1].error, /核对/)
  assert.equal(outcomes[8], undefined)
})
