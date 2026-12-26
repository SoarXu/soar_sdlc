import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const dashboardSource = await readFile(new URL('./DashboardView.vue', import.meta.url), 'utf8')
const devopsSource = await readFile(new URL('../components/devops/GitWorkspace.vue', import.meta.url), 'utf8')
const apiSource = await readFile(new URL('../api/devops.js', import.meta.url), 'utf8')

test('commit history keeps only the graph and omits builds', async () => {
  const table = await readFile(new URL('../components/devops/CommitHistoryTable.vue', import.meta.url), 'utf8')
  assert.doesNotMatch(table, /最近构建|build-col|slot name="build"/)
  assert.match(table, /const columns = 6/)
  assert.match(table, /<CommitGraphCell/)
  assert.doesNotMatch(devopsSource, /treeView|history-switch/)
  assert.match(devopsSource, /history-legend/)
})

test('workbench keeps pending reviews in the unified active-iteration list', () => {
  assert.doesNotMatch(dashboardSource, /待我评审/)
  assert.doesNotMatch(dashboardSource, /workItemReviews/)
  assert.match(dashboardSource, /WorkflowActionButtons/)
})

test('DevOps has one review queue and keeps commit history read only', () => {
  const tabs = [...devopsSource.matchAll(/<el-tab-pane label="([^"]+)"/g)].map((match) => match[1])
  assert.deepEqual(tabs, ['我的 Git 账号', '仓库管理', '分支管理', '提交记录', '合并请求', '代码评审'])
  assert.doesNotMatch(devopsSource, /reviewCommit\(|markDevopsCommitReviewed|fetchCodeReviewTasks|标记已评审/)
  assert.doesNotMatch(apiSource, /\/reviewed|\/review-tasks/)
  assert.match(devopsSource, /关联工作项/)
  assert.match(devopsSource, /row\.links/)
  assert.doesNotMatch(devopsSource, /#build|row\.build_status/)
  assert.match(devopsSource, /关联构建/)
  assert.match(devopsSource, /row\.review_status/)
  assert.match(devopsSource, /查看 Diff/)
})

test('DevOps uses the same work item review dialog as the workbench', () => {
  assert.match(devopsSource, /WorkItemReviewDialog/)
  assert.match(devopsSource, /openReviewDialog/)
  assert.doesNotMatch(devopsSource, /decideReview/)
  assert.match(apiSource, /\/devops\/work-item-reviews/)
  assert.match(apiSource, /\/context/)
})
