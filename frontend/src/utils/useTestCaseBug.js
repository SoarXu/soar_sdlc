import { reactive, ref } from 'vue'
import { DEFAULT_BUG_TYPE_KEY } from './bugTypeOptions.js'
import { executionBugActualHtml, executionBugExpectedHtml, executionBugReproduceHtml } from './bugRichText.js'

export function canCreateExecutionBug(result) { return ['failed', 'blocked'].includes(result) }

export function selectBugExecution(history = [], { runId, runCaseId } = {}) {
  const records = Array.isArray(history) ? history : []
  if (runCaseId != null) {
    return records.filter(item => item.test_run_case_id === runCaseId && item.test_run_id === runId)
      .reduce((latest, item) => !latest || item.id > latest.id ? item : latest, null)
  }
  return [...records].sort((a, b) => new Date(b.execute_time) - new Date(a.execute_time) || b.id - a.id)[0] || null
}

function message(error, fallback) {
  const detail = error?.response?.data?.detail
  return error?.apiMessage || (typeof detail === 'string' ? detail : detail?.message) || fallback
}

export function createTestCaseBug(api, { onCreated = () => {} } = {}) {
  const visible = ref(false), loading = ref(false), saving = ref(false), error = ref(''), submitError = ref('')
  const form = reactive({ title: '', bug_type: DEFAULT_BUG_TYPE_KEY, severity: '3', priority: '3', reproduce_steps: '', expected_result: '', actual_result: '' })
  let generation = 0, source = null, lastOpen = null

  async function open(testCase, options = {}) {
    if (saving.value) return false
    const request = ++generation
    lastOpen = { testCase, options }
    visible.value = true
    loading.value = true
    source = null
    error.value = ''
    submitError.value = ''
    Object.assign(form, { title: '', bug_type: DEFAULT_BUG_TYPE_KEY, severity: '3', priority: '3', reproduce_steps: '', expected_result: '', actual_result: '' })
    try {
      const [{ data: latestCase }, { data: history }] = await Promise.all([api.fetchCase(testCase.id), api.fetchHistory(testCase.id)])
      if (request !== generation || !visible.value) return false
      if (options.projectId != null && latestCase.project_id !== options.projectId) throw new Error('context changed')
      const execution = selectBugExecution(history, options)
      if (!execution || !canCreateExecutionBug(execution.result)) {
        error.value = '仅失败或阻塞的执行结果可以提交 Bug，请刷新页面后重试'
        return false
      }
      source = { caseId: latestCase.id, runCaseId: options.runCaseId, executionId: execution.id }
      Object.assign(form, {
        title: latestCase.title || '',
        reproduce_steps: executionBugReproduceHtml(execution, latestCase),
        expected_result: executionBugExpectedHtml(execution, latestCase),
        actual_result: executionBugActualHtml(execution),
      })
      return true
    } catch (reason) {
      if (request === generation) error.value = message(reason, '用例或执行记录加载失败，请重试')
      return false
    } finally { if (request === generation) loading.value = false }
  }

  function close() {
    if (saving.value) return false
    generation += 1
    visible.value = false
    loading.value = false
    source = null
    return true
  }

  function dispose() { generation += 1; source = null; visible.value = false }
  function retry() { return lastOpen ? open(lastOpen.testCase, lastOpen.options) : Promise.resolve(false) }

  async function submit() {
    if (!visible.value || loading.value || saving.value || !source) return false
    if (!form.title.trim()) { submitError.value = '请填写 Bug 标题'; return false }
    const request = generation
    const selected = { ...source }
    saving.value = true
    submitError.value = ''
    try {
      const payload = { ...form, title: form.title.trim(), execution_id: selected.executionId }
      const { data } = selected.runCaseId != null
        ? await api.createRunCaseBug(selected.runCaseId, payload)
        : await api.createCaseBug(selected.caseId, payload)
      if (request !== generation) return false
      source = null
      visible.value = false
      generation += 1
      onCreated(data)
      return true
    } catch (reason) {
      if (request === generation) submitError.value = message(reason, 'Bug 提交失败，请稍后重试')
      return false
    } finally { saving.value = false }
  }
  return { visible, loading, saving, error, submitError, form, open, retry, close, dispose, submit }
}
