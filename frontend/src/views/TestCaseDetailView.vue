<template>
  <section class="requirement-detail-page test-case-detail-page">
    <div class="detail-titlebar">
      <el-button @click="goBack">返回</el-button>
      <el-tag effect="plain">#{{ testCase.id }}</el-tag>
      <h1>{{ testCase.title || '测试用例详情' }}</h1>
      <AgentExecution v-if="agentEnabled && !editing && testCase.can_manage && testCase.project_id && testCase.id === testCaseId"
                      :key="testCase.id" :project-id="testCase.project_id" :item="testCase" @confirmed="loadData" />
      <router-link v-if="testCase.project_id" class="detail-link" :to="`/projects/${testCase.project_id}?tab=tests`">进入项目</router-link>
      <el-button v-if="!editing && !loading && testCase.id === testCaseId && canCreateCaseBug" type="primary" @click="caseBugDialog.open(testCase)">提 Bug</el-button>
      <el-button v-if="!editing" type="primary" @click="startEdit">编辑</el-button>
      <template v-else>
        <el-button @click="cancelEdit">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveTestCase">保存</el-button>
      </template>
    </div>

    <el-card v-loading="loading" shadow="never" class="detail-panel">
      <el-form v-if="editing" label-position="top">
        <el-form-item label="用例标题" required><el-input v-model="caseForm.title" /></el-form-item>
        <div class="form-grid">
          <el-form-item label="所属项目"><el-select v-model="caseForm.project_id" clearable filterable><el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" /></el-select></el-form-item>
          <el-form-item label="关联需求"><el-select v-model="caseForm.requirement_id" clearable filterable><el-option v-for="requirement in requirements" :key="requirement.id" :label="requirement.title" :value="requirement.id" /></el-select></el-form-item>
          <el-form-item label="测试人"><el-select v-model="caseForm.default_tester_id" :disabled="!caseForm.project_id || loading" clearable filterable :placeholder="caseForm.project_id ? '' : '请选择项目'" no-data-text="当前项目暂无可选成员"><el-option v-for="user in caseTesterOptions" :key="user.id" :label="user.full_name || user.username" :value="user.id" /><el-option v-if="unchangedCaseTester && !caseTesterOptions.some(user => user.id === caseForm.default_tester_id)" :value="caseForm.default_tester_id" :label="`${userLabel(users, caseForm.default_tester_id)}（历史测试人）`" disabled /></el-select></el-form-item>
          <el-form-item label="用例类型"><el-select v-model="caseForm.case_type"><el-option v-for="option in caseTypeOptions" :key="option.value" :label="option.label" :value="option.value" /></el-select></el-form-item>
          <el-form-item label="适用范围"><el-select v-model="caseForm.test_scopes" multiple><el-option v-for="option in testScopeOptions" :key="option.value" :label="option.label" :value="option.value" /></el-select></el-form-item>
        </div>
        <el-form-item label="前置条件"><RichTextPasteEditor v-model="caseForm.precondition" /></el-form-item>
        <el-form-item label="用例步骤"><RichTextPasteEditor v-model="caseForm.steps_content" /></el-form-item>
        <el-form-item label="预期结果"><RichTextPasteEditor v-model="caseForm.expected_result" /></el-form-item>
      </el-form>

      <template v-else>
      <el-descriptions :column="3" border>
        <el-descriptions-item label="所属项目">{{ labelById(projects, testCase.project_id) }}</el-descriptions-item>
        <el-descriptions-item label="关联需求">
          <router-link v-if="linkedRequirement" class="table-link" :to="`/requirements/${linkedRequirement.id}`">{{ linkedRequirement.title }}</router-link>
          <span v-else>-</span>
        </el-descriptions-item>
        <el-descriptions-item label="测试人">{{ userLabel(users, testCase.default_tester_id) }}</el-descriptions-item>
        <el-descriptions-item label="用例类型">{{ caseTypeLabel(testCase.case_type) }}</el-descriptions-item>
          <el-descriptions-item label="适用范围">{{ testScopeLabel(testCase.test_scopes?.length ? testCase.test_scopes : [testCase.test_scope]) }}</el-descriptions-item>
        <el-descriptions-item label="最近结果">{{ executionResultLabel(testCase.last_execute_result) }}</el-descriptions-item>
        <el-descriptions-item label="最近执行时间">{{ formatDateTime(testCase.last_execute_time) }}</el-descriptions-item>
      </el-descriptions>

      <div class="detail-sections">
        <section class="detail-section">
          <h2>前置条件</h2>
          <div class="rich-text" v-html="safeTestCaseHtml(testCase.precondition)"></div>
        </section>
        <section class="detail-section">
          <h2>用例步骤</h2>
          <div class="rich-text" v-html="safeTestCaseHtml(displayedStepsContent)"></div>
        </section>
        <section class="detail-section">
          <h2>预期结果</h2>
          <div class="rich-text" v-html="safeTestCaseHtml(testCase.expected_result)"></div>
        </section>
      </div>
      </template>
    </el-card>

    <el-card shadow="never" class="detail-panel">
      <template #header>
        <div class="detail-card-header">
          <span>关联任务</span>
          <LinkedTaskCreateButton
            v-if="testCase.id"
            source-type="test_case"
            :source-id="testCaseId"
            :source-title="testCase.title"
            :users="users"
            @created="loadData"
          />
        </div>
      </template>
      <el-table :data="testCase.linked_tasks || []" stripe>
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column label="任务标题" min-width="220">
          <template #default="{ row }"><router-link class="table-link" :to="`/tasks/${row.id}`">{{ row.title }}</router-link></template>
        </el-table-column>
        <el-table-column label="处理人" width="140"><template #default="{ row }">{{ userLabel(users, row.owner_id) }}</template></el-table-column>
        <el-table-column prop="status" label="状态" width="130" />
      </el-table>
    </el-card>

    <el-card shadow="never" class="detail-panel">
      <template #header>历史记录</template>
      <div class="project-history test-case-history">
        <el-empty v-if="!executions.length" description="暂无历史记录" />
        <div v-else class="project-history-list">
          <div v-for="(item, index) in executions" :key="item.id" class="project-history-entry">
            <div class="project-history-line">
              <span class="project-history-index">{{ executions.length - index }}</span>
              <span>{{ formatDateTime(item.execute_time) }}，执行结果为 {{ executionResultLabel(item.result) }}。</span>
              <TestRunHistorySource :execution="item" />
            </div>
            <div class="project-history-detail">
              <el-table :data="item.steps_result_json || []" border>
                <el-table-column label="步骤" min-width="172"><template #default="{ row }"><div class="rich-text" v-html="safeExecutionCellHtml(row.step, row.rich_content)"></div></template></el-table-column>
                <el-table-column label="预期" min-width="164"><template #default="{ row }"><div class="rich-text" v-html="safeExecutionCellHtml(row.expected, row.rich_content)"></div></template></el-table-column>
                <el-table-column label="测试结果" width="90"><template #default="{ row }">{{ executionResultLabel(row.result) }}</template></el-table-column>
                <el-table-column label="实际情况" min-width="208"><template #default="{ row }"><ExecutionActual :row="row" :execution-id="item.id" /></template></el-table-column>
              </el-table>
            </div>
          </div>
        </div>
      </div>
    </el-card>
    <TestCaseBugDialog ref="caseBugDialog" />
  </section>
</template>

<script setup>
import { defineAsyncComponent } from 'vue'
const agentEnabled = import.meta.env.VITE_TEST_AGENT === '1'
const AgentExecution = defineAsyncComponent(() => import('../components/AgentExecution.vue'))
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { fetchProjectMembersBatch, fetchProjects } from '../api/projects'
import { fetchRequirements } from '../api/requirements'
import { fetchTestCase, fetchTestCaseExecutions, updateTestCase } from '../api/testCases'
import { fetchUsers } from '../api/users'
import LinkedTaskCreateButton from '../components/LinkedTaskCreateButton.vue'
import RichTextPasteEditor from '../components/RichTextPasteEditor.vue'
import TestRunHistorySource from '../components/TestRunHistorySource.vue'
import TestCaseBugDialog from '../components/TestCaseBugDialog.vue'
import { canCreateExecutionBug } from '../utils/useTestCaseBug'
import { labelById, userLabel } from '../utils/referenceLabels'
import { testRunFromCaseRoute } from '../utils/testRunDetail'
import { projectMemberUsers } from '../utils/testRunSelection'
import ExecutionActual from '../components/ExecutionActual.vue'
import { displayedTestCaseSteps, safeExecutionCellHtml, safeTestCaseHtml, testCaseAuthoringPayload } from '../utils/testCaseRichText'

const route = useRoute()
const router = useRouter()
const testCaseId = computed(() => Number(route.params.id))
const loading = ref(false)
const saving = ref(false)
const editing = ref(false)
const testCase = ref({})
const caseBugDialog = ref(null)
const executions = ref([])
const projects = ref([])
const requirements = ref([])
const users = ref([])
const projectMembersById = ref({})
const canCreateCaseBug = computed(() => canCreateExecutionBug(testCase.value.last_execute_result)
  && testCase.value.can_manage)
const displayedStepsContent = computed(() => displayedTestCaseSteps(testCase.value))
const linkedRequirement = computed(() => requirements.value.find((item) => item.id === testCase.value.requirement_id))
const caseForm = reactive({ project_id: null, requirement_id: null, title: '', case_type: 'functional', test_scope: 'functional_test', test_scopes: ['functional_test'], default_tester_id: null, precondition: '', steps_content: '', expected_result: '' })
const originalCaseTester = ref(null)
const unchangedCaseTester = computed(() => {
  const original = originalCaseTester.value
  return original?.default_tester_id != null && original.project_id === caseForm.project_id && original.default_tester_id === caseForm.default_tester_id
})
const caseTesterOptions = computed(() => {
  if (!caseForm.project_id) return []
  return projectMemberUsers(users.value, projectMembersById.value[caseForm.project_id] || [], caseForm.project_id)
})
watch([caseTesterOptions, () => caseForm.default_tester_id, unchangedCaseTester], ([options, testerId]) => {
  if (testerId && !unchangedCaseTester.value && !options.some(user => user.id === testerId)) caseForm.default_tester_id = null
})

const caseTypeOptions = [
  { label: '接口测试', value: 'api' },
  { label: '功能测试', value: 'functional' },
  { label: '安装部署', value: 'deploy' },
  { label: '配置相关', value: 'config' },
  { label: '性能测试', value: 'performance' },
  { label: '安全相关', value: 'security' },
  { label: '其他', value: 'other' }
]
const testScopeOptions = [
  { label: '单元测试环节', value: 'unit_test' },
  { label: '功能测试环节', value: 'functional_test' },
  { label: '集成测试环节', value: 'integration_test' },
  { label: '系统测试环节', value: 'system_test' },
  { label: '冒烟测试环节', value: 'smoke_test' },
  { label: '版本验证环节', value: 'release_verification' }
]
const executionResultOptions = [
  { label: '忽略', value: 'ignored' },
  { label: '通过', value: 'passed' },
  { label: '失败', value: 'failed' },
  { label: '阻塞', value: 'blocked' }
]

function optionLabel(options, value) { return options.find((option) => option.value === value)?.label || value || '-' }
function caseTypeLabel(value) { return optionLabel(caseTypeOptions, value) }
function testScopeLabel(values) { return (values || []).filter(Boolean).map((value) => optionLabel(testScopeOptions, value)).join('、') || '-' }
function executionResultLabel(value) { return optionLabel(executionResultOptions, value) }
function formatDateTime(value) { return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '-' }
function goBack() {
  const testRunRoute = testRunFromCaseRoute(route.query)
  if (testRunRoute) {
    router.push(testRunRoute)
    return
  }
  if (route.query.from === 'dashboard') {
    router.push({ name: 'dashboard' })
    return
  }
  if (route.query.from === 'iteration' && route.query.iterationId) {
    router.push({ name: 'iteration-detail', params: { id: route.query.iterationId }, query: { tab: route.query.tab || 'cases' } })
    return
  }
  if (route.query.from === 'project' && testCase.value.project_id) {
    router.push({ name: 'project-detail', params: { id: testCase.value.project_id }, query: { ...route.query, tab: 'tests' } })
    return
  }
  router.push({ name: 'tests' })
}

function fillCaseForm() {
  originalCaseTester.value = { project_id: testCase.value.project_id || null, default_tester_id: testCase.value.default_tester_id || null }
  Object.assign(caseForm, {
    project_id: testCase.value.project_id || null,
    requirement_id: testCase.value.requirement_id || null,
    title: testCase.value.title || '',
    case_type: testCase.value.case_type || 'functional',
    test_scope: testCase.value.test_scope || 'functional_test',
    test_scopes: testCase.value.test_scopes?.length ? testCase.value.test_scopes : [testCase.value.test_scope || 'functional_test'],
    default_tester_id: testCase.value.default_tester_id || null,
    precondition: testCase.value.precondition || '',
    steps_content: displayedTestCaseSteps(testCase.value),
    expected_result: testCase.value.expected_result || ''
  })
}
function startEdit() {
  fillCaseForm()
  editing.value = true
}
function cancelEdit() {
  editing.value = false
  fillCaseForm()
}
async function saveTestCase() {
  if (!caseForm.title.trim()) return ElMessage.warning('请填写用例标题')
  saving.value = true
  try {
    await updateTestCase(testCaseId.value, {
      ...testCaseAuthoringPayload(caseForm),
      project_id: caseForm.project_id || null,
      requirement_id: caseForm.requirement_id || null,
      default_tester_id: caseForm.default_tester_id || null
    })
    editing.value = false
    await loadData()
    ElMessage.success('用例已保存')
  } finally {
    saving.value = false
  }
}

async function loadData() {
  loading.value = true
  try {
    const [caseRes, executionRes, projectRes, requirementRes, userRes] = await Promise.all([
      fetchTestCase(testCaseId.value),
      fetchTestCaseExecutions(testCaseId.value),
      fetchProjects(),
      fetchRequirements(),
      fetchUsers()
    ])
    testCase.value = caseRes.data
    executions.value = executionRes.data
    projects.value = projectRes.data
    requirements.value = requirementRes.data
    users.value = userRes.data
    try {
      const { data } = await fetchProjectMembersBatch(projects.value.map(project => project.id))
      projectMembersById.value = Object.fromEntries(data.items.map(item => [item.project_id, item.members]))
    } catch {
      projectMembersById.value = {}
      ElMessage.error('项目成员加载失败，请刷新后重试')
    }
    fillCaseForm()
  } catch {
    ElMessage.error('测试用例详情加载失败')
  } finally {
    loading.value = false
  }
}

onMounted(loadData)
</script>

<style scoped>
.test-case-detail-page {
  height: auto;
  min-height: 100%;
}

.test-case-history {
  margin-top: 0;
  max-height: 360px;
}
</style>
