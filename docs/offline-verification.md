# Windows 预装镜像包验证记录

日期：2026-11-06。发行名：`Fieldnotes-Windows-Offline-20261106`。目标环境：Windows 11 x64 + Docker Desktop WSL 2 / Linux containers。构建、导入和运行验收在 macOS ARM64 主机的 Docker Linux amd64 容器中完成，不等同于 Windows 实机验收。

## 本次交付

- 三个实际运行镜像：`fieldnotes-offline/backend:20261106`、`fieldnotes-offline/web:20261106`、`fieldnotes-offline/db:20261106`，平台均为 Linux amd64。API 与 worker 共用后端镜像。
- `offline/images.tar` 大小 **924,942,336 字节**（约 925 MB / 882 MiB）。OCI 镜像层本身已压缩，ZIP 直接存储镜像归档，避免无收益的重复压缩。
- 随包提供完整应用源码、依赖锁文件、测试、Windows 启停工具、离线使用和 RAGFlow 部署指南，以及每个文件的 SHA256 清单。
- 不含 Docker Desktop / WSL 2 安装程序、RAGFlow 服务镜像、模型、真实账号密钥、旧数据卷或本次测试数据。

## 已执行验证

| 项目 | 结果 |
|---|---|
| 镜像导出与重新导入 | 实际导出三个 amd64 标签，移除本次新建的发布标签后从本地归档重新导入；三个镜像的身份与平台均匹配清单，其他原有镜像保留 |
| 归档内容 | 40 个内容寻址 blob 的 SHA256 全部匹配；三个镜像的配置、平台 manifest、层存在性、长度和列表一致 |
| 当前代码一致性 | 后端 26 个应用 Python 文件与镜像逐个哈希相同；前端 4 个生产构建文件相同，镜像额外保留官方 Nginx 的 `50x.html` |
| 启动配置 | 独立项目 `fieldnotes-offline-check` 使用 `compose.offline.yaml`，所有服务固定 amd64、无 build、`pull_policy: never`；启动明确传 `--no-build --pull never` |
| 禁止外联的运行 | 测试专用网络设为 `internal: true`；API 容器对外部 IP 的 TCP 连接返回网络不可达；在该网络内经前端 Nginx 访问 API 完成下述闭环 |
| 完整演示闭环 | 8 项全部通过：就绪和空库检查、空库无依据回答、收集 3 份而不自动入库、选择 1 份变为 ready、6 个切片、带 1 个来源和 `[1]` 的 SSE 回答、删除即时禁止引用、删除完成与历史引用不可用 |
| 抓取浏览器 | 在隔离网络中的 worker 内，以 UID 10001 启动随镜像安装的 Crawl4AI 0.9.5 / Chromium，处理本地 HTML 并生成 Markdown 成功 |
| 停止与重建 | 停止并移除测试容器而保留卷，再使用原始离线 Compose 重建；3 份候选、入库/删除任务、删除状态、对话历史和原文件卷测试文件均保留 |
| 宿主访问 | 移除测试专用 internal 网络覆盖后，原始 Compose 正确发布 `127.0.0.1:18080`；网页 HTTP 200、API ok、worker 在线。发布默认端口仍是 8080 |
| 打包器损坏输入 | 10 项合成小归档验证符合预期：正常输入通过；缺层、损坏 blob、两类错误平台、重复路径、层顺序不符、diff_ids 数量错误及两类大小错误均被拒绝 |
| Windows 入口 | CMD 为 ASCII CRLF，PowerShell 为 UTF-8 BOM CRLF；静态审阅覆盖缺失清单、哈希校验、版本/平台核验、禁止在线构建、保留 `.env` 与数据卷、网页/API/worker 就绪检查 |
| 最终 ZIP | 打包时执行完整 ZIP CRC 检查及逐文件 SHA256/大小复核，并生成 ZIP 自身 SHA256；解压到含中文和空格的目录核对清单、镜像、启动入口和离线 Compose |

`internal: true` 仅用于本次验收，不写入交付 Compose。本机 Docker 在这种网络下不发布宿主端口，因此隔离网络测试从 API 容器经 `web:80` 访问前端；之后另行验证了原始 Compose 的宿主端口和持久化。真实互联网采集需要正常网络。

底层应用沿用此前已通过后端 243 项、前端 6 项测试及生产构建的相同代码与镜像。本次新增的是离线镜像导入、启动配置与打包工具，没有把旧测试次数重复计为新一轮完整应用测试。此前记录见 [源码包验证记录](release-verification.md)。

## 验证边界

- 尚无 Windows 目标主机，未运行 Windows PowerShell 5.1 的真实双击启动、停止、重启流程。尝试获取独立 PowerShell 语法检查环境未完成，不能把 AST 检查计为通过。
- 镜像已在当前 Docker containerd 存储中重新导入验证。启动器兼容清单中的 config ID 与平台 manifest ID，但旧版 Docker 镜像存储尚未实测。
- 本次断网流程使用内置 demo 语料与模拟知识库；不代表真实 Tavily 搜索、外部网站抓取、RAGFlow 解析检索或生成模型效果已经验收。
- RAGFlow 服务与模型需按 [RAGFlow 部署指南](ragflow-deployment.md) 单独准备。默认建议连接远端服务器；本包不把它们预装到商务本。

目标电脑完成系统准备后，按 [离线使用说明](offline-windows.md) 启动。接入真实服务后，先以一篇公开资料完成采集、预览、人工确认、解析、ready、带来源问答和删除失效的闭环，再扩大规模。
