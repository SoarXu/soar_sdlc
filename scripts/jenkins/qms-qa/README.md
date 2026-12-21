# QMS-QA 本机部署

`QMS-CD-QA` 在本机 Windows Jenkins 的 `built-in` 节点运行。它从本机 `QMS-CI-Package` 归档读取指定制品，用 Python 进程提供 [QMS 演示页](http://127.0.0.1:7900/) 和 [健康检查](http://127.0.0.1:7900/health)。只有本机可以访问。

## 部署和回滚

1. 在 SDLC 的「DevOps → 交付」选择 QMS。在「发布管理」部署到 QMS-QA，或在「部署记录」从当前记录发起回滚。回滚会用新的部署编号运行上一个版本的制品。
2. 点击 Jenkins 构建编号查看日志。流水线校验制品地址、SHA-256、提交 SHA 和文件清单，在临时端口试运行。只输出启动信息就退出的旧包会在这一步失败，已有服务继续运行。
3. 试运行通过后，流水线核对进程号、启动时间、程序路径和命令行，停止旧服务并在 7900 启动目标版本。切换时会短暂中断。首页须显示目标版本，健康检查须返回 HTTP 200、`status=ok` 及目标版本，流水线才更新当前版本记录。
4. 如果新进程启动或检查失败，流水线会在端口空闲时尝试恢复原版本，并将本次构建标记为失败。遇到未知进程占用端口时保留该进程，查看构建日志排查。

服务由 Python 自行监听端口，未配置 IIS、开机自启或进程守护。电脑重启后可在 SDLC 重新部署。请保留 Jenkins 服务账号下的 `%LOCALAPPDATA%\QMS-QA\current.txt`、`run-<部署编号>.json` 和 `releases` 目录。试运行和服务输出保存在该目录的 `logs` 子目录。

## 维护流水线

在本目录用 PowerShell 运行以下命令。测试使用临时目录和临时端口。第二条命令将完整流水线复制到剪贴板，供更新 Jenkins 的 Pipeline script 使用。

```powershell
& 'E:\miniforge3\python.exe' -B -X utf8 test_deploy.py -v
& 'E:\miniforge3\python.exe' -B -X utf8 render_pipeline.py | Set-Clipboard
```

保留 Jenkins 的 Groovy 沙箱和禁止并发构建设置。运行环境使用 `E:\miniforge3\python.exe` 和 `pywin32`。任务使用 SDLC 传入的七个字符串参数，包括 `ARTIFACT_URL`、`ARTIFACT_SHA256`、`COMMIT_SHA`、`SDLC_ENVIRONMENT`、`SDLC_DEPLOYMENT_ID`、`SDLC_VERSION`、`SDLC_ACTION`。流水线已内嵌部署脚本，修改仓库中的脚本后需要重新生成并更新 Jenkins 配置。
