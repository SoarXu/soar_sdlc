export function adminRoute(enableAgent) {
  return {
    path: 'admin',
    meta: { requiresSystemAdmin: true },
    children: [
      { path: '', name: 'admin', component: () => import('../views/AdminView.vue') },
      { path: '/roles', name: 'roles', component: () => import('../views/RolesView.vue') },
      { path: '/workflow', name: 'workflow', component: () => import('../views/WorkflowView.vue') },
      { path: '/exception-rules', name: 'exception-rules', component: () => import('../views/ExceptionRulesView.vue') },
      { path: 'git-platforms', name: 'git-platforms', component: () => import('../views/GitPlatformsView.vue') },
      ...(enableAgent ? [
        { path: 'agent', name: 'agent-directory', component: () => import('../views/AgentDirectoryView.vue') },
        { path: 'agent/testcase', name: 'agent-settings', component: () => import('../views/AgentSettingsView.vue') }
      ] : []),
      { path: 'ldap', name: 'ldap-integration', component: () => import('../views/LdapIntegrationView.vue') }
    ]
  }
}

export function createAdminGuard(fetchCapabilities, warn) {
  return async (to, from) => {
    if (!to.meta.requiresSystemAdmin) return true

    let allowed
    try {
      const { data } = await fetchCapabilities()
      allowed = data?.can_admin
    } catch (error) {
      // The HTTP interceptor already handles expiry and redirects to login.
      if (error?.sessionExpired) return false
    }
    if (allowed === true) return true

    warn(allowed === false ? '仅系统管理员可进入后台管理' : '暂时无法确认管理员权限，请稍后重试')
    if (!from.name || from.meta.requiresSystemAdmin || ['login', 'change-password'].includes(from.name)) {
      return { name: 'dashboard', replace: true }
    }
    return false
  }
}
