// Manually registered repositories may only have a clone URL, including Git's SCP syntax.
function pathFromAddress(address) {
  if (!address) return ''
  try {
    const url = new URL(address.replace(/^git@([^/:]+):/, 'ssh://git@$1/'))
    const parts = url.pathname.split('/').filter(Boolean)
    if (parts.length < 2) return ''
    return decodeURIComponent(parts.slice(-2).join('/')).replace(/\.git$/i, '')
  } catch {
    return ''
  }
}

export function repositoryIdentity(row) {
  const fullName = row.link?.full_name || row.full_name || pathFromAddress(row.repository_url)
  const [owner, name] = fullName.split('/')
  if (!owner || !name) return { name: row.name || fullName || '—', owner: '—' }
  // Keep locally assigned aliases and the original identity used for API requests.
  return { name: row.name && row.name !== fullName ? row.name : name, owner }
}
