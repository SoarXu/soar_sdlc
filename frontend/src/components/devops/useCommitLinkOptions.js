import { computed, ref, watch } from 'vue'
import { actionErrorMessage } from '../../utils/permissions.js'

// Older servers expose project lists but cannot search them by ID. Cache only the
// fields needed for this dialog, and only for types the user actually opens.
export function projectLinkOptions(projectId, loaders) {
  const cache = new Map()
  const prefixes = { requirement: /^(?:REQ|REQUIREMENT)[-#:]?/i, task: /^TASK[-#:]?/i, bug: /^BUG[-#:]?/i }
  return async (_, { object_type: kind, keyword, page, page_size: size }, signal) => {
    if (!projectId) throw new Error('缺少仓库所属项目')
    if (!cache.has(kind)) {
      const options = []
      let loaded = 0
      for (let current = 1; ; current++) {
        const { data } = await loaders[kind](projectId, { page: current, page_size: 100 })
        if (signal.aborted) return {}
        for (const { id, project_id, title, status_name } of data.items) {
          if (project_id === projectId) options.push({ id, title, status_name })
        }
        loaded += data.items.length
        if (!data.items.length || loaded >= data.total) break
      }
      cache.set(kind, options)
    }
    const term = keyword.toLowerCase()
    const number = term.replace(prefixes[kind], '').replace(/^#/, '')
    const matchId = item => String(item.id) === number
    const results = cache.get(kind).filter(item => matchId(item) || item.title.toLowerCase().includes(term))
    results.sort((a, b) => Number(matchId(b)) - Number(matchId(a)))
    return { data: { items: results.slice((page - 1) * size, page * size), total: results.length } }
  }
}

export function useCommitLinkOptions(commit, fetchOptions) {
  const type = ref('task')
  const keyword = ref('')
  const page = ref(1)
  const pageSize = 8
  const items = ref([])
  const total = ref(0)
  const selectedId = ref(null)
  const loading = ref(false)
  const error = ref('')
  const reload = ref(0)
  const isLinked = id => commit.links?.some(link => link.object_type === type.value && link.object_id === id)
  const selection = computed(() => {
    const id = selectedId.value
    if (loading.value || !items.value.some(item => item.id === id) || isLinked(id)) return null
    return { object_type: type.value, object_id: id }
  })

  watch(type, () => { keyword.value = '' })
  watch([type, keyword], () => { page.value = 1 })
  watch([type, keyword, page, reload], ([kind, input, current], previous, onCleanup) => {
    const controller = new AbortController()
    const { signal } = controller
    const term = input.trim()
    selectedId.value = null
    items.value = []
    error.value = ''
    loading.value = true
    async function load() {
      try {
        const params = { object_type: kind, keyword: term, page: current, page_size: pageSize }
        const { data } = await fetchOptions(commit.id, params, signal)
        if (signal.aborted) return
        items.value = data.items
        total.value = data.total
        // Preserve direct numeric entry only for an exact match returned for this project.
        const exact = items.value.find(item => String(item.id) === term || '#' + item.id === term)
        if (exact && !isLinked(exact.id)) selectedId.value = exact.id
      } catch (e) {
        if (signal.aborted) return
        total.value = 0
        error.value = actionErrorMessage(e) || '工作项加载失败，请重试'
      } finally {
        if (!signal.aborted) loading.value = false
      }
    }
    const typing = term && previous[1] !== input
    const timer = typing ? setTimeout(load, 250) : null
    if (!typing) load()
    onCleanup(() => {
      clearTimeout(timer)
      controller.abort()
    })
  }, { immediate: true })

  return { type, keyword, page, pageSize, items, total, selectedId, selection, isLinked, loading, error,
    retry: () => { reload.value++ } }
}
