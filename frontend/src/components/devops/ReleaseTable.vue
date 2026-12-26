<template>
  <el-table :data="rows" stripe row-key="id" empty-text="暂无发布版本">
    <el-table-column type="expand">
      <template #default="{row}">
        <div class="detail">
          <div>版本 #{{ row.id }} · {{ user(row.created_by) }} 创建于 {{ dateTime(row.create_time) }}</div>
          <div v-if="row.artifacts?.length">制品数量 {{ row.artifacts.length }}</div>
          <div v-for="item in (row.artifacts || [row])" :key="item.artifact">制品 {{ item.artifact }} · SHA-256 <code>{{ item.digest }}</code></div>
          <div>提交 <code>{{ row.commit_sha }}</code></div>
          <div v-if="row.component_name">业务组件　{{ row.component_name }}</div>
          <div v-if="row.notes">发布说明　{{ row.notes }}</div>
          <div v-if="row.evidence">测试部署 #{{ row.evidence.deployment_id }} · {{ row.evidence.case_count }} 项通过 · {{ user(row.evidence.confirmed_by) }} 确认</div>
          <div v-if="row.decision_by">审批人 {{ user(row.decision_by) }} · {{ dateTime(row.decision_at) }} · {{ row.decision_remark || '无审批意见' }}</div>
          <div>
            <a :href="row.artifact_url" target="_blank" rel="noopener noreferrer">查看主制品</a> ·
            <router-link :to="{name:'devops',query:{module:'jenkins', tab:'builds',commitId:row.commit_id}}">构建记录</router-link>
          </div>
        </div>
      </template>
    </el-table-column>
    <el-table-column label="版本 / 仓库" min-width="155" show-overflow-tooltip>
      <template #default="{row}">
        <strong>{{ row.version }}</strong>
        <div class="muted">{{ data.repositories[row.repository_id] }}</div>
      </template>
    </el-table-column>
    <el-table-column label="制品 / 提交" min-width="145" show-overflow-tooltip>
      <template #default="{row}">
        {{ row.artifacts?.length > 1 ? row.artifacts.length + ' 个制品' : row.artifact }}
        <div><router-link :to="{name:'devops',query:{module:'git',tab:'commits',commitId:row.commit_id}}">
          <code>{{ row.commit_sha.slice(0, 8) }}</code>
        </router-link></div>
      </template>
    </el-table-column>
    <el-table-column label="测试单 / 迭代" min-width="115">
      <template #default="{row}">
        <router-link v-if="row.evidence" :to="{name:'test-run-detail',params:{id:row.evidence.test_run_id}}">
          {{ testNames.get(row.evidence.test_run_id) || '测试单 #' + row.evidence.test_run_id }}
        </router-link>
        <span v-else class="muted">待关联</span>
        <div v-if="row.iteration_id"><router-link :to="{name:'iteration-detail',params:{id:row.iteration_id}}">
          {{ data.iterations.find(i => i.id === row.iteration_id)?.name || '迭代 #' + row.iteration_id }}
        </router-link></div>
      </template>
    </el-table-column>
    <el-table-column label="发布状态" min-width="135">
      <template #default="{row}">
        <el-tag :type="tagType(row.status)">{{ releaseStates[row.status] }}</el-tag>
        <div v-if="row.submitted_by" class="muted">申请人 {{ user(row.submitted_by) }}</div>
        <div v-if="row.status === 'rejected'" class="muted">{{ row.decision_remark }}</div>
      </template>
    </el-table-column>
    <el-table-column label="操作" :width="data.can_manage || data.can_test ? 256 : 90" fixed="right">
      <template #default="{row}">
        <div class="buttons">
          <el-button v-for="action in releaseActions(data, row)" :key="action" link type="primary" @click="emit('open', action, row)">
            {{ action === 'evidence' && row.evidence ? '重新关联' : actionNames[action] }}
          </el-button>
          <el-button link type="primary" @click="emit('deployments', row.id)">记录</el-button>
        </div>
      </template>
    </el-table-column>
  </el-table>
</template>

<script setup>
import { computed } from 'vue'
import { actionNames, dateTime, releaseActions, releaseStates, tagType } from '../../utils/delivery'

const props = defineProps({ data: Object, releaseId: Number })
const emit = defineEmits(['open', 'deployments'])
const rows = computed(() => props.data.releases.filter(r => !props.releaseId || r.id === props.releaseId))
const testNames = computed(() => new Map(props.data.test_runs.map(run => [run.id, run.name])))
const user = id => props.data.users[id] || '#' + id
</script>

<style scoped>
.detail { display: grid; gap: 6px; padding: 12px 30px; overflow-wrap: anywhere; }
.buttons { display: flex; gap: 12px; flex-wrap: wrap; }
.buttons .el-button { margin: 0; }
</style>
