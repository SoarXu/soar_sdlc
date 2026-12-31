<template>
  <el-card shadow="never" v-loading="busy" class="policy">
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-tabs v-if="info" v-model="tab">
      <el-tab-pane label="测试环境" name="nodes">
        <AgentNodes :project-id="projectId" @changed="load(false)" />
      </el-tab-pane>
      <el-tab-pane label="测试数据与账号" name="data">
        <el-form label-position="top">
          <el-form-item label="测试变量">
            <el-input v-model="variables" type="textarea" :rows="5" />
            <small v-pre>填写 JSON，例如 {"city":"上海"}。用例中写 {{city}} 即可引用。变量会出现在报告中，请勿填写密码。</small>
          </el-form-item>
          <el-checkbox v-if="info.has_login" v-model="form.clear_login">清除旧版项目登录态</el-checkbox>
        </el-form>
        <el-button type="primary" @click="save">保存测试数据</el-button>
        <AgentAccounts :info="info" :path="path" @changed="load(false)" />
      </el-tab-pane>
      <el-tab-pane label="执行策略" name="policy">
        <el-form label-position="top">
          <el-form-item label="失败或阻塞后自动重试次数">
            <el-input-number v-model="form.retries" :min="0" :max="3" :precision="0" />
          </el-form-item>
          <p>重试会再次操作测试系统，仅用于可重复执行的用例。</p>
          <p>每次执行结束时自动保存当前页面截图，包括失败和重试。失败时会调用模型分析最近的步骤和错误信息，可能产生额外费用。请使用脱敏测试数据。</p>
          <div v-for="s in switches" :key="s[0]" class="option">
            <el-switch v-model="form[s[0]]" :aria-label="s[1]" /> {{ s[1] }}
          </div>
        </el-form>
      </el-tab-pane>
      <el-tab-pane label="部署后回归" name="cd">
        <p>同一测试环境的所有流水线共用策略。从下一次 QA 部署成功开始，SDLC 自动下发测试单中的全部用例。回滚和生产部署不会触发。</p>
        <el-form label-position="top">
          <el-form-item label="CD 测试环境">
            <el-select v-model="rule.environment_id" no-data-text="请先在交付管理中配置测试环境">
              <el-option v-for="e in info.environments" :key="e.id" :value="e.id" :label="e.name + ' · CD Job #' + e.job_id" />
            </el-select>
          </el-form-item>
          <el-form-item label="测试环境">
            <el-select v-model="rule.node_id" @change="rule.account_id = null">
              <el-option v-for="n in info.nodes" :key="n.id" :value="n.id" :label="n.name + ' · ' + n.target" />
            </el-select>
          </el-form-item>
          <el-form-item label="测试账号">
            <el-select v-model="rule.account_id" clearable :value-on-clear="null" :placeholder="info.has_login ? '沿用旧版登录配置' : '不登录'">
              <el-option v-for="a in info.accounts?.filter(a => a.node_id === rule.node_id)" :key="a.id" :value="a.id" :label="a.name" />
            </el-select>
          </el-form-item>
          <el-form-item label="未完成的测试单">
            <el-select v-model="rule.run_id" filterable>
              <el-option v-for="r in info.runs" :key="r.id" :value="r.id" :label="r.name + ' #' + r.id" />
            </el-select>
          </el-form-item>
          <el-checkbox v-model="rule.gate">回归未全部确认通过时阻止关联发布测试证据及生产部署</el-checkbox>
          <p><el-button type="primary" :disabled="!rule.node_id || !rule.run_id || !rule.environment_id" @click="enable">启用部署后回归</el-button>
          <el-button @click="load(false)">刷新</el-button></p>
        </el-form>
        <el-table :data="info.rules" empty-text="尚未启用回归策略">
          <el-table-column label="环境 / 测试单" min-width="150">
            <template #default="{row}">{{ info.environments.find(e => e.id === row.environment_id)?.name || row.environment_id }} · <router-link :to="'/test-runs/' + row.run_id">测试单 #{{ row.run_id }}</router-link></template>
          </el-table-column>
          <el-table-column label="测试账号"><template #default="{row}">{{ info.accounts?.find(a => a.id === row.account_id)?.name || '—' }}</template></el-table-column>
          <el-table-column label="发布拦截" width="100"><template #default="{row}">{{ row.gate ? '已启用' : '未启用' }}</template></el-table-column>
          <el-table-column label="最近调度" min-width="160"><template #default="{row}">{{ row.error || (row.batch ? '部署 #' + row.deployment + ' · 批次 ' + row.batch.slice(0,8) : '等待新部署或Agent 服务上线') }}</template></el-table-column>
          <el-table-column width="130"><template #default="{row}">
            <el-button v-if="row.batch" link type="primary" @click="retry(row)">重跑</el-button>
            <el-button type="danger" link @click="disable(row)">停用</el-button>
          </template></el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>
    <el-button v-if="info && tab === 'policy'" type="primary" class="save" @click="save">保存项目配置</el-button>
    <el-button v-if="!info && error" @click="load(true)">重新加载</el-button>
  </el-card>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { http } from '../api/http'
import AgentAccounts from './AgentAccounts.vue'
import AgentNodes from './AgentNodes.vue'

const props = defineProps({ projectId: Number })
const path = '/automation/settings/' + props.projectId
const tab = ref(new URLSearchParams(location.search).get('tab') === 'cd' ? 'cd' : new URLSearchParams(location.search).get('tab') === 'data' ? 'data' : 'nodes')
const info = ref(), form = ref({}), variables = ref('{}'), rule = ref({gate:false})
const busy = ref(false), error = ref('')
const switches = [
  ['auto_bug','人工确认失败后自动创建 Bug']
]
async function act(fn) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await fn() }
  catch (e) {
    if (e !== 'cancel' && e !== 'close') {
      const detail = e.response?.data?.detail
      error.value = typeof detail === 'string' ? detail : '无法处理配置，请检查自动化服务'
    }
  } finally { busy.value = false }
}
async function read(reset) {
  info.value = (await http.get(path)).data
  if (reset) {
    form.value = {...info.value.options, login:''}
    variables.value = JSON.stringify(form.value.variables, null, 2)
  }
}
const load = reset => act(() => read(reset))
onMounted(() => load(true))
function save() {
  act(async () => {
    try { form.value.variables = JSON.parse(variables.value) }
    catch { error.value = '测试变量 JSON 格式错误'; return }
    await http.put(path, form.value)
    form.value.login = ''
    ElMessage.success('已保存项目配置')
    await read(true)
  })
}
function enable() {
  act(async () => {
    await ElMessageBox.confirm('请确认所选测试环境与 QA 环境匹配，部署后将自动操作该站点。', '启用自动回归')
    await http.put(path + '/regression', rule.value)
    await read(false)
  })
}
function retry(row) {
  act(async () => {
    await ElMessageBox.confirm('将重新执行本次 QA 部署关联的整张测试单，请确认数据可重复使用。', '重跑回归')
    await http.post(path + '/regression/' + row.environment_id + '/retry')
    await read(false)
  })
}
function disable(row) {
  act(async () => {
    await ElMessageBox.confirm('将取消该策略当前排队和运行中的任务，同时解除对应的回归拦截。', '停用自动回归')
    await http.delete(path + '/regression/' + row.environment_id)
    await read(false)
  })
}
</script>
<style scoped>
.policy { max-width:1050px; }
.policy :deep(.el-form) { max-width:680px; }
small, p { color:var(--el-text-color-secondary); line-height:1.65; }
.option { margin:10px 0; }
.save { margin-top:18px; }
</style>
