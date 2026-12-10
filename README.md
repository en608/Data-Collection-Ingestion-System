# 知域 · 资料收集与知识库问答

输入领域与数量，收集公开资料，预览后人工确认入库，再根据选定资料回答并展示来源。

当前采用 **Crawl4AI + RAGFlow v1.0.0-rc3 + 独立生成模型**。一个业务空间绑定一个远端 RAGFlow Dataset，资料可以同时属于多个主题。主题用于组织和问答筛选，不是权限边界。

**默认是演示模式。** 示例不会调用互联网搜索、RAGFlow 或真实生成模型，也不会把输入主题伪装成实际搜索结果。真实服务联调和真实资料质量评测需要配置后单独执行；演示截图和模拟接口测试不能代替这些验证。

## Windows 部署包

推荐使用 **Windows 预装镜像包**：Windows 11 x64 安装并启动 Docker Desktop，启用 WSL 2 和 Linux containers，完整解压后双击 `START-WINDOWS.cmd`。包内含应用、Crawl4AI/Chromium、前端和 PostgreSQL 镜像，首次从本地导入，不下载依赖或编译；就绪后打开 [容器页面](http://127.0.0.1:8080)。详见 [离线包使用说明](docs/offline-windows.md) 与 [离线验证记录](docs/offline-verification.md)。

源码包沿用相同启动入口，但不含 `offline` 目录，首次需要联网下载镜像与依赖、构建应用。两种包均无需在 Windows 单独安装 Python 或 Node.js；均不包含 RAGFlow 服务、模型、真实密钥或旧电脑数据。真实业务仍需配置相应服务。

首次启动自动生成 `.env` 和独立数据库密码，默认进入演示模式。`STATUS-WINDOWS.cmd` 检查状态，`STOP-WINDOWS.cmd` 停止并保留数据。升级时保留原 `.env` 和数据卷。

[Windows 详细步骤](docs/windows-deployment.md) · [RAGFlow 安装与接入](docs/ragflow-deployment.md) · [发布验证记录](docs/release-verification.md)。发布包内附可直接用浏览器打开的 HTML 版本，入口为 `START-HERE.html`。

## macOS / Linux 本地开发

需要 Python 3.12、[uv](https://docs.astral.sh/uv/getting-started/installation/) 和 Node.js 22.18+ 的兼容版本。首次安装依赖需要网络。

```bash
./scripts/setup.sh
./scripts/start-dev.sh
```

打开 [本地页面](http://127.0.0.1:5173)，接口文档在 [本地 API 文档](http://127.0.0.1:8000/docs)。API、worker 和前端由同一脚本启动，按 `Ctrl+C` 一起停止。端口 8000 或 5173 已被占用时，脚本会退出，不会结束其他程序。

演示建议使用 RAG 主题、不限制日期，体验以下流程：

1. 建立主题，可创建两级主题及别名。
2. 发起收集，查看正文、原文件及语言、时间、类型核验结果。
3. 勾选合格或待核验资料，确认提交解析；明确不符合条件的资料不能提交。
4. 等待文档 `ready`，或在 `review` 中依据原文补充日期、类型并重新核验。
5. 按整个空间、所选主题或指定文档提问，查看引用和实际片段。

默认 SQLite 数据保存在 `data/`，PDF 等原文件保存在 `data/source_files/`。只启动 API 而不启动 worker 时，后台任务不会执行。

## 真实服务接入

推荐在 **Linux x86_64 远端环境**运行指定版本 RAGFlow，在个人电脑上运行本项目。RAGFlow 的独立安装步骤见 [详细部署指南](docs/ragflow-deployment.md)；本项目不会自动创建或配置真实远端 Dataset。

由业务方先准备：

- RAGFlow **v1.0.0-rc3** 实例、API Key，以及一个为本业务空间使用的 Dataset。
- Dataset 已配置可用的 Embedding 模型，相关解析服务可以运行。
- Tavily 搜索 Key。
- 兼容 Chat Completions 的生成模型服务。

安装抓取依赖：

```bash
./scripts/setup.sh --crawl
```

首次配置时复制模板，已有 `.env` 时按下表更新原文件，不要覆盖已有密钥：

```bash
cp .env.example .env
```

| 变量 | 配置内容 |
|---|---|
| `APP_MODE` | `live` |
| `KNOWLEDGE_SPACE_ID` | 稳定业务空间标识，例如 `research-team`；1～64 位字母、数字、下划线或连字符 |
| `KNOWLEDGE_SPACE_NAME` | 空间显示名称 |
| `RAGFLOW_API_BASE` | 服务根地址或以 `/api/v1` 结尾的地址 |
| `RAGFLOW_API_KEY` | 该实例的 API Key |
| `RAGFLOW_DATASET_ID` | 业务方预先建立并配置模型的 Dataset ID |
| `RAGFLOW_API_VERSION` | 固定为 `v1.0.0-rc3` |
| `TAVILY_API_KEY` | 搜索服务 Key |
| `LLM_API_BASE`、`LLM_API_KEY`、`LLM_MODEL` | 生成模型服务地址、Key 和模型标识 |

重启服务使配置生效。适配器先读取 `{RAGFLOW_API_BASE}/system/version`（根地址会补成 `/api/v1`）；**版本不匹配、响应无法识别或探测失败时停止远端操作**。不能仅修改版本环境变量来兼容其他版本。

空间首次绑定后，RAGFlow 地址和 Dataset 保持稳定。换地址或 Dataset 时必须使用新的 `KNOWLEDGE_SPACE_ID`，或者恢复原绑定配置。旋转同一实例的 API Key 不要求更换空间 ID。

详细步骤、旧 Dify 数据处理和回退边界见 [接入与迁移指南](docs/ragflow-migration.md)。

## 文档处理与核验

第一版支持公开网页整理后的 Markdown / 纯文本，以及下载的 PDF 原文件。PDF 下载上限为 **15 MiB（15 × 1024 × 1024 字节，界面标为 15 MB）**。本地提取失败时仍保留完整 PDF，交给 RAGFlow 解析；保留文件不代表解析成功。

| 资料 | 默认解析器 | 限制 |
|---|---|---|
| 普通网页、Markdown、文本、FAQ | General | 保留原文，不自动生成问答对 |
| 论文 PDF | Paper | 只接收 PDF 原文件；不能给普通网页套用 Paper |
| 技术手册 PDF | Manual | 只接收 PDF 原文件 |
| 明确规范的问答 Markdown | Q&A（主动选择） | 用户确认格式后使用：同级问题标题、以问号结尾、每题有纯文本答案 |

Q&A 不用于普通 FAQ 的自动转换。嵌套章节、代码围栏、HTML 等复杂结构使用 General。解析器配置采用目标版本模板，实际切片仍需查看和评测。

语言、发布日期和正文结构使用**保守规则**核验，不承诺 100% 分类准确。主要规则是：

- 中英文只作启发式判断；混合、过短或无法判断的正文在指定语言时保持待核验。
- 日期依据来源发表时间，不能用抓取时间代替。时间窗口固定以收集任务创建时的 UTC 时间为锚点（`requested_at`），解析或复核延迟不会使窗口漂移；指定范围而缺少可信日期时不放行。
- 正文结构不明确时标为未知；网页扩展名或搜索标题不能证明它是论文。
- 待核验候选不计入合格目标数量，但用户可确认提交远端解析。

**只有解析完成、存在可用片段、且原收集条件再次核验通过，文档才变为 `ready`。** `review` 文档需要查阅原文，补充可证实的日期或类型后再次核验；变更保存在内部核验记录中，填写信息不会直接绕过语言、正文质量或相关性检查。若语言仍无法确认，应重新收集符合条件的资料，或新建不限制语言的收集任务。

## 问答范围与引用

一个 Dataset 内通过本地多对多主题关联组织资料，重复内容不因多个主题重复上传。问答支持：整个空间、主题及其子主题、指定文档。

后端先计算该范围内的 `ready` 文档白名单，再把远端文档 ID 传给 RAGFlow；白名单为空时直接返回资料不足，不能将空 ID 列表解释为全部资料。召回后和发布答案前再次检查状态与范围，排除非原始资料的知识编译内容。

生成服务只接收筛选后的证据。页面通过 SSE 显示进度；后端收到完整回答、校验引用编号和来源状态后，整体发布答案，**不是逐 token 展示**。这些检查不等于自动证明每个结论正确，仍需要真实问题评测。

## 数据与迁移

- 旧 Dify 数据原地保留，不自动转移到 RAGFlow，也不自动删除 Dify 远端文档。
- 启动时执行已知 schema 的增量迁移；SQLite 在需要增列前自动备份至 `DATA_DIR/backups/`。这不是通用迁移平台，也不包含原文件目录或远端数据备份。
- PostgreSQL 会执行同一组增量 schema 变更，但本项目不自动备份 PostgreSQL。接入前应由部署方备份。
- `demo` 与真实业务空间隔离；主题不是独立 Dataset，切换主题不会重建远端知识库。
- 未入库候选默认保留 7 天。结束任务中超期且不被任何文档引用的候选可清理；失败或软删除文档仍引用的正文保留。原文件清理检查全部空间的引用，仅删除未引用且超过保留期限的文件，近期保存文件受保护。`MATERIAL_RETENTION_DAYS=0` 可关闭自动清理。

## 可选 Docker Compose

Compose 只启动本项目的 PostgreSQL、API、worker 和 Nginx 前端，**不包含 RAGFlow 栈**。所有业务进程从同一 `.env` 获取空间和远端配置。

```bash
docker compose config --quiet
docker compose up --build -d
docker compose logs -f api worker
```

访问 [容器前端](http://127.0.0.1:8080)。默认只向宿主机 `127.0.0.1` 发布 Web 端口，数据库和 API 不直接映射到公网。容器必须能够访问远端 RAGFlow；容器的 `localhost` 不是宿主机或远端服务器。

```bash
docker compose down
```

此命令保留命名卷；`docker compose down -v` 会删除持久化数据。首次构建需要网络及浏览器依赖下载。请为 `POSTGRES_PASSWORD` 设置独立密码（Windows 启动工具自动生成）；数据库密码作为独立参数传入，避免 URL 特殊字符造成连接错误。Compose 至少需要 2.24.0；同时部署本指南中的 RAGFlow 时按其要求使用 2.26.1 或更新版本。

后端镜像使用 `backend/requirements.lock` 校验依赖哈希，前端使用 `npm ci`。发布目标为 Linux x64 / Python 3.12；基础镜像标签和系统软件仓库仍可能更新，不承诺镜像逐字节一致。

本次发布已完成 Linux x64 镜像构建和 Compose 演示闭环验证，详见 [发布验证记录](docs/release-verification.md)。这不等于 Windows 实机验收或真实 RAGFlow、Tavily、生成模型联调；真实服务仍需按接入指南验证。

## 已知限制

- 当前是一套进程对应一个业务空间，使用单个共享服务访问令牌；没有用户账号、多租户权限或按主题访问控制。
- `SERVICE_TOKEN` 只在后端配置，默认页面不保存令牌。对外服务需由反向代理统一认证、使用 HTTPS；主题不能代替认证。
- 网页抓取默认禁用 JavaScript，脚本渲染、登录或反爬页面可能无法获得正文。
- PDF 解析、OCR、双栏阅读顺序、公式和表格可能失败。RAGFlow 完成任务也不保证每段提取正确，需检查原文件和片段。
- 目前不支持任意文件格式导入、编辑解析器模板、跨 Dataset 自动迁移、完整文档版本管理或定时追踪领域更新。
- 检索与生成不能保证穷尽所有资料；全表统计、整库完整综述需要专门流程。

## 开发与排查

```bash
.venv/bin/python -m pytest backend/tests
npm --prefix frontend test
npm --prefix frontend run build
```

[架构与接口](docs/architecture.md) · [验证记录](docs/verification.md) · [真实资料评测](docs/evaluation.md)

| 现象 | 处理方向 |
|---|---|
| worker 离线、任务不动 | 确认 API 与 worker 都启动，且使用相同模式、空间和数据库 |
| 版本探测失败 | 检查 `/api/v1/system/version`、代理路径和实际 rc3 版本，不跳过校验 |
| 空间绑定冲突 | 恢复原地址和 Dataset，或指定新的空间 ID；不要覆盖旧远端 ID |
| 文档停在 `review` | 检查核验原因及原文件，补充可证实的日期、类型后再核验 |
| 上传或解析结果不确定 | 先核对已有远端文件或任务；不要连续重复上传、反复提交解析 |
| 解析失败或长时间未完成 | 检查 RAGFlow 解析器、Embedding/OCR 等服务及任务日志 |
| 已有资料仍回答不足 | 检查当前主题/文档范围、ready 状态与实际召回，不能放宽到未确认资料 |
| 后端配置改变没有生效 | 重启 API 和 worker；worker 不自动重载代码或环境变量 |
