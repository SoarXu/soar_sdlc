<template>
  <div v-if="admin" class="page git-workspace">
    <section class="page-head">
      <h1>Git 平台</h1>
      <router-link to="/admin">返回后台管理</router-link>
    </section>

        <div class="project-tab-toolbar">
          <span class="devops-tab-hint">服务账号用于自动同步。更换平台类型或地址会清除个人绑定，请重新填写服务令牌。</span>
          <el-button type="primary" @click="openGitPlatformDialog">新增平台</el-button>
        </div>
        <el-table :data="gitPlatforms" stripe empty-text="暂无 Git 平台配置">
          <el-table-column prop="name" label="配置名称" min-width="160" />
          <el-table-column label="平台" width="120">
            <template #default="{ row }"><el-tag effect="plain">{{ gitPlatformLabel(row.provider) }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="base_url" label="服务地址" min-width="260" show-overflow-tooltip />
          <el-table-column label="服务账号" width="150">
            <template #default="{ row }">{{ row.authenticated_username || '-' }}</template>
          </el-table-column>
          <el-table-column label="状态" width="120">
            <template #default="{ row }"><el-tag :type="gitPlatformStatusType(row.connection_status)">{{ gitPlatformStatusLabel(row.connection_status) }}</el-tag></template>
          </el-table-column>
          <el-table-column label="最近验证" width="180">
            <template #default="{ row }">{{ row.last_verified_at || '-' }}</template>
          </el-table-column>
          <el-table-column label="操作" width="225" fixed="right">
            <template #default="{ row }">
              <el-button v-if="supportsOAuth(row.provider)" type="primary" link @click="oauth.open(row)">OAuth</el-button>
              <el-tooltip content="测试连接" placement="top"><el-button circle :icon="Connection" :loading="testingGitPlatformId === row.id" @click="testGitPlatform(row)" /></el-tooltip>
              <el-tooltip content="编辑配置" placement="top"><el-button circle :icon="Edit" @click="editGitPlatform(row)" /></el-tooltip>
              <el-tooltip content="删除配置" placement="top"><el-button circle type="danger" :icon="Delete" @click="removeGitPlatform(row)" /></el-tooltip>
            </template>
          </el-table-column>
        </el-table>
    <GitOAuthSettings ref="oauth" />
    <el-dialog @closed="gitPlatformForm.access_token = ''" v-model="gitPlatformDialogVisible" :title="editingGitPlatformId ? '编辑 Git 平台' : '新增 Git 平台'" width="600px">
      <el-form label-position="top">
        <div class="form-grid">
          <el-form-item label="配置名称" required><el-input v-model="gitPlatformForm.name" maxlength="150" placeholder="例如：本地 Gitea" /></el-form-item>
          <el-form-item label="平台类型" required>
            <el-select v-model="gitPlatformForm.provider"><el-option v-for="item in gitPlatformOptions" :key="item.value" :label="item.label" :value="item.value" /></el-select>
          </el-form-item>
        </div>
        <el-form-item label="服务地址" required>
          <el-input v-model="gitPlatformForm.base_url" :placeholder="gitPlatformUrlPlaceholder(gitPlatformForm.provider)" />
          <small v-if="gitPlatformForm.provider === 'gitlab'">填写 HTTPS 站点根地址，保留部署子路径，省略 /api/v4。本机可用 HTTP 回环地址。</small>
          <small v-if="gitPlatformForm.provider === 'github'">GitHub.com 填写 https://api.github.com，企业版填写 https://你的域名/api/v3。请勿填写仓库地址。</small>
        </el-form-item>
        <el-form-item label="服务账号访问令牌" required>
          <el-input v-model="gitPlatformForm.access_token" type="password" show-password :placeholder="editingGitPlatformId ? '留空则保留现有令牌' : '输入服务账号访问令牌'" autocomplete="new-password" />
          <small v-if="gitPlatformForm.provider === 'gitlab'">服务账号需能读取目标项目。同步使用 read_api，回写构建状态还需 api 和相应项目权限。</small>
          <small v-if="gitPlatformForm.provider === 'github'">令牌需有目标仓库的 Contents 和 Pull requests 读取权限。回写检查还需 Commit statuses 写入权限。</small>
        </el-form-item>
        <el-form-item label="启用"><el-switch v-model="gitPlatformForm.enabled" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="gitPlatformDialogVisible = false">取消</el-button><el-button type="primary" :loading="saving" @click="submitGitPlatform">保存</el-button></template>
    </el-dialog>

  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { supportsOAuth } from '../utils/gitPlatforms'
import GitOAuthSettings from '../components/devops/GitOAuthSettings.vue'
const oauth = ref(null)
import { Connection, Edit, Delete } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { devopsCapabilities, createGitPlatform, deleteGitPlatform, fetchGitPlatforms, testGitPlatformConnection, updateGitPlatform } from '../api/devops'
import { useRouter } from 'vue-router'

const router = useRouter()
const admin = ref(false)

const saving = ref(false)
const gitPlatforms = ref([])
const gitPlatformDialogVisible = ref(false)
const testingGitPlatformId = ref(null)
const editingGitPlatformId = ref(null)
const gitPlatformOptions = [
  { label: 'Gitea', value: 'gitea' },
  { label: 'GitLab', value: 'gitlab' },
  { label: 'GitHub', value: 'github' }
]
const gitPlatformForm = reactive({ name: '', provider: 'gitea', base_url: '', access_token: '', enabled: true })
function gitPlatformLabel(value) { return gitPlatformOptions.find((item) => item.value === value)?.label || value || '-' }
function gitPlatformStatusLabel(value) { return { pending: '待验证', connected: '已连接', failed: '连接失败' }[value] || '-' }
function gitPlatformStatusType(value) { return { pending: 'info', connected: 'success', failed: 'danger' }[value] || 'info' }
function gitPlatformUrlPlaceholder(provider) {
  return {
    gitea: '例如：http://10.56.0.242:3002',
    gitlab: '例如：https://gitlab.example.com',
    github: '例如：https://api.github.com'
  }[provider]
}
function openGitPlatformDialog() {
  editingGitPlatformId.value = null
  Object.assign(gitPlatformForm, { name: '', provider: 'gitea', base_url: '', access_token: '', enabled: true })
  gitPlatformDialogVisible.value = true
}
function editGitPlatform(row) {
  editingGitPlatformId.value = row.id
  Object.assign(gitPlatformForm, { name: row.name, provider: row.provider, base_url: row.base_url, access_token: '', enabled: Boolean(row.enabled) })
  gitPlatformDialogVisible.value = true
}
async function submitGitPlatform() {
  if (!gitPlatformForm.name.trim() || !gitPlatformForm.base_url.trim()) return ElMessage.warning('请填写配置名称和服务地址')
  if (!editingGitPlatformId.value && !gitPlatformForm.access_token.trim()) return ElMessage.warning('请填写访问令牌')
  saving.value = true
  try {
    const payload = { ...gitPlatformForm, name: gitPlatformForm.name.trim(), base_url: gitPlatformForm.base_url.trim(), enabled: gitPlatformForm.enabled ? 1 : 0 }
    if (editingGitPlatformId.value && !payload.access_token) delete payload.access_token
    if (editingGitPlatformId.value) await updateGitPlatform(editingGitPlatformId.value, payload)
    else await createGitPlatform(payload)
    gitPlatformDialogVisible.value = false
    ElMessage.success('Git 平台配置已保存')
    await loadData()
  } finally {
    saving.value = false
  }
}
async function testGitPlatform(row) {
  testingGitPlatformId.value = row.id
  try {
    const { data } = await testGitPlatformConnection(row.id)
    ElMessage[data.connection_status === 'connected' ? 'success' : 'error'](data.last_error || `已连接账号：${data.authenticated_username}`)
    await loadData()
  } finally {
    testingGitPlatformId.value = null
  }
}
async function removeGitPlatform(row) {
  await ElMessageBox.confirm(`确认删除 Git 平台配置“${row.name}”？`, '提示', { type: 'warning' })
  await deleteGitPlatform(row.id)
  ElMessage.success('Git 平台配置已删除')
  await loadData()
}

async function loadData() {
  gitPlatforms.value = (await fetchGitPlatforms()).data
}
onMounted(async () => {
  admin.value = (await devopsCapabilities()).data.can_admin
  if (admin.value) await loadData()
  else await router.replace('/admin')
})
</script>
