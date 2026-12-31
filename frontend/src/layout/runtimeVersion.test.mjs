import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { resolveAppVersion } from '../../vite.config.js'

const layout = await readFile(new URL('./MainLayout.vue', import.meta.url), 'utf8')
const version = (await readFile(new URL('../../../VERSION', import.meta.url), 'utf8')).trim()

assert.match(layout, /v\{\{ frontendVersion \}\}/)
assert.match(layout, /fetchVersionInfo/)
assert.match(layout, /版本信息无法获取/)
assert.doesNotMatch(layout, /数据库版本|前端提交|后端提交|frontendCommit|VITE_GIT_COMMIT/)
assert.equal((layout.match(/<el-descriptions-item /g) || []).length, 3)
assert.match(layout, /VITE_APP_VERSION/)
assert.match(version, /^\d+\.\d+\.\d+$/)
assert.doesNotMatch(layout, /VITE_APP_VERSION \|\| '1\.0\.0'/)
assert.equal(resolveAppVersion({}), version)
assert.equal(resolveAppVersion({ VITE_APP_VERSION: ' 2.1.5 ' }), '2.1.5')
assert.equal(resolveAppVersion({}, new URL('./absent-version', import.meta.url)), '')
assert.equal(resolveAppVersion({}, new URL('./MainLayout.vue', import.meta.url)), '')
const release = { VITE_RELEASE_BUILD: '1', VITE_GIT_COMMIT: 'a'.repeat(40) }
assert.throws(() => resolveAppVersion(release), /requires VITE_APP_VERSION/)
assert.throws(() => resolveAppVersion({ ...release, VITE_APP_VERSION: '2.1.5', VITE_GIT_COMMIT: ' ' }), /requires VITE_APP_VERSION/)
assert.equal(resolveAppVersion({ ...release, VITE_APP_VERSION: '2.1.5' }), '2.1.5')

console.log('runtime version layout tests passed')
