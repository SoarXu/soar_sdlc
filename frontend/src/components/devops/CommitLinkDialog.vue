<template>
  <el-dialog :model-value="true" title="关联工作项" width="min(630px, 94vw)" top="6vh"
             :close-on-click-modal="false" @close="emit('close')">
    <div class="commit-info">
      <el-tag effect="plain">{{ projectName || '项目 #' + row.project_id }}</el-tag>
      <code>{{ row.commit_sha.slice(0, 8) }}</code>
      <span :title="row.title">{{ row.title }}</span>
    </div>
    <div v-if="row.links?.length" class="links">
      <span>已关联</span>
      <span v-for="item in row.links" :key="item.object_type + item.object_id" class="link">
        <router-link :to="{ name: item.object_type + '-detail', params: { id: item.object_id } }">
          {{ typeLabel(item.object_type) }} #{{ item.object_id }}
        </router-link>
        <el-button v-if="item.review_status === 'unsubmitted'" link type="danger" :disabled="saving" @click="change(item)">移除</el-button>
      </span>
    </div>
    <div class="filters">
      <el-radio-group v-model="type" aria-label="工作项类型" :disabled="saving">
        <el-radio-button v-for="key in ['requirement','task','bug']" :key="key" :value="key">{{ typeLabel(key) }}</el-radio-button>
      </el-radio-group>
      <el-input v-model="keyword" :prefix-icon="Search" :disabled="saving" maxlength="255" clearable
                aria-label="搜索工作项" :placeholder="'搜索' + typeLabel(type) + '编号或标题'" />
    </div>
    <div class="options" :aria-busy="loading">
      <div v-if="loading" class="empty" role="status">正在加载{{ typeLabel(type) }}…</div>
      <div v-else-if="error" class="empty" role="alert">
        {{ error }} <el-button link type="primary" @click="retry">重新加载</el-button>
      </div>
      <div v-else-if="!items.length" class="empty" role="status">
        {{ keyword.trim() ? '未找到匹配的' : '本项目暂无' }}{{ typeLabel(type) }}
      </div>
      <div v-else role="radiogroup" :aria-label="'选择' + typeLabel(type)">
        <label v-for="item in items" :key="item.id" class="option"
               :class="{ selected: selectedId === item.id, linked: isLinked(item.id) }">
          <input v-model="selectedId" type="radio" name="commit-work-item" :value="item.id"
                 :disabled="saving || isLinked(item.id)" />
          <span class="id">#{{ item.id }}</span>
          <span class="title" :title="item.title">{{ item.title }}</span>
          <span class="status">{{ isLinked(item.id) ? '已关联' : item.status_name }}</span>
        </label>
      </div>
    </div>
    <div v-if="total > pageSize" class="pages">
      <span>共 {{ total }} 条</span>
      <el-pagination v-model:current-page="page" size="small" layout="prev, pager, next" :pager-count="5"
                     :page-size="pageSize" :total="total" :disabled="saving || loading" />
    </div>
    <p class="hint">关联后可在提交记录中发起评审。已进入评审的关联将保留。</p>
    <template #footer>
      <el-button :disabled="saving" @click="emit('close')">取消</el-button>
      <el-button type="primary" :disabled="!selection" :loading="saving" @click="change()">确认关联</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { fetchCommitLinkOptions, linkCommitItem, unlinkCommitItem } from '../../api/devops'
import { fetchProjectRequirements, fetchProjectTasks, fetchProjectBugs } from '../../api/projects'
import { showActionError } from '../../utils/actionFeedback'
import { typeLabel } from '../../utils/workbenchViewModel'
import { projectLinkOptions, useCommitLinkOptions } from './useCommitLinkOptions'

const props = defineProps({ row: Object, projectName: String, supportsLinkOptions: Boolean })
const emit = defineEmits(['changed', 'close'])
const loadOptions = props.supportsLinkOptions ? fetchCommitLinkOptions : projectLinkOptions(props.row.project_id, {
  requirement: fetchProjectRequirements, task: fetchProjectTasks, bug: fetchProjectBugs
})
const { type, keyword, page, pageSize, items, total, selectedId, selection, isLinked, loading, error, retry } =
  useCommitLinkOptions(props.row, loadOptions)
const saving = ref(false)
async function change(item) {
  if (saving.value || (!item && !selection.value)) return
  try {
    saving.value = true
    if (item) {
      await ElMessageBox.confirm('确认移除此提交与工作项的关联？', '移除关联')
      await unlinkCommitItem(props.row.id, item)
    } else {
      await linkCommitItem(props.row.id, selection.value)
    }
    ElMessage.success('工作项关联已更新')
    emit('changed')
  } catch (e) {
    if (!['cancel', 'close'].includes(e)) showActionError(e, '更新工作项关联失败')
  } finally { saving.value = false }
}
</script>

<style scoped>
.commit-info, .links, .link, .filters, .pages { display: flex; align-items: center; gap: 10px; }
.commit-info { color: var(--el-text-color-regular); }
.commit-info span:last-child, .title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.links { flex-wrap: wrap; margin-top: 12px; gap: 8px 16px; }
.link { gap: 4px; }
.filters { margin: 18px 0 12px; flex-wrap: wrap; }
.filters .el-input { flex: 1 1 200px; }
.options { max-height: min(360px, 42vh); overflow: auto; border: 1px solid var(--el-border-color); border-radius: 4px; }
.empty { text-align: center; padding: 40px 12px; color: var(--el-text-color-secondary); }
.option {
  display: grid; grid-template-columns: auto minmax(55px, auto) 1fr auto; align-items: center;
  gap: 10px; min-height: 42px; padding: 6px 12px; cursor: pointer;
}
.option + .option { border-top: 1px solid var(--el-border-color-lighter); }
.option:not(.linked):hover { background: var(--el-fill-color-light); }
.option.selected { color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.option.linked { color: var(--el-text-color-placeholder); cursor: not-allowed; }
.option input { accent-color: var(--el-color-primary); margin: 0; cursor: inherit; }
.id { font-variant-numeric: tabular-nums; }
.status, .pages, .hint { color: var(--el-text-color-secondary); font-size: 13px; }
.pages { margin-top: 10px; justify-content: space-between; flex-wrap: wrap; }
.hint { margin: 14px 0 0; line-height: 1.5; }
@media (max-width: 500px) {
  .option { gap: 6px; padding-inline: 8px; }
  .title { white-space: normal; overflow-wrap: anywhere; }
}
</style>
