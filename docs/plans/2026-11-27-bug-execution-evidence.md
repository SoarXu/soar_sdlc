# Bug Execution Evidence Implementation Plan

**Goal:** 用例执行截图完整进入 Bug 实际结果，期望结果不展示 HTML 源码。

**Architecture:** 前端共用富文本转换/构造函数与现有编辑器，服务端保留实际结果 HTML，结果字段扩容；不修改历史业务数据。

**Tech Stack:** Vue 3、DOMPurify、FastAPI、SQLAlchemy、MySQL、Alembic、Playwright。

1. 添加前端内容转换测试、服务端大截图创建及更新测试，先确认旧实现失败。
2. 统一六处用例提 Bug 的最新执行读取和内容生成，实际结果使用富文本输入；Bug 各编辑入口兼容文本与 HTML。
3. 修复详情结果显示并清洗 HTML；更新服务端生成结果与重现步骤；模型、启动补偿和迁移扩容。
4. 独立测试库 API 回归、浏览器提交/详情/编辑/旧 Bug 显示验证及构建。
5. 检查分支、主分支、远程和上游后汇报交付方式；未经主上确认不执行新的 Git 交付操作。

## 验证结果

- 前端相关回归测试及 `npm run build` 通过。
- 独立 MySQL 测试库执行相关 API、字段扩容和提出人回归：17 项通过，1 项在现有测试夹具启动迭代时被 `DELEGATE_REASON_REQUIRED` 阻断（`test_bug_validation_context_prefers_source_case_or_requirement_cases`）；新增 4 项均通过。
- Playwright 使用模拟 API 验证最新执行截图进入提交弹窗及创建请求、详情截图解码、期望结果富文本显示、编辑保存后截图保留；无 Vue 运行时错误，未写入业务测试记录。
- 本地后端已重启，前后端 HTTP 检查均为 200；已有 Bug 的重现步骤、期望结果、实际结果字段确认均为 MEDIUMTEXT。
- 没有回填旧 Bug 截图；旧 Bug 已保存的 HTML 期望结果可直接正常展示。
- 独立代码复核发现旧纯文本 XML/占位符会被当作 HTML；已限制为识别常见富文本标签，并为 `<username>`、`<UserId>` 补充先失败后通过的回归测试。
