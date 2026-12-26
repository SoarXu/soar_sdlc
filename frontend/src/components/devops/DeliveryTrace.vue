<template>
  <div class="trace-filter">
    <el-input v-model.trim="search" placeholder="搜索提交、分支或 SHA" clearable maxlength="150" :prefix-icon="Search"
              style="width: min(320px, 100%)" @keyup.enter="apply" @clear="apply" />
    <el-button @click="apply">搜索</el-button>
    <el-tag v-if="objectId" closable @close="emit('clearItem')">{{ names[objectType] }} #{{ objectId }}</el-tag>
    <span class="muted">共 {{ data.trace_total }} 次提交</span>
  </div>
  <el-table row-key="id" :data="data.trace" stripe empty-text="没有匹配的提交记录">
    <el-table-column label="提交 / 分支" min-width="185" show-overflow-tooltip>
      <template #default="{row}">
        <router-link :to="{name: 'devops', query: {module: 'git', tab: 'commits', commitId: row.id}}">
          <code>{{ row.commit_sha.slice(0, 8) }}</code> {{ row.title }}
        </router-link>
        <div class="muted">{{ data.repositories[row.repository_id] }} · {{ row.branch_name || '—' }}</div>
      </template>
    </el-table-column>
    <el-table-column label="工作项 / 评审" min-width="150">
      <template #default="{row}">
        <div v-for="item in row.links" :key="item.object_type + item.object_id">
          <router-link :to="{name: item.object_type + '-detail', params: {id: item.object_id}}">
            {{ names[item.object_type] }} #{{ item.object_id }}
          </router-link>
          <span class="muted"> · {{ reviews[item.review_status] || '未送审' }}</span>
        </div>
        <span v-if="!row.links.length" class="muted">{{ row.review_status === 'not_required' ? '合并提交 · 无需评审' : '未关联' }}</span>
      </template>
    </el-table-column>
    <el-table-column label="合并请求" min-width="110">
      <template #default="{row}">
        <div v-for="p in row.pulls" :key="p.id">
          <router-link :title="p.title" :to="{name: 'devops', query: {module: 'git', tab: 'pulls', repositoryId: row.repository_id, pullId: p.id}}">
            #{{ p.number }} {{ states[p.state] || p.state }}
          </router-link>
        </div>
        <span v-if="!row.pulls.length">—</span>
      </template>
    </el-table-column>
    <el-table-column label="构建" width="96">
      <template #default="{row}">
        <router-link v-if="row.build_status" :to="{name:'devops',query:{module:'jenkins', tab:'builds',commitId:row.id}}">
          <el-tag :type="tagType(row.build_status)">{{ buildStatusLabel(row.build_status) }}</el-tag>
        </router-link>
        <span v-else>—</span>
      </template>
    </el-table-column>
    <el-table-column label="版本 / 测试单" min-width="148">
      <template #default="{row}">
        <div v-for="id in row.releases" :key="id">
          <el-button link type="primary" @click="emit('version', id)">{{ versions[id]?.version }}</el-button>
          <router-link v-if="versions[id]?.evidence" :to="{name:'test-run-detail',params:{id:versions[id].evidence.test_run_id}}">
            · 测试单 #{{ versions[id].evidence.test_run_id }}
          </router-link>
          <span v-else class="muted"> · {{ releaseStates[versions[id]?.status] }}</span>
        </div>
        <span v-if="!row.releases.length">—</span>
      </template>
    </el-table-column>
    <el-table-column label="最近部署" min-width="130">
      <template #default="{row}">
        <el-button v-if="latest[row.id]" link type="primary" @click="emit('deployments', latest[row.id].release_id)">
          {{ latest[row.id].snapshot.environment }} · {{ runStates[latest[row.id].status] || latest[row.id].status }}
        </el-button>
        <span v-else>—</span>
      </template>
    </el-table-column>
  </el-table>
  <el-pagination v-if="data.trace_total > 50" :current-page="page" :page-size="50" :total="data.trace_total"
                 layout="prev, pager, next" @current-change="p => emit('search', keyword, p)" />
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { Search } from '@element-plus/icons-vue'
import { buildStatusLabel, releaseStates, runStates, tagType } from '../../utils/delivery'

const props = defineProps({ data: Object, keyword: String, page: Number, objectType: String, objectId: Number })
const emit = defineEmits(['search', 'clearItem', 'version', 'deployments'])
const names = { requirement: '需求', task: '任务', bug: '缺陷' }
const states = { open: '待合并', merged: '已合并', closed: '已关闭' }
const reviews = { unsubmitted: '未送审', pending: '评审中', approved: '已通过', rejected: '已驳回' }
const versions = computed(() => Object.fromEntries(props.data.releases.map(r => [r.id, r])))
const latest = computed(() => Object.fromEntries(props.data.trace.map(row =>
  [row.id, props.data.deployments.find(d => row.releases.includes(d.release_id))])))
const search = ref(props.keyword)
watch(() => props.keyword, value => { search.value = value })
const apply = () => emit('search', search.value, 1)
</script>

<style scoped>
.trace-filter { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin: 0 0 16px; }
.el-pagination { margin-top: 16px; justify-content: flex-end; }
</style>
