# RAGFlow 接入与 Dify 版本迁移

当前目标是将新资料流程接到业务方准备的 RAGFlow v1.0.0-rc3；**不是自动把旧 Dify 数据迁入新服务**。

## 1. 准备远端服务

推荐业务方在 Linux x86_64 远端环境准备指定版本的 RAGFlow。在 Mac 上运行本业务系统即可，不需要在 Mac 安装 RAGFlow 全套依赖。

请由业务方创建一个 Dataset，配置可用的 Embedding 模型，确认解析任务服务已就绪，并取得访问该 Dataset 的 API Key。本文不执行真实实例安装、模型下载、Dataset 创建或远端数据写入。

适配器固定 `v1.0.0-rc3`，探测接口为：

```text
GET <服务根地址>/api/v1/system/version
```

真实操作前检查版本。响应无法识别、接口被代理重写或版本不是 rc3 时停止；不要改版本字符串、跳过探测或把其他版本的请求字段直接套入。

## 2. 为业务空间配置稳定身份

更新本机 `.env`，不要把密钥提交到仓库：

```dotenv
APP_MODE=live
KNOWLEDGE_SPACE_ID=research-team
KNOWLEDGE_SPACE_NAME=研究资料库
RAGFLOW_API_BASE=https://your-ragflow.example/api/v1
RAGFLOW_DATASET_ID=
RAGFLOW_API_KEY=
RAGFLOW_API_VERSION=v1.0.0-rc3
```

上述地址是示例；Dataset ID 和 Key 必须由业务方填写。保留并配置 `TAVILY_API_KEY`、`LLM_API_BASE`、`LLM_API_KEY`、`LLM_MODEL`。生成模型配置与 RAGFlow 的 Embedding 配置是两件事。

首次绑定后，空间 ID 对应的端点与 Dataset 不得被静默替换：

| 变化 | 处理方式 |
|---|---|
| 同一实例轮换 API Key | 修改 Key 并重启，不变更空间 |
| 更换 Dataset 或 RAGFlow 地址 | 使用新 `KNOWLEDGE_SPACE_ID`，或恢复原绑定 |
| 新增主题 | 在当前空间新增主题，继续使用同一 Dataset |
| 同一资料属于多个主题 | 增加本地关联，不重复上传 |
| 修改空间显示名称 | 不作为创建新空间或迁移数据的手段 |

当前一个服务实例运行一个空间。空间 ID 提供稳定数据范围，不能代替用户权限系统。

## 3. 旧库升级前后会发生什么

停止旧 API 和 worker 后更新代码及环境配置。已有本机数据建议保留完整副本，包括数据库和 `source_files`；现有 PostgreSQL 由部署方先备份。

新版本启动时：

1. 检查已知旧表结构。
2. SQLite 需要增列时，先生成 `DATA_DIR/backups/schema-upgrade-<时间>.sqlite`。
3. 增加所需字段及空间、主题等表，不清空旧资料。
4. 新 live 流程使用 `ragflow:<KNOWLEDGE_SPACE_ID>` namespace。

旧 Dify 资料、远端 ID、候选和会话保留原 namespace。当前 RAGFlow 问答不会读取这些旧资料作为新空间证据，也不会调用 Dify 删除它们。旧 `DIFY_*` 环境变量不再用于新知识库流程，可在确认保存后从本机配置中移除；不要将其值复制成 RAGFlow 凭证。

SQLite 自动备份只覆盖数据库，不包含原文件、RAGFlow 或 Dify 远端内容。PostgreSQL 执行增量 schema 变更，但没有自动备份。此迁移是固定历史结构的增量升级，不是通用数据库迁移框架。

## 4. 验证最小真实闭环

重新安装或更新依赖，启动 API、worker、前端后，先验证少量真实资料：

1. 检查配置页没有缺项、绑定冲突，worker 在线。
2. 搜索并抓取一篇允许访问的公开网页；确认正文、语言、日期及来源对应。
3. 人工勾选后导入，确认远端只创建一份文件并使用 General。
4. 等待解析完成，检查实际片段和条件核验结果。
5. 对 ready 文档提问，确认引用和原文一致。
6. 用同一文档加入第二个主题，确认没有再次上传；按两种主题范围测试。
7. 加一份文本 PDF；确认保留原始字节，按结构选择 Paper 或 Manual。
8. 测试缺少发布日期的限定时间资料：应保持 pending/review，补原文日期后重新核验。
9. 删除测试资料，确认本地立即排除，远端删除结果明确。

**步骤未实际完成前，不应记录为已通过。** 账户连通、解析质量、原文件 OCR、搜索和生成服务均需要目标环境验证。

## 5. review、失败与不确定状态

| 状态 | 处理方式 |
|---|---|
| `review` | 查看片段与原文，补充可证实的日期或类型，再次核验；不能手工直接切为 ready |
| `failed` | 依据错误检查文件格式、解析器、模型或网络，再通过重试入口恢复 |
| `uncertain` | 先按本地标识或远端 ID 核对上传/解析是否已执行，避免重复提交 |
| `delete_failed` | 文档继续不参与新问答，解决远端问题后重试删除 |
| 版本或空间绑定不匹配 | 修复配置或新建空间后再操作，不复用旧远端标识 |

如果 review 的原因是语言、正文缺失或相关性不足，补日期和类型不能解决；需要重新获取更合适的资料。扫描 PDF 即使保存完好，OCR 仍可能失败。

## 6. 回退与旧资料重新导入

回退代码前先停止 API 和 worker，并保留新版本产生的数据快照。需要恢复数据库时，应使用升级前备份及匹配的旧配置；本项目不提供自动 schema 降级，也不回滚远端写入。

如需把旧 Dify 资料用于新空间，当前采用人工选择、重新获取或专门导出后设计导入流程。不要直接把旧 `provider_document_id` 改成 RAGFlow ID，也不要批量修改 namespace 来伪造迁移。自动迁移、重复校验和版本对应关系属于后续独立工作。
