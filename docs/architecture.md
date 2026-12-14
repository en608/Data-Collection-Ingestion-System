# RAGFlow 实现架构

## 数据流与职责

```mermaid
flowchart TD
  UI[Vue 页面] --> API[FastAPI 业务接口]
  API --> DB[(请求记录、任务步骤、资料、版本、会话)]
  Bind[显式绑定命令] -->|只读验证| RG
  Bind -->|核对成功后写入绑定| DB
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
  LLM --> Publish[复查所有证据版本与范围]
  Publish --> DB
  Publish --> UI
```

业务库是任务、人工确认、主题关联、原文来源和问答范围的依据。RAGFlow 负责远端文件解析、切片、索引及检索；生成模型由后端单独调用。系统不依赖 Dify 或 RAGFlow 自带聊天应用。

原文件保存在 `DATA_DIR/source_files/`，按文件哈希命名，读取时验证路径、文件类型和完整性。数据库中的文件名只用于展示，不能作为任意读取路径。

## 运行入口与配置

API 与 worker 的配置入口固定调用真实搜索、RAGFlow 和生成服务。`get_settings()` 固定使用 `live`；环境变量或旧 `.env` 中的 `APP_MODE=demo` 不再切换到样例流程。内部样例提供器仅供自动化测试显式注入配置，不能通过部署配置启用。见 [配置入口](../backend/app/config.py)、[测试夹具](../backend/tests/conftest.py) 和 [生产入口回归](../backend/tests/test_production_entry.py)。

采集需要 Tavily、目标 RAGFlow 配置及 Crawl4AI 依赖，问答需要 RAGFlow 与生成模型配置；缺项或纯空白值会阻止相应请求，不生成样例资料或模拟回答。配置接口保留兼容字段 `mode: live`，知识引擎为 `ragflow`。`capabilities` 说明配置或依赖是否具备，进程健康、worker 在线及配置无缺项均不代表外部服务已连通。尚未配置外部服务时，不能将页面可访问或自动化测试通过表述为已完成真实联调。

## 一个空间、一个 Dataset、多个主题

`KNOWLEDGE_SPACE_ID` 定义稳定业务身份，`KNOWLEDGE_SPACE_NAME` 用于显示。运行中的 namespace 为 `ragflow:<space_id>`。历史 `demo` namespace 的资料、任务、主题和会话原地隔离保存，不自动迁入当前空间，不参与当前问答；worker 不领取该 namespace 的旧任务。

[空间逻辑](../backend/app/knowledge.py)区分查看、检查与绑定。配置接口、轮询及普通业务请求只查看和检查。新空间由[初始化命令](../backend/app/bind_space.py)确认目标，依次验证版本、Dataset 和文档列表读取权限，再在短事务中写入绑定。冲突时不覆盖其他地址或 Dataset。密钥轮换不改变空间身份。当前每套进程只服务一个空间。

`GET /api/config` 的 `binding.status` 取值为 `unconfigured`、`unbound`、`bound`、`conflict`。`verified_at` 仅记录绑定命令最近一次成功验证同一目标的时间。旧绑定未记录验证时间仍可使用。缺对应配置返回 503，未绑定或目标冲突时相关业务写入和问答返回 409。操作方法见[首次绑定](../README.md#首次绑定空间)。

主题和文档是多对多关系。主题支持两级结构与别名，重名或别名冲突需选择已有主题。重复内容复用同一文档，合并主题归属，不为每个主题单独上传。

本地 `document_topics` 关系是范围筛选依据；选择父主题包含其子主题。主题只是业务组织与查询范围，不具有授权意义。

## 候选核验与解析路由

抓取的网页保留 Markdown 或纯文本；PDF 保留原始字节，下载上限 15 MiB。本地 PDF 预览失败不会把搜索摘要充当正文，也不会丢弃已完整下载的 PDF。

候选状态为：

- `eligible`：当前已取得的证据通过所选条件核验。
- `pending`：语言、日期、结构或正文提取等仍未知，不计入目标合格数量；允许人工确认后提交解析。
- `rejected`：已有证据明确不符合条件，不能直接提交。

[统一核验函数](../backend/app/filtering.py)供采集、编辑、提交、解析复核共用。在 `filter_results.policy` 中记录规则版本、处理阶段、时间锚点和证据类型。旧任务缺少锚点时取任务创建时间。编辑类型后重新执行相关性等检查，提交时重新读取原条件，过期的合格标记不能让无关资料通过。当前保留分项结果与人工复核记录，尚未实现每一步的独立历史表。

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

[人工入库](../backend/app/ingestion.py)在同一事务中核验选择、按空间与内容哈希去重、关联主题、建立[入库版本](../backend/app/versions.py)并提交任务。相同的有效文档重复选择不重复上传。删除后重入保留文档 ID，重新生成版本 ID。需检查文档改选另一来源时，新版本保留新候选及网址，原件内容相同可复用远端对象，解析器改变时重新解析。仅补日期或类型复核已有片段时保留版本。

导入、复核、删除、重试任务携带目标版本。旧任务仅能匹配迁移前的标识，已撤回版本不能恢复为可用。新上传按版本 ID 对账，已有远端文档按远端 ID 访问。尚有导入或删除任务在执行的已删除资料须等任务结束后才能重入。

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

[回答校验](../backend/app/answers.py)要求模型返回带证据编号的结论数组，或单独声明证据不足。保留每条陈述带编号的旧文本及固定拒答语兼容。回答只展示实际引用的来源，保留本次召回中的编号。历史消息在读取时检查版本、片段标识及摘录哈希，`availability` 代表当前可用、已失效或版本待核实（`current / withdrawn / unverified`）。旧消息不推测入库版本。

[发布逻辑](../backend/app/chat.py)先在事务外接收完整模型结果，再用 SQLite 写事务或 PostgreSQL 行锁复查送入模型的所有片段所属文档及版本。若文档被撤回、替换或已越出范围，整次生成内容都不发布。结果与引用一起提交后才发送 SSE 的 `sources/delta/done`，前置进度通过 `meta/status` 发送。服务故障发送 `error` 并尝试保存固定提示。

| `answer_status` | 含义 |
| --- | --- |
| `answered` / `partial` | 完整或部分回答，仅发布有合法编号的结论 |
| `no_evidence` / `insufficient` | 无可用召回，或模型判断已有证据不足。前者不调用生成模型 |
| `invalid_citations` | 格式或编号不合规，隐藏模型原输出 |
| `withdrawn` | 发布复查未通过，提示重新提问 |
| `error` | 检索、生成或处理异常，单独提示服务故障 |

## 任务与请求恢复

### 提交和去重

[任务接口](../backend/app/task_routes.py)负责采集、导入、复核、删除和重试。[请求记录](../backend/app/operations.py)以空间、动作和 `Idempotency-Key` 联合唯一，保存规范化输入的 SHA-256 及结果标识。业务写入和请求记录在同一事务中提交。输入校验失败时一起回滚。相同输入重发返回原任务或结果，同号不同输入返回 409。显式再次提交用新号。旧客户端不传请求号仍可调用，缺少请求号时没有这层去重。

| 操作 | 查询记录所用 `action` | 对应结果 |
| --- | --- | --- |
| 创建采集、仅重试失败采集步骤 | `collection`、`collection_retry` | 原任务及会话 ID，采集条件中可带 `client_turn_id` |
| 人工入库、复核、重试、删除 | `import`、`review`、`retry`、`delete` | 任务 ID 和当前任务状态，批量入库另存文档 ID 与跳过数 |
| 新建会话、发送问题 | `conversation`、`chat` | 会话、用户消息及已保存回答的 ID |

查询路径为 `GET /api/operations/{action}/{request_id}`。任务请求的 `accepted` 表示已受理，执行结果以 `job.status` 为准。问答的 `running`、`completed`、`interrupted`、`error` 记录处理进度，与消息的 `answer_status` 分开。生成期间重复提交相同请求返回 409 及 `X-Operation-State: running`。答案与请求关联原子提交，重发时重新检查来源有效性。单 API 重启时将上次进程遗留的生成标记为中断，保留问题，不自动重放模型调用。

浏览器的[请求管理](../frontend/src/operations.ts)把未确认请求号、动作和输入摘要保存在按空间隔离的标签页存储中，最多保留 40 项。常规写请求遇到传输结果不明时用相同请求号再试一次。问答断流时先按号查询。页面恢复只查结果，不自动重新提交正文。

### 步骤调度

[队列](../backend/app/jobs.py)按到期时间和任务类别领取工作，优先删除。每次领取增加 `Job.attempts`，作为租约代次。心跳、进度与写入检查任务、空间、所有者、代次及有效期，同名 worker 的旧租约也不能继续写入。每轮处理一项查询、一批有限并发的抓取或一份文档。等待 RAGFlow 解析时重新计算到期时间并释放执行权。

[步骤记录](../backend/app/steps.py)以任务 ID 和步骤键定位，保存状态、执行代次、下次执行时间、失败数、重试数和正常轮询数。[步骤处理](../backend/app/work_items.py)在短事务内保存以下结果。

- 搜索结果与新网址步骤一起提交，按规范网址去重。候选与对应抓取步骤一起提交。临时读取故障允许延迟 2 秒再试一次。采集结束仍不足且存在失败项时，可手动重试失败的搜索或抓取。
- 文档状态和终态步骤一起提交，批次按文档聚合。单份失败可单独重试。远端上传和解析写入结果不确定时保留意图，优先对账，已完成解析的同版文档可重新读取片段。
- 远端请求和本地事务不能原子提交。中断前没有落库的读取可能重做，无法确认的写入保留待核对状态。旧记录按[迁移边界](ragflow-migration.md#第二阶段升级)处理。

## 分页与页面状态

资料库和知识库由[目录查询](../backend/app/catalog.py)按创建时间和 ID 降序分页，游标关联空间和筛选参数，服务端另行校验空间。每页默认 20 行，范围 1～100。共同参数为 `q`、`status`、`cursor`、`limit` 及可重复的 `ids`（最多 20 项）。资料库另支持 `job_id`。返回 `items`、`total` 和 `next_cursor`，知识库另含整个空间的统计与最近入库时间。候选主查询联接文档状态，文档列表批量加载主题。列表不读原文和完整解析正文，点开详情时再取。

前端以 [workspace.ts](../frontend/src/workspace.ts) 协调[列表和勾选](../frontend/src/useCatalog.ts)、[任务](../frontend/src/useJobs.ts)、[对话](../frontend/src/useConversation.ts)、[草稿](../frontend/src/useDrafts.ts)、[文档操作](../frontend/src/useDocumentActions.ts)、[预览](../frontend/src/usePreview.ts)和[服务状态](../frontend/src/useServiceStatus.ts)。选择限制为 20 份，跨页或筛选隐藏的选择先显示清单。换任务时清空选择，提交前批量重查资格。列表类型从后端响应模型[生成](../backend/app/generate_catalog_types.py)。

启动和重连时读取活跃任务。在线时每轮间隔约 2.5 秒，只查正在跟踪的任务 ID。完成后合并刷新受影响的当前页。空闲时约 15 秒读一次配置与心跳。离线时暂停快速轮询，重连时补查离线期间已消失的活跃 ID。对话按需读取最近任务和会话摘要。

## 存储、迁移与运维

API 与 worker 使用同一正式入口、空间、数据库和服务配置。任务保存在数据库，使用领取租约、心跳和旧租约写入保护。当前按单 API、单 worker 使用，不宣称已经验证任意水平扩容。

本地默认 SQLite，Compose 使用 PostgreSQL。启动时串行检查迁移版本，按需建立字段、表和索引。SQLite 已有库升级前生成 `DATA_DIR/backups/schema-upgrade-*.sqlite`。PostgreSQL、原文件目录和远端 Dataset 需另行备份。

旧 Dify namespace、来源、会话和远端标识原地保留；历史 `demo` 数据同样保留并隔离。二者不自动转换成当前空间的 RAGFlow 文档，也不自动删除远端数据。详见 [迁移指南](ragflow-migration.md)。

候选清理默认 7 天，仅处理当前空间中已结束采集任务下超期且未被文档或入库版本引用的候选。失败、软删除及已撤回版本引用的原件均受保护。`MATERIAL_RETENTION_DAYS <= 0` 关闭清理。原文件清理另检查全部空间的引用，并与保存流程共用目录锁。保存或复用文件会刷新 mtime，给尚未提交的数据库引用保留宽限期。

## 业务接口

完整请求字段以运行中的 `/docs` 为准。

| 方法与路径 | 作用 |
|---|---|
| `GET /api/health`、`GET /api/config` | 进程健康、配置缺项、空间绑定、worker 心跳；健康不代表远端连通 |
| `POST /api/collections` | 收集条件与 `topic_ids`；创建后台任务 |
| `GET /api/collections`、`GET /api/collections/{id}` | 任务列表、进度、候选及核验结果 |
| `POST /api/collections/{id}/retry` | 只恢复仍需处理的失败读取步骤 |
| `GET /api/jobs?active=true` | 当前空间尚未完成的任务及步骤汇总 |
| `GET /api/operations/{action}/{request_id}` | 按请求号查找已受理的任务或问答结果 |
| `GET /api/materials`、`GET /api/v2/documents` | 候选资料与知识库文档的轻量分页，保留旧文档列表接口 |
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
