import { parseWorkbenchRouteState, serializeWorkbenchRouteState } from './workbenchRouteState.js'
import { activeAdminMenuIndex } from './adminModules.js'

const STORAGE_PREFIX = 'workbench:last-query:'

export function activeSidebarMenu({ name, path, query = {} }, workbenchTarget) {
  if (name === 'dashboard' || path === '/' || path === '/dashboard') return workbenchTarget
  if (name === 'project-detail') return '/projects'
  if (name === 'iteration-detail') return '/iterations'
  if (name === 'bug-detail') return '/bugs'
  if (name === 'test-case-detail' || name === 'test-run-detail') return '/tests'
  if (name === 'task-detail' || name === 'requirement-detail') {
    if (query.from === 'dashboard') return workbenchTarget
    if (query.from === 'iteration') return '/iterations'
    return '/projects'
  }
  return activeAdminMenuIndex(path) || path
}

function storageKey() {
  const username = typeof localStorage !== 'undefined'
    ? localStorage.getItem('current_username') || 'anonymous'
    : 'anonymous'
  return `${STORAGE_PREFIX}${username}`
}

export function saveWorkbenchQuery(query = {}) {
  if (typeof sessionStorage === 'undefined') return
  const normalized = serializeWorkbenchRouteState(parseWorkbenchRouteState(query))
  try {
    sessionStorage.setItem(storageKey(), JSON.stringify(normalized))
  } catch {
    // Storage may be unavailable in private mode or when quota is exhausted.
  }
}

export function loadWorkbenchQuery() {
  if (typeof sessionStorage === 'undefined') return {}
  try {
    const value = JSON.parse(sessionStorage.getItem(storageKey()) || '{}')
    return value && typeof value === 'object' ? value : {}
  } catch {
    return {}
  }
}

export function workbenchMenuTarget() {
  const query = loadWorkbenchQuery()
  const search = new URLSearchParams(query).toString()
  return search ? `/?${search}` : '/'
}
