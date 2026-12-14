# 知域 · Windows 源码部署包

这是当前 RAGFlow 版的完整应用源码和启动工具。请先完整解压，再打开本文件的 HTML 版本 `START-HERE.html`。不要在 ZIP 预览窗口中运行启动脚本。

当前源码统一使用真实服务，不提供演示/正式切换。现有 2026-11-06 发布包仍是旧版本，本次没有重新打包；旧包中的页面、启动行为和验证记录不能代表当前源码。

## 第一次运行

1. 准备 Windows 11 x64，安装 Docker Desktop，启用 WSL 2 引擎和 Linux containers，等待 Docker 启动完成。
2. 将整个压缩包解压到固定目录，例如 `C:\Fieldnotes`。路径含空格或中文时启动脚本也会正确引用路径。
3. 双击 `START-WINDOWS.cmd`，等待镜像下载和构建。首次需要联网，耗时取决于网络，不要因为浏览器还没打开就提前关闭窗口。
4. 网页、API、worker 都就绪后，工具自动打开 <http://127.0.0.1:8080>。首次自动生成 `.env` 与随机数据库密码；未配置外部服务时可打开页面，对应业务操作会提示缺少配置。
5. 按 [RAGFlow 部署与接入指南](docs/ragflow-deployment.md) 在已有 `.env` 中填写 Tavily、RAGFlow Dataset 和生成模型配置，保留数据库密码，再次运行启动脚本使配置生效。
6. 新空间在项目目录的 PowerShell 执行 `docker compose exec api python -m app.bind_space`。核对目标并输入 `yes`，刷新设置确认“已绑定”。用一份公开资料验证采集、人工确认入库、引用问答、删除及重新入库。

## 日常使用

| 文件 | 用途 |
|---|---|
| `START-WINDOWS.cmd` | 启动或更新容器，检查就绪状态并打开网页 |
| `STATUS-WINDOWS.cmd` | 查看容器、网页、API 和任务进程状态 |
| `STOP-WINDOWS.cmd` | 停止本应用，保留数据库和原文件 |
| `.env` | 首次启动自动生成；保存服务配置与随机数据库密码，请妥善保管 |
| `compose.yaml` | 本应用的部署定义；RAGFlow 单独部署 |
| `MANIFEST.sha256.json` | 包内文件清单、大小和 SHA-256，可用于检查传输完整性 |

浏览器关闭不会停止服务。重新启动电脑后需要启动 Docker Desktop；应用容器设置了自动重启策略。若先前手动停止过容器，可再次双击启动脚本。

固定 Docker 项目名为 `fieldnotes`。同一台机器不要同时运行多个解压副本；升级时保留原 `.env` 和数据卷。数据库已经创建后，不要直接修改 `.env` 中的数据库密码。

## 详细说明

- [Windows 安装、运行、备份和故障排查](docs/windows-deployment.md)
- [RAGFlow 详细部署、模型配置和接入步骤](docs/ragflow-deployment.md)
- [本次发布验证和仍需实机验证的项目](docs/release-verification.md)
- [项目说明与已知限制](README.md)

## 包含与不包含的内容

包含后端、前端、测试、Docker 构建文件、依赖锁、配置模板、Windows 启停工具和部署说明。HTML 文档可离线阅读。

不包含旧电脑上的数据库、采集原文件、真实 `.env`、API Key、RAGFlow 服务数据或容器镜像。因此这是需要首次联网安装的源码部署包，不是离线免安装 EXE。若需要延续旧电脑资料，必须另行备份和迁移，不能仅复制源码 ZIP。

商务本建议只运行本应用，把 RAGFlow 放在 Linux 服务器。RAGFlow 与本应用同机运行时，请先核对内存、磁盘和 WSL 资源配置，详见部署指南。
