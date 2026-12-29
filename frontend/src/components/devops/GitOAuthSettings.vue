<template>
  <el-dialog v-model="visible" :title="defaults.label + ' OAuth 授权'" width="min(540px, 94vw)" @closed="form.client_secret = ''">
    <p>在 <a :href="defaults.applications" target="_blank" rel="noopener noreferrer">{{ defaults.label }} 应用设置</a>
      {{ defaults.label === 'GitHub' ? '选择 OAuth Apps → New OAuth App' : '创建机密 OAuth2 应用' }}，填写下方回调地址，再将应用凭据填回此处。</p>
    <el-form label-position="top" :disabled="saving" @submit.prevent>
      <el-form-item label="回调地址">
        <el-input v-model="form.redirect_uri" readonly @focus="$event.target.select()" />
      </el-form-item>
      <el-form-item label="客户端 ID" required><el-input v-model.trim="form.client_id" /></el-form-item>
      <el-form-item label="客户端密钥" :required="!configured">
        <el-input v-model.trim="form.client_secret" type="password" autocomplete="new-password"
                  :placeholder="configured ? '留空保留原密钥，更换 ID 时必须重新填写' : 'Client Secret'" />
      </el-form-item>
      <el-form-item label="申请范围（以空格分隔）" required><el-input v-model.trim="form.scope" /></el-form-item>
      <el-alert v-if="defaults.label === 'GitHub'" type="info" :closable="false"
                title="repo 范围可读写个人账号有权访问的公开及私有仓库。组织可能要求管理员批准应用或完成单点登录。" />
      <el-alert v-else-if="defaults.label === 'GitLab'" type="info" :closable="false"
                title="GitLab 应用请勾选 api。个人授权用于建仓、分支、合并请求和安装 Webhook，实际操作受项目角色与分支保护限制。" />
      <el-alert v-else type="warning" :closable="false" title="部分 Gitea 版本无法按范围限制仓库权限。请核对实际授权内容，并按项目分配 Git 权限。" />
    </el-form>
    <template #footer>
      <el-button v-if="configured" link type="danger" :disabled="saving" @click="save(true)">停用 OAuth</el-button>
      <el-button :disabled="saving" @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="!form.client_id || !form.scope || (!configured && !form.client_secret)" @click="save(false)">保存并启用</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getGitOAuth, saveGitOAuth, disableGitOAuth } from '../../api/devops'
import { showActionError } from '../../utils/actionFeedback'
import { gitOAuthDefaults } from '../../utils/gitPlatforms'

const visible = ref(false)
const saving = ref(false)
const configured = ref(false)
const form = ref({})
const defaults = ref({})
let id
async function open(row) {
  try {
    const { data } = await getGitOAuth(row.id)
    id = row.id
    configured.value = data.configured
    defaults.value = gitOAuthDefaults(row)
    form.value = { client_id: data.client_id || '', client_secret: '', scope: data.scope || defaults.value.scope,
      redirect_uri: data.redirect_uri || window.location.origin + '/devops' }
    visible.value = true
  } catch (e) { showActionError(e, '加载 OAuth 配置失败') }
}
async function save(disable) {
  saving.value = true
  try {
    if (configured.value) await ElMessageBox.confirm('此操作会解除该平台所有 OAuth 绑定。用户需要重新授权。', '确认变更')
    if (disable) await disableGitOAuth(id)
    else await saveGitOAuth(id, form.value)
    visible.value = false
    ElMessage.success(disable ? 'OAuth 已停用' : 'OAuth 已启用')
  } catch (e) {
    if (!['cancel', 'close'].includes(e)) showActionError(e, '保存 OAuth 配置失败')
  } finally { saving.value = false }
}
defineExpose({ open })
</script>
