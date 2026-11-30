import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { computed, effectScope, nextTick, reactive, ref, watch } from 'vue'
import { projectMemberUsers } from '../utils/testRunSelection.js'

function handlerSource(source, name) {
  const start = source.search(new RegExp(`(?:async )?function ${name}\\(`))
  assert.ok(start >= 0, `handler ${name} must exist`)
  return source.slice(start).split(/\n(?=(?:async )?function |onMounted\()/)[0]
}

for (const filename of ['TestsView.vue', 'ProjectDetailView.vue', 'TestCaseDetailView.vue']) {
  const source = (await readFile(new URL(filename, import.meta.url), 'utf8')).replace(/\r\n/g, '\n')
  const testerField = source.match(/<el-form-item label="测试人">[\s\S]*?<\/el-form-item>/)?.[0]
  assert.ok(testerField?.includes('v-for="user in caseTesterOptions"'), `${filename}: tester choices must use project members`)
  assert.ok(testerField.includes('no-data-text="当前项目暂无可选成员"'))
  if (filename !== 'ProjectDetailView.vue') assert.ok(testerField.includes(':disabled="!caseForm.project_id'))

  const logic = source.match(/const originalCaseTester = ref\(null\)[\s\S]*?\nwatch\(\[caseTesterOptions,[\s\S]*?\n\}\)/)?.[0]
  assert.ok(logic, `${filename}: reconcile tester selection with project membership`)
  const scope = effectScope()
  const caseForm = reactive({ project_id: null, default_tester_id: null })
  const users = ref([
    { id: 1, full_name: 'A' }, { id: 2, full_name: 'B' }, { id: 3, full_name: 'Shared' },
    { id: 4, is_active: false }, { id: 5, deleted: 1 }, { id: 6, is_system_admin: true }
  ])
  const projectMembers = ref([
    { project_id: 10, user_id: 1 }, { project_id: 10, user_id: 1 },
    { project_id: 10, user_id: 3 }, { project_id: 20, user_id: 2 },
    { project_id: 20, user_id: 3 }, { project_id: 10, user_id: 4 }, { project_id: 10, user_id: 5 }
  ])
  const projectMembersById = computed(() => Object.fromEntries([10, 20].map(id => [id, projectMembers.value.filter(member => member.project_id === id)])))
  const membersForProject = id => projectMembersById.value[id] || []
  const { options, original, unchanged } = scope.run(() => new Function(
    'computed', 'ref', 'watch', 'caseForm', 'users', 'projectMembers', 'projectMembersById', 'membersForProject', 'projectMemberUsers',
    `${logic}\nreturn { options: caseTesterOptions, original: originalCaseTester, unchanged: unchangedCaseTester }`
  )(computed, ref, watch, caseForm, users, projectMembers, projectMembersById, membersForProject, projectMemberUsers))

  const selectProject = async id => { caseForm.project_id = id; await nextTick() }
  assert.deepEqual(options.value, [], 'no project must not expose all users')
  await selectProject(10)
  assert.deepEqual(options.value.map(user => user.id), [1, 3], 'exclude other projects, inactive/deleted users and nonmember admins; deduplicate roles')
  caseForm.default_tester_id = 1
  await nextTick()
  await selectProject(20)
  assert.equal(caseForm.default_tester_id, null, 'changing project clears ineligible tester')
  assert.deepEqual(options.value.map(user => user.id), [2, 3])
  caseForm.default_tester_id = 3
  await nextTick()
  await selectProject(10)
  assert.equal(caseForm.default_tester_id, 3, 'shared member remains eligible')
  users.value[2].is_active = false
  await nextTick()
  assert.equal(caseForm.default_tester_id, null, 'account changes reconcile selection')
  await selectProject(30)
  assert.deepEqual(options.value, [], 'empty project must not fall back to all users')
  await selectProject(null)
  assert.deepEqual(options.value, [])

  original.value = { project_id: 10, default_tester_id: 6 }
  Object.assign(caseForm, { project_id: 10, default_tester_id: 6 })
  await nextTick()
  assert.equal(unchanged.value, true)
  assert.equal(caseForm.default_tester_id, 6, 'opening old case does not silently erase its original tester')
  assert.ok(!options.value.some(user => user.id === 6), 'old outsider must not become a candidate')
  assert.match(testerField, /<el-option v-if="unchangedCaseTester[\s\S]*? disabled \/>/)
  caseForm.title = 'Edit another field'
  await nextTick()
  assert.equal(caseForm.default_tester_id, 6)
  await selectProject(20)
  assert.equal(caseForm.default_tester_id, null, 'historical exception is limited to original project')
  Object.assign(caseForm, { project_id: 10, default_tester_id: 6 })
  await nextTick()
  original.value = null
  await nextTick()
  assert.equal(caseForm.default_tester_id, null, 'creating after editing must clear the historical exception')

  if (filename === 'TestCaseDetailView.vue') {
    const originalCase = { id: 42, project_id: 10, default_tester_id: 6, title: 'Legacy case' }
    const errors = [], requestedProjects = []
    const dependencies = {
      caseForm, originalCaseTester: original, projectMembersById: ref({}),
      loading: ref(false), testCase: ref({}), testCaseId: ref(42), executions: ref([]),
      projects: ref([]), requirements: ref([]), users,
      displayedTestCaseSteps: row => row.steps_content || '',
      fetchTestCase: async () => ({ data: originalCase }),
      fetchTestCaseExecutions: async () => ({ data: [] }),
      fetchProjects: async () => ({ data: [{ id: 10 }, { id: 20 }] }),
      fetchRequirements: async () => ({ data: [] }),
      fetchUsers: async () => ({ data: users.value }),
      fetchProjectMembersBatch: async ids => {
        requestedProjects.push(ids)
        return { data: { items: ids.map(project_id => ({ project_id, members: membersForProject(project_id) })) } }
      },
      ElMessage: { error: message => errors.push(message) }
    }
    const makeLoad = () => new Function(...Object.keys(dependencies), `${handlerSource(source, 'fillCaseForm')}\n${handlerSource(source, 'loadData')}\nreturn loadData`)(...Object.values(dependencies))
    await makeLoad()()
    await nextTick()
    assert.deepEqual(requestedProjects, [[10, 20]], 'detail loads member data for selectable projects')
    assert.deepEqual(dependencies.projectMembersById.value[20], membersForProject(20))
    assert.equal(caseForm.default_tester_id, 6, 'loading old case initializes the original tester before reconciliation')
    assert.equal(errors.length, 0)
    dependencies.fetchProjectMembersBatch = async () => { throw new Error('Unavailable') }
    await makeLoad()()
    assert.deepEqual(dependencies.projectMembersById.value, {}, 'failed member request discards stale candidate data')
    assert.equal(errors.length, 1, 'member loading failure is visible')
    assert.equal(dependencies.loading.value, false)
  } else {
    const dependencies = {
      caseForm, originalCaseTester: original, editingCaseId: ref(null), caseDialogVisible: ref(false),
      projectId: ref(10), defaultTesterByRule: () => 1, displayedTestCaseSteps: row => row.steps_content || ''
    }
    const reset = filename === 'ProjectDetailView.vue' ? handlerSource(source, 'resetCaseForm') : ''
    const handlers = new Function(...Object.keys(dependencies), `${reset}\n${handlerSource(source, 'openCaseCreate')}\n${handlerSource(source, 'openCaseEdit')}\nreturn { create: openCaseCreate, edit: openCaseEdit }`)(...Object.values(dependencies))
    handlers.edit({ id: 42, project_id: 10, default_tester_id: 6, title: 'Legacy case' })
    await nextTick()
    assert.equal(caseForm.default_tester_id, 6, 'actual edit handler preserves the historical tester')
    assert.equal(unchanged.value, true)
    handlers.create()
    await nextTick()
    assert.equal(original.value, null, 'actual create handler clears the previous historical snapshot')
    assert.equal(caseForm.default_tester_id, filename === 'ProjectDetailView.vue' ? 1 : null)
  }
  scope.stop()
}
console.log('test case project tester selection passed for all three entry points')
