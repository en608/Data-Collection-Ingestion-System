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

## GitHub 源码同步核对（2026-12-14）

按用户要求，将第一、二阶段重构后的源码同步至 [en608/Data-Collection-Ingestion-System](https://github.com/en608/Data-Collection-Ingestion-System) 的 `main`。源码提交为 [4b0415f](https://github.com/en608/Data-Collection-Ingestion-System/commit/4b0415fc4836b1b6048c23f4e47079ad67a6220c)，本记录和项目工作手册随后以文档提交补齐。本次同步更新 GitHub 源码，不替代上方历史 Windows 包，也不表示架构方案第四阶段发布验收已完成。

本轮环境为 macOS arm64、Python 3.12.14、Node.js 24.19.0。在 `output/github-update-20261214/snapshot/` 的独立源码副本执行；Python 使用已有项目虚拟环境，前端临时复用本机依赖。测试使用临时 SQLite 与模拟外部服务，不连接本机业务数据库。构建产物只在副本生成，测试后移除临时依赖链接。

| 命令或检查 | 本轮结果 |
| --- | --- |
| `PYTHONPATH=backend <project-venv>/bin/python -B -m pytest -p no:cacheprovider -q backend/tests --tb=short` | 389 项通过 |
| 在副本 `frontend/` 执行 `npm test` | 53 项通过 |
| `PYTHONPATH=backend <project-venv>/bin/python -B -m app.generate_catalog_types --check` | 目录响应与前端类型一致 |
| 在副本 `frontend/` 执行 `npm run build` | Vue 类型检查和 Vite 生产构建通过 |
| 上传文件检查 | 共 164 个文件，常见私钥、GitHub、模型及搜索服务令牌格式扫描无命中；发布前逐文件确认与当前源码一致 |
| GitHub 远端检查 | 正常快进推送；API 核对远端 main 提交及全部 164 个文件的 Git 对象哈希、文件模式一致 |

源码包含显式空间绑定、统一候选核验、按入库版本追溯引用、请求去重、任务步骤恢复、目录分页以及相应测试和文档。发布使用独立 Git 副本，主工作区仅补充本记录与 `AGENTS.md`；业务源码、原 Git 分支与暂存区、服务进程、配置及业务数据保持原状。发布副本保留之前已有的报告中间目录忽略规则。上传排除真实 `.env`、数据库、用户原件、依赖、缓存、个人报告附件、发布压缩包和容器镜像；Windows 脚本保留原有字节及换行格式。

普通 Git 差异检查提示 `backend/app/task_routes.py` 已有文件末尾空行，本次保留当前源码，只在发布差异检查中排除此空行规则，其余空白检查通过。Git 首次直连失败后使用本机已有代理完成推送，未修改全局 Git 或代理配置。

详细文件清单与哈希保存在本机忽略目录 `output/github-update-20261214/manifest.json`。PostgreSQL 专项、浏览器交互、真实 Tavily / Crawl4AI / RAGFlow / 生成模型链路及 Windows 实机未在本轮重复执行；第二阶段原验收结果见 [对应记录](verification.md#第二阶段重构验收2026-12-14)。没有制作新版 Windows 包，后续仍需完成真实服务接入与资料效果实验。
