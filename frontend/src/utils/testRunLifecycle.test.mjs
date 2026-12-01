import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { createTestRunLifecycle, needsCompletionReason, testRunFormPayload, runSummaryText } from './testRunLifecycle.js'

assert.deepEqual(testRunFormPayload({ project_id: 1, iteration_id: 0, name: ' Run ', test_owner_id: 0, remark: 'Notes', status: 'finished', id: 7, creator_id: 5 }), {
  project_id: 1, iteration_id: null, name: 'Run', test_owner_id: null, remark: 'Notes',
})
assert.equal(needsCompletionReason({ not_run: 1 }), true)
assert.equal(needsCompletionReason({ blocked: 1 }), true)
assert.equal(needsCompletionReason({ unavailable: 1 }), true)
assert.equal(needsCompletionReason({ passed: 1, failed: 1, ignored: 1 }), false)
assert.match(runSummaryText({ total: 3, passed: 1, failed: 2 }), /失败 2/)

let writes = [], changes = [], executions = [], fail = false
const detail = { id: 7, status: 'running', result_summary: { total: 2, passed: 1, not_run: 1 } }
const api = {
  fetchRun: async () => ({ data: detail }),
  complete: async (id, payload) => {
    if (fail) throw Error('save failed')
    writes.push({ id, payload }); return { data: { ...detail, status: 'finished' } }
  },
  reopen: async id => ({ data: { id, status: 'running' } }),
}
const state = createTestRunLifecycle(api, { onChanged: run => changes.push(run), onExecute: run => executions.push(run) })
await state.openComplete({ id: 7 })
assert.equal(state.visible.value, true)
assert.equal(state.requiresReason.value, true)
assert.equal(await state.submit(), false, 'must explain incomplete cases')
assert.equal(writes.length, 0)
state.reason.value = '  Accepted risk  '
fail = true
await assert.rejects(state.submit(), /save failed/)
assert.equal(state.visible.value, true)
assert.equal(state.reason.value, '  Accepted risk  ', 'failed requests retain the explanation')
assert.equal(changes.length, 0)
fail = false
await state.submit()
assert.equal(state.visible.value, false)
assert.deepEqual(writes, [{ id: 7, payload: { confirm_incomplete: true, reason: 'Accepted risk' } }])
assert.equal(changes[0].status, 'finished')
assert.equal(executions.length, 0, 'completing does not start a new execution')
await state.reopen({ id: 7 })
assert.equal(changes[1].status, 'running')
assert.equal(executions[0].status, 'running')

const changedSummary = { total: 2, passed: 1, not_run: 1 }
let completionChanged = true, sent
const concurrent = createTestRunLifecycle({ ...api,
  fetchRun: async () => ({ data: { ...detail, result_summary: { total: 1, passed: 1 } } }),
  complete: async (id, payload) => {
    if (completionChanged) throw { response: { data: { detail: { code: 'TEST_RUN_INCOMPLETE', result_summary: changedSummary } } } }
    sent = payload
    return { data: { id, status: 'finished' } }
  },
})
await concurrent.openComplete({ id: 7 })
assert.equal(concurrent.requiresReason.value, false)
await assert.rejects(concurrent.submit())
assert.equal(concurrent.requiresReason.value, true, 'a concurrent addition must refresh required explanation without closing')
assert.deepEqual(concurrent.detail.value.result_summary, changedSummary)
concurrent.reason.value = 'New cases deferred'
completionChanged = false
await concurrent.submit()
assert.equal(sent.confirm_incomplete, true)

let resolve
const gate = new Promise(done => { resolve = done })
const guarded = createTestRunLifecycle({ ...api, complete: async () => { await gate; return { data: { id: 7, status: 'finished' } } } })
detail.result_summary = { total: 1, failed: 1 }
await guarded.openComplete({ id: 7 })
const saving = guarded.submit()
assert.equal(guarded.busy.value, true)
assert.equal(await guarded.submit(), false)
assert.equal(guarded.close(), false)
resolve()
await saving
assert.equal(guarded.busy.value, false)

for (const name of ['TestsView.vue', 'ProjectDetailView.vue']) {
  const source = await readFile(new URL(`../views/${name}`, import.meta.url), 'utf8')
  assert.ok(!source.includes('v-model="runForm.status"'), `${name}: no arbitrary status dropdown`)
  assert.ok(source.includes('testRunFormPayload('), `${name}: use editable fields only`)
  assert.ok(source.includes('<TestRunLifecycleActions'), `${name}: use shared actions`)
  assert.match(source, /row.status !== 'finished'[\s\S]*?选用例/)
}
const detailView = await readFile(new URL('../views/TestRunDetailView.vue', import.meta.url), 'utf8')
assert.ok(detailView.includes('<TestRunLifecycleActions'))
assert.ok(detailView.includes('lifecycle_history'))
console.log('test run lifecycle: editable payload, summary/reason, completion/reopen, failed saves, duplicate guards and shared entry points passed')
