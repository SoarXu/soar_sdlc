<template>
  <div class="project-tab-toolbar">
    <span class="muted">已关联 {{ links.length }} 个仓库 · 关联后推送只登记提交，按需发起评审。</span>
    <div>
      <el-button @click="open('create')">新增仓库</el-button>
      <el-button type="primary" :icon="Download" @click="open('link')">导入已有仓库</el-button>
    </div>
  </div>
  <el-table :data="rows" stripe row-key="id" empty-text="暂无仓库，可从已验证的 Git 平台连接导入">
    <el-table-column label="仓库名称 / 地址" min-width="200">
      <template #default="{ row }">
        <strong class="repo-name">{{ repositoryIdentity(row).name }}</strong>
        <div class="sub repo-url" :title="row.repository_url">{{ row.repository_url || '未填写地址' }}</div>
      </template>
    </el-table-column>
    <el-table-column label="所有者" min-width="94" show-overflow-tooltip>
      <template #default="{ row }">{{ repositoryIdentity(row).owner }}</template>
    </el-table-column>
    <el-table-column label="所属项目" min-width="100" show-overflow-tooltip>
      <template #default="{ row }">
        <router-link v-if="row.link" :to="{name: 'project-detail', params: {id: row.link.project_id}}">{{ row.link.project_name }}</router-link>
        <span v-else class="muted">未关联</span>
      </template>
    </el-table-column>
    <el-table-column label="Git 平台 / ID" width="118">
      <template #default="{ row }">{{ providerName(row.provider) }} {{ row.external_project_id ? '#' + row.external_project_id : '' }}
        <div class="sub">{{ row.default_branch || '—' }}</div>
      </template>
    </el-table-column>
    <el-table-column label="创建人 / 关联人" min-width="122">
      <template #default="{ row }">
        <span v-if="row.link">{{ row.link.creator_name }} · {{ row.link.remote_created ? '创建' : '关联' }}</span>
        <span v-else>—</span>
        <div class="sub">{{ row.link?.git_username }}</div>
      </template>
    </el-table-column>
    <el-table-column label="接入状态" min-width="132">
      <template #default="{ row }">
        <el-tag v-if="row.link" :type="!row.link.enabled ? 'info' : row.link.last_event_at ? 'success' : 'warning'">
          {{ !row.link.enabled ? '已停用' : row.link.last_event_at ? '已收到事件' : '等待事件' }}
        </el-tag>
        <span v-else class="muted">已登记</span>
        <div class="sub" v-if="row.link?.last_event_at">{{ fmt(row.link.last_event_at) }}</div>
      </template>
    </el-table-column>
    <el-table-column label="操作" width="200" fixed="right">
      <template #default="{ row }">
        <template v-if="!row.link && admin">
          <el-button v-if="supportsOAuth(row.provider)" link type="primary" @click="open('link', row)">关联项目</el-button>
          <el-button link type="primary" @click="emit('edit', row)">编辑</el-button>
          <el-button link type="danger" @click="emit('remove', row)">删除</el-button>
        </template>
        <template v-if="row.link">
          <el-button link type="primary" @click="open('hook', row)">Webhook</el-button>
          <el-button v-if="row.link.can_manage" link type="primary" :disabled="!row.link.enabled" @click="open('sync', row)">同步提交</el-button>
          <el-button v-if="row.link.can_manage" link type="primary" :disabled="!row.link.enabled" @click="policyDialog.open(row.link)">合并策略</el-button>
          <el-button v-if="row.link.can_manage" link @click="toggle(row)">{{ row.link.enabled ? '停用' : '启用' }}</el-button>
        </template>
      </template>
    </el-table-column>
  </el-table>
  <MergePolicyDialog ref="policyDialog" @changed="emit('changed')" />
  <el-dialog v-model="visible" :title="title" width="min(540px, 94vw)" :close-on-click-modal="false"
             :show-close="!saving" :close-on-press-escape="!saving" align-center @closed="secret = ''">
    <el-form label-position="top" :disabled="saving" class="access-form" @submit.prevent>
      <template v-if="creating || mode === 'link'">
        <el-alert v-if="!connections.length" type="warning" :closable="false" title="请在「我的 Git 账号」绑定对应的 Gitea、GitLab 或 GitHub 账号，并确认管理员已验证平台连接" />
        <el-form-item label="Git 平台连接" required>
          <el-select v-model="form.connection_id" @change="changeConnection">
            <el-option v-for="c in connections" :key="c.id" :value="c.id" :label="providerName(c.provider) + ' · ' + c.name + ' · ' + c.authenticated_username" />
          </el-select>
          <small v-if="isGitLab">GitLab 服务账号需要能访问项目。私有项目请先确认服务账号已加入对应群组。</small>
          <small v-if="isGitHub">个人账号和服务账号都需要读取仓库的权限。组织仓库请确认已批准 OAuth 应用。</small>
        </el-form-item>
        <template v-if="creating">
          <el-form-item label="仓库名称" required>
            <el-input v-model.trim="draft.name" maxlength="100" placeholder="例如 order-service" />
          </el-form-item>
          <el-form-item :label="isGitLab ? '群组路径（选填）' : '组织（选填）'">
            <el-input v-model.trim="draft.organization" :maxlength="isGitLab ? 148 : isGitHub ? 39 : 40" :placeholder="'留空则创建到连接账号 ' + account + ' 下'" />
            <small v-if="isGitLab">填写完整路径，例如 team/qa。请确认你有权在此群组创建项目。</small>
            <small v-if="isGitHub">填写组织登录名，例如 factory，省略仓库名和斜杠。</small>
          </el-form-item>
          <el-form-item label="仓库描述">
            <el-input v-model.trim="draft.description" maxlength="255" placeholder="选填" />
          </el-form-item>
          <el-checkbox v-model="draft.private">私有仓库</el-checkbox>
          <span v-if="!draft.private" class="sub">将创建公开仓库</span>
        </template>
        <el-form-item v-else label="远端仓库" required>
          <div class="remote">
            <el-select v-model="form.remote_id" filterable :loading="loading" placeholder="按仓库名称、所有者或地址搜索" no-data-text="本页没有可选仓库">
              <el-option v-for="r in remote" :key="r.id" :value="r.id" :disabled="r.archived" class="remote-option"
                         :label="r.identity.name + ' · ' + (r.repository_url || r.full_name)">
                <div class="remote-title"><strong>{{ r.identity.name }}</strong><span>{{ r.identity.owner }}</span></div>
                <div class="sub" :title="r.repository_url">{{ r.repository_url || r.full_name }}</div>
              </el-option>
            </el-select>
            <el-button-group v-if="page > 1 || remote.length === 50">
              <el-button :disabled="loading || page <= 1" @click="browse(page - 1)">上一页</el-button>
              <el-button :disabled="loading || remote.length < 50" @click="browse(page + 1)">下一页</el-button>
            </el-button-group>
          </div>
        </el-form-item>
        <el-form-item label="SDLC 项目" required>
          <el-select v-model="form.project_id" filterable placeholder="选择仓库归属项目">
            <el-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name" />
          </el-select>
        </el-form-item>
        <section v-if="admin" class="hook-config" aria-label="Webhook 配置">
          <div class="hook-title">
            <el-checkbox v-model="install">关联时在 {{ platformLabel }} 安装 Webhook</el-checkbox>
            <el-button link type="primary" :aria-expanded="advanced" @click="advanced = !advanced">
              {{ advanced ? '收起设置' : '高级设置' }}
              <el-icon><ArrowDown :class="{ expanded: advanced }" /></el-icon>
            </el-button>
          </div>
          <div class="hook-note">
            {{ secret ? '系统将加密保存您指定的密钥。' : '系统自动生成密钥并加密保存。' }}
            {{ install ? '接收推送和合并请求事件。' : '本次只关联项目，可稍后安装。' }}
          </div>
          <div v-if="install && !advanced" class="hook-note endpoint">回调根地址　{{ callback }}</div>
          <small v-if="needsPublicHook">GitHub.com 无法向本机地址投递。可先只关联项目，或勾选安装并在高级设置中填写公网 HTTPS 地址。</small>
          <div v-if="advanced" class="advanced">
            <el-form-item v-if="install" :label="platformLabel + ' 可访问的 SDLC 根地址'" required>
              <el-input v-model.trim="callback" maxlength="600" placeholder="https://sdlc.example.com" />
              <small>远端服务需要能向此地址投递。跨主机或容器请填写可访问的 HTTPS 地址。</small>
            </el-form-item>
            <el-form-item label="仓库 Webhook 密钥（可选）">
              <el-input v-model.trim="secret" type="password" show-password maxlength="512" autocomplete="new-password"
                        placeholder="留空自动生成，已有密钥可直接粘贴" />
              <div class="secret-tools">
                <el-button link type="primary" @click="generate">自动生成密钥</el-button>
                <el-button v-if="secret" link type="primary" @click="copySecret">复制密钥</el-button>
                <el-button v-if="secret" link @click="secret = ''">清空</el-button>
              </div>
              <small>自定义密钥至少 8 个字符。手动配置时，请在保存前复制密钥，保存后无法查看。</small>
            </el-form-item>
          </div>
        </section>
        <div class="access-hint">关联后，项目成员可查看此仓库的提交记录。</div>
      </template>
      <template v-else-if="mode === 'sync'">
        <el-form-item label="分支"><el-input v-model.trim="branch" placeholder="main" /></el-form-item>
        <el-form-item label="历史页码"><el-input-number v-model="syncPage" :min="1" :max="10000" /></el-form-item>
        <el-alert title="每页最多同步 20 条提交及差异。不会触发构建或评审，也不会恢复已清除的记录。" type="info" :closable="false" />
      </template>
      <template v-else-if="selected?.link">
        <el-alert v-if="installationError" type="warning" title="项目已关联，Webhook 安装未确认"
                  :description="installationError" :closable="false" show-icon class="hook-error" />
        <el-form-item label="Git 服务可访问的 SDLC 根地址">
          <el-input v-model.trim="callback" :disabled="!admin || selected.link.installed" />
        </el-form-item>
        <el-form-item label="Webhook 地址"><code>{{ callback.replace(/\/+$/, '') + selected.link.webhook_path }}</code></el-form-item>
        <p v-if="!selected.link.installed && isGitHub">自动安装需要仓库管理权限。手动配置时选 application/json，勾选 Pushes 和 Pull requests，在 Secret 填写相同密钥。</p>
        <p v-else-if="!selected.link.installed && isGitLab">自动安装需要 GitLab Maintainer 或更高权限。手动配置时选择 Push events 和 Merge request events，在 Secret Token 中填写相同密钥。</p>
        <p v-else-if="!selected.link.installed">安装时自动使用已保存的密钥。手动配置时，请在 Gitea 选择 JSON，勾选推送与合并请求，并填写相同的密钥。</p>
        <el-alert v-else :title="'已安装 Webhook，请在 ' + platformLabel + ' 查看投递日志'" type="success" :closable="false" />
        <p class="muted">最近收到事件 {{ fmt(selected.link.last_event_at) }} · 最近同步 {{ fmt(selected.link.last_sync_at) }}</p>
        <el-button v-if="admin" link type="primary" @click="rotate">更换密钥</el-button>
        <div class="project-tab-toolbar event-title">
          <strong>最近投递</strong>
          <el-button link type="primary" @click="refreshEvents">刷新</el-button>
        </div>
        <el-table :data="events" size="small" max-height="225" empty-text="暂未收到事件">
          <el-table-column label="事件" width="125">
            <template #default="{row}">#{{ row.id }} {{ row.event }}</template>
          </el-table-column>
          <el-table-column label="投递时间" width="144">
            <template #default="{row}">{{ fmt(row.create_time) }}</template>
          </el-table-column>
          <el-table-column label="处理状态">
            <template #default="{row}">
              {{ row.status === 'success' ? '已处理 ' + row.accepted + ' 条' : row.status === 'pending' ? '待处理' : row.last_error }}
              <el-button v-if="selected.link.can_manage && selected.link.enabled && row.status === 'failed'" link type="primary"
                         :disabled="saving" @click="retry(row)">重试</el-button>
            </template>
          </el-table-column>
        </el-table>
      </template>
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">关闭</el-button>
      <el-button v-if="mode !== 'hook' || (admin && !selected?.link?.installed && selected?.link?.enabled)" type="primary"
                 :loading="saving" :disabled="loading" @click="save">{{ saveLabel }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowDown, Download } from '@element-plus/icons-vue'
import MergePolicyDialog from './MergePolicyDialog.vue'
import { fetchProjects } from '../../api/projects'
import { repositoryEvents, retryEvent, configureRepository, createRemoteRepository, connectRepository, discoverRepositories, installRepositoryHook, syncRepository } from '../../api/devops'
import { generateWebhookSecret, linkPayload } from '../../utils/repositoryWebhook'
import { showActionError } from '../../utils/actionFeedback'
import { repositoryIdentity } from './repositoryIdentity'
import { githubNeedsPublicWebhook, supportsOAuth } from '../../utils/gitPlatforms'

const policyDialog = ref(null)
const props = defineProps({ repositories: Array, platforms: Array, links: Array, admin: Boolean, providerName: Function })
const emit = defineEmits(['changed', 'edit', 'remove'])
const rows = computed(() => props.repositories.map(r => ({ ...r, link: props.links.find(l => l.repository_id === r.id) })))
const mode = ref('link')
const selected = ref(null)
const title = computed(() => ({ create: '新增仓库', link: selected.value ? '关联项目' : '导入已有仓库', sync: '同步提交', hook: 'Webhook 设置' }[mode.value]))
const visible = ref(false)
const saving = ref(false)
const loading = ref(false)
const projects = ref([])
const remote = ref([])
const form = reactive({})
const creating = computed(() => mode.value === 'create')
const connections = computed(() => props.platforms.filter(p => supportsOAuth(p.provider) && p.enabled &&
  p.verified && p.connection_status === 'connected' && (!selected.value?.provider || selected.value.provider === p.provider)))
const connection = computed(() => connections.value.find(c => c.id === form.connection_id))
const account = computed(() => connection.value?.authenticated_username || '')
const provider = computed(() => selected.value?.provider || selected.value?.link?.provider || connection.value?.provider)
const isGitLab = computed(() => provider.value === 'gitlab')
const isGitHub = computed(() => provider.value === 'github')
const platformLabel = computed(() => provider.value ? props.providerName(provider.value) : 'Git 平台')
const draft = reactive({})
const branch = ref('')
const callback = ref('')
const needsPublicHook = computed(() => githubNeedsPublicWebhook(
  selected.value?.link ? props.platforms.find(p => p.id === selected.value.link.connection_id) : connection.value,
  callback.value))
const secret = ref('')
const install = ref(true)
const advanced = ref(false)
const installationError = ref('')
const saveLabel = computed(() => {
  if (creating.value) return '创建并关联'
  if (mode.value === 'link') return install.value ? '关联并安装' : '确认关联'
  if (mode.value === 'sync') return '开始同步'
  return installationError.value ? '重试安装' : '安装 Webhook'
})
function generate() {
  secret.value = generateWebhookSecret()
}
async function copySecret() {
  try {
    await navigator.clipboard.writeText(secret.value)
    ElMessage.success('已复制密钥')
  } catch {
    ElMessage.warning('浏览器未允许复制，请手动复制密钥')
  }
}
const page = ref(1)
const syncPage = ref(1)
const events = ref([])
async function refreshEvents() {
  const id = selected.value.id
  try {
    const { data } = await repositoryEvents(id)
    if (selected.value?.id === id) events.value = data
  } catch (e) { showActionError(e, '读取投递记录失败') }
}
async function retry(row) {
  const id = selected.value.id
  try {
    await ElMessageBox.confirm('确认重新处理此事件？匹配的流水线可能自动执行。', '重试投递')
    saving.value = true
    await retryEvent(id, row.id)
    ElMessage.success('已安排重试')
    await refreshEvents()
  } catch (e) { if (!['cancel','close'].includes(e)) showActionError(e, '重试失败') }
  finally { saving.value = false }
}
const fmt = val => val ? val.slice(0, 16).replace('T', ' ') : '暂无'
let request = 0
function changeConnection() {
  if (needsPublicHook.value) install.value = false
  if (creating.value) draft.organization = ''
  else if (form.connection_id) browse(1)
}
async function browse(num) {
  const id = ++request
  loading.value = true
  page.value = num
  remote.value = []
  form.remote_id = undefined
  try {
    const { data } = await discoverRepositories(form.connection_id, num)
    if (request !== id) return
    remote.value = data.map(r => ({ ...r, identity: repositoryIdentity(r) }))
    form.remote_id = data.find(r => String(r.id) === selected.value?.external_project_id)?.id
  } catch (error) { showActionError(error, '获取远端仓库失败') }
  finally { if (request === id) loading.value = false }
}
async function open(action, row = null) {
  mode.value = action
  installationError.value = ''
  secret.value = ''
  install.value = props.admin
  advanced.value = false
  selected.value = row
  callback.value = row?.link?.callback_base_url || window.location.origin
  branch.value = row?.default_branch || 'main'
  syncPage.value = 1
  visible.value = true
  if (action === 'hook') {
    events.value = []
    return refreshEvents()
  }
  if (action !== 'link' && !creating.value) return
  Object.assign(draft, { name: '', organization: '', description: '', private: true })
  Object.assign(form, { repository_id: row?.id, remote_id: undefined, project_id: undefined,
    connection_id: connections.value[0]?.id })
  changeConnection()
  try { projects.value = (await fetchProjects()).data }
  catch (error) { showActionError(error, '加载项目失败') }
}
async function perform(fn) {
  if (saving.value) return
  saving.value = true
  try {
    const keepOpen = await fn()
    if (!keepOpen) visible.value = false
    emit('changed')
  } catch (e) {
    if (!['cancel', 'close'].includes(e)) showActionError(e, '操作失败')
  } finally { saving.value = false }
}
function toggle(row) {
  perform(async () => {
    const enabled = !row.link.enabled
    await ElMessageBox.confirm((enabled ? '启用' : '停用') + '后将' + (enabled ? '恢复' : '暂停') + '此仓库的事件接收和自动任务。', row.name)
    await configureRepository(row.id, { enabled })
  })
}
function rotate() {
  perform(async () => {
    const { value } = await ElMessageBox.prompt('保存后请立即在 ' + platformLabel.value + ' 更新相同密钥。', '更换 Webhook 密钥',
      { inputType: 'password', inputValidator: v => v?.trim().length >= 8 || '至少 8 个字符' })
    await configureRepository(selected.value.id, { webhook_secret: value.trim() })
  })
}
function save() {
  if (needsPublicHook.value && (mode.value === 'hook' || (install.value && (creating.value || mode.value === 'link')))) {
    advanced.value = true
    return ElMessage.warning('请填写 GitHub.com 可访问的公网 HTTPS 回调根地址')
  }
  if (creating.value || mode.value === 'link') {
    if (!form.project_id || !form.connection_id) return ElMessage.warning('请选择平台连接和项目')
    if (!creating.value && !form.remote_id) return ElMessage.warning('请选择远端仓库')
    const validName = /^[A-Za-z0-9_-][A-Za-z0-9_.-]*$/
    if (creating.value && !validName.test(draft.name)) return ElMessage.warning('仓库名称可用字母、数字、下划线、短横线和点，不能以点开头')
    if (creating.value && draft.organization) {
      if (isGitHub.value && !/^[A-Za-z0-9_-]{1,39}$/.test(draft.organization)) return ElMessage.warning('请填写 GitHub 组织登录名')
      const groups = isGitLab.value ? draft.organization.split('/') : [draft.organization]
      if (!groups.every(part => validName.test(part))) return ElMessage.warning('请填写有效的组织名称或群组路径')
    }
    if (secret.value && secret.value.length < 8) {
      advanced.value = true
      return ElMessage.warning('自定义密钥至少 8 个字符，也可留空由系统自动生成')
    }
    if (install.value && !callback.value) {
      advanced.value = true
      return ElMessage.warning('请填写 ' + platformLabel.value + ' 可访问的 SDLC 根地址')
    }
  }
  perform(async () => {
    if (creating.value || mode.value === 'link') {
      const payload = linkPayload(form, secret.value, install.value, callback.value)
      const { data } = creating.value ? await createRemoteRepository({ ...payload, ...draft }) : await connectRepository(payload)
      secret.value = ''
      if (data.installation_error) {
        selected.value = { id: data.repository_id, name: data.full_name, link: data }
        mode.value = 'hook'
        callback.value = data.callback_base_url || callback.value
        installationError.value = data.installation_error
        events.value = []
        return true
      }
      ElMessage.success(data.installed ? '项目已关联，Webhook 已安装' : '已关联项目，可稍后安装 Webhook')
    } else if (mode.value === 'sync') {
      const { data } = await syncRepository(selected.value.id, { branch: branch.value, page: syncPage.value })
      ElMessage.success('已同步 ' + data.count + ' 条提交')
    } else {
      await ElMessageBox.confirm('将向 ' + platformLabel.value + ' 仓库 ' + selected.value.name + ' 添加推送及合并请求回调，请确认地址可达。', '安装 Webhook')
      await installRepositoryHook(selected.value.id, { base_url: callback.value })
      ElMessage.success('已安装 Webhook')
    }
  })
}
</script>
<style scoped>
.access-form { max-height: 68vh; overflow-y: auto; padding: 1px 5px 1px 1px; }
.hook-config { padding: 10px 14px 13px; background: var(--el-fill-color-light); border-radius: 6px; }
.hook-title, .secret-tools { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
.hook-title { justify-content: space-between; }
.hook-title .el-checkbox { margin: 0; }
.hook-title .el-icon { margin-left: 4px; }
.expanded { transform: rotate(180deg); }
.hook-note, .access-hint { font-size: 13px; color: var(--el-text-color-regular); line-height: 1.6; }
.endpoint { overflow-wrap: anywhere; }
.advanced { margin-top: 12px; }
.advanced .el-form-item:last-child { margin-bottom: 0; }
.advanced small { display: block; margin-top: 5px; }
.secret-tools { margin-top: 5px; }
.access-hint { margin-top: 10px; }
.hook-error { margin-bottom: 15px; }
.event-title { margin-top: 16px; }
.muted, .sub, small { color: var(--el-text-color-secondary); font-size: 13px; line-height: 1.6; }
.sub { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 12px; }
.repo-name { overflow-wrap: anywhere; }
.repo-url { white-space: normal; word-break: normal; overflow-wrap: anywhere; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; }
.remote { display: flex; width: 100%; gap: 8px; }
.remote .el-button-group { flex-shrink: 0; }
.remote-option { height: auto; padding-block: 6px; line-height: 20px; }
.remote-title { display: flex; justify-content: space-between; gap: 12px; }
.remote-title strong, .remote-title span { overflow: hidden; text-overflow: ellipsis; }
.remote-title span { color: var(--el-text-color-secondary); font-size: 12px; }
code { overflow-wrap: anywhere; color: var(--el-color-primary); line-height: 1.65; }
p { line-height: 1.65; }
a { color: var(--el-color-primary); text-decoration: none; }
</style>
