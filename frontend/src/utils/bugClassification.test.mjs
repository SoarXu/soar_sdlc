import assert from 'node:assert/strict'
import { classificationForm, classificationRecord, currentVerification } from './bugClassification.js'

const action = {
  action_key: 'confirm_bug_type',
  routing_mode: 'automatic',
  form_config: {
    verification_state_ids: [21],
    fields: [
      { field: 'bug_type', options: [
        { value: 'issue', target_state_id: 11 },
        { value: 'custom', target_state_id: 21 }
      ] },
      { field: 'remark', required: false }
    ]
  },
  allowed_target_states: [{ id: 21, status_name: '等待测试复核' }]
}
const direct = classificationForm(action, 'custom')
assert.equal(direct.fields[1].required, true)
assert.equal(direct.direct, true)
assert.equal(direct.targetName, '等待测试复核')
assert.equal(classificationForm(action, 'issue').fields[1].required, false)
assert.equal(classificationForm(action, null).direct, false)
assert.equal(action.form_config.fields[1].required, false)
const manual = { ...action, routing_mode: 'manual_allowed' }
assert.equal(classificationForm(manual, 'custom', null).direct, false)
assert.equal(classificationForm(manual, 'custom', 11).direct, false)
assert.equal(classificationForm(manual, 'issue', 21).direct, true)
assert.equal(classificationForm({ ...action, action_key: 'edit' }, 'custom').direct, false)

const label = key => ({ issue: '代码问题', custom: '被改名的类型' }[key] || key)
const row = {
  action: 'confirm_bug_type', from_state_id: 11, to_state_id: 21, to_state_name: '等待测试复核',
  actor_name: '处理人', reason: 'confirm_bug_type', remark: 'handler transition (x): 1 -> 2',
  selected_values: {
    old_bug_type: 'issue', bug_type: 'custom', bug_type_name: '环境问题',
    direct_to_verification: true, classification_note: '请使用新配置重新测试'
  }
}
const record = classificationRecord(row, label)
assert.equal(record.typeName, '环境问题')
assert.equal(record.oldTypeName, '代码问题')
assert.equal(record.note, '请使用新配置重新测试')
assert.equal(record.direct, true)
const legacy = classificationRecord({ ...row, to_state_name: '待验证',
  selected_values: { bug_type_name: '无法复现' } }, label)
assert.equal(legacy.direct, true)
assert.equal(legacy.note, '')
assert.equal(classificationRecord({ action: 'transfer' }, label), null)
const reclassified = classificationRecord({ ...row, action: 'reclassify_bug_type', reason: '对照原需求，符合设计',
  selected_values: { new_bug_type: 'custom', direct_to_verification: false } }, label)
assert.equal(reclassified.note, '对照原需求，符合设计')
assert.equal(reclassified.direct, false)
const bug = { current_state_id: 21, bug_type: 'custom' }
const recent = { ...row, classification: record }
assert.equal(currentVerification(bug, [{ action: 'transfer', from_state_id: 21, to_state_id: 21 }, recent]), recent)
assert.equal(currentVerification({ ...bug, current_state_id: 11 }, [recent]), null)
assert.equal(currentVerification({ ...bug, bug_type: 'issue' }, [recent]), null)
assert.equal(currentVerification(bug, [{ action: 'approve_review', from_state_id: 15, to_state_id: 21 }, recent]), null)
