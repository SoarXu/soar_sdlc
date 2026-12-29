const oauthSettings = {
  gitlab: { label: 'GitLab', applications: '/-/user_settings/applications', scope: 'api' },
  gitea: { label: 'Gitea', applications: '/user/settings/applications', scope: 'read:user write:repository' },
}

export const supportsOAuth = provider => Object.hasOwn(oauthSettings, provider)

export function gitOAuthDefaults(platform) {
  const settings = oauthSettings[platform.provider]
  return { ...settings, applications: platform.base_url.replace(/\/+$/, '') + settings.applications }
}
