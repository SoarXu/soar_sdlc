import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'

globalThis.window = new JSDOM('<!doctype html><html><body></body></html>').window
const { bugFieldHtml, executionBugActualHtml, executionBugReproduceHtml } = await import('./bugRichText.js')
const screenshot = '<img src="data:image/png;base64,AA==" alt="pasted image">'

assert.equal(bugFieldHtml('预期 < 10\n实际 > 20 & 30'), '预期 &lt; 10<br>实际 &gt; 20 &amp; 30')
assert.equal(bugFieldHtml('用户名 <username> 不能为空'), '用户名 &lt;username&gt; 不能为空')
assert.equal(bugFieldHtml('接口应返回 <UserId>123</UserId>'), '接口应返回 &lt;UserId&gt;123&lt;/UserId&gt;')
assert.equal(bugFieldHtml('<span style="color:red">右上角出现批量删除按钮</span>'), '<span style="color:red">右上角出现批量删除按钮</span>')
assert.equal(bugFieldHtml('<p onclick="bad()">预期</p><script>bad()</script>'), '<p>预期</p>')
assert.equal(bugFieldHtml('<img src=x onerror=bad()>'), '<img src="x">')
assert.equal(bugFieldHtml(''), '')

const execution = { result: 'failed', steps_result_json: [
  { step: '<p>点击按钮</p>', expected: '<span>出现按钮</span>', rich_content: true, actual: '未出现按钮', actual_html: `<p>未出现按钮</p>${screenshot}`, result: 'failed' },
  { step: '<旧步骤>', expected: '正常\n可用', actual: '旧结果 < 10', result: 'blocked' }
] }
const actual = executionBugActualHtml(execution)
assert.match(actual, /<p>未出现按钮<\/p><img/)
assert.match(actual, /旧结果 &lt; 10/)
const reproduce = executionBugReproduceHtml(execution, {})
assert.match(reproduce, /\[步骤\]/)
assert.match(reproduce, /<p>点击按钮<\/p>/)
assert.match(reproduce, /&lt;旧步骤&gt;/)
assert.match(reproduce, /<span>出现按钮<\/span>/)
assert.match(reproduce, /失败/)
assert.match(reproduce, /阻塞/)
assert.doesNotMatch(reproduce, /&lt;span/)
assert.equal(executionBugActualHtml({ steps_result_json: [{ actual_html: screenshot, actual: '' }] }), screenshot)
assert.equal(executionBugActualHtml({ steps_result_json: [{ actual: '' }] }), '')
assert.equal(executionBugActualHtml(null), '')
assert.equal(executionBugReproduceHtml(null, { steps_content: '<p>整块步骤</p>', expected_result: '<p>整块预期</p>' }).includes('整块步骤'), true)
console.log('Bug screenshot evidence, rich results, legacy text and HTML safety tests passed')
