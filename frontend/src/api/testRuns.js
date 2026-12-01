import { http } from './http'

export function fetchTestRuns() {
  return http.get('/test-runs')
}

export function fetchTestRun(id) {
  return http.get(`/test-runs/${id}`)
}

export function createTestRun(payload) {
  return http.post('/test-runs', payload)
}

export function updateTestRun(id, payload) {
  return http.patch(`/test-runs/${id}`, payload)
}

export function completeTestRun(id, payload) {
  return http.post(`/test-runs/${id}/complete`, payload)
}

export function reopenTestRun(id) {
  return http.post(`/test-runs/${id}/reopen`)
}

export function startTestRunExecutionSession(id) {
  return http.post(`/test-runs/${id}/execution-sessions`)
}

export function finishTestRunExecutionSession(id, sessionId) {
  return http.post(`/test-runs/${id}/execution-sessions/${sessionId}/finish`)
}

export function deleteTestRun(id) {
  return http.delete(`/test-runs/${id}`)
}

export function selectTestCases(testRunId, payload) {
  return http.post(`/test-runs/${testRunId}/cases`, payload)
}

export function updateTestRunCase(id, payload) {
  return http.patch(`/test-run-cases/${id}`, payload)
}

export function fetchTestRunCases() {
  return http.get('/test-run-cases')
}

export function createBugFromTestRunCase(id, payload) {
  return http.post(`/test-run-cases/${id}/bugs`, payload)
}
