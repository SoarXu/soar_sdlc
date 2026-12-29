<template>
  <div class="project-tab-toolbar">
    <span class="muted">查看已同步的数据无需绑定。创建仓库、分支和合并请求时使用个人账号。</span>
    <router-link v-if="admin" to="/admin/git-platforms">管理 Git 平台</router-link>
  </div>
  <el-table :data="accounts" stripe empty-text="暂无可用平台，请联系管理员配置 Git 平台">
    <el-table-column label="平台名称" min-width="180">
      <template #default="{ row }">{{ row.name }}<div class="address">{{ row.base_url }}</div></template>
    </el-table-column>
    <el-table-column label="平台类型" width="100">
      <template #default="{ row }">{{ labels[row.provider] }}</template>
    </el-table-column>
    <el-table-column label="我的账号" min-width="110">
      <template #default="{ row }">{{ row.authenticated_username || '—' }}
        <div v-if="row.authenticated_username" class="address">OAuth</div>
      </template>
    </el-table-column>
    <el-table-column label="授权状态" width="110">
      <template #default="{ row }">
        <el-tag :type="row.verified ? 'success' : row.authenticated_username ? 'warning' : 'info'">
          {{ row.verified ? '已绑定' : row.authenticated_username ? '验证失败' : '未绑定' }}
        </el-tag>
      </template>
    </el-table-column>
    <el-table-column label="操作" width="215" fixed="right">
      <template #default="{ row }">
        <el-button v-if="row.oauth_enabled" type="primary" link :disabled="busy" @click="authorize(row)">
          {{ row.oauth_bound ? '重新授权' : '授权绑定' }}
        </el-button>
        <span v-else class="muted">{{ supportsOAuth(row.provider) ? '请联系管理员配置 OAuth' : '暂不支持 OAuth' }}</span>
        <template v-if="row.oauth_bound">
          <el-button type="primary" link :disabled="busy" @click="run(row, 'verify')">验证</el-button>
          <el-button type="danger" link :disabled="busy" @click="run(row, 'remove')">解绑</el-button>
        </template>
      </template>
    </el-table-column>
  </el-table>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { unbindGitAccount, verifyGitAccount, startGitOAuth } from '../../api/devops'
import { showActionError } from '../../utils/actionFeedback'
import { supportsOAuth } from '../../utils/gitPlatforms'

defineProps({ accounts: Array, admin: Boolean })
const emit = defineEmits(['changed'])
const labels = { gitea: 'Gitea', github: 'GitHub', gitlab: 'GitLab' }
const busy = ref(false)
async function authorize(row) {
  busy.value = true
  try {
    const platform = labels[row.provider]
    await ElMessageBox.confirm('申请范围为 ' + row.oauth_scope + '。实际权限由 ' + platform + ' 决定，授权成功后将替换当前平台的个人绑定。', '前往 ' + platform + ' 授权')
    const { data } = await startGitOAuth(row.id)
    const url = new URL(data.url)
    if (url.searchParams.get('redirect_uri') !== window.location.origin + '/devops') {
      return ElMessage.error('当前站点与 OAuth 回调地址不一致，请联系管理员核对')
    }
    sessionStorage.setItem('gitOAuth:' + url.searchParams.get('state'), String(row.id))
    window.location.assign(url.href)
  } catch (e) {
    if (!['cancel', 'close'].includes(e)) showActionError(e, '发起授权失败')
  } finally { busy.value = false }
}
async function run(row, action) {
  if (busy.value) return
  busy.value = true
  try {
    if (action === 'remove') {
      await ElMessageBox.confirm(`解除 ${row.name} 的个人账号绑定？已关联的项目仓库将保留。`, '解除绑定')
      await unbindGitAccount(row.id)
      ElMessage.success('已解除绑定')
    } else {
      const { data } = await verifyGitAccount(row.id)
      ElMessage.success('验证成功，当前账号为 ' + data.username)
    }
  } catch (error) {
    if (!['cancel', 'close'].includes(error)) showActionError(error, 'Git 账号操作失败')
  } finally {
    busy.value = false
    emit('changed')
  }
}
</script>

<style scoped>
.address { font-size: 12px; color: var(--el-text-color-secondary); overflow-wrap: anywhere; }
</style>
