# Execution Actual Screenshot Implementation Plan

**Goal:** 实际情况保持选填，支持粘贴截图并在执行历史回显。

**Architecture:** 使用现有富文本编辑器，执行步骤 JSON 保留纯文本 actual 并附加可选 actual_html。共用转换函数维护兼容性并清洗 HTML。

**Tech Stack:** Vue 3、Element Plus、DOMPurify、Vite、Playwright。

1. 在 `frontend/src/utils/testCaseRichText.test.mjs` 添加截图、旧记录、混合内容、清空及安全过滤用例，运行确认新行为未实现。
2. 在 `frontend/src/utils/testCaseRichText.js` 添加实际情况安全渲染与更新函数，保留原有纯文本消费者。
3. 项目、迭代、测试管理、工作台、需求详情、Bug 详情的执行弹窗替换实际情况输入；四处执行历史使用共用渲染函数。
4. 浏览器验证截图粘贴、提交负载、重载回显与空值保存，不写业务数据；运行相关回归和构建。
5. 根据当前 Git 状态汇报交付选项，未经确认不提交、推送或合并。
