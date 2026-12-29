import assert from 'node:assert/strict'
import test from 'node:test'
import { repositoryIdentity } from './repositoryIdentity.js'

test('GitLab subgroups all belong in the owner column while the project slug stays separate', () => {
  const row = { full_name: 'factory/qa/archive' }
  assert.deepEqual(repositoryIdentity(row), { name: 'archive', owner: 'factory/qa' })
  assert.deepEqual(repositoryIdentity({ name: '档案', link: row }), { name: '档案', owner: 'factory/qa' })
})

test('linked repositories display the name and owner separately without changing the address or ID', () => {
  const row = Object.freeze({
    id: 127, name: 'Xiang.Xu/QMS', repository_url: 'http://localhost:3002/Xiang.Xu/QMS',
    link: { full_name: 'Xiang.Xu/QMS' }
  })
  assert.deepEqual(repositoryIdentity(row), { name: 'QMS', owner: 'Xiang.Xu' })
  assert.deepEqual(repositoryIdentity({ ...row, name: '质量管理系统' }), { name: '质量管理系统', owner: 'Xiang.Xu' })
})

test('remote Gitea results with identical names keep their individual owners', () => {
  assert.deepEqual(repositoryIdentity({ full_name: 'QA/QMS' }), { name: 'QMS', owner: 'QA' })
  assert.deepEqual(repositoryIdentity({ full_name: 'Dev/QMS' }), { name: 'QMS', owner: 'Dev' })
  assert.deepEqual(repositoryIdentity({ full_name: 'QA/QA-Records-Management' }),
    { name: 'QA-Records-Management', owner: 'QA' })
})

test('manual registrations preserve aliases and only infer an owner from a valid repository path', () => {
  const row = { name: '质量/档案', repository_url: 'https://git.example/gitea/QA/records.git' }
  assert.deepEqual(repositoryIdentity(row), { name: '质量/档案', owner: 'QA' })
  assert.deepEqual(repositoryIdentity({ name: 'QA/records', repository_url: 'git@git.example:QA/records.git' }),
    { name: 'records', owner: 'QA' })
  assert.deepEqual(repositoryIdentity({ name: '质量/档案', repository_url: 'incomplete' }),
    { name: '质量/档案', owner: '—' })
  assert.deepEqual(repositoryIdentity({ name: 'demo' }), { name: 'demo', owner: '—' })
})
