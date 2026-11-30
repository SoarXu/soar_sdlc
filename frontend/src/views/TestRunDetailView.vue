<template>
  <section class="requirement-detail-page test-run-detail-page">
    <div class="detail-titlebar">
      <el-button @click="goBack">返回</el-button>
      <el-tag v-if="testRun" effect="plain">#{{ testRun.id }}</el-tag>
      <h1>{{ testRun?.name || '测试单详情' }}</h1>
      <router-link v-if="testRun" class="detail-link" :to="{ name: 'project-detail', params: { id: testRun.project_id }, query: { tab: 'tests', test_tab: 'runs' } }">进入项目</router-link>
    </div>

    <el-card v-if="loading" shadow="never" class="detail-panel"><el-skeleton :rows="8" animated /></el-card>
    <el-card v-else-if="errorMessage" shadow="never" class="detail-panel">
      <el-result icon="warning" title="无法查看测试单" :sub-title="errorMessage">
        <template #extra><el-button @click="goBack">返回列表</el-button><el-button type="primary" @click="loadData">重试</el-button></template>
      </el-result>
    </el-card>
    <template v-else-if="testRun">
      <el-card shadow="never" class="detail-panel">
        <template #header>基本信息</template>
        <el-descriptions :column="3" border>
          <el-descriptions-item label="所属项目">{{ testRun.project_name || '-' }}</el-descriptions-item>
          <el-descriptions-item label="关联迭代">{{ testRun.iteration_name || '-' }}</el-descriptions-item>
          <el-descriptions-item label="测试负责人">{{ testRun.test_owner_name || '-' }}</el-descriptions-item>
          <el-descriptions-item label="状态"><el-tag effect="plain">{{ runStatusLabel(testRun.status) }}</el-tag></el-descriptions-item>
          <el-descriptions-item label="开始日期">{{ testRun.start_date || '-' }}</el-descriptions-item>
          <el-descriptions-item label="结束日期">{{ testRun.end_date || '-' }}</el-descriptions-item>
          <el-descriptions-item label="备注" :span="3"><span class="run-remark">{{ testRun.remark || '-' }}</span></el-descriptions-item>
        </el-descriptions>
      </el-card>

      <el-card shadow="never" class="detail-panel">
        <template #header><div class="run-case-header"><span>已选用例</span><el-tag effect="plain">{{ testRun.cases.length }} 条</el-tag></div></template>
        <div class="list-filter-bar run-case-filters">
          <el-input v-model="keyword" clearable placeholder="搜索用例编号或标题" />
          <el-select v-model="resultFilter" clearable placeholder="执行结果">
            <el-option v-for="result in resultOptions" :key="result" :label="runResultLabel(result)" :value="result" />
          </el-select>
        </div>
        <el-table :data="pagedCases" stripe empty-text="暂无匹配用例" class="selected-run-cases">
          <el-table-column prop="test_case_id" label="用例编号" width="100" />
          <el-table-column label="用例标题" min-width="240" show-overflow-tooltip>
            <template #default="{ row }">
              <router-link v-if="row.test_case_available" class="table-link" :to="runCaseDetailRoute(testRun.id, row.test_case_id, route.query)">{{ row.title }}</router-link>
              <span v-else class="unavailable-case">用例已删除或移出项目</span>
            </template>
          </el-table-column>
          <el-table-column label="类型" width="120"><template #default="{ row }">{{ caseTypeLabels[row.case_type] || row.case_type || '-' }}</template></el-table-column>
          <el-table-column label="执行人" width="130"><template #default="{ row }">{{ row.tester_name || (row.tester_id ? '用户不可用' : '未指定') }}</template></el-table-column>
          <el-table-column label="执行结果" width="110"><template #default="{ row }"><el-tag :type="resultTagType(row.result)" effect="plain">{{ runResultLabel(row.result) }}</el-tag></template></el-table-column>
          <el-table-column label="执行时间" width="175"><template #default="{ row }">{{ formatDateTime(row.execute_time) }}</template></el-table-column>
          <el-table-column prop="remark" label="执行备注" min-width="180" show-overflow-tooltip />
          <template #empty><el-empty :description="testRun.cases.length ? '没有匹配的测试用例' : '此测试单尚未选择用例'" /></template>
        </el-table>
        <div class="table-pagination"><el-pagination v-model:current-page="page" v-model:page-size="pageSize" :page-sizes="pageSizes" :total="total" layout="total, sizes, prev, pager, next, jumper" /></div>
      </el-card>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchTestRun } from '../api/testRuns'
import { usePagination } from '../utils/usePagination'
import { filterRunCases, runCaseDetailRoute, runResultLabel, runStatusLabel, testRunBackRoute } from '../utils/testRunDetail'

const route = useRoute()
const router = useRouter()
const testRun = ref(null)
const loading = ref(false)
const errorMessage = ref('')
const keyword = ref('')
const resultFilter = ref('')
const resultOptions = ['not_run', 'passed', 'failed', 'blocked', 'ignored']
const caseTypeLabels = { api: '接口测试', functional: '功能测试', deploy: '安装部署', config: '配置相关', performance: '性能测试', security: '安全相关', other: '其他' }
const filteredCases = computed(() => filterRunCases(testRun.value?.cases || [], keyword.value, resultFilter.value))
const { page, pageSize, pageSizes, total, pagedItems: pagedCases } = usePagination(filteredCases)
watch([keyword, resultFilter], () => { page.value = 1 })
let loadRequest = 0

async function loadData() {
  const request = ++loadRequest
  const id = Number(route.params.id)
  testRun.value = null
  errorMessage.value = ''
  keyword.value = ''
  resultFilter.value = ''
  page.value = 1
  loading.value = true
  try {
    if (!Number.isSafeInteger(id) || id <= 0) {
      errorMessage.value = '测试单不存在或已删除'
      return
    }
    const { data } = await fetchTestRun(id)
    if (request === loadRequest) testRun.value = data
  } catch (error) {
    if (request !== loadRequest) return
    const status = error?.response?.status
    errorMessage.value = status === 404 ? '测试单不存在或已删除'
      : status === 403 ? '您没有权限查看此测试单'
        : '测试单加载失败，请稍后重试'
  } finally {
    if (request === loadRequest) loading.value = false
  }
}

function goBack() { router.push(testRunBackRoute(route.query, testRun.value?.project_id || Number(route.query.projectId))) }
function formatDateTime(value) { return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '-' }
function resultTagType(value) { return ({ passed: 'success', failed: 'danger', blocked: 'warning' })[value] || 'info' }

watch(() => route.params.id, loadData, { immediate: true })
onBeforeUnmount(() => { loadRequest += 1 })
</script>

<style scoped>
.run-case-header { display: flex; align-items: center; gap: 12px; }
.run-case-filters { margin-bottom: 16px; }
.run-case-filters .el-input { max-width: 360px; }
.run-case-filters .el-select { max-width: 180px; }
.run-remark { white-space: pre-wrap; overflow-wrap: anywhere; }
.unavailable-case { color: var(--el-text-color-secondary); }
@media (max-width: 640px) {
  .run-case-filters { flex-wrap: wrap; }
  .run-case-filters .el-input, .run-case-filters .el-select { max-width: 100%; }
}
</style>
