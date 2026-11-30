import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { ref } from 'vue'

const source = (await readFile(new URL('./TestsView.vue', import.meta.url), 'utf8')).replace(/\r\n/g, '\n')
const functions = ['handleCaseSelection', 'clearCaseSelection', 'onCaseBulkDeleteCompleted'].map(name => {
  const match = source.match(new RegExp(`(?:async )?function ${name}\\([^\\n]*?\\) \\{[\\s\\S]*?(?=\\n(?:async )?function |\\nwatch\\(|\\nonMounted\\()`))
  assert.ok(match, `test management must implement ${name} for shared bulk deletion`)
  return match[0]
}).join('\n')
const selectedCaseRows = ref([])
let cleared = 0, refreshed = 0
const caseTable = ref({ clearSelection: () => { cleared += 1 } })
const dependencies = {
  selectedCaseRows, caseTable,
  canManageCaseRow: row => row.project_id === 19418,
  loadData: async () => { refreshed += 1; assert.deepEqual(selectedCaseRows.value, [], 'clear checked rows before refreshing') },
}
const { handleCaseSelection, clearCaseSelection, onCaseBulkDeleteCompleted } = new Function(...Object.keys(dependencies),
  `${functions}\nreturn { handleCaseSelection, clearCaseSelection, onCaseBulkDeleteCompleted }`)(...Object.values(dependencies))

const allowed = { id: 1434, project_id: 19418 }, forbidden = { id: 1435, project_id: 19419 }
handleCaseSelection([allowed, forbidden])
assert.deepEqual(selectedCaseRows.value, [allowed], 'only deletable project rows can enter bulk selection')
clearCaseSelection()
assert.deepEqual(selectedCaseRows.value, [])
assert.equal(cleared, 1, 'clear checkbox state as well as the selected payload')
handleCaseSelection([allowed])
await onCaseBulkDeleteCompleted()
assert.deepEqual(selectedCaseRows.value, [])
assert.equal(cleared, 2)
assert.equal(refreshed, 1, 'refresh after successful or partially successful deletion')
caseTable.value = null
clearCaseSelection()
assert.deepEqual(selectedCaseRows.value, [], 'clearing during unmount must be safe')
console.log('test management bulk deletion selection permissions, checkbox reset and completion refresh passed')
