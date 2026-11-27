import assert from 'node:assert/strict'
import { projectMemberUsers, filterRunCaseOptions } from './testRunSelection.js'

const users = [
  { id: 1, full_name: '项目成员' }, { id: 2, full_name: '其他项目成员' },
  { id: 3, is_active: false }, { id: 4, deleted: 1 }, { id: 5, is_system_admin: true }
]
const members = [
  { project_id: 10, user_id: 1 }, { project_id: 10, user_id: 1 },
  { project_id: 20, user_id: 2 }, { project_id: 10, user_id: 3 }, { project_id: 10, user_id: 4 }
]
assert.deepEqual(projectMemberUsers(users, members, 10).map(user => user.id), [1])
assert.deepEqual(projectMemberUsers(users, [], 10), [], 'no members must not fall back to all users or administrators')
assert.deepEqual(projectMemberUsers(users, [{ project_id: '10', user_id: '1' }], 10).map(user => user.id), [1])
const cases = [{ id: 1434, title: '批量删除需求' }, { id: 1435, title: 'Login API' }]
assert.deepEqual(filterRunCaseOptions(cases, ' 删除 '), [cases[0]])
assert.deepEqual(filterRunCaseOptions(cases, '1435'), [cases[1]])
assert.deepEqual(filterRunCaseOptions(cases, 'login'), [cases[1]])
assert.deepEqual(filterRunCaseOptions(cases, ''), cases)
assert.deepEqual(filterRunCaseOptions(cases, '不存在'), [])
console.log('test run case search and project executor membership passed')
