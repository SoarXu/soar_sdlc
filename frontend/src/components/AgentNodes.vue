<template>
  <div class="actions">
    <span>测试入口是 Agent 浏览器将要访问的站点。</span>
    <el-button type="primary" @click="edit()">新增测试环境</el-button>
  </div>
  <el-table :data="rows" empty-text="尚未配置测试环境">
    <el-table-column prop="name" label="环境名称" min-width="115" />
    <el-table-column prop="target" label="测试入口" min-width="160" show-overflow-tooltip />
    <el-table-column label="Agent 服务" min-width="145" show-overflow-tooltip>
      <template #default="{row}">{{ row.service || '待选择' }}</template>
    </el-table-column>
    <el-table-column prop="model" label="模型" min-width="120" show-overflow-tooltip />
    <el-table-column label="状态" width="90">
      <template #default="{row}"><el-tag :type="row.online ? 'success' : 'info'">{{ row.online ? '可用' : '不可用' }}</el-tag></template>
    </el-table-column>
    <el-table-column label="操作" width="110">
      <template #default="{row}">
        <el-button link type="primary" @click="edit(row)">编辑</el-button>
        <el-button link type="danger" @click="remove(row)">删除</el-button>
      </template>
    </el-table-column>
  </el-table>
  <el-dialog v-model="open" append-to-body width="min(480px,94vw)" :title="(form.id ? '编辑' : '新增') + '测试环境'">
    <el-form label-position="top">
      <el-form-item label="环境名称" required><el-input v-model.trim="form.name" maxlength="80" placeholder="例如 集成测试环境" /></el-form-item>
      <el-form-item label="测试入口地址" required><el-input v-model.trim="form.target" placeholder="填写 Agent 可访问的被测系统地址" /></el-form-item>
      <el-form-item label="Agent 服务" required>
        <el-select v-model="form.service_id" no-data-text="请先在 Agent 服务中新增或启用服务">
          <el-option v-for="s in services" :key="s.id" :label="s.name" :value="s.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="模型" required>
        <el-select v-model="form.model_id" no-data-text="请先在模型配置中新增或启用模型">
          <el-option v-for="s in models" :key="s.id" :label="s.name" :value="s.id" />
        </el-select>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="open=false">取消</el-button>
      <el-button type="primary" :loading="busy" @click="save">保存</el-button>
    </template>
  </el-dialog>
</template>
<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { http } from '../api/http'
const props = defineProps({projectId:Number})
const emit = defineEmits(['changed'])
const rows = ref([]), services = ref([]), models = ref([]), open = ref(false), busy = ref(false), form = ref({})
const path = '/automation/nodes'
let timer
function fail(e) {
  if (e !== 'cancel' && e !== 'close') ElMessage.error(e.response?.data?.detail || '无法加载或保存测试环境')
}
async function load() {
  rows.value = (await http.get('/automation/projects/' + props.projectId + '/environments')).data
}
onMounted(() => {
  load().catch(fail)
  timer = setInterval(() => { if (!document.hidden && !open.value) load().catch(() => {}) }, 15000)
})
onUnmounted(() => clearInterval(timer))
async function edit(row) {
  try {
    const all = (await http.get('/automation/connections')).data.filter(c => c.enabled)
    services.value = all.filter(c => c.kind === 'service')
    models.value = all.filter(c => c.kind === 'model')
    form.value = {project_id:props.projectId, ...row,
      service_id:row ? services.value.find(c => c.id === row.service_id)?.id : services.value[0]?.id,
      model_id:row ? models.value.find(c => c.id === row.model_id)?.id : models.value.find(c => c.default_model)?.id}
    open.value = true
  } catch(e) { fail(e) }
}
async function save() {
  busy.value = true
  try {
    const data = form.value
    const result = data.id ? await http.put(path + '/' + data.id, data) : await http.post(path, data)
    open.value = false
    emit('changed', result.data.id)
    await load()
  } catch(e) { fail(e) }
  finally { busy.value = false }
}
async function remove(row) {
  try {
    await ElMessageBox.confirm('确认删除「' + row.name + '」？历史报告将保留。', '删除测试环境')
    await http.delete(path + '/' + row.id)
    emit('changed', null)
    await load()
  } catch(e) { fail(e) }
}
</script>
<style scoped>
.actions { display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:14px; font-size:13px; color:var(--el-text-color-secondary) }
</style>
