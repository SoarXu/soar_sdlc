import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import { ref } from 'vue'
import { resolveWorkbenchWorkflowCommand } from '../utils/workbenchWorkflowCommands.js'

async function functions(view, names, dependencies) {
  const source = (await readFile(new URL(`./${view}`, import.meta.url), 'utf8')).replace(/\r\n/g, '\n')
  const logic = names.map(name => {
    const fn = source.match(new RegExp(`function ${name}\\([^\\n]*\\) \\{[\\s\\S]*?\\n\\}`))?.[0]
    assert.ok(fn, `${view} must handle ${name}`)
    return fn
  }).join('\n')
  return new Function(...Object.keys(dependencies), `${logic}\nreturn { ${names.join(', ')} }`)(...Object.values(dependencies))
}

test('workbench history opens each object detail without opening an editor and preserves filters', async () => {
  const routes = [], editorVisible = ref(false), activeEditorType = ref(''), activeEditorId = ref(null)
  const handlers = await functions('DashboardView.vue', ['detailLink', 'handleWorkflowCommand'], {
    router: { push: route => routes.push(route) }, resolveWorkbenchWorkflowCommand,
    workbenchRouteQuery: () => ({ project_ids: '19418', page: '3' }),
    editorVisible, activeEditorType, activeEditorId
  })
  for (const objectType of ['requirement', 'task', 'bug']) {
    handlers.handleWorkflowCommand({ object_type: objectType, id: 6856 }, { commandType: 'view_history' })
    assert.deepEqual(routes.at(-1), {
      name: `${objectType}-detail`, params: { id: 6856 },
      query: { project_ids: '19418', page: '3', from: 'dashboard' }, hash: '#history'
    })
    assert.equal(editorVisible.value, false)
  }
  handlers.handleWorkflowCommand({ object_type: 'task', id: 12 }, { commandType: 'edit' })
  assert.equal(editorVisible.value, true)
  assert.equal(activeEditorId.value, 12)
  assert.equal(activeEditorType.value, 'task')
})

test('project history commands preserve the source project tab and edit actions', async () => {
  const routes = [], edits = [], query = { requirement_page: '2', tab: 'requirements' }
  const handlers = await functions('ProjectDetailView.vue', [
    'handleRequirementWorkflowCommand', 'handleTaskWorkflowCommand', 'handleBugWorkflowCommand'
  ], {
    router: { push: route => routes.push(route) }, route: { query },
    openRequirementEdit: row => edits.push(row.id), openTaskEdit: row => edits.push(row.id), openBugEdit: row => edits.push(row.id)
  })
  for (const [type, name, tab] of [
    ['requirement', 'handleRequirementWorkflowCommand', 'requirements'],
    ['task', 'handleTaskWorkflowCommand', 'tasks'], ['bug', 'handleBugWorkflowCommand', 'bugs']
  ]) {
    handlers[name]({ id: 10 }, { commandType: 'view_history' })
    assert.deepEqual(routes.at(-1), {
      name: `${type}-detail`, params: { id: 10 }, query: { ...query, from: 'project', tab }, hash: '#history'
    })
    assert.deepEqual(edits, [])
  }
  handlers.handleBugWorkflowCommand({ id: 13 }, { commandType: 'edit' })
  assert.deepEqual(edits, [13])
})

test('iteration history commands preserve the return destination', async () => {
  const routes = [], edits = []
  const { handleWorkItemWorkflowCommand } = await functions('IterationDetailView.vue', ['handleWorkItemWorkflowCommand'], {
    router: { push: route => routes.push(route) }, route: { query: { projectId: '19418' } }, iterationId: ref(25),
    openRequirementEdit: row => edits.push(row.id), openTaskEdit: row => edits.push(row.id)
  })
  for (const type of ['requirement', 'task']) {
    handleWorkItemWorkflowCommand(type, { id: 10 }, { commandType: 'view_history' })
    assert.deepEqual(routes.at(-1), {
      name: `${type}-detail`, params: { id: 10 },
      query: { projectId: '19418', from: 'iteration', iterationId: 25, tab: `${type}s` }, hash: '#history'
    })
  }
  handleWorkItemWorkflowCommand('task', { id: 13 }, { commandType: 'edit' })
  assert.deepEqual(edits, [13])
})
