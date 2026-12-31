import { userLabel } from './referenceLabels.js'

const actions = {
  create: '创建', edit: '编辑', update: '更新', claim: '认领', assign: '指派',
  transfer: '转派', unassign: '取消指派', change_handler: '变更处理人', start_iteration: '迭代启动',
  confirm_bug_type: '确认缺陷类型', reclassify_bug_type: '重新判定缺陷类型',
  submit_review: '提交评审', approve_review: '评审通过', reject_review: '评审驳回',
  submit_confirmation: '提交确认', approve_confirmation: '确认通过', reject_confirmation: '确认驳回',
  transfer_confirmation: '转移确认', change_confirmation_handler: '变更确认处理人', return_rework: '退回返工',
  complete: '完成', cancel: '取消', reactivate: '重新激活', defer: '延期', iteration_defer: '迭代延期',
  add_information: '补充信息', view_history: '查看历史',
  submit_verification: '提交验证', verification_passed: '验证通过', verification_failed: '验证不通过',
  assign_verifier: '指派验证人', transfer_verification: '转移验证', restore_verified: '恢复已验证状态',
  return_reopen: '退回打开', confirm: '确认', start_fixing: '开始修复', resolve: '解决',
  activate: '激活', suspend: '挂起', close: '关闭', void_close: '作废/关闭'
}

const specificActions = {
  requirement: { create: '创建需求', confirm: '确认完成' },
  task: { create: '创建任务' },
  bug: { create: '创建缺陷' }
}

const states = {
  'Code Review': '代码评审', pending_review: '代码评审', pending_assignment: '待分派',
  in_processing: '处理中', pending_confirmation: '待确认', completed: '已完成', canceled: '已取消',
  pending_handling: '待处理', waiting_iteration: '待开始', fixing: '修复中',
  pending_verification: '待验证', verified: '已验证', closed: '已关闭'
}

const iterationReasons = {
  created: '创建时关联', updated: '修改迭代', linked: '关联迭代', unlinked: '解除关联',
  reactivated: '重新激活', deferred: '延期', iteration_deleted: '迭代已删除',
  iteration_project_scope_removed: '项目移出迭代', requirement_updated: '关联需求变更',
  import_updated: '导入更新', requirement_import_updated: '关联需求导入更新',
  linked_task_created: '创建关联任务', test_case_bug_created: '从测试用例创建缺陷',
  test_run_bug_created: '从测试单创建缺陷'
}

export function iterationReasonName(value) {
  return Object.hasOwn(iterationReasons, value) ? iterationReasons[value] : value || '-'
}

const assignmentRules = {
  actor: '当前操作人', explicit_owner: '手动指定', manual_override: '手动指定',
  previous_handler: '上一处理人', project_role: '按项目角色分派', project_owner: '项目负责人',
  requirement_owner: '需求负责人', source_owner: '来源负责人', task_confirmation: '任务确认人',
  creator: '创建人', last_resolver: '上次修复人', test_executor: '测试执行人',
  test_case_default_tester: '用例默认测试人', bug_verifier: '缺陷验证人',
  bug_verifier_if_pending_verification: '缺陷验证人', eligible_original_handler: '原处理人'
}

export function workItemStateName(value) {
  return Object.hasOwn(states, value) ? states[value] : value || '-'
}

// The backend appends this suffix after any free-form remark when ownership changes.
export function splitHandlerRemark(remark = '') {
  const text = remark || ''
  const match = /(?:^|; )handler transition \(([\w:.-]+)\): (\d+|None|null) -> (\d+|None|null)\s*$/.exec(text)
  if (!match) return { remark: text }
  return { remark: text.slice(0, match.index), rule: match[1], from: match[2], to: match[3] }
}

function ownerName(users, id) {
  if (!id) return '未分派'
  const label = userLabel(users, id)
  return label === '#' + id ? '用户 ' + label : label
}

function ownerChange(row, users, suffix) {
  const routing = row.selected_values?.handler_routing
  if (!suffix.rule && !(routing && Object.hasOwn(routing, 'previous_owner_id') &&
    (Object.hasOwn(routing, 'final_owner_id') || row.next_owner_id != null))) return ''
  const from = Number(routing?.previous_owner_id ?? suffix.from) || null
  const to = Number(row.next_owner_id ?? routing?.final_owner_id ?? suffix.to) || null
  if (from === to) return ''
  const rule = routing?.manual_override ? 'manual_override' : (routing?.source_rule || suffix.rule || '').split(':')[0]
  const ruleName = Object.hasOwn(assignmentRules, rule) ? assignmentRules[rule] : ''
  const next = row.next_owner_name || ownerName(users, to)
  return ownerName(users, from) + ' → ' + next + (ruleName ? '（' + ruleName + '）' : '')
}

export function workItemHistoryItem(row, users = [], objectType = row.object_type) {
  const suffix = splitHandlerRemark(row.remark)
  const labels = specificActions[objectType] || {}
  const actionName = Object.hasOwn(labels, row.action) ? labels[row.action]
    : Object.hasOwn(actions, row.action) ? actions[row.action] : row.action_name || row.action
  return {
    ...row,
    actionName,
    actor_name: actorName(row),
    fromName: workItemStateName(row.from_state_name || row.from_status),
    toName: workItemStateName(row.to_state_name || row.to_status),
    reason: historyReason(row),
    remark: suffix.remark,
    ownerChange: ownerChange(row, users, suffix)
  }
}

function historyReason({ action, reason }) {
  if (reason === action) return ''
  if (action === 'restore_verified' && reason === 'user_requested_restore') return '按用户要求恢复'
  return reason
}

function actorName(row) {
  return !row.actor_name || row.actor_name === 'system' ? '系统' : row.actor_name
}

export function workItemHistory(objectType, operations, edits, users) {
  const statuses = operations.map(row => ({
    ...workItemHistoryItem(row, users, objectType),
    key: 'status-' + row.id,
    type: 'status',
    time: row.effective_time || row.create_time,
    actor: actorName(row)
  }))
  const audits = edits.map(row => {
    const isCreation = row.action === 'create_linked_task'
    return {
      key: 'audit-' + row.id,
      type: 'audit',
      time: row.create_time,
      actor: actorName(row),
      actionName: isCreation ? '创建关联任务' : '编辑',
      isCreation,
      changes: Object.entries(row.after_data || {})
        .filter(([, value]) => !isCreation || (value != null && value !== ''))
        .map(([field, newValue]) => ({ field, oldValue: row.before_data?.[field], newValue }))
    }
  })
  return [...statuses, ...audits].sort((a, b) => new Date(a.time) - new Date(b.time))
}
