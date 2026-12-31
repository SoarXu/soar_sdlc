<template>
  <el-drawer v-model="visible" title="AI 执行详情" size="min(940px, 96vw)" append-to-body destroy-on-close
             :before-close="beforeClose" @closed="emit('closed')">
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-skeleton v-if="!batch && !error" :rows="5" animated />
    <template v-if="batch">
      <div class="heading">
        <strong>{{ batch.title }}</strong>
        <el-tag :type="colors[batch.state] || 'info'">{{ labels[batch.state] }}</el-tag>
        <el-button link :disabled="busy || preview" @click="refresh">刷新</el-button>
      </div>
      <p class="meta">
        {{ batch.project_name }} · {{ sources[batch.source] }}
        <span v-if="batch.deployment"> #{{ batch.deployment }}</span>
        · {{ batch.actor_name }} · {{ batch.created.replace('T', ' ') }}
      </p>
      <section v-if="batch.summary" class="summary">
        <strong>执行总结</strong>
        <div>{{ batch.summary }}</div>
        <div v-if="byEnvironment.length > 1" class="environments">
          <div v-for="env in byEnvironment" :key="env.id"><strong>{{ env.name }}</strong> · {{ env.text }}</div>
        </div>
        <div v-if="issues.length" class="issues">
          <strong>问题与建议</strong>
          <div v-for="task in issues.slice(0, 3)" :key="task.id" class="reason">
            <el-button link type="primary" :disabled="busy" @click="report.inspect(task)">#{{ task.case_id }}</el-button>
            {{ task.title }} · {{ task.reason }}
          </div>
          <el-button v-if="issues.length > 3" link type="primary" @click="view = 'issues'">查看全部 {{ issues.length }} 条问题</el-button>
        </div>
      </section>
      <section v-else class="summary">
        <strong>已结束 {{ batch.completed }} / {{ batch.total }} 条</strong>
        <span class="meta"> · {{ batch.counts.running }} 条执行中 · {{ batch.counts.queued }} 条排队中</span>
        <el-progress :percentage="batch.progress" />
        <div class="meta">全部用例结束后自动生成总结。</div>
      </section>
      <div class="options">
        <strong>用例明细</strong>
        <el-radio-group v-model="view" size="small" aria-label="筛选用例明细" :disabled="busy">
          <el-radio-button value="all">全部 {{ batch.total }}</el-radio-button>
          <el-radio-button value="issues">有问题 {{ issues.length }}</el-radio-button>
          <el-radio-button v-if="!batch.run_closed" value="pending">待确认 {{ batch.pending }}</el-radio-button>
        </el-radio-group>
      </div>
      <el-table :data="tasks" row-key="id" empty-text="没有匹配的用例">
        <el-table-column label="测试用例" min-width="165">
          <template #default="{ row }">
            <div v-if="batch.project_count > 1" class="meta">{{ row.project_name }}</div>
            <div>#{{ row.case_id }} {{ row.title }}</div>
            <div class="meta">{{ row.node_name || '已移除环境' }} · {{ row.account_name || '未指定账号' }}</div>
            <div v-if="outcomes[row.id]?.error && !row.decision" class="write-error">{{ outcomes[row.id].error }}</div>
            <div v-if="outcomes[row.id]?.bug_error" class="write-error">已写入，自动提 Bug 失败，{{ outcomes[row.id].bug_error }}</div>
            <div v-if="outcomes[row.id]?.bug_id" class="meta">已创建 Bug #{{ outcomes[row.id].bug_id }}</div>
          </template>
        </el-table-column>
        <el-table-column label="AI 结果" width="100">
          <template #default="{ row }">
            <el-tag :type="colors[row.state] || 'info'">{{ labels[row.state] }}</el-tag>
            <el-progress v-if="row.state === 'running'" :percentage="row.progress" :stroke-width="4" />
            <div v-if="row.has_image">
              <el-button link type="primary" class="view-shot" :loading="loadingImage === row.id" :disabled="busy"
                         @click="showImage(row)">看截图</el-button>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="预期与实际" min-width="210">
          <template #default="{ row }">
            <div class="evidence-line" :class="{ clamp: !expanded[row.id] }"><span>预期</span>{{ row.expected || '未填写' }}</div>
            <div class="evidence-line" :class="{ clamp: !expanded[row.id] }"><span>实际</span>{{ actualText(row) }}</div>
            <el-button v-if="row.expected?.length > 32 || actualText(row).length > 32" link type="primary" size="small"
                       :aria-expanded="!!expanded[row.id]" @click="expanded[row.id] = !expanded[row.id]">
              {{ expanded[row.id] ? '收起' : '展开' }}
            </el-button>
          </template>
        </el-table-column>
        <el-table-column :label="editable ? '确认结果' : '正式记录'" :width="editable ? 180 : 100">
          <template #default="{ row }">
            <el-tag v-if="row.decision" :type="decisionColors[row.decision]" effect="plain">
              {{ isManualPass(row, row.decision) ? '人工通过' : decisions[row.decision] }}
            </el-tag>
            <el-button-group v-else-if="editable && reviewable(row)" :aria-label="'确认用例 ' + row.case_id + ' 的结果'">
              <el-button v-for="(label, result) in decisions" :key="result" size="small"
                         :type="drafts[row.id]?.result === result ? decisionColors[result] : 'default'"
                         :aria-pressed="drafts[row.id]?.result === result" :disabled="busy || !canDecide(row, result)"
                         :title="isManualPass(row, result) ? '已人工核实业务正常，可复核通过' : '再次点击取消选择'"
                         @click="choose(row, result)">{{ label }}</el-button>
            </el-button-group>
            <span v-else>{{ reviewable(row) ? '未确认' : '—' }}</span>
            <el-input v-if="drafts[row.id] && (drafts[row.id].result !== 'passed' || row.state !== 'passed')"
                      v-model="drafts[row.id].note" class="note" type="textarea" :autosize="{ minRows: 1, maxRows: 4 }"
                      maxlength="1000" :disabled="busy" :aria-label="'用例 ' + row.case_id + ' 复核意见'"
                      :placeholder="noteLabels[drafts[row.id].result]" />
          </template>
        </el-table-column>
        <el-table-column label="操作" :width="canRetry || batch.tasks.some(t => t.can_cancel) ? 140 : 100" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" :disabled="busy" @click="report.inspect(row)">查看报告</el-button>
            <el-button v-if="row.can_cancel" link :disabled="busy" @click="cancel(row)">取消</el-button>
            <el-button v-else-if="canRetry && !inFlight(row) && !batch.run_closed" link :disabled="busy" @click="retry(row)">重试</el-button>
          </template>
        </el-table-column>
      </el-table>
      <AgentTaskReport ref="report" :batch="batch" @confirmed="changed(true)" />
    </template>
    <template v-if="editable" #footer>
      <div class="confirm-bar">
        <el-button v-if="passable.length" link type="primary" :disabled="busy"
                   @click="drafts = selectPassing(tasks, drafts)">选中 AI 通过项（{{ passable.length }}）</el-button>
        <span v-if="!selected.length" class="meta">选择结果后可统一写入</span>
        <span v-else-if="missingNotes" class="write-error">请补充 {{ missingNotes }} 条失败原因</span>
        <span v-else class="meta">已选 {{ selected.length }} 条{{ hiddenCount ? '，含筛选外 ' + hiddenCount + ' 条' : '' }}</span>
        <el-button v-if="selected.length" link :disabled="busy" @click="drafts = {}">清空选择</el-button>
        <el-button type="primary" :disabled="busy || !selected.length || !!missingNotes || !!error" @click="preview = true">
          提交确认{{ selected.length ? '（' + selected.length + '）' : '' }}
        </el-button>
      </div>
    </template>
  </el-drawer>
  <el-dialog v-model="preview" title="核对确认结果" width="min(560px, 94vw)" append-to-body destroy-on-close
             :show-close="!busy" :close-on-click-modal="false" :close-on-press-escape="!busy">
    <p class="review-summary">将写入 {{ selected.length }} 条正式测试记录。{{ decisionSummary }}</p>
    <el-alert v-if="overrides" type="info" :closable="false" show-icon
              :title="overrides + ' 条 AI 异常用例选择了人工通过，请确认已核实。原始 AI 结果会保留。'"
              :description="batch?.deployment ? '已启用的发布门禁仍要求 AI 回归通过。' : ''" />
    <el-alert v-if="selected.some(item => item.result === 'failed')" type="warning" :closable="false" show-icon
              title="启用自动提 Bug 的项目会为失败用例创建 Bug。" />
    <div class="review-list">
      <div v-for="item in selected" :key="item.row.id" class="review-entry">
        <el-tag :type="decisionColors[item.result]" size="small">
          {{ isManualPass(item.row, item.result) ? '人工通过' : decisions[item.result] }}
        </el-tag>
        <div>
          <div v-if="batch?.project_count > 1" class="meta">{{ item.row.project_name }}</div>
          #{{ item.row.case_id }} {{ item.row.title }}
          <span v-if="isManualPass(item.row, item.result)" class="meta"> · 原结果为{{ labels[item.row.state] }}</span>
          <div v-if="item.note" class="meta">{{ item.note }}</div>
        </div>
      </div>
    </div>
    <template #footer>
      <el-button :disabled="busy" @click="preview = false">返回修改</el-button>
      <el-button type="primary" :loading="busy" :disabled="!selected.length || !!missingNotes || !!error" @click="submit">
        {{ busy ? '正在写入 ' + written + ' / ' + selected.length : '确认写入' }}
      </el-button>
    </template>
  </el-dialog>
  <el-image-viewer v-if="image" :url-list="[image]" teleported hide-on-click-modal @close="image = ''" />
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { http } from '../api/http'
import { labels, colors, decisions, sources, inFlight, reviewable, message, environmentResults } from '../utils/agentExecution'
import { actualText, canDecide, canSelectPass, isManualPass, pendingDecisions, selectPassing, writeDecisions } from '../utils/agentConfirmation'
import AgentTaskReport from './AgentTaskReport.vue'

const props = defineProps({ batchId: { type: String, required: true }, allowRetry: Boolean, runId: Number })
const emit = defineEmits(['closed', 'changed', 'confirmed', 'retry'])
const visible = ref(true), error = ref(''), busy = ref(false), batch = ref(null), report = ref(null), view = ref('all')
const drafts = ref({}), outcomes = ref({}), preview = ref(false), written = ref(0)
const image = ref(''), loadingImage = ref(null), expanded = ref({})
const decisionColors = { passed: 'success', failed: 'danger', blocked: 'warning' }
const noteLabels = { failed: '失败原因（必填）', blocked: '阻塞原因（选填）', passed: '复核说明（选填）' }
const editable = computed(() => !!batch.value?.pending && !batch.value.run_closed)
const issues = computed(() => batch.value?.tasks.filter(t => t.reason) || [])
const byEnvironment = computed(() => environmentResults(batch.value.tasks))
const tasks = computed(() => {
  if (view.value === 'issues') return issues.value
  if (view.value === 'pending') return batch.value.tasks.filter(reviewable)
  return batch.value.tasks
})
const canRetry = computed(() => props.allowRetry && (props.runId || null) === batch.value.run_id)
const selected = computed(() => pendingDecisions(batch.value, drafts.value))
const passable = computed(() => tasks.value.filter(row => !drafts.value[row.id] && canSelectPass(row)))
const overrides = computed(() => selected.value.filter(item => isManualPass(item.row, item.result)).length)
const missingNotes = computed(() => selected.value.filter(item => item.result === 'failed' && !item.note).length)
const hiddenCount = computed(() => selected.value.filter(item => !tasks.value.includes(item.row)).length)
const decisionSummary = computed(() => Object.keys(decisions).map(result => {
  const count = selected.value.filter(item => item.result === result).length
  return count ? decisions[result] + ' ' + count + ' 条' : ''
}).filter(Boolean).join('，'))
let seq = 0, timer, loading = false
async function refresh() {
  const id = ++seq
  loading = true
  try {
    const { data } = await http.get('/automation/batches/' + props.batchId)
    if (id !== seq) return
    const completed = inFlight(batch.value) && !inFlight(data)
    batch.value = data
    drafts.value = Object.fromEntries(selected.value.map(({ row }) => [row.id, drafts.value[row.id]]))
    if (data.run_closed && view.value === 'pending') view.value = 'all'
    error.value = ''
    if (completed) emit('changed')
  } catch (e) {
    if (id === seq) {
      if ([403, 404].includes(e.response?.status)) batch.value = null
      error.value = message(e)
    }
  } finally { if (id === seq) loading = false }
}
function changed(confirmed = false) {
  if (confirmed) emit('confirmed')
  emit('changed')
  refresh()
}
async function showImage(row) {
  loadingImage.value = row.id
  try {
    const { data } = await http.get('/automation/tasks/' + row.id)
    if (loadingImage.value !== row.id || !visible.value || data.batch !== props.batchId) return
    if (data.report?.image) image.value = 'data:image/jpeg;base64,' + data.report.image
    else ElMessage.warning('本次执行未保存截图')
  } catch (e) { if (loadingImage.value === row.id) ElMessage.error(message(e)) }
  finally { if (loadingImage.value === row.id) loadingImage.value = null }
}
async function cancel(row) {
  if (busy.value) return
  busy.value = true
  try {
    await ElMessageBox.confirm('已执行的操作无法撤销，确定取消这条用例的后续执行吗？', '取消执行')
    await http.post('/automation/tasks/' + row.id + '/cancel')
    changed()
  } catch (e) { if (e !== 'cancel' && e !== 'close') ElMessage.error(message(e)) }
  finally { busy.value = false }
}
function choose(row, result) {
  if (busy.value || !editable.value || !canDecide(row, result)) return
  const current = drafts.value[row.id]
  if (current?.result === result) delete drafts.value[row.id]
  else drafts.value[row.id] = { result, note: result === 'passed' ? '' : current?.note || '' }
}
async function submit() {
  if (busy.value || error.value || !preview.value || !selected.value.length || missingNotes.value) return
  const entries = selected.value
  busy.value = true
  written.value = 0
  try {
    const results = await writeDecisions(entries, async (id, payload) => {
      const { data } = await http.post('/automation/tasks/' + id + '/confirm', payload)
      return data
    }, count => { written.value = count })
    Object.assign(outcomes.value, results)
    let saved = 0
    for (const { row, result } of entries) {
      if (results[row.id]?.decision !== result) continue
      row.decision = result
      delete drafts.value[row.id]
      saved++
    }
    const bugErrors = Object.values(results).filter(item => item.bug_error).length
    if (saved === entries.length) ElMessage.success('已写入 ' + saved + ' 条正式测试记录')
    else ElMessage.warning('已写入 ' + saved + ' 条，另有 ' + (entries.length - saved) + ' 条需核对')
    if (bugErrors) ElMessage.warning(bugErrors + ' 条记录自动提 Bug 失败，请查看报告')
    if (saved) emit('confirmed')
    emit('changed')
    preview.value = false
    await refresh()
  } catch (e) { ElMessage.error(e.message || message(e)) }
  finally { busy.value = false }
}
async function beforeClose(done) {
  if (busy.value) return
  if (selected.value.length) {
    try {
      await ElMessageBox.confirm('关闭后将丢弃尚未提交的确认结果和意见。', '还有未提交的结果',
        { confirmButtonText: '放弃并关闭', cancelButtonText: '继续编辑', type: 'warning' })
    } catch { return }
  }
  done()
}
function retry(row) {
  beforeClose(() => {
    emit('retry', row)
    visible.value = false
  })
}
onMounted(() => {
  refresh()
  timer = setInterval(() => {
    if (!document.hidden && !busy.value && !preview.value && !loading && (inFlight(batch.value) || error.value)) refresh()
  }, 5000)
})
onUnmounted(() => { seq++; clearInterval(timer) })
</script>

<style scoped>
.heading, .options { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.heading strong { font-size: 18px; overflow-wrap: anywhere; }
.heading .el-button { margin-left: auto; }
.meta { color: var(--el-text-color-secondary); font-size: 13px; }
.meta { margin-top: 4px; }
.summary { background: var(--el-fill-color-light); padding: 12px 16px; border-radius: 6px; line-height: 1.8; font-size: 14px; }
.summary .el-progress { margin-top: 8px; }
.issues { margin-top: 8px; }
.environments { display: flex; flex-wrap: wrap; gap: 4px 20px; margin-top: 6px; font-size: 13px; }
.reason, .clamp { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.evidence-line { font-size: 13px; line-height: 1.6; white-space: pre-line; overflow-wrap: anywhere; }
.evidence-line + .evidence-line { margin-top: 3px; }
.evidence-line span { color: var(--el-text-color-secondary); margin-right: 8px; }
.view-shot { font-size: 13px; margin-top: 6px; }
.options { justify-content: space-between; margin: 20px 0 8px; }
.note, .write-error { margin-top: 6px; }
.write-error { color: var(--el-color-danger); font-size: 13px; overflow-wrap: anywhere; }
.confirm-bar { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: 8px 14px; }
.confirm-bar > .el-button { margin: 0; }
.confirm-bar > .el-button.is-link.el-button--primary { margin-right: auto; }
.confirm-bar > span { margin: 0; }
.review-summary { margin: 0 0 12px; }
.review-list { margin-top: 10px; max-height: 45vh; overflow: auto; }
.review-entry { display: flex; gap: 10px; padding: 10px 0; border-bottom: 1px solid var(--el-border-color-lighter); overflow-wrap: anywhere; }
.review-entry .el-tag { flex-shrink: 0; }
.review-entry .meta { white-space: pre-wrap; }
</style>
