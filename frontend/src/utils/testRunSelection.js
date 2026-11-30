export function projectMemberUsers(users, members, projectId) {
  const memberIds = new Set(members
    .filter(member => Number(member.project_id) === Number(projectId))
    .map(member => Number(member.user_id)))
  return users.filter(user => memberIds.has(Number(user.id)) && user.is_active !== false && !user.deleted)
}

export function filterRunCaseOptions(cases, search) {
  const keyword = search.trim().toLowerCase()
  return cases.filter(item => !keyword || String(item.id).includes(keyword) || (item.title || '').toLowerCase().includes(keyword))
}

export function markAddedRunCaseOptions(cases, runCases) {
  const addedIds = new Set(runCases.map(item => Number(item.test_case_id)))
  return cases.map(item => ({ ...item, already_added: addedIds.has(Number(item.id)) }))
}
