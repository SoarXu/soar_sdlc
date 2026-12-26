# SDLC 接入 TestCaseAgent

## 本机预览

保持原 SDLC 后端在 8000 运行。在仓库根目录执行以下 PowerShell 命令。首次启动会在后端配置的数据库中新建 automation_nodes 和 automation_tasks，预览共用原系统账号和业务数据。

~~~powershell
.\scripts\testcase_agent\preview.ps1
~~~

打开 http://127.0.0.1:5174/ 并登录。脚本只对独立构建启用 VITE_TEST_AGENT=1，输出目录为 frontend/node_modules/.agent-check。自动化接口 /api/v1/automation 代理到 127.0.0.1:8011，其他 API 沿用原 8000。正式使用时设置同样的构建变量，网关优先转发自动化前缀，跨机器使用 HTTPS。原 app.main 无需加载扩展。

停止时先取消待执行任务，撤销不再使用的节点并停止 worker，再核对启动时输出的两个 PID 后用 Stop-Process -Id 停止预览进程。5173 和 8000 可继续使用。两张扩展表保留历史。已确认的记录仍在 SDLC 中。

## 使用步骤

1. 系统管理员进入项目下的测试用例详情，点击「AI 执行」→「节点管理」。填写授权的 QA 地址和节点名称，保存只显示一次的节点密钥。地址不能携带账号、查询参数或片段。
2. 在 Windows 测试机配置下方环境，使用装有 TestCaseAgent 依赖的 Python、Node.js 和 Chromium。模型与浏览器配置来自 TestCaseAgent/backend/.env。原 Agent Web 服务无需启动。可设置 PLAYWRIGHT_MCP_COMMAND=node 和 PLAYWRIGHT_MCP_ARGS 指向固定版本的 MCP cli.js 绝对路径，否则沿用原 Agent 的 npx 配置。
3. 具有项目用例执行权限的人员在用例详情点击「AI 执行」，或在测试单详情选择「AI 批量执行」，勾选至多 100 条，核对目标后开始。一个节点串行执行，多个节点可分别接收任务。显示浏览器模式需要节点有交互桌面。
4. 「任务与报告」每 5 秒刷新，支持取消和重新提交。排队超过 24 小时、执行中失联超过 90 秒会在下次检查时阻塞。单次执行最长 10 分钟。已执行的业务操作不会随取消或超时撤回，重试前核对测试数据。
5. 报告保留用例文本、步骤、预期与实际结果。核对报告后人工确认，只有 AI 完整通过才能确认通过，确认失败需给出原因。关闭抽屉刷新原页面。测试单内的任务在所属测试单确认。用例或执行记录发生变化需重新执行。正式执行时间使用任务开始时间，未开始时取创建时间。失败或阻塞可沿用原页面「提 Bug」。不自动结束测试单、创建缺陷或发布。

~~~powershell
$env:TESTCASE_AGENT_HOME = 'E:\AI_Agents\TestCaseAgent\backend'
$env:SDLC_AGENT_API = 'http://127.0.0.1:8011'
$env:QA_TARGET = 'https://qa.example.org/'
$env:SDLC_AGENT_TOKEN = [Net.NetworkCredential]::new('', (Read-Host 'Node token' -AsSecureString)).Password
try {
    & E:\miniforge3\python.exe -B -X utf8 .\scripts\testcase_agent\worker.py
} finally {
    Remove-Item Env:SDLC_AGENT_TOKEN
}
~~~

QA_TARGET 须与注册后显示的地址一致。需要登录时，可将 QA_STORAGE_STATE 设为 Playwright 专用 QA 账号的存储状态文件绝对路径，限制文件读取权限。不要在用例中填写密钥。节点使用隔离浏览器和临时目录，通过进程内 Flask 接口调用原 Agent。模型可能收到用例和页面内容，报告仅做有限文本遮盖，不归档截图。使用脱敏数据、专用低权限账号和隔离测试机，在网络层限制可访问的站点。浏览器的 allowed-origins 参数不能代替网络隔离。

## Jenkins 可选接入

仅在授权 QA 部署成功后使用。通过 Jenkins 凭据注入具有该项目执行权限的短期 SDLC 登录令牌 SDLC_QA_TOKEN，另外配置 SDLC_AGENT_API 和 QA_TARGET。不要传入节点密钥。示例 ID 需要替换为真实项目、节点、测试单和用例 ID。

~~~powershell
python scripts/testcase_agent/jenkins_qa.py --project 12 --node 3 --run-id 40 --cases 101 102 --timeout 1800
exit $LASTEXITCODE
~~~

脚本检查项目、在线节点和目标地址，打印批次 ID 并轮询。仅全部 AI 通过时返回 0，其他结果或调用失败返回非零。轮询超时不会自动取消队列。脚本不校验部署包版本，请由流水线确保测试期间 QA 环境未被覆盖。不会代替人工确认或发布审批。

## 验证

- 在 SDLC 隔离测试数据库中运行 backend/tests/test_agent_api.py。仅使用项目测试环境指定的独立测试库。
- 设置 TESTCASE_AGENT_HOME 后运行 scripts/testcase_agent/test_worker.py，使用本地临时页面和模拟模型，验证 Flask、MCP、Chromium 和结果映射。
- 运行 scripts/testcase_agent/test_jenkins_qa.py 进行模拟轮询和地址校验测试，不触发实际流水线。
