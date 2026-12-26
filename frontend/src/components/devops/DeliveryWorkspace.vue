<template>
  <div v-loading="loading" class="delivery">
    <el-tabs :model-value="tab" @update:model-value="name => go(name)">
      <el-tab-pane name="trace" label="交付追溯" />
      <el-tab-pane name="environments" label="环境管理" />
      <el-tab-pane name="releases" label="发布管理" />
      <el-tab-pane name="deployments" label="部署记录" />
    </el-tabs>
    <div class="bar">
      <el-select :model-value="projectId" filterable aria-label="交付项目" placeholder="选择交付项目"
                 style="width: min(300px, 100%)" @update:model-value="id => go(tab, {projectId:id})">
        <el-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name" />
      </el-select>
      <router-link v-if="data" :to="{name:'project-detail',params:{id:projectId}}">项目详情</router-link>
      <el-tag v-if="data?.read_only" type="info">项目已结束 · 只读</el-tag>
      <el-tag v-if="releaseId && data" closable @close="go(tab)">
        版本 {{ data.releases.find(r => r.id === releaseId)?.version || '#' + releaseId }}
      </el-tag>
      <div class="controls">
        <el-button :icon="Refresh" @click="refresh">刷新</el-button>
        <el-button v-if="connected && tab === 'environments' && data.can_admin" type="primary" :icon="Plus"
                   @click="open('environment')">新增环境</el-button>
        <el-button v-if="connected && tab === 'releases' && data.can_manage" type="primary" :icon="Plus"
                   @click="open('release')">创建版本</el-button>
      </div>
    </div>
    <el-alert v-if="problem" type="error" :title="problem" :closable="false" show-icon />
    <el-empty v-else-if="!data && !loading" description="请选择可访问的项目" />
    <el-empty v-else-if="data && !connected" description="此项目尚未关联 Gitea 仓库">
      <p class="muted">关联项目后，可从代码提交追溯到版本发布和环境部署。</p>
      <router-link :to="{name: 'devops', query: {module: 'git', tab: 'repositories'}}">前往仓库管理</router-link>
    </el-empty>
    <template v-else-if="data">
      <div v-if="tab === 'trace'" class="trace-options">
        <el-select :model-value="filters.iteration" clearable filterable aria-label="按迭代筛选" placeholder="全部迭代"
                   style="width: 172px" @update:model-value="v => changeFilter('iteration', v)">
          <el-option :value="0" label="未安排迭代" />
          <el-option v-for="i in data.iterations" :key="i.id" :value="i.id" :label="i.name" />
        </el-select>
        <el-select v-if="data.components?.length" :model-value="filters.component" clearable filterable aria-label="按组件筛选"
                   placeholder="全部发布组件" style="width: 174px" @update:model-value="v => changeFilter('component', v)">
          <el-option v-for="c in data.components" :key="c.id" :value="c.id" :label="c.name" />
        </el-select>
        <el-input v-model.trim="prSearch" clearable placeholder="PR 编号" aria-label="合并请求编号" style="width: 120px"
                  @keyup.enter="changeFilter('pr', positive(prSearch))" @change="v => changeFilter('pr', positive(v))" />
        <el-button v-if="Object.values(filters).some(v => v != null)" link type="primary" @click="go('trace')">重置筛选</el-button>
      </div>
      <DeliveryTrace v-if="tab === 'trace'" :data="data" :page="page" :keyword="keyword"
                     :object-type="objectType" :object-id="objectId" @clear-item="go('trace')" @search="search"
                     @version="version" @deployments="deployments" />
      <template v-else-if="tab === 'environments'">
        <p class="note">每个环境使用独立的 Jenkins 部署 Job。当前版本仅在部署成功后更新。</p>
        <el-table :data="data.environments" row-key="id" stripe empty-text="暂无环境，请由系统管理员绑定部署 Job">
          <el-table-column label="环境" min-width="120">
            <template #default="{row}"><strong>{{ row.name }}</strong><div class="muted">{{ kinds[row.kind] }}</div></template>
          </el-table-column>
          <el-table-column label="仓库 / Jenkins 任务" min-width="165" show-overflow-tooltip>
            <template #default="{row}">{{ data.repositories[row.repository_id] }}<div class="muted">{{ data.job_names[row.job_id] }}</div></template>
          </el-table-column>
          <el-table-column label="当前版本" min-width="125">
            <template #default="{row}">
              <el-button v-if="current(row)" link type="primary" @click="version(current(row).release_id)">{{ current(row).snapshot.version }}</el-button>
              <span v-else class="muted">尚未部署</span>
              <div v-if="current(row)" class="muted">{{ dateTime(current(row).finished_at) }}</div>
            </template>
          </el-table-column>
          <el-table-column label="状态" min-width="106">
            <template #default="{row}">
            <el-tag v-if="row.pending_deployment_id" :type="tagType(run(row.pending_deployment_id)?.status)">
              {{ runStates[run(row.pending_deployment_id)?.status] || '处理中' }}
            </el-tag>
              <el-tag v-else :type="row.enabled ? 'success' : 'info'">{{ row.enabled ? '可用' : '已停用' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column v-if="data.can_admin" label="操作" width="96" fixed="right">
            <template #default="{row}">
              <el-button link :type="row.enabled ? 'danger' : 'primary'" :disabled="!!row.pending_deployment_id"
                         @click="toggle(row)">{{ row.enabled ? '停用' : '启用' }}</el-button>
            </template>
          </el-table-column>
        </el-table>
      </template>
      <template v-else-if="tab === 'releases'">
        <p class="note">部署到测试环境后，关联已完成且全部用例通过的测试单，即可完成测试交付。</p>
        <ReleaseTable :data="data" :release-id="releaseId" @open="open" @deployments="deployments" />
      </template>
      <DeliveryHistory v-else :data="data" :release-id="releaseId" @open="open" @version="version" />
      <DeliveryDialog v-if="dialog" :data="data" :row="dialog.row" :action="dialog.action" @close="dialog = null" @saved="saved" />
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { Plus, Refresh } from '@element-plus/icons-vue'
import { fetchProjects } from '../../api/projects'
import { repositoryLinks } from '../../api/devops'
import { fetchDelivery, toggleEnvironment } from '../../api/delivery'
import { showActionError } from '../../utils/actionFeedback'
import { kinds, dateTime, pending, runStates, tagType } from '../../utils/delivery'
import DeliveryTrace from './DeliveryTrace.vue'
import ReleaseTable from './ReleaseTable.vue'
import DeliveryHistory from './DeliveryHistory.vue'
import DeliveryDialog from './DeliveryDialog.vue'

const props = defineProps({ tab: String })
const route = useRoute()
const router = useRouter()
const projects = ref([])
const data = ref(null)
const problem = ref('')
const dialog = ref(null)
const loading = ref(true)
const defaultId = ref()
const positive = value => Number.isSafeInteger(Number(value)) && Number(value) > 0 ? Number(value) : undefined
const projectId = computed(() => positive(route.query.projectId) || defaultId.value)
const releaseId = computed(() => positive(route.query.releaseId))
const objectType = computed(() => ['requirement','task','bug'].includes(route.query.objectType) ? route.query.objectType : undefined)
const objectId = computed(() => objectType.value && positive(route.query.objectId))
const keyword = computed(() => String(route.query.keyword || ''))
const page = computed(() => positive(route.query.page) || 1)
const filters = computed(() => ({ iteration: route.query.iteration === '0' ? 0 : positive(route.query.iteration),
  component: positive(route.query.component), pr: positive(route.query.pr) }))
const prSearch = ref('')
watch(() => filters.value.pr, value => { prSearch.value = value ? String(value) : '' }, { immediate: true })
const changeFilter = (key, value) => go('trace', { ...filters.value, [key]: value, keyword: keyword.value || undefined,
  objectType: objectType.value, objectId: objectId.value })
const connected = computed(() => data.value && Object.keys(data.value.repositories).length > 0)
const run = id => data.value.deployments.find(d => d.id === id)
const current = env => run(env.current_deployment_id)
let timer, generation = 0

function go(tab, extra = {}) {
  return router.push({ name: 'devops', query: { module: 'delivery', tab, projectId: projectId.value, ...extra } })
}
const version = releaseId => go('releases', { releaseId })
const deployments = releaseId => go('deployments', { releaseId })
const search = (keyword, page) => go('trace', { ...filters.value, objectType: objectType.value, objectId: objectId.value, keyword: keyword || undefined, page })
const open = (action, row) => { dialog.value = { action, row } }

async function load(background = false) {
  const id = projectId.value
  const request = ++generation
  if (!background) loading.value = true
  if (data.value?.project.id !== id) data.value = null
  try {
    if (id) {
      const result = await fetchDelivery(id, { object_type: objectType.value, object_id: objectId.value, page: page.value,
        keyword: keyword.value || undefined, iteration_id: filters.value.iteration,
        component_id: filters.value.component, pull_number: filters.value.pr })
      if (request !== generation || id !== projectId.value) return
      if (!background || !dialog.value) data.value = result.data
    }
    problem.value = ''
  } catch (e) {
    if (request !== generation) return
    data.value = null
    problem.value = e.response?.data?.detail || '无法读取项目交付记录，请重新加载'
  } finally {
    if (request === generation) loading.value = false
  }
}

async function refresh() {
  if (!projects.value.length) {
    try {
      const [all, links] = await Promise.all([fetchProjects(), repositoryLinks()])
      projects.value = all.data
      defaultId.value = links.data[0]?.project_id || projects.value[0]?.id
    } catch (e) {
      loading.value = false
      problem.value = '无法读取项目列表，请重新加载'
      return
    }
  }
  await load()
}

async function toggle(row) {
  try {
    await ElMessageBox.confirm('确认' + (row.enabled ? '停用' : '启用') + '环境 ' + row.name + '？', '环境管理', { type: 'warning' })
    await toggleEnvironment(row.id, !row.enabled)
    await load()
  } catch (e) { if (e !== 'cancel' && e !== 'close') showActionError(e, '更新环境失败') }
}

async function saved(action) {
  dialog.value = null
  if (['rollback', 'deploy'].includes(action) && props.tab !== 'deployments') await go('deployments')
  else if (action === 'release' && releaseId.value) await go('releases')
  else await load()
}

watch(() => route.fullPath, () => {
  if (route.query.module !== 'delivery') return
  dialog.value = null
  load()
})
onMounted(() => {
  refresh()
  timer = window.setInterval(() => {
    if (!document.hidden && !dialog.value && !loading.value && data.value?.deployments.some(d => pending(d.status))) load(true)
  }, 15000)
})
onUnmounted(() => { generation++; window.clearInterval(timer) })
</script>

<style scoped>
.delivery { min-height: 210px; }
.trace-options { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
.bar, .controls { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; }
.bar { margin-bottom: 20px; }
.controls { margin-left: auto; }
.controls .el-button { margin: 0; }
.delivery :deep(.muted), .note { color: #64748b; font-size: 13px; line-height: 1.6; }
.delivery :deep(a) { color: #1468b9; text-decoration: none; }
.delivery :deep(a:hover) { text-decoration: underline; }
.delivery :deep(.el-empty) { padding: 45px 0; }
.delivery :deep(.el-empty__bottom) { margin-top: 4px; }
@media (max-width: 640px) {
  .controls { margin-left: 0; }
  .delivery :deep(.el-tabs__item) { padding: 0 10px; }
}
</style>
