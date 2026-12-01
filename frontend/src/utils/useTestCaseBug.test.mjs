import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'

globalThis.window = new JSDOM('<!doctype html><html><body></body></html>').window
const { canCreateExecutionBug, selectBugExecution, createTestCaseBug } = await import('./useTestCaseBug.js')
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done }); return { promise, resolve } }
assert.equal(canCreateExecutionBug('failed'), true)
assert.equal(canCreateExecutionBug('blocked'), true)
for (const value of ['passed', 'ignored', 'not_run', null]) assert.equal(canCreateExecutionBug(value), false)
const screenshot = '<img src="data:image/png;base64,AA==">'
const history = [
  { id: 90, test_run_id: 9, test_run_case_id: 900, execute_time: '2026-12-01T12:00:00', result: 'passed' },
  { id: 80, test_run_id: 7, test_run_case_id: 700, execute_time: '2026-12-01T11:00:00', result: 'failed', steps_result_json: [{ step: 'Old step', expected: 'Old expected', result: 'failed', actual: 'Old actual' }] },
  { id: 85, test_run_id: 7, test_run_case_id: 700, execute_time: '2026-12-01T10:00:00', result: 'blocked', steps_result_json: [{ step: '<p>Own step</p>', expected: '<p>Own expected</p>', rich_content: true, result: 'blocked', actual_html: screenshot }] },
]
assert.equal(selectBugExecution(history).id, 90)
assert.equal(selectBugExecution(history, { runId: 7, runCaseId: 700 }).id, 85)
assert.equal(selectBugExecution(history, { runId: 7, runCaseId: 999 }), null)
const writes = [], created = []
let loadError = false, submitError = false, histories = history
let pendingSave = null
const api = {
  fetchCase: async id => {
    if (loadError) throw new Error('Offline')
    return { data: { id, project_id: 1, title: `Case ${id}`, expected_result: 'Current expectation' } }
  },
  fetchHistory: async () => ({ data: histories }),
  createCaseBug: async (id, payload) => { writes.push({ kind: 'case', id, payload }); return { data: { id: 500 } } },
  createRunCaseBug: async (id, payload) => {
    writes.push({ kind: 'run', id, payload })
    if (submitError) throw { response: { data: { detail: '执行记录已更新，请重新打开提交窗口' } } }
    if (pendingSave) await pendingSave.promise
    return { data: { id: 501 } }
  },
}
const dialog = createTestCaseBug(api, { onCreated: bug => created.push(bug) })
const context = { runId: 7, runCaseId: 700, projectId: 1 }
await dialog.open({ id: 3 }, context)
assert.equal(dialog.visible.value, true)
assert.match(dialog.form.actual_result, /data:image\/png;base64,AA==/)
assert.match(dialog.form.reproduce_steps, /Own step/)
assert.equal(dialog.form.expected_result, '<p>Own expected</p>')
assert.equal(dialog.form.title, 'Case 3')
dialog.form.title = '   '
assert.equal(await dialog.submit(), false)
assert.equal(writes.length, 0)
dialog.form.title = ' Run problem '
submitError = true
assert.equal(await dialog.submit(), false)
assert.equal(dialog.visible.value, true)
assert.match(dialog.submitError.value, /执行记录已更新/)
assert.equal(dialog.form.title, ' Run problem ')
submitError = false
pendingSave = deferred()
const save = dialog.submit()
assert.equal(await dialog.submit(), false)
assert.equal(dialog.close(), false)
pendingSave.resolve()
assert.equal(await save, true)
assert.equal(dialog.visible.value, false)
assert.equal(writes.length, 2)
assert.equal(writes[1].kind, 'run')
assert.equal(writes[1].id, 700)
assert.equal(writes[1].payload.execution_id, 85)
assert.equal(writes[1].payload.title, 'Run problem')
assert.equal(created.length, 1)
await dialog.open({ id: 3 })
assert.match(dialog.error.value, /失败或阻塞/)
assert.equal(await dialog.submit(), false)
assert.equal(writes.length, 2)
histories = [history[2]]
await dialog.open({ id: 3 })
assert.equal(await dialog.submit(), true)
assert.equal(writes[2].kind, 'case')
assert.equal(writes[2].payload.execution_id, 85)
loadError = true
await dialog.open({ id: 3 }, context)
assert.ok(dialog.error.value)
assert.equal(await dialog.submit(), false)
loadError = false
await dialog.retry()
assert.equal(dialog.error.value, '')
dialog.close()
assert.equal(dialog.visible.value, false)

// A cancelled or slower opening cannot replace the active case or submit source.
const delayed = deferred()
const racing = createTestCaseBug({ ...api, fetchCase: id => id === 1 ? delayed.promise : api.fetchCase(id) })
const first = racing.open({ id: 1 })
await racing.open({ id: 2 })
delayed.resolve({ data: { id: 1, project_id: 1, title: 'Stale case' } })
await first
assert.equal(racing.form.title, 'Case 2')
const cancelled = deferred()
const closing = createTestCaseBug({ ...api, fetchCase: () => cancelled.promise })
const opening = closing.open({ id: 1 })
closing.close()
cancelled.resolve({ data: { id: 1, project_id: 1, title: 'Cancelled case' } })
await opening
assert.equal(closing.visible.value, false)
assert.equal(await closing.submit(), false)
console.log('Test detail bug dialog: result gates, own-run/global source, screenshots, stale opens, cancellation, retry and duplicate saves passed')
