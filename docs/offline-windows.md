# Windows 预装镜像包：解压后直接启动

这个包已经包含知域所需的 **Linux amd64 应用镜像、数据库镜像和源码**。电脑已安装并启动 Docker Desktop / WSL 2 后，首次启动从本地导入镜像，**不需要联网下载应用依赖，也不需要编译源码**。

**现有 2026-11-06 镜像包仍是历史版本，尚未重新发布，不含当前源码的新版界面和统一正式入口。** 旧包首次进入示例流程是当时的实现；其验证结果保留在 [历史离线验证记录](offline-verification.md)。替换说明、源码或启动脚本不会改变镜像内的程序。需要使用当前版本时，请按 [Windows 源码部署指南](windows-deployment.md) 构建当前源码，或等待与之匹配并经过验证的新镜像包；升级时保留原配置和数据。

当前源码始终连接真实服务，不提供运行模式切换。未配置服务时可打开页面，对应业务操作会提示缺少配置。互联网采集仍需要网络，以及自己的 RAGFlow、Tavily 和生成模型配置；镜像包不包含 RAGFlow 服务本体、模型、账户密钥或已有业务数据，因此不是一套完全离线的知识系统。

## 三步启动

1. **完整解压到本机目录**，例如 `C:\Work\Fieldnotes`。不要在 ZIP 预览窗口内运行。目录中应有 `START-WINDOWS.cmd`、`compose.offline.yaml`、`offline/manifest.json` 和配套镜像文件。若以前运行过同名项目，先看下面的“从源码版升级”，恢复原 `.env` 后再启动。
2. **启动 Docker Desktop，等待 Engine running，再双击 `START-WINDOWS.cmd`。** 使用 WSL 2 和 Linux containers。首次会校验包并把镜像导入本地 Docker，导入时间取决于磁盘与电脑性能；请保持窗口打开。
3. **等网页、API 和后台任务全部就绪。** 成功后自动打开 `http://127.0.0.1:8080/`；未自动打开时手动访问。应用行为以随包镜像版本为准，页面打开不代表搜索、RAGFlow 或模型已经接通。

只有网页能打开还不代表后台任务已经正常；以启动窗口的完整就绪检查为准。关闭这个窗口不会停止服务。

## 运行前需要什么

- Windows 11 x64、硬件虚拟化可用，Docker Desktop 已安装并使用 WSL 2 Linux containers。目标是 x64 Windows，不把其他架构的模拟运行视为已验证支持。
- 知域需要 Docker Compose 2.24.0 或更新版本。同机另部署 RAGFlow 时按其要求使用 Compose 2.26.1 或更新版本。
- 解压文件、Docker 导入后的镜像、运行数据会分别占用磁盘。**建议先预留至少 20 GB 可用空间**，这是容量建议，不是包的实测大小；资料增长或同机安装 RAGFlow 需要更多空间。

Docker Desktop / WSL 2 尚未安装时，仍需先完成一次系统准备；安装程序、Windows 组件或更新可能需要联网。详细步骤见 [Windows 系统准备](windows-deployment.md#2-电脑准备)。这个包不会替你安装 Docker Desktop，也不是无需运行环境的 EXE。

## 启动器怎样工作

`START-WINDOWS.cmd`、`STOP-WINDOWS.cmd`、`STATUS-WINDOWS.cmd` 会自动识别根目录下的 `offline/manifest.json`，选择 `compose.offline.yaml`。普通源码包的 `compose.yaml` 仍随包保留，但离线入口使用预制镜像运行，不触发源码构建或在线拉取依赖。

首次从包内加载镜像后，后续启动复用已导入的镜像。不要为了“修复”问题删除 manifest、修改哈希或改回普通 Compose 入口，否则可能绕开校验或走回需要网络的源码构建流程。

全新实例且没有 `.env`、旧容器或旧数据卷时，启动器会从模板生成 `.env` 和独立数据库密码。当前源码的启动器不写入运行模式；历史包行为以随包版本为准。已有 `.env` 不会覆盖；发现旧数据卷但缺失配置时会拒绝重新生成密码。

默认访问地址只绑定本机 `127.0.0.1`。如果 `.env` 设置了其他 `WEB_PORT`，启动器和状态工具会显示实际地址。

## 启动、停止与日志

| 操作 | 入口 |
|---|---|
| 启动或再次运行 | 双击 `START-WINDOWS.cmd` |
| 看容器、网页、API、worker 状态 | 双击 `STATUS-WINDOWS.cmd` |
| 停止并保留数据 | 双击 `STOP-WINDOWS.cmd` |
| 查看最近日志 | 下方 PowerShell 命令 |

在解压目录打开 PowerShell，执行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\manage.ps1 -Action Logs
```

日志也会写入 `%LOCALAPPDATA%\Fieldnotes\logs`。启动后的就绪检查默认最多等待 300 秒；超时保留容器供排查，不代表启动成功。电脑较慢时可增加等待时间：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\windows\manage.ps1 -Action Start -TimeoutSeconds 900
```

这只增加就绪等待，不解决损坏文件或 Docker 引擎错误。离线包直接使用随包镜像，不需要执行拉取更新命令。

## 从源码版升级：保留原配置和数据

源码版与本包都使用固定 Compose 项目名 **`fieldnotes`**，因此在同一 Docker 引擎上对应同一组业务数据卷。复制到新文件夹不会自动变成独立实例。

1. 先备份原 `.env`、PostgreSQL 和原文件卷；备份说明见 [Windows 数据与备份](windows-deployment.md#6-数据保留备份与换电脑)。
2. 用旧版本 `STOP-WINDOWS.cmd` 停止项目。它保留数据卷。
3. 将新包完整解压到另一个目录，再把**原 `.env`** 安全复制到新目录。不要用 `.env.example` 覆盖原配置，不要另建随机数据库密码；保留业务空间、RAGFlow 绑定和已有密钥。
4. 从新目录运行 `START-WINDOWS.cmd`，等待检查通过，再核对旧资料及原文件是否仍在。

不要同时从两个目录启动同一项目。升级前的备份需保留；启动可能执行增量 schema 迁移，回退应用镜像不等于自动回退数据库。

若提示“有旧卷但没有 `.env`”，先恢复原配置，尤其是数据库密码。**不要删除数据卷、运行 `down -v` 或清空 Docker 数据来绕过这个提示。**

换到另一台电脑时，本包本身不包含旧业务数据；需要单独迁移数据库、原文件和配置。Mac 本地 SQLite 不会自动转换为 Windows Compose 的 PostgreSQL。

## 本地镜像与外部服务

| 能力 | 需要什么 |
|---|---|
| 安装知域应用镜像、启动页面 | 本包 + 已准备好的本机 Docker 环境；不需要下载应用依赖 |
| 从互联网搜索并抓取资料 | 网络、Tavily Key，且目标网站允许访问 |
| 人工确认后入库、解析和检索 | 可访问的 RAGFlow v1.0.0-rc3、已配置 Embedding 的 Dataset 和 API Key |
| 根据真实知识库生成回答 | 可访问的兼容 Chat Completions 模型服务及其地址、Key、模型名 |

本包没有把模型、RAGFlow 服务或你的账户权限一起封装进来；镜像导入与页面启动不能作为真实采集和回答质量的验收。历史示例数据原地保留在隔离空间，当前源码不会将其纳入正式知识库。

默认推荐连接远端 Linux x86_64 服务器上的 RAGFlow。完整部署、模型配置、Dataset 创建和 Key 获取见 [RAGFlow 部署指南](ragflow-deployment.md)。如需在 Windows 同机部署 RAGFlow，还需额外准备其镜像、依赖和足够资源；本包不会自动完成这一步。

准备好服务后，编辑根目录**已有** `.env`，保留 `POSTGRES_PASSWORD`。当前源码按 [服务配置步骤](windows-deployment.md#5-配置搜索知识库与模型) 填写 `RAGFLOW_*`、`TAVILY_API_KEY` 与 `LLM_*`，然后重新运行 Start，不需配置运行模式。历史镜像仍应使用其随包配置说明，不能据此认定旧镜像已经更新。密钥只放后端配置，不应写入源码或随包转发。

远端服务使用真实 DNS/IP。RAGFlow 若运行在同一台 Windows 的 Docker Desktop，并发布了宿主机 18080，可填：

```dotenv
RAGFLOW_API_BASE=http://host.docker.internal:18080/api/v1
```

容器的 `127.0.0.1` 是容器自己，不能用来访问另一套服务。业务空间首次绑定后，更换端点或 Dataset 需要新的 `KNOWLEDGE_SPACE_ID`；不要直接替换旧绑定。

配置后在本包根目录 PowerShell 运行只读诊断：

```powershell
docker compose -f compose.offline.yaml exec api python -m app.check_ragflow
```

该命令检查版本、Key、目标 Dataset 和文档列表权限，不上传或删除资料。页面配置检查只验参数，不能代替实际连通检查。诊断成功后，再用一篇公开网页完成真实搜索、预览、人工确认、解析、ready 和引用问答闭环；之后再扩大规模。

## 常见问题

| 提示或现象 | 处理方式 |
|---|---|
| 镜像文件 SHA-256/哈希不匹配 | 停止使用该副本，重新取得完整发布包并解压到新目录；检查传输或磁盘错误。不要修改 manifest 来让校验“通过” |
| 镜像文件或 manifest 缺失 | 完整解压，保留目录结构；不要只拷贝 `.cmd` 或源码文件夹。确认拿到的是预装镜像包 |
| 本地镜像不存在、导入中断 | 检查配套镜像文件、Docker 磁盘容量和引擎状态，再重新 Start；先看导入日志，不要通过在线 pull 替代随包版本 |
| 镜像 ID 不一致 | 不要手动改标签或接受未知镜像；用完整可信包重新校验、导入，并保留错误日志 |
| 错误架构、exec format error | 检查 Windows 是否 x64，Docker 是否 Linux containers，镜像是否本包 Linux amd64 版本；不要混用 Windows 或 ARM 镜像 |
| Docker 未安装或未响应 | 先完成系统准备并启动 Docker Desktop；镜像包不能代替运行环境 |
| 8080 被占用 | 在已有 `.env` 改 `WEB_PORT` 为一个空闲端口，再启动；不关闭未知进程 |
| 有旧卷但缺 `.env` | 恢复原配置，不重新生成密码、不删除旧卷 |
| 网页出现但 worker 离线 | 查看 api/worker/db 日志，等待全部检查通过，不能只凭页面判断成功 |
| 提示需要联网下载或编译 | 核对离线 manifest、镜像文件与 `compose.offline.yaml` 是否完整，并使用根目录的启动入口 |
| 磁盘不足 | 同时检查解压目标盘与 Docker Desktop 数据盘；保留业务数据，不执行不加区分的卷清理 |
| 页面正常但采集、入库或回答失败 | 分别检查网络、RAGFlow 版本/权限、Tavily 与模型配置；导入本地镜像不等于已接通外部服务 |

日志分享前移除密钥与业务资料，不要发送 `.env` 或包含展开凭据的完整 Compose 配置。

本包默认是一套进程对应一个业务空间；主题不是权限边界，尚无完整多租户授权。需要对外访问时应另行配置 HTTPS、反向代理认证与网络限制。具体交付版本的构建及验证范围见 [发布验证记录](release-verification.md)，目标 Windows 上仍应完成启动、停止重启保留数据和真实服务接入验收。
