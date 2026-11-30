import { nextTick, watch } from 'vue'

export function useHistoryAnchor(route, loading) {
  async function scrollToHistory() {
    await nextTick()
    if (loading.value) return
    document.getElementById('history')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  watch([() => route.hash, loading], ([hash, isLoading]) => {
    if (hash === '#history' && !isLoading) void scrollToHistory()
  }, { immediate: true, flush: 'post' })

  return { scrollToHistory }
}
