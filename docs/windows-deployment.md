# Windows 源码包使用与部署指南

这是一份可以在 Windows 11 x64 上通过 **Docker Desktop + WSL 2 Linux containers** 运行的源码包。它不是离线免安装 EXE：首次需要安装 Docker Desktop，并联网下载基础镜像、Python/前端依赖和浏览器组件。完成启动后，用浏览器操作知域，不需要在 Windows 单独安装 Python 或 Node.js。

当前源码统一连接真实服务，不提供演示/正式切换。未配置服务时页面仍可打开，但采集、入库和生成回答会提示缺少对应配置；完整流程需要提供 RAGFlow v1.0.0-rc3、Tavily 和生成模型配置。

本指南已随当前源码更新。现有 2026-11-06 源码包及镜像包未重新发布，仍按随包旧版本运行；不能把本文或当前源码直接视为旧包已经更新。

## 1. 包里有什么、没有什么

| 内容 | 说明 |
|---|---|
| `START-WINDOWS.cmd` | 构建并启动，检查网页、API 与 worker 就绪后打开浏览器 |
| `STATUS-WINDOWS.cmd` | 查看容器状态、实际可用性和访问地址 |
| `STOP-WINDOWS.cmd` | 停止本项目容器，保留数据库与原文件数据卷 |
| `scripts/windows/manage.ps1` | Windows PowerShell 5.1 管理入口；供 `.cmd` 调用 |
| `compose.yaml` | PostgreSQL、API、worker、前端；不包含 RAGFlow |
| `.env.example` | 不含真实密钥的配置模板 |
| `backend/`、`frontend/`、`docs/` | 源码与说明 |
| `START-HERE.html` | 发布包中的离线阅读入口；可用浏览器打开 |

包内不包含旧电脑的 `data/`、真实 `.env`、API Key、`.venv`、`node_modules` 或 Docker 离线镜像。**复制源码包不等于迁移业务数据。** 每个 ZIP 应完整解压后使用，不能在压缩包预览窗口内双击启动。

## 2. 电脑准备

建议使用仍受支持且已更新的 Windows 11 x64，开启硬件虚拟化。普通 x64 PC 是本包目标；不承诺 Windows ARM、Windows Server 或原生 Windows Python 运行。本项目后端使用 Linux/POSIX 文件锁和目录操作，因此 Windows 路径采用 Linux 容器和命名数据卷。

只运行知域、连接远端 RAGFlow 时，建议至少 8 GB 内存且留出充足可用内存，16 GB 更从容，并预留约 20 GB 或更多磁盘用于镜像、缓存和业务文件。这是本项目初始容量建议，实际随资料增长变化。若还要同机运行 RAGFlow，优先 32 GB 以上物理内存和 100 GB 以上可用 SSD；不要用 Docker Desktop 自身的最低要求推算完整知识库一定够用。

### 安装 WSL 2

管理员 PowerShell 执行，按提示重启：

```powershell
wsl --install -d Ubuntu-24.04
```

已有 WSL 不必重装。首次打开 Ubuntu 设置 Linux 账户。随后检查：

```powershell
wsl --update
wsl --version
wsl -l -v
```

发行版应显示版本 2。若 Ubuntu-24.04 名称不可用，使用 `wsl --list --online` 查看实际名称。Docker Desktop 当前要求 WSL 至少 2.1.5，建议更新至稳定版。[Microsoft 官方 WSL 安装](https://learn.microsoft.com/en-us/windows/wsl/install)

### 安装 Docker Desktop

从官方页面下载 Windows x86_64 版，按安装向导启用 WSL 2，启动并等待 Engine running。使用 **Linux containers**；在 Settings 中启用 WSL 2 engine。如果还要在 Ubuntu 内管理 RAGFlow，再启用对应发行版的 WSL Integration。不要另外安装第二套 WSL Docker Engine。[Docker Desktop Windows 安装](https://docs.docker.com/desktop/setup/install/windows-install/)、[WSL 配置](https://docs.docker.com/desktop/features/wsl/)

普通 PowerShell 验证：

```powershell
docker version
docker compose version
docker info --format '{{.OSType}}'
```

最后应输出 `linux`。知域 Compose 至少 2.24.0；若同机部署 RAGFlow，使用其要求的 Compose ≥ 2.26.1 和 Docker ≥ 24.0.0。需要是本机 Docker Desktop 引擎，启动脚本会拒绝远端 Docker context。

## 3. 首次启动

1. 完整解压到自己可写的目录，例如 `C:\Work\Fieldnotes`。路径有空格或中文也可使用；不要放在压缩包内部。避免同一目录被同步工具在运行时移动或改写。
2. 确认 Docker Desktop 已经启动。
3. 双击 `START-WINDOWS.cmd`，保留窗口，等待构建完成。
4. 成功后自动打开 `http://127.0.0.1:8080/`；未自动打开时手动复制该地址。

第一次启动会检查是否已有 `fieldnotes` 容器/数据卷。只有全新实例且不存在 `.env` 时，才从模板生成 `.env` 和独立随机 PostgreSQL 密码，不写入运行模式。已有 `.env` 不会被覆盖；发现旧数据卷却丢失 `.env` 时会拒绝启动，提示恢复原配置。

首次构建需要网络，下载慢时可能花数分钟到更长时间。构建完成后还会最多等待 300 秒检查网页 HTTP 200、API 健康和 worker 在线；只有全部满足才报告启动成功。超过时间会保留容器用于排查，不能据此认为已经就绪。

需要给启动后的检查更多时间，可在项目根目录 PowerShell 执行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\manage.ps1 -Action Start -TimeoutSeconds 900
```

此参数调整的是构建后就绪等待，不是对网络失败的修复。脚本使用进程级 ExecutionPolicy 参数，不修改电脑全局策略；企业设备被组织策略禁止执行时，应由管理员按组织规则处理。

页面打开后先到设置查看缺少的服务参数，按第 5 节补齐并重启。配置完成后，用一份公开资料核对：对话确认采集条件 → 资料库预览并人工确认 → 知识库查看 ready/review 状态 → 对 ready 资料提问及核对引用。未配置时不会以示例结果代替真实业务。

关闭启动命令窗口不会停止容器。使用 `STOP-WINDOWS.cmd` 停止；重启电脑后先启动 Docker Desktop，再运行 `START-WINDOWS.cmd`。

## 4. 日常启动、停止和状态

在文件管理器双击对应 `.cmd`，或在项目根目录 PowerShell 执行：

```powershell
.\START-WINDOWS.cmd
.\STATUS-WINDOWS.cmd
.\STOP-WINDOWS.cmd
```

上面是三个独立操作的示例，不要为了启动而连续执行三项。Stop 使用 `docker compose down`，不删除数据卷，不停止其他项目或关闭未知进程。再次 Start 会复用原数据。

默认项目名为 `fieldnotes`，同一 Docker 引擎上的多个源码目录会指向同一项目。不要以为复制文件夹就得到独立实例；并行隔离实例需由开发者明确配置不同项目、端口与数据卷。

默认只绑定本机 `127.0.0.1:8080`，其他电脑不能直接访问。端口占用时不要结束未知程序；编辑 `.env` 中 `WEB_PORT=8081` 等空闲端口，再启动。Status 会显示实际地址。

日志位置：`%LOCALAPPDATA%\Fieldnotes\logs`。查看最近容器日志：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\manage.ps1 -Action Logs
```

## 5. 配置搜索、知识库与模型

需要先准备：

- 一个准确版本为 **RAGFlow v1.0.0-rc3** 的实例，创建独立 Dataset，配置且验证 Embedding 模型，并取得账户 API Key 和 Dataset ID。
- Tavily 搜索 API Key。
- 兼容 Chat Completions 的生成服务地址、Key 和模型名。

RAGFlow 安装、模型配置、菜单位置和最小解析测试见 [RAGFlow 详细指南](ragflow-deployment.md)。推荐远端 Linux x86_64；同机运行时按该指南评估资源和内核参数。本包不会自动安装 RAGFlow，也不会自动开通模型服务。

首次启动生成配置后，编辑项目根目录已有 `.env`。记事本保存时注意文件名仍是 `.env`，不能变为 `.env.txt`；使用 UTF-8。保留已生成的 `POSTGRES_PASSWORD`，不要用模板覆盖整份文件。

```dotenv
KNOWLEDGE_SPACE_ID=research-team
KNOWLEDGE_SPACE_NAME=研究资料库
RAGFLOW_API_BASE=https://你的真实RAGFlow域名/api/v1
RAGFLOW_API_KEY=填写实际Key
RAGFLOW_DATASET_ID=填写实际DatasetID
RAGFLOW_API_VERSION=v1.0.0-rc3
TAVILY_API_KEY=填写实际TavilyKey
LLM_API_BASE=填写实际兼容接口地址
LLM_API_KEY=填写实际模型Key
LLM_MODEL=填写实际模型名
SERVICE_TOKEN=
```

示例占位值必须替换。RAGFlow 的 Embedding 与这里的生成 `LLM_*` 是两套配置，不能只填写其中一套。当前源码不读取旧配置中的 `APP_MODE`，无须为此覆盖 `.env`。已有示例资料保留在隔离空间，不会自动进入正式知识库或参与回答。

`LLM_API_BASE` 填生成服务的基础 API 地址，例如 `https://模型服务域名/v1`，程序会在后面追加 `/chat/completions`；不要填写聊天网页地址或重复包含该接口后缀。`LLM_MODEL` 使用服务商实际开通的模型标识。选择其他基础路径时，以该服务的兼容接口说明为准。

如果 RAGFlow 也运行在同一 Windows Docker Desktop，并发布宿主机 18080，使用：

```dotenv
RAGFLOW_API_BASE=http://host.docker.internal:18080/api/v1
```

容器中的 `127.0.0.1` 是容器自己，不是 Windows 主机，也不是另一套 Compose。远端服务器使用真实 DNS/IP；两个项目的服务名默认不互通。[Docker Desktop 主机网络](https://docs.docker.com/desktop/features/networking/networking-how-tos/)

一业务空间绑定一个远端 Dataset，多个主题是本地多对多关联。空间首次绑定后若更换 RAGFlow 地址或 Dataset，必须使用新 `KNOWLEDGE_SPACE_ID`；不能只修改显示名称。轮换同一实例的 Key 不需要换空间。旧 Dify 记录保留，当前没有自动跨库迁移。

再次运行 `START-WINDOWS.cmd` 应用环境变化，然后在项目根目录执行只读诊断：

```powershell
docker compose exec api python -m app.check_ragflow
```

成功输出 JSON `status: ok`，包含 rc3 版本、文档数量及步骤；退出码为 0。它依次验证版本、Key 对目标 Dataset 的权限及文档列表权限，不上传、解析或删除资料。失败为非零退出码并给中文提示。页面配置检查只验证参数，不能代替这个连通诊断。

默认 api 与 worker 同环境/网络。若自行修改过 worker 网络，可再执行 `docker compose exec worker python -m app.check_ragflow`。

**新空间必须明确绑定。** 使用当前源码构建后，在项目目录执行 `docker compose exec api python -m app.bind_space`，核对空间、地址和 Dataset，输入 `yes`。命令通过只读验证后写入业务库。刷新设置应显示“已绑定”。2026-11-06 的旧包不含此命令。

接着用一篇公开网页核对采集、预览、人工确认、解析、条件复核和引用。解析未完成、不符合条件或缺可信日期的资料不能直接进入 ready。删除后重新入库，旧回答应保留失效摘录，新回答应指向新版本。

单份 PDF 上限为 15 MiB；扫描件 OCR、公式、表格或双栏顺序可能失败。General 用于网页/text/FAQ，Paper 仅论文 PDF，Manual 用于技术 PDF，QA 需人工确认规范 Markdown。实际片段仍要检查，不能用“任务完成”代替质量验收。

## 6. 数据保留、备份与换电脑

Compose 数据在 Docker 命名卷中：PostgreSQL 业务库与 `research_data` 原文件卷。它们不在 ZIP 中，也不会因为 Stop 自动删除。不要执行 `docker compose down -v`、Docker Desktop 的清空数据或卷清理，除非确实决定销毁数据。

必须另行保管：项目根目录 `.env`、数据库备份、原文件卷、远端 RAGFlow 的完整备份。`.env` 含密钥，不能随源码转发或提交 Git。数据库密码丢失时先恢复原配置，不要生成新密码试图覆盖旧数据卷。

备份应先停止新写入，安排维护窗口。在项目根目录 PowerShell 执行下面示例，它建立新的备份目录，停止 api/worker 后由 PostgreSQL 容器生成逻辑备份，再归档原文件。目录中包含敏感数据，应限制权限并加密保存。

```powershell
$backupDir = Join-Path $PWD ('backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $backupDir -ErrorAction Stop | Out-Null
Copy-Item -LiteralPath .\.env -Destination $backupDir -ErrorAction Stop
docker compose stop api worker
docker compose exec -T db pg_dump -U fieldnotes -d fieldnotes -Fc -f /tmp/fieldnotes-backup.dump
```

先确认上一条命令退出成功，再执行复制，不要忽略任何错误：

```powershell
docker compose cp db:/tmp/fieldnotes-backup.dump (Join-Path $backupDir 'fieldnotes.dump')
docker compose cp api:/app/data (Join-Path $backupDir 'research-data')
```

`docker compose cp` 从已经停止但尚未删除的 api 容器复制原文件卷内容。因此备份前使用的是 `stop api worker`，不能先运行会移除容器的 STOP-WINDOWS。逐条检查退出码 `$LASTEXITCODE` 为 0，确认数据库文件非空、原文件目录完整，再将备份标为成功。保留来源卷不变，完成核对后运行 `START-WINDOWS.cmd` 恢复服务。

恢复应在独立空实例先演练：还原 PostgreSQL 逻辑备份和配套原文件卷，恢复对应配置，核对文档/来源及实际打开原文件；RAGFlow 还须保留一致的 Dataset 数据与标识。不要把备份直接覆盖运行中的已有实例。

**Mac 的本地开发 SQLite `data/research.db` 不会被 Windows Compose 自动读取或转成 PostgreSQL。** 现有业务迁移需要单独的数据导出/导入与完整性验证；本次源码交付按新的 Windows 实例启动，旧电脑数据不在包内。

## 7. 更新源码

先备份，再用 `STOP-WINDOWS.cmd` 停止。把新包完整解压到新的目录，安全复制原 `.env` 到新目录；同一 Docker 引擎上的 `fieldnotes` 数据卷保持原样。新目录运行 Start 后会重建应用并复用卷。

不要同时运行两个目录的启动工具，也不要混合复制部分新旧源码。数据库启动时可能执行增量 schema 迁移，回退代码不等于自动回退数据库；升级前备份必须能够恢复。需要主动刷新基础镜像时可用：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\manage.ps1 -Action Start -Pull
```

此操作会联网拉取基础镜像，耗时且标签内容可能变化；正常重复启动不必每次显式 Pull。

## 8. 常见故障

| 现象 | 处理 |
|---|---|
| 找不到 Docker / 引擎无响应 | 安装并启动 Docker Desktop，等待 Engine running，再试 |
| 提示 Windows containers | 切换 Linux containers，启用 WSL 2 |
| 提示远端 Docker context | 在 Docker Desktop 选本机 Linux 引擎；启动工具不会操作远端主机 |
| 缺少脚本或 Compose 文件 | 完整解压，不能从 ZIP 预览内运行 |
| 下载 timeout、EOF 或代理错误 | 检查网络、DNS、公司代理和官方镜像仓库访问；保留数据后重试，不表示源码测试通过或失败 |
| 网页出现但 worker 未就绪 | 查看 worker/API/db 日志，不要只凭页面判断后台正常 |
| 300 秒超时 | 容器保留；先 Status 与 Logs 排查，可增加检查等待时间，不能靠无限重试掩盖错误 |
| 8080 被占用 | 改 `.env` 的 WEB_PORT，重新 Start；不结束未知程序 |
| 发现旧卷但缺 `.env` | 恢复原 `.env`，尤其原数据库密码，不删除旧卷 |
| 浏览器接口 401 | 本机默认 SERVICE_TOKEN 留空；页面没有 token 输入框，外网需反向代理认证 |
| RAGFlow 浏览器可达但容器不可达 | 同机使用 host.docker.internal，远端用实际地址，检查防火墙和版本 |
| 版本不匹配 | 必须 rc3，不能只改 RAGFLOW_API_VERSION 绕过兼容性要求 |

日志入口为 `%LOCALAPPDATA%\Fieldnotes\logs`。分享前检查日志是否包含个人信息或资料；不要发 `.env` 或完整展开后的 Compose 配置。网络错误不应通过删除数据卷解决。

## 9. 对外部署与当前边界

默认仅本机访问，不提供完整账户、多租户或逐主题权限。`SERVICE_TOKEN` 是后端共享服务令牌，主题是资料组织方式，不是权限。对外使用应由部署方设置 HTTPS、反向代理认证和受限网络；不要把服务 token 写进前端代码。

本指南和启动器基于源码、静态检查及可用环境核验编写，不代表已经在用户的 Windows 机器或真实 RAGFlow 上跑通。历史构建与验证结果见 [发布验证记录](release-verification.md)，不作为当前源码已经重新打包的证明。部署后先逐项验证服务连接，再用少量公开资料检查解析和回答质量，之后再扩大收集规模。
