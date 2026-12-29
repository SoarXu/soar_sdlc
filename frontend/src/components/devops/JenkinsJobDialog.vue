<template>
  <el-dialog :model-value="true" :title="job ? '编辑构建规则' : '关联 Job'" width="min(560px, 94vw)"
             :close-on-click-modal="false" @close="emit('close')">
    <el-form ref="editor" :model="form" label-position="top" @submit.prevent="save">
      <el-form-item label="Jenkins 连接" prop="connection_id" :rules="required('请选择已验证的连接')">
        <el-select v-model="form.connection_id" :disabled="!!job" placeholder="选择已验证的 Jenkins 连接">
          <el-option v-for="item in connections" :key="item.id" :label="item.name" :value="item.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="远端 Job" prop="job_name" :rules="required('请选择 Jenkins Job')">
        <el-input v-if="job" :model-value="job.job_name" disabled />
        <div v-else class="remote">
          <el-select v-model="form.job_name" :loading="loading" filterable :disabled="!form.connection_id"
                     placeholder="搜索或选择远端 Job" no-data-text="该账号下没有可见的 Job">
            <el-option v-for="item in remoteJobs" :key="item.job_name" :disabled="!item.buildable"
                       :label="item.job_name + (item.buildable ? '' : '（不可构建）')" :value="item.job_name" />
          </el-select>
          <el-button :icon="Refresh" aria-label="刷新远端 Job" :disabled="!form.connection_id || loading" @click="loadJobs" />
        </div>
      </el-form-item>
      <div class="scope">
        <el-form-item label="SDLC 项目" prop="project_id" :rules="required('请选择项目')">
          <el-select v-model="form.project_id" filterable :disabled="!!job" placeholder="选择项目">
            <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="Git 仓库" prop="repository_id" :rules="required('请选择仓库')">
          <el-select v-model="form.repository_id" filterable :disabled="!!job" placeholder="选择已登记的仓库">
            <el-option v-for="item in repositories" :key="item.id" :label="item.name" :value="item.id"
                       :disabled="!item.enabled || (item.link && (!item.link.enabled || (form.project_id && item.link.project_id !== form.project_id)))" />
          </el-select>
        </el-form-item>
      </div>
      <el-form-item label="构建触发方式">
        <el-radio-group v-model="form.trigger_mode">
          <el-radio-button value="manual">仅手动</el-radio-button>
          <el-radio-button value="push">Git 推送</el-radio-button>
          <el-radio-button value="approved">评审通过</el-radio-button>
        </el-radio-group>
        <small v-if="form.trigger_mode === 'manual'">手动触发时，Jenkins 使用该 Job 的默认构建参数。</small>
        <small v-else>自动构建需要 Job 使用字符串参数 COMMIT_SHA 检出指定提交。可选参数 BRANCH_NAME 传递分支名。</small>
      </el-form-item>
      <el-form-item v-if="form.trigger_mode !== 'manual'" label="分支规则" prop="branch_pattern" :rules="required('请输入分支规则')">
        <el-input v-model.trim="form.branch_pattern" maxlength="255" placeholder="例如 main 或 feature/*" />
        <small>星号 * 匹配任意字符。分支规则只适用于自动构建。</small>
      </el-form-item>
      <el-alert v-if="managed && form.trigger_mode !== 'manual'" title="使用仓库管理中配置的 Webhook，无需重复设置密钥。" type="info" :closable="false" />
      <el-alert v-else-if="repository?.provider === 'github' && form.trigger_mode === 'push'" title="请先在仓库管理中关联 GitHub 仓库与项目，并安装仓库专属 Webhook。" type="warning" :closable="false" />
      <el-form-item v-else-if="form.trigger_mode === 'push' || (form.trigger_mode === 'approved' && webhookPath)"
                    label="Webhook 密钥" prop="webhook_token"
                    :rules="form.trigger_mode === 'push' && !job?.has_webhook_token ? required('请设置与 Git 平台一致的密钥') : []">
        <el-input v-model.trim="form.webhook_token" type="password" show-password autocomplete="new-password"
                  :placeholder="job?.has_webhook_token ? '留空保留原密钥' : '至少 8 个字符'" />
        <small v-if="webhookPath">将推送事件发送到 SDLC 后端的 {{ webhookPath }}，填写相同密钥。</small>
        <small v-else>请先选择已配置远端仓库 ID 的 Gitea 或 GitLab 仓库。</small>
        <small v-if="form.trigger_mode === 'approved'">已有提交来源时可留空。推送只登记提交，评审通过后才触发构建。</small>
      </el-form-item>
      <el-form-item v-if="job" label="启用 Job">
        <el-switch v-model="form.enabled" aria-label="启用 Job" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="emit('close')">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="loading" @click="save">{{ job ? '保存' : '确认关联' }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { createJenkinsJob, fetchRemoteJenkinsJobs, updateJenkinsJob } from '../../api/devops'
import { showActionError } from '../../utils/actionFeedback'

const props = defineProps({ connections: Array, projects: Array, repositories: Array, job: Object, selectedConnection: Number })
const emit = defineEmits(['close', 'saved'])
const form = reactive({
  connection_id: props.job?.connection_id ?? props.selectedConnection ?? props.connections[0]?.id,
  job_name: props.job?.job_name || '',
  project_id: props.job?.project_id,
  repository_id: props.job?.repository_id,
  branch_pattern: props.job?.branch_pattern || '*',
  trigger_mode: props.job?.trigger_mode || 'manual',
  webhook_token: '',
  enabled: props.job ? Boolean(props.job.enabled) : true
})
const editor = ref(null)
const loading = ref(false)
const saving = ref(false)
const remoteJobs = ref([])
const repository = computed(() => props.repositories.find(item => item.id === form.repository_id))
const managed = computed(() => repository.value?.link)
watch(managed, link => { if (link && !props.job) form.project_id = link.project_id })
watch(() => form.project_id, id => {
  if (!props.job && managed.value && managed.value.project_id !== id) form.repository_id = undefined
})
const webhookPath = computed(() => {
  const repo = repository.value
  if (managed.value) return managed.value.webhook_path
  return repo?.external_project_id && ['gitea', 'gitlab'].includes(repo.provider) ? `/api/v1/devops/${repo.provider}/webhook` : ''
})
const required = message => [{ required: true, message, trigger: 'change' }]
let request = 0
async function loadJobs() {
  if (props.job || !form.connection_id) return
  const id = ++request
  loading.value = true
  form.job_name = ''
  remoteJobs.value = []
  try {
    const { data } = await fetchRemoteJenkinsJobs(form.connection_id)
    if (id === request) remoteJobs.value = data
  } catch (error) {
    if (id === request) showActionError(error, '读取 Jenkins Job 失败')
  } finally {
    if (id === request) loading.value = false
  }
}
watch(() => form.connection_id, loadJobs, { immediate: true })

async function save() {
  if (saving.value || !await editor.value.validate().catch(() => false)) return
  saving.value = true
  try {
    const { enabled, trigger_mode, branch_pattern, webhook_token } = form
    if (trigger_mode === 'push' && !webhookPath.value) return ElMessage.warning('请先在仓库管理中关联项目和远端仓库')
    const options = { enabled, trigger_mode, branch_pattern: branch_pattern || '*' }
    if (trigger_mode !== 'manual' && !managed.value && webhookPath.value && webhook_token) {
      if (webhook_token.length < 8) return ElMessage.warning('Webhook 密钥至少需要 8 个字符')
      options.webhook_token = webhook_token
    }
    if (props.job) {
      await updateJenkinsJob(props.job.id, options)
    } else {
      const { connection_id, job_name, project_id, repository_id } = form
      await createJenkinsJob({ connection_id, job_name, project_id, repository_id, ...options })
    }
    ElMessage.success(props.job ? '已更新构建规则' : 'Job 已关联')
    emit('saved')
  } catch (error) {
    showActionError(error, '保存 Job 关联失败')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.remote { display: flex; gap: 8px; width: 100%; }
.scope { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 0 16px; }
small { display: block; width: 100%; line-height: 1.6; margin-top: 6px; color: var(--el-text-color-secondary); }
</style>
