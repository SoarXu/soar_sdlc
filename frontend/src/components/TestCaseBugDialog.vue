<template>
  <el-dialog v-model="visible" title="提交 Bug" width="820px" style="max-width: calc(100vw - 32px)"
    :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving" :before-close="beforeClose" destroy-on-close>
    <el-skeleton v-if="loading" :rows="5" animated />
    <el-result v-else-if="error" icon="warning" title="暂时无法提交 Bug" :sub-title="error">
      <template #extra><el-button @click="retry">重试</el-button></template>
    </el-result>
    <el-form v-else label-position="top" :disabled="saving" :inert="saving" @submit.prevent="submit">
      <el-form-item label="Bug 标题" required><el-input v-model="form.title" /></el-form-item>
      <div class="form-grid">
        <el-form-item label="Bug 类型"><el-select v-model="form.bug_type"><el-option v-for="option in bugTypeOptions" :key="option.value" :label="option.label" :value="option.value" /></el-select></el-form-item>
        <el-form-item label="严重程度"><el-select v-model="form.severity"><el-option v-for="level in levels" :key="level.value" :label="level.label" :value="level.value" /></el-select></el-form-item>
        <el-form-item label="优先级"><el-select v-model="form.priority"><el-option v-for="level in levels" :key="level.value" :label="level.label" :value="level.value" /></el-select></el-form-item>
      </div>
      <el-form-item label="重现步骤"><RichTextPasteEditor v-model="form.reproduce_steps" /></el-form-item>
      <el-form-item label="实际结果"><RichTextPasteEditor v-model="form.actual_result" /></el-form-item>
      <el-alert v-if="submitError" :title="submitError" type="error" :closable="false" show-icon />
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="close">取消</el-button>
      <el-button v-if="!error" type="primary" :disabled="loading" :loading="saving" @click="submit">保存</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { fetchTestCase, fetchTestCaseExecutions, createBugFromTestCase } from '../api/testCases'
import { createBugFromTestRunCase } from '../api/testRuns'
import { createTestCaseBug } from '../utils/useTestCaseBug'
import { useBugTypes } from '../utils/useBugTypes'
import RichTextPasteEditor from './RichTextPasteEditor.vue'

const emit = defineEmits(['created'])
const { bugTypeOptions } = useBugTypes()
const levels = [{ value: '1', label: '① 最高' }, { value: '2', label: '② 高' }, { value: '3', label: '③ 中' }, { value: '4', label: '④ 低' }, { value: '5', label: '⑤ 最低' }]
const { visible, loading, saving, error, submitError, form, open, retry, close, dispose, submit } = createTestCaseBug({
  fetchCase: fetchTestCase, fetchHistory: fetchTestCaseExecutions,
  createCaseBug: createBugFromTestCase, createRunCaseBug: createBugFromTestRunCase,
}, { onCreated: bug => { ElMessage.success('Bug 已提交'); emit('created', bug) } })
function beforeClose(done) { if (close()) done() }
onBeforeUnmount(dispose)
defineExpose({ open, close })
</script>
