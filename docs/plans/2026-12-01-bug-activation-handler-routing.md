# Bug Activation Handler Routing Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 激活缺陷后，有有效处理人进入修复中，无处理人进入待处理，并保留准确的激活审计。

**Architecture:** 在激活完成目标项目和迭代解析后，按目标工作流的状态角色校验处理人并确定最终状态。候选列表与提交校验使用相同目标上下文；维护项目迁移和激活日志记录最终落点。当前本地服务使用此工作区，直接在当前工作区实施。

**Tech Stack:** FastAPI, SQLAlchemy, pytest, Vue 3.

### Task 1: Reproduce with API regressions

- Modify `backend/tests/test_bug_workflow_api.py`.
- Assert candidates include eligible developers even when the configured manual-owner flag is false.
- Assert assigned activation reaches active_work and exposes the handler's next process action; unassigned activation reaches unassigned.
- Assert persisted state, response and the single activation audit agree; cover inactive source/active target and maintenance project.
- Run pytest through `prepare_test_database_from_environment()` with explicit isolated `soar_sdlc_lifecycle_test` URL before importing application configuration. Confirm new assertions fail for the diagnosed reason.

### Task 2: Resolve activation using final destination

- Modify `backend/app/services/workflow_runtime_service.py`.
- Resolve target workflow and active-work state after domain payload determines target project/iteration; validate selected/default owner there.
- Resolve final state from final owner; run validators and record operation against the actual destination.
- Populate activation candidates using the same eligibility rules, preserving existing workflow permissions and maintenance routing.
- Run targeted regression suite then related runtime/role/maintenance tests sequentially against isolated database.

### Task 3: Verify local recovery and delivery

- Inspect the reported local stuck bug and its latest activation; save before-state evidence under ignored logs.
- Apply a narrowly scoped, audited correction only if current state, active iteration and eligible handler confirm this exact issue. Preserve reopen count and existing history.
- Restart the verified local backend process, check API response, state and available actions.
- Review diff, inspect current branch/remotes/upstream/local main and report validation. Ask delivery choice under AGENTS.md; do not commit, push, merge or deploy without confirmation.

### Execution results

- Added regressions reproduced missing activation candidates, assigned activation staying unassigned, and component manual-route candidates escaping their configured scope.
- Workflow regressions: 94 tests passed across bug, runtime, workflow components and default templates; after the component-route review correction, all 21 bug-workflow tests passed (including the additional regression).
- Frontend: workflow action, runtime and manual-route tests passed; production build passed. Existing dependency deprecation / bundle-size warnings remain.
- An attempted broader business-component suite could not collect because its existing test imports the removed `UserRole` model; no unrelated model changes made.
- Local bug 6855 corrected from state 97297 to 97298 after confirming active iteration and handler eligibility. Owner 48 and reopen_count 2 preserved. Original activation 45826 preserved; correction operation 45827 added. Before-state saved in ignored `logs/bug-6855-before-activation-state-correction.json`.
- Local backend restarted and authenticated API checks confirmed 修复中 and the confirm_bug_type / submit_review actions. Vite returned HTTP 200. No virtual-machine deployment or Git delivery performed.

### Follow-up: confirmation of undecided bug types

- User then reported confirming 需求问题 failed. Backend log showed `KeyError: None` while indexing the dictionary route: 环境问题 and 需求问题 intentionally configure nullable `is_real_bug`, with 待验证 as their destination.
- Extend the existing route lookup with the undecided classification pointing to the same verification state as non-bugs. Preserve the nullable classification in audit metadata and the existing verifier assignment logic.
- Expand the real API regression to all nine default types, asserting persisted classification, destination, handler and audit. Before the fix, the two nullable types failed with the production error while the other seven passed.
- Verify the affected workflow suites and perform a transaction-rollback check on the local reported bug; restart the backend for user retry without submitting the classification on the user's behalf.
- Result: 84 bug/runtime API tests passed, including all nine type classifications. Rollback checks on local bug 6855 confirmed both nullable types route to 待验证 with verifier 48; original bug state/type/count retained. Backend restarted, authenticated detail/actions returned HTTP 200 and all nine type options. Independent review found no important issue in this follow-up.
