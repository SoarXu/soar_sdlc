<template>
  <section class="page devops-page">
    <header class="devops-header">
      <h1>DevOps</h1>
      <nav aria-label="DevOps 子模块">
        <router-link v-for="item in modules" :key="item.key"
                     :to="{ name: 'devops', query: { module: item.key } }"
                     :class="{ selected: location.module === item.key }"
                     :aria-current="location.module === item.key ? 'page' : undefined">
          <el-icon><component :is="item.icon" /></el-icon>
          {{ item.label }}
        </router-link>
      </nav>
    </header>
    <GitWorkspace v-if="location.module === 'git'" :tab="location.tab" @navigate="navigate" />
    <DeliveryWorkspace v-else-if="location.module === 'delivery'" :tab="location.tab" />
    <JenkinsWorkspace v-else :tab="location.tab" @navigate="navigate" />
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { SetUp, Share, Van } from '@element-plus/icons-vue'
import GitWorkspace from '../components/devops/GitWorkspace.vue'
import JenkinsWorkspace from '../components/devops/JenkinsWorkspace.vue'
import DeliveryWorkspace from '../components/devops/DeliveryWorkspace.vue'
import { devopsLocation } from '../utils/devopsNavigation'

const route = useRoute()
const router = useRouter()
const modules = [
  { key: 'git', label: 'Git', icon: Share },
  { key: 'jenkins', label: 'Jenkins', icon: SetUp },
  { key: 'delivery', label: '交付', icon: Van }
]
const location = computed(() => devopsLocation(route.query))
function navigate(tab) {
  router.push({ name: 'devops', query: { module: location.value.module, tab } })
}
</script>

<style scoped>
.devops-header {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 22px;
  align-items: center;
  margin: 14px 0 18px;
}
.devops-header h1 { margin: 0; line-height: 1.25; font-size: 26px; color: var(--el-text-color-primary); }
.devops-header nav {
  display: inline-flex;
  gap: 3px;
  padding: 3px;
  background: #e5ecf5;
  border-radius: 7px;
}
.devops-header a {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  min-width: 94px;
  padding: 8px 14px;
  box-sizing: border-box;
  color: var(--el-text-color-regular);
  border-radius: 5px;
  font-size: 14px;
  font-weight: 600;
  text-decoration: none;
}
.devops-header a:hover { background: #f4f8fe; color: var(--app-blue-hover); }
.devops-header a.selected { background: white; color: var(--el-color-primary); box-shadow: 0 1px 3px #425b7d26; }
.devops-page :deep(.el-tabs__item) { font-size: 14px; }
.devops-page :deep(.el-table) { border-radius: 5px; }
</style>
