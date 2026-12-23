<template>
  <div class="git-workspace">
    <el-tabs v-model="activeTab" class="devops-tabs">
      <el-tab-pane label="Git 平台" name="platforms">
        <div class="project-tab-toolbar">
          <span class="devops-tab-hint">先验证平台连接，再接入仓库与代码事件。</span>
          <el-button type="primary" @click="openGitPlatformDialog">新增平台</el-button>
        </div>
        <el-table :data="gitPlatforms" stripe empty-text="暂无 Git 平台配置">
          <el-table-column prop="name" label="配置名称" min-width="160" />
          <el-table-column label="平台" width="120">
            <template #default="{ row }"><el-tag effect="plain">{{ gitPlatformLabel(row.provider) }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="base_url" label="服务地址" min-width="260" show-overflow-tooltip />
          <el-table-column label="连接账号" width="150">
            <template #default="{ row }">{{ row.authenticated_username || '-' }}</template>
          </el-table-column>
          <el-table-column label="状态" width="120">
            <template #default="{ row }"><el-tag :type="gitPlatformStatusType(row.connection_status)">{{ gitPlatformStatusLabel(row.connection_status) }}</el-tag></template>
          </el-table-column>
          <el-table-column label="最近验证" width="180">
            <template #default="{ row }">{{ row.last_verified_at || '-' }}</template>
          </el-table-column>
          <el-table-column label="操作" width="150" fixed="right">
            <template #default="{ row }">
              <el-tooltip content="测试连接" placement="top"><el-button circle :icon="Connection" :loading="testingGitPlatformId === row.id" @click="testGitPlatform(row)" /></el-tooltip>
              <el-tooltip content="编辑配置" placement="top"><el-button circle :icon="Edit" @click="editGitPlatform(row)" /></el-tooltip>
              <el-tooltip content="删除配置" placement="top"><el-button circle type="danger" :icon="Delete" @click="removeGitPlatform(row)" /></el-tooltip>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane label="仓库管理" name="repositories">
        <RepositoryAccess :repositories="repositories" :platforms="gitPlatforms" :links="repoLinks" :admin="canAdmin"
          :provider-name="gitPlatformLabel" @create="openRepositoryDialog" @edit="editRepository"
          @remove="removeRepository" @changed="loadData" />
      </el-tab-pane>

      <el-tab-pane label="分支管理" name="branches">
        <ChangesPanel v-if="activeTab === 'branches'" mode="branches" :links="repoLinks" :repositories="repositories" @changed="loadReviewData" />
      </el-tab-pane>
      <el-tab-pane label="提交记录" name="commits">
        <div class="project-tab-toolbar history-toolbar">
          <div class="history-legend">
            <span>提交</span><span>合并</span>
          </div>
          <div class="actions">
            <el-select v-model="repoFilter" clearable filterable placeholder="全部仓库" style="width: 206px">
              <el-option v-for="r in repositories" :key="r.id" :value="r.id" :label="r.name" />
            </el-select>
            <el-button v-if="canAdmin" type="primary" @click="openCommitDialog">录入提交</el-button>
          </div>
        </div>
        <CommitHistoryTable :commits="visibleCommits" :repositories="repositories"
                            :can-review="!!repoLinks.length" @inspect="openDiff">
            <template #links="{ row }">
              <span v-if="isMergeOnly(row)" title="工作项可在对应的合并请求中追溯">—</span>
              <div v-else-if="row.links?.length" class="commit-links">
                <span v-for="link in row.links" :key="reviewKey(link)">
                  <router-link :to="workItemRoute(link)" :title="reviewStatusLabel(link.review_status)">
                    {{ typeLabel(link.object_type) }} #{{ link.object_id }}
                  </router-link>
                  <small v-if="waitingForRound(link)" title="工作项正在评审，本次提交可在下一轮提审">本轮未包含</small>
                </span>
              </div>
              <span v-else-if="!managedLink(row)">—</span>
              <el-button v-if="managedLink(row)" link type="primary" @click="linking = row">{{ row.links?.length ? '管理关联' : '关联工作项' }}</el-button>
            </template>
            <template #review="{ row }">
              <el-tag :type="reviewStatusType(row.review_status)" effect="light"
                      :title="isMergeOnly(row) ? '合并结果与来源变更一致，无需重复评审' : row.review_remark">
                {{ reviewStatusLabel(row.review_status) }}
              </el-tag>
            </template>
            <template #actions="{ row }">
              <el-button link type="primary" @click="openDiff(row)">查看 Diff</el-button>
              <el-button v-if="canSubmit(row)" link type="primary" @click="pickedCommitId = row.id">提交评审</el-button>
              <el-button v-else-if="reviewFor(row)" link type="primary" @click="openReviewDialog(reviewFor(row), row.id)">进入评审</el-button>
            </template>
        </CommitHistoryTable>
      </el-tab-pane>

      <el-tab-pane label="合并请求" name="pulls">
        <ChangesPanel v-if="activeTab === 'pulls'" mode="pulls" :links="repoLinks" :repositories="repositories" @changed="loadReviewData" />
      </el-tab-pane>
      <el-tab-pane label="代码评审" name="work-item-reviews">
        <el-table :data="workItemReviews" stripe empty-text="暂无待处理的代码评审" row-key="id">
          <el-table-column label="工作项" min-width="160">
            <template #default="{ row }">
              <router-link :to="workItemRoute(row)">{{ typeLabel(row.object_type) }} #{{ row.object_id }}</router-link>
            </template>
          </el-table-column>
          <el-table-column label="最新提交" min-width="240" show-overflow-tooltip>
            <template #default="{ row }">
              <template v-if="commitsById.has(row.latest_commit_id)">
                <code>{{ commitsById.get(row.latest_commit_id).short_sha }}</code>
                {{ commitsById.get(row.latest_commit_id).title }}
              </template>
              <span v-else>未关联提交</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="94" fixed="right">
            <template #default="{ row }"><el-button link type="primary" @click="openReviewDialog(row)">评审</el-button></template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

    </el-tabs>

    <el-dialog v-model="gitPlatformDialogVisible" :title="editingGitPlatformId ? '编辑 Git 平台' : '新增 Git 平台'" width="600px">
      <el-form label-position="top">
        <div class="form-grid">
          <el-form-item label="配置名称" required><el-input v-model="gitPlatformForm.name" maxlength="150" placeholder="例如：本地 Gitea" /></el-form-item>
          <el-form-item label="平台类型" required>
            <el-select v-model="gitPlatformForm.provider"><el-option v-for="item in gitPlatformOptions" :key="item.value" :label="item.label" :value="item.value" /></el-select>
          </el-form-item>
        </div>
        <el-form-item label="服务地址" required>
          <el-input v-model="gitPlatformForm.base_url" :placeholder="gitPlatformUrlPlaceholder(gitPlatformForm.provider)" />
        </el-form-item>
        <el-form-item label="访问令牌" required>
          <el-input v-model="gitPlatformForm.access_token" type="password" show-password :placeholder="editingGitPlatformId ? '留空则保留现有令牌' : '输入个人访问令牌'" autocomplete="new-password" />
        </el-form-item>
        <el-form-item label="启用"><el-switch v-model="gitPlatformForm.enabled" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="gitPlatformDialogVisible = false">取消</el-button><el-button type="primary" :loading="saving" @click="submitGitPlatform">保存</el-button></template>
    </el-dialog>

    <el-dialog v-model="commitDialogVisible" title="录入 Git 提交" width="min(760px, 94vw)">
      <el-form label-position="top">
        <div class="form-grid">
          <el-form-item label="仓库"><el-select v-model="commitForm.repository_id" clearable filterable><el-option v-for="repo in repositories" :key="repo.id" :label="repo.name" :value="repo.id" /></el-select></el-form-item>
          <el-form-item label="Commit SHA" required><el-input v-model="commitForm.commit_sha" /></el-form-item>
          <el-form-item label="分支"><el-input v-model="commitForm.branch_name" /></el-form-item>
          <el-form-item label="提交人"><el-input v-model="commitForm.author_name" /></el-form-item>
        </div>
        <el-form-item label="提交说明"><el-input v-model="commitForm.message" type="textarea" :rows="3" placeholder="例如：REQ-12 TASK-30 修复校验逻辑" /></el-form-item>
        <el-form-item label="Git Diff"><el-input v-model="commitForm.diff_text" type="textarea" :rows="8" placeholder="粘贴 git show 或 GitLab diff 内容" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="commitDialogVisible = false">取消</el-button><el-button type="primary" :loading="saving" @click="submitCommit">保存</el-button></template>
    </el-dialog>

    <CommitLinkDialog v-if="linking" :key="linking.id" :row="linking" :project-name="managedLink(linking)?.project_name"
                      :supports-link-options="supportsLinkOptions"
                      @close="linking = null" @changed="linking = null; loadReviewData()" />
    <ReviewCommitPicker v-if="pickedCommit && canSubmit(pickedCommit)" :key="pickedCommit.id"
                        :targets="readyLinks(pickedCommit, activeReviews)" :commits="repositoryCommits"
                        :initial-commit-id="pickedCommit.id" :saving="saving"
                        @close="pickedCommitId = null" @submit="submitReview" />
    <el-dialog v-model="diffDialogVisible" title="代码差异" width="min(920px, 94vw)" class="diff-dialog">
      <template v-if="selectedCommit">
        <div class="commit-summary">
          <strong :title="selectedCommit.commit_sha">{{ selectedCommit.short_sha || selectedCommit.commit_sha }}</strong>
          <span>{{ selectedCommit.merge_info?.title || selectedCommit.title || selectedCommit.message }}</span>
        </div>
        <div class="diff-history">
          <span v-if="selectedCommit.merge_info?.merged_by">合并人 {{ selectedCommit.merge_info.merged_by }}</span>
          <span>提交人 {{ selectedCommit.committer_name || selectedCommit.author_name || '—' }}</span>
          <span v-if="selectedCommit.committer_name && selectedCommit.author_name && selectedCommit.author_name !== selectedCommit.committer_name">
            作者 {{ selectedCommit.author_name }}
          </span>
          <span v-if="selectedCommit.merge_info">
            合并 #{{ selectedCommit.merge_info.number }} · {{ selectedCommit.merge_info.head_branch }} → {{ selectedCommit.merge_info.target_branch }}
          </span>
          <span v-else-if="selectedCommit.branch_name">分支 {{ selectedCommit.branch_name }}</span>
          <router-link :to="{ name: 'devops', query: { module: 'jenkins', tab: 'builds', commitId: selectedCommit.id } }">
            关联构建
          </router-link>
          <span v-if="selectedCommit.parent_shas?.length">父提交
            <code v-for="sha in selectedCommit.parent_shas" :key="sha" :title="sha">{{ sha.slice(0, 8) }}</code>
          </span>
        </div>
      </template>
      <CommitDiffViewer :diff-text="selectedCommit?.diff_text" :diff-json="selectedCommit?.diff_json" />
      <template #footer>
        <el-button v-if="selectedCommit?.project_id" :loading="saving" @click="reloadDiff">重新获取 Diff</el-button>
        <el-button @click="diffDialogVisible = false">关闭</el-button>
      </template>
    </el-dialog>
    <WorkItemReviewDialog
      v-if="selectedWorkItemReview"
      v-model:visible="workItemReviewDialogVisible"
      :object-type="selectedWorkItemReview.object_type"
      :object-id="selectedWorkItemReview.object_id"
      :initial-commit-id="selectedWorkItemReview.initialCommitId"
      @decided="loadReviewData"
      @stale="loadReviewData"
    />

    <el-dialog v-model="repositoryDialogVisible" :title="editingRepositoryId ? '编辑仓库' : '新增仓库'" width="560px">
      <el-form label-position="top">
        <el-form-item label="仓库名称" required><el-input v-model="repositoryForm.name" /></el-form-item>
        <el-form-item label="仓库地址"><el-input v-model="repositoryForm.repository_url" /></el-form-item>
        <div class="form-grid">
          <el-form-item label="Git 平台">
            <el-select v-model="repositoryForm.provider">
              <el-option v-for="item in gitPlatformOptions" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </el-form-item>
          <el-form-item label="远端仓库 ID"><el-input v-model.trim="repositoryForm.external_project_id" placeholder="接收推送时必填" /></el-form-item>
          <el-form-item label="默认分支"><el-input v-model="repositoryForm.default_branch" /></el-form-item>
        </div>
      </el-form>
      <template #footer><el-button @click="repositoryDialogVisible = false">取消</el-button><el-button type="primary" :loading="saving" @click="submitRepository">保存</el-button></template>
    </el-dialog>

  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Connection, Delete, Edit } from '@element-plus/icons-vue'

import RepositoryAccess from './RepositoryAccess.vue'
import ChangesPanel from './ChangesPanel.vue'
import CommitHistoryTable from './CommitHistoryTable.vue'
import CommitDiffViewer from '../CommitDiffViewer.vue'
import WorkItemReviewDialog from '../WorkItemReviewDialog.vue'
import CommitLinkDialog from './CommitLinkDialog.vue'
import ReviewCommitPicker from './ReviewCommitPicker.vue'
import { activeReviewKeys, isMergeOnly, readyLinks, reviewKey } from './reviewSubmission'
import { showActionError } from '../../utils/actionFeedback'
import { typeLabel } from '../../utils/workbenchViewModel'
import {
  devopsCapabilities, repositoryLinks, submitWorkItemReview, fetchCommitDiff,
  createDevopsRepository,
  createGitPlatform,
  deleteDevopsRepository,
  deleteGitPlatform,
  fetchWorkItemReviews,
  fetchGitPlatforms,
  fetchDevopsCommit,
  fetchDevopsCommits,
  fetchDevopsRepositories,
  ingestDevopsCommit,
  testGitPlatformConnection,
  updateGitPlatform,
  updateDevopsRepository,
} from '../../api/devops'

const props = defineProps({ tab: { type: String, required: true } })
const emit = defineEmits(['navigate'])
const route = useRoute()
const activeTab = computed({ get: () => props.tab, set: (value) => emit('navigate', value) })
const gitPlatforms = ref([])
const repositories = ref([])
const commits = ref([])
const repoLinks = ref([])
const canAdmin = ref(false)
const supportsLinkOptions = ref(false)
const linking = ref(null)
const managedLink = row => !isMergeOnly(row) &&
  repoLinks.value.find(l => l.repository_id === row.repository_id && l.enabled && l.can_manage)
const repoFilter = ref(Number(route.query.repositoryId) || undefined)
const visibleCommits = computed(() => commits.value.filter(c => !repoFilter.value || c.repository_id === repoFilter.value))
const commitsById = computed(() => new Map(commits.value.map((commit) => [commit.id, commit])))
const workItemReviews = ref([])
const activeReviews = computed(() => activeReviewKeys(commits.value, workItemReviews.value))
const reviewByItem = computed(() => new Map(workItemReviews.value.map(review => [reviewKey(review), review])))
const pickedCommitId = ref(null)
const pickedCommit = computed(() => commitsById.value.get(pickedCommitId.value))
const repositoryCommits = computed(() => commits.value.filter(row => row.repository_id === pickedCommit.value?.repository_id))
function canSubmit(row) {
  return row.project_id && readyLinks(row, activeReviews.value).length &&
    repoLinks.value.some(link => link.enabled && link.repository_id === row.repository_id)
}
function waitingForRound(link) {
  return ['unsubmitted', 'rejected'].includes(link.review_status) && activeReviews.value.has(reviewKey(link))
}
function reviewFor(row) {
  if (isMergeOnly(row)) return null
  const pending = row.links?.filter(link => link.review_status === 'pending' && reviewByItem.value.has(reviewKey(link)))
  return pending?.length === 1 ? reviewByItem.value.get(reviewKey(pending[0])) : null
}
async function submitReview(target, ids) {
  if (saving.value || !ids.length) return
  saving.value = true
  try {
    await submitWorkItemReview(target.object_type, target.object_id, ids)
    pickedCommitId.value = null
    ElMessage.success('已提交工作项评审')
    await loadReviewData()
  } catch (error) {
    if (error.response?.status === 409) {
      pickedCommitId.value = null
      await loadReviewData()
    }
    showActionError(error, '提交评审失败')
  }
  finally { saving.value = false }
}
async function reloadDiff() {
  saving.value = true
  try {
    const current = selectedCommit.value
    await fetchCommitDiff(current.id)
    await openDiff(current)
  } catch (error) { showActionError(error, '获取代码差异失败') }
  finally { saving.value = false }
}
const selectedCommit = ref(null)
const saving = ref(false)
const commitDialogVisible = ref(false)
const diffDialogVisible = ref(false)
const repositoryDialogVisible = ref(false)
const gitPlatformDialogVisible = ref(false)
const editingRepositoryId = ref(null)
const editingGitPlatformId = ref(null)
const testingGitPlatformId = ref(null)
const selectedWorkItemReview = ref(null)
const workItemReviewDialogVisible = ref(false)

const gitPlatformOptions = [
  { label: 'Gitea', value: 'gitea' },
  { label: 'GitLab', value: 'gitlab' },
  { label: 'GitHub', value: 'github' }
]
const gitPlatformForm = reactive({ name: '', provider: 'gitea', base_url: '', access_token: '', enabled: true })
const commitForm = reactive({ repository_id: null, commit_sha: '', branch_name: '', author_name: '', message: '', diff_text: '' })
const repositoryForm = reactive({ provider: 'gitlab', name: '', repository_url: '', external_project_id: '', default_branch: '', enabled: 1 })

function workItemRoute(item) {
  return { name: `${item.object_type}-detail`, params: { id: item.object_id } }
}
function reviewStatusLabel(value) {
  return {
    pending: '待评审', approved: '已通过', rejected: '已驳回',
    unsubmitted: '未提审', unlinked: '未关联', reviewed: '历史已评审', not_required: '无需评审'
  }[value] || value || '-'
}
function reviewStatusType(value) {
  return { pending: 'warning', approved: 'success', rejected: 'danger' }[value] || 'info'
}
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
function openCommitDialog() {
  Object.assign(commitForm, { repository_id: null, commit_sha: '', branch_name: '', author_name: '', message: '', diff_text: '' })
  commitDialogVisible.value = true
}

function openRepositoryDialog() {
  editingRepositoryId.value = null
  Object.assign(repositoryForm, { provider: 'gitlab', name: '', repository_url: '', external_project_id: '', default_branch: '', enabled: 1 })
  repositoryDialogVisible.value = true
}

function editRepository(row) {
  editingRepositoryId.value = row.id
  Object.assign(repositoryForm, row)
  repositoryDialogVisible.value = true
}

async function submitCommit() {
  if (!commitForm.commit_sha.trim()) return ElMessage.warning('请填写 Commit SHA')
  saving.value = true
  try {
    const repository = repositories.value.find((item) => item.id === commitForm.repository_id)
    await ingestDevopsCommit({ ...commitForm, provider: repository?.provider || 'gitlab', repository_id: repository?.id || null })
    commitDialogVisible.value = false
    await loadData()
  } catch (error) {
    showActionError(error, '录入提交失败')
  } finally {
    saving.value = false
  }
}

async function submitRepository() {
  if (!repositoryForm.name.trim()) return ElMessage.warning('请填写仓库名称')
  saving.value = true
  try {
    const payload = { ...repositoryForm }
    if (editingRepositoryId.value) await updateDevopsRepository(editingRepositoryId.value, payload)
    else await createDevopsRepository(payload)
    repositoryDialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
}

async function removeRepository(row) {
  await ElMessageBox.confirm(`确认删除仓库「${row.name}」？`, '提示', { type: 'warning' })
  await deleteDevopsRepository(row.id)
  await loadData()
}

async function openDiff(row) {
  const { data } = await fetchDevopsCommit(row.id)
  selectedCommit.value = data
  diffDialogVisible.value = true
}

function openReviewDialog(row, initialCommitId) {
  selectedWorkItemReview.value = { ...row, initialCommitId }
  workItemReviewDialogVisible.value = true
}

let reviewRequest = 0
async function loadReviewData() {
  const request = ++reviewRequest
  try {
    const [commitRes, reviewRes] = await Promise.all([fetchDevopsCommits(), fetchWorkItemReviews()])
    if (request !== reviewRequest) return
    commits.value = commitRes.data
    workItemReviews.value = reviewRes.data
    if (!pickedCommit.value || !canSubmit(pickedCommit.value)) pickedCommitId.value = null
  } catch (error) {
    if (request === reviewRequest) showActionError(error, '加载提交记录及代码评审失败')
  }
}

function refreshVisibleReviews() {
  if (document.visibilityState === 'visible' && ['commits', 'work-item-reviews'].includes(activeTab.value)) {
    loadReviewData()
  }
}

async function loadData() {
  const [platformRes, repoRes, links, capabilities] = await Promise.all([
    fetchGitPlatforms(),
    fetchDevopsRepositories(), repositoryLinks(), devopsCapabilities(),
    loadReviewData()
  ])
  repoLinks.value = links.data
  canAdmin.value = capabilities.data.can_admin
  supportsLinkOptions.value = !!capabilities.data.commit_link_options
  gitPlatforms.value = platformRes.data
  repositories.value = repoRes.data
}

onMounted(async () => {
  document.addEventListener('visibilitychange', refreshVisibleReviews)
  await loadData()
  const commit = commitsById.value.get(Number(route.query.commitId))
  if (commit) await openDiff(commit)
})

onUnmounted(() => {
  document.removeEventListener('visibilitychange', refreshVisibleReviews)
  reviewRequest++
})
</script>

<style scoped>
.git-workspace { min-width: 0; }
.commit-summary { overflow-wrap: anywhere; }
.diff-history { display: flex; flex-wrap: wrap; gap: 4px 20px; margin-bottom: 14px; color: #526781; font-size: 13px; overflow-wrap: anywhere; }
.diff-history code { margin-left: 6px; }
.actions { display: flex; align-items: center; gap: 10px; }
.commit-links small { margin-left: 4px; color: var(--el-text-color-secondary); }
.devops-tab-hint { color: var(--el-text-color-secondary); font-size: 13px; }
.history-toolbar, .history-legend, .history-legend span {
  display: flex;
  align-items: center;
}
.history-legend { color: var(--el-text-color-secondary); font-size: 12px; gap: 15px; }
.history-legend span { gap: 6px; }
.history-legend span::before { content: ''; width: 8px; height: 8px; border-radius: 50%; background: #1769d2; }
.history-legend span + span::before { background: white; border: 2px solid #1769d2; }
.commit-links { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 10px; }
@media (max-width: 1080px) { .history-selector .devops-tab-hint { display: none; } }
@media (max-width: 800px) { .history-legend { display: none; } }
.devops-tabs a {
  color: var(--el-color-primary);
  text-decoration: none;
}
.devops-tabs a:hover {
  text-decoration: underline;
}
</style>
