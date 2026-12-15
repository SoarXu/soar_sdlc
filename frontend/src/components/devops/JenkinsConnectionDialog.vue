<template>
  <el-dialog :model-value="true" :title="connection ? '编辑 Jenkins 连接' : '添加 Jenkins 连接'"
             width="min(510px, 94vw)" :close-on-click-modal="false" @close="emit('close')">
    <el-form ref="editor" :model="form" label-position="top" @submit.prevent="save">
      <el-form-item prop="name" label="连接名称" :rules="required('请输入连接名称')">
        <el-input v-model.trim="form.name" maxlength="150" placeholder="例如，本地 Jenkins" />
      </el-form-item>
      <el-form-item prop="base_url" label="服务地址" :rules="required('请输入 Jenkins 服务地址')">
        <el-input v-model.trim="form.base_url" maxlength="600" placeholder="http://127.0.0.1:8081" />
        <small>填写 Jenkins 根地址，可包含服务路径。远程连接请使用 HTTPS。</small>
      </el-form-item>
      <el-form-item prop="username" label="用户名" :rules="required('请输入 Jenkins 用户名')">
        <el-input v-model.trim="form.username" autocomplete="off" maxlength="150" />
      </el-form-item>
      <el-form-item prop="api_token" label="API Token" :rules="newTokenRequired ? required('请输入 API Token') : []">
        <el-input v-model.trim="form.api_token" type="password" autocomplete="new-password" show-password
                  :placeholder="newTokenRequired ? '输入 Jenkins API Token' : '留空保留原凭证'" />
        <small>在 Jenkins 个人设置的「安全」中生成。更换地址或用户名后需重新输入。</small>
      </el-form-item>
      <el-form-item label="启用连接">
        <el-switch v-model="form.enabled" aria-label="启用连接" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="emit('close')">取消</el-button>
      <el-button type="primary" :loading="saving" @click="save">{{ form.enabled ? '保存并验证' : '保存' }}</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { saveJenkinsConnection, testJenkinsConnection } from '../../api/devops'
import { showActionError } from '../../utils/actionFeedback'

const props = defineProps({ connection: Object })
const emit = defineEmits(['close', 'saved'])
const editor = ref(null)
const saving = ref(false)
const form = reactive({
  name: props.connection?.name || '',
  base_url: props.connection?.base_url || '',
  username: props.connection?.username || '',
  api_token: '',
  enabled: props.connection?.enabled ?? true
})
const newTokenRequired = computed(() => !props.connection || form.base_url !== props.connection.base_url || form.username !== props.connection.username)
const required = message => [{ required: true, message, trigger: 'blur' }]

async function save() {
  if (saving.value || !await editor.value.validate().catch(() => false)) return
  saving.value = true
  let saved = false
  try {
    const payload = { ...form }
    if (!payload.api_token) delete payload.api_token
    const { data } = await saveJenkinsConnection(props.connection?.id, payload)
    saved = true
    form.api_token = ''
    if (data.enabled) {
      const { data: verified } = await testJenkinsConnection(data.id)
      if (verified.connection_status === 'connected') {
        ElMessage.success('已连接 Jenkins' + (verified.version ? ' ' + verified.version : ''))
      } else {
        ElMessage.error(verified.last_error || '验证失败，请检查连接配置')
      }
    } else {
      ElMessage.success('已保存停用的连接')
    }
  } catch (error) {
    showActionError(error, saved ? '连接已保存，请重新验证' : '保存连接失败')
  } finally {
    saving.value = false
    if (saved) emit('saved')
  }
}
</script>

<style scoped>
small { color: var(--el-text-color-secondary); line-height: 1.6; margin-top: 4px; }
</style>
