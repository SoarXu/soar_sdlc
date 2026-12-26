<template>
  <span class="priority-badge" :class="`priority-badge--${normalized}`" :title="title" :aria-label="title">{{ normalized }}</span>
</template>

<script setup>
import { computed } from 'vue'
import { priorityLabel, priorityLevel } from '../utils/referenceLabels'

const props = defineProps({
  value: {
    type: [String, Number],
    default: ''
  }
})

const normalized = computed(() => priorityLevel(props.value))
const title = computed(() => `等级 ${priorityLabel(props.value)}，1 最高，5 最低`)
</script>
