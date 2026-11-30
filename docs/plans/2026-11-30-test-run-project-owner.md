# Test Run Project Owner Implementation Plan

> 按已确认方案在当前会话直接执行；Git 交付由主上另行确认。

**Goal:** 测试单负责人从所属项目有效成员中选择，前后端保持一致。

**Architecture:** 两个 Vue 页面复用现有 `projectMemberUsers`，计算负责人选项并协调项目切换后的选择。服务层在创建、负责人变更或项目变更时校验有效成员，保留未变更的历史负责人。

**Tech Stack:** Vue 3、Node 原生断言、FastAPI、SQLAlchemy、pytest、独立 MySQL 测试库。

## 1. 回归测试

- 新增 `frontend/src/views/testRunProjectOwner.test.mjs`，运行真实 Vue computed/watch 验证两个入口按项目筛选、无项目/空成员、成员停用和删除、跨项目选择清理、编辑有效选择保留。
- 新增 `backend/tests/test_test_run_owner_membership_api.py`，通过真实 API 验证创建与更新的有效成员/非成员/其他项目/停用/删除/未指定负责人，项目切换和历史数据兼容。
- 先运行新测试，确认旧实现未满足行为。

## 2. 最小修复

- `TestsView.vue` 与 `ProjectDetailView.vue`：绑定项目负责人选项；负责人空态与禁用状态；协调选项变化和保存前校验。
- `test_run_service.py`：集中有效项目成员判断；创建显式负责人校验；默认负责人失效时保持未指定；更新负责人或项目时校验，未变更历史值允许保存。

## 3. 验证与交付

- 前端运行新测试、`testRunProjectIterations`、`testRunSelection` 和生产构建。
- 后端使用独立 `_test` 数据库，运行新测试与测试单详情、执行人成员限制、迭代锁定以及默认指派相关回归。
- 检查本次 diff 与 Git 分支、主分支、remote 和 upstream；报告验证结果，按实际 Git 状态询问交付方式。

## 实施结果（2026-11-30）

- 两个入口均已绑定当前项目有效成员，测试管理未选项目时禁用负责人选择。
- 切换项目清理无效负责人，保留合法编辑选择。历史非成员负责人显示为禁用历史项；原项目原值可保留，切换项目或打开新建后豁免结束。
- 后端新增创建/更新的成员校验；有效默认指派规则继续生效，失效默认人员不自动指派；无数据库结构变更。
- 新测试先证实原实现问题：后端 15 项失败、11 项通过，前端项目成员绑定断言失败。
- 修复后，独立 MySQL 测试库 `sdlc_test_run_owner_test` 中的负责人、测试单详情、用例执行人成员限制、迭代锁定共 42 项通过。
- `npm test -- testRunProjectOwner testRunProjectIterations testRunSelection` 通过；最终 `npm run build` 通过（已有第三方注释及包体积提示）。
- 独立复核发现并修复“编辑历史负责人被自动清空”问题；再次复核通过。
- 额外尝试的旧测试 `test_project_without_assignee_rule_leaves_default_assignees_empty` 在成员配置阶段返回 422：仍使用 `project_role`，当前接口要求 `role_id`。用 HEAD 原版测试单创建/更新实现再次运行，仍同样失败；未修改该旧测试。
- 本地后端已用原参数重启，健康接口为 ok；5173 页面和两个 Vue 模块请求成功且包含最新负责人逻辑。
- `git diff --check` 通过。当前分支 `release/1.0.2`，上游 `origin/release/1.0.2`，本地存在 `main`，远程为 GitHub origin。
- 尚未提交、推送、合并或创建 PR；原有无关工作区改动保留。
