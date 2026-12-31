# SOAR SDLC

前后端分离的项目管理系统开发框架。

## 技术栈

- 后端：Python 3.11+、FastAPI、SQLAlchemy、Alembic、Pydantic、JWT，采用 MVC 分层
- 前端：Vue 3、Vite、Vue Router、Pinia、Axios、Element Plus
- 数据库：默认 SQLite，可切换 MySQL/PostgreSQL

## 目录

```text
backend/   FastAPI API 服务，MVC 后端结构
frontend/  Vue3 前端应用
docs/      设计文档
```

后端核心目录：

```text
backend/app/controllers/  Controller，负责 HTTP 路由和请求响应
backend/app/models/       Model，负责数据库实体
backend/app/views/        View，负责请求/响应数据结构
backend/app/services/     Service，负责业务逻辑
backend/app/db/           数据库连接和会话
backend/app/core/         配置、安全等基础能力
```

## 后端启动

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

接口文档：

```text
http://127.0.0.1:8000/docs
```

演示账号：

```text
admin / admin123
```

## 前端启动

```bash
cd frontend
npm install
npm run dev
```

前端地址：

```text
http://127.0.0.1:5173
```

开发环境中，`frontend/vite.config.js` 会把 `/api` 代理到 `http://127.0.0.1:8000`。

本地前后端启动时默认读取仓库根目录的 `VERSION`，格式为 `主版本.次版本.修订号`。修改后重启前后端。前端可用 `VITE_APP_VERSION`、后端可用 `APP_VERSION` 分别覆盖。来源缺失或版本文件格式错误时，系统信息显示「版本信息无法获取」。发布构建仍需显式提供版本号和提交号。

## LDAP/AD 集成

运行数据库迁移后，可在“后台管理 > LDAP 集成”中配置 AD 域、查询员工并同步到用户目录：

```bash
cd backend
alembic upgrade head
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

将生成值配置为 `INTEGRATION_ENCRYPTION_KEY`，用于加密 LDAP 绑定密码。生产环境必须让后端运行主机信任 AD 域控制器的 TLS 证书；LDAP 端口 389 使用 StartTLS，LDAPS 通常使用 636，系统不允许明文绑定。

在「AD 域用户」的「筛选部门」框中输入部分或完整部门名称，按回车或点击「查询」。部门与姓名、账号或工号可组合查询，翻页时保留筛选条件。查询使用「字段映射」中配置的部门属性。

系统管理员可在「后台管理 → 用户管理」中对其他 AD 用户选择「取消同步」。确认后，该用户的 SDLC 账号立即停用，无法登录或继续访问受保护的接口。用户 ID、项目关系和历史记录保留，AD 账号不变。

若 AD 账号仍启用，LDAP 目录会显示「未同步」。管理员在「后台管理 → LDAP 集成」中勾选该用户，点击「同步所选」即可更新资料并恢复原 SDLC 账号及其权限。定时同步和「同步已导入用户」会跳过已停用同步的账号，直至管理员重新导入。

本功能的数据库迁移为 `20261231_001`，新增可空字段 `users.ldap_sync_cancelled_at`。已有账号默认保持原状态。回退到旧版前请核对已取消同步的账号，旧版本的同步任务可能按 AD 状态重新启用这些账号。

## 已预置内容

- 后端健康检查：`GET /api/v1/health`
- 登录接口：`POST /api/v1/auth/login`
- 项目列表接口：`GET /api/v1/projects`
- 新增项目接口：`POST /api/v1/projects`
- Vue3 后台布局、登录页、项目集总览页、项目管理页
