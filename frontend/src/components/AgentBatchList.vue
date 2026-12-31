<template>
  <section class="batch-list">
    <div class="filters">
      <el-input v-if="!compact" v-model="keyword" clearable maxlength="120" placeholder="搜索测试单或用例" @keyup.enter="search" />
      <el-select v-if="!compact" v-model="project" clearable filterable placeholder="全部项目">
        <el-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name" />
      </el-select>
      <el-select v-if="!compact" v-model="source" clearable placeholder="执行来源">
        <el-option v-for="(name, key) in sources" :key="key" :value="key" :label="name" />
      </el-select>
      <el-select v-model="status" clearable placeholder="全部状态">
        <el-option v-for="(name, key) in states" :key="key" :value="key" :label="name" />
      </el-select>
      <el-tooltip content="重置筛选"><el-button :icon="RefreshLeft" circle aria-label="重置筛选" @click="reset" /></el-tooltip>
      <el-button class="refresh" :icon="Refresh" link @click="load">刷新</el-button>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-table v-loading="initial" :data="items" row-key="batch" stripe empty-text="暂无匹配的 AI 执行任务">
      <el-table-column label="执行任务" min-width="170">
        <template #default="{ row }">
          <button class="task-name" @click="focused = row.batch">{{ row.title }}</button>
          <div class="sub">{{ sources[row.source] }}{{ row.deployment ? ' #' + row.deployment : '' }}</div>
        </template>
      </el-table-column>
      <el-table-column v-if="!compact" prop="project_name" label="项目" min-width="120" show-overflow-tooltip />
      <el-table-column label="测试环境" min-width="105" show-overflow-tooltip>
        <template #default="{ row }">
          <span :title="row.environments.join('、')">{{ row.environments.length > 1 ? row.environments.length + ' 个环境' : row.environments[0] }}</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="100">
        <template #default="{ row }"><el-tag :type="colors[row.state] || 'info'">{{ labels[row.state] }}</el-tag></template>
      </el-table-column>
      <el-table-column label="用例进度与结果" min-width="170">
        <template #default="{ row }">
          <span>{{ row.completed }} / {{ row.total }} 条已结束</span>
          <span v-if="row.pending" class="pending"> · {{ row.pending }} 待确认</span>
          <el-progress v-if="inFlight(row)" :percentage="row.progress" :stroke-width="5" />
          <div v-else class="sub">{{ resultText(row.counts) }}</div>
        </template>
      </el-table-column>
      <el-table-column label="发起人 / 时间" width="164">
        <template #default="{ row }">
          {{ row.actor_name }}
          <div class="sub">{{ row.created.replace('T', ' ') }}</div>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="98" fixed="right">
        <template #default="{ row }"><el-button link type="primary" @click="focused = row.batch">查看详情</el-button></template>
      </el-table-column>
    </el-table>
    <div class="table-pagination">
      <el-pagination v-model:current-page="page" :page-size="10" :total="total" layout="total, prev, pager, next" />
    </div>
    <AgentBatchDetail v-if="focused" :key="focused" :batch-id="focused" :allow-retry="compact" :run-id="runId"
                      @closed="focused = null" @changed="load" @confirmed="emit('confirmed')" @retry="emit('retry', $event)" />
  </section>
</template>

<script setup>
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { Refresh, RefreshLeft } from '@element-plus/icons-vue'
import { http } from '../api/http'
import { labels, colors, sources, message, resultText, inFlight } from '../utils/agentExecution'
import AgentBatchDetail from './AgentBatchDetail.vue'

const props = defineProps({
  projects: Array, projectId: Number, runId: Number, caseId: Number, compact: Boolean, initialBatch: String,
})
const emit = defineEmits(['confirmed', 'retry'])
const states = { queued: '排队中', running: '执行中', finished: '已结束', cancelled: '已取消', pending: '有待确认用例', issues: '有问题用例' }
const focused = ref(props.initialBatch), items = ref([]), total = ref(0), page = ref(1)
const initial = ref(true), error = ref(''), keyword = ref(''), project = ref(), source = ref(), status = ref()
let seq = 0, loading = false, timer, debounce
async function load() {
  const id = ++seq
  loading = true
  try {
    const { data } = await http.get('/automation/batches', { params: {
      page: page.value, keyword: keyword.value.trim() || undefined,
      project_id: props.projectId || project.value || undefined, case_id: props.caseId, run_id: props.runId,
      status: status.value || undefined, source: source.value || undefined,
    } })
    if (id !== seq) return
    items.value = data.items
    total.value = data.total
    error.value = ''
  } catch (e) {
    if (id === seq) {
      error.value = message(e)
      if (e.response?.status === 403) { items.value = []; total.value = 0 }
    }
  } finally {
    if (id === seq) { initial.value = false; loading = false }
  }
}
function search() {
  clearTimeout(debounce)
  if (page.value === 1) load()
  else page.value = 1
}
function reset() {
  keyword.value = ''
  project.value = source.value = status.value = undefined
  page.value = 1
}
watch([project, source, status], search)
watch(keyword, () => { clearTimeout(debounce); debounce = setTimeout(search, 300) })
watch(page, load)
onMounted(() => {
  load()
  timer = setInterval(() => { if (!document.hidden && !loading) load() }, 5000)
})
onUnmounted(() => { seq++; clearInterval(timer); clearTimeout(debounce) })
</script>

<style scoped>
.filters { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin-bottom: 16px; }
.filters .el-input { width: 240px; }
.filters .el-select { width: 158px; }
.filters .refresh { margin-left: auto; }
.task-name { background: none; border: none; padding: 0; font: inherit; text-align: left; cursor: pointer; color: var(--el-color-primary); overflow-wrap: anywhere; }
.task-name:hover { text-decoration: underline; }
.sub, .pending { font-size: 12px; color: var(--el-text-color-secondary); }
.pending { color: var(--el-color-warning-dark-2); }
.batch-list .el-progress { margin: 6px 0; }
</style>
