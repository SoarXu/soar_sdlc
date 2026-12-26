import assert from 'node:assert/strict'
import test from 'node:test'
import { readFile } from 'node:fs/promises'
import { devopsLocation } from '../utils/devopsNavigation.js'

const read = path => readFile(new URL(path, import.meta.url), 'utf8')

test('repository onboarding and review submission have separate entry points', async () => {
  const source = await read('../components/devops/GitWorkspace.vue')
  assert.match(source, /RepositoryAccess/)
  assert.match(source, /提交评审/)
  assert.match(source, /重新获取 Diff/)
  const onboarding = await read('../components/devops/RepositoryAccess.vue')
  for (const label of ['导入已有仓库', '关联项目', 'Webhook', '同步提交']) assert.ok(onboarding.includes(label))
  const api = await read('../api/devops.js')
  assert.match(api, /repository-links/)
  assert.match(api, /commit_ids/)
})

test('new deep links coexist with old review links', () => {
  for (const [module, tab] of [['git', 'branches'], ['git', 'pulls'], ['jenkins','pipelines'],
    ['delivery', 'environments'], ['delivery','releases'], ['delivery','deployments'], ['delivery','trace']]) {
    assert.deepEqual(devopsLocation({ module, tab }), { module, tab })
  }
  assert.deepEqual(devopsLocation({tab:'reviews'}), { module: 'git', tab: 'work-item-reviews' })
})

test('branch, PR and pipeline screens are reachable and use head-aware requests', async () => {
  const git = await read('../components/devops/GitWorkspace.vue')
  assert.match(git, /name="branches"/)
  assert.match(git, /name="pulls"/)
  const changes = await read('../components/devops/ChangesPanel.vue')
  assert.match(changes, /head_sha/)
  assert.match(changes, /require_code_review', 'approved'/)
  assert.match(changes, /require_work_item', 'linked'/)
  assert.match(changes, /未启用/)
  assert.match(changes, /details\.gate\.commits/)
  assert.doesNotMatch(changes, /请在 PR 标题|act\(row,'submit'\)/)
  const policy = await read('../components/devops/MergePolicyDialog.vue')
  assert.match(policy, /setMergePolicy/)
  assert.match(policy, /require_build/)
  assert.match(policy, /提交检查<\/h3>[\s\S]*require_work_item[\s\S]*require_code_review[\s\S]*合并检查<\/h3>[\s\S]*合并请求必须通过 Jenkins 验证/)
  assert.match(policy, /无需逐条验证提交/)
  assert.match(changes, /build_passed/)
  const jenkins = await read('../components/devops/JenkinsWorkspace.vue')
  assert.match(jenkins, /name="pipelines"/)
  const pipeline = await read('../components/devops/PipelinePanel.vue')
  assert.match(pipeline, /publish_status/)
  assert.match(pipeline, /verify_job_id/)
  assert.match(pipeline, /package_job_id/)
})


test('delivery actions remain scoped to the selected project and verified release', async () => {
  const view = await read('./DevopsView.vue')
  assert.match(view, /DeliveryWorkspace/)
  const workspace = await read('../components/devops/DeliveryWorkspace.vue')
  for (const label of ['交付追溯', '环境管理', '发布管理', '部署记录', 'projectId']) assert.ok(workspace.includes(label))
  const dialogs = await read('../components/devops/DeliveryDialog.vue')
  for (const label of ['artifact', 'test_run_id', 'environment_id', 'reason', 'decision', 'build_number']) assert.ok(dialogs.includes(label))
  const api = await read('../api/delivery.js')
  for (const path of ['/delivery/', '/releases', '/environments', '/deployments', '/rollback', '/reconcile']) assert.ok(api.includes(path))
  for (const path of ['./ProjectDetailView.vue', '../components/CommitRecordsPanel.vue']) {
    assert.match(await read(path), /module: 'delivery'/)
  }
})

test('release controls respect approval identity, repository boundaries and environment locks', async () => {
  const { releaseActions, targetEnvironments } = await import('../utils/delivery.js')
  const env = { id: 1, enabled: true, kind: 'production', repository_id: 1 }
  const test = { id: 2, enabled: true, kind: 'test', repository_id: 1 }
  const data = { user_id: 4, can_manage: true, can_test: true, deployments: [], environments: [
    env, test, { ...test, id: 3, repository_id: 2 }, { ...test, id: 4, pending_deployment_id: 5 }, { ...test, id: 5, enabled: false }
  ] }
  const release = { id: 22, repository_id: 1, status: 'pending', submitted_by: 4 }
  assert.deepEqual(targetEnvironments(data, release), [test])
  assert.equal(releaseActions(data, release).includes('decision'), false)
  assert.ok(releaseActions({ ...data, user_id: 5 }, release).includes('decision'))
  const qa = { ...data, user_id: 5, environments: [test, { ...env, repository_id: 2 }, { ...env, enabled: false }] }
  assert.deepEqual(releaseActions(qa, { ...release, status: 'verified' }), ['evidence', 'deploy'])
  assert.equal(releaseActions(qa, release).includes('decision'), false)
  assert.deepEqual(targetEnvironments(data, { ...release, status: 'released' }), [env])
  assert.deepEqual(releaseActions({ ...data, can_manage: false, can_test: false }, release), [])
  data.deployments.push({ release_id: 22, status: 'unknown' })
  assert.deepEqual(releaseActions(data, release), [])
})


test('onboarding omits blank secrets and makes remote installation explicit', async () => {
  const { linkPayload, generateWebhookSecret } = await import('../utils/repositoryWebhook.js')
  const form = { project_id: 12, connection_id: 2, remote_id: 9, repository_id: 7 }
  assert.deepEqual(linkPayload(form, '', true, 'https://sdlc.example/'), {
    ...form, install_hook: { base_url: 'https://sdlc.example/' }
  })
  assert.deepEqual(linkPayload(form, '', false, ''), form)
  assert.deepEqual(linkPayload(form, ' custom-secret ', false, ''), { ...form, webhook_secret: 'custom-secret' })
  const generated = generateWebhookSecret()
  assert.match(generated, /^[0-9a-f]{64}$/)
  assert.notEqual(generated, generateWebhookSecret())
  const source = await read('../components/devops/RepositoryAccess.vue')
  for (const label of ['自动生成密钥', '关联并安装', 'installation_error', '重试安装']) assert.ok(source.includes(label))
})
