# Windows 源码包验证记录

日期：2026-11-06。目标环境：Windows 11 x64 + Docker Desktop WSL 2 / Linux containers。开发与测试主机为 macOS ARM64，容器构建目标为 Linux x64；本记录不等同于 Windows 实机验收。

## 本次完成

| 检查 | 结果 |
|---|---|
| 后端完整测试 | 243 项通过；包括 RAGFlow 适配、范围与状态隔离、只读接入诊断和部署数据库配置 |
| 前端自动化测试 | 6 项通过 |
| 前端生产构建 | 通过 |
| 前端 Linux x64 容器镜像 | 构建通过，包含 `npm ci` 与 Vite 生产构建 |
| 后端 Linux x64 容器镜像 | 构建通过；带哈希校验的 Python 依赖、系统组件与 Chromium 安装成功 |
| 整套 Compose 启动 | 隔离项目 `fieldnotes-package-check` 成功启动 PostgreSQL、API、worker、Web；API/数据库健康，worker 在线 |
| 容器演示闭环 | 8 项检查通过：收集 3 份、选择 1 份 ready、6 个切片、带引用回答、删除即停止召回、历史引用失效 |
| 抓取浏览器运行 | 在最终 worker 镜像内以非 root 用户 UID 10001 启动 Crawl4AI/Chromium，处理本地 HTML 并生成 Markdown 成功；未调用外部网站 |
| 停止与持久化 | 对隔离项目执行 `down` 后重新 `up --no-build`，3 份候选及任务记录保留、删除状态不回退、原文件字节一致、worker 恢复在线 |
| Compose 配置校验 | 隔离测试环境执行 `docker compose config --quiet` 通过 |
| Windows 脚本静态审阅 | CMD 为 ASCII CRLF；PowerShell 为 UTF-8 BOM CRLF；就绪检查覆盖网页、API 和 worker；Stop 保留数据卷 |
| 解压后的源码 | 在包含中文与空格的临时目录重新运行后端 243 项测试，全部通过 |
| ZIP 与文档 | CRC、全部文件 SHA-256、排除数据和密钥、内部 HTML 链接完整性检查通过；两份 HTML 指南已在浏览器查看 |
| RAGFlow 指南命令 | 12 个 Bash 块语法与 3 段 Python 编译通过；官方 rc3 临时副本实际执行配置脚本，Compose 校验通过且只发布 `127.0.0.1:18080` |
| 本机开发服务 | 健康接口与网页均可访问，仍为 demo 模式 |

新增只读检查命令 `docker compose exec api python -m app.check_ragflow` 检查配置、远端版本、Dataset 和文档访问。它不上传、解析或删除文档，成功退出 0，失败退出 1；配置字段存在不等于真实服务已连通。

## 验证边界

- 目前没有目标 Windows 主机，未执行 Windows PowerShell 5.1 实机启动。PowerShell 容器语法检查曾遇到镜像仓库 EOF，重试下载仍未完成，因此 AST 检查也不能算作通过。
- 首次构建曾遇到 Docker Hub 鉴权超时、PyPI 索引请求失败和文件下载中途超时；保持原依赖版本与哈希校验、增加下载缓存和 120 秒连接读取超时后，重试最终成功。网络可用性仍是首次安装的前提；源码 ZIP 不携带这些镜像与依赖缓存。
- 未提供真实 RAGFlow、Tavily 和生成模型账号，本次没有真实联网收集、解析或回答质量评测。指南提供完整接入验收步骤。
- 依赖使用 Python 哈希锁和 npm 锁文件；基础容器镜像标签、系统仓库及远端服务仍可能变化，不承诺离线启动或镜像逐字节复现。
- 打包脚本使用源码目录白名单，并逐项校验 ZIP CRC、文件大小和 SHA-256；排除真实 `.env`、数据库、原文件、依赖目录、缓存和日志。`MANIFEST.sha256.json` 包含包内清单，ZIP 同目录另附整个压缩包的 SHA-256。

## 目标 Windows 上的验收

1. 双击启动脚本，确认显示网页就绪、API 就绪、后台任务在线。
2. 演示模式收集 3 份 RAG 资料，确认选择入库、切片预览、指定文档问答和引用可用。
3. 双击停止后再启动，确认已导入资料仍存在。
4. 按部署指南配置真实服务，先运行只读诊断，再用少量真实资料验收。模拟接口测试不能替代这个步骤。

此前版本的浏览器流程、切片与范围隔离检查见 [历史验证记录](verification.md)。
