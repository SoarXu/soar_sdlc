export function identityFor(commit) {
  const actor = commit.merge_info?.merged_by
  return actor
    ? { name: actor, role: '合并人' }
    : { name: commit.committer_name || commit.author_name || '—', role: '提交人' }
}

// Keep the API's newest-first order wherever possible, visiting children
// before their parents even if Git author dates are out of order.
function childrenFirst(commits) {
  const children = new Map()
  for (const commit of commits) {
    for (const parent of commit.parent_shas || []) {
      if (!children.has(parent)) children.set(parent, [])
      children.get(parent).push(commit)
    }
  }
  const seen = new Set()
  const ordered = []
  for (const start of commits) {
    const stack = [{ commit: start }]
    while (stack.length) {
      const { commit, finish } = stack.pop()
      if (finish) {
        ordered.push(commit)
        continue
      }
      if (seen.has(commit)) continue
      seen.add(commit)
      stack.push({ commit, finish: true })
      const descendants = children.get(commit.commit_sha) || []
      for (let i = descendants.length - 1; i >= 0; i--) stack.push({ commit: descendants[i] })
    }
  }
  return ordered
}

function repositoryKey(commit) {
  return [commit.provider, commit.repository_id ?? commit.external_project_id ?? 'unbound'].join('/')
}

// One lane holds the SHA expected below it. Keep both incoming lines until
// the common ancestor's row, even if the branches have different lengths.
function layout(commits, graph) {
  const pending = []
  const remaining = new Set(commits.map(c => c.commit_sha))
  let width = 1
  function freeLane() {
    const slot = pending.indexOf(null)
    return slot < 0 ? pending.length : slot
  }
  for (const commit of childrenFirst(commits)) {
    remaining.delete(commit.commit_sha)
    const incoming = [], through = [], outgoing = [], missing = []
    pending.forEach((sha, index) => {
      if (sha === commit.commit_sha) {
        incoming.push(index)
        pending[index] = null
      } else if (sha) through.push(index)
    })
    const lane = incoming[0] ?? freeLane()
    width = Math.max(width, lane + 1)
    for (const [index, sha] of (commit.parent_shas || []).entries()) {
      if (!remaining.has(sha)) {
        missing.push(sha)
        continue
      }
      const dest = index === 0 ? lane : freeLane()
      pending[dest] = sha
      outgoing.push(dest)
    }
    graph.set(commit, { lane, through, incoming, outgoing, missing, unknown: commit.parent_shas == null })
  }
  return width
}

export function commitHistory(commits) {
  const repos = new Map()
  const sourceBranches = new Map()
  for (const commit of commits) {
    const key = repositoryKey(commit)
    if (!repos.has(key)) repos.set(key, [])
    repos.get(key).push(commit)
    if (commit.merge_info && commit.parent_shas?.[1]) {
      const tip = key + '/' + commit.parent_shas[1]
      if (!sourceBranches.has(tip)) sourceBranches.set(tip, commit.merge_info.head_branch)
    }
  }
  const graph = new Map()
  let lanes = 1
  for (const group of repos.values()) lanes = Math.max(lanes, layout(group, graph))
  const ordered = [...graph.keys()]
  const rows = ordered.map((commit, i) => {
    const key = repositoryKey(commit)
    const source = sourceBranches.get(key + '/' + commit.commit_sha)
    return {
      commit, graph: graph.get(commit), identity: identityFor(commit),
      isMerge: commit.parent_shas?.length > 1 || !!commit.merge_info || commit.review_status === 'not_required',
      branch: commit.merge_info?.target_branch || source || commit.branch_name,
      startRepo: repos.size > 1 && (!i || repositoryKey(ordered[i - 1]) !== key)
    }
  })
  return { rows, lanes }
}
