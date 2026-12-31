<template>
  <div ref="cell" class="rich-text">
    <div v-html="safeExecutionActualHtml(row)"></div>
    <button v-if="image" class="screenshot" type="button" aria-label="放大查看 AI 执行截图" title="点击查看原图"
            @click.stop="preview = true">
      <img :src="image" alt="AI 执行结束时的页面截图" @error="failed = true; image = ''" />
    </button>
    <el-button v-else-if="failed" link type="primary" size="small" @click.stop="retry++">截图加载失败，点击重试</el-button>
    <el-image-viewer v-if="preview && image" :url-list="[image]" teleported hide-on-click-modal @close="preview = false" />
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { http } from '../api/http'
import { executionScreenshotPath, safeExecutionActualHtml } from '../utils/testCaseRichText'

const props = defineProps({ row: { type: Object, required: true }, executionId: { type: Number, required: true } })
const cell = ref(null), image = ref(''), preview = ref(false), failed = ref(false), retry = ref(0)
const path = computed(() => import.meta.env.VITE_TEST_AGENT === '1'
  ? executionScreenshotPath(props.executionId, props.row) : '')

// Collapsed histories and off-screen rows should not load entire batches of screenshots.
watch([cell, path, retry], ([element, url], _, onCleanup) => {
  image.value = ''
  preview.value = failed.value = false
  if (!element || !url) return
  const controller = new AbortController()
  let objectUrl, observer
  async function load() {
    observer?.disconnect()
    try {
      const { data, status } = await http.get(url, { responseType: 'blob', signal: controller.signal })
      if (controller.signal.aborted || status === 204) return
      if (data.type !== 'image/jpeg') throw new Error('Invalid screenshot')
      objectUrl = URL.createObjectURL(data)
      image.value = objectUrl
    } catch (error) {
      if (!controller.signal.aborted && ![401, 403, 404].includes(error.response?.status)) failed.value = true
    }
  }
  if (typeof IntersectionObserver === 'undefined') load()
  else {
    observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) load()
    })
    observer.observe(element)
  }
  onCleanup(() => {
    observer?.disconnect()
    controller.abort()
    if (objectUrl) URL.revokeObjectURL(objectUrl)
  })
})
</script>

<style scoped>
.screenshot {
  display: block;
  width: min(100%, 220px);
  margin-top: 6px;
  padding: 0;
  cursor: zoom-in;
  background: white;
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  overflow: hidden;
}
.screenshot:is(:hover, :focus-visible) { border-color: var(--el-color-primary); }
.screenshot img { width: 100%; max-height: 124px; object-fit: contain; margin: 0; }
</style>
