import assert from 'node:assert/strict'
import { filterRunCases, testRunBackRoute, runCaseDetailRoute, testRunFromCaseRoute, runStatusLabel, runResultLabel } from './testRunDetail.js'

const cases = [{ test_case_id: 1434, title: 'Login PASS', result: 'failed' }, { test_case_id: 99, title: null, result: 'not_run' }]
assert.deepEqual(filterRunCases(cases, ' LOGIN ', ''), [cases[0]])
assert.deepEqual(filterRunCases(cases, '1434', 'failed'), [cases[0]])
assert.deepEqual(filterRunCases(cases, '', 'not_run'), [cases[1]])
assert.deepEqual(filterRunCases(cases, 'Login', 'passed'), [])
assert.deepEqual(filterRunCases(cases, '', ''), cases)
assert.equal(runStatusLabel('planning'), '规划中')
assert.equal(runResultLabel('not_run'), '未执行')
assert.equal(runResultLabel('blocked'), '阻塞')

assert.deepEqual(testRunBackRoute({}, 19418), { name: 'tests', query: { tab: 'runs' } })
const projectQuery = { from: 'project', tab: 'tests', test_tab: 'runs', testRuns_page: '3', testRuns_keyword: 'release' }
assert.deepEqual(testRunBackRoute(projectQuery, 19418), {
  name: 'project-detail', params: { id: 19418 }, query: projectQuery,
})
const caseLink = runCaseDetailRoute(952, 1434, projectQuery)
assert.equal(caseLink.name, 'test-case-detail')
assert.equal(caseLink.params.id, 1434)
assert.deepEqual(testRunFromCaseRoute(caseLink.query), {
  name: 'test-run-detail', params: { id: 952 }, query: projectQuery,
})
const fromTests = runCaseDetailRoute(952, 1434, { from: 'tests' })
assert.deepEqual(testRunFromCaseRoute(fromTests.query), {
  name: 'test-run-detail', params: { id: 952 }, query: { from: 'tests' },
})
assert.equal(testRunFromCaseRoute({ from: 'project', runId: '952' }), null)
assert.equal(testRunFromCaseRoute({ from: 'test-run', runId: 'invalid' }), null)
console.log('test run detail search, result labels and list/detail/case return navigation passed')
