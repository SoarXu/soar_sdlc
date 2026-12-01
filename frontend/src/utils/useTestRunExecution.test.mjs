import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'

const dom = new JSDOM('<!doctype html><html><body></body></html>')
globalThis.window = dom.window
const { createTestRunExecution } = await import('./useTestRunExecution.js')
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done }); return { promise, resolve } }
const selected = [
  { id: 30, test_case_id: 3, test_case_available: true },
  { id: 10, test_case_id: 1, test_case_available: true },
  { id: 20, test_case_id: 2, test_case_available: true },
]
let failSave = false, failLoad = false, saved = 0
const writes = []
const api = {
  startSession: async () => ({ data: { id: 901, case_ids: selected.map(item => item.id).sort((a, b) => a - b) } }),
  finishSession: async () => ({ data: {} }),
  fetchRun: async id => ({ data: { id, project_id: 19418, name: 'Regression', cases: selected } }),
  fetchCase: async id => {
    if (failLoad && id === 2) throw new Error('load failed')
    return { data: { id, project_id: 19418, title: `Case ${id}`, precondition: '<p>Signed in</p>', steps_json: [
      { step: `Step ${id} A`, expected: 'Expected A' }, { step: `Step ${id} B`, expected: 'Expected B' },
    ] } }
  },
  fetchHistory: async id => ({ data: [{ id: id * 100, result: 'failed' }] }),
  saveCase: async (id, payload) => {
    if (failSave) throw new Error('save failed')
    writes.push({ id, payload }); return { data: { id, result: 'failed' } }
  },
}
const state = createTestRunExecution(api, { onSaved: () => { saved += 1 }, now: () => '2026-11-27T18:00:00' })
await state.open({ id: 952 })
assert.equal(state.currentIndex.value, 0)
assert.equal(state.total.value, 3)
assert.equal(state.testCase.value.id, 1, 'execute in selected association order')
assert.equal(state.form.steps_result_json[0].step, 'Step 1 A')
assert.equal(state.history.value[0].id, 100)
state.form.steps_result_json[0].actual_html = '<p>Evidence</p><img src="data:image/png;base64,AAAA">'
state.form.steps_result_json[0].actual = 'Evidence'
state.form.steps_result_json[0].result = 'failed'
failSave = true
await assert.rejects(state.save(), /save failed/)
assert.equal(state.currentIndex.value, 0)
assert.equal(state.savedCount.value, 0)
assert.ok(state.form.steps_result_json[0].actual_html.includes('base64,AAAA'), 'preserve evidence on failure')
failSave = false
failLoad = true
await state.save()
assert.equal(writes.length, 1)
assert.equal(writes[0].id, 10)
assert.equal(writes[0].payload.execute_time, '2026-11-27T18:00:00')
assert.ok(writes[0].payload.steps_result_json[0].actual_html.includes('base64,AAAA'))
assert.equal(saved, 1)
assert.equal(state.currentIndex.value, 1, 'advance only after the current save succeeds')
assert.equal(state.savedCount.value, 1)
assert.ok(state.error.value, 'a next-case load error must be distinguishable from a save error')
assert.equal(state.testCase.value, null)
assert.equal(state.form.steps_result_json.length, 0, 'never show prior case evidence as the next case')
await state.save()
assert.equal(writes.length, 1, 'cannot resubmit the saved case while next-case loading failed')
failLoad = false
await state.retry()
assert.equal(state.testCase.value.id, 2)
assert.equal(state.form.steps_result_json[0].actual, '')
await state.skip()
assert.equal(state.skippedCount.value, 1)
assert.equal(state.testCase.value.id, 3)
await state.save()
assert.equal(state.complete.value, true)
assert.equal(state.savedCount.value, 2)
assert.equal(state.skippedCount.value, 1)
assert.deepEqual(writes.map(write => write.id), [10, 30])
assert.equal(state.form.steps_result_json.length, 0)
await state.save()
assert.equal(writes.length, 2, 'completion cannot save an extra execution')

const saveGate = deferred()
const guarded = createTestRunExecution({ ...api, saveCase: async () => { await saveGate.promise; return { data: {} } } })
await guarded.open({ id: 952 })
const pendingSave = guarded.save()
assert.equal(guarded.saving.value, true)
await guarded.save()
assert.equal(await guarded.close(), false, 'cannot close while saving')
saveGate.resolve()
await pendingSave
assert.equal(guarded.savedCount.value, 1, 'double-click does not submit or advance twice')
assert.equal(await guarded.close(), true)
assert.equal(guarded.visible.value, false)

const gate = deferred()
const stale = createTestRunExecution({ ...api, fetchRun: async id => id === 1 ? gate.promise : ({ data: { id, cases: [], project_id: 19418 } }) })
const oldOpen = stale.open({ id: 1 })
await stale.open({ id: 2 })
gate.resolve({ data: { id: 1, cases: selected, project_id: 19418 } })
await oldOpen
assert.equal(stale.run.value.id, 2)
assert.equal(stale.total.value, 0)
assert.equal(stale.testCase.value, null)

const unavailable = createTestRunExecution({ ...api, startSession: async () => ({ data: { id: 902, case_ids: [10] } }), fetchRun: async () => ({ data: { id: 952, cases: [{ id: 10, test_case_id: 1, test_case_available: false }] } }) })
await unavailable.open({ id: 952 })
assert.ok(unavailable.error.value)
await unavailable.skip()
assert.equal(unavailable.complete.value, true)
assert.equal(unavailable.savedCount.value, 0)
assert.equal(unavailable.skippedCount.value, 1)

const finished = createTestRunExecution({ ...api, fetchRun: async () => ({ data: { id: 952, status: 'finished', cases: selected, project_id: 19418 } }) })
await finished.open({ id: 952, status: 'running' })
assert.match(finished.error.value, /已完成/)
assert.equal(finished.testCase.value, null, 'a stale execute button cannot bypass explicit reopening')
assert.equal(finished.total.value, 0)
await state.close()
await state.open({ id: 952 })
assert.equal(state.currentIndex.value, 0, 'every new session starts from the first case')
assert.equal(state.complete.value, false)
console.log('sequential test-run execution order, evidence, progress, save/load failures, skip/completion, stale requests and duplicate-submit guards passed')
