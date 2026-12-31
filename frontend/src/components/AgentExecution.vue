<template>
  <el-button v-if="!autoOpen" type="primary" plain @click="open">
    {{ run || selectedCases ? 'AI 批量执行' : 'AI 执行' }}{{ selectedCases ? '（' + selectedCases.length + '）' : '' }}
  </el-button>
  <el-drawer v-model="visible" title="AI 自动化测试" size="min(890px, 96vw)" append-to-body destroy-on-close @closed="close">
    <el-tabs v-model="tab">
      <el-tab-pane label="执行测试" name="run">
        <el-alert v-if="error" type="error" :title="error" :closable="false" />
        <el-alert v-if="run?.status === 'finished'" title="测试单已完成，仅可查看报告" :closable="false" />
        <template v-else-if="loaded">
          <el-alert v-if="!multipleProjects && !nodes.length" type="info" title="当前项目没有测试环境，请联系管理员配置。" :closable="false" />
          <template v-if="run || selectedCases">
            <div class="bulk">
              <el-select v-if="multipleProjects" :model-value="bulk.project_id" aria-label="统一设置的项目" @change="resetBulk">
                <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
              </el-select>
              <span v-else>统一设置</span>
              <AgentRoutePicker :row="bulk" v-bind="optionsFor(bulk)" />
              <el-button plain type="primary" :disabled="!bulkRows.length || !!problem(bulk)" @click="applyAll">{{ multipleProjects ? '应用到本项目已选' : '应用到已选' }}</el-button>
            </div>
            <p class="sub">{{ multipleProjects ? '每条用例只能使用所属项目的环境和账号。统一设置仅应用于上方选中的项目。' : '可按用例分别选择系统。切换测试环境时，原账号会清空。' }}</p>
            <div class="selection">
              <el-checkbox :model-value="allSelected" :indeterminate="!!chosen.length && !allSelected"
                           :disabled="!rows.length" @change="selectAll">{{ rows.length > 100 ? '选择前 100 条' : '全选' }}</el-checkbox>
              <span>已选 {{ chosen.length }} / {{ rows.length }} 条</span>
              <el-button v-if="chosen.length" link @click="selectAll(false)">清空</el-button>
              <span v-if="invalid" class="warning">{{ invalid }} 条配置待完善</span>
            </div>
            <div class="grid head"><span>测试用例</span><span>测试环境</span><span>测试账号</span></div>
            <div class="case-list">
              <div v-for="row in currentRows" :key="row.case_id" class="grid entry">
                <el-checkbox v-model="row.selected" :disabled="!row.selected && chosen.length >= 100">
                  <span v-if="multipleProjects" class="project-name">{{ projectById.get(row.project_id)?.name }}</span>
                  #{{ row.case_id }} {{ row.title }}
                </el-checkbox>
                <AgentRoutePicker :row="row" v-bind="optionsFor(row)" />
                <div v-if="row.selected && problem(row)" class="warning row-warning">{{ problem(row) }}</div>
              </div>
              <el-empty v-if="!rows.length" description="测试单中暂无可执行的用例" :image-size="72" />
            </div>
            <el-pagination v-if="rows.length > 10" v-model:current-page="page" :total="rows.length" :page-size="10" layout="prev, pager, next" />
          </template>
          <template v-else-if="rows.length">
            <p><strong>{{ item.title }}</strong></p>
            <div class="single">
              <span>测试环境</span><span>测试账号</span>
              <AgentRoutePicker :row="rows[0]" v-bind="optionsFor(rows[0])" />
            </div>
            <p v-if="problem(rows[0])" class="warning">{{ problem(rows[0]) }}</p>
          </template>
          <div v-if="targets.length" class="targets">
            <div v-for="n in targets" :key="n.id">{{ n.name }} · {{ n.target }} · {{ n.service }} / {{ n.model }} · {{ n.count }} 条</div>
          </div>
          <div class="settings">
            <el-radio-group v-model="mode" aria-label="浏览器模式">
              <el-radio value="headless">后台执行</el-radio>
              <el-radio value="headed">在 Agent 服务器上显示浏览器</el-radio>
            </el-radio-group>
            <el-tooltip content="取消勾选后，当前配置仅用于本次执行。">
              <el-checkbox v-model="remember">记住每条用例的环境和账号</el-checkbox>
            </el-tooltip>
          </div>
          <el-alert type="warning" :closable="false" title="执行会操作目标系统，并将用例和页面内容提供给对应模型。请使用脱敏数据和专用测试账号。" />
          <p><el-button type="primary" :loading="busy" :disabled="!chosen.length || !!invalid || !!error" @click="submit">开始执行（{{ chosen.length }}）</el-button></p>
        </template>
        <el-skeleton v-else-if="!error" :rows="4" animated />
      </el-tab-pane>
      <el-tab-pane v-if="!selectedCases" label="任务与报告" name="history">
        <AgentBatchList v-if="tab === 'history'" compact :project-id="projectId" :run-id="run?.id" :case-id="item?.id"
                        :initial-batch="justSubmitted" @confirmed="changed = true" @retry="retry" />
      </el-tab-pane>
      <el-tab-pane v-if="admin && projects.length === 1" label="环境管理" name="nodes">
        <AgentNodes v-if="tab === 'nodes'" :project-id="projects[0].id" @changed="refresh" />
      </el-tab-pane>
    </el-tabs>
  </el-drawer>
  <AgentBatchDetail v-if="selectedCases && justSubmitted" :batch-id="justSubmitted" allow-retry
                    @closed="visible = false" @confirmed="changed = true" @retry="retry" />
</template>

<script setup>
import { computed, ref, onMounted, onUnmounted, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import AgentNodes from './AgentNodes.vue'
import AgentBatchList from './AgentBatchList.vue'
import AgentBatchDetail from './AgentBatchDetail.vue'
import AgentRoutePicker from './AgentRoutePicker.vue'
import { http } from '../api/http'
import { initialRoutes, libraryRoutes, routeProblem, payloadFor, message } from '../utils/agentExecution'

const props = defineProps({ projectId: Number, run: Object, item: Object, selectedCases: Array, autoOpen: Boolean })
const emit = defineEmits(['confirmed', 'submitted', 'closed'])
const visible = ref(false), tab = ref('run'), error = ref(''), busy = ref(false), loaded = ref(false)
const rows = ref([]), bulk = ref({}), projects = ref([])
const admin = ref(false), page = ref(1), mode = ref('headless'), remember = ref(true), justSubmitted = ref(null)
const multipleProjects = computed(() => projects.value.length > 1)
const projectById = computed(() => new Map(projects.value.map(p => [p.id, p])))
const nodes = computed(() => projects.value.flatMap(p => p.nodes.map(n => ({
  ...n, name: multipleProjects.value ? p.name + ' / ' + n.name : n.name,
}))))
function optionsFor(row) {
  const p = projectById.value.get(row.project_id)
  return { nodes: p?.nodes || [], accounts: p?.accounts || [], loginTarget: p?.login_target }
}
const currentRows = computed(() => rows.value.slice((page.value - 1) * 10, page.value * 10))
const chosen = computed(() => rows.value.filter(row => row.selected))
const allSelected = computed(() => chosen.value.length === Math.min(rows.value.length, 100) && !!rows.value.length)
const bulkRows = computed(() => chosen.value.filter(row => row.project_id === bulk.value.project_id))
function problem(row) {
  const { nodes, accounts } = optionsFor(row)
  return routeProblem(row, nodes, accounts)
}
const invalid = computed(() => chosen.value.filter(row => problem(row)).length)
const targets = computed(() => nodes.value.map(n => ({
  ...n, count: chosen.value.filter(row => row.node_id === n.id).length,
})).filter(n => n.count))
let timer, seq = 0, loading = false, changed = false, submitted = false

function resetBulk(projectId) {
  const available = projectById.value.get(projectId).nodes
  bulk.value = { project_id: projectId, node_id: available.length === 1 ? available[0].id : null, account_id: null }
}
function seed() {
  if (props.selectedCases) {
    rows.value = libraryRoutes(props.selectedCases, projects.value)
  } else {
    const project = projects.value[0]
    const cases = props.run
      ? props.run.cases.filter(c => c.test_case_available).map(c => ({ case_id: c.test_case_id, title: c.title, selected: false }))
      : [{ case_id: props.item.id, title: props.item.title, selected: true }]
    rows.value = initialRoutes(cases.map(c => ({ ...c, project_id: project.id })), project.nodes, project.preferences || [])
  }
  resetBulk(rows.value[0]?.project_id ?? projects.value[0].id)
}
async function refresh() {
  const id = ++seq
  loading = true
  try {
    const params = { include_tasks: false }
    if (!loaded.value) Object.assign(params, { case_id: props.item?.id, run_id: props.run?.id })
    const { data } = props.selectedCases
      ? await http.post('/automation/case-options', { case_ids: props.selectedCases.map(c => c.id) })
      : await http.get('/automation/projects/' + props.projectId, { params })
    if (id !== seq) return
    if (props.selectedCases && data.projects.some(p => p.case_ids.some(cid =>
      (props.projectId || props.selectedCases.find(c => c.id === cid)?.project_id) !== p.id))) {
      error.value = '用例所属项目已变化，请刷新列表后重新选择'
      return
    }
    projects.value = props.selectedCases ? data.projects : [{ ...data, id: props.projectId, nodes: data.nodes.filter(n => n.enabled) }]
    admin.value = data.admin
    if (!loaded.value) seed()
    loaded.value = true
    error.value = ''
  } catch (e) { if (id === seq) error.value = message(e) }
  finally { if (id === seq) loading = false }
}
function open() {
  if (props.selectedCases?.length > 100) return ElMessage.warning('每批最多执行 100 条用例，请减少选择')
  visible.value = true
  loaded.value = false
  error.value = ''
  submitted = false
  justSubmitted.value = null
  remember.value = true
  page.value = 1
  tab.value = props.run?.status === 'finished' ? 'history' : 'run'
  refresh()
  timer = setInterval(() => {
    if (tab.value === 'run' && !justSubmitted.value && !document.hidden && !loading && !busy.value) refresh()
  }, 15000)
}
function close() {
  clearInterval(timer)
  seq++
  justSubmitted.value = null
  if (submitted) emit('submitted')
  if (changed) { changed = false; emit('confirmed') }
  emit('closed')
}
onMounted(() => { if (props.autoOpen) open() })
watch(tab, value => { if (value !== 'history') justSubmitted.value = null })
onUnmounted(() => { clearInterval(timer); seq++ })
function selectAll(checked) {
  rows.value.forEach((row, index) => { row.selected = checked && index < 100 })
}
function applyAll() {
  for (const row of bulkRows.value) Object.assign(row, { node_id: bulk.value.node_id, account_id: bulk.value.account_id })
}
async function submit() {
  if (busy.value || !chosen.value.length || invalid.value) return
  busy.value = true
  try {
    const payload = payloadFor(chosen.value, props.run?.id, mode.value, remember.value)
    const list = targets.value.map(n => n.name + '（' + n.target + '）' + n.count + ' 条').join('\n')
    await ElMessageBox.confirm('将执行 ' + chosen.value.length + ' 条用例，请确认以下站点均为授权测试环境。\n' + list,
      '开始 AI 测试', { confirmButtonText: '开始执行', customClass: 'agent-confirm' })
    const { data } = await http.post('/automation/tasks', payload)
    justSubmitted.value = data.batch
    if (props.selectedCases) submitted = true
    else tab.value = 'history'
    ElMessage.success('已加入执行队列')
  } catch (e) {
    if (e !== 'cancel' && e !== 'close') { ElMessage.error(message(e)); refresh() }
  } finally { busy.value = false }
}
function retry(task) {
  const index = rows.value.findIndex(row => row.case_id === task.case_id)
  if (index < 0) return ElMessage.warning('用例已不在可执行范围内')
  selectAll(false)
  Object.assign(rows.value[index], { selected: true, node_id: task.node_id, account_id: task.account_id })
  page.value = Math.floor(index / 10) + 1
  mode.value = task.mode
  justSubmitted.value = null
  tab.value = 'run'
  refresh()
}
</script>

<style scoped>
.bulk, .single, .grid { display: grid; align-items: center; gap: 12px; }
.bulk { grid-template-columns: minmax(0, auto) minmax(0, 1fr) minmax(0, 1fr) auto; }
.bulk > .el-select:first-child { min-width: 122px; max-width: 180px; }
.project-name { display: block; font-size: 12px; color: var(--el-text-color-secondary); }
.single { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.grid { grid-template-columns: minmax(0, 1.35fr) repeat(2, minmax(0, 1fr)); padding: 10px 12px; }
.head { color: var(--el-text-color-secondary); background: var(--el-fill-color-light); }
.entry { border-bottom: 1px solid var(--el-border-color-lighter); }
.entry .el-checkbox { height: auto; margin: 0; min-width: 0; }
.entry :deep(.el-checkbox__label) { white-space: normal; overflow-wrap: anywhere; }
.case-list { max-height: 38vh; overflow-y: auto; }
.selection, .settings { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin: 12px 0; }
.selection .el-checkbox { margin: 0; }
.settings { justify-content: space-between; }
.sub, .targets { font-size: 13px; color: var(--el-text-color-secondary); line-height: 1.6; overflow-wrap: anywhere; }
.targets { margin-top: 14px; }
.warning { font-size: 13px; color: var(--el-color-danger); }
.row-warning { grid-column: 2 / -1; }
:global(.agent-confirm .el-message-box__message) { white-space: pre-line; overflow-wrap: anywhere; max-height: 50vh; overflow-y: auto; }
@media (max-width: 650px) {
  .bulk, .grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .bulk > span, .bulk > .el-select:first-child, .bulk .el-button, .entry .el-checkbox, .row-warning { grid-column: 1 / -1; }
  .head { display: none; }
}
</style>
