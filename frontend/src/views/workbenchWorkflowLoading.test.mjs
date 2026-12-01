import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

const source = await readFile(new URL('DashboardView.vue', import.meta.url), 'utf8')
const functionSource = source.match(/async function loadWorkflowTransitions\(data\) \{[\s\S]*?\n\}/)?.[0]
assert.ok(functionSource)
const transitions = { value: {} }, warnings = [], failures = []
let rejectRequest = false
const load = new Function('shouldShowWorkflowActions', 'workflowTransitions', 'fetchWorkflowTransitionsBatch', 'ElMessage', 'showActionError', `${functionSource}; return loadWorkflowTransitions`)(
  () => true, transitions,
  async () => {
    if (rejectRequest) throw new Error('Network failure')
    return { data: { items: [
      { object_type: 'bug', id: 11, transitions: [], error: { code: 'INVALID_WORKFLOW', message: '工作流配置异常' } },
      { object_type: 'bug', id: 12, transitions: [{ transition_id: 4, action_name: '提交评审' }] },
    ] } }
  }, { warning: message => warnings.push(message) }, (error, message) => failures.push(message),
)
await load({ items: [{ object_type: 'bug', id: 11 }, { object_type: 'bug', id: 12 }] })
assert.equal(transitions.value['bug:12'][0].action_name, '提交评审')
assert.equal(warnings.length, 1, 'Partial workflow errors must be visible')
assert.match(warnings[0], /工作流/)
rejectRequest = true
await load({ items: [{ object_type: 'bug', id: 12 }] })
assert.deepEqual(transitions.value, {})
assert.equal(failures.length, 1, 'Request failures must not silently hide all actions')
console.log('Workbench workflow loading: partial errors retain healthy actions, warnings and request failure feedback passed')
