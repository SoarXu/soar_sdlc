import { computed, reactive, ref } from 'vue'
import { testCaseExecutionRows } from './testCaseRichText.js'

function localExecutionTime() {
  const date = new Date()
  const pad = value => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}

export function createTestRunExecution(api, { onSaved = () => {}, now = localExecutionTime } = {}) {
  const visible = ref(false), loading = ref(false), saving = ref(false)
  const run = ref(null), queue = ref([]), currentIndex = ref(0)
  const testCase = ref(null), history = ref([]), error = ref('')
  const savedCount = ref(0), skippedCount = ref(0), complete = ref(false)
  const finishing = ref(false), finishError = ref('')
  let executionSessionId = null, sessionEnded = false
  const form = reactive({ execute_time: '', steps_result_json: [] })
  const total = computed(() => queue.value.length)
  const current = computed(() => queue.value[currentIndex.value] || null)
  let generation = 0

  function clearCase() {
    testCase.value = null
    history.value = []
    error.value = ''
    form.execute_time = ''
    form.steps_result_json = []
  }

  async function loadCurrent(session) {
    clearCase()
    const item = current.value
    if (!item) {
      complete.value = total.value > 0
      return
    }
    if (!item.test_case_available) {
      error.value = '此用例已删除或移出项目，可跳过后继续执行'
      return
    }
    loading.value = true
    try {
      const [caseResponse, historyResponse] = await Promise.all([api.fetchCase(item.test_case_id), api.fetchHistory(item.test_case_id)])
      if (session !== generation) return
      if (caseResponse.data.project_id !== run.value.project_id) {
        error.value = '此用例已移出项目，可跳过后继续执行'
        return
      }
      testCase.value = caseResponse.data
      history.value = historyResponse.data
      form.execute_time = now()
      form.steps_result_json = testCaseExecutionRows(testCase.value)
    } catch {
      if (session === generation) error.value = '用例内容加载失败，请重试，或跳过此用例'
    } finally {
      if (session === generation) loading.value = false
    }
  }

  async function open(selectedRun) {
    if (saving.value || finishing.value) return
    if (visible.value && executionSessionId && !sessionEnded && !await close()) return
    const session = ++generation
    visible.value = true
    run.value = selectedRun
    queue.value = []
    currentIndex.value = 0
    savedCount.value = 0
    skippedCount.value = 0
    complete.value = false
    executionSessionId = null
    sessionEnded = false
    finishError.value = ''
    clearCase()
    loading.value = true
    try {
      const { data } = await api.fetchRun(selectedRun.id)
      if (session !== generation) return
      run.value = data
      if (data.status === 'finished') {
        error.value = '测试单已完成，请先点击“重新执行”'
        return
      }
      if (!data.cases.length) return
      const { data: execution } = await api.startSession(selectedRun.id)
      if (session !== generation) {
        await api.finishSession(selectedRun.id, execution.id)
        return
      }
      executionSessionId = execution.id
      const { data: refreshedRun } = await api.fetchRun(selectedRun.id)
      if (session !== generation) return
      run.value = refreshedRun
      const cases = new Map(refreshedRun.cases.map(item => [item.id, item]))
      queue.value = execution.case_ids.map(id => cases.get(id) || { id, test_case_available: false })
      await loadCurrent(session)
    } catch {
      if (session === generation) error.value = '测试单加载失败，请重试'
    } finally {
      if (session === generation) loading.value = false
    }
  }

  async function advance(session) {
    currentIndex.value += 1
    await loadCurrent(session)
    if (complete.value) await finishRound()
  }

  async function save() {
    if (saving.value || finishing.value || loading.value || error.value || complete.value || !testCase.value) return
    const session = generation
    saving.value = true
    try {
      const result = await api.saveCase(current.value.id, {
        execute_time: form.execute_time,
        steps_result_json: form.steps_result_json.map(row => ({ ...row })),
        execution_session_id: executionSessionId,
      })
      if (session !== generation) return
      savedCount.value += 1
      onSaved(result.data)
      await advance(session)
    } finally {
      if (session === generation) saving.value = false
    }
  }

  async function skip() {
    if (saving.value || finishing.value || loading.value || complete.value || !current.value) return
    skippedCount.value += 1
    await advance(generation)
  }

  async function retry() {
    if (saving.value || loading.value) return
    if (!total.value) await open(run.value)
    else await loadCurrent(generation)
  }

  async function finishRound() {
    if (!executionSessionId || sessionEnded) return true
    if (finishing.value) return false
    finishing.value = true
    finishError.value = ''
    try {
      await api.finishSession(run.value.id, executionSessionId)
      sessionEnded = true
      onSaved()
      return true
    } catch {
      finishError.value = '本轮执行记录保存失败，请再次点击结束执行重试；已保存的用例结果不会丢失'
      return false
    } finally {
      finishing.value = false
    }
  }

  async function close() {
    if (saving.value || finishing.value) return false
    if (!await finishRound()) return false
    generation += 1
    visible.value = false
    loading.value = false
    clearCase()
    return true
  }

  function dispose() { generation += 1 }
  return { visible, loading, saving, run, queue, currentIndex, current, testCase, history, error,
    savedCount, skippedCount, complete, finishing, finishError, form, total, open, save, skip, retry, close, dispose }
}
