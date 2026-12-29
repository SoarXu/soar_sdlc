# 在 SDLC 中连接 Jenkins

系统管理员负责管理连接、关联 Job 和手动触发构建。项目成员可以在可见项目内查看 Job 和构建记录。打开日志、测试报告或制品时，仍需具备 Jenkins 上的相应权限。

## 第一次接入

1. 在 **DevOps → Git → 仓库管理** 导入 Gitea、GitLab 或 GitHub 仓库，并关联 SDLC 项目。选择已有登记时，请核对远端仓库 ID 和地址。远端仓库 ID 与 SDLC 项目编号分开使用。
2. 在 Jenkins 中为服务账号生成 API Token。账号需要读取 Jenkins 和目标 Job 的权限。执行构建还需要目标 Job 的构建权限。
3. 进入 **DevOps → Jenkins → 连接管理 → 添加连接**，填写服务地址、用户名和 API Token，点击 **保存并验证**。Jenkins 与 SDLC 后端在同一台机器上时可填写 `http://127.0.0.1:8081`。远程连接使用 HTTPS，地址中保留服务路径。
4. 连接状态变为 **已连接** 后，点击 **关联 Job**。选择已有的 Jenkins Job、SDLC 项目和 Git 仓库，确认 Job 实际检出的仓库与所选仓库一致。先保留 **仅手动**，确认 Job 的默认参数和部署目标安全后再触发。

连接凭证和 Webhook 密钥由后端加密保存。部署时应固定 `INTEGRATION_ENCRYPTION_KEY`，已有环境也可使用已配置的 `GIT_PLATFORM_ENCRYPTION_KEY`。更换密钥前需准备好重新配置凭证。

## 选择触发方式

| 触发方式 | 什么时候构建 | 配置要求 |
| --- | --- | --- |
| 仅手动 | 管理员确认触发后 | Jenkins 使用 Job 的默认参数 |
| Git 推送 | 收到校验通过的分支推送后 | 配置 Webhook 密钥和分支规则 |
| 评审通过 | 关联工作项的代码评审通过，且项目和分支符合规则后 | 可通过 Webhook 接收提交，已有提交来源时可留空 |

自动构建要求 Jenkins Job 定义字符串参数 `COMMIT_SHA`，并在检出步骤使用这个完整 SHA。可再定义 `BRANCH_NAME` 接收分支名。分支规则支持 `main`、`feature/*` 等写法。一次推送含多条提交时，逐条判断。相同 Job、触发方式和提交的重复事件只入队一次。

**已关联项目的仓库**请使用「Git → 仓库管理 → Webhook」给出的专属路径 `/api/v1/devops/repositories/{rid}/webhook`。安装推送和合并请求事件请参阅 [GitLab 接入步骤](devops-gitlab.md) 或 [GitHub 接入步骤](devops-github.md)。GitHub 仅支持专属回调。

下表仅适用于未关联项目的旧接入。配置 JSON 格式的推送事件，使用 Git 服务能访问的 SDLC 后端地址，加上下表路径。两端填写相同的 Webhook 密钥，至少 8 个字符。请单独生成此密钥，与 Jenkins API Token 分开保管。

| 平台 | 后端路径 | 校验方式 |
| --- | --- | --- |
| Gitea | `/api/v1/devops/gitea/webhook` | 按原始请求体校验 `X-Gitea-Signature` |
| GitLab | `/api/v1/devops/gitlab/webhook` | 外部推送必须匹配已登记仓库及 Jenkins 规则的 `X-Gitlab-Token`，禁止匿名登记 |

选择 **评审通过** 时，在提交说明里写入真实工作项编号，如 `TASK-30`。平台按该工作项的当前状态、工作流和评审人配置决定能否提审。构建结果不会代替评审决定。

## 查看和排查构建

- **Job 管理** 显示队列编号、最近一次由 SDLC 发起的运行和同步错误。后台约每 30 秒处理一次队列并同步各 Job 最近 25 次构建。点击 **同步** 可立即查询。
- **构建记录** 提供日志、测试报告和制品链接，具体取决于 Jenkins 返回的数据。只有 Jenkins 报告实际检出 SHA 且能匹配该仓库中的提交时，Git 和 Jenkins 之间才显示对应链接。
- 如果触发请求超时或未返回队列编号，请先核对 Jenkins 队列和构建历史，确认没有重复执行的风险后再手动重试。
- **解除关联** 会停止该关联的自动构建，并保留历史构建记录和远端 Job。删除连接前须先解除其所有 Job 关联。
