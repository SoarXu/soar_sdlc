<template>
  <el-dialog v-model="visible" title="合并检查策略" width="min(490px, 94vw)" :close-on-click-modal="false">
    <strong>{{ link?.full_name }}</strong>
    <el-form :disabled="saving" label-position="left" label-width="auto">
      <h3>提交检查</h3>
      <p>逐条检查合并请求中的提交，跳过纯合并提交。</p>
      <el-form-item label="所有有效提交必须关联工作项">
        <el-switch :model-value="form.require_work_item" @change="setWorkItem" />
      </el-form-item>
      <el-form-item label="所有有效提交必须通过代码评审">
        <el-switch v-model="form.require_code_review" @change="value => { if (value) form.require_work_item = true }" />
      </el-form-item>
      <h3>合并检查</h3>
      <p>合并请求必须处于打开状态，且 Git 平台确认可以合并。</p>
      <el-form-item label="合并请求必须通过 Jenkins 验证">
        <el-switch v-model="form.require_build" />
      </el-form-item>
      <p>发起或更新合并请求时，只检查最新代码版本的验证结果，无需逐条验证提交。关闭此项不会停用自动构建。</p>
    </el-form>
    <el-alert type="info" :closable="false" title="保存后将重新检查未合并的请求。Git 平台的分支保护规则保持不变。" />
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="save">保存配置</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { setMergePolicy } from '../../api/delivery'
import { showActionError } from '../../utils/actionFeedback'

const emit = defineEmits(['changed'])
const visible = ref(false)
const link = ref(null)
const form = ref({})
const saving = ref(false)
function open(row) {
  link.value = row
  form.value = { ...row.merge_policy }
  visible.value = true
}
async function setWorkItem(value) {
  if (!value && form.value.require_code_review) {
    try { await ElMessageBox.confirm('关闭工作项关联检查将同时关闭代码评审检查，是否继续？', '确认关闭') }
    catch { return }
    form.value.require_code_review = false
  }
  form.value.require_work_item = value
}
async function save() {
  saving.value = true
  try {
    await setMergePolicy(link.value.repository_id, form.value)
    visible.value = false
    emit('changed')
    ElMessage.success('合并策略已保存')
  } catch (error) { showActionError(error, '保存合并策略失败') }
  finally { saving.value = false }
}
defineExpose({ open })
</script>

<style scoped>
h3 { margin: 16px 0 6px; font-size: 14px; color: var(--el-text-color-primary); }
h3 + p { margin-top: 0; }
p { margin: 4px 0 10px; font-size: 13px; line-height: 1.6; color: var(--el-text-color-secondary); }
.el-form-item { margin-bottom: 4px; }
:deep(.el-form-item__content) { justify-content: flex-end; }
</style>
