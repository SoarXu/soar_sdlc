import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { projectMemberUsers } from '../utils/testRunSelection.js'

for (const filename of ['TestsView.vue', 'ProjectDetailView.vue']) {
  const source = (await readFile(new URL(filename, import.meta.url), 'utf8')).replace(/\r\n/g, '\n')
  const ownerField = source.match(/<el-form-item label="测试负责人">[\s\S]*?<\/el-form-item>/)?.[0]
  assert.ok(ownerField?.includes('v-for="user in runOwnerOptions"'), `${filename}: owners must be project members`)
  assert.ok(ownerField.includes('no-data-text="当前项目暂无可选成员"'))
  if (filename === 'TestsView.vue') assert.ok(ownerField.includes(':disabled="!runForm.project_id"'))

  const logic = source.match(/const originalRunOwner = ref\(null\)[\s\S]*?\nwatch\(\[runOwnerOptions,[\s\S]*?\n\}\)/)?.[0]
  assert.ok(logic, `${filename}: owner selection must follow project membership`)
  const runForm = reactive({ project_id: null, test_owner_id: null })
  const projectId = ref(null)
  const users = ref([
    { id: 1, full_name: 'Project A' }, { id: 2, full_name: 'Project B' },
    { id: 3, is_active: false }, { id: 4, deleted: 1 }, { id: 5, is_system_admin: true }
  ])
  const projectMembers = ref([
    { project_id: 10, user_id: 1 }, { project_id: 10, user_id: 1 },
    { project_id: 20, user_id: 2 }, { project_id: 10, user_id: 3 }, { project_id: 10, user_id: 4 }
  ])
  const membersForProject = id => projectMembers.value.filter(member => member.project_id === id)
  const { owners, originalRunOwner, unchangedRunOwner } = new Function('computed', 'ref', 'watch', 'runForm', 'projectId', 'users', 'projectMembers', 'membersForProject', 'projectMemberUsers',
    `${logic}\nreturn { owners: runOwnerOptions, originalRunOwner, unchangedRunOwner }`)(computed, ref, watch, runForm, projectId, users, projectMembers, membersForProject, projectMemberUsers)
  const setProject = id => { runForm.project_id = id; projectId.value = id }

  assert.deepEqual(owners.value, [], 'no selected project means no owner options')
  setProject(10)
  await nextTick()
  assert.deepEqual(owners.value.map(user => user.id), [1], 'exclude other projects, inactive/deleted users and nonmember admins; deduplicate roles')
  runForm.test_owner_id = 1
  await nextTick()
  assert.equal(runForm.test_owner_id, 1)
  setProject(20)
  await nextTick()
  assert.deepEqual(owners.value.map(user => user.id), [2])
  assert.equal(runForm.test_owner_id, null, 'changing project must clear an ineligible owner')

  Object.assign(runForm, { project_id: 10, test_owner_id: 1 })
  projectId.value = 10
  await nextTick()
  assert.equal(runForm.test_owner_id, 1, 'editing must retain an eligible owner')
  users.value[0].is_active = false
  await nextTick()
  assert.deepEqual(owners.value, [])
  assert.equal(runForm.test_owner_id, null, 'membership or account validity changes must reconcile the selection')

  setProject(30)
  await nextTick()
  assert.deepEqual(owners.value, [], 'an empty project must not fall back to all users')
  setProject(null)
  await nextTick()
  assert.deepEqual(owners.value, [])

  originalRunOwner.value = { project_id: 10, test_owner_id: 5 }
  Object.assign(runForm, { project_id: 10, test_owner_id: 5 })
  projectId.value = 10
  await nextTick()
  assert.equal(runForm.test_owner_id, 5, 'opening a historical run must not clear its original nonmember owner')
  assert.equal(unchangedRunOwner.value, true)
  assert.match(ownerField, /<el-option v-if="unchangedRunOwner[\s\S]*? disabled \/>/, 'historical owners must not become new eligible choices')
  runForm.name = 'Only change the name'
  await nextTick()
  assert.equal(runForm.test_owner_id, 5, 'editing another field must retain the historical owner')
  setProject(20)
  await nextTick()
  assert.equal(runForm.test_owner_id, null, 'historical owner exemption must end when changing project')
  setProject(10)
  runForm.test_owner_id = 5
  await nextTick()
  originalRunOwner.value = null
  await nextTick()
  assert.equal(runForm.test_owner_id, null, 'opening create after a historical edit must not retain the old exemption')
}
console.log('test run project owner selection passed for both entry points')
