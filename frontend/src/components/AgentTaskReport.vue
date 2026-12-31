<template>
  <el-dialog v-model="showReport" title="执行报告" append-to-body destroy-on-close @closed="reset" width="min(720px, 94vw)">
    <template v-if="detail">
      <strong>#{{ detail.id }} {{ detail.title }} · {{ labels[detail.state] }}</strong>
      <p>{{ batch.actor_name }} · {{ task.node_name }}{{ task.account_name ? ' / ' + task.account_name : '' }} · {{ detail.started?.replace('T',' ') || '尚未开始' }}</p>
      <el-collapse><el-collapse-item title="查看下发的测试步骤"><pre>{{ detail.prompt }}</pre></el-collapse-item></el-collapse>
      <p v-if="detail.report?.message">{{ detail.report.message }}</p>
      <p v-if="detail.deployment">关联部署 #{{ detail.deployment }}</p>
      <p v-if="detail.report?.cached_plan" class="sub">已复用此前通过的执行计划</p>
      <section v-if="detail.report?.diagnosis" class="diagnosis">
        <strong>AI 失败分析（供参考）</strong>
        <div>{{ detail.report.diagnosis }}</div>
      </section>
      <details v-for="(h,i) in detail.report?.history" :key="i">
        <summary>第 {{ i + 1 }} 次尝试 · {{ labels[h.state] }} {{ h.image ? '· 查看截图' : '' }}</summary>
        <p>{{ h.message }} {{ h.diagnosis }}</p>
        <el-image v-if="h.image" class="evidence" fit="contain" :src="jpeg(h.image)"
                  :preview-src-list="[jpeg(h.image)]" preview-teleported />
      </details>
      <p v-if="detail.report?.bug_id">已创建 Bug #{{ detail.report.bug_id }}</p>
      <p v-if="detail.report?.bug_error">自动提 Bug 失败 · {{ detail.report.bug_error }}</p>
      <el-table :data="detail.report?.steps || []" empty-text="尚无步骤结果">
        <el-table-column prop="description" label="步骤" />
        <el-table-column prop="expected" label="预期" />
        <el-table-column prop="actual" label="实际" />
        <el-table-column label="状态" width="80"><template #default="{row}">{{ stepLabels[row.status] || row.status }}</template></el-table-column>
      </el-table>
      <section v-if="detail.report?.image" class="proof">
        <strong>执行结束时的页面截图</strong> <span class="sub">点击查看原图</span>
        <el-image class="evidence" fit="contain" alt="测试结束时的浏览器画面"
                  :src="jpeg(detail.report.image)" :preview-src-list="[jpeg(detail.report.image)]" preview-teleported />
      </section>
      <p v-else-if="reviewable(detail)" class="sub">本次执行未保存页面截图。</p>
      <p v-if="detail.decision">{{ isManualPass(detail, detail.decision) ? '已人工复核通过' : '已确认' + decisions[detail.decision] }} · 确认人 #{{ detail.confirmed_by }} {{ detail.report.note }}</p>
      <template v-else-if="reviewable(detail) && !batch.run_closed">
        <p>确认后将写入正式测试记录，并保留本次 AI 报告。</p>
        <el-radio-group v-model="decision">
          <el-radio value="passed">{{ detail.state === 'passed' ? '通过' : '人工复核通过' }}</el-radio>
          <el-radio value="failed">失败</el-radio>
          <el-radio value="blocked">阻塞</el-radio>
        </el-radio-group>
        <p v-if="isManualPass(detail, decision)" class="sub">
          请确认已人工核实用例通过。原始 AI 结果和证据将保留。{{ detail.deployment ? '已启用的发布门禁仍要求 AI 回归通过。' : '' }}
        </p>
        <el-input v-model="note" type="textarea" maxlength="1000" placeholder="填写复核意见，失败时必填" />
        <p><el-button type="primary" :loading="busy" :disabled="!decision || (decision === 'failed' && !note.trim())" @click="confirm">确认写入</el-button></p>
      </template>
      <p v-else-if="reviewable(detail) && batch.run_closed">测试单已结束或不可用，报告仅供查看。</p>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref, onUnmounted } from 'vue'
import { ElMessage } from 'element-plus'
import { http } from '../api/http'
import { labels, decisions, inFlight, reviewable, message } from '../utils/agentExecution'
import { confirmationPayload, isManualPass } from '../utils/agentConfirmation'

const props = defineProps({ batch: { type: Object, required: true } })
const emit = defineEmits(['confirmed'])
const detail = ref(null), task = ref(null), showReport = ref(false), busy = ref(false)
const decision = ref(''), note = ref('')
const jpeg = value => 'data:image/jpeg;base64,' + value
const stepLabels = { success: '通过', error: '异常', running: '执行中' }
let seq = 0, timer
async function inspect(row, polling = false) {
  const id = ++seq
  try {
    const { data } = await http.get('/automation/tasks/' + row.id)
    if (id !== seq || data.batch !== props.batch.batch) return
    detail.value = data
    if (!polling) {
      task.value = row
      decision.value = note.value = ''
      showReport.value = true
    }
    if (inFlight(data)) timer = setTimeout(() => {
      if (showReport.value && id === seq) inspect(row, true)
    }, 5000)
  } catch (e) { if (id === seq) ElMessage.error(message(e)) }
}
function reset() {
  seq++
  clearTimeout(timer)
  detail.value = task.value = null
}
onUnmounted(reset)
async function confirm() {
  if (busy.value) return
  busy.value = true
  try {
    const payload = confirmationPayload(detail.value, decision.value, note.value.trim())
    const { data } = await http.post('/automation/tasks/' + detail.value.id + '/confirm', payload)
    if (data.bug_error) ElMessage.warning('自动提 Bug 失败，' + data.bug_error)
    if (data.bug_id) ElMessage.success('已创建 Bug #' + data.bug_id)
    showReport.value = false
    emit('confirmed')
    ElMessage.success('已写入测试记录')
  } catch (e) { ElMessage.error(message(e)) }
  finally { busy.value = false }
}
defineExpose({ inspect })
</script>

<style scoped>
.diagnosis { margin:16px 0; padding:12px 16px; background:var(--el-color-warning-light-9); white-space:pre-wrap; overflow-wrap:anywhere; line-height:1.7; }
.proof, details { margin: 16px 0; }
summary { cursor: pointer; }
.evidence { display: block; width: 100%; height: min(320px, 40vh); margin-top: 8px; background: var(--el-fill-color-light); }
.sub { font-size: 12px; color: var(--el-text-color-secondary); }
pre { white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
