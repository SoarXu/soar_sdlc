const oauthSettings = {
  github: { label: 'GitHub', applications: '/settings/developers', scope: 'repo' },
  gitlab: { label: 'GitLab', applications: '/-/user_settings/applications', scope: 'api' },
  gitea: { label: 'Gitea', applications: '/user/settings/applications', scope: 'read:user write:repository' },
}

export const supportsOAuth = provider => Object.hasOwn(oauthSettings, provider)

export function githubNeedsPublicWebhook(platform, callback) {
  if (platform?.provider !== 'github' || !/^https:\/\/(api\.)?github\.com\/?$/i.test(platform.base_url)) return false
  try {
    const { protocol, hostname } = new URL(callback)
    return protocol !== 'https:' || /^(localhost|127\..*|\[::1\])$/i.test(hostname)
  } catch {
    return true
  }
}

export function gitOAuthDefaults(platform) {
  const settings = oauthSettings[platform.provider]
  let root = platform.base_url.replace(/\/+$/, '')
  if (platform.provider === 'github') {
    root = root.replace(/^https:\/\/api\.github\.com$/i, 'https://github.com').replace(/\/api\/v3$/, '')
  }
  return { ...settings, applications: root + settings.applications }
}
