<template>
  <el-dialog :model-value="true" title="提交评审" width="min(560px, 94vw)" append-to-body
             :close-on-click-modal="false" :show-close="!saving" :close-on-press-escape="!saving" @close="emit('close')">
    <el-form label-position="top">
      <el-form-item label="工作项">
        <el-select v-if="targets.length > 1" v-model="targetKey" :disabled="saving">
          <el-option v-for="item in targets" :key="reviewKey(item)" :value="reviewKey(item)"
                     :label="typeLabel(item.object_type) + ' #' + item.object_id" />
        </el-select>
        <strong v-else-if="target">{{ typeLabel(target.object_type) }} #{{ target.object_id }}</strong>
        <span v-else>工作项评审状态已变化，请刷新后重试。</span>
      </el-form-item>
      <el-form-item :label="'本轮评审包含的提交（已选 ' + selected.length + ' / ' + candidates.length + '）'">
        <el-checkbox-group v-model="ids" class="review-choices" :max="100" :disabled="saving">
          <el-checkbox v-for="item in candidates" :key="item.id" :value="item.id">
            <code>{{ item.short_sha || item.commit_sha.slice(0, 8) }}</code> {{ item.title }}
            <span v-if="!item.has_diff" class="no-diff">暂无 Diff</span>
          </el-checkbox>
        </el-checkbox-group>
      </el-form-item>
    </el-form>
    <small v-if="candidates.length > 100">每轮最多可选择 100 条提交。</small>
    <small>提交后按工作流分配评审人。后续推送不会自动加入本轮评审。</small>
    <template #footer>
      <el-button :disabled="saving" @click="emit('close')">取消</el-button>
      <el-button type="primary" :disabled="!selected.length" :loading="saving"
                 @click="emit('submit', target, selected)">确认提交评审</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { typeLabel } from '../../utils/workbenchViewModel'
import { reviewCandidates, reviewKey, selectedCommitIds } from './reviewSubmission'

const props = defineProps({ targets: Array, commits: Array, initialCommitId: Number, saving: Boolean })
const emit = defineEmits(['submit', 'close'])
const targetKey = ref(reviewKey(props.targets[0]))
const target = computed(() => props.targets.find(item => reviewKey(item) === targetKey.value))
const candidates = computed(() => target.value ? reviewCandidates(props.commits, target.value) : [])
const ids = ref([])
const selected = computed(() => selectedCommitIds(candidates.value, ids.value))
watch(targetKey, () => {
  ids.value = props.initialCommitId ? [props.initialCommitId] :
    candidates.value.length <= 100 ? candidates.value.map(item => item.id) : []
}, { immediate: true })
</script>

<style scoped>
.review-choices { display: grid; max-height: min(300px, 42vh); overflow: auto; width: 100%; }
.review-choices :deep(.el-checkbox__label) { white-space: normal; overflow-wrap: anywhere; }
.review-choices :deep(.el-checkbox) { height: auto; min-height: 32px; margin: 0; }
.no-diff { color: var(--el-color-warning); margin-left: 6px; }
small { display: block; color: var(--el-text-color-secondary); line-height: 1.6; }
</style>
