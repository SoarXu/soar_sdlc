import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const read = (name) => readFile(new URL(name, import.meta.url), 'utf8')

test('DevOps separates Git and Jenkins with no global manual entry action', async () => {
  const source = await read('./DevopsView.vue')
  assert.ok(source.includes('GitWorkspace') && source.includes('JenkinsWorkspace'))
  assert.doesNotMatch(source, /录入提交|录入构建/)
  const jenkins = await read('../components/devops/JenkinsWorkspace.vue')
  for (const label of ['连接管理', 'Job 管理', '构建记录', '关联 Job', '验证连接', '触发构建']) assert.ok(jenkins.includes(label), label)
  assert.doesNotMatch(jenkins, /录入构建|新增 Job/)
})

test('DevOps navigation handles existing deep links, invalid tabs and module isolation', async () => {
  const { devopsLocation } = await import('../utils/devopsNavigation.js')
  assert.deepEqual(devopsLocation({}), { module: 'git', tab: 'platforms' })
  assert.deepEqual(devopsLocation({ tab: 'jenkins' }), { module: 'jenkins', tab: 'connections' })
  assert.deepEqual(devopsLocation({ tab: 'reviews' }), { module: 'git', tab: 'work-item-reviews' })
  assert.deepEqual(devopsLocation({ tab: 'reviews', commitId: '3' }), { module: 'git', tab: 'commits' })
  assert.deepEqual(devopsLocation({ module: 'jenkins', tab: 'jobs' }), { module: 'jenkins', tab: 'jobs' })
  assert.deepEqual(devopsLocation({ module: 'jenkins', tab: 'builds', commitId: '3' }), { module: 'jenkins', tab: 'builds' })
  assert.deepEqual(devopsLocation({ module: 'jenkins', tab: 'commits' }), { module: 'jenkins', tab: 'connections' })
  assert.deepEqual(devopsLocation({ tab: 'bad' }), { module: 'git', tab: 'platforms' })
})

test('Git and Jenkins link to each other using the stored commit identity', async () => {
  const git = await read('../components/devops/GitWorkspace.vue')
  const jenkins = await read('../components/devops/JenkinsWorkspace.vue')
  assert.match(git, /module: 'jenkins', tab: 'builds', commitId: selectedCommit\.id/)
  assert.match(jenkins, /module: 'git', tab: 'commits', commitId: row.commit_id/)
  assert.match(jenkins, /commit_id: commitFilter.value/)
})
