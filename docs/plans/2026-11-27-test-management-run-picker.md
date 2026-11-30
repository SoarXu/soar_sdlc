# Test Management Run Case Picker Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Apply the already approved project-detail test case picker to the test management run selection dialog.

**Architecture:** Keep the existing TestsView assignment endpoint and project-member executor options. Load all pages of cases for the selected run's project independently of the global case list. Render the same searchable, paginated, checkbox table with retained selections and loading/saving protection as ProjectDetailView.

**Tech Stack:** Vue 3, Element Plus, usePagination, Node assertion tests, Playwright.

---

### Task 1: Regression coverage

**Files:** Create `frontend/src/views/testManagementRunSelection.test.mjs`.

1. Exercise the actual TestsView open/submit functions, following the existing projectTestRunSelection test pattern.
2. Verify project-scoped all-page loading, no empty or non-member submission, correct payload, refresh on success, preserved form on failure, stale-response isolation, permission gates, and state reset between runs.
3. Run `npm test -- testManagementRunSelection` from frontend; confirm failure against the original global-list flow.

### Task 2: Selection dialog

**Files:** Modify `frontend/src/views/TestsView.vue`.

1. Replace the dropdown with the existing 920px table-picker layout; use reserve-selection and stable case IDs.
2. Add independent option/loading/saving/search/pagination state, using filterRunCaseOptions and usePagination.
3. Load via fetchProjectTestCases(projectId, { page, page_size: 100 }) until all pages are retrieved. Ignore responses from closed/replaced dialogs.
4. Reset selections, executor, keyword and current page on open. Validate permission and project-member executor before saving. Disable closing and interaction during save.
5. Run `npm test -- testManagementRunSelection projectTestRunSelection testRunSelection testManagement`.

### Task 3: Verification and delivery

1. Run `npm run build` and `git diff --check`.
2. Verify the /tests flow with mocked browser APIs: cross-page/search retained choices, clear, current-page select-all, member scope, empty/error/reset states, correct request payload and no runtime errors.
3. Inspect the dialog screenshot in the current product theme.
4. Report results and ask for Git delivery per user AGENTS.md. Do not commit or push without new authorization.

### Follow-up: Tab actions and shared case bulk deletion

**Files:** Modify `frontend/src/views/TestsView.vue`; create `frontend/src/views/testManagementBatchDelete.test.mjs`.

1. Show import/create-case actions on cases tab and create-run action on runs tab, preserving existing permission gates.
2. Reuse BatchDeleteButton with deleteTestCase and per-row canManageCaseRow permissions, matching project detail's case deletion policy.
3. Add table checkboxes for authorized rows and retain only authorized selections. Clear selection on tab/filter/page/page-size changes and reload; refresh after successful or partially successful deletion.
4. Test selection/clear/refresh functions, shared component confirmation/permission/partial failures, then browser-check header actions, select-all, cancellation, success, partial failure and readonly rows with mocked APIs.
5. Run relevant tests, frontend build and whitespace checks. Preserve all earlier uncommitted test-run detail work and unrelated files; do not commit without authorization.
