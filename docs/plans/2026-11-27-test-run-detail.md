# Test Run Detail Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Click a test run name to inspect the cases selected into that run.

**Architecture:** Add a project-permission-protected GET /test-runs/{id} endpoint returning run metadata and selected associations enriched with case and tester names. Add a read-only Vue detail page and links in both test management and project detail. Show the association's execution result, not the case's unrelated latest execution. Preserve return navigation, including a round trip through case details.

**Tech Stack:** FastAPI, SQLAlchemy, Pydantic, Vue 3, Element Plus, Node assertions, pytest, Playwright.

---

### Task 1: Backend regression coverage

- Create `backend/tests/test_test_run_detail_api.py`.
- Assert only selected cases from the requested run are returned, with tester names and that run's results; cover empty run, unknown/deleted run, missing/deleted/moved cases, membership visibility and anonymous denial.
- Run with the existing isolated test-database harness and confirm the new route fails before implementation.

### Task 2: Backend endpoint

- Modify `backend/app/views/test_run_view.py`, `backend/app/services/test_run_service.py`, and `backend/app/controllers/test_run_controller.py`.
- Reuse active-run lookup and project view permission. Enrich metadata with project, iteration and owner names. Outer join selected records with active same-project cases and users; retain unavailable associations without exposing removed/cross-project case text.
- Return all selected records ordered by association ID descending. No schema migration or writes.
- Run new API tests and existing executor-membership tests.

### Task 3: Frontend detail and navigation

- Create `frontend/src/utils/testRunDetail.js` and `.test.mjs`; test search/results and navigation round trips before implementation.
- Create `frontend/src/views/TestRunDetailView.vue`: title/back, metadata, selected-case count, table with title link, type, executor, run result/time and remark, search and pagination, error/retry and empty state. Reload when route ID changes; isolate stale responses.
- Add `fetchTestRun(id)` in `frontend/src/api/testRuns.js` and `/test-runs/:id` route in `frontend/src/router/index.js`.
- Link names in TestsView and ProjectDetailView. Persist TestsView active tab via query so returning selects runs. Handle test-run return context in TestCaseDetailView.

### Task 4: Verification and delivery

- Run relevant frontend tests, `npm run build`, and `git diff --check`.
- Restart local backend after verifying its process identity. Check new OpenAPI path and local frontend.
- Browser-check list/detail/case/back, project source/back, search, paging, run-specific results, empty/error/permission states and screenshot layout using mocked APIs.
- Request read-only code review. Report implementation and checks; ask Git delivery choice per AGENTS.md, preserving earlier uncommitted picker work and unrelated files.
