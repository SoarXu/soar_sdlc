# 在 SDLC 中接入 GitHub 和 Jenkins

支持 GitHub.com 与使用标准 `/api/v3` 地址的 GitHub Enterprise Server。建议先用一个测试仓库验收。现有 Gitea、GitLab 连接及 Jenkins Job 可继续使用。

## 1. 管理员添加 GitHub 连接

进入「系统管理 → Git 平台 → 新增平台」，选择 GitHub，填写配置名称、服务地址和服务账号令牌，保存后点击「测试连接」。

| 项目 | GitHub.com | GitHub Enterprise Server |
| --- | --- | --- |
| API 地址 | `https://api.github.com` | `https://git.example.com/api/v3` |
| OAuth 应用管理 | [Developer settings → OAuth Apps](https://github.com/settings/developers) | `https://git.example.com/settings/developers` |
| 仓库网页示例 | `https://github.com/factory/orders` | `https://git.example.com/factory/orders` |

也可以填写站点根地址，由 SDLC 补全 API 地址。连接测试读取当前账号。导入时还会独立验证个人账号与服务账号能否读取该仓库。企业版需使用 SDLC 信任的 HTTPS 证书，HTTP 仅限本机回环地址。

**服务账号**负责后台读取仓库、分支、提交和 PR，按需回写检查状态。建议使用限定到目标仓库的 fine-grained personal access token，按功能授予以下权限。

| 功能 | Repository permissions |
| --- | --- |
| 同步仓库、分支、提交及 PR | Metadata、Contents、Pull requests 读取 |
| 回写检查状态 | Commit statuses 读写 |
| 按提交查询 GitHub Actions | Actions 读取，可选 |

组织可能需要批准令牌或授权单点登录。为新建私有仓库分配服务账号权限后，才能完成关联。更换平台地址或重新配置 OAuth 前请核对现有绑定，管理员应保留原有的 `GIT_PLATFORM_ENCRYPTION_KEY` 和 `INTEGRATION_ENCRYPTION_KEY`。

## 2. 配置个人授权

1. 管理员在平台行点击「OAuth」，复制弹窗的回调地址。当前本地前端示例为 `http://127.0.0.1:5173/devops`。登录站点的协议、主机和端口须与回调地址一致。
2. 点击「GitHub 应用设置」，在 OAuth Apps 中选择 New OAuth App。填写 Application name、Homepage URL 和上一步的 Authorization callback URL。注册后生成 Client Secret。
3. 在 SDLC 保存 Client ID、Client Secret 和授权范围。默认 `repo` 会申请个人账号可访问的公开及私有仓库的读写权限，涉及创建仓库、建分支、PR 合并与管理 Webhook。仅操作公开仓库时可以按需缩小为 `public_repo`。实际权限还受组织授权及保护分支规则限制。
4. 每位需要操作远端仓库的用户进入「DevOps → Git → 我的 Git 账号」，选择对应的 GitHub 连接，点击「授权绑定」，确认回到 SDLC 后的用户名。可点击「验证」检查授权是否有效。授权失效时重新绑定。

## 3. 关联项目和 Webhook

- 在「Git → 仓库管理 → 导入已有仓库」选择 GitHub 连接，核对所有者、完整仓库地址和 SDLC 项目。已登记的仓库从原记录点「关联项目」。单个远端仓库只能关联一个项目。
- 「新增仓库」默认创建私有仓库并初始化 README。组织栏填组织登录名，例如 `factory`。留空会创建到个人账号下。若 GitHub 已建仓但服务账号尚未获权，授予权限后导入该仓库即可。
- 自动安装 Webhook 需要 SDLC 系统管理员及拥有仓库管理权限的 GitHub 个人账号。安装失败时关联仍保留，可在仓库行重试安装。
- **GitHub.com 不能投递到你电脑上的 127.0.0.1。** 本机使用 GitHub.com 时默认先关联仓库。准备好 GitHub 能访问的 HTTPS 域名后，在「Webhook」填写根地址，例如 `https://sdlc.example.com`，由反向代理将 `/api/v1` 转到 SDLC 后端。只在内网访问的企业版也要确保服务器能连到回调地址。
- 手动安装时在 SDLC 的「高级设置」指定或生成独立密钥，保存前复制。进入 GitHub 仓库 Settings → Webhooks → Add webhook。Payload URL 使用仓库行给出的专属地址，例如 `https://sdlc.example.com/api/v1/devops/repositories/7/webhook`，其中 7 为 SDLC 仓库 ID。Content type 选 `application/json`，Secret 填相同密钥，保留 SSL 验证，勾选 Pushes、Pull requests 并启用。
- SDLC 校验 `X-Hub-Signature-256`、仓库编号、完整名称及地址，按 `X-GitHub-Delivery` 去重。首次 ping 不会创建提交。实际推送后查看「最近投递」，HTTP 200 表示收到事件，处理失败可在此重试。单次推送最多 100 个提交，历史按分支分页同步，不会补触发构建或评审。

## 4. 用一个工作项验收完整流程

1. 在已有项目中选一个可提审的任务。假设 ID 为 42，创建分支 `feature/TASK-42`，推送说明含 `TASK-42` 的提交。需求和缺陷可分别用 `REQ-编号`、`BUG-编号`。
2. 在「提交记录」核对提交人、Git 树、Diff 和工作项。缺少编号时可以手动关联本项目工作项。普通推送不会自动提审。点击「提交评审」，在工作台或「代码评审」查看同一轮评审和差异。
3. 在 Jenkins 准备两个独立 Job，使用 Jenkins 自己的 GitHub 检出凭据。验证和打包 Job 均定义字符串参数 `COMMIT_SHA`，可选 `BRANCH_NAME`。按完整 SHA 检出并由 Git 插件记录实际提交。验证 Job 运行测试，打包 Job 归档制品。
4. 在「Jenkins → Job 管理」为同一项目和仓库关联两个 Job，均选「仅手动」。在「流水线」选择目标分支和两个 Job。若采用独立的「Git 推送」Job，使用仓库专属 Webhook 即可，无需重复设置密钥。
5. 打开「仓库管理 → 合并策略」，按项目要求启用工作项、评审和构建检查。需要回写时在流水线开启「回写 Git 提交检查状态」。在 GitHub 的目标分支规则中可将 `SDLC/main` 设为必需检查，目标不是 main 时替换为真实分支名。限制绕过规则的权限后，用一次未通过检查的 PR 验证保护规则。
6. 从功能分支向目标分支创建 PR。核对验证 Job 使用源分支最新提交，检查通过后再执行合并。GitHub 的冲突、草稿、审批及分支保护规则仍然生效。如果 GitHub 刚更新状态，等待下一轮同步或点击「同步合并请求」。
7. 核对打包 Job 使用 GitHub 确认的实际合并 SHA。若远端已合并但事件未送达，手动同步 PR 后可以点「执行打包」。选择成功打包的制品创建发布，部署测试环境，完成测试、审批与生产部署。回滚会使用同环境上一个成功版本并新增部署记录。详见 [Jenkins 配置](devops-jenkins.md) 与 [交付步骤](devops-delivery.md)。

## 5. 范围与故障排查

- 仅处理同仓库 PR，单个 PR 最多 50 个提交。Fork PR、超出范围的 PR 或超出 1 MiB 的差异请在 GitHub 查看。GitHub 原生审批与 SDLC 工作项评审独立生效。
- 显示已连接却找不到仓库时，检查个人 OAuth 的可访问范围、组织审批、服务账号的仓库选择和角色。账号都可读取代码后再导入。列表每页 50 个仓库。
- 推送已收到但未同步时，检查处理状态、服务账号权限与 GitHub 请求频率限制。密钥轮换后同步更新两端，反向代理应保留原始请求体和签名头。
- SDLC 的构建、打包和部署继续由 Jenkins 执行。已预留只读接口 `GET /api/v1/devops/repository-links/{rid}/github-actions/runs?head_sha={完整提交SHA}&page=1`。调用者须登录且能访问该项目，提交须已同步至对应仓库。每页最多 30 条，只返回匹配 SHA 的运行编号、名称、状态、结论及链接。不会触发 GitHub Actions，也不会将其结果自动作为 Jenkins 门禁。
