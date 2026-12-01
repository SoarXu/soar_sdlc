import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'

globalThis.window = new JSDOM('<!doctype html><html></html>').window
const { createTestRunExecution } = await import('./useTestRunExecution.js')
const started = [], ended = [], writes = []
let failEnd = false, changed = 0
const api = {
  fetchRun: async id => ({ data: { id, project_id: 1, status: 'running', cases: [1, 2, 3].map(id => ({ id, test_case_id: id, test_case_available: true, result: 'passed' })) } }),
  startSession: async id => { started.push(id); return { data: { id: started.length + 10, case_ids: [1, 2, 3] } } },
  finishSession: async (runId, id) => { if (failEnd) throw new Error('finish unavailable'); ended.push({ runId, id }); return { data: {} } },
  fetchCase: async id => ({ data: { id, project_id: 1, steps_json: [{ step: 'Step', expected: 'Expected' }] } }),
  fetchHistory: async () => ({ data: [] }),
  saveCase: async (id, payload) => { writes.push({ id, payload }); return { data: { id, result: 'passed' } } },
}
const state = createTestRunExecution(api, { onSaved: () => { changed += 1 } })
await state.open({ id: 7 })
assert.deepEqual(started, [7], 'every round must have its own server snapshot')
await state.save()
assert.equal(writes[0].payload.execution_session_id, 11)
failEnd = true
assert.equal(await state.close(), false, 'failed round finalization must keep the dialog available for retry')
assert.equal(state.visible.value, true)
assert.match(state.finishError.value, /结束|记录/)
assert.equal(writes.length, 1)
failEnd = false
assert.equal(await state.close(), true)
assert.deepEqual(ended, [{ runId: 7, id: 11 }])
assert.equal(writes.length, 1, 'retrying round finalization cannot duplicate the case execution')
assert.equal(await state.close(), true)
assert.equal(ended.length, 1, 'closing twice does not write two summaries')
await state.open({ id: 7 })
await state.skip()
await state.save()
await state.skip()
assert.equal(state.complete.value, true)
assert.deepEqual(ended[1], { runId: 7, id: 12 }, 'reaching the end automatically finalizes exactly one round')
assert.equal(writes.length, 2, 'skipping never sends a historical passed result')
assert.ok(changed >= 4, 'finalized summaries must refresh callers as well as case saves')
await state.close()
assert.equal(ended.length, 2)
let fetchCount = 0
const growingRun = createTestRunExecution({
  ...api,
  fetchRun: async id => ({ data: { id, project_id: 1, status: 'running', cases: (++fetchCount === 1 ? [1] : [1, 2, 3]).map(id => ({ id, test_case_id: id, test_case_available: true })) } }),
  startSession: async () => ({ data: { id: 20, case_ids: [1, 2] } }),
})
await growingRun.open({ id: 7 })
await growingRun.save()
assert.equal(growingRun.total.value, 2, 'cases added after the round snapshot must stay outside this round')
assert.equal(growingRun.current.value.test_case_id, 2, 'a case added before the round snapshot must retain its metadata')
assert.equal(growingRun.testCase.value.id, 2, 'the newly added case must be executable')
assert.equal(growingRun.error.value, '')
await growingRun.close()
console.log('execution round sessions, early close, automatic completion, skipped cases, concurrent additions and retry without duplicate executions passed')
