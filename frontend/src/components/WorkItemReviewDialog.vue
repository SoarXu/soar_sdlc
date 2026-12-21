<template>
  <el-dialog :model-value="visible" :title="'代码评审 · ' + typeLabel(objectType) + ' #' + objectId"
             width="min(920px, 94vw)" top="6vh" append-to-body @update:model-value="emit('update:visible', $event)">
    <div v-loading="loading" class="work-item-review-dialog">
      <template v-if="context?.commits?.length > 1">
        <p class="review-scope">本轮共 {{ context.commits.length }} 次提交，评审结果将应用到本轮全部提交。</p>
        <el-select v-model="selectedCommitId" :disabled="fetchingDiff" aria-label="本轮提交" class="review-commits">
          <el-option
            v-for="commit in context.commits"
            :key="commit.id"
            :value="commit.id"
            :label="`${commit.short_sha || commit.commit_sha.slice(0, 8)}  ${commit.title || ''}`"
          />
        </el-select>
      </template>
      <div v-else-if="selectedDiff?.commit_sha" class="review-scope">
        <code :title="selectedDiff.commit_sha">{{ selectedDiff.short_sha || selectedDiff.commit_sha.slice(0, 8) }}</code>
        {{ selectedDiff.title }}
      </div>
      <CommitDiffViewer
        v-if="selectedDiff?.diff_text?.trim() || selectedDiff?.diff_json"
        :diff-text="selectedDiff.diff_text || ''"
        :diff-json="selectedDiff.diff_json"
      />
      <el-empty v-else-if="!loading && selectedCommitId" description="未找到 Git Diff 片段" :image-size="80">
        <el-button v-if="selectedDiff.repository_id || context.commit?.repository_id"
                   :loading="fetchingDiff" @click="reloadDiff">重新获取 Diff</el-button>
      </el-empty>
      <el-empty v-else-if="!loading" description="本轮未包含 Git 提交" :image-size="80" />
      <el-form label-position="top" class="work-item-review-decision-form">
        <el-form-item label="不通过理由" required>
          <el-input v-model="remark" type="textarea" :rows="3" maxlength="1000" show-word-limit placeholder="代码评审不通过时必填" />
        </el-form-item>
      </el-form>
    </div>
    <template #footer>
      <el-button @click="emit('update:visible', false)">取消</el-button>
      <el-button v-if="rejectAction" :type="buttonType(rejectAction)" :disabled="fetchingDiff" :loading="deciding === 'reject'" @click="decide(rejectAction)">
        {{ rejectAction.action_name }}
      </el-button>
      <el-button v-if="approveAction" :type="buttonType(approveAction)" :disabled="fetchingDiff" :loading="deciding === 'approve'" @click="decide(approveAction)">
        {{ approveAction.action_name }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { decideWorkItemReview, fetchCommitDiff, fetchDevopsCommit, fetchWorkItemReviewContext } from '../api/devops'
import { fetchWorkflowTransitions } from '../api/workflowRuntime'
import { showActionError } from '../utils/actionFeedback'
import { typeLabel } from '../utils/workbenchViewModel'
import CommitDiffViewer from './CommitDiffViewer.vue'

const props = defineProps({
  visible: { type: Boolean, default: false },
  objectType: { type: String, required: true },
  objectId: { type: Number, required: true },
  initialCommitId: Number
})
const emit = defineEmits(['update:visible', 'decided', 'stale'])
const loading = ref(false)
const deciding = ref('')
const context = ref(null)
const fetchingDiff = ref(false)
const selectedCommitId = ref(null)
const selectedDiff = computed(() => context.value?.commits?.find((item) => item.id === selectedCommitId.value) ?? context.value)
const remark = ref('')
const reviewActions = ref([])
const approveAction = computed(() => reviewActions.value.find((action) => action.action_key === 'approve_review'))
const rejectAction = computed(() => reviewActions.value.find((action) => action.action_key === 'reject_review'))

watch(() => [props.visible, props.objectType, props.objectId], async ([visible], previous, onCleanup) => {
  if (!visible || !props.objectType || !props.objectId) return
  let cancelled = false
  onCleanup(() => { cancelled = true })
  loading.value = true
  fetchingDiff.value = false
  context.value = null
  selectedCommitId.value = null
  remark.value = ''
  reviewActions.value = []
  try {
    const [contextResponse, transitionsResponse] = await Promise.all([
      fetchWorkItemReviewContext(props.objectType, props.objectId),
      fetchWorkflowTransitions(props.objectType, props.objectId)
    ])
    if (cancelled) return
    context.value = contextResponse.data
    const commits = context.value.commits || []
    selectedCommitId.value = commits.find(commit => commit.id === props.initialCommitId)?.id
      ?? context.value.commit?.id ?? commits.at(-1)?.id
    reviewActions.value = transitionsResponse.data || []
  } catch (error) {
    if (cancelled) return
    context.value = null
    showActionError(error, '加载评审信息失败')
    emit('update:visible', false)
  } finally {
    if (!cancelled) loading.value = false
  }
}, { immediate: true })

async function reloadDiff() {
  if (fetchingDiff.value || deciding.value) return
  const current = context.value
  const commit = selectedDiff.value
  const id = selectedCommitId.value
  fetchingDiff.value = true
  try {
    await fetchCommitDiff(id)
    const { data } = await fetchDevopsCommit(id)
    if (context.value !== current || !props.visible) return
    commit.diff_text = data.diff_text
    commit.diff_json = data.diff_json
    if (!data.has_diff) ElMessage.info('该提交暂未返回代码差异')
  } catch (error) {
    if (context.value === current && props.visible) showActionError(error, '获取代码差异失败')
  } finally {
    if (context.value === current) fetchingDiff.value = false
  }
}

function buttonType(action) {
  return action?.button_type || action?.ui_config?.button_type || 'primary'
}

async function decide(action) {
  if (deciding.value || !context.value?.review_round?.id) return
  const decision = action.action_key === 'approve_review' ? 'approve' : 'reject'
  const value = remark.value.trim()
  if (decision === 'reject' && !value) {
    ElMessage.warning('请填写不通过理由')
    return
  }
  deciding.value = decision
  try {
    const { data } = await decideWorkItemReview(context.value.review_round.id, {
      decision,
      expected_commit_id: context.value.review_round.latest_commit_id,
      remark: decision === 'reject' ? value : null
    })
    ElMessage.success(decision === 'approve' ? '代码评审已通过' : '代码评审未通过')
    emit('update:visible', false)
    emit('decided', data)
  } catch (error) {
    if (error.response?.status === 409) {
      emit('update:visible', false)
      emit('stale')
    }
    showActionError(error, '代码评审失败')
  } finally {
    deciding.value = ''
  }
}
</script>

<style scoped>
.review-scope { margin: 0 0 10px; color: var(--el-text-color-regular); overflow-wrap: anywhere; }
.review-scope code { margin-right: 8px; color: var(--el-color-primary); }
.review-commits { margin-bottom: 12px; }
.work-item-review-decision-form { margin-top: 16px; }
</style>
