import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { ref, reactive } from 'vue'
import { markAddedRunCaseOptions } from '../utils/testRunSelection.js'

const source = (await readFile(new URL('./TestsView.vue', import.meta.url), 'utf8')).replace(/\r\n/g, '\n')
function extractFunction(name) {
  return source.match(new RegExp(`(?:async )?function ${name}\\([^\\n]*?\\) \\{[\\s\\S]*?(?=\\n(?:async )?function |\\nwatch\\(|\\nonMounted\\()`))?.[0]
}
const openLogic = extractFunction('openSelectCases')
const submitLogic = extractFunction('submitSelectCases')
assert.ok(openLogic && submitLogic, 'test management must provide a working selection flow')

const selectedRunId = ref(null), selectDialogVisible = ref(false), runCaseSelectionLoading = ref(false)
const savingRunCases = ref(false), runCaseOptions = ref([]), runCaseKeyword = ref(''), runCasePage = ref(3)
const selectForm = reactive({ test_case_ids: [], tester_id: null })
const testRuns = ref([{ id: 952, project_id: 19418 }, { id: 953, project_id: 19419 }])
const requests = [], submissions = [], messages = []
let allowed = true, refreshes = 0
let fetchPage = async (_id, params) => ({ data: { items: params.page === 1
  ? Array.from({ length: 100 }, (_, index) => ({ id: index + 1, project_id: 19418 }))
  : [{ id: 101, project_id: 19418 }], total: 101 } })
let saveCases = async () => {}
let fetchRun = async id => ({ data: { id, cases: id === 952 ? [{ test_case_id: 1 }, { test_case_id: 100 }] : [] } })
const dependencies = {
  markAddedRunCaseOptions,
  selectedRunId, selectDialogVisible, runCaseSelectionLoading, savingRunCases, runCaseOptions,
  runCaseKeyword, runCasePage, selectForm, testRuns,
  runCaseTesterOptions: ref([{ id: 48 }]), canManageRunRow: () => allowed,
  fetchProjectTestCases: async (id, params) => { requests.push({ id, params }); return fetchPage(id, params) },
  fetchTestRun: id => fetchRun(id),
  selectTestCases: async (id, payload) => { submissions.push({ id, payload }); return saveCases() },
  loadData: async () => { refreshes += 1 },
  ElMessage: { warning: text => messages.push(text), success: text => messages.push(text) },
  showActionError: (error, fallback) => messages.push(error?.apiMessage || fallback)
}
const { openSelectCases, submitSelectCases } = new Function(...Object.keys(dependencies),
  `let runCaseSelectionRequest = 0;\n${openLogic}\n${submitLogic}\nreturn { openSelectCases, submitSelectCases }`)(...Object.values(dependencies))

await openSelectCases(testRuns.value[0])
assert.equal(selectDialogVisible.value, true)
assert.equal(runCaseOptions.value.length, 101, 'the picker must load all cases of the selected project')
assert.deepEqual(runCaseOptions.value.filter(item => item.already_added).map(item => item.id), [1, 100], 'retain and mark cases already in this run across every project page')
assert.deepEqual(requests, [1, 2].map(page => ({ id: 19418, params: { page, page_size: 100 } })))
assert.equal(runCasePage.value, 1)
assert.equal(runCaseSelectionLoading.value, false)
await submitSelectCases()
assert.equal(submissions.length, 0)
selectForm.test_case_ids = [2, 101]
selectForm.tester_id = 99
await submitSelectCases()
assert.equal(submissions.length, 0, 'a non-member executor must not be submitted')
selectForm.tester_id = 48
await submitSelectCases()
assert.deepEqual(submissions, [{ id: 952, payload: { test_case_ids: [2, 101], tester_id: 48 } }])
assert.equal(refreshes, 1, 'refresh assigned run cases after successful selection')
assert.equal(selectDialogVisible.value, false)
assert.equal(savingRunCases.value, false)

runCaseKeyword.value = 'old search'
await openSelectCases(testRuns.value[1])
assert.equal(runCaseOptions.value.some(item => item.already_added), false, 'other runs must use their own associations')
assert.deepEqual(selectForm.test_case_ids, [])
assert.equal(selectForm.tester_id, null)
assert.equal(runCaseKeyword.value, '')
assert.equal(requests.at(-1).id, 19419)
selectForm.test_case_ids = [3]
saveCases = async () => { throw new Error('save failed') }
await submitSelectCases()
assert.equal(selectDialogVisible.value, true)
assert.deepEqual(selectForm.test_case_ids, [3])
assert.equal(savingRunCases.value, false)
assert.equal(refreshes, 1)
assert.equal(messages.at(-1), '选择用例失败')

fetchPage = async () => { throw new Error('load failed') }
await openSelectCases(testRuns.value[0])
assert.equal(selectDialogVisible.value, false)
assert.deepEqual(runCaseOptions.value, [])
assert.equal(runCaseSelectionLoading.value, false)
assert.equal(messages.at(-1), '测试用例加载失败')

let resolveEarlier
fetchPage = async id => id === 19418 ? new Promise(resolve => { resolveEarlier = resolve })
  : { data: { items: [{ id: 200, project_id: 19419 }], total: 1 } }
const earlier = openSelectCases(testRuns.value[0])
await Promise.resolve() // Let the run-detail request finish before the project-page request is superseded.
await openSelectCases(testRuns.value[1])
resolveEarlier({ data: { items: [{ id: 100, project_id: 19418 }], total: 1 } })
await earlier
assert.equal(selectedRunId.value, 953)
assert.deepEqual(runCaseOptions.value.map(item => item.id), [200])

let resolveClosed
fetchPage = () => new Promise(resolve => { resolveClosed = resolve })
const closed = openSelectCases(testRuns.value[0])
await Promise.resolve()
selectDialogVisible.value = false
resolveClosed({ data: { items: [{ id: 100, project_id: 19418 }], total: 1 } })
await closed
assert.deepEqual(runCaseOptions.value, [], 'closed dialogs ignore late responses')

fetchRun = async () => { throw new Error('detail failed') }
const pageRequestsBeforeFailure = requests.length
await openSelectCases(testRuns.value[0])
assert.equal(selectDialogVisible.value, false, 'cannot offer selectable cases when current associations failed to load')
assert.deepEqual(runCaseOptions.value, [])
assert.equal(requests.length, pageRequestsBeforeFailure)
assert.equal(runCaseSelectionLoading.value, false)

allowed = false
const requestCount = requests.length, submissionCount = submissions.length
await openSelectCases(testRuns.value[0])
await submitSelectCases()
assert.equal(requests.length, requestCount)
assert.equal(submissions.length, submissionCount)
console.log('test management run selection: project scope, all pages, payload, refresh, reset, failures, stale requests and permissions passed')
