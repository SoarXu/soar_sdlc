import assert from 'node:assert/strict'
import test from 'node:test'
import * as delivery from './delivery.js'

test('Git, Jenkins and delivery use the same status colors for build results', () => {
  for (const [status, expected] of [
    ['running', 'primary'], ['SUCCESS', 'success'], ['failure', 'danger'], ['FAILED', 'danger'],
    ['queued', 'warning'], ['unknown', 'warning'], ['aborted', 'info'], [null, 'info']
  ]) assert.equal(delivery.tagType(status), expected, String(status))
})

test('build labels handle Jenkins case differences and preserve unknown status text', () => {
  assert.equal(delivery.buildStatusLabel('RUNNING'), delivery.runStates.running)
  assert.equal(delivery.buildStatusLabel('FAILED'), '失败')
  assert.equal(delivery.buildStatusLabel('failure'), '失败')
  assert.equal(delivery.buildStatusLabel('not_built'), '未构建')
  assert.equal(delivery.buildStatusLabel('custom'), 'custom')
  assert.equal(delivery.buildStatusLabel(null), '—')
})
