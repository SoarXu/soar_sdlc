import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { activeSidebarMenu, saveWorkbenchQuery } from '../utils/workbenchSidebarState.js'

const source = await readFile(new URL('./MainLayout.vue', import.meta.url), 'utf8')

test('sidebar workbench navigation reuses the last dashboard query', () => {
  assert.match(source, /workbenchMenuTarget/)
  assert.match(source, /saveWorkbenchQuery/)
})

test('detail pages highlight the matching menu without dropping the saved workbench query', () => {
  const target = '/?page=3'
  const active = (name, from) => activeSidebarMenu({ name, query: { from } }, target)
  assert.equal(active('dashboard'), target)
  assert.equal(active('project-detail'), '/projects')
  assert.equal(active('iteration-detail'), '/iterations')
  assert.equal(active('bug-detail'), '/bugs')
  assert.equal(active('test-case-detail'), '/tests')
  assert.equal(active('test-run-detail'), '/tests')
  assert.equal(active('task-detail', 'dashboard'), target)
  assert.equal(active('requirement-detail', 'iteration'), '/iterations')
  assert.equal(active('task-detail', 'project'), '/projects')
  assert.equal(activeSidebarMenu({ path: '/admin/ldap' }, target), '/admin')
  assert.equal(activeSidebarMenu({ path: '/devops' }, target), '/devops')
})

test('saving dashboard query tolerates unavailable session storage', () => {
  const originalStorage = globalThis.sessionStorage
  Object.defineProperty(globalThis, 'sessionStorage', {
    configurable: true,
    value: { setItem() { throw new Error('storage denied') } }
  })
  try {
    assert.doesNotThrow(() => saveWorkbenchQuery({ page: 2 }))
  } finally {
    Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: originalStorage })
  }
})
