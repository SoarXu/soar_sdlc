import assert from 'node:assert/strict'
import { iterationReasonName, workItemHistoryItem } from './workItemHistory.js'

const bugHistoryItem = (row, users) => workItemHistoryItem(row, users, 'bug')
assert.equal(iterationReasonName('test_case_bug_created'), '从测试用例创建缺陷')
assert.equal(iterationReasonName('reactivated'), '重新激活')
assert.equal(iterationReasonName('自定义说明'), '自定义说明')
assert.equal(iterationReasonName(null), '-')

const users = [{ id: 24, full_name: '评审人' }, { id: 48, full_name: '开发人员' }]
const review = {
  action: 'submit_review', reason: 'submit_review', from_state_name: '修复中', to_state_name: 'Code Review',
  remark: 'handler transition (project_role): 48 -> 24', next_owner_id: 24, next_owner_name: '评审人',
  selected_values: { handler_routing: { source_rule: 'project_role:role_ids', previous_owner_id: 48, final_owner_id: 24 } }
}
const formatted = bugHistoryItem(review, users)
assert.equal(formatted.actionName, '提交评审')
assert.equal(formatted.toName, '代码评审')
assert.equal(formatted.fromName, '修复中')
assert.equal(formatted.reason, '')
assert.equal(formatted.remark, '')
assert.equal(formatted.ownerChange, '开发人员 → 评审人（按项目角色分派）')
assert.equal(review.reason, 'submit_review')
assert.equal(bugHistoryItem({ action: 'void_close', reason: '1' }, users).actionName, '作废/关闭')
assert.equal(bugHistoryItem({ action: 'void_close', reason: '1' }, users).reason, '1')

const activation = {
  action: 'activate', remark: '保留复核意见；请复测; handler transition (previous_handler): 24 -> 48',
  reason: '验证不通过', next_owner_name: '原开发人员', next_owner_id: 48
}
const legacy = bugHistoryItem(activation, users)
assert.equal(legacy.remark, '保留复核意见；请复测')
assert.equal(legacy.reason, '验证不通过')
assert.equal(legacy.ownerChange, '评审人 → 原开发人员（上一处理人）')
const manual = bugHistoryItem({ ...activation, selected_values: {
  handler_routing: { previous_owner_id: 24, final_owner_id: 48, source_rule: 'manual_override', manual_override: true }
} }, users)
assert.equal(manual.ownerChange, '评审人 → 原开发人员（手动指定）')
assert.equal(bugHistoryItem({ action: 'claim', remark: 'handler transition (actor): None -> 48' }, users).ownerChange,
  '未分派 → 开发人员（当前操作人）')
assert.equal(bugHistoryItem({ action: 'unassign', remark: 'handler transition (none): 99 -> None' }, users).ownerChange,
  '用户 #99 → 未分派')
assert.equal(bugHistoryItem({ action: 'transfer', selected_values: {
  handler_routing: { previous_owner_id: 48, final_owner_id: 24 }
} }, users).ownerChange, '开发人员 → 评审人')
const custom = bugHistoryItem({ action: '客户现场复查', from_state_name: 'Code Review', to_state_name: '现场验证',
  reason: '请查看 submit_review 接口', remark: '记录中出现 handler transition (example): 1 -> 2' }, users)
assert.equal(custom.actionName, '客户现场复查')
assert.equal(custom.fromName, '代码评审')
assert.equal(custom.toName, '现场验证')
assert.equal(custom.reason, '请查看 submit_review 接口')
assert.equal(custom.remark, '记录中出现 handler transition (example): 1 -> 2')
assert.equal(custom.ownerChange, '')
assert.equal(bugHistoryItem({ action: 'verification_failed', actor_name: 'system',
  selected_values: { handler_routing: { previous_owner_id: 24, final_owner_id: 24 } }
}, users).ownerChange, '')
console.log('Bug history Chinese labels and handler changes passed')
