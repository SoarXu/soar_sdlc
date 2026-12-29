import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'

const viewSource = await readFile(new URL('../components/devops/GitWorkspace.vue', import.meta.url), 'utf8')
const adminSource = await readFile(new URL('./GitPlatformsView.vue', import.meta.url), 'utf8')
const apiSource = await readFile(new URL('../api/devops.js', import.meta.url), 'utf8')

test('GitLab OAuth and repository onboarding support nested groups and per-repository push tokens', async () => {
  const oauth = await readFile(new URL('../components/devops/GitOAuthSettings.vue', import.meta.url), 'utf8')
  const repo = await readFile(new URL('../components/devops/RepositoryAccess.vue', import.meta.url), 'utf8')
  assert.match(adminSource, /supportsOAuth\(row.provider\)/)
  assert.match(oauth, /gitOAuthDefaults/)
  assert.match(repo, /supportsOAuth\(p.provider\)/)
  assert.match(repo, /群组路径/)
  assert.match(repo, /Secret Token/)
  assert.doesNotMatch(viewSource, /已绑定 Gitea 账号/)
})

test('DevOps places Git platform management before repository and review workflows', () => {
  const platformsTab = viewSource.indexOf('label="我的 Git 账号" name="platforms"')
  const commitsTab = viewSource.indexOf('name="commits"')

  assert.ok(platformsTab >= 0)
  assert.ok(platformsTab < commitsTab)
  assert.doesNotMatch(viewSource, /openGitPlatformDialog/)
  assert.match(adminSource, /@click="openGitPlatformDialog"/)
  assert.match(adminSource, /@click="testGitPlatform\(row\)"/)
  assert.match(adminSource, /@click="editGitPlatform\(row\)"/)
  assert.match(adminSource, /@click="removeGitPlatform\(row\)"/)
})

test('Git platform edit form does not receive a token from persisted data', () => {
  assert.match(adminSource, /Object\.assign\(gitPlatformForm, \{[\s\S]*access_token: ''[\s\S]*\}\)/)
  assert.match(adminSource, /if \(editingGitPlatformId\.value && !payload\.access_token\) delete payload\.access_token/)
})

test('Git platform client exposes lifecycle and test-connection requests', () => {
  assert.match(apiSource, /http\.get\('\/devops\/git-platforms'\)/)
  assert.match(apiSource, /http\.post\('\/devops\/git-platforms', data\)/)
  assert.match(apiSource, /http\.put\(`\/devops\/git-platforms\/\$\{id\}`, data\)/)
  assert.match(apiSource, /http\.delete\(`\/devops\/git-platforms\/\$\{id\}`\)/)
  assert.match(apiSource, /http\.post\(`\/devops\/git-platforms\/\$\{id\}\/test`\)/)
})
