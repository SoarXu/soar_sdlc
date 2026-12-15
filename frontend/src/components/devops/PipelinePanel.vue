<template>
  <p class="help">为已关联项目的仓库分别选择 PR 验证和合并后打包 Job。两个阶段均按完整 SHA 检出。</p>
  <el-table v-loading="loading" :data="rows" stripe empty-text="请先在 Git → 仓库管理中关联项目">
    <el-table-column label="项目 / 仓库" min-width="175">
      <template #default="{row}"><strong>{{ row.link.project_name }}</strong><div class="help">{{ row.name }}</div></template>
    </el-table-column>
    <el-table-column label="目标分支" min-width="108">
      <template #default="{row}"><code>{{ row.pipeline?.target_branch || row.default_branch }}</code></template>
    </el-table-column>
    <el-table-column label="PR 验证" min-width="110" show-overflow-tooltip>
      <template #default="{row}">{{ jobName(row.pipeline?.verify_job_id) }}</template>
    </el-table-column>
    <el-table-column label="合并后打包" min-width="110" show-overflow-tooltip>
      <template #default="{row}">{{ jobName(row.pipeline?.package_job_id) }}</template>
    </el-table-column>
    <el-table-column label="状态" width="104">
      <template #default="{row}"><el-tag :type="row.pipeline?.enabled && row.link.enabled ? 'success':'info'">
        {{ row.pipeline ? (row.pipeline.enabled && row.link.enabled ? '已启用':'已停用') : '未配置' }}
      </el-tag></template>
    </el-table-column>
    <el-table-column v-if="admin" label="操作" width="88" fixed="right">
      <template #default="{row}"><el-button link type="primary" :disabled="!row.link.enabled" @click="open(row)">配置</el-button></template>
    </el-table-column>
  </el-table>
  <el-dialog v-model="visible" title="配置流水线" width="min(550px, 94vw)">
    <el-form label-position="top">
      <el-form-item label="目标分支" required><el-input v-model.trim="form.target_branch" /></el-form-item>
      <el-form-item v-for="stage in stages" :key="stage.key" :label="stage.label">
        <el-select v-model="form[stage.key]" clearable placeholder="不执行该阶段" no-data-text="请先为该仓库关联仅手动 Job">
          <el-option v-for="j in options" :key="j.id" :label="j.connection_name + ' / ' + j.job_name" :value="j.id" />
        </el-select>
      </el-form-item>
      <p class="help">选择仅手动的 Job，并配置字符串参数 COMMIT_SHA。验证任务不应拥有上线凭证。</p>
      <el-checkbox v-model="form.publish_status" :disabled="!form.verify_job_id">回写 Gitea 提交检查状态</el-checkbox>
      <p v-if="form.publish_status" class="help">请在 Gitea 的目标分支保护中添加必需检查 <code>SDLC/{{ form.target_branch }}</code>。本平台保留已有的远端保护规则。</p>
      <el-form-item label="启用流水线"><el-switch v-model="form.enabled" /></el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button :loading="saving" type="primary" @click="save">保存规则</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { fetchPipelines, setPipeline } from '../../api/delivery'
import { showActionError } from '../../utils/actionFeedback'

const emit = defineEmits(['saved'])
const props = defineProps({ jobs: Array, repositories: Array, admin: Boolean })
const stages = [{ key: 'verify_job_id', label: '合并请求验证 Job' }, { key: 'package_job_id', label: '合并后打包 Job' }]
const configurations = ref([])
const selected = ref(null)
const form = ref({})
const visible = ref(false)
const loading = ref(false)
const saving = ref(false)
const rows = computed(() => props.repositories.filter(r => r.link).map(r => ({ ...r,
  pipeline: configurations.value.find(p => p.repository_id === r.id) })))
const options = computed(() => props.jobs.filter(j => !j.is_deployment && j.enabled && j.repository_id === selected.value?.id &&
  j.project_id === selected.value?.link.project_id && j.trigger_mode === 'manual'))
const jobName = id => id ? props.jobs.find(j => j.id === id)?.job_name || 'Job 已失效' : '—'

function open(row) {
  selected.value = row
  const p = row.pipeline
  form.value = { target_branch: p?.target_branch || row.default_branch, verify_job_id: p?.verify_job_id,
    package_job_id: p?.package_job_id, enabled: p?.enabled ?? true, publish_status: p?.publish_status ?? false }
  visible.value = true
}
async function load() {
  loading.value = true
  try { configurations.value = (await fetchPipelines()).data }
  catch (e) { showActionError(e, '读取流水线失败') }
  finally { loading.value = false }
}
async function save() {
  saving.value = true
  try {
    await setPipeline(selected.value.id, { ...form.value, publish_status: !!form.value.verify_job_id && form.value.publish_status })
    visible.value = false
    ElMessage.success('已保存流水线')
    await load()
    emit('saved')
  } catch (e) { showActionError(e, '保存流水线失败') }
  finally { saving.value = false }
}
onMounted(load)
</script>
<style scoped>
.help { color: var(--el-text-color-regular); font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
</style>
