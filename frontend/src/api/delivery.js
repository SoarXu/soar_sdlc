import { http } from './http'

const repository = id => `/devops/repository-links/${id}`
export const fetchBranches = (id, page) => http.get(repository(id) + '/branches', { params: { page }, timeout: 15000 })
export const createBranch = (id, data) => http.post(repository(id) + '/branches', data, { timeout: 60000 })
export const fetchPullDiff = id => http.get(`/devops/pulls/${id}/diff`, { timeout: 20000 })
export const fetchPulls = id => http.get('/devops/pulls', { params: { repository_id: id } })
export const syncPulls = (id, page) => http.post(repository(id) + '/pulls/sync', null, { params: { page }, timeout: 120000 })
export const createPull = (id, data) => http.post(repository(id) + '/pulls', data, { timeout: 90000 })
export const pullAction = (id, action, head_sha) => http.post(`/devops/pulls/${id}/${action}`, { head_sha }, { timeout: action === 'merge' ? 90000 : 15000 })
export const setMergePolicy = (id, data) => http.put(repository(id) + '/merge-policy', data)
export const fetchPipelines = () => http.get('/devops/pipelines')
export const setPipeline = (id, data) => http.put(repository(id) + '/pipeline', data, { timeout: 20000 })


const artifactRequest = { timeout: 120000 }
export const fetchDelivery = (id, params) => http.get(`/devops/delivery/${id}`, { params })
export const createEnvironment = data => http.post('/devops/environments', data, { timeout: 15000 })
export const toggleEnvironment = (id, enabled) => http.patch(`/devops/environments/${id}`, { enabled })
export const createRelease = data => http.post('/devops/releases', data, artifactRequest)
export const releaseAction = (id, action, data) => http.post(`/devops/releases/${id}/${action}`, data, artifactRequest)
export const rollbackDeployment = (id, reason) => http.post(`/devops/deployments/${id}/rollback`, { reason }, artifactRequest)
export const reconcileDeployment = (id, data) => http.post(`/devops/deployments/${id}/reconcile`, data, { timeout: 15000 })
