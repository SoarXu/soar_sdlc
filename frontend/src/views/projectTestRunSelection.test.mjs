import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { ref, reactive } from 'vue'
import { markAddedRunCaseOptions } from '../utils/testRunSelection.js'

const source = (await readFile(new URL('./ProjectDetailView.vue', import.meta.url), 'utf8')).replace(/\r\n/g, '\n')
const logic = source.match(/async function openRunCaseSelection\(row\) \{[\s\S]*?\n\}\nasync function submitRunCaseSelection\(\) \{[\s\S]*?\n\}/)?.[0]
assert.ok(logic, 'project test runs must provide a working case selection flow')

const selectedTestRun = ref(null)
const runCaseSelectionVisible = ref(false)
const runCaseSelectionLoading = ref(false)
const savingRunCases = ref(false)
const runCaseOptions = ref([])
const runCaseSelectionForm = reactive({ test_case_ids: [], tester_id: null })
const canManageCurrentTestCase = ref(true)
const requests = [], submissions = [], messages = []
let fetchPage = async (_id, params) => ({ data: { items: params.page === 1
  ? Array.from({ length: 100 }, (_, index) => ({ id: index + 1, project_id: 19418 }))
  : [{ id: 101, project_id: 19418 }], total: 101 } })
let saveCases = async () => {}
let fetchRun = async id => ({ data: { id, cases: id === 952 ? [{ test_case_id: 1 }, { test_case_id: 100 }] : [] } })
const dependencies = {
  markAddedRunCaseOptions,
  selectedTestRun, runCaseSelectionVisible, runCaseSelectionLoading, savingRunCases,
  runCaseOptions, runCaseSelectionForm, canManageCurrentTestCase,
  runCaseKeyword: ref(''), runCasePage: ref(1), runCaseTesterOptions: ref([{ id: 48 }]),
  fetchProjectTestCases: async (id, params) => { requests.push({ id, params }); return fetchPage(id, params) },
  fetchTestRun: id => fetchRun(id),
  selectTestCases: async (id, payload) => { submissions.push({ id, payload }); return saveCases() },
  ElMessage: { warning: text => messages.push(text), success: text => messages.push(text), error: text => messages.push(text) },
  actionErrorMessage: error => error?.apiMessage || ''
}
const { openRunCaseSelection, submitRunCaseSelection } = new Function(...Object.keys(dependencies),
  `let runCaseSelectionRequest = 0;\n${logic}\nreturn { openRunCaseSelection, submitRunCaseSelection }`)(...Object.values(dependencies))

await openRunCaseSelection({ id: 952, project_id: 19418, name: '1.0.1测试' })
assert.equal(runCaseSelectionVisible.value, true)
assert.equal(runCaseOptions.value.length, 101, 'all project pages are available, including cases outside the current list page')
assert.deepEqual(runCaseOptions.value.filter(item => item.already_added).map(item => item.id), [1, 100], 'retain and mark cases already in this run across every project page')
assert.deepEqual(requests, [1, 2].map(page => ({ id: 19418, params: { page, page_size: 100 } })))
assert.equal(runCaseSelectionLoading.value, false)
await submitRunCaseSelection()
assert.equal(submissions.length, 0, 'empty selection must not create associations')
runCaseSelectionForm.test_case_ids = [2]
runCaseSelectionForm.tester_id = 99
await submitRunCaseSelection()
assert.equal(submissions.length, 0, 'non-members must not be submitted as executors')
assert.equal(messages.at(-1), '请选择当前项目的成员作为执行人')
runCaseSelectionForm.test_case_ids = [2, 101]
runCaseSelectionForm.tester_id = 48
await submitRunCaseSelection()
assert.deepEqual(submissions, [{ id: 952, payload: { test_case_ids: [2, 101], tester_id: 48 } }])
assert.equal(runCaseSelectionVisible.value, false)
assert.equal(savingRunCases.value, false)

await openRunCaseSelection({ id: 953, project_id: 19418, name: '另一测试单' })
assert.equal(runCaseOptions.value.some(item => item.already_added), false, 'other runs must use their own associations')
assert.deepEqual(runCaseSelectionForm.test_case_ids, [])
assert.equal(runCaseSelectionForm.tester_id, null, 'opening another run clears the previous executor')
runCaseSelectionForm.test_case_ids = [3]
saveCases = async () => { throw new Error('save failed') }
await submitRunCaseSelection()
assert.equal(runCaseSelectionVisible.value, true, 'failed save keeps the selection open for retry')
assert.deepEqual(runCaseSelectionForm.test_case_ids, [3])
assert.equal(savingRunCases.value, false)
assert.equal(messages.at(-1), '选择用例失败')
fetchPage = async () => { throw new Error('load failed') }
await openRunCaseSelection({ id: 954, project_id: 19418 })
assert.equal(runCaseSelectionVisible.value, false)
assert.equal(runCaseOptions.value.length, 0, 'failed loading cannot retain stale options')
assert.equal(runCaseSelectionLoading.value, false)
assert.equal(messages.at(-1), '测试用例加载失败')

// A late response from an earlier run must not overwrite the newer dialog.
let resolveFirst
fetchPage = async id => id === 1 ? new Promise(resolve => { resolveFirst = resolve })
  : { data: { items: [{ id: 20, project_id: 2 }], total: 1 } }
const earlier = openRunCaseSelection({ id: 1, project_id: 1 })
await Promise.resolve() // Let the run-detail request finish before the project-page request is superseded.
await openRunCaseSelection({ id: 2, project_id: 2 })
resolveFirst({ data: { items: [{ id: 10, project_id: 1 }], total: 1 } })
await earlier
assert.equal(selectedTestRun.value.id, 2)
assert.deepEqual(runCaseOptions.value.map(item => item.id), [20])

fetchRun = async () => { throw new Error('detail failed') }
const pageRequestsBeforeFailure = requests.length
await openRunCaseSelection({ id: 952, project_id: 19418 })
assert.equal(runCaseSelectionVisible.value, false, 'cannot offer selectable cases when current associations failed to load')
assert.deepEqual(runCaseOptions.value, [])
assert.equal(requests.length, pageRequestsBeforeFailure)
assert.equal(runCaseSelectionLoading.value, false)

canManageCurrentTestCase.value = false
const requestCount = requests.length
await openRunCaseSelection({ id: 3, project_id: 3 })
assert.equal(requests.length, requestCount, 'read-only users cannot start selection')
console.log('project test run selection: paging, project scope, payload, reset, failure and stale requests passed')
