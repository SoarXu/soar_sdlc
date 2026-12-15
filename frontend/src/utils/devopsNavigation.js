const gitTabs = ['platforms', 'repositories', 'branches', 'commits', 'pulls', 'work-item-reviews']
const jenkinsTabs = ['connections', 'jobs', 'pipelines', 'builds']
const deliveryTabs = ['trace', 'environments', 'releases', 'deployments']

export function devopsLocation(query = {}) {
  if (query.module === 'delivery') return { module: 'delivery', tab: deliveryTabs.includes(query.tab) ? query.tab : 'trace' }
  if (query.module === 'jenkins' && query.tab === 'builds') return { module: 'jenkins', tab: 'builds' }
  if (query.commitId) return { module: 'git', tab: 'commits' }
  if (query.module === 'jenkins' || query.tab === 'jenkins') {
    return { module: 'jenkins', tab: jenkinsTabs.includes(query.tab) ? query.tab : 'connections' }
  }
  const tab = query.tab === 'reviews' ? 'work-item-reviews' : query.tab
  return { module: 'git', tab: gitTabs.includes(tab) ? tab : 'platforms' }
}
