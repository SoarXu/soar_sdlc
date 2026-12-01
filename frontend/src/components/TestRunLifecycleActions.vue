<template>
  <span class="test-run-lifecycle-actions">
    <el-button v-if="run.status !== 'finished'" :link="link" :type="link ? 'warning' : 'primary'" :disabled="busy" @click="$emit('execute', run)">执行</el-button>
    <el-button v-if="run.status === 'running'" :link="link" :type="link ? 'success' : 'primary'" :loading="busy" @click="openComplete">完成测试单</el-button>
    <el-button v-if="run.status === 'finished'" :link="link" :type="link ? 'warning' : 'primary'" :loading="busy" @click="reopen">重新执行</el-button>
    <el-dialog v-model="visible" title="完成测试单" width="560px" append-to-body :close-on-click-modal="!busy" :close-on-press-escape="!busy" :show-close="!busy" :before-close="beforeClose">
      <p>{{ detail?.name }}</p>
      <p>{{ runSummaryText(detail?.result_summary) }}</p>
      <el-alert v-if="requiresReason" title="存在未执行、阻塞或不可用用例，完成前请填写原因。" type="warning" :closable="false" />
      <el-form label-position="top" class="completion-form" @submit.prevent="submit">
        <el-form-item label="完成原因" :required="requiresReason" :error="validation">
          <el-input v-model="reason" type="textarea" :rows="3" maxlength="2000" show-word-limit :disabled="busy" :placeholder="requiresReason ? '请说明未完成测试的原因及处理安排' : '选填'" @input="validation = ''" />
        </el-form-item>
      </el-form>
      <p class="completion-note">完成后保留执行结果和历史；调整用例或重测需先重新执行。</p>
      <template #footer><el-button :disabled="busy" @click="close">取消</el-button><el-button type="primary" :loading="busy" @click="submit">确认完成</el-button></template>
    </el-dialog>
  </span>
</template>

<script setup>
import { onBeforeUnmount } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { completeTestRun, fetchTestRun, reopenTestRun } from '../api/testRuns'
import { showActionError } from '../utils/actionFeedback'
import { createTestRunLifecycle, runSummaryText } from '../utils/testRunLifecycle'

const props = defineProps({ run: { type: Object, required: true }, link: { type: Boolean, default: true } })
const emit = defineEmits(['changed', 'execute'])
const state = createTestRunLifecycle({ fetchRun: fetchTestRun, complete: completeTestRun, reopen: reopenTestRun }, {
  onChanged: run => emit('changed', run), onExecute: run => emit('execute', run),
})
const { visible, busy, detail, reason, validation, requiresReason, close } = state
async function openComplete() {
  try { await state.openComplete(props.run) } catch (error) { showActionError(error, '测试单加载失败') }
}
async function submit() {
  try { if (await state.submit()) ElMessage.success('测试单已完成') } catch (error) { showActionError(error, '测试单完成失败') }
}
async function reopen() {
  if (busy.value) return
  try {
    await ElMessageBox.confirm('重新执行将把测试单恢复为执行中，从第一条用例开始。已有结果和历史记录会保留。', '重新执行测试单', { type: 'warning', confirmButtonText: '重新执行', cancelButtonText: '取消' })
    await state.reopen(props.run)
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') showActionError(error, '测试单重新执行失败')
  }
}
function beforeClose(done) { if (close()) done() }
onBeforeUnmount(state.dispose)
</script>

<style scoped>
.test-run-lifecycle-actions { display: inline-flex; align-items: center; gap: 12px; margin: 0 12px; }
.test-run-lifecycle-actions > .el-button { margin-left: 0; }
.completion-form { margin-top: 16px; }
.completion-note { color: var(--el-text-color-secondary); font-size: 13px; }
</style>
