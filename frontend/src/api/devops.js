import { http } from './http'

export const fetchGitAccounts = () => http.get('/devops/git-accounts')
export const getGitOAuth = id => http.get(`/devops/git-platforms/${id}/oauth`)
export const saveGitOAuth = (id, data) => http.put(`/devops/git-platforms/${id}/oauth`, data)
export const disableGitOAuth = id => http.delete(`/devops/git-platforms/${id}/oauth`)
export const startGitOAuth = id => http.post(`/devops/git-accounts/${id}/oauth/start`)
export const finishGitOAuth = (id, data) => http.post(`/devops/git-accounts/${id}/oauth/callback`, data, { timeout: 20000 })
export const verifyGitAccount = id => http.post(`/devops/git-accounts/${id}/verify`)
export const unbindGitAccount = id => http.delete(`/devops/git-accounts/${id}`)

export function fetchGitPlatforms() {
  return http.get('/devops/git-platforms')
}

export function createGitPlatform(data) {
  return http.post('/devops/git-platforms', data)
}

export function updateGitPlatform(id, data) {
  return http.put(`/devops/git-platforms/${id}`, data)
}

export function deleteGitPlatform(id) {
  return http.delete(`/devops/git-platforms/${id}`)
}

export function testGitPlatformConnection(id) {
  return http.post(`/devops/git-platforms/${id}/test`)
}

export function fetchDevopsRepositories() {
  return http.get('/devops/repositories')
}

export const devopsCapabilities = () => http.get('/devops/capabilities')
export const repositoryLinks = params => http.get('/devops/repository-links', { params })
export const discoverRepositories = (id, page) => http.get(`/devops/git-platforms/${id}/repositories`, { params: { page } })
export const createRemoteRepository = data => http.post('/devops/repository-links/create', data, { timeout: 45000 })
export const connectRepository = data => http.post('/devops/repository-links', data, { timeout: 30000 })
export const configureRepository = (id, data) => http.patch(`/devops/repository-links/${id}`, data)
export const installRepositoryHook = (id, data) => http.post(`/devops/repository-links/${id}/install-hook`, data, { timeout: 20000 })
export const syncRepository = (id, data) => http.post(`/devops/repository-links/${id}/sync`, data, { timeout: 125000 })
export const fetchCommitDiff = id => http.post(`/devops/commits/${id}/fetch-diff`, null, { timeout: 15000 })

export function createDevopsRepository(data) {
  return http.post('/devops/repositories', data)
}

export function updateDevopsRepository(id, data) {
  return http.put(`/devops/repositories/${id}`, data)
}

export function deleteDevopsRepository(id) {
  return http.delete(`/devops/repositories/${id}`)
}

export function fetchJenkinsJobs() {
  return http.get('/devops/jenkins-jobs')
}

export function fetchJenkinsBuilds(params = {}) {
  return http.get('/devops/jenkins-builds', { params })
}

export function fetchJenkinsConnections() {
  return http.get('/devops/jenkins-connections')
}

export function saveJenkinsConnection(id, data) {
  return id ? http.put(`/devops/jenkins-connections/${id}`, data) : http.post('/devops/jenkins-connections', data)
}

export function testJenkinsConnection(id) {
  return http.post(`/devops/jenkins-connections/${id}/test`, null, { timeout: 15000 })
}

export function deleteJenkinsConnection(id) {
  return http.delete(`/devops/jenkins-connections/${id}`)
}

export function fetchRemoteJenkinsJobs(id) {
  return http.get(`/devops/jenkins-connections/${id}/jobs`, { timeout: 30000 })
}

export function triggerJenkinsJob(id) {
  return http.post(`/devops/jenkins-jobs/${id}/build`, null, { timeout: 15000 })
}

export function syncJenkinsJob(id) {
  return http.post(`/devops/jenkins-jobs/${id}/sync`, null, { timeout: 30000 })
}

export function createJenkinsJob(data) {
  return http.post('/devops/jenkins-jobs', data)
}

export function updateJenkinsJob(id, data) {
  return http.put(`/devops/jenkins-jobs/${id}`, data)
}

export function deleteJenkinsJob(id) {
  return http.delete(`/devops/jenkins-jobs/${id}`)
}

export function fetchDevopsCommits(params = {}) {
  return http.get('/devops/commits', { params })
}

export function fetchDevopsCommit(id) {
  return http.get(`/devops/commits/${id}`)
}

export function ingestDevopsCommit(data) {
  return http.post('/devops/commits', data)
}

export function fetchWorkItemReviews() {
  return http.get('/devops/work-item-reviews')
}

export function submitWorkItemReview(objectType, objectId, commitIds) {
  return http.post(`/devops/work-item-reviews/${objectType}/${objectId}/submit`, commitIds ? { commit_ids: commitIds } : undefined)
}

export function fetchWorkItemReviewContext(objectType, objectId) {
  return http.get(`/devops/work-item-reviews/${objectType}/${objectId}/context`)
}

export function decideWorkItemReview(id, data) {
  return http.post(`/devops/work-item-reviews/${id}/decision`, data)
}


export const repositoryEvents = id => http.get(`/devops/repository-links/${id}/events`)
export const retryEvent = (id, event) => http.post(`/devops/repository-links/${id}/events/${event}/retry`)
export const fetchCommitLinkOptions = (id, params, signal) => http.get(`/devops/commits/${id}/link-options`, { params, signal })
export const linkCommitItem = (id, ref) => http.post(`/devops/commits/${id}/links`, ref)
export const unlinkCommitItem = (id, ref) => http.delete(`/devops/commits/${id}/links/${ref.object_type}/${ref.object_id}`)
