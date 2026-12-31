<template>
  <el-dialog v-model="visible" :title="`执行测试单${run?.name ? ` · ${run.name}` : ''}`" width="1040px"
    class="test-run-execution-dialog" style="max-width: calc(100vw - 32px)" top="5vh"
    :close-on-click-modal="false" :close-on-press-escape="false" :show-close="!busy" :before-close="beforeClose" destroy-on-close>
    <el-alert v-if="finishError" :title="finishError" type="error" :closable="false" show-icon />
    <div v-if="total && !complete" class="run-execution-progress">
      <div class="run-execution-progress-line">
        <strong role="status" aria-live="polite">第 {{ currentIndex + 1 }} 个用例，共 {{ total }} 个</strong>
        <span>已保存 {{ savedCount }} 个<span v-if="skippedCount">，已跳过 {{ skippedCount }} 个</span></span>
      </div>
      <el-progress :percentage="Math.round((savedCount + skippedCount) / total * 100)" :show-text="false" :stroke-width="6" />
      <div v-if="testCase" class="run-execution-case-heading">
        <el-tag effect="plain">#{{ testCase.id }}</el-tag><h3>{{ testCase.title }}</h3>
      </div>
    </div>

    <div ref="body" v-loading="loading" class="run-execution-body" :aria-busy="loading">
      <el-result v-if="complete" :icon="skippedCount ? 'info' : 'success'" title="本轮执行结束"
        :sub-title="`共 ${total} 个用例，已保存 ${savedCount} 个${skippedCount ? `，跳过 ${skippedCount} 个` : ''}`" />
      <el-result v-else-if="error" icon="warning" title="暂时无法执行此用例" :sub-title="error">
        <template #extra><el-button :disabled="loading" @click="retry">重试</el-button></template>
      </el-result>
      <el-empty v-else-if="!loading && !total" description="此测试单尚未选择用例，请先选择用例" />
      <el-form v-else-if="testCase" :key="current.id" label-position="top" :disabled="busy || loading">
        <div class="run-execution-context">
          <div><span class="run-execution-label">前置条件</span><div class="rich-text" v-html="safeTestCaseHtml(testCase.precondition)"></div></div>
          <el-form-item label="执行时间"><el-date-picker v-model="form.execute_time" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" /></el-form-item>
        </div>
        <el-table :data="form.steps_result_json" border class="run-execution-steps">
          <el-table-column label="步骤" min-width="220"><template #default="{ row }"><div class="rich-text" v-html="safeExecutionCellHtml(row.step, row.rich_content)"></div></template></el-table-column>
          <el-table-column label="预期" min-width="220"><template #default="{ row }"><div class="rich-text" v-html="safeExecutionCellHtml(row.expected, row.rich_content)"></div></template></el-table-column>
          <el-table-column label="测试结果" width="130"><template #default="{ row }"><el-select v-model="row.result" aria-label="测试结果" :disabled="busy || loading"><el-option v-for="option in resultOptions" :key="option.value" :label="option.label" :value="option.value" /></el-select></template></el-table-column>
          <el-table-column label="实际情况" min-width="240"><template #default="{ row }"><div :inert="busy || loading"><RichTextPasteEditor :model-value="safeExecutionActualHtml(row)" placeholder="选填，可输入文字或粘贴截图" @update:model-value="updateExecutionActual(row, $event)" /></div></template></el-table-column>
        </el-table>
        <div class="run-execution-history">
          <h4>历史执行记录 <span>{{ history.length }} 次</span></h4>
          <p v-if="!history.length" class="run-execution-empty-history">暂无执行记录</p>
          <el-collapse v-else>
            <el-collapse-item v-for="item in history" :key="item.id" :name="item.id" :title="historyTitle(item)">
              <template #title><span>{{ historyTitle(item) }}<TestRunHistorySource :execution="item" /></span></template>
              <el-table :data="item.steps_result_json || []" border>
                <el-table-column label="步骤" min-width="200"><template #default="{ row }"><div class="rich-text" v-html="safeExecutionCellHtml(row.step, row.rich_content)"></div></template></el-table-column>
                <el-table-column label="预期" min-width="200"><template #default="{ row }"><div class="rich-text" v-html="safeExecutionCellHtml(row.expected, row.rich_content)"></div></template></el-table-column>
                <el-table-column label="测试结果" width="100"><template #default="{ row }">{{ resultLabel(row.result) }}</template></el-table-column>
                <el-table-column label="实际情况" min-width="220"><template #default="{ row }"><ExecutionActual :row="row" :execution-id="item.id" /></template></el-table-column>
              </el-table>
            </el-collapse-item>
          </el-collapse>
        </div>
      </el-form>
    </div>

    <template #footer>
      <div class="run-execution-footer">
        <span v-if="testCase && !complete">保存后自动进入下一条用例</span><span v-else></span>
        <div>
          <el-button :disabled="saving" :loading="finishing" @click="close">{{ complete && !finishError ? '关闭' : '结束执行' }}</el-button>
          <el-button v-if="current && !complete" :disabled="busy || loading" @click="skipCurrent">跳过此用例</el-button>
          <el-button v-if="testCase && !complete" type="primary" :loading="saving" :disabled="finishing || loading || !!error" @click="saveCurrent">{{ currentIndex + 1 === total ? '保存并结束本轮' : '保存并执行下一条' }}</el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { fetchTestRun, updateTestRunCase, startTestRunExecutionSession, finishTestRunExecutionSession } from '../api/testRuns'
import { fetchTestCase, fetchTestCaseExecutions } from '../api/testCases'
import { showActionError } from '../utils/actionFeedback'
import { createTestRunExecution } from '../utils/useTestRunExecution'
import ExecutionActual from './ExecutionActual.vue'
import { safeExecutionActualHtml, safeExecutionCellHtml, safeTestCaseHtml, updateExecutionActual } from '../utils/testCaseRichText'
import RichTextPasteEditor from './RichTextPasteEditor.vue'
import TestRunHistorySource from './TestRunHistorySource.vue'

const emit = defineEmits(['saved'])
const state = createTestRunExecution({ fetchRun: fetchTestRun, fetchCase: fetchTestCase, fetchHistory: fetchTestCaseExecutions, saveCase: updateTestRunCase, startSession: startTestRunExecutionSession, finishSession: finishTestRunExecutionSession }, { onSaved: () => emit('saved') })
const { visible, loading, saving, finishing, finishError, run, total, currentIndex, current, testCase, history, error, savedCount, skippedCount, complete, form, retry, close } = state
const busy = computed(() => saving.value || finishing.value)
const body = ref(null)
const resultOptions = [{ label: '通过', value: 'passed' }, { label: '失败', value: 'failed' }, { label: '阻塞', value: 'blocked' }, { label: '忽略', value: 'ignored' }]
function resultLabel(result) { return resultOptions.find(option => option.value === result)?.label || '-' }
function historyTitle(item) { return `${new Date(item.execute_time).toLocaleString('zh-CN', { hour12: false })}，结果为 ${resultLabel(item.result)}` }
async function saveCurrent() {
  try { await state.save() } catch (error) { showActionError(error, '执行结果保存失败，已保留当前填写内容') }
}
async function skipCurrent() { await state.skip() }
async function beforeClose(done) { if (await close()) done() }
watch(currentIndex, async () => { await nextTick(); if (body.value) body.value.scrollTop = 0 })
onBeforeUnmount(state.dispose)
defineExpose({ open: state.open })
</script>

<style scoped>
.run-execution-progress { padding: 0 0 18px; border-bottom: 1px solid var(--el-border-color-lighter); margin-bottom: 18px; }
.run-execution-progress-line { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px; }
.run-execution-progress-line strong { color: var(--el-color-primary); font-size: 16px; }
.run-execution-progress-line > span { color: var(--el-text-color-secondary); }
.run-execution-body { max-height: 65vh; min-height: 140px; overflow: auto; }
.run-execution-case-heading { display: flex; align-items: flex-start; gap: 10px; margin-top: 16px; }
.run-execution-case-heading h3 { margin: 0; font-size: 17px; line-height: 1.6; overflow-wrap: anywhere; }
.run-execution-context { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 24px; margin-bottom: 16px; }
.run-execution-label { display: block; color: var(--el-text-color-secondary); font-size: 13px; margin-bottom: 8px; }
.run-execution-context .rich-text { min-height: 0; max-height: 140px; overflow: auto; padding: 10px 12px; background: var(--el-fill-color-light); border-radius: 4px; }
.run-execution-context .el-form-item { margin-bottom: 0; }
.run-execution-history { margin-top: 22px; }
.run-execution-history h4 { margin: 0 0 10px; }
.run-execution-history h4 span { font-weight: 400; color: var(--el-text-color-secondary); margin-left: 8px; }
.run-execution-empty-history { color: var(--el-text-color-secondary); margin: 0 0 8px; }
.run-execution-footer { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.run-execution-footer > span { font-size: 13px; color: var(--el-text-color-secondary); }
@media (max-width: 700px) {
  .run-execution-context { grid-template-columns: 1fr; gap: 16px; }
  .run-execution-progress-line, .run-execution-footer { align-items: flex-start; flex-direction: column; }
  .run-execution-footer > div { display: flex; flex-wrap: wrap; gap: 8px; }
  .run-execution-footer .el-button { margin-left: 0; }
}
</style>
