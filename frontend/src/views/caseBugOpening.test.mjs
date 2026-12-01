import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

for (const view of ['TestsView.vue', 'ProjectDetailView.vue']) {
  const source = await readFile(new URL(view, import.meta.url), 'utf8')
  const functionSource = source.match(/async function openCaseBug\(row\) \{[\s\S]*?\n\}/)?.[0]
  assert.ok(functionSource, `${view} has the case Bug opening handler`)
  const visible = { value: false }, bugSource = { value: null }, form = {}, errors = []
  let fail = true
  const apiError = new Error('History unavailable')
  const open = new Function('canCreateBugFromCase', 'bugSourceCase', 'fetchTestCaseExecutions', 'caseBugForm', 'DEFAULT_BUG_TYPE_KEY', 'buildReproduceText', 'buildActualText', 'caseBugVisible', 'showActionError', `${functionSource}; return openCaseBug`)(
    row => ['failed', 'blocked'].includes(row.last_execute_result), bugSource,
    async () => { if (fail) throw apiError; return { data: [{ id: 45, result: 'failed' }] } },
    form, 'code_issue', () => 'Steps and expectations', () => 'Actual screenshot', visible,
    (error, message) => errors.push({ error, message }),
  )
  const row = { id: 1435, title: 'Failed case', last_execute_result: 'failed' }
  await assert.doesNotReject(() => open(row), `${view} reports loading errors without an unhandled rejection`)
  assert.equal(visible.value, false)
  assert.equal(errors.length, 1)
  assert.equal(errors[0].error, apiError)
  assert.match(errors[0].message, /加载.*失败/)
  fail = false
  await open(row)
  assert.equal(visible.value, true)
  assert.equal(form.title, row.title)
  assert.equal(form.actual_result, 'Actual screenshot')
}
console.log('Case library and project Bug opening: history load failure feedback and retry passed')
