<template>
  <section class="work-item-detail-page">
    <div class="detail-titlebar">
      <el-button @click="goBackToProjectTasks">返回</el-button>
      <el-tag effect="plain">#{{ task.id }}</el-tag>
      <h1>{{ task.title || '任务详情' }}</h1>
      <router-link v-if="task.project_id" class="detail-link" :to="`/projects/${task.project_id}`">进入项目</router-link>
      <WatchToggleButton v-if="task.id" object-type="task" :object-id="taskId" />
      <el-button v-if="!editing && canCreateChildTask" type="primary" :icon="CirclePlus" @click="openChildTaskDialog">新增子任务</el-button>
      <template v-if="!editing">
        <WorkflowActionButtons
          v-if="task.id"
          object-type="task"
          :object-id="taskId"
          mode="detail"
          :users="users"
          @command="handleWorkflowCommand"
          @executed="loadData"
        />
        <el-popconfirm v-if="canDeleteTask" title="确认删除该任务？" @confirm="removeTask">
          <template #reference><el-button link type="danger">删除</el-button></template>
        </el-popconfirm>
      </template>
      <template v-else>
        <el-button @click="cancelEdit">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveTask">保存</el-button>
      </template>
    </div>

    <el-card v-loading="loading" shadow="never" class="detail-panel">
      <el-form v-if="editing" label-position="top">
        <el-form-item label="任务标题" required><el-input v-model="taskForm.title" /></el-form-item>
        <div class="form-grid">
          <el-form-item label="关联需求"><el-select v-model="taskForm.requirement_id" clearable filterable @change="onRequirementChange"><el-option v-for="requirement in requirements" :key="requirement.id" :label="requirement.title" :value="requirement.id" /></el-select></el-form-item>
          <el-form-item label="任务分支"><el-select v-model="taskForm.task_type" :disabled="Boolean(taskForm.requirement_id)"><el-option v-for="option in TASK_BRANCH_OPTIONS" :key="option.value" :label="option.label" :value="option.value" /></el-select></el-form-item>
          <el-form-item label="优先级"><el-select v-model="taskForm.priority"><el-option label="高" value="high" /><el-option label="中" value="medium" /><el-option label="低" value="low" /></el-select></el-form-item>
          <el-form-item label="截止日期"><el-date-picker v-model="taskForm.due_date" value-format="YYYY-MM-DD" type="date" /></el-form-item>
        </div>
        <el-form-item label="描述"><el-input v-model="taskForm.description" type="textarea" :rows="4" /></el-form-item>
      </el-form>

      <template v-else>
      <el-descriptions :column="3" border>
        <el-descriptions-item label="所属项目">{{ labelById(projects, task.project_id) }}</el-descriptions-item>
        <el-descriptions-item label="关联需求">
          <router-link v-if="task.requirement_id" class="table-link" :to="`/requirements/${task.requirement_id}`">{{ labelById(requirements, task.requirement_id, 'title') }}</router-link>
          <span v-else>-</span>
        </el-descriptions-item>
        <el-descriptions-item label="父任务">
          <router-link v-if="task.parent_task" class="table-link" :to="`/tasks/${task.parent_task.id}`">
            #{{ task.parent_task.id }} {{ task.parent_task.title }}
          </router-link>
          <span v-else>-</span>
        </el-descriptions-item>
        <el-descriptions-item label="任务来源">
          <template v-if="task.source_relations?.length">
            <router-link
              v-for="source in task.source_relations"
              :key="`${source.source_type}:${source.source_id}`"
              class="table-link task-source-link"
              :to="sourceRoute(source)"
            >{{ sourceLabel(source) }}</router-link>
          </template>
          <span v-else>-</span>
        </el-descriptions-item>
        <el-descriptions-item label="负责人">{{ userLabel(users, task.owner_id) }}</el-descriptions-item>
        <el-descriptions-item label="任务分支">{{ taskBranchLabel(task.task_type) }}</el-descriptions-item>
        <el-descriptions-item label="优先级">{{ priorityLabel(task.priority) }}</el-descriptions-item>
        <el-descriptions-item label="状态">{{ workItemStateName(task.status_name) }}</el-descriptions-item>
        <el-descriptions-item label="截止日期">{{ task.due_date || '-' }}</el-descriptions-item>
      </el-descriptions>

      <div class="detail-sections">
        <section class="detail-section">
          <h2>任务描述</h2>
          <div class="rich-text">{{ task.description || '-' }}</div>
        </section>
        <section class="detail-section task-child-section">
          <div class="task-child-heading">
            <div>
              <h2>子任务</h2>
              <span class="task-child-summary">共 {{ childTaskTotal }} 项</span>
            </div>
            <el-button v-if="canCreateChildTask" type="primary" plain :icon="CirclePlus" @click="openChildTaskDialog">新增子任务</el-button>
          </div>
          <el-table v-if="childTasks.length" v-loading="childTasksLoading" :data="childTasks" size="small" class="task-child-table">
            <el-table-column label="任务" min-width="240" show-overflow-tooltip>
              <template #default="{ row }"><router-link class="table-link" :to="`/tasks/${row.id}`">{{ row.title }}</router-link></template>
            </el-table-column>
            <el-table-column label="当前处理人" width="150"><template #default="{ row }">{{ userLabel(users, row.owner_id) }}</template></el-table-column>
            <el-table-column label="状态" width="120"><template #default="{ row }">{{ workItemStateName(row.status_name) }}</template></el-table-column>
            <el-table-column label="迭代" width="180"><template #default="{ row }">{{ iterationLabel(row.iteration_id) }}</template></el-table-column>
          </el-table>
          <el-empty v-else-if="!childTasksLoading" description="暂无子任务" :image-size="56" />
          <div v-if="childTaskTotal > childTaskPageSize" class="task-child-pagination">
            <el-pagination v-model:current-page="childTaskPage" :page-size="childTaskPageSize" :total="childTaskTotal" layout="total, prev, pager, next" />
          </div>
        </section>
      </div>
      </template>
    </el-card>

    <el-dialog v-model="childTaskDialogVisible" title="新增子任务" width="620px" destroy-on-close>
      <el-form label-position="top">
        <el-form-item label="任务标题" required><el-input v-model="childTaskForm.title" /></el-form-item>
        <div class="form-grid child-scope-grid">
          <el-form-item label="所属项目"><el-input :model-value="labelById(projects, task.project_id)" readonly /></el-form-item>
          <el-form-item label="关联需求"><el-input :model-value="task.requirement_id ? labelById(requirements, task.requirement_id, 'title') : '未关联需求'" readonly /></el-form-item>
          <el-form-item label="所属迭代"><el-input :model-value="iterationLabel(task.iteration_id)" readonly /></el-form-item>
          <el-form-item label="任务分支"><el-select v-model="childTaskForm.task_type" :disabled="Boolean(task.requirement_id)"><el-option v-for="option in TASK_BRANCH_OPTIONS" :key="option.value" :label="option.label" :value="option.value" /></el-select></el-form-item>
          <el-form-item label="当前处理人"><el-select v-model="childTaskForm.owner_id" clearable filterable><el-option v-for="user in users" :key="user.id" :label="user.full_name" :value="user.id" /></el-select></el-form-item>
          <el-form-item label="优先级"><el-select v-model="childTaskForm.priority"><el-option label="高" value="high" /><el-option label="中" value="medium" /><el-option label="低" value="low" /></el-select></el-form-item>
          <el-form-item label="截止日期"><el-date-picker v-model="childTaskForm.due_date" value-format="YYYY-MM-DD" type="date" /></el-form-item>
        </div>
        <el-form-item label="描述"><el-input v-model="childTaskForm.description" type="textarea" :rows="3" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="childTaskDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingChildTask" @click="submitChildTask">保存</el-button>
      </template>
    </el-dialog>

    <WorkItemCommentPanel
      v-if="task.id"
      object-type="task"
      :object-id="taskId"
      :users="users"
    />

    <CommitRecordsPanel object-type="task" :object-id="taskId" />

    <el-card id="history" shadow="never" class="detail-panel">
      <template #header>历史记录</template>
      <div class="project-history">
        <el-empty v-if="!taskHistory.length" description="暂无历史记录" />
        <div v-else class="project-history-list">
          <div v-for="(item, index) in taskHistory" :key="item.key" class="project-history-entry">
            <div class="project-history-line">
              <span class="project-history-index">{{ index + 1 }}</span>
              <span>{{ formatDateTime(item.time) }}，由 {{ item.actor }} {{ item.actionName }}。</span>
              <button
                v-if="item.type === 'audit'"
                class="project-history-toggle"
                type="button"
                @click="toggleHistory(item.key)"
              >
                {{ expandedHistory[item.key] ? '-' : '+' }}
              </button>
            </div>
            <div v-if="item.type === 'audit' && expandedHistory[item.key]" class="project-history-detail">
              <p v-for="change in item.changes" :key="change.field">
                <template v-if="item.isCreation"><strong>{{ taskFieldLabel(change.field) }}</strong>：{{ displayHistoryValue(change.field, change.newValue) }}</template>
                <template v-else>修改了 <strong>{{ taskFieldLabel(change.field) }}</strong>，旧值为 "{{ displayHistoryValue(change.field, change.oldValue) }}"，新值为 "{{ displayHistoryValue(change.field, change.newValue) }}"。</template>
              </p>
            </div>
            <div v-if="item.type === 'status'" class="project-history-detail">
              <div class="status-history-meta">
                {{ item.fromName }} → {{ item.toName }}
                <template v-if="item.reason"> · 原因：{{ item.reason }}</template>
              </div>
              <p v-if="item.remark">{{ item.remark }}</p>
              <div v-if="item.ownerChange">处理人变更：{{ item.ownerChange }}</div>
            </div>
          </div>
        </div>
      </div>
    </el-card>
  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { CirclePlus } from '@element-plus/icons-vue'

import { fetchProjectMembers, fetchProjects } from '../api/projects'
import { fetchIterations } from '../api/iterations'
import { fetchRequirements } from '../api/requirements'
import { createTask, deleteTask, fetchTask, fetchTaskAuditLogs, fetchTaskChildren, fetchTaskStatusOperations, updateTask } from '../api/tasks'
import { fetchUsers } from '../api/users'
import CommitRecordsPanel from '../components/CommitRecordsPanel.vue'
import WatchToggleButton from '../components/WatchToggleButton.vue'
import WorkItemCommentPanel from '../components/WorkItemCommentPanel.vue'
import WorkflowActionButtons from '../components/WorkflowActionButtons.vue'
import { useHistoryAnchor } from '../utils/useHistoryAnchor'
import { labelById, priorityLabel, userLabel } from '../utils/referenceLabels'
import { formatAuditValue } from '../utils/auditHistoryLabels'
import { workItemHistory, workItemStateName } from '../utils/workItemHistory'
import { deriveTaskBranch, TASK_BRANCH_OPTIONS, taskBranchLabel } from '../utils/taskBranchRules'
import { canCreateWorkItem, canDeleteWorkItem, currentUserFromStorage } from '../utils/permissions'
import { showActionError } from '../utils/actionFeedback'

const route = useRoute()
const router = useRouter()
const taskId = computed(() => Number(route.params.id))
const loading = ref(false)
const { scrollToHistory } = useHistoryAnchor(route, loading)
const saving = ref(false)
const editing = ref(false)
const task = ref({})
const projects = ref([])
const requirements = ref([])
const iterations = ref([])
const users = ref([])
const projectMembers = ref([])
const statusOperations = ref([])
const auditLogs = ref([])
const expandedHistory = reactive({})
const taskForm = reactive({ requirement_id: null, title: '', task_type: 'standalone_operation', priority: 'medium', owner_id: null, due_date: null, description: '' })
const childTasks = ref([])
const childTasksLoading = ref(false)
const childTaskTotal = ref(0)
const childTaskPage = ref(1)
const childTaskPageSize = 10
const childTaskDialogVisible = ref(false)
const savingChildTask = ref(false)
const childTaskForm = reactive({ title: '', task_type: 'standalone_operation', priority: 'medium', owner_id: null, due_date: null, description: '' })
const currentUser = computed(() => currentUserFromStorage(users.value))
const taskProject = computed(() => projects.value.find((item) => item.id === task.value.project_id) || null)
const canDeleteTask = computed(() => (
  Boolean(task.value.id)
  && taskProject.value?.state_category !== 'terminal'
  && canDeleteWorkItem(taskProject.value, currentUser.value, projectMembers.value)
))
const canCreateChildTask = computed(() => (
  Boolean(task.value.id)
  && task.value.state_category !== 'terminal'
  && canCreateWorkItem(taskProject.value, currentUser.value, projectMembers.value)
))
const taskHistory = computed(() => workItemHistory('task', statusOperations.value, auditLogs.value, users.value))

function optionLabel(options, value) { return options.find((option) => option.value === value)?.label || value || '-' }
function iterationLabel(iterationId) { return iterations.value.find((item) => item.id === iterationId)?.name || (iterationId ? `迭代 #${iterationId}` : '未关联迭代') }
function toggleHistory(key) { expandedHistory[key] = !expandedHistory[key] }
function formatDateTime(value) { return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '-' }
function displayHistoryValue(field, value) {
  if (field === 'status' || field === 'status_name') return workItemStateName(value)
  if (field === 'task_type') return taskBranchLabel(value)
  if (field === 'priority') return priorityLabel(value)
  if (['inherited_owner_id', 'final_owner_id', 'creator_id'].includes(field)) return userLabel(users.value, value)
  return formatAuditValue(field, value, {
    users: users.value,
    projects: projects.value,
    iterations: iterations.value,
    requirements: requirements.value
  })
}
function taskFieldLabel(field) {
  return optionLabel([
    { label: '所属项目', value: 'project_id' },
    { label: '来源项目', value: 'source_project_id' },
    { label: '关联需求', value: 'requirement_id' },
    { label: '任务标题', value: 'title' },
    { label: '迭代', value: 'iteration_id' },
    { label: '任务类型', value: 'task_type' },
    { label: '创建人', value: 'creator_id' },
    { label: '原负责人', value: 'inherited_owner_id' },
    { label: '最终负责人', value: 'final_owner_id' },
    { label: '是否改派', value: 'owner_overridden' },
    { label: '改派原因', value: 'override_reason' },
    { label: '状态', value: 'status_name' },
    { label: '优先级', value: 'priority' },
    { label: '负责人', value: 'owner_id' },
    { label: '截止日期', value: 'due_date' },
    { label: '状态', value: 'status' },
    { label: '描述', value: 'description' }
  ], field)
}

function goBackToProjectTasks() {
  if (route.query.from === 'dashboard') {
    router.push({ name: 'dashboard', query: { ...route.query } })
    return
  }
  if (route.query.from === 'iteration' && route.query.iterationId) {
    router.push({ name: 'iteration-detail', params: { id: route.query.iterationId }, query: { tab: route.query.tab || 'tasks' } })
    return
  }
  if (route.query.from === 'project' && task.value.project_id) {
    router.push({ name: 'project-detail', params: { id: task.value.project_id }, query: { ...route.query, tab: 'tasks' } })
    return
  }
  if (task.value.project_id) {
    router.push({ name: 'project-detail', params: { id: task.value.project_id }, query: { tab: 'tasks' } })
  } else {
    router.push({ name: 'tasks' })
  }
}

function fillTaskForm() {
  Object.assign(taskForm, {
    requirement_id: task.value.requirement_id || null,
    title: task.value.title || '',
    task_type: deriveTaskBranch({ requirementId: task.value.requirement_id, currentType: task.value.task_type }),
    priority: task.value.priority || 'medium',
    owner_id: task.value.owner_id || null,
    due_date: task.value.due_date || null,
    description: task.value.description || ''
  })
}

function resetChildTaskForm() {
  Object.assign(childTaskForm, {
    title: '',
    task_type: deriveTaskBranch({ requirementId: task.value.requirement_id, currentType: task.value.task_type }),
    priority: 'medium',
    owner_id: null,
    due_date: null,
    description: ''
  })
}

function openChildTaskDialog() {
  resetChildTaskForm()
  childTaskDialogVisible.value = true
}

function sourceRoute(source) {
  const prefixes = {
    requirement: '/requirements',
    bug: '/bugs',
    test_case: '/test-cases'
  }
  const prefix = prefixes[source.source_type]
  return prefix ? `${prefix}/${source.source_id}` : '/tests'
}

function sourceLabel(source) {
  const labels = { requirement: '需求', bug: 'Bug', test_case: '测试用例', test_run: '测试单' }
  return `${labels[source.source_type] || source.source_type} #${source.source_id}`
}

function onRequirementChange(requirementId) {
  taskForm.task_type = deriveTaskBranch({ requirementId, currentType: requirementId ? null : taskForm.task_type })
}

function startEdit() {
  fillTaskForm()
  editing.value = true
}

function handleWorkflowCommand({ commandType }) {
  if (commandType === 'edit') startEdit()
  if (commandType === 'view_history') void scrollToHistory()
}

function cancelEdit() {
  editing.value = false
  fillTaskForm()
}

async function saveTask() {
  if (!taskForm.title.trim()) return ElMessage.warning('请填写任务标题')
  saving.value = true
  try {
    await updateTask(taskId.value, {
      ...taskForm,
      project_id: task.value.project_id,
      requirement_id: taskForm.requirement_id || null,
      task_type: deriveTaskBranch({ requirementId: taskForm.requirement_id, currentType: taskForm.task_type }),
      owner_id: taskForm.owner_id || null
    })
    editing.value = false
    await loadData()
    ElMessage.success('任务已保存')
  } finally {
    saving.value = false
  }
}

async function removeTask() {
  try {
    await deleteTask(taskId.value)
    ElMessage.success('任务已删除')
    goBackToProjectTasks()
  } catch (error) {
    showActionError(error, '任务删除失败')
  }
}

async function submitChildTask() {
  if (!childTaskForm.title.trim()) return ElMessage.warning('请填写任务标题')
  savingChildTask.value = true
  try {
    await createTask({
      project_id: task.value.project_id,
      requirement_id: task.value.requirement_id || null,
      iteration_id: task.value.iteration_id || null,
      parent_task_id: task.value.id,
      title: childTaskForm.title.trim(),
      task_type: deriveTaskBranch({ requirementId: task.value.requirement_id, currentType: childTaskForm.task_type }),
      priority: childTaskForm.priority,
      owner_id: childTaskForm.owner_id || null,
      due_date: childTaskForm.due_date || null,
      description: childTaskForm.description || null
    })
    childTaskDialogVisible.value = false
    childTaskPage.value = 1
    await loadData()
    ElMessage.success('子任务已创建')
  } catch (error) {
    showActionError(error, '子任务创建失败')
  } finally {
    savingChildTask.value = false
  }
}

async function loadTaskChildren() {
  if (!task.value.id || taskId.value !== task.value.id || route.name !== 'task-detail') return
  childTasksLoading.value = true
  try {
    const { data } = await fetchTaskChildren(taskId.value, { page: childTaskPage.value, page_size: childTaskPageSize })
    childTasks.value = data.items || []
    childTaskTotal.value = data.total || 0
  } catch {
    childTasks.value = []
    childTaskTotal.value = 0
  } finally {
    childTasksLoading.value = false
  }
}

async function loadData() {
  loading.value = true
  try {
    const [taskRes, projectRes, requirementRes, iterationRes, userRes, operationRes, auditRes] = await Promise.all([
      fetchTask(taskId.value),
      fetchProjects(),
      fetchRequirements(),
      fetchIterations(),
      fetchUsers(),
      fetchTaskStatusOperations(taskId.value),
      fetchTaskAuditLogs(taskId.value)
    ])
    task.value = taskRes.data
    fillTaskForm()
    projects.value = projectRes.data
    requirements.value = requirementRes.data
    iterations.value = iterationRes.data
    users.value = userRes.data
    statusOperations.value = operationRes.data
    auditLogs.value = auditRes.data
    if (task.value.project_id) {
      const { data } = await fetchProjectMembers(task.value.project_id)
      projectMembers.value = data || []
    }
    await loadTaskChildren()
  } catch {
    ElMessage.error('任务详情加载失败')
  } finally {
    loading.value = false
  }
}

watch(childTaskPage, loadTaskChildren)
onMounted(loadData)
</script>

<style scoped>
.task-child-section {
  border-top: 1px solid var(--el-border-color-lighter);
  margin-top: 24px;
  padding-top: 20px;
}

.task-child-heading {
  align-items: center;
  display: flex;
  justify-content: space-between;
  margin-bottom: 12px;
}

.task-child-heading h2 { margin: 0; }

.task-child-summary {
  color: var(--el-text-color-secondary);
  display: inline-block;
  font-size: 13px;
  margin-top: 4px;
}

.task-child-table { width: 100%; }

.task-child-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.child-scope-grid :deep(.el-input__wrapper) { background: var(--el-fill-color-light); }

@media (max-width: 720px) {
  .task-child-heading { align-items: flex-start; gap: 12px; }
  .task-child-heading .el-button { flex: 0 0 auto; }
}
</style>
