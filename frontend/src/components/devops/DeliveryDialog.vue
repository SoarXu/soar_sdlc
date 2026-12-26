<template>
  <el-dialog :model-value="true" :title="actionNames[action]" width="min(565px, 94vw)"
             :close-on-click-modal="false" :show-close="!saving" :close-on-press-escape="!saving" @close="emit('close')">
    <el-form label-position="top" @submit.prevent>
      <div v-if="row" class="summary">
        <strong>{{ row.version || row.snapshot.version }}</strong>
        <span>{{ row.artifact || row.snapshot.environment }}</span>
        <code>SHA-256 {{ row.digest || row.snapshot.digest }}</code>
        <span v-if="row.evidence">测试单 #{{ row.evidence.test_run_id }} · {{ row.evidence.case_count }} 个用例通过</span>
        <span v-if="row.notes">{{ row.notes }}</span>
      </div>
      <template v-if="action === 'environment'">
        <el-form-item label="环境名称" required>
          <el-input v-model.trim="form.name" placeholder="例如 qa-01" maxlength="100" />
        </el-form-item>
        <el-form-item label="用途" required>
          <el-radio-group v-model="form.kind">
            <el-radio-button v-for="(label, key) in kinds" :key="key" :value="key">{{ label }}</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="部署专用 Job" required>
          <el-select v-model="form.job_id" filterable placeholder="选择手动触发的独立 Job" no-data-text="请先在 Jenkins 中关联独立的手动 Job">
            <el-option v-for="j in data.jobs" :key="j.id" :value="j.id" :label="data.repositories[j.repository_id] + ' / ' + j.name" />
          </el-select>
        </el-form-item>
        <p>请确认 Job 只部署到所选环境，且已定义 ARTIFACT_URL、ARTIFACT_SHA256、SDLC_ENVIRONMENT、SDLC_DEPLOYMENT_ID 四个字符串参数。绑定后只能从交付模块发起部署。</p>
      </template>
      <template v-else-if="action === 'release'">
        <el-form-item label="版本号" required>
          <el-input v-model.trim="form.version" placeholder="例如 v1.2.0" maxlength="100" />
        </el-form-item>
        <el-form-item label="成功构建的归档制品" required>
          <el-select v-model="form.indices" multiple filterable placeholder="选择一个或多个已核对提交的制品" no-data-text="暂无可用制品，请检查 Jenkins 构建和归档配置">
            <el-option v-for="(f, index) in data.artifacts" :key="index" :value="index"
                       :label="f.job_name + ' #' + f.build_number + ' · ' + f.artifact" />
          </el-select>
          <code v-if="files.length">{{ files[0].commit_sha }}</code>
        </el-form-item>
        <el-form-item label="关联迭代">
          <el-select v-model="form.iteration_id" clearable filterable placeholder="可选，关联后需要同迭代测试单">
            <el-option v-for="i in data.iterations" :key="i.id" :value="i.id" :label="i.name" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="data.components?.length" label="业务组件">
          <el-select v-model="form.component_id" clearable filterable placeholder="可选，记录此版本对应的业务组件">
            <el-option v-for="c in data.components" :key="c.id" :value="c.id" :label="c.name" />
          </el-select>
        </el-form-item>
        <el-form-item label="发布说明"><el-input v-model="form.notes" type="textarea" :rows="3" maxlength="5000" /></el-form-item>
        <p>保存时从 Jenkins 读取制品并计算 SHA-256。大文件可能需要较长时间。</p>
      </template>
      <template v-else-if="action === 'evidence'">
        <el-form-item label="已完成的测试单" required>
          <el-select v-model="form.test_run_id" filterable placeholder="选择测试部署后执行的测试单" no-data-text="暂无匹配的已完成测试单">
            <el-option v-for="run in tests" :key="run.id" :value="run.id" :label="'#' + run.id + ' ' + run.name" />
          </el-select>
        </el-form-item>
        <p>全部用例需在最近一次成功的测试部署后执行并通过。{{ hasProduction(data, row) ? '重新关联会清除当前审批结果。' : '关联成功后，本次测试交付完成。' }}</p>
        <router-link :to="{ name: 'tests', query: { tab: 'runs' } }">查看测试单</router-link>
      </template>
      <template v-else-if="action === 'submit'">
        <p>确认申请将此版本发布至生产环境，提交后由另一位项目负责人或系统管理员审批。</p>
      </template>
      <template v-else-if="action === 'decision'">
        <el-form-item label="审批决定" required>
          <el-radio-group v-model="form.decision">
            <el-radio value="approve">批准</el-radio><el-radio value="reject">驳回</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="审批意见" :required="form.decision === 'reject'">
          <el-input v-model.trim="form.remark" type="textarea" maxlength="1000" />
        </el-form-item>
      </template>
      <template v-else-if="action === 'deploy'">
        <el-form-item label="目标环境" required>
          <el-select v-model="form.environment_id" placeholder="选择要部署的环境">
            <el-option v-for="e in targets" :key="e.id" :value="e.id" :label="kinds[e.kind] + ' · ' + e.name" />
          </el-select>
        </el-form-item>
        <el-alert v-if="target" :title="'将通过 Jenkins 部署到' + kinds[target.kind] + '环境 ' + target.name"
                  :type="target.kind === 'production' ? 'warning' : 'info'" show-icon :closable="false" />
        <p v-if="target?.kind === 'test' && row.evidence">重新部署成功后需重新执行测试并关联测试单。</p>
        <p v-if="hasProduction(data, row) && !targets.some(e => e.kind === 'production')">生产部署需先通过测试验证和发布审批，并配置可用的生产环境。</p>
      </template>
      <template v-else>
        <el-alert v-if="action === 'rollback'" type="warning" show-icon :closable="false"
                  :title="'将 ' + row.snapshot.environment + ' 回滚至上次成功部署的 ' + previous?.snapshot.version" />
        <template v-else>
          <p>请在 Jenkins 核对部署 #{{ row.id }} 的执行情况。系统会比对构建参数、制品摘要和环境。</p>
          <el-form-item label="实际构建编号" :required="!form.confirmed_not_started">
            <el-input-number v-model="form.build_number" :disabled="form.confirmed_not_started" :min="1" :precision="0" />
          </el-form-item>
          <el-checkbox v-model="form.confirmed_not_started">已核实远端从未执行，此次解除环境锁</el-checkbox>
        </template>
        <el-form-item :label="action === 'rollback' ? '回滚原因' : '核对依据'" required>
          <el-input v-model.trim="form.reason" type="textarea" maxlength="1000" />
        </el-form-item>
      </template>
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="emit('close')">取消</el-button>
      <el-button :type="danger ? 'danger' : 'primary'" :disabled="!valid" :loading="saving" @click="save">
        确认{{ actionNames[action] }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { createEnvironment, createRelease, reconcileDeployment, releaseAction, rollbackDeployment } from '../../api/delivery'
import { actionNames, hasProduction, kinds, targetEnvironments } from '../../utils/delivery'
import { showActionError } from '../../utils/actionFeedback'

const props = defineProps({ action: String, row: Object, data: Object })
const emit = defineEmits(['close', 'saved'])
const saving = ref(false)
const form = reactive({ kind: 'test', confirmed_not_started: false, reason: '', remark: '', notes: '', indices: [] })
const files = computed(() => (form.indices || []).map(index => props.data.artifacts[index]).filter(Boolean))
const tests = computed(() => props.data.test_runs.filter(t =>
  t.status === 'finished' && (!props.row.iteration_id || t.iteration_id === props.row.iteration_id)))
const targets = computed(() => props.action === 'deploy' ? targetEnvironments(props.data, props.row) : [])
const target = computed(() => targets.value.find(e => e.id === form.environment_id))
const previous = computed(() => props.data.deployments.find(d => d.id === props.row.previous_id))
const danger = computed(() => props.action === 'rollback' || target.value?.kind === 'production' || form.confirmed_not_started)
const valid = computed(() => ({
  environment: form.job_id && form.name,
  release: files.value.length > 0 && form.version,
  evidence: form.test_run_id,
  submit: true,
  decision: form.decision && (form.decision !== 'reject' || form.remark),
  deploy: target.value,
  rollback: form.reason,
  reconcile: form.reason && (form.confirmed_not_started || form.build_number)
})[props.action])

async function save() {
  if (saving.value || !valid.value) return
  const { row, action, data } = props
  const project_id = data.project.id
  saving.value = true
  try {
    if (action === 'environment') {
      await createEnvironment({ project_id, name: form.name, job_id: form.job_id, kind: form.kind })
    } else if (action === 'release') {
      await createRelease({ project_id, version: form.version,
        artifacts: files.value.map(file => ({ build_id: file.build_id, artifact: file.artifact })), notes: form.notes,
        iteration_id: form.iteration_id || null, component_id: form.component_id || null })
    } else if (action === 'rollback') {
      await rollbackDeployment(row.id, form.reason)
    } else if (action === 'reconcile') {
      await reconcileDeployment(row.id, { build_number: form.confirmed_not_started ? null : form.build_number,
        reason: form.reason, confirmed_not_started: form.confirmed_not_started })
    } else {
      const payload = { decision: { decision: form.decision, remark: form.remark }, deploy: { environment_id: form.environment_id },
        evidence: { test_run_id: form.test_run_id }, submit: null }
      await releaseAction(row.id, action, payload[action])
    }
    ElMessage.success(['rollback', 'deploy'].includes(action) ? '请求已提交，可在部署记录中查看执行结果' : '已保存')
    emit('saved', action)
  } catch (e) { showActionError(e, actionNames[action] + '失败') }
  finally { saving.value = false }
}
</script>

<style scoped>
.summary { display: grid; gap: 6px; margin: 0 0 18px; padding: 14px; background: #f3f7fc; border-radius: 6px; overflow-wrap: anywhere; }
.summary strong { font-size: 17px; }
code, p { font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; color: var(--el-text-color-regular); }
.el-checkbox { margin-bottom: 14px; }
</style>
