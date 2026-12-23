import assert from 'node:assert/strict'
import test from 'node:test'
import { commitHistory, identityFor } from './commitHistory.js'

const item = (id, parents, extra = {}) => ({
  id, provider: 'gitea', repository_id: 7, commit_sha: id, parent_shas: parents, ...extra
})
const merge = { number: 3, head_branch: 'feature/tasks', target_branch: 'main', merged_by: 'Ming' }

test('the graph preserves both parents and joins on the actual base, even when the API timestamps are skewed', () => {
  const input = [item('base', []), item('topic', ['base'], { branch_name: 'main' }),
    item('merge', ['base', 'topic'], { merge_info: merge, branch_name: 'old' })]
  const { rows, lanes } = commitHistory(input)
  assert.deepEqual(rows.map(r => r.commit.id), ['merge', 'topic', 'base'])
  assert.equal(lanes, 2)
  assert.deepEqual(rows[0].graph.outgoing, [0, 1])
  assert.equal(rows[0].branch, 'main')
  assert.equal(rows[1].branch, 'feature/tasks')
  assert.equal(rows[1].graph.lane, 1)
  assert.deepEqual(rows[1].graph.through, [0])
  assert.deepEqual(rows[2].graph.incoming, [0, 1])
  assert.deepEqual(rows[2].graph.outgoing, [])
  assert.equal(input[1].branch_name, 'main')
})

test('matching SHAs across repositories, missing parents and disconnected roots never produce false edges', () => {
  const { rows } = commitHistory([item('a', ['b']), item('b', [], { repository_id: 9 }),
    item('c', null), item('d', [], { title: 'Merge pull request' })])
  const byId = Object.fromEntries(rows.map(r => [r.commit.id, r]))
  assert.deepEqual(byId.a.graph.missing, ['b'])
  assert.deepEqual(byId.b.graph.incoming, [])
  assert.equal(byId.c.graph.unknown, true)
  assert.equal(byId.d.graph.unknown, false)
  assert.equal(byId.d.isMerge, false)
  assert.ok(rows.every(r => !r.graph.outgoing.length && !r.graph.through.length))
})

test('octopus merge lanes follow Git parent order and preserve commits on the other lanes', () => {
  const { rows, lanes } = commitHistory([item('m', ['p1', 'p2', 'p3']), item('p3', ['b']),
    item('p2', ['b']), item('p1', ['b']), item('b', [])])
  assert.equal(lanes, 3)
  assert.deepEqual(rows.map(r => r.graph.lane), [0, 2, 1, 0, 0])
  assert.deepEqual(rows[4].graph.incoming, [0, 1, 2])
  assert.equal(rows[0].isMerge, true)
})

test('committers and merge actors are kept distinct, including missing identity information', () => {
  const commit = { author_name: 'Li', committer_name: 'Bot' }
  assert.deepEqual(identityFor(commit), { name: 'Bot', role: '提交人' })
  assert.deepEqual(identityFor({ ...commit, merge_info: merge }), { name: 'Ming', role: '合并人' })
  assert.deepEqual(identityFor({ ...commit, merge_info: { ...merge, merged_by: null } }), { name: 'Bot', role: '提交人' })
  assert.equal(identityFor({ author_name: 'Li' }).name, 'Li')
  assert.equal(identityFor({}).name, '—')
})
