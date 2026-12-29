import test from 'node:test'
import assert from 'node:assert/strict'
import { gitOAuthDefaults, supportsOAuth, githubNeedsPublicWebhook } from './gitPlatforms.js'

test('GitHub OAuth targets the web host for public and enterprise installations', () => {
  assert.equal(supportsOAuth('github'), true)
  for (const [base_url, url] of [
    ['https://api.github.com', 'https://github.com'],
    ['https://github.com/', 'https://github.com'],
    ['https://code.example.test/api/v3/', 'https://code.example.test'],
  ]) {
    const settings = gitOAuthDefaults({ provider: 'github', base_url })
    assert.equal(settings.label, 'GitHub')
    assert.equal(settings.scope, 'repo')
    assert.equal(settings.applications, url + '/settings/developers')
  }
})

test('Other Git OAuth scopes and deployment subpaths are preserved', () => {
  assert.equal(supportsOAuth('other'), false)
  assert.equal(supportsOAuth('__proto__'), false)
  const gitea = gitOAuthDefaults({ provider: 'gitea', base_url: 'https://code.example.test/git/' })
  assert.equal(gitea.applications, 'https://code.example.test/git/user/settings/applications')
  assert.equal(gitea.scope, 'read:user write:repository')
  assert.equal(gitOAuthDefaults({ provider: 'gitlab', base_url: 'https://gitlab.com' }).scope, 'api')
})

test('avoid installing GitHub.com hooks pointing at this computer', () => {
  const cloud = { provider: 'github', base_url: 'https://api.github.com' }
  assert.equal(githubNeedsPublicWebhook(cloud, 'http://127.0.0.1:5173'), true)
  assert.equal(githubNeedsPublicWebhook(cloud, 'https://localhost'), true)
  assert.equal(githubNeedsPublicWebhook(cloud, 'https://sdlc.example.test'), false)
  assert.equal(githubNeedsPublicWebhook({ ...cloud, base_url: 'https://git.example.test/api/v3' }, 'http://localhost'), false)
  assert.equal(githubNeedsPublicWebhook({ provider: 'gitea' }, 'http://localhost'), false)
})
