<template>
  <el-empty v-if="!links.length" description="请先在仓库管理中关联项目和 Git 仓库">
    <router-link :to="{ name: 'devops', query: { module: 'git', tab: 'repositories' } }">打开仓库管理</router-link>
  </el-empty>
  <template v-else>
    <div class="controls">
      <el-select v-model="rid" aria-label="选择仓库" filterable style="width: 290px">
        <el-option v-for="l in links" :key="l.repository_id" :value="l.repository_id" :label="l.full_name" />
      </el-select>
      <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      <template v-if="current?.can_manage && current.enabled">
        <el-button v-if="isPull" :disabled="busy" @click="sync">同步合并请求</el-button>
        <el-button type="primary" :icon="Plus" @click="open">{{ isPull ? '新建合并请求' : '新建分支' }}</el-button>
      </template>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-table v-if="!isPull" v-loading="loading" :data="rows" stripe row-key="name" empty-text="未找到可用分支">
      <el-table-column label="分支名称" min-width="200" show-overflow-tooltip>
        <template #default="{row}"><strong>{{ row.name }}</strong> <el-tag v-if="row.is_default" size="small">默认</el-tag></template>
      </el-table-column>
      <el-table-column label="最新提交" width="140"><template #default="{row}"><code :title="row.sha">{{ row.sha?.slice(0, 10) }}</code></template></el-table-column>
      <el-table-column label="关联工作项" min-width="160">
        <template #default="{row}">
          <router-link v-for="i in row.links" :key="i.object_type + i.object_id" :to="itemRoute(i)">{{ typeLabel(i.object_type) }} #{{ i.object_id }} </router-link>
          <div v-if="row.state === 'merged'" class="meta">打包 {{ row.package_error || runStates[row.package_status] || '未执行' }}</div>
        </template>
      </el-table-column>
      <el-table-column label="分支保护" width="102">
        <template #default="{row}"><el-tag :type="row.protected ? 'success' : 'info'">{{ row.protected ? '已保护' : '未保护' }}</el-tag></template>
      </el-table-column>
    </el-table>
    <el-table v-if="isPull" v-loading="loading" :data="rows" stripe row-key="id" empty-text="暂无合并请求，请同步或接入仓库 Webhook">
      <el-table-column label="合并请求" min-width="196">
        <template #default="{row}">
          <a :href="row.url" target="_blank" rel="noopener noreferrer">#{{ row.number }} {{ row.title }}</a>
          <div class="meta">{{ row.head_branch }} → {{ row.target_branch }} · <code>{{ row.head_sha.slice(0, 8) }}</code></div>
          <router-link v-for="i in row.links" :key="i.object_type + i.object_id" :to="itemRoute(i)">{{ typeLabel(i.object_type) }} #{{ i.object_id }} </router-link>
          <span v-if="!row.links.length" class="meta">暂无关联工作项</span>
        </template>
      </el-table-column>
      <el-table-column label="评审" min-width="140">
        <template #default="{row}">
          <div>{{ reviewText(row.gate) }}</div>
        </template>
      </el-table-column>
      <el-table-column label="构建" min-width="120">
        <template #default="{row}">
          <span v-if="row.state === 'merged'">{{ row.package_error || runStates[row.package_status] || '未执行' }}</span>
          <span v-else-if="!row.gate.configured">未设置验证流水线</span>
          <span v-else>{{ row.gate.build_passed ? '通过' : buildText(row.gate.build_status) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="合并检查" min-width="113">
        <template #default="{ row }">
          <el-tag :type="resultType(row)">{{ resultLabel(row) }}</el-tag>
          <div class="meta">{{ row.last_error || row.gate.run_error || (row.state === 'open' && !row.mergeable ? '远端暂不可合并' : '') }}</div>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="171" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDiff(row)">Diff</el-button>
          <el-button v-if="row.can_package && current?.enabled && current.can_manage"
                     link type="primary" :disabled="busy" @click="act(row,'package')">{{ row.package_status ? '重新打包' : '执行打包' }}</el-button>
          <template v-if="row.state === 'open' && current?.enabled">
            <el-button v-if="current.can_manage" link type="primary" :disabled="busy || !row.gate.configured" @click="act(row,'retry')">重新验证</el-button>
            <el-button v-if="current.can_manage && row.gate.ready" link type="success" :disabled="busy" @click="act(row,'merge')">允许合并</el-button>
          </template>
        </template>
      </el-table-column>
    </el-table>
    <el-dialog v-model="diffVisible" title="合并请求 · 代码差异" width="min(1120px, 94vw)" class="diff-dialog" destroy-on-close>
      <template v-if="diffRow">
        <strong>#{{ diffRow.number }} {{ diffRow.title }}</strong>
        <p class="meta">{{ diffRow.head_branch }} → {{ diffRow.target_branch }}</p>
        <p v-if="diffLoading">正在获取代码差异…</p>
        <el-alert v-else-if="diffError" :title="diffError" type="error" :closable="false" />
        <CommitDiffViewer v-else-if="diffText" :diff-text="diffText" />
        <el-empty v-else description="此合并请求没有文件差异" />
      </template>
      <template #footer>
        <el-button v-if="diffError" @click="openDiff(diffRow)">重试</el-button>
        <el-button @click="diffVisible = false">关闭</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="showDetails" title="合并检查详情" width="min(780px, 94vw)" destroy-on-close>
      <template v-if="details">
        <strong>#{{ details.number }} {{ details.title }}</strong>
        <p>请求状态　{{ details.state === 'open' ? '已打开' : resultLabel(details) }}　·　远端合并条件　{{ details.mergeable ? '可合并' : '暂不可合并或未确认' }}</p>
        <p>工作项关联　{{ progress(details.gate, 'require_work_item', 'linked') }}　·　代码评审　{{ progress(details.gate, 'require_code_review', 'approved') }}　·　构建验证　{{ buildCheck(details.gate) }}</p>
        <el-table :data="details.gate.commits" max-height="380">
          <el-table-column label="提交" min-width="220">
            <template #default="{ row }">
              <router-link :to="{ name: 'devops', query: { module: 'git', tab: 'commits', commitId: row.id } }">{{ row.sha.slice(0, 8) }}</router-link>
              {{ row.title }}
            </template>
          </el-table-column>
          <el-table-column label="关联工作项及实际评审状态" min-width="205">
            <template #default="{ row }">
              <span v-if="!row.links.length">{{ row.status === 'skipped' ? '纯合并提交，已排除' : '未关联' }}</span>
              <div v-for="ref in row.links" :key="ref.object_type + ref.object_id">
                <router-link :to="itemRoute(ref)">{{ typeLabel(ref.object_type) }} #{{ ref.object_id }}</router-link>
                {{ reviewLabels[ref.status] || '待评审' }}
              </div>
            </template>
          </el-table-column>
        </el-table>
        <p class="meta">按有效提交统计。可在提交记录中管理工作项关联，在代码评审中提审。</p>
      </template>
    </el-dialog>
    <p v-if="isPull" class="meta">检查结果基于当前提交。最终合并受 {{ platform }} 的分支保护规则控制。</p>
    <el-dialog v-model="visible" :title="isPull ? '新建合并请求' : '新建分支'" width="min(510px, 94vw)" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-alert v-if="branchError" type="warning" :closable="false">
          {{ branchError }} <el-button link type="primary" @click="loadBranches">重试</el-button>
        </el-alert>
        <template v-if="isPull">
          <el-form-item label="源分支" required>
            <el-select v-model="name" filterable clearable :disabled="!branches.length"
                       :placeholder="branchesLoading ? '正在加载分支…' : '搜索或选择源分支'">
              <el-option v-for="branch in branches" :key="branch" :value="branch" :disabled="branch === target" />
            </el-select>
          </el-form-item>
          <el-form-item label="目标分支" required>
            <el-select v-model="target" filterable clearable :disabled="!branches.length"
                       :placeholder="branchesLoading ? '正在加载分支…' : '搜索或选择目标分支'">
              <el-option v-for="branch in branches" :key="branch" :value="branch" :disabled="branch === name" />
            </el-select>
          </el-form-item>
        </template>
        <template v-else>
          <el-form-item label="新分支名称" required><el-input v-model.trim="name" placeholder="feature/TASK-30" /></el-form-item>
          <el-form-item label="基准分支" required>
            <el-select v-model="target" filterable :disabled="!branches.length"
                       :placeholder="branchesLoading ? '正在加载分支…' : '搜索或选择基准分支'">
              <el-option v-for="branch in branches" :key="branch" :value="branch" />
            </el-select>
          </el-form-item>
        </template>
        <el-form-item v-if="isPull" label="标题" required><el-input v-model.trim="title" placeholder="例如 TASK-30 修复订单金额计算" /></el-form-item>
        <el-form-item v-if="isPull" label="说明"><el-input v-model="body" type="textarea" :rows="3" /></el-form-item>
      </el-form>
      <small>将在远端 {{ current?.full_name }} 中创建{{ isPull ? '合并请求，可能触发已启用的验证任务' : '分支' }}。</small>
      <template #footer>
        <el-button @click="visible=false">取消</el-button>
        <el-button type="primary" :loading="busy" :disabled="!name || !target || name === target" @click="create">确认创建</el-button>
      </template>
    </el-dialog>
  </template>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh } from '@element-plus/icons-vue'
import { fetchBranches, fetchPulls, fetchPullDiff, createBranch, createPull, syncPulls, pullAction } from '../../api/delivery'
import CommitDiffViewer from '../CommitDiffViewer.vue'
import { typeLabel } from '../../utils/workbenchViewModel'
import { runStates } from '../../utils/delivery'
import { showActionError } from '../../utils/actionFeedback'

const props = defineProps({ mode: String, links: Array, repositories: Array })
const emit = defineEmits(['changed'])
const route = useRoute()
const isPull = computed(() => props.mode === 'pulls')
const rid = ref(Number(route.query.repositoryId) || undefined)
const current = computed(() => props.links.find(l => l.repository_id === rid.value))
const platform = computed(() => ({ gitea: 'Gitea', gitlab: 'GitLab', github: 'GitHub' })[current.value?.provider] || 'Git 平台')
const page = ref(1)
const loading = ref(false)
const busy = ref(false)
const visible = ref(false)
const rows = ref([])
const details = ref(null)
const diffVisible = ref(false)
const diffRow = ref(null)
const diffLoading = ref(false)
const diffText = ref('')
const diffError = ref('')
let diffRequest = 0
watch([rid, isPull], () => { diffVisible.value = false })
async function openDiff(row) {
  const requestId = ++diffRequest
  diffRow.value = row
  diffVisible.value = true
  diffLoading.value = true
  diffText.value = ''
  diffError.value = ''
  try {
    const { data } = await fetchPullDiff(row.id)
    if (requestId === diffRequest) diffText.value = data.diff_text
  } catch (e) {
    if (requestId === diffRequest) diffError.value = e.apiMessage || '获取合并请求差异失败'
  } finally {
    if (requestId === diffRequest) diffLoading.value = false
  }
}
const showDetails = computed({ get: () => !!details.value, set: value => { if (!value) details.value = null } })
const reviewLabels = { approved: '已通过', rejected: '已驳回', open: '评审中', unsubmitted: '未提审' }
function progress(gate, flag, field) {
  if (!gate.policy[flag]) return '未启用'
  return gate.total ? gate[field] + '/' + gate.total : '无需检查'
}
function buildCheck(gate) {
  if (!gate.policy.require_build) return '未启用'
  if (!gate.configured) return '无匹配流水线'
  return gate.build_passed ? '通过' : buildText(gate.build_status)
}
function resultLabel(row) {
  if (row.state !== 'open') return row.state === 'merged' ? '已合并' : '已关闭'
  return row.gate.ready ? '检查通过' : row.gate.state === 'failure' ? '未通过' :
    row.gate.state === 'checking' ? '检查中' : '待完成'
}
function resultType(row) {
  if (row.state === 'closed') return 'info'
  if (row.state === 'merged' || row.gate.ready) return 'success'
  return row.gate.state === 'failure' ? 'danger' : 'warning'
}
const error = ref('')
const name = ref('')
const title = ref('')
const body = ref('')
const target = ref('')
const itemRoute = item => ({ name: item.object_type + '-detail', params: { id: item.object_id } })
const buildText = state => ({ pending: '待触发', dispatching: '发送中', queued: '排队中', running: '运行中',
  unknown: '待核对', failure: '失败', error: '异常', success: '结果不匹配', aborted: '已中止', not_built: '未运行', unstable: '不稳定' }[state] || state)
function reviewText(gate) {
  if (!gate.policy.require_code_review) return '未启用'
  return gate.review_passed ? '评审通过' : gate.reviews.includes('rejected') ? '已驳回' : '评审未通过或未完成'
}
let request = 0
let refreshTimer
async function load(background = false) {
  const id = ++request
  if (!background) {
    rows.value = []
    error.value = ''
    loading.value = true
  }
  if (!current.value) {
    loading.value = false
    return
  }
  try {
    const { data } = await (isPull.value ? fetchPulls(rid.value) : fetchBranches(rid.value, page.value))
    if (request === id) rows.value = data
  } catch (e) { if (request === id && !background) error.value = e.apiMessage || '读取仓库数据失败' }
  finally { if (request === id && !background) loading.value = false }
}
watch(current, () => {
  if (!current.value && props.links.length) { rid.value = props.links[0].repository_id; return }
  page.value = 1
  load()
}, { immediate: true })
watch(() => props.links, links => { if (!current.value) rid.value = links[0]?.repository_id })
const branches = ref([])
const branchesLoading = ref(false)
const branchError = ref('')
let branchRequest = 0
watch(rid, () => { visible.value = false })
watch(visible, shown => { if (!shown) branchRequest++ })
onMounted(() => {
  if (isPull.value) refreshTimer = window.setInterval(() => {
    if (!document.hidden && !visible.value && !loading.value) load(true)
  }, 5000)
})
onUnmounted(() => {
  if (refreshTimer) window.clearInterval(refreshTimer)
})
async function loadBranches() {
  const id = ++branchRequest
  const repositoryId = rid.value
  branches.value = []
  branchError.value = ''
  branchesLoading.value = true
  if (isPull.value) name.value = ''
  target.value = ''
  try {
    const names = new Set()
    let defaultBranch = ''
    for (let p = 1; ; p++) {
      const { data } = await fetchBranches(repositoryId, p)
      if (id !== branchRequest) return
      const previousSize = names.size
      for (const branch of data) {
        names.add(branch.name)
        if (branch.is_default) defaultBranch = branch.name
      }
      if (data.length < 50 || names.size === previousSize) break
    }
    branches.value = [...names]
    target.value = defaultBranch
    if (isPull.value && names.size < 2) branchError.value = '创建合并请求至少需要两个分支'
    else if (!names.size) branchError.value = '当前仓库暂无可用的基准分支'
  } catch (e) {
    if (id === branchRequest) branchError.value = e.apiMessage || '加载分支失败'
  } finally {
    if (id === branchRequest) branchesLoading.value = false
  }
}
function open() {
  name.value = title.value = body.value = ''
  visible.value = true
  loadBranches()
}
async function perform(fn) {
  if (busy.value) return
  busy.value = true
  try {
    await fn()
    visible.value = false
    emit('changed')
    await load()
  } catch (e) { if (!['cancel', 'close'].includes(e)) showActionError(e, '操作失败') }
  finally { busy.value = false }
}
function create() {
  if (!name.value || !target.value || (isPull.value && !title.value)) return ElMessage.warning('请填写必填信息')
  perform(async () => {
    if (isPull.value) await createPull(rid.value, { head: name.value, base: target.value, title: title.value, body: body.value })
    else await createBranch(rid.value, { name: name.value, source: target.value })
    ElMessage.success('已在 ' + platform.value + ' 中创建')
  })
}
function sync() {
  perform(async () => {
    const { data } = await syncPulls(rid.value, 1)
    ElMessage.success('已同步最近 ' + data.count + ' 个合并请求')
  })
}
function act(row, action) {
  perform(async () => {
    const sha = action === 'package' ? row.merge_sha : row.head_sha
    const messages = { retry: '将使用当前提交重新触发验证 Job。',
      merge: '检查已通过，将在 ' + platform.value + ' 执行合并。合并后会按流水线规则触发后续构建。',
      package: '将使用实际合并提交执行打包任务。' }
    await ElMessageBox.confirm(messages[action], '#' + row.number + ' · ' + sha.slice(0, 8))
    await pullAction(row.id, action, sha)
    ElMessage.success({ retry: '已安排验证', merge: '合并成功', package: '已安排打包' }[action])
  })
}
</script>

<style scoped>
.check-result { cursor: pointer; }
.controls, .paging { display: flex; align-items: center; gap: 10px; margin: 14px 0; flex-wrap: wrap; }
.controls .el-button, .paging .el-button { margin: 0; }
.paging { justify-content: flex-end; font-size: 13px; }
.meta { color: var(--el-text-color-secondary); font-size: 12px; overflow-wrap: anywhere; }
a { color: var(--el-color-primary); text-decoration: none; margin-right: 10px; }
a:hover { text-decoration: underline; }
</style>
