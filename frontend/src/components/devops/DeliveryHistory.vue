<template>
  <el-table :data="records" row-key="id" stripe empty-text="暂无部署记录">
    <el-table-column type="expand">
      <template #default="{row}">
        <div class="detail">
          <div>部署人 {{ user(row.requested_by) }} · 完成时间 {{ dateTime(row.finished_at) }}</div>
          <div>制品 SHA-256 <code>{{ row.snapshot.digest }}</code></div>
          <div v-if="row.snapshot.evidence">测试单 #{{ row.snapshot.evidence.test_run_id }} · 通过 {{ row.snapshot.evidence.case_count }} 项</div>
          <div v-if="row.snapshot.approval">审批人 {{ user(row.snapshot.approval) }}</div>
          <div v-if="row.previous_id">上一部署 #{{ row.previous_id }}</div>
          <div v-if="row.reason">原因 {{ row.reason }}</div>
        </div>
      </template>
    </el-table-column>
    <el-table-column label="环境 / 操作" min-width="125">
      <template #default="{row}">
        <strong>{{ row.snapshot.environment }}</strong>
        <div class="muted">#{{ row.id }} · {{ row.action === 'rollback' ? '回滚' : '部署' }}</div>
      </template>
    </el-table-column>
    <el-table-column label="版本" min-width="102">
      <template #default="{row}">
        <el-button link type="primary" @click="emit('version', row.release_id)">{{ row.snapshot.version }}</el-button>
      </template>
    </el-table-column>
    <el-table-column label="Jenkins 任务" min-width="150" show-overflow-tooltip>
      <template #default="{row}">
        <a v-if="row.build_url" :href="row.build_url" target="_blank" rel="noopener noreferrer">{{ row.job_name }} #{{ row.build_number }}</a>
        <span v-else>{{ row.job_name }} {{ row.queue_id ? '· 队列 #' + row.queue_id : '' }}</span>
      </template>
    </el-table-column>
    <el-table-column v-if="records.some(r => r.snapshot.services?.length)" label="服务地址" min-width="210">
      <template #default="{row}">
        <div v-for="service in row.snapshot.services" :key="service.name">
          <a :href="service.url" target="_blank" rel="noopener noreferrer" :title="service.url">
            {{ service.name }} · {{ service.url.split(':').pop().replace('/', '') }}
          </a>
        </div>
        <span v-if="!row.snapshot.services?.length" class="muted">—</span>
      </template>
    </el-table-column>
    <el-table-column label="结果" min-width="138">
      <template #default="{row}">
        <el-tag :type="tagType(row.status)">{{ runStates[row.status] || row.status }}</el-tag>
        <div v-if="row.last_error" class="problem">{{ row.last_error }}</div>
      </template>
    </el-table-column>
    <el-table-column label="请求时间" width="166">
      <template #default="{row}">{{ dateTime(row.create_time) }}</template>
    </el-table-column>
    <el-table-column v-if="data.can_manage" label="操作" width="100" fixed="right">
      <template #default="{row}">
        <el-button v-if="canRollback(data, row)" type="danger" link @click="emit('open','rollback',row)">回滚</el-button>
        <el-button v-else-if="data.can_admin && (row.status === 'unknown' || row.status === 'dispatching')" link type="primary"
                   @click="emit('open','reconcile',row)">核对结果</el-button>
        <span v-else class="muted">—</span>
      </template>
    </el-table-column>
  </el-table>
  <el-collapse v-if="data.audit.length" class="actions">
    <el-collapse-item title="项目操作日志">
      <el-table :data="data.audit" size="small" max-height="390">
        <el-table-column label="时间" width="165"><template #default="{row}">{{ dateTime(row.create_time) }}</template></el-table-column>
        <el-table-column label="操作人" width="130"><template #default="{row}">{{ user(row.actor_id) }}</template></el-table-column>
        <el-table-column label="操作" min-width="140">
          <template #default="{row}">{{ actionLabel(row.action) }}</template>
        </el-table-column>
        <el-table-column label="记录" min-width="230">
          <template #default="{row}">{{ summary(row.details) }}</template>
        </el-table-column>
      </el-table>
    </el-collapse-item>
  </el-collapse>
</template>

<script setup>
import { computed } from 'vue'
import { canRollback, dateTime, runStates, tagType } from '../../utils/delivery'

const props = defineProps({ data: Object, releaseId: Number })
const emit = defineEmits(['version', 'open'])
const records = computed(() => props.data.deployments.filter(d => !props.releaseId || props.releaseId === d.release_id))
const user = id => id ? props.data.users[id] || '#' + id : '系统'
const actions = {
  'repository.retry': '重试投递', 'commit.link': '关联工作项', 'commit.unlink': '移除工作项关联',
  'repository.link': '接入仓库', 'repository.configure': '更新接入', 'repository.sync': '同步提交',
  'repository.install_hook': '安装 Webhook', 'review.submit': '提交评审', 'branch.create': '创建分支',
  'pipeline.configure': '配置流水线', 'pull.sync': '同步合并请求', 'pull.create': '创建合并请求',
  'pull.package': '重新打包', 'pull.submit': '合并请求提审', 'pull.retry': '重新验证', 'environment.create': '新增环境',
  'environment.configure': '更新环境', 'release.create': '创建版本', 'release.verify': '关联测试单',
  'release.pending': '申请发布', 'release.approved': '批准发布', 'release.rejected': '驳回发布',
  'deployment.deploy': '发起部署', 'deployment.rollback': '发起回滚', 'deployment.reconcile': '核对部署'
}
function actionLabel(action) {
  return actions[action] || (action.startsWith('deployment.') ? '部署' + (runStates[action.split('.')[1]] || action) : action)
}
function summary(d) {
  return [d.commit_id && '提交 #' + d.commit_id, d.event_id && '投递 #' + d.event_id,
    d.object_id && ({task: '任务', requirement: '需求', bug: '缺陷'}[d.object_type] || '工作项') + ' #' + d.object_id, d.name, d.new_branch_name, d.target_branch, d.environment, d.version,
    d.release_id && '版本 #' + d.release_id, d.deployment_id && '部署 #' + d.deployment_id,
    d.number && 'PR #' + d.number, d.review_id && '评审 #' + d.review_id, d.test_run_id && '测试单 #' + d.test_run_id,
    d.job_id && 'Job #' + d.job_id, d.environment_id && '环境 #' + d.environment_id, d.branch,
    d.count != null && d.count + ' 条', d.reason, d.remark, d.enabled == null ? '' : d.enabled ? '已启用' : '已停用'
  ].filter(Boolean).join(' · ') || '—'
}
</script>

<style scoped>
.detail { display: grid; gap: 6px; padding: 12px 30px; overflow-wrap: anywhere; }
.actions { margin-top: 24px; }
.problem { color: var(--el-color-danger); font-size: 12px; line-height: 1.5; }
</style>
