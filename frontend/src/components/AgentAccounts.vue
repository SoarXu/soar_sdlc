<template>
  <section class="accounts">
    <header>
      <strong>测试账号</strong>
      <el-button type="primary" :disabled="!info.nodes.length || busy" @click="edit()">新增账号</el-button>
    </header>
    <p>{{ info.nodes.length ? '同一环境可添加多个角色。执行前会检查登录态，失效时自动重新登录。' : '请先添加测试环境。' }}</p>
    <el-alert v-if="notice" :title="notice" :type="busy ? 'info' : 'warning'" :closable="false" />
    <el-table :data="info.accounts || []" empty-text="暂无测试账号，可直接执行无需登录的用例">
      <el-table-column label="测试环境" min-width="130" show-overflow-tooltip>
        <template #default="{row}">{{ environment(row.node_id)?.name }}</template>
      </el-table-column>
      <el-table-column label="账号名称" prop="name" min-width="130" show-overflow-tooltip />
      <el-table-column label="用户名" prop="username" min-width="110" show-overflow-tooltip />
      <el-table-column label="最近验证" width="115">
        <template #default="{row}">
          <el-tooltip :content="row.error || row.checked?.replace('T',' ') || '请测试登录'">
            <el-tag :type="row.error ? 'danger' : row.ready ? 'success' : 'info'">
              {{ row.error ? '登录失败' : row.ready ? '登录成功' : '未验证' }}
            </el-tag>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="215">
        <template #default="{row}">
          <el-button link type="primary" :disabled="busy" @click="login(row,'test')">测试登录</el-button>
          <el-button link type="primary" :disabled="busy" @click="edit(row)">编辑</el-button>
          <el-dropdown :disabled="busy" trigger="click" @command="cmd => command(row,cmd)">
            <el-button link type="primary">更多 ▾</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="renew">重新登录</el-dropdown-item>
                <el-dropdown-item command="manual">人工辅助登录</el-dropdown-item>
                <el-dropdown-item command="delete" divided>删除账号</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </template>
      </el-table-column>
    </el-table>
  </section>
  <el-dialog v-model="open" :title="form.id ? '编辑测试账号' : '新增测试账号'" width="min(480px,94vw)" append-to-body destroy-on-close @closed="form = {}">
    <el-form label-position="top" @submit.prevent>
      <el-form-item label="测试环境" required>
        <el-select v-model="form.node_id" :disabled="!!form.id" @change="setUrl">
          <el-option v-for="n in info.nodes" :key="n.id" :value="n.id" :label="n.name" />
        </el-select>
      </el-form-item>
      <el-form-item label="账号名称" required><el-input v-model.trim="form.name" placeholder="例如 QA 测试员" maxlength="80" /></el-form-item>
      <el-form-item label="登录地址" required><el-input v-model.trim="form.url" placeholder="请输入登录页面地址" /></el-form-item>
      <el-form-item label="用户名" required><el-input v-model.trim="form.username" autocomplete="off" maxlength="160" /></el-form-item>
      <el-form-item label="密码" :required="!form.id">
        <el-input v-model="form.password" type="password" autocomplete="new-password" maxlength="512" :placeholder="form.id ? '留空保留原密码，修改用户名或地址需重填' : '请输入测试账号密码'" />
      </el-form-item>
      <p>项目内有执行权限的人员可使用该账号。请使用低权限测试账号，密码和登录态加密保存。</p>
      <p v-if="form.url?.startsWith('http:')">HTTP 会明文传输凭据，仅限可信网络。</p>
      <el-alert v-if="notice" :title="notice" type="error" :closable="false" />
    </el-form>
    <template #footer>
      <el-button @click="open=false">取消</el-button>
      <el-button type="primary" :loading="busy" @click="save">保存账号</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { http } from '../api/http'

const props = defineProps({info:Object, path:String})
const emit = defineEmits(['changed'])
const path = props.path + '/accounts'
const busy = ref(false), open = ref(false), form = ref({}), notice = ref('')
const environment = id => props.info.nodes.find(n => n.id === id)
function setUrl(id) {
  form.value.url = new URL('/login', environment(id).target).href
}
function edit(row) {
  notice.value = ''
  form.value = {node_id:props.info.nodes[0].id, ...row, password:''}
  if (!row) setUrl(form.value.node_id)
  open.value = true
}
async function perform(fn, hint = '') {
  if (busy.value) return
  busy.value = true
  notice.value = hint
  try {
    await fn()
    notice.value = ''
  } catch (e) {
    notice.value = e.response?.data?.detail || '操作失败，请检查 Agent 服务'
  } finally {
    busy.value = false
    if (!open.value) emit('changed')
  }
}
function save() {
  perform(async () => {
    const data = form.value
    if (data.id) await http.put(path + '/' + data.id, data)
    else await http.post(path, data)
    data.password = ''
    open.value = false
    ElMessage.success('账号已保存，可点击测试登录')
  })
}
function login(row, mode) {
  perform(async () => {
    await http.post(path + '/' + row.id + '/' + mode, {}, {timeout:130000})
    ElMessage.success('登录验证通过')
  }, mode === 'manual' ? '请在 Agent 服务器弹出的浏览器中完成登录，最多等待 90 秒。' : '正在验证登录，请稍候…')
}
async function command(row, cmd) {
  if (cmd === 'renew') return login(row,cmd)
  try {
    if (cmd === 'manual') {
      await ElMessageBox.confirm('请在 Agent 服务器桌面使用「' + row.username + '」完成登录和验证码验证。需要可交互的桌面环境。','人工辅助登录')
      login(row,cmd)
    } else {
      await ElMessageBox.confirm('删除「' + row.name + '」及其登录态？','删除账号')
      perform(() => http.delete(path + '/' + row.id))
    }
  } catch { /* dismissed */ }
}
</script>
<style scoped>
.accounts { margin-top:24px; border-top:1px solid var(--el-border-color-lighter); padding-top:18px }
header { display:flex; align-items:center; justify-content:space-between }
p { font-size:13px; color:var(--el-text-color-secondary); line-height:1.6 }
.el-dropdown { margin-left:12px; vertical-align:middle }
</style>
