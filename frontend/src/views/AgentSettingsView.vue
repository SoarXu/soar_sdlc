<template>
  <section class="page" v-loading="loading">
    <div class="page-head settings-head">
      <h1>TestCaseAgent</h1>
      <router-link class="back" to="/admin/agent">
        <el-icon><ArrowLeft /></el-icon>返回 Agent 配置
      </router-link>
    </div>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <template v-else-if="admin">
      <el-tabs v-model="scope">
        <el-tab-pane label="Agent 服务" name="service"><AgentCatalog v-if="scope === 'service'" kind="service" /></el-tab-pane>
        <el-tab-pane label="模型配置" name="model"><AgentCatalog v-if="scope === 'model'" kind="model" /></el-tab-pane>
        <el-tab-pane label="项目配置" name="project" />
      </el-tabs>
      <div v-if="scope === 'project'">
      <el-form label-position="top">
        <el-form-item label="所属项目">
          <el-select v-model="projectId" filterable placeholder="选择项目" style="max-width:480px">
            <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <el-empty v-if="!projects.length" description="暂时没有可配置的项目" />
      <AgentPolicy v-if="projectId" :key="projectId" :project-id="projectId" />
      </div>
    </template>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ArrowLeft } from '@element-plus/icons-vue'
import { fetchProjects } from '../api/projects'
import { devopsCapabilities } from '../api/devops'
import AgentPolicy from '../components/AgentPolicy.vue'

import AgentCatalog from '../components/AgentCatalog.vue'
const scope = ref(new URLSearchParams(location.search).has('project') ? 'project' : 'service')
const projects = ref([]), projectId = ref(null)
const admin = ref(false), loading = ref(true), error = ref('')
onMounted(async () => {
  try {
    admin.value = (await devopsCapabilities()).data.can_admin
    if (!admin.value) {
      error.value = '仅系统管理员可以配置 Agent'
      return
    }
    projects.value = (await fetchProjects()).data
    const selected = Number(new URLSearchParams(location.search).get('project'))
    if (projects.value.some(p => p.id === selected)) projectId.value = selected
    else if (projects.value.length === 1) projectId.value = projects.value[0].id
  } catch {
    error.value = '无法加载权限或项目列表，请刷新重试'
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.settings-head, .back { display:flex; align-items:center; }
.settings-head { flex-direction:row; justify-content:space-between; flex-wrap:wrap; gap:8px; }
.back { gap:4px; min-height:30px; font-size:13px; color:#245c91; text-decoration:none; }
.back:hover, .back:focus-visible { color:#1065ae; }
</style>
