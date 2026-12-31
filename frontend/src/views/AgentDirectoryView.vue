<template>
  <section class="admin-overview-page" v-loading="loading">
    <div class="page-head directory-head">
      <h1>Agent 配置</h1>
      <router-link to="/admin" class="back"><el-icon><ArrowLeft /></el-icon>返回后台管理</router-link>
    </div>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div v-else-if="!loading" class="directory">
      <router-link v-for="item in agents" :key="item.path" :to="item.path" class="entry">
        <el-icon class="symbol"><Monitor /></el-icon>
        <h2>{{ item.name }}</h2>
        <span>{{ item.description }}</span>
        <el-icon class="arrow"><ArrowRight /></el-icon>
      </router-link>
    </div>
  </section>
</template>
<script setup>
import { onMounted, ref } from 'vue'
import { Monitor, ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import { devopsCapabilities } from '../api/devops'
const agents = [{ name: 'TestCaseAgent', path: '/admin/agent/testcase', description: 'Agent 服务、模型、测试环境与部署后回归' }]
const loading = ref(true), error = ref('')
onMounted(async () => {
  try {
    if (!(await devopsCapabilities()).data.can_admin) error.value = '仅系统管理员可以配置 Agent'
  } catch { error.value = '无法读取管理员权限' }
  finally { loading.value = false }
})
</script>
<style scoped>
.directory-head, .back { display:flex; align-items:center; }
.directory-head { justify-content:space-between; flex-direction:row; }
.back { gap:4px; font-size:13px; color:#245c91; text-decoration:none; }
.back:hover { text-decoration:underline; }
.directory { container-type:inline-size; }
.entry {
  display:grid;
  grid-template-columns:30px auto 1fr 16px;
  align-items:center;
  gap:10px;
  padding:10px 14px;
  border:1px solid #dce5ef;
  border-radius:6px;
  background:white;
  color:#1f344d;
  text-decoration:none;
}
.entry + .entry { margin-top:8px; }
.entry:hover, .entry:focus-visible { border-color:#91b8df; background:#f7fbff; }
.entry h2 { margin:0; font-size:15px; font-weight:600; }
.entry span { font-size:13px; color:#60758b; }
.symbol { width:30px; height:30px; background:#e8f1fb; color:#155e9d; border-radius:6px; font-size:17px; }
.arrow { color:#60758b; }
@container (max-width:460px) {
  .entry { grid-template-columns:30px 1fr 16px; row-gap:3px; }
  .symbol, .arrow { grid-row:1 / 3; }
  .arrow { grid-column:3; }
  .entry span { grid-column:2; }
}
</style>
