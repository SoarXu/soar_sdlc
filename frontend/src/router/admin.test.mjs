import assert from 'node:assert/strict'
import test from 'node:test'
import { createMemoryHistory, createRouter } from 'vue-router'
import { adminRoute, createAdminGuard } from './admin.js'
import { adminModules } from '../utils/adminModules.js'

function setup(fetchCapabilities, enableAgent = true) {
  const loaded = [], warnings = []
  const admin = adminRoute(enableAgent)
  for (const route of admin.children) {
    route.component = async () => {
      loaded.push(route.name)
      return { render: () => null }
    }
  }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'dashboard', component: {}, children: [admin] },
      ...['projects', 'login', 'change-password'].map(name => ({ name, path: '/' + name, component: {} }))
    ]
  })
  router.beforeEach(createAdminGuard(fetchCapabilities, message => warnings.push(message)))
  return { router, loaded, warnings }
}

const denied = async () => ({ data: { can_admin: false } })

test('all management links reject a direct visit before loading any page', async () => {
  const paths = ['/admin', ...adminModules.map(item => item.path), '/admin/agent', '/admin/agent/testcase?project=1', '/ADMIN/LDAP/']
  for (const path of paths) {
    const { router, loaded, warnings } = setup(denied)
    await router.push(path)
    assert.equal(router.currentRoute.value.name, 'dashboard', path)
    assert.deepEqual(loaded, [])
    assert.deepEqual(warnings, ['仅系统管理员可进入后台管理'])
  }
})

test('clicking the admin menu keeps the current business page, including its filters', async () => {
  let checks = 0
  const { router, loaded } = setup(() => { checks++; return denied() })
  await router.push('/projects?filter=active')
  assert.equal(checks, 0)
  await router.push('/admin')
  assert.equal(checks, 1)
  assert.equal(router.currentRoute.value.fullPath, '/projects?filter=active')
  assert.deepEqual(loaded, [])
})

test('admin access is rechecked between pages and revoked access leaves the admin section', async () => {
  let allowed = true
  const { router, loaded } = setup(async () => ({ data: { can_admin: allowed } }))
  await router.push('/admin')
  await router.push({ name: 'ldap-integration' })
  assert.deepEqual(loaded, ['admin', 'ldap-integration'])
  allowed = false
  await router.push('/roles')
  assert.equal(router.currentRoute.value.name, 'dashboard')
  assert.deepEqual(loaded, ['admin', 'ldap-integration'])
})

test('login and forced password change redirects cannot leave non-admins on the auth form', async () => {
  for (const origin of ['/login', '/change-password']) {
    const { router } = setup(denied)
    await router.push(origin)
    await router.push('/admin/ldap')
    assert.equal(router.currentRoute.value.name, 'dashboard')
  }
})

test('unavailable or malformed permissions fail closed, without a second session-expiry notice', async () => {
  for (const response of [async () => { throw new Error('offline') }, async () => ({ data: { can_admin: 'false' } })]) {
    const { router, warnings, loaded } = setup(response)
    await router.push('/admin')
    assert.equal(router.currentRoute.value.name, 'dashboard')
    assert.deepEqual(loaded, [])
    assert.deepEqual(warnings, ['暂时无法确认管理员权限，请稍后重试'])
  }
  const { router, warnings, loaded } = setup(async () => { throw Object.assign(new Error(), { sessionExpired: true }) })
  await router.push('/projects')
  await router.push('/admin')
  assert.deepEqual(warnings, [])
  assert.deepEqual(loaded, [])
})

test('disabling TestCaseAgent keeps its two routes unregistered', () => {
  const { router } = setup(denied, false)
  assert.equal(router.hasRoute('agent-directory'), false)
  assert.equal(router.hasRoute('agent-settings'), false)
})
