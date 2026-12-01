import { computed, ref } from 'vue'

export function testRunFormPayload(form) {
  return {
    project_id: form.project_id, iteration_id: form.iteration_id || null,
    name: form.name.trim(), test_owner_id: form.test_owner_id || null, remark: form.remark || '',
  }
}

export function needsCompletionReason(summary = {}) {
  return Boolean(summary.not_run || summary.blocked || summary.unavailable)
}

export function runSummaryText(summary = {}) {
  return `共 ${summary.total || 0} 条，通过 ${summary.passed || 0}，失败 ${summary.failed || 0}，阻塞 ${summary.blocked || 0}，忽略 ${summary.ignored || 0}，未执行 ${summary.not_run || 0}${summary.unavailable ? `，其中不可用 ${summary.unavailable} 条` : ''}`
}

export function createTestRunLifecycle(api, { onChanged = () => {}, onExecute = () => {} } = {}) {
  const visible = ref(false), busy = ref(false), detail = ref(null), reason = ref('')
  const validation = ref('')
  const requiresReason = computed(() => needsCompletionReason(detail.value?.result_summary))
  let generation = 0

  async function openComplete(run) {
    if (busy.value) return
    const request = ++generation
    busy.value = true
    try {
      const { data } = await api.fetchRun(run.id)
      if (request !== generation) return
      detail.value = data
      reason.value = ''
      validation.value = ''
      visible.value = true
    } finally { busy.value = false }
  }

  async function submit() {
    if (busy.value || !detail.value || !visible.value) return false
    if (requiresReason.value && !reason.value.trim()) {
      validation.value = '请填写完成原因'
      return false
    }
    busy.value = true
    try {
      const { data } = await api.complete(detail.value.id, {
        confirm_incomplete: requiresReason.value, reason: reason.value.trim() || null,
      })
      visible.value = false
      onChanged(data)
      return true
    } catch (error) {
      const errorDetail = error?.response?.data?.detail
      if (errorDetail?.code === 'TEST_RUN_INCOMPLETE' && errorDetail.result_summary) {
        detail.value = { ...detail.value, result_summary: errorDetail.result_summary }
        validation.value = '执行结果已更新，请确认最新统计并填写完成原因'
      }
      throw error
    } finally { busy.value = false }
  }

  async function reopen(run) {
    if (busy.value) return false
    busy.value = true
    try {
      const { data } = await api.reopen(run.id)
      onChanged(data)
      onExecute(data)
      return true
    } finally { busy.value = false }
  }

  function close() {
    if (busy.value) return false
    visible.value = false
    return true
  }
  function dispose() { generation += 1 }
  return { visible, busy, detail, reason, validation, requiresReason, openComplete, submit, reopen, close, dispose }
}
