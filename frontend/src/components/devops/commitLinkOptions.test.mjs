import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { effectScope, nextTick } from 'vue'

const dialog = await readFile(new URL('./CommitLinkDialog.vue', import.meta.url), 'utf8')
assert.match(dialog, /useCommitLinkOptions/, '关联弹窗应按提交加载可选工作项')
assert.doesNotMatch(dialog, /el-input-number/, '不再要求事先知道编号')
const { useCommitLinkOptions } = await import('./useCommitLinkOptions.js')
const requests = []
function fetchOptions(id, params, signal) {
  return new Promise((resolve, reject) => requests.push({ id, params, signal, resolve, reject }))
}
const scope = effectScope()
const commit = { id: 73, links: [{ object_type: 'task', object_id: 2, review_status: 'pending' }] }
const state = scope.run(() => useCommitLinkOptions(commit, fetchOptions))
const results = (...ids) => ({ data: { items: ids.map(id => ({ id, title: '工作项 ' + id })), total: 18 } })
try {
  assert.equal(requests[0].id, commit.id)
  assert.equal(requests[0].params.object_type, 'task')
  assert.equal(requests[0].params.page, 1)
  requests[0].resolve(results(2, 1))
  await nextTick()
  assert.equal(state.isLinked(2), true)
  state.selectedId.value = 2
  assert.equal(state.selection.value, null, '已经关联的工作项不能重复提交')
  state.selectedId.value = 1
  assert.deepEqual(state.selection.value, { object_type: 'task', object_id: 1 })
  state.page.value = 2
  await nextTick()
  assert.equal(state.selection.value, null)
  assert.equal(requests[1].params.page, 2)
  state.type.value = 'bug'
  await nextTick()
  assert.equal(state.page.value, 1)
  assert.equal(state.isLinked(2), false, '不同类型允许编号相同')
  assert.equal(requests[2].params.object_type, 'bug')
  requests[2].resolve(results(2))
  await nextTick()
  requests[1].resolve(results(11))
  await nextTick()
  assert.deepEqual(state.items.value.map(item => item.id), [2], '旧请求不能覆盖切换后的列表')
  state.selectedId.value = 2
  assert.deepEqual(state.selection.value, { object_type: 'bug', object_id: 2 })
  state.keyword.value = '20'
  await nextTick()
  assert.equal(state.selection.value, null)
  state.keyword.value = ' 201 '
  await new Promise(resolve => setTimeout(resolve, 350))
  assert.equal(requests.length, 4)
  assert.equal(requests[3].params.keyword, '201')
  requests[3].resolve(results(201, 202))
  await nextTick()
  assert.deepEqual(state.selection.value, { object_type: 'bug', object_id: 201 }, '手输精确编号可直接确认')
  state.type.value = 'requirement'
  await nextTick()
  assert.equal(state.keyword.value, '')
  assert.equal(state.selection.value, null)
  assert.equal(requests[4].params.object_type, 'requirement')
  requests[4].reject(new Error('offline'))
  await nextTick()
  assert.ok(state.error.value)
  assert.equal(state.loading.value, false)
  state.retry()
  await nextTick()
  requests[5].resolve(results(5))
  await nextTick()
  assert.equal(state.error.value, '')
  assert.equal(state.selection.value, null, '列表只有一项也需明确选择')
  state.selectedId.value = 9999
  assert.equal(state.selection.value, null, '不可提交列表以外的编号')
  state.page.value = 2
  await nextTick()
} finally {
  scope.stop()
}
assert.equal(requests.at(-1).signal.aborted, true, '关闭弹窗时终止未完成的查询')
const { projectLinkOptions } = await import('./useCommitLinkOptions.js')
assert.equal(typeof projectLinkOptions, 'function', '已部署的项目列表接口也能为关联窗口提供候选项')
const pages = []
const loadProject = projectLinkOptions(7, {
  task: async (project, { page }) => {
    assert.equal(project, 7)
    pages.push(page)
    const tasks = [
      { id: 42, project_id: 7, title: '测试 Search', status_name: '处理中', description: 'large' },
      { id: 41, project_id: 9, title: '其他项目' },
      { id: 40, project_id: 7, title: '二期' },
    ]
    return { data: { total: 3, items: tasks.slice((page - 1) * 2, page * 2) } }
  },
  bug: async () => ({ data: { total: 0, items: [] } })
})
async function options(keyword, page = 1, object_type = 'task') {
  const params = { keyword, object_type, page, page_size: 1 }
  const { data } = await loadProject(commit.id, params, new AbortController().signal)
  return data
}
assert.equal((await options('')).total, 2)
assert.equal((await options('', 2)).items[0].id, 40)
for (const keyword of ['#42', '42', 'TASK-42', 'search']) {
  assert.deepEqual((await options(keyword)).items, [{ id: 42, title: '测试 Search', status_name: '处理中' }])
}
assert.equal((await options('41')).total, 0)
assert.equal((await options('其他项目')).total, 0)
assert.equal((await options('')).items[0].id, 42)
assert.equal((await options('', 1, 'bug')).total, 0)
assert.deepEqual(pages, [1, 2], '同一弹窗重复搜索复用已加载列表')
console.log('commit link options: type, paging, duplicates, selection, search, stale loads and retry passed')
