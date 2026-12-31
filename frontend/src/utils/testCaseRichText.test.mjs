import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'

globalThis.window = new JSDOM('<!doctype html><html><body></body></html>').window

const {
  hasMeaningfulRichText,
  displayedTestCaseSteps,
  legacyCaseStepsToRichHtml,
  safeExecutionCellHtml,
  safeExecutionActualHtml,
  executionScreenshotPath,
  updateExecutionActual,
  safeTestCaseHtml,
  testCaseAuthoringPayload,
  testCaseExecutionRows
} = await import('./testCaseRichText.js')

assert.equal(
  legacyCaseStepsToRichHtml([
    { step: '<打开>\n登录页', expected: '显示 & 登录表单' },
    { step: '提交账号', expected: '进入首页' }
  ]),
  '<p><strong>步骤 1</strong></p><div>&lt;打开&gt;<br>登录页</div><p><strong>预期 1</strong></p><div>显示 &amp; 登录表单</div><p><strong>步骤 2</strong></p><div>提交账号</div><p><strong>预期 2</strong></p><div>进入首页</div>'
)

for (const blank of ['', '  ', '<p><br></p>', '<div><br></div>', '<p>&nbsp;</p>']) {
  assert.equal(hasMeaningfulRichText(blank), false, `${blank} must be treated as empty editor HTML`)
}
assert.equal(hasMeaningfulRichText('<img src="data:image/png;base64,AA==">'), true)

assert.deepEqual(testCaseExecutionRows({
  steps_content: '<p>整块步骤</p>',
  expected_result: '<p>整体预期</p>',
  steps_json: [{ step: 'legacy', expected: 'legacy expected' }]
}), [{ step: '<p>整块步骤</p>', expected: '<p>整体预期</p>', rich_content: true, result: 'passed', actual: '' }])
assert.deepEqual(testCaseExecutionRows({
  steps_content: '<p><br></p>',
  steps_json: [{ step: 'legacy', expected: 'legacy expected' }]
}), [{ step: 'legacy', expected: 'legacy expected', rich_content: false, result: 'passed', actual: '' }])

assert.equal(safeTestCaseHtml('<p onclick="bad()">内容</p><script>alert(1)</script>'), '<p>内容</p>')
assert.equal(safeTestCaseHtml('<a href="&#x6a;avascript:alert(1)">链接</a>'), '<a>链接</a>')
assert.equal(safeTestCaseHtml('<svg><a xlink:href="javascript:alert(1)">x</a></svg>'), '-')
assert.equal(safeTestCaseHtml('<img src=x onerror=alert(1)//>'), '<img src="x">')
assert.equal(safeTestCaseHtml(''), '-')
assert.equal(safeExecutionCellHtml('<b>legacy</b>', false), '&lt;b&gt;legacy&lt;/b&gt;')
assert.equal(safeExecutionCellHtml('<b>rich</b>', true), '<b>rich</b>')

const legacyEditHtml = legacyCaseStepsToRichHtml([{ step: '旧步骤', expected: '旧预期' }])
const clearedPayload = testCaseAuthoringPayload({ title: 'legacy', steps_content: '' })
assert.equal(legacyEditHtml.includes('旧步骤'), true)
assert.equal(clearedPayload.steps_content, null)
assert.equal(clearedPayload.steps_json, null)
assert.equal(displayedTestCaseSteps(clearedPayload), '')

console.log('test-case rich-text conversion contracts passed')

const screenshot = '<img src="data:image/png;base64,AA==" alt="pasted image">'
const actualRow = { actual: '' }
updateExecutionActual(actualRow, `<p>页面显示异常</p>${screenshot}`)
assert.equal(actualRow.actual, '页面显示异常', 'existing consumers must continue receiving plain text')
assert.equal(safeExecutionActualHtml(actualRow), `<p>页面显示异常</p>${screenshot}`)
assert.equal(safeExecutionActualHtml({ actual: '<button>\n旧记录' }), '&lt;button&gt;<br>旧记录')
updateExecutionActual(actualRow, screenshot)
assert.equal(actualRow.actual, '', 'screenshot-only evidence must be accepted')
assert.equal(safeExecutionActualHtml(actualRow), screenshot)
updateExecutionActual(actualRow, '<p>第一行</p><p>第二行<br>第三行</p>')
assert.equal(actualRow.actual, '第一行\n第二行\n第三行')
updateExecutionActual(actualRow, `<p onclick="bad()">内容</p><script>bad()</script>${screenshot}`)
assert.equal(actualRow.actual_html, `<p>内容</p>${screenshot}`)
assert.equal(safeExecutionActualHtml({ actual_html: '<img src="x" onerror="bad()"><script>bad()</script>' }), '<img src="x">')
updateExecutionActual(actualRow, '')
assert.equal(actualRow.actual, '')
assert.equal(safeExecutionActualHtml(actualRow), '', 'actual evidence remains optional')
assert.equal(safeExecutionActualHtml({}), '')
const legacyAi = { actual: 'AI 任务 #19 · passed', result: 'passed' }
assert.equal(safeExecutionActualHtml(legacyAi), 'AI 任务 #19 · 通过')
assert.equal(executionScreenshotPath(523, legacyAi), '/automation/executions/523/screenshot')
assert.equal(executionScreenshotPath(524, { agent_task_id: 20, agent_has_image: true, actual: '复核通过' }),
  '/automation/executions/524/screenshot')
assert.equal(executionScreenshotPath(525, { ...legacyAi, agent_task_id: 19, agent_has_image: false }), '')
assert.equal(executionScreenshotPath(525, { actual: '引用 AI 任务 #19 · passed' }), '')
assert.equal(executionScreenshotPath(525, { ...legacyAi, actual_html: screenshot }), '')
assert.equal(executionScreenshotPath(525, { ...legacyAi, agent_task_id: -1 }), '')
assert.equal(executionScreenshotPath(undefined, legacyAi), '')
console.log('execution actual screenshot compatibility and sanitization tests passed')
