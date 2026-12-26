<template>
  <div v-loading="loading" class="jenkins-workspace">
    <el-alert v-if="loadError" type="error" :closable="false" :title="loadError" show-icon>
      <el-button link type="primary" @click="loadData()">重新加载</el-button>
    </el-alert>
    <el-tabs v-else v-model="activeTab" class="devops-tabs">
      <el-tab-pane label="连接管理" name="connections">
        <div v-if="!canManage && !loading" class="guide">
          <el-icon><Lock /></el-icon>
          <h2>连接由系统管理员管理</h2>
          <p>可在 Job 管理和构建记录中查看您有权限访问的项目。</p>
          <el-button @click="navigate('jobs')">查看已关联 Job</el-button>
        </div>
        <div v-else-if="!connections.length && !loading" class="guide">
          <el-icon><Connection /></el-icon>
          <h2>连接 Jenkins 服务器</h2>
          <p>使用服务地址、用户名和 API Token 验证连接，再选择已有的 Job 关联项目和仓库。</p>
          <el-button type="primary" :icon="Plus" @click="openConnection()">添加连接</el-button>
        </div>
        <template v-else-if="canManage">
          <div class="project-tab-toolbar">
            <span>{{ verified.length }} / {{ connections.length }} 个连接已验证</span>
            <el-button type="primary" :icon="Plus" @click="openConnection()">添加连接</el-button>
          </div>
          <el-table :data="connections" row-key="id" stripe>
            <el-table-column label="Jenkins 服务器" min-width="186">
              <template #default="{ row }">
                <strong>{{ row.name }}</strong>
                <a class="subtext" :href="row.base_url" target="_blank" rel="noopener noreferrer">{{ row.base_url }}</a>
              </template>
            </el-table-column>
            <el-table-column label="账号 / 版本" min-width="110" show-overflow-tooltip>
              <template #default="{ row }">{{ row.username }}<span class="subtext">{{ row.version || '—' }}</span></template>
            </el-table-column>
            <el-table-column label="连接状态" min-width="144">
              <template #default="{ row }">
                <el-tag :type="row.enabled ? tagType(row.connection_status) : 'info'">
                  {{ row.enabled ? connectionStatusLabel(row.connection_status) : '已停用' }}
                </el-tag>
                <span v-if="row.last_error" class="subtext problem">{{ row.last_error }}</span>
                <span v-else class="subtext">{{ formatDate(row.last_verified_at) || '尚未验证' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="252" fixed="right" class-name="jenkins-actions">
              <template #default="{ row }">
                <el-button link type="primary" :disabled="!row.enabled" :loading="busy === 'verify' + row.id" @click="verify(row)">验证连接</el-button>
                <el-button link type="primary" :disabled="!isVerified(row)" @click="openJob(null, row.id)">关联 Job</el-button>
                <el-button link type="primary" @click="openConnection(row)">编辑</el-button>
                <el-button link type="danger" @click="removeConnection(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </template>
      </el-tab-pane>
      <el-tab-pane label="Job 管理" name="jobs">
        <div class="project-tab-toolbar">
          <span>已关联 {{ jobs.filter(item => item.connection_id).length }} 个 Job</span>
          <el-button v-if="canManage && verified.length" type="primary" :icon="Link" @click="openJob()">关联 Job</el-button>
          <el-button v-else-if="canManage" type="primary" @click="navigate('connections')">前往验证连接</el-button>
        </div>
        <el-table :data="jobs" row-key="id" empty-text="暂无已关联的 Job" stripe>
          <el-table-column label="Job / 连接" min-width="156" show-overflow-tooltip>
            <template #default="{ row }">
              <a v-if="safeUrl(row.jenkins_url)" :href="row.jenkins_url" target="_blank" rel="noopener noreferrer">{{ row.job_name }}</a>
              <span v-else>{{ row.job_name }}</span>
              <span class="subtext">{{ row.connection_name || '历史登记，未关联连接' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="项目 / 仓库" min-width="134" show-overflow-tooltip>
            <template #default="{ row }">
              <router-link v-if="row.project_id" :to="{ name: 'project-detail', params: { id: row.project_id } }">
                {{ projectName(row.project_id) }}
              </router-link>
              <span class="subtext">{{ repoName(row.repository_id) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="触发规则" width="115">
            <template #default="{ row }">
              {{ !row.enabled ? '已停用' : row.is_deployment ? '环境部署' : row.is_pipeline ? '流水线' : modeNames[row.trigger_mode] }}
              <code v-if="row.trigger_mode !== 'manual'" class="subtext">{{ row.branch_pattern }}</code>
            </template>
          </el-table-column>
          <el-table-column label="最近运行" min-width="140">
            <template #default="{ row }">
              <template v-if="row.last_run">
                <el-tag :type="tagType(row.last_run.status)">{{ buildStatusLabel(row.last_run.status) }}</el-tag>
                <span v-if="row.last_run.build_number"> #{{ row.last_run.build_number }}</span>
                <span v-else-if="row.last_run.queue_id"> 队列 #{{ row.last_run.queue_id }}</span>
              </template>
              <span v-else>—</span>
              <span v-if="row.last_error || row.last_run?.last_error" class="subtext problem">{{ row.last_error || row.last_run.last_error }}</span>
              <span v-else class="subtext">{{ row.last_synced_at ? formatDate(row.last_synced_at) + ' 同步' : '尚未同步' }}</span>
            </template>
          </el-table-column>
          <el-table-column :width="canManage ? 226 : 88" label="操作" fixed="right" class-name="jenkins-actions">
            <template #default="{ row }">
              <el-button link type="primary" @click="showBuilds(row)">记录</el-button>
              <template v-if="canManage">
                <el-button link type="primary" :disabled="!canRun(row)" :loading="busy === 'sync' + row.id" @click="sync(row)">同步</el-button>
                <el-button link type="primary" :disabled="row.is_deployment || !canRun(row)" :loading="busy === 'trigger' + row.id" @click="trigger(row)">触发构建</el-button>
                <el-dropdown v-if="!row.is_deployment && !row.is_pipeline" trigger="click" @command="command => command === 'edit' ? openJob(row) : unlink(row)">
                  <el-button link type="primary" class="more">更多<el-icon><ArrowDown /></el-icon></el-button>
                  <template #dropdown>
                    <el-dropdown-menu>
                      <el-dropdown-item command="edit" :disabled="!verified.some(item => item.id === row.connection_id)">编辑规则</el-dropdown-item>
                      <el-dropdown-item command="unlink">解除关联</el-dropdown-item>
                    </el-dropdown-menu>
                  </template>
                </el-dropdown>
              </template>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
      <el-tab-pane label="流水线" name="pipelines">
        <PipelinePanel v-if="activeTab === 'pipelines'" :repositories="repositories" :jobs="jobs" :admin="canManage" @saved="loadData()" />
      </el-tab-pane>
      <el-tab-pane label="构建记录" name="builds">
        <div class="project-tab-toolbar">
          <div class="build-filters">
            <el-select v-model="pipelineFilter" clearable filterable placeholder="全部流水线" aria-label="筛选流水线" style="width: 260px">
              <el-option v-for="item in pipelineOptions" :key="item.key" :value="item.key" :label="item.label" />
            </el-select>
            <el-select v-model="jobFilter" clearable filterable placeholder="全部 Job" aria-label="筛选 Job" style="width: 240px">
              <el-option v-for="item in jobs" :key="item.id" :value="item.id" :label="[item.connection_name, item.job_name].filter(Boolean).join(' / ')" />
            </el-select>
            <el-tag v-if="commitFilter" closable @close="navigate('builds')">
              提交 {{ builds[0]?.commit_sha?.slice(0, 8) || '#' + commitFilter }}
            </el-tag>
          </div>
          <el-button :icon="Refresh" :loading="loading" @click="loadData()">刷新记录</el-button>
        </div>
        <el-table :data="filteredBuilds" stripe row-key="id" :empty-text="commitFilter ? '该提交暂无匹配的构建记录' : '暂无匹配的构建记录'">
          <el-table-column label="Job / 构建号" min-width="150" show-overflow-tooltip>
            <template #default="{ row }">
              <a v-if="safeUrl(row.build_url)" :href="row.build_url" target="_blank" rel="noopener noreferrer">{{ row.job_name }} #{{ row.build_number }}</a>
              <span v-else>{{ row.job_name }} #{{ row.build_number }}</span>
              <span class="subtext">{{ projectName(row.project_id) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态 / 耗时" width="112">
            <template #default="{ row }">
              <el-tag :type="tagType(row.status)">{{ buildStatusLabel(row.status) }}</el-tag>
              <span class="subtext">{{ row.duration_seconds == null ? '—' : row.duration_seconds + ' 秒' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="提交 / 分支" min-width="122" show-overflow-tooltip>
            <template #default="{ row }">
              <router-link v-if="row.commit_id" :to="{ name: 'devops', query: { module: 'git', tab: 'commits', commitId: row.commit_id } }">
                <code>{{ row.commit_sha?.slice(0, 8) }}</code>
              </router-link>
              <code v-else>{{ row.commit_sha?.slice(0, 8) || '—' }}</code>
              <span v-if="row.branch_name && row.branch_name !== 'detached'" class="subtext">{{ row.branch_name }}</span>
            </template>
          </el-table-column>
          <el-table-column label="时间 / 触发人" min-width="148">
            <template #default="{ row }">{{ formatDate(row.started_at || row.create_time) }}<span class="subtext">{{ row.trigger_user || '—' }}</span></template>
          </el-table-column>
          <el-table-column label="构建详情" width="170" fixed="right">
            <template #default="{ row }">
              <div class="evidence">
                <a v-if="safeUrl(row.console_url)" :href="row.console_url" target="_blank" rel="noopener noreferrer">日志</a>
                <a v-if="row.test_total != null && safeUrl(row.build_url)" :href="row.build_url + 'testReport/'" target="_blank" rel="noopener noreferrer">测试 {{ row.test_total - row.test_failed }}/{{ row.test_total }}</a>
                <el-popover v-if="row.artifacts.length" trigger="click" width="280">
                  <template #reference><el-button link type="primary">制品</el-button></template>
                  <div v-for="file in row.artifacts" :key="file.url" class="artifact">
                    <a v-if="safeUrl(file.url)" :href="file.url" target="_blank" rel="noopener noreferrer">{{ file.name }}</a>
                  </div>
                </el-popover>
                <span v-if="!row.console_url && !row.artifacts.length">—</span>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>
    <JenkinsConnectionDialog v-if="connectionVisible" :connection="selectedConnection"
                             @close="connectionVisible = false" @saved="connectionSaved" />
    <JenkinsJobDialog v-if="jobVisible" :job="selectedJob" :connections="verified" :projects="projects"
                      :selected-connection="chosenConnectionId" :repositories="repositories"
                      @close="jobVisible = false" @saved="jobSaved" />
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowDown, Connection, Link, Lock, Plus, Refresh } from '@element-plus/icons-vue'

import {
  deleteJenkinsConnection, deleteJenkinsJob, fetchDevopsRepositories, fetchJenkinsBuilds, repositoryLinks,
  fetchJenkinsConnections, fetchJenkinsJobs, syncJenkinsJob, testJenkinsConnection, triggerJenkinsJob
} from '../../api/devops'
import { fetchProjects } from '../../api/projects'
import { showActionError } from '../../utils/actionFeedback'
import { buildStatusLabel, tagType } from '../../utils/delivery'
import { fetchPipelines } from '../../api/delivery'
import JenkinsConnectionDialog from './JenkinsConnectionDialog.vue'
import JenkinsJobDialog from './JenkinsJobDialog.vue'
import PipelinePanel from './PipelinePanel.vue'

const props = defineProps({ tab: { type: String, required: true } })
const emit = defineEmits(['navigate'])
const navigate = value => emit('navigate', value)
const activeTab = computed({ get: () => props.tab, set: navigate })
const canManage = ref(false)
const loading = ref(true)
const loadError = ref('')
const busy = ref('')
const connections = ref([])
const jobs = ref([])
const builds = ref([])
const projects = ref([])
const repositories = ref([])
const selectedConnection = ref(null)
const connectionVisible = ref(false)
const selectedJob = ref(null)
const chosenConnectionId = ref(null)
const jobVisible = ref(false)
const jobFilter = ref(null)
const pipelineFilter = ref(null)
const pipelineConfigs = ref([])
const route = useRoute()
const commitFilter = computed(() => {
  const id = Number(route.query.commitId)
  return activeTab.value === 'builds' && Number.isSafeInteger(id) && id > 0 ? id : undefined
})
const isVerified = item => item.enabled && item.connection_status === 'connected'
const verified = computed(() => connections.value.filter(isVerified))
const canRun = job => job.enabled && verified.value.some(item => item.id === job.connection_id)
const projectName = id => projects.value.find(item => item.id === id)?.name || (id ? '项目 #' + id : '—')
const pipelineOptions = computed(() => pipelineConfigs.value.map(item => {
  const repo = repositories.value.find(row => row.id === item.repository_id)
  const jobsForPipeline = [item.verify_job_id, item.package_job_id, item.cd_job_id].filter(Boolean)
  return { key: item.repository_id + ':' + item.target_branch, label: (repo?.name || '仓库 #' + item.repository_id) + ' / ' + item.target_branch,
    jobIds: jobsForPipeline }
}))
const filteredBuilds = computed(() => {
  if (!pipelineFilter.value) return builds.value
  const selected = pipelineOptions.value.find(item => item.key === pipelineFilter.value)
  if (!selected) return builds.value
  return builds.value.filter(item => selected.jobIds.includes(item.job_id))
})
const repoName = id => repositories.value.find(item => item.id === id)?.name || '—'
const safeUrl = value => /^https?:\/\//i.test(value || '')
const formatDate = value => value ? value.slice(0, 16).replace('T', ' ') : ''
const modeNames = { manual: '仅手动', push: 'Git 推送', approved: '评审通过' }
function connectionStatusLabel(value) {
  const states = { pending: '待验证', connected: '已连接', failed: '连接失败' }
  return states[value?.toLowerCase()] || value || '—'
}

let generation = 0
let timer
async function loadData(background = false) {
  const current = ++generation
  if (!background) loading.value = true
  try {
    const [instances, linked, history, projectList, repoList, repoScope, pipelineList] = await Promise.all([
      fetchJenkinsConnections(), fetchJenkinsJobs(),
      fetchJenkinsBuilds({ job_id: jobFilter.value || undefined, commit_id: commitFilter.value }),
      background ? null : fetchProjects(), background ? null : fetchDevopsRepositories(),
      background ? null : repositoryLinks(), fetchPipelines()
    ])
    if (generation !== current) return
    canManage.value = instances.data.can_manage
    connections.value = instances.data.items
    jobs.value = linked.data
    builds.value = history.data
    pipelineConfigs.value = pipelineList.data
    if (projectList) projects.value = projectList.data
    if (repoList) repositories.value = repoList.data.map(repo => ({
      ...repo, link: repoScope.data.find(binding => binding.repository_id === repo.id)
    }))
    loadError.value = ''
  } catch (error) {
    if (generation === current && !error.sessionExpired) loadError.value = error.apiMessage || '加载 Jenkins 数据失败'
  } finally {
    if (generation === current) loading.value = false
  }
}
watch([jobFilter, commitFilter], () => loadData())
onMounted(() => {
  loadData()
  timer = setInterval(() => {
    if (!document.hidden && !loading.value && !busy.value && activeTab.value !== 'connections') loadData(true)
  }, 15000)
})
onUnmounted(() => { clearInterval(timer); generation++ })

async function act(key, action) {
  if (busy.value) return
  busy.value = key
  try {
    await action()
  } catch (error) {
    if (!['cancel', 'close'].includes(error)) showActionError(error, 'Jenkins 操作失败')
  } finally {
    busy.value = ''
    await loadData(true)
  }
}
function openConnection(row = null) {
  selectedConnection.value = row
  connectionVisible.value = true
}
function connectionSaved() {
  connectionVisible.value = false
  loadData()
}
function verify(row) {
  act('verify' + row.id, async () => {
    const { data } = await testJenkinsConnection(row.id)
    if (isVerified(data)) ElMessage.success('Jenkins 连接验证成功')
    else ElMessage.error(data.last_error || '连接失败')
  })
}
function removeConnection(row) {
  act('remove' + row.id, async () => {
    await ElMessageBox.confirm('确认删除连接「' + row.name + '」及已保存的凭证？', '删除连接')
    await deleteJenkinsConnection(row.id)
    ElMessage.success('连接已删除')
  })
}
function openJob(row = null, connectionId = null) {
  selectedJob.value = row
  chosenConnectionId.value = connectionId
  jobVisible.value = true
}
function jobSaved() {
  jobVisible.value = false
  navigate('jobs')
  loadData()
}
function unlink(row) {
  act('unlink' + row.id, async () => {
    await ElMessageBox.confirm('解除「' + row.job_name + '」的关联将停止自动构建。远端 Job 和已有构建记录将保留。', '解除关联')
    await deleteJenkinsJob(row.id)
    if (jobFilter.value === row.id) jobFilter.value = null
    ElMessage.success('已解除关联')
  })
}
function trigger(row) {
  act('trigger' + row.id, async () => {
    await ElMessageBox.confirm('将使用 Jenkins 默认参数执行「' + row.job_name + '」。请确认构建内容和目标环境。', '触发构建',
      { confirmButtonText: '确认触发', cancelButtonText: '取消', type: 'warning' })
    const { data } = await triggerJenkinsJob(row.id)
    ElMessage.success('已加入 Jenkins 队列 #' + data.queue_id)
  })
}
function sync(row) {
  act('sync' + row.id, async () => {
    const { data } = await syncJenkinsJob(row.id)
    ElMessage.success('已同步 ' + data.count + ' 条构建记录')
  })
}
function showBuilds(row) {
  jobFilter.value = row.id
  navigate('builds')
}
</script>

<style scoped>
.jenkins-workspace { min-width: 0; min-height: 220px; }
.project-tab-toolbar { color: var(--el-text-color-regular); font-size: 13px; }
.guide {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 46px 24px;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  text-align: center;
}
.guide > .el-icon {
  padding: 12px;
  border-radius: 50%;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
  font-size: 25px;
}
.guide h2 { margin: 14px 0 6px; font-size: 18px; color: var(--el-text-color-primary); }
.guide p { margin: 0 0 20px; color: var(--el-text-color-regular); max-width: 31em; line-height: 1.7; font-size: 14px; }
.subtext { display: block; overflow-wrap: anywhere; color: var(--el-text-color-secondary); font-size: 12px; }
.problem { color: var(--el-color-danger); }
a { color: var(--el-color-primary); text-decoration: none; }
a:hover { text-decoration: underline; }
.artifact { overflow-wrap: anywhere; }
.jenkins-workspace :deep(td.jenkins-actions .cell) { display: flex; align-items: center; gap: 9px; }
.jenkins-workspace :deep(td.jenkins-actions .el-button) { margin: 0; padding-inline: 0; }
.jenkins-workspace :deep(.el-dropdown) { vertical-align: middle; }
.build-filters, .evidence { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
</style>
