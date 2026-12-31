<template>
  <div class="project-tab-toolbar">
    <p class="help">每个仓库可按目标分支分别配置 PR 验证、CI 打包和 CD 部署。</p>
    <el-button v-if="admin" type="primary" @click="create">新建流水线</el-button>
  </div>
  <el-table v-loading="loading" :data="pipelineRows" stripe empty-text="请先在 Git → 仓库管理中关联项目">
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
    <el-table-column label="CD / 测试环境" min-width="130" show-overflow-tooltip>
      <template #default="{row}">{{ jobName(row.pipeline?.cd_job_id) }}
        <div v-if="agentEnabled && admin && row.pipeline?.cd_job_id">
          <router-link :to="{ path:'/admin/agent/testcase', query:{ project:row.link.project_id, tab:'cd' } }">部署后回归</router-link>
        </div>
      </template>
    </el-table-column>
    <el-table-column label="状态" width="104">
      <template #default="{row}"><el-tag :type="row.pipeline?.enabled && row.link.enabled ? 'success':'info'">
        {{ row.pipeline ? (row.pipeline.enabled && row.link.enabled ? '已启用':'已停用') : '未配置' }}
      </el-tag></template>
    </el-table-column>
    <el-table-column v-if="admin" label="操作" width="120" fixed="right">
      <template #default="{row}"><el-button link type="primary" :disabled="!row.link.enabled" @click="open(row)">配置</el-button></template>
    </el-table-column>
  </el-table>
  <el-dialog v-model="visible" :title="creating ? '新建流水线' : '配置流水线'" width="min(550px, 94vw)">
    <el-form label-position="top">
      <el-form-item v-if="creating" label="仓库" required>
        <el-select v-model="form.repository_id" filterable placeholder="请选择仓库" @change="selectNewRepository">
          <el-option v-for="r in newRepositories" :key="r.id" :label="r.name + ' / ' + r.link.full_name" :value="r.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="目标分支" required>
        <el-select v-model="form.target_branch" filterable :loading="branchesLoading"
                   :disabled="!selected || branchesLoading" placeholder="请选择仓库分支"
                   no-data-text="该仓库暂无可用分支">
          <el-option v-for="branch in branchOptions" :key="branch.name" :label="branch.name" :value="branch.name" />
        </el-select>
      </el-form-item>
      <el-form-item v-for="stage in stages" :key="stage.key" :label="stage.label">
        <el-select v-model="form[stage.key]" clearable placeholder="不执行该阶段" no-data-text="请先为该仓库关联仅手动 Job">
          <el-option v-for="j in options" :key="j.id" :label="j.connection_name + ' / ' + j.job_name" :value="j.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="CD 部署 Job">
        <el-select v-model="form.cd_job_id" clearable placeholder="不配置自动部署" no-data-text="请先为该仓库创建并绑定测试环境部署 Job">
          <el-option v-for="j in deploymentOptions" :key="j.id" :label="j.connection_name + ' / ' + j.job_name" :value="j.id" />
        </el-select>
      </el-form-item>
      <el-checkbox v-model="form.auto_deploy_test" :disabled="!form.cd_job_id">合并后自动部署到测试环境</el-checkbox>
      <p class="help">CD Job 必须已经在交付模块绑定当前仓库的测试环境。生产环境仍需人工审批。</p>
      <p class="help">选择仅手动的 Job，并配置字符串参数 COMMIT_SHA。验证任务不应拥有上线凭证。</p>
      <el-checkbox v-model="form.publish_status" :disabled="!form.verify_job_id">回写 Git 提交检查状态</el-checkbox>
      <p v-if="form.publish_status && selected?.provider === 'github'" class="help">将检查状态 <code>SDLC/{{ form.target_branch }}</code> 发布到 GitHub。服务账号需要 Commit statuses 写入权限。可在目标分支保护规则中将其设为必需检查。</p>
      <p v-else-if="form.publish_status && selected?.provider === 'gitlab'" class="help">将检查状态 <code>SDLC/{{ form.target_branch }}</code> 发布到 GitLab。服务账号需要 api 权限，请在 GitLab 单独配置合并限制。</p>
      <p v-else-if="form.publish_status" class="help">请在 Gitea 的目标分支保护中添加必需检查 <code>SDLC/{{ form.target_branch }}</code>。本平台保留已有的远端保护规则。</p>
      <el-form-item label="启用流水线"><el-switch v-model="form.enabled" /></el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button :loading="saving" type="primary" :disabled="!selected || !form.target_branch" @click="save">保存规则</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
const agentEnabled = import.meta.env.VITE_TEST_AGENT === '1'
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { fetchBranches, fetchPipelines, setPipeline } from '../../api/delivery'
import { showActionError } from '../../utils/actionFeedback'

const emit = defineEmits(['saved'])
const props = defineProps({ jobs: Array, repositories: Array, admin: Boolean })
const stages = [{ key: 'verify_job_id', label: '合并请求验证 Job' }, { key: 'package_job_id', label: '合并后打包 Job' }]
const configurations = ref([])
const selected = ref(null)
const form = ref({})
const creating = ref(false)
const visible = ref(false)
const loading = ref(false)
const saving = ref(false)
const branchOptions = ref([])
const branchesLoading = ref(false)
const pipelineRows = computed(() => props.repositories.filter(r => r.link).flatMap(r => {
  const items = configurations.value.filter(p => p.repository_id === r.id)
  return items.length ? items.map(p => ({ ...r, pipeline: p })) : [{ ...r, pipeline: null }]
}))
const options = computed(() => props.jobs.filter(j => !j.is_deployment && j.enabled && j.repository_id === selected.value?.id &&
  j.project_id === selected.value?.link.project_id && j.trigger_mode === 'manual'))
const deploymentOptions = computed(() => props.jobs.filter(j => j.is_deployment && j.enabled && j.repository_id === selected.value?.id &&
  j.project_id === selected.value?.link.project_id))
const newRepositories = computed(() => props.repositories.filter(r => r.link?.enabled))
const jobName = id => id ? props.jobs.find(j => j.id === id)?.job_name || 'Job 已失效' : '—'

function open(row) {
  creating.value = false
  selected.value = row
  const p = row.pipeline
  form.value = { target_branch: p?.target_branch || row.default_branch, verify_job_id: p?.verify_job_id,
    package_job_id: p?.package_job_id, cd_job_id: p?.cd_job_id, auto_deploy_test: p?.auto_deploy_test ?? false,
    enabled: p?.enabled ?? true, publish_status: p?.publish_status ?? false }
  visible.value = true
  loadBranches(row.id, form.value.target_branch)
}
function create() {
  creating.value = true
  selected.value = null
  form.value = { repository_id: null, target_branch: '', verify_job_id: undefined, package_job_id: undefined,
    cd_job_id: undefined, auto_deploy_test: false, enabled: true, publish_status: false }
  visible.value = true
}
function selectNewRepository(id) {
  selected.value = newRepositories.value.find(r => r.id === id) || null
  if (selected.value) {
    form.value.target_branch = selected.value.default_branch
    loadBranches(selected.value.id, form.value.target_branch)
  }
}
async function loadBranches(repositoryId, currentBranch) {
  branchesLoading.value = true
  branchOptions.value = []
  try {
    const { data } = await fetchBranches(repositoryId, 1)
    branchOptions.value = Array.isArray(data) ? data.map(item => ({ name: item.name })) : []
    if (currentBranch && !branchOptions.value.some(item => item.name === currentBranch)) {
      branchOptions.value.unshift({ name: currentBranch })
    }
  } catch (e) {
    showActionError(e, '读取仓库分支失败')
    if (currentBranch) branchOptions.value = [{ name: currentBranch }]
  } finally {
    branchesLoading.value = false
  }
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
    await setPipeline(selected.value.id, { ...form.value, auto_deploy_test: !!form.value.cd_job_id && form.value.auto_deploy_test,
      publish_status: !!form.value.verify_job_id && form.value.publish_status })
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
