<template>
  <div class="bar">
    <span>{{ service ? '所有项目共用。在线表示 SDLC 最近成功访问了 Agent 健康接口。' : '所有项目共用。新建测试环境时优先选择默认模型。' }}</span>
    <el-button type="primary" @click="edit()">新增{{ title }}</el-button>
  </div>
  <el-table :data="rows" :empty-text="'暂无' + title">
    <el-table-column label="名称" min-width="160">
      <template #default="{row}">{{ row.name }} <el-tag size="small" v-if="row.default_model">默认</el-tag></template>
    </el-table-column>
    <el-table-column prop="url" :label="service ? '服务地址' : 'API 地址'" min-width="210" show-overflow-tooltip />
    <el-table-column v-if="service" label="最大并发" prop="concurrency" width="100" />
    <el-table-column v-else label="模型名称" prop="model" min-width="140" />
    <el-table-column label="状态" width="115">
      <template #default="{row}">
        <el-tooltip :content="row.error || row.checked?.replace('T',' ') || '尚未检测'">
          <el-tag :type="!row.enabled ? 'info' : row.error ? 'danger' : 'success'">
            {{ !row.enabled ? '已停用' : row.error ? '连接失败' : !service ? '已启用' : row.online ? '在线' : '待检测' }}
          </el-tag>
        </el-tooltip>
      </template>
    </el-table-column>
    <el-table-column label="操作" width="200">
      <template #default="{row}">
        <el-button link type="primary" @click="test(row)" :disabled="busy">测试连接</el-button>
        <el-button link type="primary" @click="edit(row)">编辑</el-button>
        <el-button link type="danger" @click="remove(row)">删除</el-button>
      </template>
    </el-table-column>
  </el-table>
  <el-dialog v-model="open" :title="(form.id ? '编辑' : '新增') + title" width="min(500px,94vw)" append-to-body @closed="form = {}">
    <el-form label-position="top">
      <el-form-item label="名称" required><el-input v-model.trim="form.name" maxlength="100" /></el-form-item>
      <el-form-item :label="service ? 'Agent 服务地址' : '模型 API 地址'" required>
        <el-input v-model.trim="form.url" :placeholder="service ? 'http://127.0.0.1:5001' : 'https://api.example.com/v1'" />
      </el-form-item>
      <el-form-item v-if="!service" label="模型名称" required><el-input v-model.trim="form.model" /></el-form-item>
      <el-form-item :label="service ? '服务认证密钥' : 'API Key'" :required="!form.id">
        <el-input v-model="form.secret" type="password" autocomplete="new-password" :placeholder="form.id ? '留空保留原密钥，更换地址时请重新输入' : service ? '由 Agent 部署人员提供，所有项目共用' : '请输入 API Key'" />
      </el-form-item>
      <el-form-item v-if="service" label="最大并发"><el-input-number v-model="form.concurrency" :min="1" :max="32" :precision="0" /></el-form-item>
      <el-checkbox v-model="form.enabled">启用</el-checkbox>
      <el-checkbox v-if="!service" v-model="form.default_model" :disabled="!form.enabled">设为默认模型</el-checkbox>
      <p v-if="form.url?.startsWith('http:')">HTTP 将明文传输凭据，请仅在可信网络使用。</p>
      <p v-if="service">Agent 将收到用例、模型密钥和适用的登录态。请确认服务可信。</p>
    </el-form>
    <template #footer>
      <el-button @click="open=false">取消</el-button>
      <el-button type="primary" :loading="busy" @click="save">保存</el-button>
    </template>
  </el-dialog>
</template>
<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { http } from '../api/http'
const props = defineProps({kind:String})
const service = props.kind === 'service', title = service ? 'Agent 服务' : '模型'
const path = '/automation/connections'
const rows = ref([]), form = ref({}), open = ref(false), busy = ref(false)
let timer
async function load() {
  rows.value = (await http.get(path)).data.filter(row => row.kind === props.kind)
}
async function act(fn) {
  if (busy.value) return
  busy.value = true
  try { await fn(); await load() }
  catch (e) {
    if (e !== 'cancel' && e !== 'close') ElMessage.error(e.response?.data?.detail || '无法访问自动化服务')
  } finally { busy.value = false }
}
onMounted(() => {
  act(async () => {})
  if (service) timer = setInterval(() => { if (!document.hidden && !busy.value) load().catch(() => {}) }, 10000)
})
onUnmounted(() => clearInterval(timer))
function edit(row) {
  form.value = {kind:props.kind, enabled:true, concurrency:1, ...row, secret:''}
  open.value = true
}
function save() {
  act(async () => {
    const data = form.value
    if (data.id) await http.put(path + '/' + data.id, data)
    else await http.post(path, data)
    open.value = false
    ElMessage.success('已保存')
  })
}
function test(row) {
  act(async () => {
    const {data} = await http.post(path + '/' + row.id + '/test')
    if (data.error) ElMessage.error(data.error)
    else ElMessage.success(service ? 'Agent 连接成功' : '可读取模型列表，已找到指定模型')
  })
}
function remove(row) {
  act(async () => {
    await ElMessageBox.confirm('确认删除「' + row.name + '」？', '删除配置')
    await http.delete(path + '/' + row.id)
  })
}
</script>
<style scoped>
.bar {display:flex; align-items:center; justify-content:space-between; gap:16px; margin-bottom:16px}
.bar, p {font-size:13px; color:var(--el-text-color-secondary)}
</style>
