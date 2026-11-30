import assert from 'node:assert/strict'
import { effectScope, nextTick, reactive, ref } from 'vue'
import { useHistoryAnchor } from './useHistoryAnchor.js'

const originalDocument = globalThis.document
const calls = []
globalThis.document = { getElementById: id => id === 'history' ? { scrollIntoView: options => calls.push(options) } : null }
const scope = effectScope()
const route = reactive({ hash: '#history' }), loading = ref(true)
try {
  const { scrollToHistory } = scope.run(() => useHistoryAnchor(route, loading))
  await nextTick()
  assert.equal(calls.length, 0, 'deep links must wait for detail data to finish loading')
  loading.value = false
  await nextTick()
  await nextTick()
  assert.equal(calls.length, 1)
  assert.equal(calls[0].behavior, 'smooth')
  route.hash = ''
  await nextTick()
  await scrollToHistory()
  assert.equal(calls.length, 2, 'the detail action must scroll even without a history hash')
  loading.value = true
  route.hash = '#history'
  await nextTick()
  await nextTick()
  assert.equal(calls.length, 2, 'do not scroll while a new load is in flight')
  loading.value = false
  route.hash = ''
  await nextTick()
  await nextTick()
  assert.equal(calls.length, 2, 'normal detail visits must not jump to the bottom')
  globalThis.document.getElementById = () => null
  await scrollToHistory()
  scope.stop()
  route.hash = '#history'
  await nextTick()
  assert.equal(calls.length, 2)
  console.log('history anchors: async loading, direct actions, ordinary visits, missing anchors and cleanup passed')
} finally {
  scope.stop()
  if (originalDocument === undefined) delete globalThis.document
  else globalThis.document = originalDocument
}
