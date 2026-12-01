import { sanitizeHtml } from './htmlSanitizer.js'
import { displayedTestCaseSteps, hasMeaningfulRichText, safeExecutionActualHtml, safeExecutionCellHtml } from './testCaseRichText.js'

// Legacy result fields also contain plain text XML and angle-bracket placeholders.
const richTextMarkup = /<\/?(?:p|br|div|span|a|img|ul|ol|li|table|thead|tbody|tfoot|tr|td|th|h[1-6]|b|strong|i|em|u|s|strike|del|ins|blockquote|pre|code|hr|font|sup|sub|small|mark|section|article|figure|figcaption|dl|dt|dd|script|style|iframe|object|embed|svg|math)\b[^>]*>/i

export function bugFieldHtml(value) {
  const text = String(value || '')
  const html = richTextMarkup.test(text) ? text : safeExecutionCellHtml(text, false)
  return sanitizeHtml(html)
}

export function executionBugActualHtml(execution) {
  const rows = Array.isArray(execution?.steps_result_json) ? execution.steps_result_json : []
  return rows.map(safeExecutionActualHtml).filter(hasMeaningfulRichText).join('<br>')
}

export function executionBugExpectedHtml(execution, testCase) {
  const rows = Array.isArray(execution?.steps_result_json) ? execution.steps_result_json : []
  const values = rows.map(row => safeExecutionCellHtml(row.expected, row.rich_content)).filter(hasMeaningfulRichText)
  return values.length ? values.join('<br>') : bugFieldHtml(testCase?.expected_result)
}

export function executionBugReproduceHtml(execution, testCase) {
  const rows = Array.isArray(execution?.steps_result_json) ? execution.steps_result_json : []
  if (!rows.length) {
    return sanitizeHtml(`<p>[步骤]</p>${displayedTestCaseSteps(testCase)}<p>[期望]</p>${bugFieldHtml(testCase?.expected_result)}`)
  }
  const resultLabels = { passed: '通过', failed: '失败', blocked: '阻塞', ignored: '忽略' }
  const steps = rows.map(row => `<li>${safeExecutionCellHtml(row.step, row.rich_content)}</li>`).join('')
  const results = rows.map(row => `<li>${safeExecutionCellHtml(resultLabels[row.result] || row.result, false)} ${safeExecutionCellHtml(row.actual, false)}</li>`).join('')
  const expected = rows.map(row => `<li>${safeExecutionCellHtml(row.expected, row.rich_content)}</li>`).join('')
  return sanitizeHtml(`<p>[步骤]</p><ol>${steps}</ol><p>[结果]</p><ol>${results}</ol><p>[期望]</p><ol>${expected}</ol>`)
}
