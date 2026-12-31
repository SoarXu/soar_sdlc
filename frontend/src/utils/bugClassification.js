import { splitHandlerRemark } from './workItemHistory.js'

const classificationActions = new Set(['confirm_bug_type', 'reclassify_bug_type'])

export function classificationForm(action, bugType, selectedTargetId) {
  const config = action?.form_config || {}
  const fields = config.fields || []
  if (!classificationActions.has(action?.action_key)) return { fields, direct: false }

  const choice = fields.find(field => field.field === 'bug_type')?.options?.find(option => option.value === bugType)
  const targetId = selectedTargetId || (action.routing_mode === 'manual_allowed' ? null : choice?.target_state_id)
  const direct = Boolean(targetId && config.verification_state_ids?.includes(targetId))
  if (!direct) return { fields, direct }
  const reasonKey = action.action_key === 'reclassify_bug_type' || !fields.some(field => field.field === 'remark')
    ? 'reason' : 'remark'
  return {
    direct,
    targetName: action.allowed_target_states?.find(state => state.id === targetId)?.status_name || '待验证',
    fields: fields.map(field => field.field === reasonKey
      ? { ...field, required: true, placeholder: '请说明无需代码评审的原因和复核依据' }
      : field)
  }
}

export function classificationRecord(row, typeLabel) {
  if (!classificationActions.has(row.action)) return null
  const values = row.selected_values || {}
  const typeKey = values.bug_type || values.new_bug_type
  const typeName = values.bug_type_name || (typeKey && typeLabel(typeKey)) || '未记录类型'
  const oldTypeName = values.old_bug_type && values.old_bug_type !== typeKey ? typeLabel(values.old_bug_type) : ''
  // Older operations may contain machine-generated assignment text in the remark.
  const oldRemark = splitHandlerRemark(row.remark).remark.trim()
  const oldReason = row.reason !== row.action && row.reason !== row.delegate_reason ? row.reason : ''
  const note = values.classification_note ?? (oldReason || oldRemark || '')
  const direct = values.direct_to_verification ?? ((row.to_state_name || row.to_status) === '待验证')
  return { typeKey, typeName, oldTypeName, note, direct }
}

// History is newest first. A later review or a new repair cycle supersedes the old decision.
export function currentVerification(bug, history) {
  const event = history.find(row => row.classification || row.from_state_id !== row.to_state_id)
  if (!event?.classification?.direct || event.to_state_id !== bug.current_state_id) return null
  if (event.classification.typeKey && event.classification.typeKey !== bug.bug_type) return null
  return event
}
