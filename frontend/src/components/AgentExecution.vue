<template>
  <el-button type="primary" plain @click="open">{{ run ? 'AI 批量执行' : 'AI 执行' }}</el-button>
  <el-drawer v-model="visible" title="AI 自动化测试" size="min(840px, 96vw)" append-to-body destroy-on-close @closed="close">
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <el-tabs v-model="tab">
      <el-tab-pane label="执行测试" name="run">
        <el-alert v-if="run?.status === 'finished'" title="测试单已完成，仅可查看报告" :closable="false" />
        <template v-else>
          <el-form label-position="top">
            <el-form-item label="执行节点与目标环境">
              <el-select v-model="nodeId" placeholder="请选择测试环境">
                <el-option v-for="n in activeNodes" :key="n.id" :value="n.id" :disabled="!n.online"
                           :label="n.name + ' · ' + n.target + (n.online ? '' : '（离线）')" />
              </el-select>
              <span v-if="!activeNodes.length">当前项目没有执行节点，请联系管理员配置。</span>
            </el-form-item>
            <el-form-item label="浏览器模式">
              <el-radio-group v-model="mode">
                <el-radio value="headless">后台执行</el-radio>
                <el-radio value="headed">在节点上显示浏览器</el-radio>
              </el-radio-group>
            </el-form-item>
            <el-form-item v-if="run" label="选择用例（每批最多 100 条）">
              <el-button link type="primary" @click="selected = cases.slice(0, 100).map(c => c.test_case_id)">选择前 100 条</el-button>
              <el-button link @click="selected = []">清空</el-button>
              <el-checkbox-group v-model="selected" :max="100" class="cases">
                <el-checkbox v-for="c in cases" :key="c.id" :value="c.test_case_id">#{{ c.test_case_id }} {{ c.title }}</el-checkbox>
              </el-checkbox-group>
            </el-form-item>
            <p v-else>{{ item.title }}</p>
          </el-form>
          <el-alert type="warning" :closable="false" title="执行会操作目标系统，并将用例和页面内容提供给节点配置的模型。请使用脱敏数据和专用测试账号。" />
          <p><el-button type="primary" :loading="busy" :disabled="!ready" @click="submit(selected)">开始执行（{{ selected.length }}）</el-button></p>
        </template>
      </el-tab-pane>
      <el-tab-pane label="任务与报告" name="history">
        <div class="toolbar">
          <span>{{ active }} 条排队或执行中 · {{ pending }} 条待确认</span>
          <el-button link @click="refresh">刷新</el-button>
          <el-button :disabled="!pages.length" link @click="pages.pop(); refresh()">上一页</el-button>
          <el-button :disabled="tasks.length < 100" link @click="pages.push(tasks.at(-1).id); refresh()">下一页</el-button>
        </div>
        <el-table :data="tasks" row-key="id" empty-text="暂无执行记录">
          <el-table-column label="用例 / 任务" min-width="170">
            <template #default="{row}">
              <strong>{{ row.title }}</strong>
              <div class="sub">#{{ row.id }} · {{ row.created.replace('T',' ') }}</div>
              <div class="sub">{{ nodes.find(n => n.id === row.node_id)?.name }} · 批次 {{ row.batch.slice(0,8) }}</div>
            </template>
          </el-table-column>
          <el-table-column label="执行状态" width="138">
            <template #default="{row}">
              <el-tag :type="colors[row.state] || 'info'">{{ labels[row.state] }}</el-tag>
              <el-progress v-if="row.state === 'running'" :percentage="row.progress" />
            </template>
          </el-table-column>
          <el-table-column label="正式记录" width="110">
            <template #default="{row}">{{ row.decision ? decisions[row.decision] : reviewable(row) ? '待确认' : '—' }}</template>
          </el-table-column>
          <el-table-column label="操作" width="145">
            <template #default="{row}">
              <el-button link type="primary" @click="inspect(row)">查看报告</el-button>
              <el-button v-if="inFlight(row)" link :disabled="busy" @click="cancel(row)">取消</el-button>
              <el-button v-else-if="!run || run.status !== 'finished'" link :disabled="busy" @click="retry(row)">重试</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
      <el-tab-pane v-if="admin" label="节点管理" name="nodes">
        <p>每个节点绑定一个测试地址。节点密钥仅在注册时显示一次。</p>
        <el-form label-position="top">
          <el-form-item label="节点名称"><el-input v-model.trim="name" maxlength="80" placeholder="例如 QA 浏览器节点" /></el-form-item>
          <el-form-item label="测试入口地址"><el-input v-model.trim="target" placeholder="https://qa.example.org/" /></el-form-item>
          <el-button type="primary" :loading="busy" :disabled="!name || !target" @click="register">注册节点</el-button>
        </el-form>
        <p v-if="token">请立即保存至节点环境变量 SDLC_AGENT_TOKEN<el-input type="password" show-password readonly :model-value="token" /></p>
        <div v-for="n in activeNodes" :key="n.id" class="toolbar">
          <span>{{ n.name }} · {{ n.target }} · {{ n.online ? '在线' : '离线' }}</span>
          <el-button link type="danger" @click="revoke(n)">撤销节点</el-button>
        </div>
      </el-tab-pane>
    </el-tabs>
    <el-dialog v-model="showReport" title="执行报告" append-to-body width="min(720px, 94vw)">
      <template v-if="detail">
        <strong>#{{ detail.id }} {{ detail.title }} · {{ labels[detail.state] }}</strong>
        <p>发起人 #{{ detail.actor_id }} · {{ detail.started?.replace('T',' ') || '尚未开始' }}</p>
        <el-collapse><el-collapse-item title="查看下发的测试步骤"><pre>{{ detail.prompt }}</pre></el-collapse-item></el-collapse>
        <p v-if="detail.report?.message">{{ detail.report.message }}</p>
        <el-table :data="detail.report?.steps || []" empty-text="尚无步骤结果">
          <el-table-column prop="description" label="步骤" />
          <el-table-column prop="expected" label="预期" />
          <el-table-column prop="actual" label="实际" />
          <el-table-column label="状态" width="80"><template #default="{row}">{{ stepLabels[row.status] || row.status }}</template></el-table-column>
        </el-table>
        <p v-if="detail.decision">已确认{{ decisions[detail.decision] }} · 确认人 #{{ detail.confirmed_by }} {{ detail.report.note }}</p>
        <template v-else-if="reviewable(detail) && run?.status !== 'finished' && (detail.run_id || null) === (run?.id || null)">
          <p>确认后将写入正式测试记录，并保留本次 AI 报告。</p>
          <el-radio-group v-model="decision">
            <el-radio value="passed" :disabled="detail.state !== 'passed'">通过</el-radio>
            <el-radio value="failed">失败</el-radio>
            <el-radio value="blocked">阻塞</el-radio>
          </el-radio-group>
          <el-input v-model="note" type="textarea" maxlength="1000" placeholder="填写复核意见，失败时必填" />
          <p><el-button type="primary" :loading="busy" :disabled="!decision || (decision === 'failed' && !note.trim())" @click="confirm">确认写入</el-button></p>
        </template>
        <p v-else-if="detail.run_id && !run">请在所属测试单 #{{ detail.run_id }} 内确认结果。</p>
      </template>
    </el-dialog>
  </el-drawer>
</template>

<script setup>
import { computed, ref, onUnmounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { http } from '../api/http'

const props = defineProps({ projectId: Number, run: Object, item: Object })
const emit = defineEmits(['confirmed'])
const visible = ref(false), tab = ref('run'), error = ref(''), busy = ref(false)
const nodes = ref([]), tasks = ref([]), pages = ref([]), admin = ref(false)
const nodeId = ref(null), mode = ref('headless'), selected = ref([])
const name = ref(''), target = ref(''), token = ref('')
const detail = ref(null), showReport = ref(false), decision = ref(''), note = ref('')
const labels = { queued: '排队中', running: '执行中', passed: 'AI 通过', review: '需复核', blocked: '执行阻塞', cancelled: '已取消' }
const colors = { running: 'primary', passed: 'success', review: 'warning', blocked: 'danger' }
const stepLabels = { success: '通过', error: '异常', running: '执行中' }
const decisions = { passed: '通过', failed: '失败', blocked: '阻塞' }
const cases = computed(() => props.run?.cases.filter(c => c.test_case_available) || [])
const activeNodes = computed(() => nodes.value.filter(n => n.enabled))
const ready = computed(() => selected.value.length && activeNodes.value.some(n => n.id === nodeId.value && n.online))
const inFlight = row => ['queued', 'running'].includes(row.state)
const reviewable = row => !row.decision && ['passed', 'review', 'blocked'].includes(row.state)
const active = computed(() => tasks.value.filter(inFlight).length)
const pending = computed(() => tasks.value.filter(reviewable).length)
const api = '/automation'
let timer, seq = 0, loading = false, changed = false
const message = e => typeof e.response?.data?.detail === 'string' ? e.response.data.detail : '自动化服务不可用，请检查连接和配置'

async function refresh() {
  const id = ++seq
  loading = true
  try {
    const params = { case_id: props.item?.id, run_id: props.run?.id, before: pages.value.at(-1) }
    const { data } = await http.get(api + '/projects/' + props.projectId, { params })
    if (id !== seq) return
    nodes.value = data.nodes
    admin.value = data.admin
    tasks.value = data.tasks
    if (!nodeId.value) nodeId.value = data.nodes.find(n => n.online)?.id
    error.value = ''
    if (showReport.value && inFlight(detail.value)) await inspect(detail.value, true)
  } catch (e) { if (id === seq) error.value = message(e) }
  finally { if (id === seq) loading = false }
}
function open() {
  visible.value = true
  tab.value = props.run?.status === 'finished' ? 'history' : 'run'
  selected.value = props.item ? [props.item.id] : []
  pages.value = []
  refresh()
  timer = setInterval(() => { if (!document.hidden && !loading && !busy.value) refresh() }, 5000)
}
function close() {
  clearInterval(timer)
  seq++
  token.value = ''
  showReport.value = false
  if (changed) { changed = false; emit('confirmed') }
}
onUnmounted(() => { clearInterval(timer); seq++ })
async function act(fn) {
  if (busy.value) return
  busy.value = true
  try { await fn(); await refresh() }
  catch (e) { if (e !== 'cancel' && e !== 'close') ElMessage.error(message(e)) }
  finally { busy.value = false }
}
function register() {
  act(async () => {
    const { data } = await http.post(api + '/nodes', { project_id: props.projectId, name: name.value, target: target.value })
    nodeId.value = data.id
    token.value = data.token
    name.value = target.value = ''
  })
}
function revoke(node) {
  act(async () => {
    await ElMessageBox.confirm('撤销后节点将停止领取任务，未完成任务将取消。', '撤销 ' + node.name)
    await http.delete(api + '/nodes/' + node.id)
    token.value = ''
    nodeId.value = null
  })
}
function submit(ids) {
  act(async () => {
    const node = nodes.value.find(n => n.id === nodeId.value)
    await ElMessageBox.confirm('将在 ' + node.target + ' 执行 ' + ids.length + ' 条用例。请确认目标为授权测试环境。', '开始 AI 测试')
    await http.post(api + '/tasks', { node_id: node.id, case_ids: ids, run_id: props.run?.id, mode: mode.value })
    pages.value = []
    tab.value = 'history'
    ElMessage.success('已加入执行队列')
  })
}
function retry(row) {
  if (row.run_id && !props.run) return ElMessage.info('请在所属测试单中重试')
  selected.value = [row.case_id]
  mode.value = row.mode
  nodeId.value = row.node_id
  tab.value = 'run'
}
function cancel(row) {
  act(async () => {
    await ElMessageBox.confirm('已执行的操作无法撤销，确定取消后续执行吗？', '取消任务')
    await http.post(api + '/tasks/' + row.id + '/cancel')
  })
}
async function inspect(row, polling = false) {
  try {
    const { data } = await http.get(api + '/tasks/' + row.id)
    if (polling && detail.value?.id !== row.id) return
    detail.value = data
    if (!polling) {
      decision.value = note.value = ''
      showReport.value = true
    }
  } catch (e) { if (!polling) ElMessage.error(message(e)) }
}
function confirm() {
  act(async () => {
    await http.post(api + '/tasks/' + detail.value.id + '/confirm', { result: decision.value, note: note.value })
    changed = true
    showReport.value = false
    ElMessage.success('已写入测试记录')
  })
}
</script>

<style scoped>
.cases { width: 100%; display: grid; max-height: 280px; overflow: auto; }
.toolbar { display: flex; align-items: center; gap: 14px; margin: 16px 0; overflow-wrap: anywhere; }
.toolbar span { flex: 1; }
.sub { font-size: 12px; color: var(--el-text-color-secondary); }
pre { white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
