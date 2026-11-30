# Test Case Project Tester Implementation Plan

**Goal:** 修复三个用例编辑入口测试人未按所属项目过滤的问题。

**Architecture:** 复用项目成员数据和 `projectMemberUsers`，沿用测试单负责人原值兼容策略。用例详情通过现有批量成员接口取得可见项目成员；不新增接口和数据库结构。

**Tech Stack:** Vue 3、Element Plus、Node assert / Vue reactivity、Vite。

1. 新建 `frontend/src/views/testCaseProjectTester.test.mjs`，覆盖三个入口候选绑定、未选项目、成员角色去重、停用/删除/外部用户排除、项目切换、共有成员、历史测试人和新建重置。先运行 `node frontend/src/views/testCaseProjectTester.test.mjs`，确认原始绑定导致失败。
2. 修改 `frontend/src/views/TestsView.vue`、`frontend/src/views/ProjectDetailView.vue`、`frontend/src/views/TestCaseDetailView.vue`，添加项目成员计算选项和原测试人快照，在创建/编辑入口正确重置快照。用例详情加载批量成员后再填充表单。
3. 运行新增回归、既有测试单负责人、成员选择、用例富文本、单用例执行等相关测试；执行 `npm run build`、`git diff --check`，检查本地 Vite 加载三个入口。
4. 汇报实现和验证结果。重新检查分支、上游、主分支和远程，询问本次及上一项尚未提交修改的 Git 交付选择，不自行提交或推送。

## 验证结果

- 新增回归先因全体用户绑定失败，修改后通过；覆盖三个入口过滤、项目切换、共有成员、账户状态变化、历史测试人、创建重置和详情成员接口失败。
- `npm test -- testCaseProjectTester testRunProjectOwner testRunSelection testCaseRichTextInput testCaseSingleExecution` 通过。
- 最终 `npm run build` 通过，仅有依赖注释和产物体积的既有警告。
- 模板表达式验证：未选项目显示“请选择项目”，选好项目后占位为空。三个页面的 Vite 模块返回 HTTP 200；后端 `/api/v1/health` 返回 `ok`。
- `git diff --check` 通过。尚未提交或推送。
