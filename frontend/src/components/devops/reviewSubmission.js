export const reviewKey = item => item.object_type + '-' + item.object_id
export const isMergeOnly = commit => commit?.review_status === 'not_required'

export function activeReviewKeys(commits, reviews = []) {
  const keys = new Set(reviews.map(reviewKey))
  for (const commit of commits) {
    if (isMergeOnly(commit)) continue
    for (const link of commit.links || []) {
      if (link.review_status === 'pending' || link.active_review_id) keys.add(reviewKey(link))
    }
  }
  return keys
}

export function readyLinks(commit, active) {
  if (isMergeOnly(commit)) return []
  return (commit?.links || []).filter(link =>
    ['unsubmitted', 'rejected'].includes(link.review_status) && !active.has(reviewKey(link)))
}

export function reviewCandidates(commits, target) {
  const active = activeReviewKeys(commits)
  return commits.filter(commit => commit.project_id &&
    readyLinks(commit, active).some(link => reviewKey(link) === reviewKey(target)))
}

export function selectedCommitIds(candidates, selection) {
  // The API lists newest first. Store the newest selected commit last in the round.
  const selected = new Set(selection)
  return candidates.filter(commit => selected.has(commit.id)).map(commit => commit.id).reverse()
}

export async function workbenchReviewScope(target, fetchCommits, fetchLinks) {
  const { data: commits } = await fetchCommits(target)
  const active = activeReviewKeys(commits).has(reviewKey(target))
  const candidates = reviewCandidates(commits, target)
  if (!candidates.length) return { active, candidates }
  const { data: links } = await fetchLinks({ project_id: candidates[0].project_id })
  const enabled = new Set(links.filter(link => link.enabled && link.project_id === candidates[0].project_id)
    .map(link => link.repository_id))
  return { active, candidates: candidates.filter(commit =>
    commit.project_id === candidates[0].project_id && enabled.has(commit.repository_id)) }
}
