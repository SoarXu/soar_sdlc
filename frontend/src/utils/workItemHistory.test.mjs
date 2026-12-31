import assert from 'node:assert/strict'
import { workItemHistory, workItemHistoryItem, workItemStateName } from './workItemHistory.js'

const users = [{ id: 48, full_name: '处理人甲' }]
const operations = [
  { id: 1, action: 'claim', effective_time: '2026-12-16T12:46:31', actor_name: '处理人甲',
    from_state_name: '待分派', to_state_name: '处理中', reason: 'claim', remark: 'handler transition (actor): None -> 48' },
  { id: 2, action: 'submit_review', effective_time: '2026-12-16T14:08:02', from_state_name: '处理中', to_state_name: 'Code Review' },
  { id: 3, action: 'approve_review', effective_time: '2026-12-16T14:08:37', from_state_name: 'Code Review', to_state_name: '待确认' }
]
const edits = [{ id: 2, create_time: '2026-12-16T13:00:00', actor_name: 'system',
  before_data: { title: 'Code Review' }, after_data: { title: 'REQ-7900' } }]
const history = workItemHistory('requirement', operations, edits, users)
assert.deepEqual(history.map(row => row.actionName), ['认领', '编辑', '提交评审', '评审通过'])
assert.deepEqual(history.map(row => row.key), ['status-1', 'audit-2', 'status-2', 'status-3'])
assert.equal(history[0].ownerChange, '未分派 → 处理人甲（当前操作人）')
assert.equal(history[0].reason, '')
assert.equal(history[0].remark, '')
assert.equal(history[1].actor, '系统')
assert.deepEqual(history[1].changes, [{ field: 'title', oldValue: 'Code Review', newValue: 'REQ-7900' }])
assert.equal(history[2].toName, '代码评审')
assert.equal(history[3].fromName, '代码评审')
assert.equal(operations[0].reason, 'claim')
assert.equal(workItemStateName('自定义阶段'), '自定义阶段')
for (const [action, label] of Object.entries({
  claim: '认领', submit_review: '提交评审', approve_review: '评审通过', reject_review: '评审驳回',
  submit_confirmation: '提交确认', approve_confirmation: '确认通过', return_rework: '退回返工',
  unassign: '取消指派', complete: '完成', cancel: '取消', reactivate: '重新激活'
})) {
  assert.equal(workItemHistoryItem({ action, object_type: 'task' }).actionName, label)
}
assert.equal(workItemHistoryItem({ action: 'confirm', object_type: 'requirement' }).actionName, '确认完成')
assert.equal(workItemHistoryItem({ action: 'confirm', object_type: 'bug' }).actionName, '确认')
const [task] = workItemHistory('task', [{ id: 4, action: 'submit_confirmation', reason: '请复核',
  remark: '测试说明; handler transition (task_confirmation): 48 -> 65', next_owner_name: '验收人乙' }], [], users)
assert.equal(task.ownerChange, '处理人甲 → 验收人乙（任务确认人）')
assert.equal(task.reason, '请复核')
assert.equal(task.remark, '测试说明')
const [created] = workItemHistory('task', [], [{ id: 3, action: 'create_linked_task',
  after_data: { task_type: 'requirement_implementation', owner_overridden: false, override_reason: null } }], users)
assert.equal(created.actionName, '创建关联任务')
assert.equal(created.isCreation, true)
assert.equal(created.changes.length, 2)
assert.equal(created.changes[1].newValue, false)
const [cleared] = workItemHistory('task', [], [{ id: 4, action: 'update',
  before_data: { owner_id: 48 }, after_data: { owner_id: null } }], users)
assert.deepEqual(cleared.changes, [{ field: 'owner_id', oldValue: 48, newValue: null }])
const restore = { action: 'restore_verified', reason: 'user_requested_restore', remark: 'Manual QA note' }
assert.equal(workItemHistoryItem(restore).reason, '按用户要求恢复')
assert.equal(workItemHistoryItem(restore).remark, 'Manual QA note')
assert.equal(workItemHistoryItem({ ...restore, reason: 'QA requested restore' }).reason, 'QA requested restore')
console.log('Requirement and task history localization passed')
