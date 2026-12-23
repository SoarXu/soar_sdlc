<template>
  <div class="history-scroll">
    <table class="history" :class="{ managed: canReview }" :style="{ '--graph-width': graphWidth + 'px' }" aria-label="Git 提交记录">
      <colgroup>
        <col class="graph-col" />
        <col />
        <col class="actor-col" />
        <col class="links-col" />
        <col class="review-col" />
        <col class="actions-col" />
      </colgroup>
      <thead>
        <tr>
          <th class="graph-heading" scope="col">图</th>
          <th scope="col">提交说明</th>
          <th scope="col" title="合并记录优先显示合并人">提交人</th>
          <th scope="col">关联工作项</th>
          <th scope="col">评审状态</th>
          <th scope="col">操作</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="({ commit: row, identity, isMerge, branch, graph, startRepo }, index) in history.rows" :key="row.id">
          <tr v-if="startRepo" class="repo-row">
            <th :colspan="columns" scope="rowgroup">{{ repoNames.get(row.repository_id) || '未登记仓库' }}</th>
          </tr>
          <tr class="history-row" :class="{ striped: index % 2 }">
            <td class="track">
              <CommitGraphCell :graph="graph" :width="graphWidth" :sha="shortSha(row)" :merge="isMerge"
                               @inspect="emit('inspect', row)" />
            </td>
            <td class="description">
              <div class="subject">
                <span v-if="isMerge" class="merge-label">合并{{ row.merge_info ? ' #' + row.merge_info.number : '' }}</span>
                <span class="ellipsize" :title="row.title || row.message">{{ row.merge_info?.title || row.title || row.message || '无提交说明' }}</span>
              </div>
              <div class="refs">
                <code :title="row.commit_sha">{{ shortSha(row) }}</code>
                <span v-if="row.merge_info" class="branch" :title="row.merge_info.head_branch">{{ row.merge_info.head_branch }}</span>
                <span v-if="row.merge_info" aria-label="合并到">→</span>
                <span v-if="branch" class="branch" :class="{ target: row.merge_info }" :title="branch">{{ branch }}</span>
              </div>
            </td>
            <td :title="actorDetails(row, identity)">
              <div class="actor-name" :aria-label="identity.role + ' ' + identity.name">{{ identity.name }}</div>
              <div class="actor-time">{{ displayTime(row) }}</div>
            </td>
            <td><slot name="links" :row="row" /></td>
            <td><slot name="review" :row="row" /></td>
            <td><div class="row-actions"><slot name="actions" :row="row" /></div></td>
          </tr>
        </template>
        <tr v-if="!commits.length"><td class="empty" :colspan="columns">暂无提交记录</td></tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import CommitGraphCell from './CommitGraphCell.vue'
import { commitHistory } from './commitHistory'

const props = defineProps({ commits: Array, repositories: Array, canReview: Boolean })
const emit = defineEmits(['inspect'])
const history = computed(() => commitHistory(props.commits))
const repoNames = computed(() => new Map(props.repositories.map(r => [r.id, r.name])))
const columns = 6
const graphWidth = computed(() => 36 + 19 * (history.value.lanes - 1))
const shortSha = row => row.short_sha || row.commit_sha.slice(0, 8)

function displayTime(row) {
  return row.committed_at?.slice(5, 16).replace('T', ' ') || ''
}
function actorDetails(row, identity) {
  const lines = [identity.role + ' · ' + identity.name]
  if (row.committer_name && row.committer_name !== identity.name) lines.push('提交人 · ' + row.committer_name)
  if (row.author_name && row.author_name !== identity.name) lines.push('作者 · ' + row.author_name)
  if (row.committed_at) lines.push(row.committed_at.slice(0, 19).replace('T', ' '))
  return lines.join('\n')
}
</script>

<style scoped>
.history-scroll { container-type: inline-size; overflow-x: auto; border-radius: 5px; }
.history {
  width: 100%; min-width: calc(612px + var(--graph-width)); table-layout: fixed; border-spacing: 0;
  color: var(--el-text-color-regular); background: white; text-align: left; font-size: 14px; line-height: 21px;
}
.graph-col { width: var(--graph-width); }
.actor-col { width: 140px; }
.links-col { width: 144px; }
.review-col { width: 106px; }
.actions-col { width: 98px; }
.managed .actions-col { width: 162px; }
th, td { border-bottom: 1px solid #e4ebf4; padding: 9px 11px; }
th { font-weight: 600; color: #485e79; background: #f3f6fa; white-space: nowrap; }
.track { position: relative; padding: 0; }
.graph-heading { text-align: center; padding-inline: 0; }
.repo-row th { padding-block: 6px; background: #edf3fa; font-size: 13px; color: #355477; }
.striped { background: #fafbfd; }
.history-row:is(:hover, :focus-within) { background: #f0f6ff; }
.actor-name { color: var(--el-text-color-primary); font-weight: 500; overflow-wrap: anywhere; }
.refs, .subject, .row-actions { display: flex; align-items: center; gap: 7px; }
.actor-time, .refs { color: #607590; font-size: 12px; margin-top: 3px; line-height: 18px; }
.actor-time, .refs code { white-space: nowrap; font-variant-numeric: tabular-nums; }
.refs code { font-family: Consolas, monospace; }
.branch, .ellipsize { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.branch { color: #486789; }
.target { flex-shrink: 0; max-width: 38%; font-weight: 600; }
.merge-label {
  font-size: 12px; font-weight: 600; line-height: 19px; padding: 0 6px; border-radius: 4px;
  color: #205ca3; background: #e7f0fc; white-space: nowrap;
}
.row-actions { flex-wrap: wrap; gap: 1px 10px; }
.row-actions :deep(.el-button + .el-button) { margin-left: 0; }
.empty { padding: 20px; text-align: center; color: var(--el-text-color-secondary); }
@container (max-width: 1030px) {
  .actor-col { width: 116px; }
  .links-col { width: 115px; }
  .review-col { width: 92px; }
  .managed .actions-col, .actions-col { width: 94px; }
  th, td { padding-inline: 8px; }
  .track { padding: 0; }
}
@container (max-width: 920px) {
  .actor-col { width: 106px; }
  .links-col { width: 105px; }
  .review-col { width: 85px; }
  .managed .actions-col, .actions-col { width: 82px; }
  .refs { gap: 4px; }
}
</style>
