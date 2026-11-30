import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createMemoryHistory, createRouter } from 'vue-router'
import { JSDOM } from 'jsdom'

const server = await createServer({
  root: fileURLToPath(new URL('../../', import.meta.url)),
  configFile: false, plugins: [vue()], server: { middlewareMode: true }, appType: 'custom',
})
try {
  const { default: Source } = await server.ssrLoadModule('/src/components/TestRunHistorySource.vue')
  async function render(execution) {
    const app = createSSRApp({ render: () => h(Source, { execution }) })
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/test-runs/:id', component: { render: () => null } }] })
    app.use(router)
    await router.push('/test-runs/952')
    return new JSDOM(await renderToString(app)).window.document.body
  }
  const active = await render({ test_run_id: 952, test_run_name: '1.0.1测试', test_run_deleted: false })
  assert.ok(active.textContent.includes('1.0.1测试'))
  assert.equal(active.querySelector('a'), null, 'history sources must not navigate away from an execution')
  assert.equal(active.querySelector('del'), null)
  const deleted = await render({ test_run_id: 952, test_run_name: '已删除的测试单', test_run_deleted: true })
  assert.equal(deleted.querySelector('del').textContent, '已删除的测试单')
  assert.equal(deleted.querySelector('a'), null, 'deleted sources must not link to unavailable details')
  const missing = await render({ test_run_id: 999, test_run_name: null, test_run_deleted: true })
  assert.ok(missing.textContent.includes('#999'), 'missing sources retain their identity')
  assert.equal(missing.querySelector('a'), null)
  const direct = await render({ test_run_id: null, test_run_name: null, test_run_deleted: false })
  assert.equal(direct.textContent, '', 'direct executions have no test run source')
  const unsafe = await render({ test_run_id: 952, test_run_name: '<img src=x onerror=alert(1)>', test_run_deleted: false })
  assert.equal(unsafe.querySelector('img'), null)
  assert.ok(unsafe.textContent.includes('<img src=x onerror=alert(1)>'))
  assert.equal(unsafe.querySelector('a'), null)
  console.log('history source: plain name/no link, deleted strike-through/no link, missing source fallback, direct execution and escaping passed')
} finally {
  await server.close()
}
