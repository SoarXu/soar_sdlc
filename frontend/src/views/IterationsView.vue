<template>
  <section>
    <div class="page-head">
      <div>
        <h1>迭代</h1>
        <p>维护迭代计划、周期、负责人和目标，关联项目和负责人以名称选择。</p>
      </div>
      <el-button type="primary" @click="openCreate">新增迭代</el-button>
    </div>

    <el-card shadow="never">
      <div class="list-filter-bar">
        <el-select v-model="iterationFilters.projectId" clearable filterable placeholder="项目">
          <el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" />
        </el-select>
        <el-select v-model="iterationFilters.status" clearable filterable placeholder="状态">
          <el-option v-for="status in iterationStatusOptions" :key="status" :label="status" :value="status" />
        </el-select>
        <el-tooltip content="重置筛选"><el-button :icon="RefreshLeft" circle @click="resetIterationFilters" /></el-tooltip>
      </div>
      <el-table v-loading="loading" :data="pagedIterations" stripe>
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column label="迭代名称" min-width="180">
          <template #default="{ row }"><router-link class="table-link" :to="`/iterations/${row.id}`">{{ row.name }}</router-link></template>
        </el-table-column>
        <el-table-column label="项目" min-width="240"><template #default="{ row }">{{ (row.project_ids || []).map(id => labelById(projects, id)).join('、') }}</template></el-table-column>
        <el-table-column label="负责人" width="150"><template #default="{ row }">{{ userLabel(users, row.owner_id) }}</template></el-table-column>
        <el-table-column prop="start_date" label="开始日期" width="130" />
        <el-table-column prop="end_date" label="结束日期" width="130" />
        <el-table-column prop="actual_start_date" label="实际开始" width="130" />
        <el-table-column prop="actual_end_date" label="实际结束" width="130" />
        <el-table-column label="状态" width="120">
          <template #default="{ row }"><ProjectStatusTag :item="row" /></template>
        </el-table-column>
        <el-table-column label="操作" width="210" fixed="right">
          <template #default="{ row }">
            <WorkflowActionButtons object-type="iteration" :object-id="row.id" mode="list" :transitions="workflowTransitions[row.id] || []" :auto-load="false" :users="users" @executed="loadData" />
            <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-popconfirm title="确认删除该迭代？" @confirm="removeIteration(row.id)">
              <template #reference><el-button link type="danger">删除</el-button></template>
            </el-popconfirm>
          </template>
        </el-table-column>
      </el-table>
      <div class="table-pagination">
        <el-pagination
          v-model:current-page="iterationPage"
          v-model:page-size="iterationPageSize"
          :page-sizes="iterationPageSizes"
          :total="iterationTotal"
          layout="total, sizes, prev, pager, next, jumper"
        />
      </div>
    </el-card>

    <el-dialog v-model="dialogVisible" :title="editingId ? '编辑迭代' : '新增迭代'" width="560px">
      <el-form label-position="top">
        <el-form-item label="迭代名称" required><el-input v-model="form.name" /></el-form-item>
        <div class="form-grid">
          <el-form-item label="项目" required>
            <el-select v-model="form.project_ids" multiple filterable placeholder="请选择项目">
              <el-option v-for="project in projectOptions" :key="project.id" :label="project.label" :value="project.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="负责人">
            <el-select v-model="form.owner_id" clearable filterable placeholder="请选择负责人">
              <el-option v-for="user in users" :key="user.id" :label="user.full_name" :value="user.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="开始日期"><el-date-picker v-model="form.start_date" value-format="YYYY-MM-DD" type="date" /></el-form-item>
          <el-form-item label="结束日期"><el-date-picker v-model="form.end_date" value-format="YYYY-MM-DD" type="date" /></el-form-item>
        </div>
        <el-form-item label="目标"><el-input v-model="form.goal" type="textarea" :rows="3" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submitIteration">保存</el-button>
      </template>
    </el-dialog>

  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { RefreshLeft } from '@element-plus/icons-vue'
import { createIteration, deleteIteration, fetchIterations, updateIteration } from '../api/iterations'
import { fetchProjects } from '../api/projects'
import { fetchUsers } from '../api/users'
import { fetchWorkflowTransitionsBatch } from '../api/workflowRuntime'
import WorkflowActionButtons from '../components/WorkflowActionButtons.vue'
import ProjectStatusTag from '../components/ProjectStatusTag.vue'
import { labelById, userLabel } from '../utils/referenceLabels'
import { usePagination } from '../utils/usePagination'

const loading = ref(false)
const saving = ref(false)
const dialogVisible = ref(false)
const editingId = ref(null)
const iterations = ref([])
const projects = ref([])
const users = ref([])
const workflowTransitions = ref({})
const iterationFilters = reactive({ projectId: null, status: '' })
const filteredIterations = computed(() => iterations.value.filter((iteration) => (
  (!iterationFilters.projectId || (iteration.project_ids || []).includes(iterationFilters.projectId))
  && (!iterationFilters.status || iteration.status_name === iterationFilters.status)
)))
const iterationStatusOptions = computed(() => [...new Set(
  iterations.value.map((iteration) => iteration.status_name).filter(Boolean)
)])
const {
  page: iterationPage,
  pageSize: iterationPageSize,
  pageSizes: iterationPageSizes,
  total: iterationTotal,
  pagedItems: pagedIterations
} = usePagination(filteredIterations)
const projectOptions = computed(() => {
  const activeProjects = projects.value.filter((project) => project.state_category !== 'terminal')
  const childrenByParent = activeProjects.reduce((result, project) => {
    const key = project.parent_id || 0
    if (!result[key]) result[key] = []
    result[key].push(project)
    return result
  }, {})
  Object.values(childrenByParent).forEach(items => items.sort((a, b) => a.id - b.id))
  const result = []
  const walk = (items, depth = 0) => {
    items.forEach(project => {
      result.push({ ...project, label: `${'　'.repeat(depth)}${project.name}` })
      walk(childrenByParent[project.id] || [], depth + 1)
    })
  }
  walk(childrenByParent[0] || [])
  return result
})
const form = reactive({ project_ids: [], name: '', owner_id: null, start_date: null, end_date: null, goal: '' })
function resetIterationFilters() { Object.assign(iterationFilters, { projectId: null, status: '' }) }
function resetForm() { Object.assign(form, { project_ids: [], name: '', owner_id: null, start_date: null, end_date: null, goal: '' }); delete form.status }
function openCreate() { editingId.value = null; resetForm(); dialogVisible.value = true }
function openEdit(row) { editingId.value = row.id; Object.assign(form, { ...row, project_ids: row.project_ids || [], goal: row.goal || '' }); dialogVisible.value = true }

async function loadData() {
  loading.value = true
  try {
    const [iterationRes, projectRes, userRes] = await Promise.all([fetchIterations(), fetchProjects(), fetchUsers()])
    iterations.value = iterationRes.data
    projects.value = projectRes.data
    users.value = userRes.data
    const { data } = await fetchWorkflowTransitionsBatch(iterations.value.map((item) => ({ object_type: 'iteration', id: item.id })))
    workflowTransitions.value = Object.fromEntries((data.items || []).map((item) => [item.id, item.transitions || []]))
  } catch {
    ElMessage.error('迭代列表加载失败')
  } finally {
    loading.value = false
  }
}

async function submitIteration() {
  if (!form.project_ids.length || !form.name.trim()) return ElMessage.warning('请选择项目并填写迭代名称')
  saving.value = true
  try {
    const { status: _status, ...formData } = form
    const payload = { ...formData, owner_id: form.owner_id || null }
    if (editingId.value) await updateIteration(editingId.value, payload)
    else await createIteration(payload)
    dialogVisible.value = false
    await loadData()
  } finally {
    saving.value = false
  }
}

async function removeIteration(id) { await deleteIteration(id); await loadData() }
watch([() => iterationFilters.projectId, () => iterationFilters.status], () => { iterationPage.value = 1 })
onMounted(loadData)
</script>
