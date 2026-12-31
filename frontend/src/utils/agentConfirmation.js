import { message, reviewable } from './agentExecution.js'

export function actualText(row) {
  const raw = row.actual || row.reason || (row.state === 'passed' ? 'AI 执行通过，未记录步骤详情' : '暂无执行结果')
  const prefix = '结构化预期已由当前页面事实验证：'
  if (!raw.startsWith(prefix)) return raw
  try {
    const checks = JSON.parse(raw.slice(prefix.length))
    const evidence = checks.map(check => {
      if (check.type === 'visible' && check.name) return '页面显示“' + check.name + '”'
      if (check.type === 'url_equals' && check.url) return '已打开 ' + check.url
      if (check.type === 'input_values') return '实际输入值一致'
      if (check.type === 'feedback' && check.outcome === 'success') return '页面提示操作成功'
      if (check.type === 'feedback' && check.outcome === 'rejection') return '页面显示拒绝或校验提示'
      return ''
    })
    return evidence.length && evidence.every(Boolean) ? evidence.join('，') : raw
  } catch { return raw }
}

export function canDecide(row, result) {
  return reviewable(row) && ['passed', 'failed', 'blocked'].includes(result)
}

export const isManualPass = (row, result) => result === 'passed' && ['blocked', 'review'].includes(row.state)
export const canSelectPass = row => row.state === 'passed' && reviewable(row)

export function confirmationPayload(row, result, note) {
  return isManualPass(row, result) ? { result, note, manual_override: true } : { result, note }
}

export function selectPassing(rows, drafts) {
  const next = { ...drafts }
  for (const row of rows) {
    if (canSelectPass(row) && !next[row.id]) next[row.id] = { result: 'passed', note: '' }
  }
  return next
}

export function pendingDecisions(batch, drafts) {
  if (!batch || batch.run_closed) return []
  return batch.tasks.flatMap(row => {
    const draft = drafts[row.id]
    if (!draft || !canDecide(row, draft.result)) return []
    const note = draft.result === 'passed' && row.state === 'passed' ? '' : (draft.note || '').trim()
    return [{ row, result: draft.result, note }]
  })
}

// Each existing confirmation transaction owns the formal record and any automatic Bug.
export async function writeDecisions(entries, send, onProgress = () => {}) {
  const ids = new Set()
  for (const { row, result, note } of entries) {
    if (ids.has(row.id) || !canDecide(row, result)) throw new Error('所选任务已变化，请刷新后重试')
    if (result === 'failed' && !note.trim()) throw new Error('请填写失败原因')
    ids.add(row.id)
  }
  const outcomes = {}
  for (const { row, result, note } of entries) {
    try {
      const data = await send(row.id, confirmationPayload(row, result, note))
      if (data?.id !== row.id || data.decision !== result) throw new Error('确认响应不匹配')
      outcomes[row.id] = data
    } catch (error) {
      // No automatic replay if a timeout or disconnect leaves the outcome unknown.
      const rejected = [403, 404, 409, 422].includes(error.response?.status)
      outcomes[row.id] = { error: rejected ? message(error) : '写入结果未知，请刷新并核对正式记录后再试' }
      if (!rejected) break
    }
    onProgress(Object.keys(outcomes).length)
  }
  return outcomes
}
