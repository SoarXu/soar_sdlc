# Test Run Lifecycle Implementation Plan

**Goal:** 落实已确认的三态测试单生命周期，消除任意手工状态选择。

**Architecture:** 后端 test_run_service 统一状态校验并复用测试单/迭代锁，audit_log 保留操作原因和统计。前端共享 TestRunLifecycleActions 组件和载荷工具，三个入口一致。

**Tech Stack:** FastAPI, Pydantic, SQLAlchemy, MySQL, Vue 3, Element Plus, Node tests, pytest.

## Task 1: 后端约束和流转

1. 新增 backend/tests/test_test_run_lifecycle_api.py：创建仅规划、拒绝普通修改状态、首次结果自动开始、完成/重开、未完成原因、空单、终态写入、权限、迭代锁、历史保存。
2. 使用隔离 MySQL `_test` 数据库运行新测试，确认功能缺失导致失败。
3. 修改 backend/app/views/test_run_view.py、services/test_run_service.py、controllers/test_run_controller.py。添加完成请求、统计与流转历史；所有写入锁定测试单；显式状态接口写审计并拒绝非法转换。
4. 重新运行新测试和既有 test_test_run_* 测试，修复回归。

## Task 2: 前端共享动作

1. 新增 frontend/src/utils/testRunLifecycle.test.mjs 及组件行为测试；验证仅允许表单字段、完成原因校验、重新执行、重复请求保护、失败后保留原因。
2. 运行新测试确认失败。
3. 新增 utils/testRunLifecycle.js、components/TestRunLifecycleActions.vue；更新 api/testRuns.js、utils/useTestRunExecution.js。
4. 修改 TestsView.vue、ProjectDetailView.vue、TestRunDetailView.vue：移除下拉和状态载荷、接入共享动作、禁用已完成选用例、状态标签中文、展示结果和流转记录。
5. 运行前端相关回归和 npm run build。

## Task 3: 交付验证

1. 检查 diff、Git 空白及局部 Python 编译。
2. 验证本地前后端服务及新 API 加载；不修改真实业务数据进行验证。
3. 汇报结果，根据实际分支/远程/上游提供交付选择。未经主上授权不提交或推送；保留既有无关变更。

Implementation continues in the current session under the user's existing authorization. No automatic Git operation.

## Validation results

- Backend: 84 related API/service tests passed against isolated `soar_sdlc_lifecycle_test`; includes two MySQL sessions proving completion sees newly saved results and newly selected cases despite an earlier permission snapshot.
- Frontend: lifecycle state/payload, sequential execution, detail routes, project owner/iteration and case selection regressions passed.
- Headless Edge with intercepted API fixtures: verified edit has no status selector, saved result advances, closing leaves running, completion reason validation and correction, completed selection hidden, reopening starts at first case, skip/traversal writes no results or completion, detail displays completion reason and actions. No page errors. Fixtures did not write business data.
- Production build passed; existing third-party PURE annotation and chunk size warnings remain.
- Python syntax and scoped Git whitespace checks passed. Local backend restarted on port 8000 and OpenAPI exposes complete/reopen; frontend port 5173 responds HTTP 200.
- Independent review identified stale completion reads and stale frontend summaries after concurrent changes; both reproduced with failing tests, fixed and covered by passing regressions.
