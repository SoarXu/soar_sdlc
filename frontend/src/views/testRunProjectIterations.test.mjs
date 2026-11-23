import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { computed, nextTick, reactive, ref, watch } from 'vue'

const source = (await readFile(new URL('./TestsView.vue', import.meta.url), 'utf8')).replace(/\r\n/g, '\n')
assert.match(source, /v-for="iteration in runIterations"/)
const logic = source.match(/const runIterations = computed\([\s\S]*?\n\}\)\nwatch\([\s\S]*?\n\}\)/)?.[0]
assert.ok(logic, 'test run must filter iterations and reconcile the selection')
const runForm = reactive({ project_id: null, iteration_id: null })
const iterations = ref([
  { id: 11, project_ids: [1], name: 'future' },
  { id: 21, project_ids: [2], name: 'future' },
  { id: 31, project_ids: [1, 2], name: 'shared' }
])
const options = new Function('computed', 'watch', 'runForm', 'iterations', `${logic}\nreturn runIterations`)(computed, watch, runForm, iterations)
assert.deepEqual(options.value, [], 'no project means no iteration options')
runForm.project_id = 1
await nextTick()
assert.deepEqual(options.value.map(item => item.id), [11, 31])
runForm.iteration_id = 11
runForm.project_id = 2
await nextTick()
assert.deepEqual(options.value.map(item => item.id), [21, 31])
assert.equal(runForm.iteration_id, null, 'switching project clears the old iteration')
Object.assign(runForm, { project_id: 1, iteration_id: 11 })
await nextTick()
assert.equal(runForm.iteration_id, 11, 'opening an edit retains its valid iteration')
runForm.project_id = null
await nextTick()
assert.equal(runForm.iteration_id, null)
assert.deepEqual(options.value, [])
console.log('test run project iteration behavior passed')
