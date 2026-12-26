<template>
  <el-tag v-if="text && text !== '-'" :type="type" :size="size" :title="text" class="project-status">{{ text }}</el-tag>
  <span v-else>-</span>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  item: { type: Object, required: true },
  label: String,
  size: { type: String, default: 'small' }
})

const text = computed(() => props.label ?? props.item.status_name)
const type = computed(() => {
  // 项目集使用固定状态，项目和迭代使用可自定义名称的工作流状态。
  const state = props.item.state_category || props.item.status
  if (state === 'paused') return 'warning'
  if (['start', 'planning', 'terminal', 'closed'].includes(state)) return 'info'
  return 'primary'
})
</script>

<style scoped>
.project-status {
  max-width: 100%;
}

.project-status :deep(.el-tag__content) {
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
