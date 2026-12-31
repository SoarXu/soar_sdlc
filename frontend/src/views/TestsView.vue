<template>
  <section>
    <div class="page-head">
      <div>
        <h1>测试管理</h1>
        <p v-if="activeTab === 'ai'">查看用例、测试单和部署回归的执行进度与报告。每次批量执行显示为一个任务。</p>
        <p v-else>维护测试用例库和测试单，关联项目、需求、迭代、人员和用例均以名称展示。</p>
      </div>
      <div v-if="canManageAnyTestAsset && activeTab !== 'ai'" class="page-actions">
        <el-button v-if="activeTab === 'runs'" type="primary" @click="openRunCreate">新增测试单</el-button>
        <template v-else>
          <el-button @click="openTestCaseImport">导入用例</el-button>
          <el-button type="primary" @click="openCaseCreate">新增用例</el-button>
        </template>
      </div>
    </div>

    <el-tabs v-model="activeTab">
      <el-tab-pane label="用例库" name="cases">
        <el-card shadow="never">
          <div class="list-filter-bar case-filters">
            <el-input v-model="caseFilters.keyword" clearable placeholder="搜索用例标题" />
            <el-select v-model="caseFilters.projectId" clearable filterable placeholder="项目">
              <el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" />
            </el-select>
            <el-select v-model="caseFilters.scopes" multiple clearable placeholder="适用范围">
              <el-option v-for="option in testScopeOptions" :key="option.value" :label="option.label" :value="option.value" />
            </el-select>
            <el-tooltip content="重置筛选"><el-button :icon="RefreshLeft" circle @click="resetCaseFilters" /></el-tooltip>
            <div class="case-batch-actions">
              <AgentExecution v-if="agentEnabled && selectedCaseRows.length >= 2" :selected-cases="selectedCaseRows"
                              @submitted="clearCaseSelection" @confirmed="loadData" />
              <BatchDeleteButton :selected-rows="selectedCaseRows" label="测试用例" :delete-row="deleteTestCase" :can-delete="canManageCaseRow" @completed="onCaseBulkDeleteCompleted" />
            </div>
          </div>
          <AgentExecution v-if="agentEnabled && aiCase && canManageCaseRow(aiCase)" :key="aiCase.id" auto-open
                          :project-id="aiCase.project_id" :item="aiCase" @closed="aiCase = null" @confirmed="loadData" />
          <el-table ref="caseTable" v-loading="loading" :data="pagedTestCases" stripe @selection-change="handleCaseSelection">
            <el-table-column v-if="canManageAnyTestAsset" type="selection" width="48" :selectable="canManageCaseRow" />
            <el-table-column prop="id" label="ID" width="80" />
            <el-table-column label="用例标题" min-width="220">
              <template #default="{ row }"><router-link class="table-link" :to="{ name: 'test-case-detail', params: { id: row.id } }">{{ row.title }}</router-link></template>
            </el-table-column>
            <el-table-column label="项目" width="170"><template #default="{ row }">{{ labelById(projects, row.project_id) }}</template></el-table-column>
            <el-table-column label="需求" width="180"><template #default="{ row }">{{ requirementLabel(row.requirement_id) }}</template></el-table-column>
            <el-table-column label="测试人" width="140"><template #default="{ row }">{{ userLabel(users, row.default_tester_id) }}</template></el-table-column>
            <el-table-column label="最近执行时间" width="170"><template #default="{ row }">{{ formatDateTime(row.last_execute_time) }}</template></el-table-column>
            <el-table-column label="最近结果" width="110"><template #default="{ row }">{{ executionResultLabel(row.last_execute_result) }}</template></el-table-column>
            <el-table-column label="操作" width="280" fixed="right">
              <template #default="{ row }">
                <el-button v-if="canManageCaseRow(row)" link type="success" @click="openCaseExecution(row)">执行</el-button>
                <el-button v-if="agentEnabled && row.project_id && canManageCaseRow(row)" link type="primary" @click="aiCase = row">AI 执行</el-button>
                <el-button v-if="canManageCaseRow(row)" link type="warning" :disabled="!canCreateBugFromCase(row)" @click="openCaseBug(row)">提 Bug</el-button>
                <el-button v-if="canManageCaseRow(row)" link type="primary" @click="openCaseEdit(row)">编辑</el-button>
                <el-popconfirm v-if="canManageCaseRow(row)" title="确认删除该用例？" @confirm="removeCase(row.id)"><template #reference><el-button link type="danger">删除</el-button></template></el-popconfirm>
              </template>
            </el-table-column>
          </el-table>
          <div class="table-pagination">
            <el-pagination
              v-model:current-page="casePage"
              v-model:page-size="casePageSize"
              :page-sizes="casePageSizes"
              :total="caseTotal"
              layout="total, sizes, prev, pager, next, jumper"
            />
          </div>
        </el-card>
      </el-tab-pane>
      <el-tab-pane label="测试单" name="runs">
        <el-card shadow="never">
          <div class="list-filter-bar">
            <el-input v-model="runFilters.keyword" clearable placeholder="搜索测试单名称" />
            <el-select v-model="runFilters.projectId" clearable filterable placeholder="项目">
              <el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" />
            </el-select>
            <el-tooltip content="重置筛选"><el-button :icon="RefreshLeft" circle @click="resetRunFilters" /></el-tooltip>
          </div>
          <el-table v-loading="loading" :data="pagedTestRuns" stripe>
            <el-table-column prop="id" label="ID" width="80" />
            <el-table-column label="测试单名称" min-width="220"><template #default="{ row }"><router-link class="table-link" :to="{ name: 'test-run-detail', params: { id: row.id }, query: { from: 'tests' } }">{{ row.name }}</router-link></template></el-table-column>
            <el-table-column label="项目" width="170"><template #default="{ row }">{{ labelById(projects, row.project_id) }}</template></el-table-column>
            <el-table-column label="迭代" width="160"><template #default="{ row }">{{ labelById(iterations, row.iteration_id) }}</template></el-table-column>
            <el-table-column label="负责人" width="140"><template #default="{ row }">{{ userLabel(users, row.test_owner_id) }}</template></el-table-column>
            <el-table-column label="状态" width="110"><template #default="{ row }">{{ runStatusLabel(row.status) }}</template></el-table-column>
            <el-table-column label="操作" width="420" fixed="right">
              <template #default="{ row }"><el-button v-if="canManageRunRow(row)" link type="primary" @click="openRunEdit(row)">编辑</el-button><el-button v-if="canManageRunRow(row) && row.status !== 'finished'" link type="success" @click="openSelectCases(row)">选用例</el-button><TestRunLifecycleActions v-if="canManageRunRow(row)" :run="row" @changed="loadData" @execute="openExecution" /><el-popconfirm v-if="canManageRunRow(row)" title="确认删除该测试单？" @confirm="removeRun(row.id)"><template #reference><el-button link type="danger">删除</el-button></template></el-popconfirm></template>
            </el-table-column>
          </el-table>
          <div class="table-pagination">
            <el-pagination
              v-model:current-page="runPage"
              v-model:page-size="runPageSize"
              :page-sizes="runPageSizes"
              :total="runTotal"
              layout="total, sizes, prev, pager, next, jumper"
            />
          </div>
        </el-card>
      </el-tab-pane>
      <el-tab-pane v-if="agentEnabled" label="AI 执行" name="ai">
        <el-card v-if="activeTab === 'ai'" shadow="never">
          <AgentBatchList :projects="projects" @confirmed="loadData" />
        </el-card>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="caseDialogVisible" :title="editingCaseId ? '编辑用例' : '新增用例'" width="760px">
      <el-form label-position="top">
        <el-form-item label="用例标题" required><el-input v-model="caseForm.title" /></el-form-item>
        <div class="form-grid">
          <el-form-item label="项目"><el-select v-model="caseForm.project_id" clearable filterable placeholder="请选择项目"><el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" /></el-select></el-form-item>
          <el-form-item label="需求"><el-select v-model="caseForm.requirement_id" clearable filterable placeholder="请选择需求"><el-option v-for="requirement in requirements" :key="requirement.id" :label="requirement.title" :value="requirement.id" /></el-select></el-form-item>
          <el-form-item label="测试人"><el-select v-model="caseForm.default_tester_id" :disabled="!caseForm.project_id || loading" clearable filterable :placeholder="caseForm.project_id ? '' : '请选择项目'" no-data-text="当前项目暂无可选成员"><el-option v-for="user in caseTesterOptions" :key="user.id" :label="user.full_name || user.username" :value="user.id" /><el-option v-if="unchangedCaseTester && !caseTesterOptions.some(user => user.id === caseForm.default_tester_id)" :value="caseForm.default_tester_id" :label="`${userLabel(users, caseForm.default_tester_id)}（历史测试人）`" disabled /></el-select></el-form-item>
          <el-form-item label="用例类型"><el-select v-model="caseForm.case_type"><el-option v-for="option in caseTypeOptions" :key="option.value" :label="option.label" :value="option.value" /></el-select></el-form-item>
        </div>
        <div class="form-grid"><el-form-item label="适用范围"><el-select v-model="caseForm.test_scopes" multiple><el-option v-for="option in testScopeOptions" :key="option.value" :label="option.label" :value="option.value" /></el-select></el-form-item></div>
        <el-form-item label="前置条件"><RichTextPasteEditor v-model="caseForm.precondition" /></el-form-item>
        <el-form-item label="用例步骤"><RichTextPasteEditor v-model="caseForm.steps_content" /></el-form-item>
        <el-form-item label="预期结果"><RichTextPasteEditor v-model="caseForm.expected_result" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="caseDialogVisible = false">取消</el-button><el-button type="primary" :loading="saving" @click="submitCase">保存</el-button></template>
    </el-dialog>

    <el-dialog v-model="caseExecutionVisible" :title="`执行用例 ${selectedCase?.title || ''}`" width="980px">
      <el-form label-position="top">
        <el-form-item label="执行时间"><el-date-picker v-model="caseExecutionForm.execute_time" type="datetime" value-format="YYYY-MM-DDTHH:mm:ss" /></el-form-item>
        <el-table :data="caseExecutionForm.steps_result_json" border>
          <el-table-column label="步骤" min-width="220"><template #default="{ row }"><div class="rich-text" v-html="safeExecutionCellHtml(row.step, row.rich_content)"></div></template></el-table-column>
          <el-table-column label="预期" min-width="220"><template #default="{ row }"><div class="rich-text" v-html="safeExecutionCellHtml(row.expected, row.rich_content)"></div></template></el-table-column>
          <el-table-column label="测试结果" width="140"><template #default="{ row }"><el-select v-model="row.result"><el-option v-for="option in executionResultOptions" :key="option.value" :label="option.label" :value="option.value" /></el-select></template></el-table-column>
          <el-table-column label="实际情况" min-width="220"><template #default="{ row }"><RichTextPasteEditor :model-value="safeExecutionActualHtml(row)" placeholder="选填，可输入文字或粘贴截图" @update:model-value="updateExecutionActual(row, $event)" /></template></el-table-column>
        </el-table>
      </el-form>
      <div class="execution-history">
        <h3>测试结果</h3>
        <p>共执行 {{ caseExecutionHistory.length }} 次，失败 {{ failedExecutionCount }} 次</p>
        <el-collapse>
          <el-collapse-item v-for="item in caseExecutionHistory" :key="item.id" :title="executionHistoryTitle(item)" :name="item.id">
            <template #title><span>{{ executionHistoryTitle(item) }}<TestRunHistorySource :execution="item" /></span></template>
            <el-table :data="item.steps_result_json || []" border>
              <el-table-column label="步骤" min-width="220"><template #default="{ row }"><div class="rich-text" v-html="safeExecutionCellHtml(row.step, row.rich_content)"></div></template></el-table-column>
              <el-table-column label="预期" min-width="220"><template #default="{ row }"><div class="rich-text" v-html="safeExecutionCellHtml(row.expected, row.rich_content)"></div></template></el-table-column>
              <el-table-column label="测试结果" width="120"><template #default="{ row }">{{ executionResultLabel(row.result) }}</template></el-table-column>
              <el-table-column label="实际情况" min-width="220"><template #default="{ row }"><ExecutionActual :row="row" :execution-id="item.id" /></template></el-table-column>
            </el-table>
          </el-collapse-item>
        </el-collapse>
      </div>
      <template #footer><el-button @click="caseExecutionVisible = false">取消</el-button><el-button type="primary" :loading="saving" @click="submitCaseExecution">保存</el-button></template>
    </el-dialog>

    <el-dialog v-model="caseBugVisible" title="提交 Bug" width="820px">
      <el-form label-position="top">
        <el-form-item label="Bug 标题" required><el-input v-model="caseBugForm.title" /></el-form-item>
        <div class="form-grid">
          <el-form-item label="Bug 类型"><el-select v-model="caseBugForm.bug_type"><el-option v-for="option in bugTypeOptions" :key="option.value" :label="option.label" :value="option.value" /></el-select></el-form-item>
          <el-form-item label="严重程度"><el-select v-model="caseBugForm.severity"><el-option v-for="option in priorityLevelOptions" :key="option.value" :label="option.label" :value="option.value" /></el-select></el-form-item>
          <el-form-item label="优先级"><el-select v-model="caseBugForm.priority"><el-option v-for="option in priorityLevelOptions" :key="option.value" :label="option.label" :value="option.value" /></el-select></el-form-item>
        </div>
        <el-form-item label="重现步骤"><RichTextPasteEditor v-model="caseBugForm.reproduce_steps" /></el-form-item>
        <el-form-item label="实际结果"><RichTextPasteEditor v-model="caseBugForm.actual_result" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="caseBugVisible = false">取消</el-button><el-button type="primary" :loading="saving" @click="submitCaseBug">保存</el-button></template>
    </el-dialog>

    <el-dialog v-model="runDialogVisible" :title="editingRunId ? '编辑测试单' : '新增测试单'" width="560px">
      <el-form label-position="top">
        <el-form-item label="测试单名称" required><el-input v-model="runForm.name" /></el-form-item>
        <div class="form-grid">
          <el-form-item label="项目" required><el-select v-model="runForm.project_id" :disabled="editingRunId && runForm.status === 'finished'" filterable placeholder="请选择项目"><el-option v-for="project in projects" :key="project.id" :label="project.name" :value="project.id" /></el-select></el-form-item>
          <el-form-item label="迭代"><el-select v-model="runForm.iteration_id" :disabled="!runForm.project_id || (editingRunId && runForm.status === 'finished')" clearable filterable placeholder="请选择迭代"><el-option v-for="iteration in runIterations" :key="iteration.id" :label="iteration.name" :value="iteration.id" /></el-select></el-form-item>
          <el-form-item label="测试负责人"><el-select v-model="runForm.test_owner_id" :disabled="!runForm.project_id" clearable filterable placeholder="请选择项目成员" no-data-text="当前项目暂无可选成员"><el-option v-for="user in runOwnerOptions" :key="user.id" :label="user.full_name || user.username" :value="user.id" /><el-option v-if="unchangedRunOwner && !runOwnerOptions.some(user => user.id === runForm.test_owner_id)" :value="runForm.test_owner_id" :label="`${userLabel(users, runForm.test_owner_id)}（历史负责人）`" disabled /></el-select></el-form-item>
        </div>
        <el-form-item label="备注"><el-input v-model="runForm.remark" type="textarea" :rows="3" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="runDialogVisible = false">取消</el-button><el-button type="primary" :loading="saving" @click="submitRun">保存</el-button></template>
    </el-dialog>

    <el-dialog v-model="selectDialogVisible" title="选择测试用例" width="920px" style="max-width: calc(100vw - 32px)" :close-on-click-modal="!savingRunCases" :close-on-press-escape="!savingRunCases" :show-close="!savingRunCases">
      <el-form v-loading="runCaseSelectionLoading" label-position="top">
        <div class="run-case-meta">
          <el-form-item label="测试单"><el-input :model-value="labelById(testRuns, selectedRunId, 'name')" disabled /></el-form-item>
          <el-form-item label="执行人">
            <el-select v-model="selectForm.tester_id" clearable filterable :disabled="savingRunCases" placeholder="选填，选择项目成员" no-data-text="当前项目暂无可选成员">
              <el-option v-for="user in runCaseTesterOptions" :key="user.id" :label="user.full_name || user.username" :value="user.id" />
            </el-select>
          </el-form-item>
        </div>
        <el-form-item label="测试用例" required>
          <div class="run-case-picker">
            <div class="run-case-picker-toolbar">
              <el-input v-model="runCaseKeyword" clearable :disabled="runCaseSelectionLoading || savingRunCases" placeholder="搜索用例编号或标题" />
              <span class="run-case-selection-count">已选 <strong>{{ selectForm.test_case_ids.length }}</strong> 条</span>
              <el-button link type="primary" :disabled="!selectForm.test_case_ids.length || savingRunCases" @click="clearRunCaseSelection">清空已选</el-button>
            </div>
            <el-table ref="runCaseTable" :key="runCaseSelectionRequest" :data="pagedRunCaseOptions" row-key="id" class="run-case-table" border stripe max-height="360" :row-class-name="({ row }) => row.already_added ? 'run-case-already-added' : ''" :empty-text="runCaseKeyword ? '没有匹配的测试用例' : '当前项目暂无测试用例'" @selection-change="handleRunCaseSelection">
              <el-table-column type="selection" :reserve-selection="true" :selectable="row => !savingRunCases && !row.already_added" width="48" />
              <el-table-column prop="id" label="编号" width="80" />
              <el-table-column prop="title" label="用例标题" min-width="280" show-overflow-tooltip />
              <el-table-column label="类型" width="110"><template #default="{ row }">{{ caseTypeOptions.find(option => option.value === row.case_type)?.label || '-' }}</template></el-table-column>
              <el-table-column label="最近结果" width="100"><template #default="{ row }">{{ executionResultLabel(row.last_execute_result) }}</template></el-table-column>
            </el-table>
            <div class="run-case-picker-footer">
              <span>已加入用例不可重复选择，翻页或搜索后保留本次已选项</span>
              <el-pagination v-model:current-page="runCasePage" v-model:page-size="runCasePageSize" :page-sizes="runCasePageSizes" :total="runCaseTotal" layout="total, sizes, prev, pager, next" :disabled="savingRunCases" />
            </div>
          </div>
        </el-form-item>
      </el-form>
      <template #footer><el-button :disabled="savingRunCases" @click="selectDialogVisible = false">取消</el-button><el-button type="primary" :loading="savingRunCases" :disabled="runCaseSelectionLoading" @click="submitSelectCases">保存</el-button></template>
    </el-dialog>

    <TestRunExecutionDialog ref="runExecutionDialog" @saved="loadData" />
    <TestCaseImportDialog ref="testCaseImportDialog" :projects="importableProjects" :requirements="requirements" :iterations="iterations" @completed="loadData" />
  </section>
</template>

<script setup>
import { executionBugActualHtml as buildActualText, executionBugReproduceHtml as buildReproduceText } from '../utils/bugRichText'
import TestCaseImportDialog from '../components/TestCaseImportDialog.vue'
import BatchDeleteButton from '../components/BatchDeleteButton.vue'
import RichTextPasteEditor from '../components/RichTextPasteEditor.vue'
import TestRunExecutionDialog from '../components/TestRunExecutionDialog.vue'
import TestRunLifecycleActions from '../components/TestRunLifecycleActions.vue'
import { testRunFormPayload } from '../utils/testRunLifecycle'
import { runStatusLabel } from '../utils/testRunDetail'
import TestRunHistorySource from '../components/TestRunHistorySource.vue'
import { computed, defineAsyncComponent, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { RefreshLeft } from '@element-plus/icons-vue'
import { fetchIterations } from '../api/iterations'
import { fetchProjectMembers, fetchProjects, fetchProjectTestCases } from '../api/projects'
import { fetchRequirements } from '../api/requirements'
import { createBugFromTestCase, createTestCase, deleteTestCase, executeTestCase, fetchTestCaseExecutions, fetchTestCases, updateTestCase } from '../api/testCases'
import { createTestRun, deleteTestRun, fetchTestRun, fetchTestRuns, selectTestCases, updateTestRun } from '../api/testRuns'
import { fetchUsers } from '../api/users'
import { showActionError } from '../utils/actionFeedback'
import { canManageTestCase, currentUserFromStorage } from '../utils/permissions'
import { labelById, userLabel } from '../utils/referenceLabels'
import { usePagination } from '../utils/usePagination'
import { filterRunCaseOptions, markAddedRunCaseOptions, projectMemberUsers } from '../utils/testRunSelection'
import { DEFAULT_BUG_TYPE_KEY } from '../utils/bugTypeOptions'
import { useBugTypes } from '../utils/useBugTypes'
import ExecutionActual from '../components/ExecutionActual.vue'
import { safeExecutionActualHtml, updateExecutionActual, displayedTestCaseSteps, safeExecutionCellHtml, testCaseAuthoringPayload, testCaseExecutionRows } from '../utils/testCaseRichText'

const route = useRoute(), router = useRouter()
const agentEnabled = import.meta.env.VITE_TEST_AGENT === '1'
const AgentExecution = defineAsyncComponent(() => import('../components/AgentExecution.vue'))
const AgentBatchList = defineAsyncComponent(() => import('../components/AgentBatchList.vue'))
const selectedTab = tab => tab === 'ai' && agentEnabled ? 'ai' : tab === 'runs' ? 'runs' : 'cases'
const activeTab = ref(selectedTab(route.query.tab)), saving = ref(false), loading = ref(false)
watch(activeTab, tab => { router.replace({ name: 'tests', query: { ...route.query, tab } }) })
watch(() => route.query.tab, tab => { activeTab.value = selectedTab(tab) })
const testCases = ref([]), testRuns = ref([]), projects = ref([]), requirements = ref([]), iterations = ref([]), users = ref([])
const runExecutionDialog = ref(null)
const projectMembersById = ref({})
const caseTable = ref(null), selectedCaseRows = ref([])
const caseFilters = reactive({ keyword: '', projectId: null, scopes: [] })
const runFilters = reactive({ keyword: '', projectId: null })
const filteredTestCases = computed(() => {
  const keyword = caseFilters.keyword.trim().toLowerCase()
  return testCases.value.filter((item) => (
    (!keyword || item.title?.toLowerCase().includes(keyword))
    && (!caseFilters.projectId || item.project_id === caseFilters.projectId)
    && (!caseFilters.scopes.length || caseFilters.scopes.some((scope) => (item.test_scopes?.length ? item.test_scopes : [item.test_scope]).includes(scope)))
  ))
})
const filteredTestRuns = computed(() => {
  const keyword = runFilters.keyword.trim().toLowerCase()
  return testRuns.value.filter((item) => (
    (!keyword || item.name?.toLowerCase().includes(keyword))
    && (!runFilters.projectId || item.project_id === runFilters.projectId)
  ))
})
const {
  page: casePage,
  pageSize: casePageSize,
  pageSizes: casePageSizes,
  total: caseTotal,
  pagedItems: pagedTestCases
} = usePagination(filteredTestCases)
const {
  page: runPage,
  pageSize: runPageSize,
  pageSizes: runPageSizes,
  total: runTotal,
  pagedItems: pagedTestRuns
} = usePagination(filteredTestRuns)
const caseDialogVisible = ref(false), runDialogVisible = ref(false), selectDialogVisible = ref(false), caseExecutionVisible = ref(false), caseBugVisible = ref(false)
const editingCaseId = ref(null), editingRunId = ref(null), selectedRunId = ref(null)
const selectedCase = ref(null)
const aiCase = ref(null)
const bugSourceCase = ref(null)
const caseExecutionHistory = ref([])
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
const { bugTypeOptions } = useBugTypes()
const priorityLevelOptions = [
  { label: '① 最高', value: '1' },
  { label: '② 高', value: '2' },
  { label: '③ 中', value: '3' },
  { label: '④ 低', value: '4' },
  { label: '⑤ 最低', value: '5' }
]
const caseForm = reactive({ project_id: null, requirement_id: null, title: '', case_type: 'functional', test_scope: 'functional_test', test_scopes: ['functional_test'], default_tester_id: null, precondition: '', steps_content: '', expected_result: '' })
const originalCaseTester = ref(null)
const unchangedCaseTester = computed(() => {
  const original = originalCaseTester.value
  return original?.default_tester_id != null && original.project_id === caseForm.project_id && original.default_tester_id === caseForm.default_tester_id
})
const caseTesterOptions = computed(() => {
  if (!caseForm.project_id) return []
  return projectMemberUsers(users.value, membersForProject(caseForm.project_id), caseForm.project_id)
})
watch([caseTesterOptions, () => caseForm.default_tester_id, unchangedCaseTester], ([options, testerId]) => {
  if (testerId && !unchangedCaseTester.value && !options.some(user => user.id === testerId)) caseForm.default_tester_id = null
})
const caseExecutionForm = reactive({ execute_time: '', steps_result_json: [] })
const caseBugForm = reactive({ title: '', bug_type: DEFAULT_BUG_TYPE_KEY, severity: '3', priority: '3', reproduce_steps: '', actual_result: '' })
const runForm = reactive({ project_id: null, iteration_id: null, name: '', test_owner_id: null, status: 'planning', remark: '' })
const runIterations = computed(() => {
  if (!runForm.project_id) return []
  return iterations.value.filter(iteration => (iteration.project_ids || [iteration.project_id]).includes(runForm.project_id))
})
watch(() => runForm.project_id, () => {
  if (!runIterations.value.some(iteration => iteration.id === runForm.iteration_id)) {
    runForm.iteration_id = null
  }
})
const originalRunOwner = ref(null)
const unchangedRunOwner = computed(() => {
  const original = originalRunOwner.value
  return original?.test_owner_id != null && original.project_id === runForm.project_id && original.test_owner_id === runForm.test_owner_id
})
const runOwnerOptions = computed(() => {
  return projectMemberUsers(users.value, membersForProject(runForm.project_id), runForm.project_id)
})
watch([runOwnerOptions, () => runForm.test_owner_id, unchangedRunOwner], ([options, ownerId]) => {
  if (ownerId && !unchangedRunOwner.value && !options.some(user => user.id === ownerId)) runForm.test_owner_id = null
})
const selectForm = reactive({ test_case_ids: [], tester_id: null })
const runCaseSelectionLoading = ref(false), savingRunCases = ref(false)
const runCaseOptions = ref([]), runCaseTable = ref(null), runCaseKeyword = ref('')
const filteredRunCaseOptions = computed(() => filterRunCaseOptions(runCaseOptions.value, runCaseKeyword.value))
const { page: runCasePage, pageSize: runCasePageSize, pageSizes: runCasePageSizes, total: runCaseTotal, pagedItems: pagedRunCaseOptions } = usePagination(filteredRunCaseOptions)
watch(runCaseKeyword, () => { runCasePage.value = 1 })
let runCaseSelectionRequest = 0
const runCaseTesterOptions = computed(() => {
  const projectId = testRuns.value.find(run => run.id === selectedRunId.value)?.project_id
  return projectMemberUsers(users.value, membersForProject(projectId), projectId)
})
const currentUser = computed(() => currentUserFromStorage(users.value))
const testCaseImportDialog = ref(null)
const importableProjects = computed(() => projects.value.filter(project => canManageTestCase(project, currentUser.value, membersForProject(project.id))))
function openTestCaseImport() { testCaseImportDialog.value.open(importableProjects.value.find(project => project.id === caseFilters.projectId)?.id || null) }
const canManageAnyTestAsset = computed(() => projects.value.some((project) => canManageTestCase(project, currentUser.value, membersForProject(project.id))))

function resetCaseFilters() { Object.assign(caseFilters, { keyword: '', projectId: null, scopes: [] }) }
function resetRunFilters() { Object.assign(runFilters, { keyword: '', projectId: null }) }
function membersForProject(projectId) { return projectMembersById.value[projectId] || [] }
function projectForId(projectId) { return projects.value.find((item) => item.id === projectId) || null }
function canManageCaseRow(row) { return canManageTestCase(projectForId(row.project_id), currentUser.value, membersForProject(row.project_id)) }
function canManageRunRow(row) { return canManageTestCase(projectForId(row.project_id), currentUser.value, membersForProject(row.project_id)) }
function requirementLabel(requirementId) {
  if (!requirementId) return '-'
  return requirements.value.find((item) => item.id === requirementId)?.title || '-'
}
const failedExecutionCount = computed(() => caseExecutionHistory.value.filter((item) => item.result === 'failed').length)
function formatDateTime(value) { return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '-' }
function executionResultLabel(value) { return executionResultOptions.find((option) => option.value === value)?.label || '-' }
function executionHistoryTitle(item) { return `${formatDateTime(item.execute_time)}，结果为 ${executionResultLabel(item.result)}` }
function canCreateBugFromCase(row) { return ['failed', 'blocked'].includes(row.last_execute_result) }
function defaultExecutionTime() {
  const date = new Date()
  const pad = (value) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
}
function openCaseCreate() { editingCaseId.value = null; originalCaseTester.value = null; Object.assign(caseForm, { project_id: null, requirement_id: null, title: '', case_type: 'functional', test_scope: 'functional_test', test_scopes: ['functional_test'], default_tester_id: null, precondition: '', steps_content: '', expected_result: '' }); caseDialogVisible.value = true }
function openCaseEdit(row) {
  editingCaseId.value = row.id
  originalCaseTester.value = { project_id: row.project_id || null, default_tester_id: row.default_tester_id || null }
  Object.assign(caseForm, {
    project_id: row.project_id || null,
    requirement_id: row.requirement_id || null,
    title: row.title || '',
    case_type: row.case_type || 'functional',
    test_scope: row.test_scope || 'functional_test',
    test_scopes: row.test_scopes?.length ? row.test_scopes : [row.test_scope || 'functional_test'],
    default_tester_id: row.default_tester_id || null,
    precondition: row.precondition || '',
    steps_content: displayedTestCaseSteps(row),
    expected_result: row.expected_result || ''
  })
  caseDialogVisible.value = true
}
async function openCaseExecution(row) {
  selectedCase.value = row
  Object.assign(caseExecutionForm, {
    execute_time: defaultExecutionTime(),
    steps_result_json: testCaseExecutionRows(row)
  })
  caseExecutionHistory.value = (await fetchTestCaseExecutions(row.id)).data
  caseExecutionVisible.value = true
}
async function openCaseBug(row) {
  if (!canCreateBugFromCase(row)) return
  try {
    const history = (await fetchTestCaseExecutions(row.id)).data
    const latest = history[0]
    Object.assign(caseBugForm, {
      title: row.title,
      bug_type: DEFAULT_BUG_TYPE_KEY,
      severity: '3',
      priority: '3',
      reproduce_steps: buildReproduceText(latest, row),
      actual_result: buildActualText(latest)
    })
    bugSourceCase.value = row
    caseBugVisible.value = true
  } catch (error) {
    showActionError(error, '执行记录加载失败，请重试')
  }
}
function openRunCreate() { editingRunId.value = null; originalRunOwner.value = null; Object.assign(runForm, { project_id: null, iteration_id: null, name: '', test_owner_id: null, status: 'planning', remark: '' }); runDialogVisible.value = true }
function openRunEdit(row) { editingRunId.value = row.id; originalRunOwner.value = { project_id: row.project_id, test_owner_id: row.test_owner_id }; Object.assign(runForm, { ...row, remark: row.remark || '' }); runDialogVisible.value = true }
async function openSelectCases(row) {
  if (!canManageRunRow(row) || savingRunCases.value) return
  const request = ++runCaseSelectionRequest
  selectedRunId.value = row.id
  Object.assign(selectForm, { test_case_ids: [], tester_id: null })
  runCaseKeyword.value = ''
  runCasePage.value = 1
  runCaseOptions.value = []
  selectDialogVisible.value = true
  runCaseSelectionLoading.value = true
  try {
    const { data: runDetail } = await fetchTestRun(row.id)
    if (request !== runCaseSelectionRequest || !selectDialogVisible.value) return
    const options = []
    let page = 1
    while (true) {
      const { data } = await fetchProjectTestCases(row.project_id, { page, page_size: 100 })
      if (request !== runCaseSelectionRequest || !selectDialogVisible.value) return
      options.push(...data.items)
      if (!data.items.length || options.length >= data.total) break
      page += 1
    }
    runCaseOptions.value = markAddedRunCaseOptions(options, runDetail.cases)
  } catch (error) {
    if (request === runCaseSelectionRequest && selectDialogVisible.value) {
      selectDialogVisible.value = false
      showActionError(error, '测试用例加载失败')
    }
  } finally {
    if (request === runCaseSelectionRequest) runCaseSelectionLoading.value = false
  }
}
function handleRunCaseSelection(rows) {
  selectForm.test_case_ids = rows.filter(row => !row.already_added).map(row => row.id)
}
function clearRunCaseSelection() {
  runCaseTable.value?.clearSelection()
  selectForm.test_case_ids = []
}
function openExecution(row) { if (canManageRunRow(row)) runExecutionDialog.value.open(row) }

async function loadData() {
  clearCaseSelection()
  loading.value = true
  try {
    const [caseRes, runRes, projectRes, reqRes, iterationRes, userRes] = await Promise.all([fetchTestCases(), fetchTestRuns(), fetchProjects(), fetchRequirements(), fetchIterations(), fetchUsers()])
    testCases.value = caseRes.data; testRuns.value = runRes.data; projects.value = projectRes.data; requirements.value = reqRes.data; iterations.value = iterationRes.data; users.value = userRes.data
    await loadProjectMembers()
  } catch { ElMessage.error('测试管理数据加载失败') } finally { loading.value = false }
}
async function loadProjectMembers() {
  const entries = await Promise.all(projects.value.map(async (project) => {
    try {
      const { data } = await fetchProjectMembers(project.id)
      return [project.id, data]
    } catch {
      return [project.id, []]
    }
  }))
  projectMembersById.value = Object.fromEntries(entries)
}
async function submitCase() { if (!caseForm.title.trim()) return ElMessage.warning('请填写用例标题'); saving.value = true; try { const payload = { ...testCaseAuthoringPayload(caseForm), project_id: caseForm.project_id || null, requirement_id: caseForm.requirement_id || null, default_tester_id: caseForm.default_tester_id || null }; if (editingCaseId.value) await updateTestCase(editingCaseId.value, payload); else await createTestCase(payload); caseDialogVisible.value = false; await loadData() } catch (error) { showActionError(error, editingCaseId.value ? '用例保存失败' : '用例创建失败') } finally { saving.value = false } }
async function submitCaseExecution() {
  saving.value = true
  try {
    const currentId = selectedCase.value.id
    await executeTestCase(currentId, { execute_time: caseExecutionForm.execute_time, steps_result_json: caseExecutionForm.steps_result_json })
    caseExecutionVisible.value = false
    await loadData()
    ElMessage.success('用例执行结果已保存')
  } catch (error) {
    showActionError(error, '用例执行结果保存失败')
  } finally {
    saving.value = false
  }
}
async function submitCaseBug() { if (!caseBugForm.title.trim()) return ElMessage.warning('请填写 Bug 标题'); saving.value = true; try { await createBugFromTestCase(bugSourceCase.value.id, { ...caseBugForm }); caseBugVisible.value = false; await loadData(); ElMessage.success('Bug 已提交') } catch (error) { showActionError(error, 'Bug 提交失败') } finally { saving.value = false } }
async function submitRun() {
  if (!runForm.project_id || !runForm.name.trim()) return ElMessage.warning('请选择项目并填写测试单名称')
  if (runForm.test_owner_id && !unchangedRunOwner.value && !runOwnerOptions.value.some(user => user.id === runForm.test_owner_id)) return ElMessage.warning('请选择当前项目的成员作为测试负责人')
  saving.value = true
  try {
    const payload = testRunFormPayload(runForm)
    if (editingRunId.value) await updateTestRun(editingRunId.value, payload)
    else await createTestRun(payload)
    runDialogVisible.value = false
    await loadData()
  } catch (error) {
    showActionError(error, editingRunId.value ? '测试单保存失败' : '测试单创建失败')
  } finally {
    saving.value = false
  }
}
async function submitSelectCases() {
  const run = testRuns.value.find(item => item.id === selectedRunId.value)
  if (!run || !canManageRunRow(run) || runCaseSelectionLoading.value || savingRunCases.value) return
  if (!selectForm.test_case_ids.length) return ElMessage.warning('请选择测试用例')
  if (selectForm.tester_id && !runCaseTesterOptions.value.some(user => user.id === selectForm.tester_id)) return ElMessage.warning('请选择当前项目的成员作为执行人')
  savingRunCases.value = true
  try {
    await selectTestCases(selectedRunId.value, {
      test_case_ids: [...selectForm.test_case_ids],
      tester_id: selectForm.tester_id || null
    })
    selectDialogVisible.value = false
    await loadData()
    ElMessage.success('用例已加入测试单')
  } catch (error) {
    showActionError(error, '选择用例失败')
  } finally {
    savingRunCases.value = false
  }
}
async function removeCase(id) { try { await deleteTestCase(id); await loadData() } catch (error) { showActionError(error, '用例删除失败') } }
async function removeRun(id) { try { await deleteTestRun(id); await loadData() } catch (error) { showActionError(error, '测试单删除失败') } }
function handleCaseSelection(rows) {
  selectedCaseRows.value = rows.filter(canManageCaseRow)
}
function clearCaseSelection() {
  selectedCaseRows.value = []
  caseTable.value?.clearSelection()
}
async function onCaseBulkDeleteCompleted() {
  clearCaseSelection()
  await loadData()
}
watch([casePage, casePageSize, activeTab, () => caseFilters.keyword, () => caseFilters.projectId, () => caseFilters.scopes.join(',')], clearCaseSelection)
watch([() => caseFilters.keyword, () => caseFilters.projectId], () => { casePage.value = 1 })
watch([() => runFilters.keyword, () => runFilters.projectId], () => { runPage.value = 1 })
onMounted(loadData)

</script>

<style scoped>
.case-filters { flex-wrap: wrap; }
.case-filters .el-input, .case-filters .el-select { flex: 1 1 100px; max-width: 220px; }
.case-filters .el-input { flex-basis: 116px; }
.case-batch-actions { margin-left: auto; display: flex; align-items: center; }

.run-case-meta {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 20px;
}

.run-case-picker {
  width: 100%;
}

:deep(.run-case-table .run-case-already-added > td.el-table__cell) {
  background: var(--el-fill-color-light);
  color: var(--el-text-color-secondary);
}

.run-case-picker-toolbar {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-bottom: 12px;
}

.run-case-picker-toolbar .el-input {
  max-width: 360px;
  margin-right: auto;
}

.run-case-selection-count {
  white-space: nowrap;
}

.run-case-selection-count strong {
  color: var(--el-color-primary);
}

.run-case-picker-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-top: 12px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

@media (max-width: 640px) {
  .run-case-meta { grid-template-columns: minmax(0, 1fr); gap: 0; }
  .run-case-picker-toolbar { flex-wrap: wrap; gap: 8px; }
}

.page-actions {
  justify-content: flex-end;
  flex-direction: row;
  flex-wrap: wrap;
}

.page-actions .el-button + .el-button {
  margin-left: 0;
}
</style>
