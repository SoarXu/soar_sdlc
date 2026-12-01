import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

const source = await readFile(new URL('./actionFeedback.js', import.meta.url), 'utf8')

assert.match(source, /if \(error\?\.sessionExpired\) return Promise\.resolve\(\)/)

const alerts = []
const showActionError = new Function('ElMessageBox', 'actionErrorMessage', source.slice(source.indexOf('export function')).replace('export function', 'function') + '\nreturn showActionError')(
  { alert: (message, title) => { alerts.push({ message, title }); return Promise.resolve() } },
  error => error.apiMessage || '',
)
await showActionError(new Error('Internal server error'), '执行记录加载失败，请重试')
assert.equal(alerts[0].message, '执行记录加载失败，请重试')
await showActionError({ apiMessage: '无权访问此项目' }, '操作失败')
assert.equal(alerts[1].message, '无权访问此项目')
await showActionError({ sessionExpired: true }, '操作失败')
assert.equal(alerts.length, 2)

console.log('action feedback tests passed')
