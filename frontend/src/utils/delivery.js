export const kinds = { development: '开发', test: '测试', staging: '预发布', production: '生产' }
export const releaseStates = { draft: '待测试', testing: '测试中', verified: '测试通过', pending: '待审批',
  approved: '已批准', rejected: '已驳回', released: '已发布' }
export const runStates = { pending: '待调度', dispatching: '发送中', queued: '已排队', running: '运行中',
  success: '成功', failure: '失败', unstable: '不稳定', aborted: '已取消', unknown: '待核对',
  error: '调度失败', not_built: '未执行' }
export const actionNames = { environment: '新增环境', release: '创建版本', evidence: '关联测试单',
  submit: '申请发布', decision: '审批', deploy: '部署', rollback: '回滚', reconcile: '核对结果' }
export const pending = status => ['pending', 'dispatching', 'queued', 'running', 'unknown'].includes(status)
export const dateTime = value => value ? value.replace('T', ' ').slice(0, 19) : '—'
export const tagType = value => {
  if (['approved', 'verified', 'released', 'success'].includes(value)) return 'success'
  if (['failure', 'error', 'rejected', 'unstable'].includes(value)) return 'danger'
  if (['unknown', 'pending', 'testing'].includes(value)) return 'warning'
  return 'info'
}

export function targetEnvironments(data, release) {
  return data.environments.filter(env => {
    if (!env.enabled || env.repository_id !== release.repository_id || env.pending_deployment_id) return false
    if (env.kind === 'production') return ['approved', 'released'].includes(release.status)
    if (env.kind === 'test') return release.status !== 'released'
    return true
  })
}

export function releaseActions(data, release) {
  if (data.read_only || data.deployments.some(d => d.release_id === release.id && pending(d.status))) return []
  const actions = []
  if (data.can_test && !['released', 'draft'].includes(release.status)) actions.push('evidence')
export function hasProduction(data, release) {
  return data.environments.some(e => e.enabled && e.kind === 'production' && e.repository_id === release.repository_id)
}

  if (data.can_manage) {
    if (hasProduction(data, release)) {
      if (['verified', 'rejected'].includes(release.status)) actions.push('submit')
      if (release.status === 'pending' && data.user_id !== release.submitted_by) actions.push('decision')
    }
    if (targetEnvironments(data, release).length) actions.push('deploy')
  }
  return actions
}

export function canRollback(data, deployment) {
  const env = data.environments.find(e => e.id === deployment.environment_id)
  return data.can_manage && env?.enabled && !env.pending_deployment_id &&
    env.current_deployment_id === deployment.id && !!deployment.previous_id && deployment.status === 'success'
}
