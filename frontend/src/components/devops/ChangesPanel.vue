<template>
  <el-empty v-if="!links.length" description="请先在仓库管理中关联项目和 Gitea 仓库">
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
          <span v-if="!row.links.length">—</span>
        </template>
      </el-table-column>
      <el-table-column label="分支保护" width="102">
        <template #default="{row}"><el-tag :type="row.protected ? 'success' : 'info'">{{ row.protected ? '已保护' : '未保护' }}</el-tag></template>
      </el-table-column>
    </el-table>
    <div v-if="!isPull" class="paging">
      <el-button :disabled="page === 1 || loading" @click="page--; load()">上一页</el-button>
      <span>第 {{ page }} 页</span><el-button :disabled="rows.length < 50 || loading" @click="page++; load()">下一页</el-button>
    </div>
    <el-table v-else v-loading="loading" :data="rows" stripe row-key="id" empty-text="暂无合并请求，请同步或接入 Gitea 推送">
      <el-table-column label="合并请求" min-width="196">
        <template #default="{row}">
          <a :href="row.url" target="_blank" rel="noopener noreferrer">#{{ row.number }} {{ row.title }}</a>
          <div class="meta">{{ row.head_branch }} → {{ row.target_branch }} · <code>{{ row.head_sha.slice(0, 8) }}</code></div>
          <router-link v-for="i in row.links" :key="i.object_type + i.object_id" :to="itemRoute(i)">{{ typeLabel(i.object_type) }} #{{ i.object_id }} </router-link>
          <span v-if="!row.links.length" class="meta">请在 PR 标题或提交中填写工作项编号</span>
        </template>
      </el-table-column>
      <el-table-column label="评审 / 构建" min-width="140">
        <template #default="{row}">
          <div>{{ row.gate.review_passed ? '评审通过' : row.gate.reviews.includes('rejected') ? '已驳回' : '评审未通过或未完成' }}</div>
          <span v-if="row.state === 'merged'" class="meta">打包 {{ row.package_error || runStates[row.package_status] || '未执行' }}</span>
          <span v-else-if="!row.gate.configured" class="meta">未设置验证流水线</span>
          <span v-else class="meta">{{ row.gate.build_passed ? '构建通过' : '构建 ' + buildText(row.gate.build_status) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="合并检查" min-width="113">
        <template #default="{ row }">
          <el-tag :type="row.gate.ready || row.state === 'merged' ? 'success' : row.state === 'closed' ? 'info' : 'warning'">
            {{ row.state === 'merged' ? '已合并' : row.state === 'closed' ? '已关闭' : row.gate.ready ? '检查通过' : '未通过' }}
          </el-tag>
          <div class="meta">{{ row.last_error || row.gate.run_error || (row.state === 'open' && !row.mergeable ? '远端暂不可合并' : '') }}</div>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="171" fixed="right">
        <template #default="{ row }">
          <router-link :to="{name:'devops',query:{module:'git',tab:'commits',commitId:row.commit_ids.at(-1)}}">Diff</router-link>
          <el-button v-if="row.state === 'merged' && current?.enabled && current.can_manage && row.merge_sha &&
                           ['failure', 'aborted', 'unstable', 'not_built', 'error'].includes(row.package_status)"
                     link type="primary" :disabled="busy" @click="act(row,'package')">重新打包</el-button>
          <template v-if="row.state === 'open' && current?.enabled">
            <el-button link type="primary" :disabled="!row.links.length || busy || row.gate.review_passed" @click="act(row,'submit')">提审</el-button>
            <el-button v-if="current.can_manage" link type="primary" :disabled="busy || !row.gate.configured" @click="act(row,'retry')">重新验证</el-button>
          </template>
        </template>
      </el-table-column>
    </el-table>
    <p v-if="isPull" class="meta">检查结果基于当前提交。最终合并由 Gitea 的分支保护规则控制。</p>
    <el-dialog v-model="visible" :title="isPull ? '新建合并请求' : '新建分支'" width="min(510px, 94vw)" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-form-item :label="isPull ? '源分支' : '新分支名称'" required><el-input v-model.trim="name" placeholder="feature/TASK-30" /></el-form-item>
        <el-form-item :label="isPull ? '目标分支' : '基准分支'" required><el-input v-model.trim="target" /></el-form-item>
        <el-form-item v-if="isPull" label="标题" required><el-input v-model.trim="title" placeholder="例如 TASK-30 修复订单金额计算" /></el-form-item>
        <el-form-item v-if="isPull" label="说明"><el-input v-model="body" type="textarea" :rows="3" /></el-form-item>
      </el-form>
      <small>将在远端 {{ current?.full_name }} 中创建{{ isPull ? '合并请求，可能触发已启用的验证任务' : '分支' }}。</small>
      <template #footer><el-button @click="visible=false">取消</el-button><el-button type="primary" :loading="busy" @click="create">确认创建</el-button></template>
    </el-dialog>
  </template>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh } from '@element-plus/icons-vue'
import { fetchBranches, fetchPulls, createBranch, createPull, syncPulls, pullAction } from '../../api/delivery'
import { typeLabel } from '../../utils/workbenchViewModel'
import { runStates } from '../../utils/delivery'
import { showActionError } from '../../utils/actionFeedback'

const props = defineProps({ mode: String, links: Array, repositories: Array })
const emit = defineEmits(['changed'])
const route = useRoute()
const isPull = computed(() => props.mode === 'pulls')
const rid = ref(Number(route.query.repositoryId) || undefined)
const current = computed(() => props.links.find(l => l.repository_id === rid.value))
const page = ref(1)
const loading = ref(false)
const busy = ref(false)
const visible = ref(false)
const rows = ref([])
const error = ref('')
const name = ref('')
const title = ref('')
const body = ref('')
const target = ref('')
const itemRoute = item => ({ name: item.object_type + '-detail', params: { id: item.object_id } })
const buildText = state => ({ pending: '待触发', dispatching: '发送中', queued: '排队中', running: '运行中',
  unknown: '待核对', failure: '失败', error: '异常', success: '结果不匹配', aborted: '已中止', not_built: '未运行', unstable: '不稳定' }[state] || state)
let request = 0
async function load() {
  const id = ++request
  rows.value = []
  error.value = ''
  if (!current.value) return
  loading.value = true
  try {
    const { data } = await (isPull.value ? fetchPulls(rid.value) : fetchBranches(rid.value, page.value))
    if (request === id) rows.value = data
  } catch (e) { if (request === id) error.value = e.apiMessage || '读取仓库数据失败' }
  finally { if (request === id) loading.value = false }
}
watch(current, () => {
  if (!current.value && props.links.length) { rid.value = props.links[0].repository_id; return }
  page.value = 1
  load()
}, { immediate: true })
watch(() => props.links, links => { if (!current.value) rid.value = links[0]?.repository_id })
function open() {
  name.value = title.value = body.value = ''
  target.value = props.repositories.find(r => r.id === rid.value)?.default_branch || 'main'
  visible.value = true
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
    ElMessage.success('已在 Gitea 中创建')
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
    const messages = { submit: '将本次代码变更交给关联工作项的评审人，自动合并产生的提交无需重复评审。', retry: '将使用当前提交重新触发验证 Job。',
      package: '将使用实际合并提交重新执行打包任务。' }
    await ElMessageBox.confirm(messages[action], '#' + row.number + ' · ' + sha.slice(0, 8))
    await pullAction(row.id, action, sha)
    ElMessage.success({ submit: '已提交评审', retry: '已安排验证', package: '已安排打包' }[action])
  })
}
</script>

<style scoped>
.controls, .paging { display: flex; align-items: center; gap: 10px; margin: 14px 0; flex-wrap: wrap; }
.controls .el-button, .paging .el-button { margin: 0; }
.paging { justify-content: flex-end; font-size: 13px; }
.meta { color: var(--el-text-color-secondary); font-size: 12px; overflow-wrap: anywhere; }
a { color: var(--el-color-primary); text-decoration: none; margin-right: 10px; }
a:hover { text-decoration: underline; }
</style>
