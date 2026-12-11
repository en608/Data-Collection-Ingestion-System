# RAGFlow 实现架构

## 数据流与职责

```mermaid
flowchart TD
  UI[Vue 页面] --> API[FastAPI 业务接口]
  API --> DB[(任务、资料、主题、会话)]
  Worker[独立 worker] --> DB
  Worker --> Search[Tavily 搜索]
  Search --> Crawl[Crawl4AI 与 PDF 下载]
  Crawl --> Files[Markdown / text / PDF 原文件]
  Files --> Check1[语言、日期、结构保守核验]
  Check1 --> UI
  UI --> Confirm[用户确认提交]
  Confirm --> API
  Worker --> RG[RAGFlow rc3 Dataset]
  RG --> Check2[解析完成后再次核验]
  Check2 --> Ready[ready 或 review]
  Ready --> DB
  API --> Scope[空间 / 主题 / 文档 ready 白名单]
  DB --> Scope
  Scope --> Retrieve[RAGFlow 限定文档检索]
  Retrieve --> Gate[复核范围与原始证据]
  Gate --> LLM[生成回答并校验引用]
  LLM --> UI
```

业务库是任务、人工确认、主题关联、原文来源和问答范围的依据。RAGFlow 负责远端文件解析、切片、索引及检索；生成模型由后端单独调用。系统不依赖 Dify 或 RAGFlow 自带聊天应用。

原文件保存在 `DATA_DIR/source_files/`，按文件哈希命名，读取时验证路径、文件类型和完整性。数据库中的文件名只用于展示，不能作为任意读取路径。

## 运行入口与配置

API 与 worker 的配置入口固定调用真实搜索、RAGFlow 和生成服务。`get_settings()` 固定使用 `live`；环境变量或旧 `.env` 中的 `APP_MODE=demo` 不再切换到样例流程。内部样例提供器仅供自动化测试显式注入配置，不能通过部署配置启用。见 [配置入口](../backend/app/config.py)、[测试夹具](../backend/tests/conftest.py) 和 [生产入口回归](../backend/tests/test_production_entry.py)。

采集需要 Tavily、目标 RAGFlow 配置及 Crawl4AI 依赖，问答需要 RAGFlow 与生成模型配置；缺项或纯空白值会阻止相应请求，不生成样例资料或模拟回答。配置接口保留兼容字段 `mode: live`，知识引擎为 `ragflow`。`capabilities` 说明配置或依赖是否具备，进程健康、worker 在线及配置无缺项均不代表外部服务已连通。尚未配置外部服务时，不能将页面可访问或自动化测试通过表述为已完成真实联调。

## 一个空间、一个 Dataset、多个主题

`KNOWLEDGE_SPACE_ID` 定义稳定业务身份，`KNOWLEDGE_SPACE_NAME` 用于显示。运行中的 namespace 为 `ragflow:<space_id>`。历史 `demo` namespace 的资料、任务、主题和会话原地隔离保存，不自动迁入当前空间，不参与当前问答；worker 不领取该 namespace 的旧任务。

首次配置后，空间绑定规范化的 RAGFlow 地址和 Dataset ID。改变地址或 Dataset 时拒绝复用旧绑定，必须恢复原配置或使用新空间 ID。密钥轮换不改变空间身份。当前每套进程只服务环境变量指定的一个空间，不是用户可切换的多租户平台。

主题和文档是多对多关系。主题支持两级结构与别名，重名或别名冲突需选择已有主题。重复内容复用同一文档，合并主题归属，不为每个主题单独上传。

本地 `document_topics` 关系是范围筛选依据；选择父主题包含其子主题。主题只是业务组织与查询范围，不具有授权意义。

## 候选核验与解析路由

抓取的网页保留 Markdown 或纯文本；PDF 保留原始字节，下载上限 15 MiB。本地 PDF 预览失败不会把搜索摘要充当正文，也不会丢弃已完整下载的 PDF。

候选状态为：

- `eligible`：当前已取得的证据通过所选条件核验。
- `pending`：语言、日期、结构或正文提取等仍未知，不计入目标合格数量；允许人工确认后提交解析。
- `rejected`：已有证据明确不符合条件，不能直接提交。

语言判断仅是中英文正文的启发式规则，代码和 URL 尽量排除。混合或未知不默认判为符合指定语言。日期按来源发表时间和 UTC 窗口核验；窗口以创建收集任务时持久化的 `requested_at` 为锚点，后续解析、重试和人工复核不因等待时间而漂移。未来、未知或无法解析的日期不能假定合格。结构分类不以文件扩展名直接证明论文身份。人工类型声明仍要接受其他条件核验。

| parser_id | 使用条件 |
|---|---|
| `general` | 网页、普通 Markdown、纯文本、FAQ，以及未选特定模板的 PDF |
| `paper` | 论文 PDF 原文件 |
| `manual` | 技术 PDF 原文件 |
| `qa` | 用户明确确认的规范问答 Markdown |

Q&A 格式要求同级 ATX 问题标题、问题以 `?` 或 `？` 结尾、每题有非空纯文本答案；不支持前言、嵌套标题、代码块或 HTML。普通 FAQ 默认 General，不通过模型编造问答对。

## 远端版本契约

仅对接 **RAGFlow v1.0.0-rc3**。基础地址接受根 URL 或 `/api/v1` URL。调用前探测 `/api/v1/system/version`，探测失败、版本不同或响应格式未知时停止，不能默认为兼容。

当前适配器按该版本使用：

- multipart 上传文件，保留扩展名和稳定的本地导入标识。
- `parse_type`、`parser_id` 配置解析器；检查响应是否实际应用。
- 如自定义组件参数，使用该版本的组件作用域格式；不能套用旧版平铺切片参数。
- 显式发起解析，通过 `ingestion_status` 判断状态；未知状态不算完成。
- 检索显式传 Dataset 和文档白名单，并禁用 knowledge compilation 与知识图谱内容。

版本手册与源码入口见 [rc3 API 文档](https://ragflow.io/docs/v1.0.0-rc3/http_api_reference) 和 [rc3 服务端源码](https://github.com/infiniflow/ragflow/tree/v1.0.0-rc3/internal/handler)。本项目兼容性最终由目标实例联调验证，不能把文档中的其他版本示例直接混用。

## 导入、解析和人工检查

```text
queued → importing → indexing → ready
                        └────→ review
              └─────────────→ failed / uncertain
review → 补充原文日期或类型 → indexing → 再次核验
文档 → deleting → deleted / delete_failed
```

- 用户确认后才上传和启动解析；本地文档 ID、远端文档 ID 和原文件哈希持续关联。
- 上传前持久化提交意图，获得远端 ID 后立即保存；网络超时先按稳定文件标识核对，不自动重复上传。
- 解析请求结果不确定时检查已存在任务，不把“没有收到成功响应”当成“未执行”。
- 解析完成后读取可用片段，再核验原收集条件和相关性。满足条件才 `ready`；仍缺证据或条件不符进入 `review`。
- `review` 允许依据原文补充日期和类型；变更保存在 `doc.meta_fields.review_history` 内部记录中，不等同于多用户身份审计。再次读取已有片段核验，不因为人工填写字段就直接放行，也不强行绕过语言检查。
- 删除先撤销本地检索资格，再同步远端；失败保留 `delete_failed`，不假报删除完成。

## 检索范围与生成

当前页面的普通问答固定使用 `all`，覆盖当前空间全部 ready 文档，不提供主题或指定文档范围选择。后端 API 保留 `all`、`topics`、`documents` 三种范围及其校验能力；后两者用于接口调用和回归验证。后端从当前空间的 ready 文档形成白名单。API 的空主题选择、空文档选择和空白名单不会扩大成整库检索。

远端请求使用具体 Dataset 和 document IDs。召回后按白名单过滤，发布答案前再检查文档仍 ready 且仍属于选定范围。跨范围切换不把上一范围的历史问答当成新范围的证据。

来源链接从业务库映射，引用片段来自远端实际切片。检索与引用检查不保证所有结论正确；“有引用编号”不等于结论得到完整证据支持。

真实模型接口流式接收，但后端先缓冲答案，检查引用和来源资格，再整体发布。SSE 提供 `meta/status/sources/delta/done` 事件，`delta` 当前包含完整答案，失败发送 `error`；不是逐 token 展示。没有充分证据时说明资料不足。

## 存储、迁移与运维

API 与 worker 使用同一正式入口、空间、数据库和服务配置。任务保存在数据库，使用领取租约、心跳和旧租约写入保护。当前按单 API、单 worker 使用，不宣称已经验证任意水平扩容。

本地默认 SQLite，Compose 使用 PostgreSQL。启动时串行执行本项目支持的增量 schema 变更并建立缺失表。SQLite 需要增列时先调用数据库备份 API，生成 `DATA_DIR/backups/schema-upgrade-*.sqlite`；PostgreSQL 不自动备份。原文件目录和远端 Dataset 需单独纳入备份。

旧 Dify namespace、来源、会话和远端标识原地保留；历史 `demo` 数据同样保留并隔离。二者不自动转换成当前空间的 RAGFlow 文档，也不自动删除远端数据。详见 [迁移指南](ragflow-migration.md)。

候选清理默认 7 天，仅处理当前空间中已结束 collection 任务、超期且不被任何 Document 引用的 Material。已入库、失败及软删除文档仍引用的原文受保护；`MATERIAL_RETENTION_DAYS <= 0` 关闭清理。原文件孤儿清理另检查全部 namespace 的引用，并与保存流程共用目录锁。保存或复用文件会刷新 mtime，给数据库引用尚未提交的新文件保留宽限期；默认仅清理未引用且 mtime 超过 7 天的文件。软删除文档仍引用的 Material 及其文件继续受保护。

## 业务接口

完整请求字段以运行中的 `/docs` 为准。

| 方法与路径 | 作用 |
|---|---|
| `GET /api/health`、`GET /api/config` | 进程健康、配置缺项、空间绑定、worker 心跳；健康不代表远端连通 |
| `POST /api/collections` | 收集条件与 `topic_ids`；创建后台任务 |
| `GET /api/collections`、`GET /api/collections/{id}` | 任务列表、进度、候选及核验结果 |
| `GET /api/jobs/{id}` | 任意当前空间任务状态 |
| `GET /api/topics`、`POST /api/topics` | 主题及两级关系、别名 |
| `GET /api/materials/{id}`、`GET /api/materials/{id}/file` | 候选正文与保存的原文件 |
| `PATCH /api/materials/{id}` | 提交前调整类型、解析器、主题和 Q&A 格式确认 |
| `POST /api/imports` | `{material_ids: [...]}`，人工选择后提交解析 |
| `GET /api/documents`、`GET /api/documents/{id}` | 文档状态、来源与核验详情 |
| `GET /api/documents/{id}/chunks` | ready/review 文档的实际片段预览 |
| `PATCH /api/documents/{id}/topics` | 更新文档的多主题归属 |
| `POST /api/documents/{id}/review` | 补充 `content_type/published_at` 后重新核验 |
| `POST /api/documents/{id}/retry` | 核对不确定结果或重试失败处理 |
| `DELETE /api/documents/{id}` | 撤销问答资格并创建远端删除任务 |
| `GET/POST /api/conversations`、`GET /api/conversations/{id}` | 会话及消息 |
| `POST /api/chat/messages` | `question/conversation_id/scope/topic_ids/document_ids`，SSE 回答 |

可选 `SERVICE_TOKEN` 使用 `Authorization: Bearer <token>`，只作为共享服务访问控制。默认页面不保存令牌；对外访问由反向代理统一认证。不存在用户、团队或主题级授权模型。
