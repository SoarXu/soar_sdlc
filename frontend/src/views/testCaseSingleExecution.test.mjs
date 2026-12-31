import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { reactive, ref } from 'vue'

const bugView = (await readFile(new URL('./BugDetailView.vue', import.meta.url), 'utf8')).replace(/\r\n/g, '\n')

test('Bug verification opens only the permitted row, keeping manual execution and Bug creation', () => {
  const table = bugView.match(/<el-table :data="validationCases"[\s\S]*?<\/el-table>/)?.[0]
  const action = table?.match(/<el-button\b[^>]*@click="aiCase = row"[^>]*>AI 执行<\/el-button>/)?.[0]
  assert.ok(action?.includes('agentEnabled') && action.includes('row.can_execute') && action.includes('row.project_id'))
  assert.ok(table.includes('@click="openCaseExecution(row)">执行</el-button>'))
  assert.ok(table.includes('@click="openCaseBug(row)">提 Bug</el-button>'))
  const drawer = bugView.match(/<AgentExecution\b[^>]*\bauto-open\b[^>]*\/>/)?.[0]
  assert.ok(drawer?.includes(':item="aiCase"') && drawer.includes(':project-id="aiCase.project_id"'))
  assert.ok(drawer.includes('@closed="aiCase = null"') && drawer.includes('@confirmed="refreshValidation"'))
  assert.doesNotMatch(drawer, /selected-cases|:run=|@submitted/)
})

test('Bug verification refreshes only the validation context after confirmation and ignores a late response', async () => {
  const refresh = bugView.match(/async function refreshValidation\(\) \{[\s\S]*?\n\}/)?.[0]
  assert.ok(refresh)
  const bugId = ref(21), validationContext = ref({ items: [] }), requests = []
  let resolve
  const fetchContext = id => { requests.push(id); return new Promise(done => { resolve = done }) }
  const run = new Function('bugId', 'validationContext', 'fetchBugValidationContext', refresh + '\nreturn refreshValidation')(bugId, validationContext, fetchContext)
  const data = { summary: { passed: 1 }, items: [{ id: 29, latest_result: 'passed' }] }
  const pending = run()
  resolve({ data })
  await pending
  assert.deepEqual(validationContext.value, data)
  const late = run()
  bugId.value = 22
  resolve({ data: { items: [] } })
  await late
  assert.deepEqual(validationContext.value, data)
  assert.deepEqual(requests, [21, 21])
})

for (const view of ['TestsView.vue', 'ProjectDetailView.vue']) {
  const source = (await readFile(new URL(`./${view}`, import.meta.url), 'utf8')).replace(/\r\n/g, '\n')
  const submitLogic = source.match(/async function submitCaseExecution\(\) \{[\s\S]*?(?=\n(?:async )?function )/)?.[0]
  const nextLogic = source.match(/async function openNextCaseAfterExecution\([^\n]*\) \{[\s\S]*?\n\}/)?.[0] || ''
  assert.ok(submitLogic, `${view} must expose the single-case save handler`)

  test(view + ': the row AI action targets only that case and keeps multiple selection separate', () => {
    const project = view === 'ProjectDetailView.vue'
    const permission = project ? 'canManageCurrentTestCase' : 'canManageCaseRow(row)'
    const selection = project ? 'selectedProjectTestCases' : 'selectedCaseRows'
    const action = source.match(/<el-button\b[^>]*@click="aiCase = row"[^>]*>AI 执行<\/el-button>/)?.[0]
    assert.ok(action?.includes('agentEnabled') && action.includes(permission))
    assert.ok(source.includes('@click="openCaseExecution(row)">执行</el-button>'))
    const single = source.match(/<AgentExecution\b[^>]*\bauto-open\b[^>]*\/>/)?.[0]
    assert.ok(single?.includes(':item="aiCase"') && single.includes('@closed="aiCase = null"'))
    assert.ok(single.includes(project ? ':project-id="projectId"' : ':project-id="aiCase.project_id"'))
    assert.ok(single.includes(project ? '@confirmed="loadProjectTestCasesPage"' : '@confirmed="loadData"'))
    assert.doesNotMatch(single, /selected-cases|@submitted/)
    assert.ok(source.includes(selection + '.length >= 2') && source.includes(':selected-cases="' + selection + '"'))
  })

  function setup({ caseId = 10, save = async () => {} } = {}) {
    const rows = [{ id: 10 }, { id: 20 }]
    const selectedCase = ref(rows.find(row => row.id === caseId))
    const caseExecutionVisible = ref(true), saving = ref(false)
    const form = reactive({ execute_time: '2026-11-30T14:00:00', steps_result_json: [
      { result: 'failed', actual: 'Failure evidence', actual_html: '<p>Failure evidence</p><img src="data:image/png;base64,AAAA">' }
    ] })
    const submissions = [], opened = [], errors = [], messages = []
    let refreshes = 0
    const dependencies = {
      selectedCase, saving, caseExecutionVisible, caseExecutionForm: form,
      executeTestCase: async (id, payload) => { submissions.push({ id, payload }); await save() },
      loadData: async () => { refreshes += 1 },
      refreshAfterMutation: async () => { refreshes += 1 },
      pagedTestCases: ref(rows), projectTestCases: ref(rows),
      openCaseExecution: async row => { opened.push(row.id); selectedCase.value = row; caseExecutionVisible.value = true },
      ElMessage: { success: message => messages.push(message) },
      showActionError: (error, fallback) => errors.push({ error, fallback })
    }
    const submit = new Function(...Object.keys(dependencies), `${nextLogic}\n${submitLogic}\nreturn submitCaseExecution`)(...Object.values(dependencies))
    return { submit, selectedCase, caseExecutionVisible, saving, form, submissions, opened, errors, messages, refreshes: () => refreshes }
  }

  for (const caseId of [10, 20]) {
    test(`${view}: saving case ${caseId} ends only the selected execution`, async () => {
      const state = setup({ caseId })
      await state.submit()
      assert.equal(state.submissions.length, 1)
      assert.equal(state.submissions[0].id, caseId)
      assert.equal(state.submissions[0].payload.execute_time, state.form.execute_time)
      assert.deepEqual(state.submissions[0].payload.steps_result_json, state.form.steps_result_json)
      assert.equal(state.caseExecutionVisible.value, false, 'close the single-case execution after saving')
      assert.deepEqual(state.opened, [], 'saving one case must never open another case')
      assert.equal(state.selectedCase.value.id, caseId)
      assert.equal(state.refreshes(), 1)
      assert.equal(state.messages.length, 1)
      assert.equal(state.errors.length, 0)
      assert.equal(state.saving.value, false)
    })
  }

  test(`${view}: a pending or failed save preserves the current execution and evidence`, async () => {
    let rejectSave
    const state = setup({ save: () => new Promise((_, reject) => { rejectSave = reject }) })
    const originalEvidence = JSON.stringify(state.form)
    const pending = state.submit()
    assert.equal(state.saving.value, true)
    assert.equal(state.caseExecutionVisible.value, true)
    assert.equal(state.refreshes(), 0)
    const error = new Error('Save failed')
    rejectSave(error)
    await pending
    assert.equal(state.caseExecutionVisible.value, true)
    assert.equal(state.selectedCase.value.id, 10)
    assert.equal(JSON.stringify(state.form), originalEvidence)
    assert.deepEqual(state.opened, [])
    assert.equal(state.refreshes(), 0)
    assert.equal(state.messages.length, 0)
    assert.equal(state.errors[0].error, error)
    assert.equal(state.saving.value, false)
  })
}
