const runStatuses = { planning: '规划中', running: '执行中', finished: '已完成' }
const runResults = { not_run: '未执行', passed: '通过', failed: '失败', blocked: '阻塞', ignored: '忽略' }

export function runStatusLabel(value) { return runStatuses[value] || value || '-' }
export function runResultLabel(value) { return runResults[value] || value || '-' }

export function filterRunCases(cases, search, result) {
  const keyword = search.trim().toLowerCase()
  return cases.filter(item => (!keyword || String(item.test_case_id).includes(keyword) || (item.title || '').toLowerCase().includes(keyword))
    && (!result || item.result === result))
}

export function testRunBackRoute(query, projectId) {
  if (query.from === 'project' && projectId) {
    return { name: 'project-detail', params: { id: projectId }, query: { ...query, tab: 'tests', test_tab: 'runs' } }
  }
  return { name: 'tests', query: { tab: 'runs' } }
}

export function runCaseDetailRoute(runId, caseId, query) {
  return {
    name: 'test-case-detail', params: { id: caseId },
    query: { ...query, from: 'test-run', runId: String(runId), runFrom: query.from === 'project' ? 'project' : 'tests' },
  }
}

export function testRunFromCaseRoute(query) {
  const runId = Number(query.runId)
  if (query.from !== 'test-run' || !Number.isSafeInteger(runId) || runId <= 0) return null
  const { runId: _id, runFrom, ...originQuery } = query
  return { name: 'test-run-detail', params: { id: runId }, query: { ...originQuery, from: runFrom === 'project' ? 'project' : 'tests' } }
}
