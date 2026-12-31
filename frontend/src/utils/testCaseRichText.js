import { sanitizeHtml } from './htmlSanitizer.js'

export function hasMeaningfulRichText(value) {
  const html = sanitizeHtml(value || '')
  const template = window.document.createElement('template')
  template.innerHTML = html
  if (template.content.querySelector('img,video,audio,canvas,table,hr')) return true
  return Boolean((template.content.textContent || '').replace(/\u00a0/g, ' ').trim())
}

export function legacyCaseStepsToRichHtml(value) {
  const rows = Array.isArray(value) ? value : []
  return rows.map((item, index) => {
    const step = plainTextToHtml(item?.step || '')
    const expected = plainTextToHtml(item?.expected || '')
    if (!step && !expected) return ''
    const number = index + 1
    return `<p><strong>步骤 ${number}</strong></p><div>${step}</div><p><strong>预期 ${number}</strong></p><div>${expected}</div>`
  }).join('')
}

export function displayedTestCaseSteps(testCase) {
  return hasMeaningfulRichText(testCase?.steps_content) ? sanitizeHtml(testCase.steps_content) : legacyCaseStepsToRichHtml(testCase?.steps_json)
}

export function testCaseExecutionRows(testCase) {
  if (hasMeaningfulRichText(testCase?.steps_content)) {
    return [{
      step: sanitizeHtml(testCase.steps_content),
      expected: sanitizeHtml(testCase.expected_result || ''),
      rich_content: true,
      result: 'passed',
      actual: ''
    }]
  }
  const rows = Array.isArray(testCase?.steps_json) && testCase.steps_json.length ? testCase.steps_json : [{ step: '', expected: '' }]
  return rows.map((item) => ({
    step: item?.step || '',
    expected: item?.expected || '',
    rich_content: false,
    result: 'passed',
    actual: ''
  }))
}

export function testCaseAuthoringPayload(caseForm) {
  const stepsContent = hasMeaningfulRichText(caseForm?.steps_content) ? sanitizeHtml(caseForm.steps_content) : null
  return { ...caseForm, steps_content: stepsContent, steps_json: null }
}

export function safeTestCaseHtml(value) {
  const html = sanitizeHtml(value || '')
  return hasMeaningfulRichText(html) ? html : '-'
}

export function safeExecutionCellHtml(value, richContent) {
  return richContent ? sanitizeHtml(value || '') : plainTextToHtml(value || '')
}

export function safeExecutionActualHtml(row) {
  if (typeof row?.actual_html === 'string') return sanitizeHtml(row.actual_html)
  const actual = String(row?.actual || '').replace(/^(AI 任务 #\d+ · )passed$/, '$1通过')
  return plainTextToHtml(actual)
}

export function executionScreenshotPath(executionId, row) {
  if (!Number.isSafeInteger(executionId) || executionId < 1 || !row ||
      'actual_html' in row || row.agent_has_image === false) return ''
  const linked = 'agent_task_id' in row
    ? Number.isSafeInteger(row.agent_task_id) && row.agent_task_id > 0
    : /^AI 任务 #[1-9]\d{0,9} · /.test(row.actual || '')
  return linked ? `/automation/executions/${executionId}/screenshot` : ''
}

export function updateExecutionActual(row, value) {
  const html = sanitizeHtml(value || '')
  row.actual_html = html
  const template = window.document.createElement('template')
  template.innerHTML = html.replace(/<br\s*\/?>/gi, '\n').replace(/<\/(?:p|div|li)>/gi, '\n')
  row.actual = (template.content.textContent || '').replace(/\u00a0/g, ' ').trim()
}

function plainTextToHtml(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
    .replace(/\r?\n/g, '<br>')
}
