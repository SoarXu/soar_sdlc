# SDLC 接口文档

基于当前工作区的 FastAPI 路由与请求模型整理，适用于开发、测试和系统对接。

## 接入

- 本地 API 基地址为 `http://127.0.0.1:8000/api/v1`。下方路径均相对 `/api/v1`，部署时替换主机地址。
- 服务启动后可在 [Swagger UI](http://127.0.0.1:8000/docs) 查看请求和响应模型，也可读取 [OpenAPI JSON](http://127.0.0.1:8000/openapi.json)。
- JSON 请求使用 `Content-Type: application/json`。需要登录时发送 `Authorization: Bearer <access_token>`。
- `GET /health` 返回 `{"status":"ok"}`。`GET /version` 返回 `app_version` 和 `environment`。

### 登录与查询示例

```bash
curl -X POST 'http://127.0.0.1:8000/api/v1/auth/login' \
  -H 'Content-Type: application/json' \
  -d '{"username":"your-username","password":"your-password"}'

curl 'http://127.0.0.1:8000/api/v1/projects/42/requirements?page=1&page_size=10' \
  -H 'Authorization: Bearer <access_token>'
```

登录成功返回 `access_token`、`token_type`、`user_id`、`username`、`full_name` 和 `must_change_password`。改密接口接收 `current_password` 和 `new_password`，成功返回 HTTP 204。LDAP 账号的密码由目录服务管理。

项目下的迭代、需求、任务、测试用例、测试单和缺陷分页接口默认 `page=1`、`page_size=10`，响应包含 `items` 和 `total`。筛选字段按接口查阅。项目总列表直接返回数组。

### 响应与错误

成功响应可为对象、数组或文件。HTTP 204 的响应体为空。服务对业务 HTTP 异常和请求参数校验错误返回 `detail.code` 与 `detail.message`，部分业务错误还提供额外字段。

```json
{
  "detail": {
    "code": "REQUEST_VALIDATION_ERROR",
    "message": "请求参数不符合要求"
  }
}
```

| HTTP 状态         | 含义                      |
| --------------- | ----------------------- |
| 200 / 201 / 204 | 成功，具体状态见接口表             |
| 400             | 请求不符合接口或业务规则            |
| 401             | 认证失败                    |
| 403             | 缺少所需权限                  |
| 404             | 路径或业务资源不存在              |
| 409             | 操作与当前资源状态冲突             |
| 422             | 请求参数校验失败                |
| 503             | 依赖服务暂不可用，例如登录时 LDAP 不可用 |

### Excel 导入与导出

| 业务   | 模板                                  | 预览及提交                                                                                                                                                                                                 |
| ---- | ----------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 需求   | `GET /requirements/import/template` | `POST /requirements/import/preview` 上传 `file`，可带 `project_id`、`duplicate_strategy` 和 JSON 字符串 `decisions`。提交至 `POST /requirements/import/commit` 时同时传入预览返回的 `preview_token` 和所选 `duplicate_strategy`。 |
| 测试用例 | `GET /test-cases/import/template`   | `POST /test-cases/import/preview` 和 `POST /test-cases/import/commit` 均需要 `project_id` 和 `file`，可带 `default_requirement_id` 及 JSON 字符串 `requirement_overrides`。提交还可指定 `duplicate_strategy`，默认 `skip`。  |

上传使用 `multipart/form-data`。需求导出和两类模板下载返回 Excel 文件。测试用例模板与操作示例见 [测试用例导入说明](test-case-import.md)。

## 接口索引

“登录”“管理员”“可选身份”对应路由声明的鉴权依赖。“未声明”表示路由未声明登录依赖。项目成员权限、资源范围、工作流状态等业务限制由各接口执行。标为“可选身份”的接口仍可能要求身份方可完成操作。

参数按路径、查询、请求头、表单或 JSON 标注。带 `=` 的参数显示默认值，`None` 表示省略时采用空值。响应模型的字段、类型和嵌套关系可在 Swagger UI 中查阅。“未声明响应模型”表示该接口未定义响应结构。

## 健康检查与版本

| 方法  | 路径         | 请求参数 | 路由鉴权 | 成功响应     |
| --- | ---------- | ---- | ---- | -------- |
| GET | `/health`  | —    | 未声明  | 200 状态对象 |
| GET | `/version` | —    | 未声明  | 200 版本对象 |

## 登录与密码

| 方法   | 路径                      | 请求参数                                  | 路由鉴权 | 成功响应                |
| ---- | ----------------------- | ------------------------------------- | ---- | ------------------- |
| POST | `/auth/login`           | JSON `payload: LoginRequest`          | 未声明  | 200 `TokenResponse` |
| POST | `/auth/change-password` | JSON `payload: ChangePasswordRequest` | 登录   | 204 空响应体            |

## 内部 MCP 网关

供内部网关使用。请求携带网关用户 Bearer 令牌和客户端密钥请求头 X-SDLC-MCP-Client-Secret。成功返回短期 SDLC 令牌，响应包含 access_token、expires_in（秒）和 token_type。此接口不出现在 Swagger UI 中。

| 方法   | 路径                             | 请求参数                                     | 路由鉴权 | 成功响应                   |
| ---- | ------------------------------ | ---------------------------------------- | ---- | ---------------------- |
| POST | `/internal/mcp/token-exchange` | 请求头 `x-sdlc-mcp-client-secret: str = ''` | 网关凭据 | 200 `McpTokenResponse` |

## 用户

| 方法    | 路径                                | 请求参数                                                         | 路由鉴权 | 成功响应                       |
| ----- | --------------------------------- | ------------------------------------------------------------ | ---- | -------------------------- |
| GET   | `/users`                          | —                                                            | 登录   | 200 `list[UserRead]`       |
| POST  | `/users`                          | JSON `payload: UserCreate`                                   | 管理员  | 201 `UserPasswordResponse` |
| PUT   | `/users/{user_id}/system-admin`   | 路径 `user_id: int`<br />JSON `payload: UserSystemAdminUpdate` | 管理员  | 200 `UserRead`             |
| PATCH | `/users/{user_id}`                | 路径 `user_id: int`<br />JSON `payload: UserUpdate`            | 管理员  | 200 `UserRead`             |
| POST  | `/users/{user_id}/reset-password` | 路径 `user_id: int`                                            | 管理员  | 200 `UserPasswordResponse` |

## LDAP 管理

| 方法   | 路径                             | 请求参数                                                                                                                                                                                                                            | 路由鉴权 | 成功响应                    |
| ---- | ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---- | ----------------------- |
| GET  | `/admin/ldap`                  | —                                                                                                                                                                                                                               | 管理员  | 200 `LdapConfigRead`    |
| PUT  | `/admin/ldap`                  | JSON `payload: LdapConfigWrite`                                                                                                                                                                                                 | 管理员  | 200 `LdapConfigRead`    |
| POST | `/admin/ldap/test`             | —                                                                                                                                                                                                                               | 管理员  | 200 `LdapTestResult`    |
| GET  | `/admin/ldap/directory-users`  | 查询 `q: str \| None = None (max_length=100)`, `cursor: str \| None = None (max_length=2048)`, `page_size: int = 50 (ge=1, le=200)`, `user_base_dn: str \| None = None (max_length=512)`, `exclude_disabled: bool \| None = None` | 管理员  | 200 `LdapDirectoryPage` |
| GET  | `/admin/ldap/bind-users`       | —                                                                                                                                                                                                                               | 管理员  | 200 `list[UserRead]`    |
| POST | `/admin/ldap/sync`             | JSON `payload: LdapSyncRequest`                                                                                                                                                                                                 | 管理员  | 200 `LdapSyncResponse`  |
| POST | `/admin/ldap/sync-bound-users` | —                                                                                                                                                                                                                               | 管理员  | 200 `LdapSyncResponse`  |
| GET  | `/admin/ldap/sync-runs`        | 查询 `page: int = 1 (ge=1)`, `page_size: int = 20 (ge=1, le=100)`                                                                                                                                                                 | 管理员  | 200 `LdapSyncRunPage`   |

## 目录

| 方法  | 路径                     | 请求参数                                        | 路由鉴权 | 成功响应                           |
| --- | ---------------------- | ------------------------------------------- | ---- | ------------------------------ |
| GET | `/directory/proposers` | 查询 `q: str \| None = None (max_length=100)` | 登录   | 200 `list[LdapProposerOption]` |

## 角色

| 方法     | 路径                 | 请求参数                                              | 路由鉴权 | 成功响应                 |
| ------ | ------------------ | ------------------------------------------------- | ---- | -------------------- |
| GET    | `/roles`           | —                                                 | 未声明  | 200 `list[RoleRead]` |
| POST   | `/roles`           | JSON `payload: RoleCreate`                        | 管理员  | 201 `RoleRead`       |
| PUT    | `/roles/{role_id}` | 路径 `role_id: int`<br />JSON `payload: RoleUpdate` | 管理员  | 200 `RoleRead`       |
| DELETE | `/roles/{role_id}` | 路径 `role_id: int`                                 | 管理员  | 204 空响应体             |

## 处理人规则

| 方法    | 路径                                           | 请求参数                                                              | 路由鉴权 | 成功响应                                   |
| ----- | -------------------------------------------- | ----------------------------------------------------------------- | ---- | -------------------------------------- |
| GET   | `/assignee-rule-configs`                     | —                                                                 | 未声明  | 200 `list[AssigneeRuleConfigRead]`     |
| GET   | `/assignee-rule-configs/project-options`     | —                                                                 | 未声明  | 200 `list[AssigneeRuleConfigRead]`     |
| GET   | `/assignee-rule-configs/template-sources`    | —                                                                 | 未声明  | 200 `list[WorkflowTemplateSourceRead]` |
| POST  | `/assignee-rule-configs`                     | JSON `payload: AssigneeRuleConfigCreate`                          | 管理员  | 201 `AssigneeRuleConfigRead`           |
| PATCH | `/assignee-rule-configs/{config_id}`         | 路径 `config_id: int`<br />JSON `payload: AssigneeRuleConfigUpdate` | 管理员  | 200 `AssigneeRuleConfigRead`           |
| POST  | `/assignee-rule-configs/{config_id}/enable`  | 路径 `config_id: int`                                               | 管理员  | 200 `AssigneeRuleConfigRead`           |
| POST  | `/assignee-rule-configs/{config_id}/disable` | 路径 `config_id: int`                                               | 管理员  | 200 `AssigneeRuleConfigRead`           |

## 仪表盘

| 方法  | 路径                           | 请求参数                                                                                                                                                                                                                                                                                                                                                 | 路由鉴权 | 成功响应                    |
| --- | ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---- | ----------------------- |
| GET | `/dashboard/summary`         | —                                                                                                                                                                                                                                                                                                                                                    | 未声明  | 200 `DashboardSummary`  |
| GET | `/dashboard/workbench`       | —                                                                                                                                                                                                                                                                                                                                                    | 登录   | 200 `WorkbenchResponse` |
| GET | `/dashboard/workbench/items` | 查询 `page: int = 1 (ge=1)`, `page_size: int = 20 (ge=1, le=100)`, `keyword: str \| None = None`, `project_ids: list[int] \| None = None`, `iteration_ids: list[int] \| None = None`, `object_types: list[str] \| None = None`, `state_ids: list[int] \| None = None`, `priorities: list[str] \| None = None`, `handler_ids: list[int] \| None = None` | 登录   | 200 `WorkbenchItemPage` |

## 通知

| 方法  | 路径               | 请求参数 | 路由鉴权 | 成功响应                         |
| --- | ---------------- | ---- | ---- | ---------------------------- |
| GET | `/notifications` | —    | 登录   | 200 `list[NotificationRead]` |

## 异常规则

| 方法     | 路径                           | 请求参数                                                       | 路由鉴权 | 成功响应                          |
| ------ | ---------------------------- | ---------------------------------------------------------- | ---- | ----------------------------- |
| GET    | `/exception-rules`           | —                                                          | 登录   | 200 `list[ExceptionRuleRead]` |
| POST   | `/exception-rules`           | JSON `payload: ExceptionRuleCreate`                        | 登录   | 201 `ExceptionRuleRead`       |
| PATCH  | `/exception-rules/{rule_id}` | 路径 `rule_id: int`<br />JSON `payload: ExceptionRuleUpdate` | 登录   | 200 `ExceptionRuleRead`       |
| DELETE | `/exception-rules/{rule_id}` | 路径 `rule_id: int`                                          | 登录   | 204 空响应体                      |

## 对象关注

| 方法     | 路径                | 请求参数                                     | 路由鉴权 | 成功响应                  |
| ------ | ----------------- | ---------------------------------------- | ---- | --------------------- |
| GET    | `/object-watches` | 查询 `object_type: str`, `object_id: int`  | 登录   | 200 `ObjectWatchRead` |
| POST   | `/object-watches` | JSON `payload: ObjectWatchToggleRequest` | 登录   | 200 `ObjectWatchRead` |
| DELETE | `/object-watches` | 查询 `object_type: str`, `object_id: int`  | 登录   | 204 空响应体              |

## 工作项

| 方法  | 路径                       | 请求参数 | 路由鉴权 | 成功响应                   |
| --- | ------------------------ | ---- | ---- | ---------------------- |
| GET | `/work-items/unassigned` | —    | 可选身份 | 200 `WorkItemListRead` |

## 工作项评论

| 方法   | 路径                                  | 请求参数                                    | 路由鉴权 | 成功响应                                       |
| ---- | ----------------------------------- | --------------------------------------- | ---- | ------------------------------------------ |
| GET  | `/work-item-comments`               | 查询 `object_type: str`, `object_id: int` | 登录   | 200 `WorkItemCommentListRead`              |
| GET  | `/work-item-comments/mention-users` | 查询 `object_type: str`, `object_id: int` | 登录   | 200 `list[WorkItemCommentMentionUserRead]` |
| POST | `/work-item-comments`               | JSON `payload: WorkItemCommentCreate`   | 登录   | 201 `WorkItemCommentRead`                  |

## 项目集

| 方法     | 路径                                         | 请求参数                                                                           | 路由鉴权 | 成功响应                            |
| ------ | ------------------------------------------ | ------------------------------------------------------------------------------ | ---- | ------------------------------- |
| GET    | `/programs`                                | —                                                                              | 未声明  | 200 `list[ProgramRead]`         |
| GET    | `/programs/tree`                           | —                                                                              | 未声明  | 200 `list[ProgramTreeRead]`     |
| GET    | `/programs/status-options`                 | —                                                                              | 未声明  | 200 `list[ProgramStatusOption]` |
| POST   | `/programs`                                | JSON `payload: ProgramCreate`                                                  | 登录   | 200 `ProgramRead`               |
| PATCH  | `/programs/{program_id}`                   | 路径 `program_id: int`<br />JSON `payload: ProgramUpdate`                        | 登录   | 200 `ProgramRead`               |
| GET    | `/programs/{program_id}/status-operations` | 路径 `program_id: int`                                                           | 未声明  | 200 `list[StatusOperationRead]` |
| POST   | `/programs/{program_id}/start`             | 路径 `program_id: int`<br />JSON `payload: StatusOperationCreate \| None = None` | 登录   | 200 `ProgramRead`               |
| POST   | `/programs/{program_id}/suspend`           | 路径 `program_id: int`<br />JSON `payload: StatusOperationCreate \| None = None` | 登录   | 200 `ProgramRead`               |
| POST   | `/programs/{program_id}/close`             | 路径 `program_id: int`<br />JSON `payload: StatusOperationCreate \| None = None` | 登录   | 200 `ProgramRead`               |
| POST   | `/programs/{program_id}/activate`          | 路径 `program_id: int`<br />JSON `payload: StatusOperationCreate \| None = None` | 登录   | 200 `ProgramRead`               |
| DELETE | `/programs/{program_id}`                   | 路径 `program_id: int`                                                           | 登录   | 204 空响应体                        |

## 项目

| 方法     | 路径                                         | 请求参数                                                                                                                                                                                                                                                                                        | 路由鉴权 | 成功响应                            |
| ------ | ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---- | ------------------------------- |
| GET    | `/projects`                                | 查询 `assignee_rule_config_id: int \| None = None`                                                                                                                                                                                                                                            | 可选身份 | 200 `list[ProjectRead]`         |
| POST   | `/projects/members/batch`                  | JSON `payload: ProjectMembersBatchRequest`                                                                                                                                                                                                                                                  | 可选身份 | 200 `ProjectMembersBatchRead`   |
| GET    | `/projects/{project_id}`                   | 路径 `project_id: int`                                                                                                                                                                                                                                                                        | 可选身份 | 200 `ProjectRead`               |
| GET    | `/projects/{project_id}/members`           | 路径 `project_id: int`                                                                                                                                                                                                                                                                        | 可选身份 | 200 `list[ProjectMemberRead]`   |
| PUT    | `/projects/{project_id}/members`           | 路径 `project_id: int`<br />JSON `payload: list[ProjectMemberCreate]`                                                                                                                                                                                                                         | 可选身份 | 200 `list[ProjectMemberRead]`   |
| GET    | `/projects/{project_id}/iterations`        | 路径 `project_id: int`<br />查询 `page: int = 1`, `page_size: int = 10`, `keyword: str \| None = None`, `current_state_id: int \| None = None`, `owner_id: int \| None = None`                                                                                                                  | 可选身份 | 200 `ProjectIterationPage`      |
| GET    | `/projects/{project_id}/requirements`      | 路径 `project_id: int`<br />查询 `page: int = 1`, `page_size: int = 10`, `keyword: str \| None = None`, `current_state_id: int \| None = None`, `owner_id: int \| None = None`, `iteration_id: int \| None = None`, `unfinished_work_items: bool = False`                                       | 可选身份 | 200 `ProjectRequirementPage`    |
| GET    | `/projects/{project_id}/tasks`             | 路径 `project_id: int`<br />查询 `page: int = 1`, `page_size: int = 10`, `keyword: str \| None = None`, `current_state_id: int \| None = None`, `owner_id: int \| None = None`, `requirement_id: int \| None = None`, `iteration_id: int \| None = None`, `unfinished_work_items: bool = False` | 可选身份 | 200 `ProjectTaskPage`           |
| GET    | `/projects/{project_id}/test-cases`        | 路径 `project_id: int`<br />查询 `page: int = 1`, `page_size: int = 10`, `keyword: str \| None = None`, `result: str \| None = None`, `requirement_id: int \| None = None`                                                                                                                      | 可选身份 | 200 `ProjectTestCasePage`       |
| GET    | `/projects/{project_id}/test-runs`         | 路径 `project_id: int`<br />查询 `page: int = 1`, `page_size: int = 10`, `keyword: str \| None = None`, `status: str \| None = None`, `owner_id: int \| None = None`, `iteration_id: int \| None = None`                                                                                        | 可选身份 | 200 `ProjectTestRunPage`        |
| GET    | `/projects/{project_id}/bugs`              | 路径 `project_id: int`<br />查询 `page: int = 1`, `page_size: int = 10`, `keyword: str \| None = None`, `current_state_id: int \| None = None`, `owner_id: int \| None = None`, `iteration_id: int \| None = None`, `unfinished_work_items: bool = False`                                       | 可选身份 | 200 `ProjectBugPage`            |
| POST   | `/projects`                                | JSON `payload: ProjectCreate`                                                                                                                                                                                                                                                               | 可选身份 | 200 `ProjectRead`               |
| PATCH  | `/projects/{project_id}`                   | 路径 `project_id: int`<br />JSON `payload: ProjectUpdate`                                                                                                                                                                                                                                     | 可选身份 | 200 `ProjectRead`               |
| GET    | `/projects/{project_id}/status-operations` | 路径 `project_id: int`                                                                                                                                                                                                                                                                        | 可选身份 | 200 `list[StatusOperationRead]` |
| GET    | `/projects/{project_id}/audit-logs`        | 路径 `project_id: int`                                                                                                                                                                                                                                                                        | 可选身份 | 200 `list[AuditLogRead]`        |
| POST   | `/projects/{project_id}/start`             | 路径 `project_id: int`<br />JSON `payload: StatusOperationCreate \| None = None`                                                                                                                                                                                                              | 可选身份 | 200 `ProjectRead`               |
| POST   | `/projects/{project_id}/suspend`           | 路径 `project_id: int`<br />JSON `payload: StatusOperationCreate \| None = None`                                                                                                                                                                                                              | 可选身份 | 200 `ProjectRead`               |
| POST   | `/projects/{project_id}/close`             | 路径 `project_id: int`<br />JSON `payload: StatusOperationCreate \| None = None`                                                                                                                                                                                                              | 可选身份 | 200 `ProjectRead`               |
| POST   | `/projects/{project_id}/activate`          | 路径 `project_id: int`<br />JSON `payload: StatusOperationCreate \| None = None`                                                                                                                                                                                                              | 可选身份 | 200 `ProjectRead`               |
| DELETE | `/projects/{project_id}`                   | 路径 `project_id: int`                                                                                                                                                                                                                                                                        | 可选身份 | 204 空响应体                        |


## 业务组件

| 方法    | 路径                                                                                                                   | 请求参数                                                                                                                          | 路由鉴权 | 成功响应                              |
| ----- | -------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- | ---- | --------------------------------- |
| GET   | `/projects/{project_id}/business-components`                                                                         | 路径 `project_id: int`                                                                                                          | 可选身份 | 200 `list[BusinessComponentRead]` |
| POST  | `/projects/{project_id}/business-components/from-project`                                                            | 路径 `project_id: int`<br />JSON `payload: BusinessComponentCreateFromProject`                                                  | 可选身份 | 201 `BusinessComponentRead`       |
| PUT   | `/projects/{project_id}/business-components/{component_id}/members`                                                  | 路径 `project_id: int`, `component_id: int`<br />JSON `payload: list[BusinessComponentMemberWrite]`                             | 可选身份 | 200 `BusinessComponentRead`       |
| PATCH | `/projects/{project_id}/business-components/{component_id}`                                                          | 路径 `project_id: int`, `component_id: int`<br />JSON `payload: BusinessComponentUpdate`                                        | 可选身份 | 200 `BusinessComponentRead`       |
| GET   | `/projects/{project_id}/business-components/{component_id}/transition-routes`                                        | 路径 `project_id: int`, `component_id: int`                                                                                     | 可选身份 | 200 未声明响应模型                       |
| PUT   | `/projects/{project_id}/business-components/{component_id}/transition-routes`                                        | 路径 `project_id: int`, `component_id: int`<br />JSON `payload: list[BusinessComponentTransitionRouteWrite]`                    | 可选身份 | 200 未声明响应模型                       |
| POST  | `/projects/{project_id}/business-components/{component_id}/work-items/{object_type}/{object_id}/workflow-migrations` | 路径 `project_id: int`, `component_id: int`, `object_type: str`, `object_id: int`<br />JSON `payload: WorkflowMigrationRequest` | 可选身份 | 200 未声明响应模型                       |

## 迭代

| 方法     | 路径                                                         | 请求参数                                                                       | 路由鉴权 | 成功响应                                |
| ------ | ---------------------------------------------------------- | -------------------------------------------------------------------------- | ---- | ----------------------------------- |
| GET    | `/iterations`                                              | 查询 `project_id: int \| None = None`                                        | 未声明  | 200 `list[IterationRead]`           |
| POST   | `/iterations`                                              | JSON `payload: IterationCreate`                                            | 可选身份 | 200 `IterationRead`                 |
| PATCH  | `/iterations/{iteration_id}`                               | 路径 `iteration_id: int`<br />JSON `payload: IterationUpdate`                | 可选身份 | 200 `IterationRead`                 |
| GET    | `/iterations/{iteration_id}/detail`                        | 路径 `iteration_id: int`                                                     | 登录   | 200 未声明响应模型                         |
| GET    | `/iterations/{iteration_id}/status-operations`             | 路径 `iteration_id: int`                                                     | 可选身份 | 200 `list[StatusOperationRead]`     |
| POST   | `/iterations/{iteration_id}/defer-work-items`              | 路径 `iteration_id: int`<br />JSON `payload: DeferIterationWorkItemsRequest` | 登录   | 200 `DeferIterationWorkItemsResult` |
| GET    | `/iterations/{iteration_id}/available-requirements`        | 路径 `iteration_id: int`                                                     | 登录   | 200 未声明响应模型                         |
| POST   | `/iterations/{iteration_id}/requirements`                  | 路径 `iteration_id: int`<br />JSON `payload: LinkRequirementsRequest`        | 登录   | 200 未声明响应模型                         |
| DELETE | `/iterations/{iteration_id}/requirements/{requirement_id}` | 路径 `iteration_id: int`, `requirement_id: int`                              | 登录   | 204 空响应体                            |
| GET    | `/iterations/{iteration_id}/available-tasks`               | 路径 `iteration_id: int`                                                     | 登录   | 200 未声明响应模型                         |
| POST   | `/iterations/{iteration_id}/tasks`                         | 路径 `iteration_id: int`<br />JSON `payload: LinkTasksRequest`               | 登录   | 200 未声明响应模型                         |
| POST   | `/iterations/{iteration_id}/bugs`                          | 路径 `iteration_id: int`<br />JSON `payload: LinkBugsRequest`                | 登录   | 200 未声明响应模型                         |
| DELETE | `/iterations/{iteration_id}/tasks/{task_id}`               | 路径 `iteration_id: int`, `task_id: int`                                     | 登录   | 204 空响应体                            |
| DELETE | `/iterations/{iteration_id}`                               | 路径 `iteration_id: int`                                                     | 可选身份 | 204 空响应体                            |

## 需求

| 方法     | 路径                                                 | 请求参数                                                                                                                              | 路由鉴权 | 成功响应                                 |
| ------ | -------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- | ---- | ------------------------------------ |
| GET    | `/requirements/export`                             | 查询 `project_id: int`                                                                                                              | 可选身份 | 200 Excel 文件                         |
| GET    | `/requirements/import/proposers`                   | 查询 `q: str = ''`                                                                                                                  | 可选身份 | 200 未声明响应模型                          |
| GET    | `/requirements`                                    | —                                                                                                                                 | 可选身份 | 200 `list[RequirementRead]`          |
| GET    | `/requirements/import/template`                    | 查询 `project_id: int \| None = None`                                                                                               | 未声明  | 200 Excel 文件                         |
| POST   | `/requirements/import/preview`                     | 表单 `project_id: int \| None = None`, `duplicate_strategy: str = 'update_existing'`, `decisions: str = '[]'`, `file: UploadFile`   | 可选身份 | 200 `RequirementImportPreviewRead`   |
| POST   | `/requirements/import/commit`                      | 表单 `duplicate_strategy: str`, `preview_token: str`, `decisions: str = '[]'`, `project_id: int \| None = None`, `file: UploadFile` | 可选身份 | 200 `RequirementImportCommitRead`    |
| GET    | `/requirements/{requirement_id}`                   | 路径 `requirement_id: int`                                                                                                          | 可选身份 | 200 `RequirementRead`                |
| GET    | `/requirements/{requirement_id}/validation-cases`  | 路径 `requirement_id: int`                                                                                                          | 登录   | 200 `RequirementValidationCasesRead` |
| POST   | `/requirements`                                    | JSON `payload: RequirementCreate`                                                                                                 | 可选身份 | 200 `RequirementRead`                |
| PATCH  | `/requirements/{requirement_id}`                   | 路径 `requirement_id: int`<br />JSON `payload: RequirementUpdate`                                                                   | 可选身份 | 200 `RequirementRead`                |
| GET    | `/requirements/{requirement_id}/status-operations` | 路径 `requirement_id: int`                                                                                                          | 可选身份 | 200 `list[StatusOperationRead]`      |
| GET    | `/requirements/{requirement_id}/audit-logs`        | 路径 `requirement_id: int`                                                                                                          | 可选身份 | 200 `list[AuditLogRead]`             |
| DELETE | `/requirements/{requirement_id}`                   | 路径 `requirement_id: int`                                                                                                          | 可选身份 | 204 空响应体                             |

## 任务

| 方法     | 路径                                   | 请求参数                                                             | 路由鉴权 | 成功响应                            |
| ------ | ------------------------------------ | ---------------------------------------------------------------- | ---- | ------------------------------- |
| GET    | `/tasks`                             | —                                                                | 可选身份 | 200 `list[TaskRead]`            |
| POST   | `/tasks/linked`                      | JSON `payload: LinkedTaskCreate`                                 | 可选身份 | 201 `TaskRead`                  |
| GET    | `/tasks/{task_id}`                   | 路径 `task_id: int`                                                | 可选身份 | 200 `TaskRead`                  |
| POST   | `/tasks`                             | JSON `payload: TaskCreate`                                       | 可选身份 | 200 `TaskRead`                  |
| GET    | `/tasks/{task_id}/children`          | 路径 `task_id: int`<br />查询 `page: int = 1`, `page_size: int = 20` | 可选身份 | 200 `TaskPageRead`              |
| PATCH  | `/tasks/{task_id}`                   | 路径 `task_id: int`<br />JSON `payload: TaskUpdate`                | 可选身份 | 200 `TaskRead`                  |
| GET    | `/tasks/{task_id}/status-operations` | 路径 `task_id: int`                                                | 可选身份 | 200 `list[StatusOperationRead]` |
| GET    | `/tasks/{task_id}/audit-logs`        | 路径 `task_id: int`                                                | 可选身份 | 200 `list[AuditLogRead]`        |
| DELETE | `/tasks/{task_id}`                   | 路径 `task_id: int`                                                | 可选身份 | 204 空响应体                        |

## 测试用例

| 方法     | 路径                                      | 请求参数                                                                                                                                                                                              | 路由鉴权 | 成功响应                              |
| ------ | --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---- | --------------------------------- |
| GET    | `/test-cases`                           | —                                                                                                                                                                                                 | 可选身份 | 200 `list[TestCaseRead]`          |
| POST   | `/test-cases`                           | JSON `payload: TestCaseCreate`                                                                                                                                                                    | 可选身份 | 200 `TestCaseRead`                |
| GET    | `/test-cases/import/template`           | 查询 `project_id: int`                                                                                                                                                                              | 可选身份 | 200 Excel 文件                      |
| POST   | `/test-cases/import/preview`            | 表单 `project_id: int (gt=0)`, `default_requirement_id: int \| None = None (gt=0)`, `requirement_overrides: str = '{}' (max_length=200000)`, `file: UploadFile`                                     | 可选身份 | 200 未声明响应模型                       |
| POST   | `/test-cases/import/commit`             | 表单 `project_id: int (gt=0)`, `default_requirement_id: int \| None = None (gt=0)`, `requirement_overrides: str = '{}' (max_length=200000)`, `duplicate_strategy: str = 'skip'`, `file: UploadFile` | 可选身份 | 200 未声明响应模型                       |
| GET    | `/test-cases/{test_case_id}`            | 路径 `test_case_id: int`                                                                                                                                                                            | 可选身份 | 200 `TestCaseRead`                |
| PATCH  | `/test-cases/{test_case_id}`            | 路径 `test_case_id: int`<br />JSON `payload: TestCaseUpdate`                                                                                                                                        | 可选身份 | 200 `TestCaseRead`                |
| GET    | `/test-cases/{test_case_id}/executions` | 路径 `test_case_id: int`                                                                                                                                                                            | 可选身份 | 200 `list[TestCaseExecutionRead]` |
| POST   | `/test-cases/{test_case_id}/executions` | 路径 `test_case_id: int`<br />JSON `payload: TestCaseExecutionCreate`                                                                                                                               | 可选身份 | 200 `TestCaseExecutionRead`       |
| POST   | `/test-cases/{test_case_id}/bugs`       | 路径 `test_case_id: int`<br />JSON `payload: BugFromTestCaseRequest`                                                                                                                                | 可选身份 | 200 `BugRead`                     |
| DELETE | `/test-cases/{test_case_id}`            | 路径 `test_case_id: int`                                                                                                                                                                            | 可选身份 | 204 空响应体                          |

## 测试单与执行

| 方法     | 路径                                                                | 请求参数                                                                 | 路由鉴权 | 成功响应                              |
| ------ | ----------------------------------------------------------------- | -------------------------------------------------------------------- | ---- | --------------------------------- |
| GET    | `/test-runs`                                                      | —                                                                    | 可选身份 | 200 `list[TestRunRead]`           |
| GET    | `/test-runs/{test_run_id}`                                        | 路径 `test_run_id: int`                                                | 可选身份 | 200 `TestRunDetailRead`           |
| POST   | `/test-runs`                                                      | JSON `payload: TestRunCreate`                                        | 可选身份 | 200 `TestRunRead`                 |
| PATCH  | `/test-runs/{test_run_id}`                                        | 路径 `test_run_id: int`<br />JSON `payload: TestRunUpdate`             | 可选身份 | 200 `TestRunRead`                 |
| DELETE | `/test-runs/{test_run_id}`                                        | 路径 `test_run_id: int`                                                | 可选身份 | 204 空响应体                          |
| POST   | `/test-runs/{test_run_id}/complete`                               | 路径 `test_run_id: int`<br />JSON `payload: TestRunCompleteRequest`    | 可选身份 | 200 `TestRunRead`                 |
| POST   | `/test-runs/{test_run_id}/reopen`                                 | 路径 `test_run_id: int`                                                | 可选身份 | 200 `TestRunRead`                 |
| POST   | `/test-runs/{test_run_id}/cases`                                  | 路径 `test_run_id: int`<br />JSON `payload: SelectTestCasesRequest`    | 可选身份 | 200 `list[TestRunCaseRead]`       |
| POST   | `/test-runs/{test_run_id}/execution-sessions`                     | 路径 `test_run_id: int`                                                | 可选身份 | 200 `TestRunExecutionSessionRead` |
| POST   | `/test-runs/{test_run_id}/execution-sessions/{session_id}/finish` | 路径 `test_run_id: int`, `session_id: int`                             | 可选身份 | 200 `TestRunExecutionSessionRead` |
| PATCH  | `/test-run-cases/{run_case_id}`                                   | 路径 `run_case_id: int`<br />JSON `payload: TestRunCaseUpdate`         | 可选身份 | 200 `TestRunCaseRead`             |
| GET    | `/test-run-cases`                                                 | 查询 `test_run_id: int \| None = None (gt=0)`                          | 登录   | 200 `list[TestRunCaseRead]`       |
| POST   | `/test-run-cases/{run_case_id}/bugs`                              | 路径 `run_case_id: int`<br />JSON `payload: BugFromTestRunCaseRequest` | 可选身份 | 200 `BugRead`                     |

## 缺陷

| 方法     | 路径                                  | 请求参数                                            | 路由鉴权 | 成功响应                            |
| ------ | ----------------------------------- | ----------------------------------------------- | ---- | ------------------------------- |
| GET    | `/bugs`                             | —                                               | 可选身份 | 200 `list[BugRead]`             |
| POST   | `/bugs`                             | JSON `payload: BugCreate`                       | 可选身份 | 200 `BugRead`                   |
| GET    | `/bugs/{bug_id}`                    | 路径 `bug_id: int`                                | 可选身份 | 200 `BugRead`                   |
| GET    | `/bugs/{bug_id}/validation-context` | 路径 `bug_id: int`                                | 登录   | 200 `BugValidationContextRead`  |
| PATCH  | `/bugs/{bug_id}`                    | 路径 `bug_id: int`<br />JSON `payload: BugUpdate` | 可选身份 | 200 `BugRead`                   |
| GET    | `/bugs/{bug_id}/status-operations`  | 路径 `bug_id: int`                                | 可选身份 | 200 `list[StatusOperationRead]` |
| DELETE | `/bugs/{bug_id}`                    | 路径 `bug_id: int`                                | 可选身份 | 204 空响应体                        |

## 缺陷类型

| 方法    | 路径                         | 请求参数                                                     | 路由鉴权 | 成功响应                    |
| ----- | -------------------------- | -------------------------------------------------------- | ---- | ----------------------- |
| GET   | `/bug-types`               | 查询 `include_disabled: bool = False`                      | 未声明  | 200 `list[BugTypeRead]` |
| POST  | `/bug-types`               | JSON `payload: BugTypeCreate`                            | 管理员  | 201 `BugTypeRead`       |
| PATCH | `/bug-types/{bug_type_id}` | 路径 `bug_type_id: int`<br />JSON `payload: BugTypeUpdate` | 管理员  | 200 `BugTypeRead`       |

## DevOps 与代码评审

| 方法     | 路径                                                            | 请求参数                                                                           | 路由鉴权 | 成功响应                                        |
| ------ | ------------------------------------------------------------- | ------------------------------------------------------------------------------ | ---- | ------------------------------------------- |
| GET    | `/devops/git-platforms`                                       | —                                                                              | 登录   | 200 `list[DevopsGitPlatformConnectionRead]` |
| POST   | `/devops/git-platforms`                                       | JSON `payload: DevopsGitPlatformConnectionCreate`                              | 管理员  | 201 `DevopsGitPlatformConnectionRead`       |
| POST   | `/devops/git-platforms/{connection_id}/test`                  | 路径 `connection_id: int`                                                        | 管理员  | 200 `DevopsGitPlatformConnectionRead`       |
| PUT    | `/devops/git-platforms/{connection_id}`                       | 路径 `connection_id: int`<br />JSON `payload: DevopsGitPlatformConnectionUpdate` | 管理员  | 200 `DevopsGitPlatformConnectionRead`       |
| DELETE | `/devops/git-platforms/{connection_id}`                       | 路径 `connection_id: int`                                                        | 管理员  | 204 空响应体                                    |
| GET    | `/devops/repositories`                                        | —                                                                              | 未声明  | 200 `list[DevopsRepositoryRead]`            |
| POST   | `/devops/repositories`                                        | JSON `payload: DevopsRepositoryCreate`                                         | 管理员  | 201 `DevopsRepositoryRead`                  |
| PUT    | `/devops/repositories/{repository_id}`                        | 路径 `repository_id: int`<br />JSON `payload: DevopsRepositoryUpdate`            | 管理员  | 200 `DevopsRepositoryRead`                  |
| DELETE | `/devops/repositories/{repository_id}`                        | 路径 `repository_id: int`                                                        | 管理员  | 204 空响应体                                    |
| GET    | `/devops/jenkins-jobs`                                        | —                                                                              | 未声明  | 200 `list[DevopsJenkinsJobRead]`            |
| GET    | `/devops/jenkins-builds`                                      | 查询 `job_id: int \| None = None`, `commit_sha: str \| None = None`              | 未声明  | 200 `list[DevopsJenkinsBuildRead]`          |
| POST   | `/devops/jenkins-builds`                                      | JSON `payload: DevopsJenkinsBuildCreate`                                       | 管理员  | 201 `DevopsJenkinsBuildRead`                |
| POST   | `/devops/jenkins/webhook`                                     | JSON `payload: dict[str, Any]`                                                 | 未声明  | 200 `DevopsJenkinsBuildRead`                |
| POST   | `/devops/jenkins-jobs`                                        | JSON `payload: DevopsJenkinsJobCreate`                                         | 管理员  | 201 `DevopsJenkinsJobRead`                  |
| PUT    | `/devops/jenkins-jobs/{job_id}`                               | 路径 `job_id: int`<br />JSON `payload: DevopsJenkinsJobUpdate`                   | 管理员  | 200 `DevopsJenkinsJobRead`                  |
| DELETE | `/devops/jenkins-jobs/{job_id}`                               | 路径 `job_id: int`                                                               | 管理员  | 204 空响应体                                    |
| GET    | `/devops/commits`                                             | 查询 `object_type: str \| None = None`, `object_id: int \| None = None`          | 未声明  | 200 `list[DevopsCommitRead]`                |
| GET    | `/devops/commits/{commit_id}`                                 | 路径 `commit_id: int`                                                            | 未声明  | 200 `DevopsCommitDetail`                    |
| POST   | `/devops/commits`                                             | JSON `payload: DevopsCommitIngest`                                             | 管理员  | 201 `DevopsCommitRead`                      |
| POST   | `/devops/gitlab/webhook`                                      | JSON `payload: dict[str, Any]`                                                 | 未声明  | 200 `list[DevopsCommitRead]`                |
| GET    | `/devops/review-tasks`                                        | 查询 `status_value: str \| None = None`                                          | 未声明  | 200 未声明响应模型                                 |
| POST   | `/devops/commits/{commit_id}/reviewed`                        | 路径 `commit_id: int`<br />JSON `payload: DevopsReviewRequest`                   | 管理员  | 200 `DevopsCommitRead`                      |
| GET    | `/devops/work-item-reviews`                                   | —                                                                              | 登录   | 200 `list[WorkItemReviewRoundRead]`         |
| POST   | `/devops/work-item-reviews/{object_type}/{object_id}/submit`  | 路径 `object_type: str`, `object_id: int`                                        | 登录   | 200 `WorkItemReviewRoundRead`               |
| GET    | `/devops/work-item-reviews/{object_type}/{object_id}/context` | 路径 `object_type: str`, `object_id: int`                                        | 登录   | 200 `WorkItemReviewContextRead`             |
| POST   | `/devops/work-item-reviews/{review_round_id}/decision`        | 路径 `review_round_id: int`<br />JSON `payload: WorkItemReviewDecisionRequest`   | 登录   | 200 `WorkItemReviewRoundRead`               |


## 工作流定义

| 方法     | 路径                                                       | 请求参数                                                                                                   | 路由鉴权 | 成功响应                               |
| ------ | -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ | ---- | ---------------------------------- |
| GET    | `/workflow-definitions`                                  | 查询 `object_type: str \| None = None`, `scope_type: str \| None = None`, `scope_id: int \| None = None` | 未声明  | 200 `list[WorkflowDefinitionRead]` |
| POST   | `/workflow-definitions`                                  | JSON `payload: WorkflowDefinitionCreate`                                                               | 管理员  | 201 `WorkflowDefinitionRead`       |
| GET    | `/workflow-definitions/{definition_id}`                  | 路径 `definition_id: int`                                                                                | 未声明  | 200 `WorkflowGraphRead`            |
| PATCH  | `/workflow-definitions/{definition_id}`                  | 路径 `definition_id: int`<br />JSON `payload: WorkflowDefinitionUpdate`                                  | 管理员  | 200 `WorkflowDefinitionRead`       |
| PUT    | `/workflow-definitions/{definition_id}/graph`            | 路径 `definition_id: int`<br />JSON `payload: WorkflowGraphSave`                                         | 管理员  | 200 `WorkflowGraphRead`            |
| POST   | `/workflow-definitions/{definition_id}/apply-template`   | 路径 `definition_id: int`                                                                                | 管理员  | 200 `WorkflowGraphRead`            |
| GET    | `/workflow-definitions/{definition_id}/template-preview` | 路径 `definition_id: int`                                                                                | 管理员  | 200 `WorkflowTemplatePreviewRead`  |
| DELETE | `/workflow-definitions/{definition_id}`                  | 路径 `definition_id: int`                                                                                | 管理员  | 204 空响应体                           |

## 工作流运行

| 方法   | 路径                                                        | 请求参数                                                                                          | 路由鉴权 | 成功响应                                     |
| ---- | --------------------------------------------------------- | --------------------------------------------------------------------------------------------- | ---- | ---------------------------------------- |
| GET  | `/workflow-runtime/{object_type}/{object_id}/transitions` | 路径 `object_type: str`, `object_id: int`                                                       | 可选身份 | 200 `list[WorkflowTransitionActionRead]` |
| POST | `/workflow-runtime/transitions/batch`                     | JSON `payload: WorkflowTransitionBatchRequest`                                                | 可选身份 | 200 `WorkflowTransitionBatchRead`        |
| POST | `/workflow-runtime/assignments/batch`                     | JSON `payload: WorkflowBulkAssignmentRequest`                                                 | 可选身份 | 200 `WorkflowBulkAssignmentRead`         |
| POST | `/workflow-runtime/claims/batch`                          | JSON `payload: WorkflowBulkClaimRequest`                                                      | 可选身份 | 200 `WorkflowBulkClaimRead`              |
| POST | `/workflow-runtime/{object_type}/{object_id}/transition`  | 路径 `object_type: str`, `object_id: int`<br />JSON `payload: WorkflowTransitionExecuteRequest` | 可选身份 | 200 `WorkflowTransitionExecuteRead`      |

## 工作流组件

| 方法     | 路径                                    | 请求参数                                                                | 路由鉴权 | 成功响应                              |
| ------ | ------------------------------------- | ------------------------------------------------------------------- | ---- | --------------------------------- |
| GET    | `/workflow-components`                | —                                                                   | 未声明  | 200 `list[WorkflowComponentRead]` |
| POST   | `/workflow-components`                | JSON `payload: WorkflowComponentCreate`                             | 未声明  | 200 `WorkflowComponentRead`       |
| PATCH  | `/workflow-components/{component_id}` | 路径 `component_id: int`<br />JSON `payload: WorkflowComponentUpdate` | 未声明  | 200 `WorkflowComponentRead`       |
| DELETE | `/workflow-components/{component_id}` | 路径 `component_id: int`                                              | 未声明  | 204 空响应体                          |

## 工作流处理人

| 方法  | 路径                   | 请求参数 | 路由鉴权 | 成功响应                            |
| --- | -------------------- | ---- | ---- | ------------------------------- |
| GET | `/workflow-handlers` | —    | 未声明  | 200 `list[WorkflowHandlerRead]` |
