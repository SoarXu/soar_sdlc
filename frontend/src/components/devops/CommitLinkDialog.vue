<template>
  <el-dialog :model-value="true" title="关联工作项" width="min(485px, 94vw)" @close="emit('close')">
    <p><code>{{ row.commit_sha.slice(0, 8) }}</code> {{ row.title }}</p>
    <div v-for="item in row.links" :key="item.object_type + item.object_id" class="link">
      <router-link :to="{ name: item.object_type + '-detail', params: { id: item.object_id } }">
        {{ typeLabel(item.object_type) }} #{{ item.object_id }}
      </router-link>
      <el-button v-if="item.review_status === 'unsubmitted'" link type="danger" :disabled="saving" @click="change(item)">移除</el-button>
    </div>
    <el-form label-position="top" @submit.prevent>
      <el-form-item label="工作项类型">
        <el-radio-group v-model="type">
          <el-radio-button v-for="key in ['requirement','task','bug']" :key="key" :value="key">{{ typeLabel(key) }}</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="本项目的工作项编号" required>
        <el-input-number v-model="itemId" :min="1" :precision="0" :controls="false" placeholder="输入数字编号" />
      </el-form-item>
    </el-form>
    <span>保存后可在提交记录中发起评审。已进入评审的关联会作为历史保留。</span>
    <template #footer>
      <el-button @click="emit('close')">取消</el-button>
      <el-button type="primary" :disabled="!itemId" :loading="saving" @click="change()">确认关联</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { linkCommitItem, unlinkCommitItem } from '../../api/devops'
import { showActionError } from '../../utils/actionFeedback'
import { typeLabel } from '../../utils/workbenchViewModel'

const props = defineProps({ row: Object })
const emit = defineEmits(['changed', 'close'])
const type = ref('task')
const itemId = ref()
const saving = ref(false)
async function change(item) {
  if (saving.value) return
  try {
    saving.value = true
    if (item) {
      await ElMessageBox.confirm('确认移除此提交与工作项的关联？', '移除关联')
      await unlinkCommitItem(props.row.id, item)
    } else {
      await linkCommitItem(props.row.id, { object_type: type.value, object_id: itemId.value })
    }
    ElMessage.success('工作项关联已更新')
    emit('changed')
  } catch (e) {
    if (!['cancel', 'close'].includes(e)) showActionError(e, '更新工作项关联失败')
  } finally { saving.value = false }
}
</script>

<style scoped>
.link { display: flex; gap: 14px; align-items: center; margin: 12px 0; }
p { overflow-wrap: anywhere; }
</style>
