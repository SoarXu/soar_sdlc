<template>
  <el-select :model-value="row.node_id" :placeholder="nodes.length ? '选择测试环境' : '未配置测试环境'" :disabled="!nodes.length" aria-label="测试环境" filterable
             @update:model-value="setNode(row, $event)">
    <el-option v-if="row.node_id && !current" :value="row.node_id" label="环境已移除" disabled />
    <el-option v-for="n in nodes" :key="n.id" :value="n.id" :disabled="!n.online"
               :label="n.name + (n.online ? '' : '（不可用）')">
      <span>{{ n.name }}{{ n.online ? '' : '（不可用）' }}</span>
      <span class="hint">{{ n.target }}</span>
    </el-option>
  </el-select>
  <el-select v-model="row.account_id" :disabled="!current?.online" clearable :value-on-clear="null"
             aria-label="测试账号" :placeholder="!current ? '选择测试账号' : current.target === loginTarget ? '沿用旧版登录配置' : '不登录'">
    <el-option v-if="row.account_id && !available.some(a => a.id === row.account_id)" :value="row.account_id" label="账号已移除" disabled />
    <el-option v-for="a in available" :key="a.id" :value="a.id" :label="a.name" />
  </el-select>
</template>

<script setup>
import { computed } from 'vue'
import { setNode } from '../utils/agentExecution'
const props = defineProps({ row: Object, nodes: Array, accounts: Array, loginTarget: String })
const current = computed(() => props.nodes.find(n => n.id === props.row.node_id))
const available = computed(() => props.accounts.filter(a => a.node_id === props.row.node_id))
</script>

<style scoped>
.hint { margin-left: 14px; font-size: 12px; color: var(--el-text-color-secondary); }
</style>
