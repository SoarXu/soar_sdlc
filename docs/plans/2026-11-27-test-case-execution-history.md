# Test Case Execution History Implementation Plan

> 按已确认方案在当前会话顺序执行。未经主上确认不执行 Git 交付操作。

**Goal:** 隐藏执行历史标题的数据库 ID，并保证详情页已有和新增执行历史可见。

**Architecture:** 复用现有执行日志接口，仅修正测试用例详情页高度与历史容器样式，避免修改共享详情布局。

**Tech Stack:** Vue 3、Element Plus、Vite、Edge/Playwright。

---

### Task 1: 重现历史区域高度为零

1. 使用浏览器访问实际用例详情组件，以模拟接口提供执行记录。
2. 断言历史区域高度大于零、内容可滚动到达。修改前应失败。

### Task 2: 最小修复

1. 修改 `frontend/src/views/TestCaseDetailView.vue`：增加页面专用 class，以局部样式恢复自然页面高度；历史卡片移除会压缩高度的共享 class，历史容器使用独立最大高度。
2. 修改 `frontend/src/views/ProjectDetailView.vue`、`IterationDetailView.vue`、`TestsView.vue`：`executionHistoryTitle` 返回时间和结果，不包含 `#${item.id}`。
3. 维持执行接口、存储及明细内容不变。

### Task 3: 验证并交付

1. 浏览器覆盖 1212×918、1366×768、1920×1080，检查历史、空态、长内容、多记录与刷新后的新记录。
2. 执行 `npm test` 和 `npm run build`（frontend 工作目录），检查输出。
3. 检查本次 diff 与 Git 分支、main/master、远程及上游，汇报验证结果并询问可用的交付方式。
