<template>
  <span v-if="execution.test_run_id" class="test-run-history-source">（测试单：<del v-if="execution.test_run_deleted">{{ sourceName }}</del><span v-else>{{ sourceName }}</span>）</span>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({ execution: { type: Object, required: true } })
const sourceName = computed(() => props.execution.test_run_name || `#${props.execution.test_run_id}`)
</script>

<style scoped>
.test-run-history-source { overflow-wrap: anywhere; }
.test-run-history-source del { color: var(--el-text-color-secondary); }
</style>
