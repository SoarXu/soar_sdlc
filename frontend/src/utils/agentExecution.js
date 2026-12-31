export const labels = { queued: '排队中', running: '执行中', passed: 'AI 通过', review: '需复核', blocked: '执行阻塞', cancelled: '已取消', finished: '已结束' }
export const colors = { running: 'primary', passed: 'success', review: 'warning', blocked: 'danger', finished: 'info' }
export const decisions = { passed: '通过', failed: '失败', blocked: '阻塞' }
export const sources = { case: '单条用例', library: '用例批量执行', run: '测试单', deployment: '部署回归' }
export const inFlight = row => ['queued', 'running'].includes(row?.state)
export const reviewable = row => !row.decision && ['passed', 'review', 'blocked'].includes(row.state)
export const message = error => error.apiMessage || (typeof error.response?.data?.detail === 'string'
  ? error.response.data.detail : '自动化服务不可用，请检查连接和配置')

export function initialRoutes(cases, nodes, preferences) {
  const byCase = new Map(preferences.map(row => [row.case_id, row]))
  const defaultNode = nodes.length === 1 && nodes[0].online ? nodes[0].id : null
  return cases.map(item => {
    const previous = byCase.get(item.case_id)
    return { ...item, node_id: previous ? previous.node_id : defaultNode, account_id: previous?.account_id ?? null }
  })
}

export function libraryRoutes(selection, projects) {
  const routes = new Map()
  for (const project of projects) {
    const cases = project.case_ids.map(case_id => ({ case_id, project_id: project.id }))
    for (const row of initialRoutes(cases, project.nodes, project.preferences)) routes.set(row.case_id, row)
  }
  return selection.map(({ id, title }) => ({ ...routes.get(id), case_id: id, title, selected: true }))
}

export function setNode(row, nodeId) {
  if (row.node_id !== nodeId) {
    row.node_id = nodeId
    row.account_id = null
  }
}

export function routeProblem(row, nodes, accounts) {
  if (!nodes.length) return '该项目未配置测试环境'
  if (!row.node_id) return '请选择测试环境'
  if (!nodes.some(n => n.id === row.node_id && n.online)) return '环境不可用，请重新选择'
  if (row.account_id && !accounts.some(a => a.node_id === row.node_id && a.id === row.account_id)) {
    return '账号已失效，请重新选择或清空'
  }
  return ''
}

export function payloadFor(rows, runId, mode, remember) {
  return {
    run_id: runId, mode, remember, case_ids: rows.map(row => row.case_id),
    routes: rows.map(({ case_id, node_id, account_id }) => ({ case_id, node_id, account_id: account_id ?? null })),
  }
}

export function resultText(counts) {
  return ['passed', 'review', 'blocked', 'cancelled'].filter(key => counts[key])
    .map(key => labels[key] + ' ' + counts[key]).join(' · ')
}

export function environmentResults(tasks) {
  const groups = new Map()
  for (const { node_id, node_name, state } of tasks) {
    if (!groups.has(node_id)) groups.set(node_id, { id: node_id, name: node_name || '历史环境', counts: {} })
    const { counts } = groups.get(node_id)
    counts[state] = (counts[state] || 0) + 1
  }
  const rows = [...groups.values()]
  return rows.map(({ id, name, counts }) => ({
    id, name: rows.some(r => r.id !== id && r.name === name) ? name + ' #' + id : name,
    text: resultText(counts),
  }))
}
