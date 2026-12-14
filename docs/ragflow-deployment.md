# RAGFlow v1.0.0-rc3 部署与接入指南

推荐把 RAGFlow 部署在 Linux x86_64 服务器，Windows 电脑只运行知域。资源足够时，也可在 Windows 11 x64 的 Docker Desktop WSL 2 Linux 容器环境中同机部署。

**适用版本固定为 `v1.0.0-rc3`，核对日期为 2026-11-06。** 本项目请求 `/api/v1/system/version`，版本不同或响应无法识别时停止操作。本文核对官方 tag `v1.0.0-rc3`（commit 前缀 `03c1246`），不能混用旧版 Python worker、0.22/0.23 教程或最新主分支。本次交付没有替用户运行真实 RAGFlow 实例。

## 1. 硬件与架构

| 方案 | 适用情况 |
|---|---|
| Linux x86_64 服务器运行 RAGFlow，Windows 运行知域 | 推荐；持续使用或笔记本资源有限，通过私网、VPN 或 HTTPS 接入 |
| Windows 11 x64 同机运行两套 Compose | 资源足够的开发/试用环境；使用 Linux containers，不是 Windows 原生安装 |
| 商务本同时运行大模型、RAGFlow 和知域 | 不作默认承诺，模型和解析峰值必须另行评估 |

官方给出的 RAGFlow **建议起步配置**为 4 核 CPU、16 GB 内存、50 GB 可用磁盘，并要求 Docker ≥ 24.0.0、Compose ≥ 2.26.1。它不是保证适用于任何负载的硬性最低值。rc3 提供 Linux x86-64 和 ARM64 镜像；Go 部署文档明确指出 macOS 暂不支持，本指南主路径采用 Linux x86_64。[官方 rc3 Quickstart](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docs/quickstart.mdx)、[Go Docker 说明](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docker/README.md)

我们的容量建议：小规模服务器优先 8 核、32 GB 内存、100 GB 以上 SSD；Windows 同机运行优先 32 GB 以上物理内存，给 WSL 约 16–20 GB。实际需求取决于并发、索引和文件；这不是官方最低要求。只有 16 GB 的 Windows 笔记本优先连接远端 RAGFlow。使用外部模型 API 可避免本地模型的额外内存/显存消耗。

rc3 是 Go 实现：单个二进制运行 API、Admin、Ingestor、Syncer；DeepDoc 的布局识别、OCR、表格识别在进程内使用 CPU 推理。基础部署使用 `DEVICE=cpu`。**镜像不包含 Embedding 模型**，仍要接入模型服务。[官方 rc3 Docker 架构](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docker/README.md)

## 2. 安装 Docker 环境

### 2.1 Linux：全新 Ubuntu 24.04 x86_64

已有 Docker 的服务器先检查 `docker version`、`docker compose version`，满足要求就跳过安装，不要删除已有服务。下面仅适用于尚未配置 Docker 仓库的干净 Ubuntu；其他系统使用对应官方步骤。[Docker Engine Ubuntu 安装](https://docs.docker.com/engine/install/ubuntu/)

```bash
sudo apt update
sudo apt install -y ca-certificates curl git python3
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources > /dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo docker run --rm hello-world
sudo docker version
sudo docker compose version
```

后续统一写 `docker`。Linux 账户没有 Docker 权限时，命令前加 `sudo`；或按组织规范授权专用运维账户。Docker 组权限相当于主机管理员权限，不要向不可信账户开放。

### 2.2 Windows：WSL 2 与 Docker Desktop

使用仍受支持、已更新的 Windows 11 x64，开启 BIOS/UEFI 硬件虚拟化。Docker Desktop 自身最低要求不等于整套 RAGFlow 的要求。[Docker Desktop Windows 安装](https://docs.docker.com/desktop/setup/install/windows-install/)

1. 管理员 PowerShell 运行以下命令，按提示重启。已有 WSL 不必重复安装。

   ```powershell
   wsl --install -d Ubuntu-24.04
   ```

2. 首次打开 Ubuntu，设置 Linux 账户。发行版名不可用时用 `wsl --list --online` 查询。然后在 PowerShell 检查：

   ```powershell
   wsl --update
   wsl --version
   wsl -l -v
   ```

   Ubuntu 应为版本 2；Docker Desktop 当前要求 WSL 至少 2.1.5，建议更新至稳定版本。[Microsoft WSL 安装](https://learn.microsoft.com/en-us/windows/wsl/install)

3. 安装官方 Windows x86_64 Docker Desktop，启动并等待 Engine running。启用 **Settings > General > Use the WSL 2 based engine**，在 **Resources > WSL Integration** 启用 Ubuntu，并使用 **Linux containers**。不要在此 Ubuntu 再安装独立 Docker Engine 与 Desktop 混用。[Docker WSL 说明](https://docs.docker.com/desktop/features/wsl/)
4. Ubuntu 终端运行：

   ```bash
   sudo apt update
   sudo apt install -y git curl python3
   docker version
   docker compose version
   ```

后面的 RAGFlow Bash 命令均在 Ubuntu 终端执行，仓库放在 `~/ragflow-rc3` 等 Linux 路径。知域的 `.cmd` 在 Windows 执行，二者使用同一 Docker Desktop 引擎。

WSL 内存上限不足时，检查并合并 `%UserProfile%\.wslconfig`，不要覆盖已有设置。例如物理内存 32 GB 的测试电脑可考虑下例，数值按真实硬件调整：

```ini
[wsl2]
memory=20GB
processors=6
```

修改后先保存工作、停止两套服务，再在 PowerShell 执行 `wsl --shutdown` 并重启 Docker Desktop。该操作关闭所有 WSL 发行版及运行任务。[Microsoft WSL 配置](https://learn.microsoft.com/en-us/windows/wsl/wsl-config)

## 3. Elasticsearch 内核参数

本指南保留默认 Elasticsearch。rc3 要求 Docker 所在 Linux 主机/VM 的 `vm.max_map_count` 至少 262144；已有更大值时不要降低。[rc3 要求](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docker/README.md)

Linux 先检查，仅不足时设置：

```bash
sysctl vm.max_map_count
# 只有读数不足时执行下一行
sudo sysctl -w vm.max_map_count=262144
```

持久化时检查 `/etc/sysctl.conf` 和 `/etc/sysctl.d/` 是否已有同名配置，按管理员规范合并，避免重复条目。例如确认不存在 `/etc/sysctl.d/90-ragflow.conf` 后创建该文件，写入 `vm.max_map_count=262144`，再执行 `sudo sysctl --system` 并复核。

Windows 在 PowerShell 检查 Docker VM，不能只修改 Ubuntu 发行版：

```powershell
wsl -d docker-desktop -u root sysctl vm.max_map_count
# 只有读数不足时执行下一行
wsl -d docker-desktop -u root sysctl -w vm.max_map_count=262144
wsl -d docker-desktop -u root sysctl vm.max_map_count
```

Docker Desktop/Windows 重启后重新检查；持久化方式随 WSL/Desktop 版本变化，按官方说明合并现有配置。Elastic 最新文档可能推荐更大值，本文数值来自 rc3 的版本要求。[Elastic Docker/WSL 参数说明](https://www.elastic.co/docs/deploy-manage/deploy/self-managed/install-elasticsearch-docker-prod)

## 4. 下载准确版本并初始化

在 Linux 或 Windows Ubuntu 终端执行。目标目录已存在时先检查，不要删除覆盖。

```bash
cd ~
git clone --branch v1.0.0-rc3 --depth 1 https://github.com/infiniflow/ragflow.git ragflow-rc3
cd ragflow-rc3
git describe --tags --exact-match
git rev-parse --short HEAD
cd docker
```

应看到 tag `v1.0.0-rc3`、提交前缀 `03c1246`。正确文件位于当前 `docker` 目录：`.env`、`docker-compose.yml`、`docker-compose-base.yml`。[官方 Compose](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docker/docker-compose.yml)、[依赖定义](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docker/docker-compose-base.yml)

### 4.1 首次启动前生成独立密码

**以下仅用于刚克隆、从未启动的新实例。已有数据卷时不要重新初始化密码。** 修改环境变量不会自动修改已有数据库或管理员账户密码。脚本保留首次修改前的配置，生成独立随机密码，不打印密钥；已有备份时拒绝覆盖。

```bash
umask 077
python3 - <<'PY'
from pathlib import Path
import os, re, secrets
path = Path('.env')
text = path.read_text()
updates = {name: secrets.token_hex(24) for name in (
    'ELASTIC_PASSWORD', 'MYSQL_PASSWORD', 'MINIO_PASSWORD',
    'REDIS_PASSWORD', 'CLICKHOUSE_PASSWORD', 'ADMIN_DEFAULT_PASSWORD',
)}
updates.update({
    'RAGFLOW_IMAGE': 'infiniflow/ragflow:v1.0.0-rc3',
    'DEVICE': 'cpu', 'DOC_ENGINE': 'elasticsearch',
    'SVR_WEB_HTTP_PORT': '18080', 'RAGFLOW_DEV_MODE': 'false',
})
for key, value in updates.items():
    pattern = rf'^{re.escape(key)}=.*$'
    if re.search(pattern, text, flags=re.M):
        text = re.sub(pattern, f'{key}={value}', text, flags=re.M)
    else:
        text += f'\n{key}={value}\n'
backup = Path('.env.before-first-start')
with backup.open('x') as output:
    output.write(path.read_text())
path.write_text(text)
os.chmod(path, 0o600)
os.chmod(backup, 0o600)
print('首次配置已生成，请安全保管 .env，不要上传或分享。')
PY
```

这也为可能启用的 ClickHouse 准备密码；实际启动哪些服务由 profiles 决定。`MEM_LIMIT=8073741824` 是使用该设置的单个容器上限，不是整个栈只需约 8 GB。管理员初始密码只在首次创建超级用户时使用，后续轮换应走账户管理流程。[rc3 环境文件](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docker/.env)、[变量说明](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docker/README.md)

### 4.2 仅发布 Web 入口

官方默认 Compose 发布了多个数据库、对象存储、缓存、消息队列和管理端口。下面生成新的 `.local.yml`，保留内部网络，只发布本机 `127.0.0.1:18080`；不改原文件，已有本地副本时拒绝覆盖。

```bash
python3 - <<'PY'
from pathlib import Path

def without_host_ports(text):
    output, skipping = [], False
    for line in text.splitlines(keepends=True):
        if skipping:
            if not line.strip() or len(line) - len(line.lstrip()) > 4:
                continue
            skipping = False
        if line.rstrip() == '    ports:':
            skipping = True
            continue
        output.append(line)
    return ''.join(output)

base_path = Path('docker-compose-base.local.yml')
main_path = Path('docker-compose.local.yml')
if base_path.exists() or main_path.exists():
    raise SystemExit('本地副本已存在；拒绝覆盖，请检查现有配置。')
base = without_host_ports(Path('docker-compose-base.yml').read_text())
main = without_host_ports(Path('docker-compose.yml').read_text())
main = main.replace('./docker-compose-base.yml', './docker-compose-base.local.yml')
if main.count('  ragflow-cpu:\n') != 1:
    raise SystemExit('Compose 结构与已核验的 rc3 不同，停止生成。')
main = main.replace('  ragflow-cpu:\n',
    '  ragflow-cpu:\n    ports:\n'
    '      - "${RAGFLOW_BIND_IP:-127.0.0.1}:${SVR_WEB_HTTP_PORT:-18080}:80"\n', 1)
with base_path.open('x') as output:
    output.write(base)
with main_path.open('x') as output:
    output.write(main)
print('已生成只发布 Web 入口的 rc3 本地副本。')
PY

docker compose -p ragflow-rc3 -f docker-compose.local.yml config --quiet
```

此转换针对准确 rc3 文件，不是通用 YAML 修改器。只查看端口摘要，避免输出包含密码的完整配置：

```bash
docker compose -p ragflow-rc3 -f docker-compose.local.yml config --format json | python3 -c 'import json,sys; c=json.load(sys.stdin); print({n:s.get("ports",[]) for n,s in c["services"].items()})'
```

默认应只有 `ragflow-cpu` 发布 `127.0.0.1:18080 -> 80`。其他依赖不应有宿主机端口映射。不要分享未过滤的 `docker compose config` 输出。

## 5. 启动与访问

在 `~/ragflow-rc3/docker` 始终使用同一 project 名和本地副本：

```bash
docker compose -p ragflow-rc3 -f docker-compose.local.yml pull
docker compose -p ragflow-rc3 -f docker-compose.local.yml up -d
docker compose -p ragflow-rc3 -f docker-compose.local.yml ps
docker compose -p ragflow-rc3 -f docker-compose.local.yml logs --tail 100 ragflow-cpu
curl -f http://127.0.0.1:18080/api/v1/system/healthz
curl -f http://127.0.0.1:18080/api/v1/system/version
```

首次下载和初始化受网络、磁盘、模型加载影响，可能需要较长时间。`up -d` 返回不代表就绪；等待健康检查 HTTP 200，版本响应成功且值为 `v1.0.0-rc3`。版本接口公开，不能据此证明 Key 和 Dataset 权限正确。

不要把不可信镜像加速源或 `RAGFLOW_DEV_MODE=true` 当成常规修复；出现数据库被更高版本迁移的错误时，应停止并核对版本与备份。[rc3 启动检查](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docker/README.md)

Windows 同机部署可打开 `http://127.0.0.1:18080`。Linux 服务器暂时仅绑定回环时，可在 Windows PowerShell 建立 SSH 隧道后访问相同地址：

```powershell
ssh -L 18080:127.0.0.1:18080 your-user@your-server
```

替换真实用户和地址，保持窗口打开；本机端口占用时更改隧道左侧端口。

供知域长期接入远端时，优先采用 HTTPS 代理或 VPN。受控私网也可在 RAGFlow `.env` 增加 `RAGFLOW_BIND_IP=服务器实际私网IP`，重新 `up -d`，防火墙仅允许知域客户端/VPN 网段访问 18080。不要把 HTTP 与 Key 直接暴露到公网。

只开放必要 Web 入口和受限 SSH，数据库、对象存储、缓存、队列及 Admin 保留内部网络。Docker 发布端口可能绕过常规 UFW 规则，应同时检查绑定地址、云安全组及 Docker 防火墙规则。[Docker 官方防火墙提示](https://docs.docker.com/engine/install/ubuntu/)

## 6. 模型、Dataset 与 API Key

菜单名称按 rc3 官方文档核对，界面语言可能不同。注册/登录自己的账户，不能把初始化密码当公开共享账户使用。

1. 头像进入 **User settings > Model providers**，在 **Available models** 选择服务商并创建 provider instance。
2. 填实例名、API Key、Base URL 等要求字段，选模型、实际验证并保存。在 **Set default models** 选择 Chat 与 Embedding。Dataset 向量化必须有可用 Embedding；复杂模板额外需要什么模型，以实际配置为准。
3. 初次建议使用已开通的外部模型 API；Ollama、vLLM 等本地服务需另行部署，不能只填名字。[模型配置](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docs/guides/models/llm_api_key_setup.md)
4. **Datasets > Create dataset**：填名称、选择 Embedding model，Parse mode 先选 **General**，保存并检查 **Configuration**。建议给知域独立创建一个 Dataset。Embedding 在首次解析前选定；已有向量后切换模型有限制，保存不会自动重算旧向量。[Dataset 操作](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docs/quickstart.mdx)
5. 从头像进入配置页，再到 **API** 页面取得拥有该 Dataset 权限的 Key。不要放入前端代码、截图或聊天消息。[官方 API Key 位置](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docs/develop/acquire_ragflow_api_key.md)

RAGFlow 的模型配置与知域的 `LLM_*` 相互独立：前者负责向量化等，后者生成本项目回答。一个业务空间绑定一个 Dataset，多个主题在知域建立，不需要逐主题建库。网页 Markdown/text、普通 FAQ 用 General；论文 PDF 用 Paper；技术 PDF 可用 Manual；QA 只用于人工确认规范格式的 Markdown 问答。

Dataset ID 不是显示名称。界面未清楚显示时，可用下面只读查询。它隐藏输入 Key，只打印 ID 与名称；超过一页时修改 `page` 重新查询。地址需包含 `/api/v1`。

```bash
python3 -c '
import getpass, json
from urllib.request import Request, urlopen
base = input("RAGFlow API 地址（如 http://127.0.0.1:18080/api/v1）：").strip().rstrip("/")
key = getpass.getpass("API Key（输入不显示）：")
request = Request(base + "/datasets?page=1&page_size=100",
    headers={"Authorization": "Bearer " + key})
with urlopen(request, timeout=30) as response:
    result = json.load(response)
if result.get("code") != 0 or not isinstance(result.get("data"), list):
    raise SystemExit("查询失败，请检查账户权限与地址。")
for item in result["data"]:
    print(item.get("id"), item.get("name"), sep="\t")
print("总数：", result.get("total_datasets", "以实际响应为准"))
'
```

rc3 此接口返回 `data` 数组，顶层为 `total_datasets`；部分旧手册的响应结构不同。[rc3 实际 handler](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/internal/handler/dataset.go)

## 7. 解析最小样本

创建一个不含敏感信息的 `connection-test.md`，内容如下：

```markdown
# 连通测试
知域在人工确认资料后，才把资料送入知识库解析。
```

在 Dataset 的 **Files > Add file > Upload file** 上传并启用 **Parse on creation**。没有自动解析时，选中文档点击 **Run**。完成后打开文档看 **Chunk**，在 **Retrieval testing** 问“资料什么时候送入知识库”，核对命中；失败看文档 **Logs** 和服务日志。[rc3 文件操作](https://github.com/infiniflow/ragflow/blob/v1.0.0-rc3/docs/quickstart.mdx)

此样本只验证 RAGFlow，不会自动成为知域管理的资料；知域仅采用本地登记为 ready 的文档。测试后可删除这份明确的测试文件，不要批量清空 Dataset。

## 8. 配置知域并诊断

先按 [Windows 指南](windows-deployment.md) 启动知域并生成配置。当前源码统一使用真实服务，不提供模式切换；缺少参数时页面可打开，对应业务操作会提示配置要求。编辑**知域源码根目录**已有 `.env`，它不是 RAGFlow 的 `.env`；保留现有 PostgreSQL 密码：

```dotenv
KNOWLEDGE_SPACE_ID=research-team
KNOWLEDGE_SPACE_NAME=研究资料库
RAGFLOW_API_BASE=http://host.docker.internal:18080/api/v1
RAGFLOW_API_KEY=填写实际Key
RAGFLOW_DATASET_ID=填写实际DatasetID
RAGFLOW_API_VERSION=v1.0.0-rc3
TAVILY_API_KEY=填写实际TavilyKey
LLM_API_BASE=填写兼容ChatCompletions的实际地址
LLM_API_KEY=填写实际模型Key
LLM_MODEL=填写实际模型名
SERVICE_TOKEN=
```

| RAGFlow 位置 | 知域容器内使用的地址 |
|---|---|
| 同一 Windows Docker Desktop，Web 发布 18080 | `http://host.docker.internal:18080/api/v1` |
| 远端 HTTPS 代理 | `https://真实域名/api/v1` |
| 远端 VPN/私网 | `http://真实私网地址:18080/api/v1`，限定访问来源 |

容器的 `127.0.0.1` 是容器自身。两个 Compose 项目的服务名也不会自动互通；自定义共享网络时要显式配置和维护。Desktop 的同机访问仍须下列诊断确认，企业策略或主机防火墙可能限制连接。[Docker Desktop 主机访问](https://docs.docker.com/desktop/features/networking/networking-how-tos/)

生成模型的 `LLM_API_BASE` 通常类似 `https://模型服务域名/v1`，知域会追加 `/chat/completions`，不要重复填写该后缀；`LLM_MODEL` 必须是对应账号实际可用的模型标识。RAGFlow 内配置的 Embedding 模型不代替这三项生成配置。

首次绑定后，同一 `KNOWLEDGE_SPACE_ID` 不能静默换地址或 Dataset；新目标使用新空间 ID。旧 Dify 记录保留，不自动迁移或删除远端。重新运行 `START-WINDOWS.cmd` 应用配置，再在知域根目录 PowerShell 执行：

```powershell
docker compose exec api python -m app.check_ragflow
```

这是只读诊断，按顺序检查准确版本、Key 对指定 Dataset 的访问和文档列表权限；不上传、解析或删除。成功退出码 0，单行 JSON 含 `status: ok`、`version`、`document_count`、`steps`；失败退出码 1，中文提示且不回显凭据。执行前需填写实际 RAGFlow 地址、Key 和 Dataset ID。

默认 api/worker 配置和网络相同；自行改过 worker 时再执行 `docker compose exec worker python -m app.check_ragflow`。**页面配置检查只验参数，不等于连通验证；诊断成功也不等于解析质量通过。**

**首次绑定**　当前源码的新空间需在知域项目目录执行 `docker compose exec api python -m app.bind_space`。核对目标后输入 `yes`。该命令会自行执行上述只读验证，通过后才写入知域业务库。已有相同绑定可继续用，重新执行可刷新验证时间。仅运行 `app.check_ragflow` 或刷新设置不会绑定。原生开发环境见[本地命令](../README.md#首次绑定空间)。

## 9. 验收清单

- [ ] 健康检查 200，版本为 rc3，依赖端口未暴露，密码与配置文件受控。
- [ ] Embedding 实际可用，测试 Markdown 能解析、查看片段并检索。
- [ ] 知域只读诊断的版本、Key、Dataset、文档列表检查全部成功。
- [ ] 确认设置显示“已绑定”。用一份资料验证问答，删除后重入，检查历史引用仍失效且新回答使用新版本。
- [ ] Tavily 与生成模型配置完整，worker 在线。
- [ ] 搜索一篇允许访问的网页，人工确认前没有远端上传。
- [ ] 确认后解析完成且条件核验通过才 ready；缺日期/类型进入待核验，补原文依据后再次核验。
- [ ] 问答引用可回到原文，仅当前知识库的 ready 文档参与回答。
- [ ] 分别验证小于 15 MiB 的文本 PDF 与扫描 PDF；上传成功不等于 OCR 成功。
- [ ] 在测试环境验证停止、重启与备份恢复，记录真实结果。

本次核验了官方版本资料及本地 Compose 转换的静态配置；真实 RAGFlow、Windows、真实搜索/LLM 完整闭环均需在目标环境执行，不预先记为通过。

## 10. 停止、备份和恢复

在 RAGFlow 的 `docker` 目录停止但保留容器/数据，再启动：

```bash
docker compose -p ragflow-rc3 -f docker-compose.local.yml stop
docker compose -p ragflow-rc3 -f docker-compose.local.yml start
```

需要移除容器时可用 `docker compose -p ragflow-rc3 -f docker-compose.local.yml down`，**不要加 `-v`，不要执行 volume prune**。

备份包括准确版本、`.env`、本地 Compose 副本、`service_conf.yaml.template` 和其他定制配置、所有启用组件的数据卷。只复制 MySQL 或 PDF 不能恢复完整知识库。备份含密码和业务资料，应限制权限并加密异地保存。

小规模实例可安排维护窗口，停止写入并 `stop` 整个栈，列出范围后对全部卷做一致冷备：

```bash
docker volume ls --filter label=com.docker.compose.project=ragflow-rc3
```

下面只读挂载源卷，写到新备份目录。执行前应已停止栈，确认足够磁盘空间；需要时将 `docker` 换为 `sudo docker`。

```bash
backup_dir="$HOME/ragflow-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -m 700 "$backup_dir"
cp .env docker-compose.local.yml docker-compose-base.local.yml service_conf.yaml.template "$backup_dir/"
git rev-parse HEAD > "$backup_dir/source-commit.txt"
docker volume ls --filter label=com.docker.compose.project=ragflow-rc3 --format '{{.Name}}' > "$backup_dir/volumes.txt"
backup_failed=0
while IFS= read -r volume; do
    test -n "$volume" || continue
    if ! docker run --rm --mount "type=volume,src=$volume,dst=/source,readonly" --mount "type=bind,src=$backup_dir,dst=/backup" alpine:3.20 tar -czf "/backup/$volume.tar.gz" -C /source .; then
        backup_failed=1
        break
    fi
done < "$backup_dir/volumes.txt"
if test "$backup_failed" -ne 0; then
    printf '备份失败：保留现场，不可将此目录用作完整恢复点。\n' >&2
else
    printf '归档结束，仍需核对卷数、文件和恢复结果。\n'
fi
test "$backup_failed" -eq 0
```

任何归档失败都不能视为完整备份；核对卷数、归档、校验和，并在独立环境试恢复。完成后 `start` 并检查健康。辅助 Alpine 镜像首次需下载。

恢复使用相同版本、原配置和全部一致备份，在隔离干净目标建立空卷、恢复各卷内容并检查 UID/GID，再启动验证。不要解压覆盖运行中的数据库、混用不同时间点/版本的卷，或删除现有实例以“方便恢复”。现有实例先保留完整副本，因此这里不提供会覆盖现有卷的一键命令。

知域自己的 PostgreSQL、原文件卷和 `.env` 需单独备份。源码包不含业务数据，Mac SQLite 不会自动转为 Compose PostgreSQL，详见 Windows 指南。

## 11. 故障定位

| 现象 | 检查与处理 |
|---|---|
| 镜像下载超时 | 检查官方仓库、代理、DNS；重试 pull，保留版本，不删除数据卷 |
| Elasticsearch 退出 | 看 `logs --tail 100 es01`，检查 Docker VM 的内核参数、内存和磁盘 |
| OOM/退出码 137 | 查看 `docker stats --no-stream` 和日志，增加资源、减少并发，不能把 MEM_LIMIT 当总预算 |
| 浏览器可用，知域容器连接失败 | 同机地址用 host.docker.internal，检查发布端口、Desktop 网络与主机防火墙 |
| 版本不匹配 | 核对 tag、镜像、实际访问端点与代理，不关闭版本校验 |
| 数据库由更高版本迁移 | 停止；选择相容版本或完整匹配备份，不开启生产开发绕过 |
| Key/Dataset 权限失败 | 使用 Dataset 所属账户的 Key，核对准确 ID，版本公开接口成功不能证明权限 |
| 解析停滞或失败 | 文档 Logs、ragflow-cpu 日志、Embedding 限流/鉴权、文件、解析器与资源 |
| PDF 乱码、空白、表格损坏 | 对照原文检查 OCR/布局结果，换原文件或解析方案，不强行认定通过 |
| 改密码后连不上原数据库 | `.env` 不会轮换已有账户，先恢复原配置并核对数据卷 |
| 端口占用 | 更换空闲 Web 端口并同步 API 地址，不关闭未知服务 |

起点命令：`docker compose -p ragflow-rc3 -f docker-compose.local.yml ps`、`logs --tail 100 ragflow-cpu`，必要时看具体依赖日志。分享日志前清除凭据与资料。

本系统当前为一个空间、一套共享访问配置，主题不是权限边界，没有完整多租户或逐文档授权。语言、日期、结构采用保守规则，不保证百分之百准确；不确定项保留待核验，扫描 PDF 也可能 OCR 失败。通过少量样本后仍需按真实资料类型做质量评测，再扩大规模。
