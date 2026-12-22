import test from 'node:test'
import assert from 'node:assert/strict'
import { activeReviewKeys, readyLinks, reviewCandidates, reviewKey, selectedCommitIds, workbenchReviewScope } from './reviewSubmission.js'

const target = { object_type: 'requirement', object_id: 7895 }
const task = { object_type: 'task', object_id: 7895 }
const repo = { repository_id: 7, project_id: 12, enabled: true }
function row(id, status, extra = {}) {
  return { id, repository_id: 7, project_id: 12, links: [{ ...target, review_status: status }], ...extra }
}
function scope(rows, links = [repo]) {
  return workbenchReviewScope(target, async params => {
    assert.deepEqual(params, target)
    return { data: rows }
  }, async () => ({ data: links }))
}

test('workbench submits exactly the linked commit used by Git, while unlinked reviews remain manual', async () => {
  const rows = [row(1189, 'unsubmitted'), row(40, 'approved'), row(32, 'unsubmitted', { project_id: null }),
    row(9, 'unsubmitted', { links: [{ ...task, review_status: 'unsubmitted' }] })]
  const result = await scope(rows)
  assert.deepEqual(result.candidates.map(c => c.id), [1189])
  assert.equal(result.active, false)
  assert.deepEqual((await scope([])).candidates, [])
  assert.deepEqual((await scope(rows, [{ ...repo, enabled: false }])).candidates, [])
  assert.deepEqual((await scope(rows, [{ ...repo, project_id: 13 }])).candidates, [])
  await assert.rejects(workbenchReviewScope(target, async () => { throw new Error('offline') }), /offline/)
})

test('both entry points keep rejected commits selectable and respect the selected snapshot', async () => {
  const rows = [row(99, 'rejected'), row(87, 'approved'), row(76, 'unsubmitted'), row(73, 'unsubmitted')]
  const result = await scope(rows)
  assert.deepEqual(result.candidates, reviewCandidates(rows, target))
  assert.deepEqual(result.candidates.map(c => c.id), [99, 76, 73])
  assert.deepEqual(selectedCommitIds(result.candidates, [99, 73, 87, 999]), [73, 99])
})

test('merge-only records cannot block or enter a Git or workbench review even with historical links', async () => {
  const source = row(1202, 'unsubmitted')
  const merge = row(1203, 'unsubmitted', { review_status: 'not_required' })
  const previous = row(1199, 'pending', { review_status: 'not_required' })
  assert.deepEqual(readyLinks(merge, new Set()), [])
  assert.deepEqual(reviewCandidates([merge, previous, source], target), [source])
  assert.deepEqual(await scope([merge, previous, source]), { active: false, candidates: [source] })
})

test('an active round only blocks another submission of the very same work item', async () => {
  const current = row(9, 'pending')
  const next = row(10, 'unsubmitted')
  next.links.push({ ...task, review_status: 'unsubmitted' })
  const active = activeReviewKeys([next, current])
  assert.ok(active.has(reviewKey(target)))
  assert.deepEqual(readyLinks(next, active), [next.links[1]])
  assert.equal((await scope([next, current])).active, true)
  assert.deepEqual(readyLinks(next, activeReviewKeys([], [target])), [next.links[1]])
  next.links[0].active_review_id = 805
  assert.deepEqual(readyLinks(next, activeReviewKeys([next])), [next.links[1]])
  assert.equal((await scope([next])).active, true)
})
