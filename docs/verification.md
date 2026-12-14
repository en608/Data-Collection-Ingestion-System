# 验证记录

最新结果见[第二阶段重构验收](#第二阶段重构验收2026-12-14)。各节数据适用于对应日期的源码与环境。

## 当前 RAGFlow 重构

本轮目标为 RAGFlow **v1.0.0-rc3**、稳定业务空间、多主题关联、原文件解析、条件再核验与限定范围问答。

验证日期：2026-11-04。以下为本轮执行记录，不沿用旧版计数。真实外部服务仍需目标环境验证，不能以本地演示、测试夹具或模拟响应代替。

| 检查 | 本轮记录 |
|---|---|
| 后端测试 | `pytest backend/tests -q`：214 项全部通过，1.45 秒；废弃 Dify 适配器及其专属测试已删除 |
| 前端测试与构建 | 前端 6 项测试通过，生产构建通过 |
| 启动脚本静态检查 | `bash -n` 与 `python -m py_compile scripts/dev.py` 通过；本轮只修改提示文字 |
| 浏览器业务验收 | 通过：主题与别名、pending 选择入库、review 复核、原 PDF、实际片段预览、多主题/多文档范围、空范围禁发、删除及历史引用、390px 手机布局；均为 demo 验收 |
| Compose 配置静态检查 | 2026-11-04：`docker compose config --quiet` 通过；不代表构建或启动成功 |
| 真实 RAGFlow rc3、Tavily、生成模型完整链路 | 待业务方提供服务配置并在目标环境验证 |
| Docker 镜像构建、PostgreSQL 和 Compose 联调 | Docker 守护进程未启动，未实跑；待目标环境验证 |
| 真实 Crawl4AI 抓取 | Python 官方 asyncio 文档抓取成功，正文 6,287 字符，判定 `en/technical/eligible`，路由 `general`；保存 Markdown 后原始字节校验通过 |
| PDF 测试夹具 | 带明确测试标识的 PDF，经 Poppler 渲染视觉检查及浏览器 Blob 内嵌预览通过；不代表真实 RAGFlow OCR 成功 |
| FAQ、论文、OCR、表格等真实效果 | 按 [评测计划](evaluation.md) 执行 |

后端测试覆盖保守筛选规则、原文件存储、解析路由、增量 schema、稳定空间与多主题、问答范围、上传/解析恢复、删除竞态、HTTP 异常，以及搜索和生成服务的模拟响应。时间窗口使用任务创建时的 `requested_at`；人工日期/类型变更记录在 `review_history`；源文件清理覆盖跨空间引用、共享目录锁和新 mtime 宽限。

真实网页抓取对象为 [Python asyncio 官方文档](https://docs.python.org/3/library/asyncio.html)，在临时目录完成保存与校验，没有新增用户资料。该检查验证真实网页抓取及本地规则/存储，不等于 Tavily 搜索、RAGFlow 上传解析或生成模型全链路验证。浏览器业务验收结果见下方补充记录。

首次真实接入依照 [迁移与接入指南](ragflow-migration.md)，记录实例版本、Dataset、模型及资料版本。不得在缺少真实执行记录时声称外部联调完成。

## 历史基线：2026-11-03

以下是**重构前 Dify 首版**的历史记录，不代表当前 RAGFlow 版本已经通过相同检查：

- macOS、Python 3.12、Node.js 24.19、本地 SQLite 演示环境。
- 当时后端 76 项测试、前端 4 项测试、构建、依赖审计及 Compose 配置检查通过。
- 当时验证了本地服务启动、首次建表并发、示例收集、人工勾选、引用展示、删除后排除及移动端交互。
- 当时单独用 Crawl4AI 抓取过 Python 官方 asyncio 文档；这不构成当前真实搜索—RAGFlow 解析—生成链路的证明。

`screenshots/` 目录内的旧截图只展示当时的演示界面和流程；不能用来证明 RAGFlow 解析、Embedding 或当前版本的新功能。后续截图应记录对应版本及验证日期。


### 浏览器验收补充（2026-11-04）

在明确标注的本地 demo 模式完成桌面及 390px 手机验收：创建主题/子主题/别名、从4份待核验资料中仅提交2份、review状态排除问答、留空复核不会批准、按测试日期再次核验、非法QA格式拒绝、PDF原文件预览、指定主题/文档问答、删除后不参与新回答与历史证据撤回标记。原有用户文档未修改。测试资料及主题使用QA标记，PDF文件内亦标明仅用于测试。

截图：
- [桌面页面](screenshots/ragflow-desktop.png)
- [待核验文档](screenshots/ragflow-review.png)
- [原始 PDF 预览](screenshots/ragflow-pdf-preview.png)
- [指定文档问答](screenshots/ragflow-document-chat.png)
- [手机问答](screenshots/ragflow-mobile-chat.png)
- [已移除的历史引用](screenshots/ragflow-deleted-source.png)

最后增加一项自动化回归：同一内容在新收集任务中再次明确选择时，需检查文档可以按新条件重新核验；复用原远端文件，不重复上传，不直接设为ready。最终后端共214项全部通过，前端6项与生产构建通过。

最终服务重启后，5173页面与8000健康接口均返回200，配置接口报告worker在线。本次保留本地服务运行；没有运行真实RAGFlow、Tavily、生成模型或Docker/PostgreSQL完整联调。

### 本机运行核对（2026-12-10）

用户要求启动知域。本次在 macOS 本机发现服务已运行，因此复用现有进程，不重启，不修改业务源码或配置，未触发采集、入库或问答。

- `http://127.0.0.1:5173/` 返回 HTTP 200。
- `http://127.0.0.1:8000/api/health` 返回 HTTP 200，`status=ok`、`version=0.2.0`、`mode=demo`。
- 经前端代理访问 `/api/config`，确认 `knowledge_engine=demo`、`worker.online=true`、`binding_error=null`。
- 已请求在应用侧栏打开页面，工具返回 queued；这不作为浏览器交互验收。

上述检查仅证明当时本地页面、API 与 worker 可用，不代表真实 Tavily、RAGFlow、生成模型联调或 Windows 实机验收通过；后两项仍待按既有计划执行。

## 对话前端改版验收（2026-12-10）

用户确认开始修改后，将主入口改为 Codex 风格对话，并将资料库、知识库、设置放入侧栏。实现见 `frontend/src/App.vue`、`frontend/src/workspace.ts`、`frontend/src/components/ConversationView.vue` 和相关库页面组件。此轮只改前端及说明文档，未改后端接口、数据库结构、真实服务配置或已有业务资料；此前 Windows 包未重新发布。

测试环境为 macOS 本机、Vue/Vite、独立 FastAPI 与 worker、临时 SQLite 数据库、`demo` 模式。浏览器写入测试全部使用 5174/8001 独立服务及 `ui-qa-20261210` 空间，与用户原有 5173/8000 环境分离。以下均是内置样例验证，不代表真实搜索、RAGFlow 解析或生成效果。

| 检查 | 实际结果 |
| --- | --- |
| 前端自动化与构建 | `npm --prefix frontend test`：30 项通过（6 项原有 API/SSE、18 项采集意图、6 项工作区交互）；`npm --prefix frontend run build`：Vue/TypeScript 类型检查与 Vite 生产构建通过。本次未重跑后端历史测试。 |
| 采集确认边界 | 输入“收集 3 份 RAG 中文资料”只生成条件卡；确认前采集任务数为 0，确认后创建 1 个任务并返回 3 份样例。 |
| 条件修改与草稿 | “5 份中文论文，近三年”提示不支持的时间范围并禁止确认；随后只改数量仍保留时间警告。手动选择支持的条件后可继续；刷新后恢复数量、主题及选填用途。 |
| 人工入库 | 采集后知识库为 0 份；仅勾选一份文档后提交，只有该文档进入 ready，其他两份仍为候选。 |
| 原文、片段和引用 | 可打开候选原文、读取该 ready 文档的 6 个演示片段；限定该文档提问，回答带 1 条引用，引用可打开对应证据片段。 |
| 主题整理 | 从对话入口创建主题与别名，再通过文档编辑关联主题，知识库列表显示保存后的主题。 |
| 删除与空范围 | 删除唯一 ready 文档后，历史引用显示“来源已失效”；原指定文档范围清空，自动模式普通问题的发送按钮禁用。主动切换全部资料后回答“资料不足”，没有新引用。 |
| 跨任务勾选 | 第二次采集 2 份资料；在资料库勾选只属于第一次任务的候选，再回第二次采集卡，显示选择 0 份且禁止提交，不会上传隐藏的其他任务选择。 |
| 桌面与手机 | 检查桌面 1200px 与手机 390px 的对话、资料列表、设置、侧栏展开/收起；手机页面宽度与文档宽度均为 390px，无横向溢出。 |

本轮验收截图：

- [对话采集卡](../output/ui-previews/implemented-chat-desktop.png)
- [资料库](../output/ui-previews/implemented-materials-desktop.png)
- [知识库与实际片段](../output/ui-previews/implemented-knowledge-desktop.png)
- [设置](../output/ui-previews/implemented-settings-desktop.png)
- [带引用回答](../output/ui-previews/implemented-answer-desktop.png)
- [手机回答](../output/ui-previews/implemented-answer-mobile.png)、[手机资料库](../output/ui-previews/implemented-materials-mobile.png)、[手机设置](../output/ui-previews/implemented-settings-mobile.png)

收尾检查发现原 5173 前端未监听，而原 8000 API 与 worker 正常；已单独恢复 5173 前端，复用既有后端。独立测试服务在验收后停止，原业务服务保留运行。页面、代理健康接口和 worker 就绪检查与浏览器实装界面核对均通过。

交互边界：采集意图由前端规则识别，不是大模型代理；不支持的条件需要用户修正并确认。采集卡和草稿按当前浏览器、模式、业务空间与会话保存，每个会话最多保留最近 50 条，不支持跨浏览器同步；采集任务和问答历史仍由后端持久化。设置页只读展示真实配置状态，未提供网页保存密钥或远端连接检查；“已配置”不等于外部服务已经实测连通。


## 对话与知识库精简验收（2026-12-11）

用户指出模式切换、问答范围、关联主题、内嵌管理页面及第二侧栏过于复杂，并提供 RAGFlow 的知识库卡片与文件表格作为参照。本轮将对话简化为消息、输入框和发送；采集条件只在明确请求采集后出现，结果跳转资料库管理。资料库取消主题标签与第二侧栏，保留搜索、入库状态、原文预览和手动选择。知识库改为真实工作空间卡片进入文件列表，包含名称、入库日期、分块数、解析方式、状态及操作，点击后查看原文或分块。

普通问题默认请求当前空间的全部可用文档，旧范围及模式不再影响隐藏行为；删除了“选中文档后提问”的旧入口和提示。后端的 ready 白名单、引用检查及范围接口均未修改。原主题与文档关联仍保留，只移除界面入口，不删除已有资料。当前一个空间只绑定一个 Dataset，因此不把主题伪装成多个知识库。设置仍只读；没有加入未实现的启用开关、上传文件或新增知识库按钮。

本次环境：macOS、Vue/Vite，独立 5174/8001 demo API 与 worker、临时 SQLite，业务空间 `simple-ui-1211`。所有采集、问答和删除写入只发生在该临时库，原 5173/8000 用户环境只读检查。

| 检查 | 结果 |
| --- | --- |
| 前端自动化 | `npm --prefix frontend test`：32 项通过，含 6 项 API/SSE、18 项采集意图、8 项工作区交互；验证默认全库请求不继承旧 IDs、采集前确认、输入识别、独立页面导航及隐藏选择不误提交。 |
| 构建 | `npm --prefix frontend run build`：Vue/TypeScript 与生产构建通过。未重跑无改动的后端历史测试。 |
| 采集及入库 | 输入 3 份中文 RAG 资料，确认前任务数为 0；确认后取得 3 份样例，在资料库仅选 1 份入库，ready 文档为 1 份、6 个演示分块。 |
| 简洁对话 | 输入区仅 1 个发送按钮，没有模式、范围、内嵌库或行内勾选；直接提问得到带引用回答，引用可打开对应原文证据。 |
| 知识库页面 | 1 张真实空间卡片、1 行文件；六列表头、搜索无结果/恢复、6 个分块预览、删除确认均通过。无主题侧栏或标签。 |
| 删除后问答 | 删除唯一文档后文件列表显示空库，直接提问返回资料不足且无新引用。 |
| 手机布局 | 390px 下对话输入可用，知识库文件表在自身容器内横向滚动，页面宽度保持 390px。 |
| 原地址核对 | 5173 新知识库卡片页面已加载，无界面错误，仍为 demo；原 API、worker 和已有资料继续复用。 |

截图：[简洁对话](../output/ui-previews/simple-chat-20261211.png)、[空白对话](../output/ui-previews/simple-home-20261211.png)、[知识库卡片](../output/ui-previews/simple-knowledge-cards-20261211.png)、[文件列表](../output/ui-previews/simple-knowledge-files-20261211.png)、[手机知识库](../output/ui-previews/simple-knowledge-mobile-20261211.png)、[手机对话](../output/ui-previews/simple-chat-mobile-20261211.png)。

以上是本地演示及前端验收，不能代表真实 Tavily、RAGFlow 或生成模型联调。未重新发布 Windows 包或推送 GitHub。本节替代 12 月 10 日关于前端模式、主题与范围选择入口的描述，旧记录保留当时背景。


## 统一正式入口验收（2026-12-11）

用户要求只保留一个正式使用入口，不再区分演示或其他运行模式。当前源码的 API、worker 均由 `get_settings()` 固定取得真实服务配置；旧环境变量或 `.env` 中的 `APP_MODE=demo` 不再启用样例。内置样例只在自动化测试中显式注入使用。前端取消模式标记、演示说明与样例替代状态，设置页显示服务参数是否齐备和 worker 心跳；“已配置”不等于远端连接验证成功。

缺少 Tavily、RAGFlow 或 Crawl4AI 时，采集确认卡提示缺项并禁止提交，直接调用后端也会拒绝；缺少 RAGFlow 或生成模型时不生成问答。旧 `demo` 空间中的任务、资料、会话和主题原地保存，不显示于当前正式空间，也不参与检索或被当前 worker 领取。没有将示例记录迁移成正式资料，没有修改本机密钥或现有文档。

本次环境：2026-12-11 北京时间，macOS、本机 Python 虚拟环境、Vue/Vite、SQLite。自动化测试使用独立临时数据库；页面检查使用本机 5173/8000 的正式入口，只读浏览，没有提交采集、入库、删除或问答。

| 检查 | 实际结果 |
| --- | --- |
| 后端回归 | `.venv/bin/python -m pytest backend/tests -q`：250 项通过，包含新增 7 项生产入口检查：旧环境/.env 无法启用样例、空白配置识别、缺配置/依赖阻止入队、旧数据和心跳隔离、worker 不领取旧样例任务、空正式库不调用远端或样例生成。 |
| 前端回归 | `npm --prefix frontend test`：33 项通过。新增检查覆盖缺搜索/知识库/网页解析时按钮处理、直接提交与对话确认均不创建采集请求，草稿保留；回答模型缺项不阻止独立采集。 |
| 生产构建 | `npm --prefix frontend run build`：Vue/TypeScript 检查和 Vite 生产构建通过。 |
| 启动及部署文件 | Python 启动器/离线打包脚本 AST 检查、`bash -n` 通过；Windows 启动器 BOM/CRLF、首次配置 CreateNew、随机数据库密码及旧卷保护静态检查通过。本机无 PowerShell，未执行 Windows 实机启动。 |
| 本机运行 | 恢复 API，停止已识别的两个旧项目 worker 并启动一个新版 worker；复用原前端。代理 `/api/config` 返回 `mode=live`、worker 在线，搜索/知识库/模型能力均为 false，Crawl4AI 包检测为 true；明确列出 7 项缺失配置。 |
| 数据隔离 | 重启前业务库只有旧 `demo` 空间的 12 个任务、4 个文档、6 个会话且无排队/运行任务；正式 API 的任务、文档、会话列表均为 0。旧记录仍保留。 |
| 桌面页面 | 对话仅输入和发送，无模式提示；设置准确显示搜索、RAGFlow、模型待配置及 Crawl4AI 依赖已检测；默认知识库卡片为 0 个文件，进入后显示空库。 |
| 手机页面 | 390px 设置页可访问，页面宽度保持 390px，无模式文案或横向溢出。 |

截图：[正式入口对话](../output/ui-previews/formal-chat-20261211.png)、[服务配置](../output/ui-previews/formal-settings-20261211.png)、[手机设置](../output/ui-previews/formal-settings-mobile-20261211.png)。

模板、Windows 首次配置、启动提示及 README/架构/部署/迁移/评测说明已同步；本轮未重新打包镜像或源码压缩包，也未推送 GitHub，旧发布包仍按原版本运行。本机未配置 Tavily Key、RAGFlow 地址/Key/Dataset、生成模型地址/Key/名称，因此真实搜索—解析入库—引用回答仍未联调，下一步是填写配置、重启 API/worker 并用一份公开资料验证完整流程。本节替代此前“本机仍运行 demo”的当前状态描述，历史演示成绩保留其原日期与适用范围。

## 架构升级前核对（2026-12-14）

本次为[架构升级提案](architecture-upgrade-proposal.md)建立基线。检查对象为当天的本地源码。以下现象均在升级前观察到，修复及新架构尚待确认与实施。

### 现有测试与构建

北京时间 2026-12-14，macOS 26.5.1 arm64，Python 3.12.14、Node.js 24.19.0。在项目根目录运行 `.venv/bin/python -B -m pytest backend/tests -q -p no:cacheprovider`，250 项通过。运行 `npm --prefix frontend test`，33 项通过。将前端源码、入口和构建配置复制到临时目录，复用现有依赖运行 `npm --prefix "$tmpdir/frontend" run build`，类型检查和生产构建通过。未替换项目原有构建产物。

### 五项专项检查

前四项用临时 SQLite、独立原文件目录、合成正文、FastAPI TestClient 和占位服务参数执行，进程内阻断网络连接及域名解析。应用使用正式入口逻辑，仅在测试进程替换远端解析、检索和生成调用。第五项直接调用校验函数。专项检查是一次性核对，未加入上面的自动化测试数。

| 检查 | 复核方法 | 当天观察结果与边界 |
| --- | --- | --- |
| 空间绑定 | 空库且知识库参数齐备，查询绑定，调用一次 `GET /api/config`，再将测试 Dataset 从 A 改作 B 并读取配置。见 [配置接口](../backend/app/main.py#L132) 和 [空间逻辑](../backend/app/knowledge.py#L16)。 | 首次读取前无记录，读取后已绑定 A。改成 B 返回绑定冲突。过程中没有验证任何远端服务。 |
| 编辑候选 | 创建不限语言与类型的“图神经网络”任务，用 `save_material` 保存无关的长篇植物观察记录。用 `PATCH /api/materials/{id}` 仅声明文章类型。见 [初筛](../backend/app/services.py#L52)、[编辑入口](../backend/app/main.py#L264) 和 [解析复核](../backend/app/services.py#L192)。 | 原相关度为 0，状态为 `rejected`。编辑后相关度项消失，状态改为 `eligible`。本项止于候选层，后续解析仍有复核。 |
| 旧引用 | 对合格测试资料调用导入接口，执行对应任务并问答。删除并执行删除任务，再导入同一候选。让替身返回不同远端文档和片段 ID。三个节点均读取原会话。见 [重入](../backend/app/main.py#L327) 和 [历史引用](../backend/app/main.py#L493)。 | 本地文档 ID 复用。旧片段 c1 的 `available` 依次为 true、false、true，第二次解析返回的是 c2。确认历史状态误标，未证明真实服务更换片段的频率。 |
| 列表查询量 | 用 SQLAlchemy `before_cursor_execute` 统计单次 `GET /api/documents` 内的 SELECT。先用 1 份可用文档，再加入 19 份待处理文档，每份关联独立候选，均无主题。见 [列表](../backend/app/main.py#L367) 和 [序列化](../backend/app/main.py#L68)。 | 1 行为 3 次，20 行为 41 次。仅计 SQL 数量，未测生产延迟。另由[前端读取逻辑](../frontend/src/workspace.ts#L525)与[任务上限](../backend/app/main.py#L188)推算，100 个任务一次目录刷新可发出 1 次列表和 100 次详情请求，此项是静态推算。 |
| 拒答与引用 | 在存在编号 1 的来源时，对 [validate_answer](../backend/app/chat.py#L72) 分别传入“当前知识库资料不足。”及带有效编号但内容无关的测试结论。 | 前者被替换为缺少引用的报错，后者原样通过。这验证了编号检查的能力边界，未测实际模型的错误率。 |

未触碰用户业务库、真实原件或运行配置。未调用真实 Tavily、Crawl4AI、RAGFlow 或生成模型，未做 PostgreSQL 迁移、Windows 实机验收、部署或重新打包。后续应将上述情形固化为回归用例，另按[真实资料计划](evaluation.md)验证服务与回答质量。

## 第一阶段重构验收（2026-12-14）

用户确认启动[第一阶段](architecture-upgrade-proposal.md#五实施顺序与交付标准)后，在隔离副本重构，再同步本机工作区。以上“架构升级前核对”的现象、源码行号和 250 / 33 项结果属于改动前。以下记录为北京时间 2026-12-14 的新结果。环境为 macOS 26.5.1 arm64、Python 3.12.14、Node.js 24.19.0、Chromium 156。

### 自动化测试与构建

| 执行方式 | 结果与范围 |
| --- | --- |
| `PYTHONPATH=backend .venv/bin/python -B -m pytest -p no:cacheprovider -q backend/tests --tb=short` | 主工作区 315 项通过。默认临时 SQLite，未连接本机业务库。 |
| 下方 PostgreSQL 命令 | 主工作区 34 项通过。30 项与常规套件重叠，另 4 项为并发专项，不累加为独立用例总数。 |
| `npm --prefix frontend test` | 主工作区 37 项通过，包含引用状态、错误事件与旧响应兼容。 |
| `npm --prefix frontend run build` | 同版源码在临时副本完成 Vue 类型检查及 Vite 生产构建，未替换主目录构建产物。 |

专项使用本地 Docker 已缓存的 `postgres:16-alpine`，实测 PostgreSQL 16.15。显式启用的[隔离夹具](../backend/tests/isolated_postgres.py)创建临时容器、随机本机端口及独立数据库，使用内存数据目录，退出后已核对容器移除。默认套件不启动 Docker。

```bash
ZHIYU_TEST_POSTGRES=1 PYTHONPATH=backend .venv/bin/python -B -m pytest -p no:cacheprovider -q \
  backend/tests/test_space_binding.py backend/tests/test_candidate_assessment.py \
  backend/tests/test_evidence_versions.py backend/tests/test_phase_one_flow.py \
  backend/tests/postgres_races.py
```

### 五项回归及流程检查

| 检查 | 结果 |
| --- | --- |
| [配置和首次绑定](../backend/tests/test_space_binding.py) | 反复读取配置不新增或更新绑定。取消、诊断失败均不写入。两个不同目标并发只接受一个。首次 PG 实测发现按受影响行数判断会误报冲突，改用 `RETURNING namespace` 后验证通过。旧绑定不虚构验证时间。 |
| [候选核验](../backend/tests/test_candidate_assessment.py) | 无关资料只修改类型仍被拒绝。提交前重新核验，阻止旧的错误合格标记。待核验 PDF 可人工提交，解析后只用有效片段重新判断，时间窗口沿用原任务。 |
| [版本和历史引用](../backend/tests/test_evidence_versions.py) | 删除即撤销，重入生成不同版本，旧回答保留原摘录。无版本或摘录不完整标记待核实。版本引用的候选和原件不会被过期清理。生成中版本变化时不发布生成内容。 |
| [回答状态](../backend/tests/test_answers.py) | 检索无命中与有证据但不足分开。部分回答只展示实际引用，编号保持原值。未知编号、缺证据、服务故障各有对应处理。未验证模型结论的事实正确性。 |
| [知识库列表](../backend/tests/test_document_list_queries.py) | 固化升级前 1 行 3 次、20 行 41 次 SELECT 的回归上限。第一阶段未做分页或性能优化，第二阶段目标仍为 20 行不超过 5 次。 |

[完整业务流程](../backend/tests/test_phase_one_flow.py)用 FastAPI TestClient、正式服务分支和真实适配器，模拟网页读取及外部 HTTP 响应，阻断外部网络。显式绑定后得到两份合成候选，勾选前上传数为零，单选后仅上传一份。解析可用后核对 SSE 回答、摘录和引用，删除后空库拒答，同一候选重新入库后原引用仍失效，新回答引用新版本。任务由测试调用 `run_job`，未以此替代外部服务和常驻 worker 的真实业务验收。

补充复现了两处问题。删除完成而旧任务尚未结束时，原流程会接受重入。现按版本锁定任务目标并等待旧任务结束，重放旧删除不会触碰新版本。另一个问题是相同正文改选另一来源后仍显示旧网址。现按新候选建立版本并更新题名和网址，复用相同内容的远端对象。[PostgreSQL 并发检查](../backend/tests/postgres_races.py)覆盖同一候选、同内容不同候选的并发提交，均只生成一个版本和一次上传。另用数据库锁等待确认撤回先提交时阻止回答，回答先提交时随后撤回使历史引用失效。

### 升级、恢复和运行环境

- [SQLite 迁移测试](../backend/tests/test_version_migration.py)覆盖旧库备份、基线回填、重复执行、归属或哈希错配回滚及修正后重试。另在隔离 PostgreSQL 16.15 上用一次性脚本并发初始化空库，在合成旧库移除新增表和字段后执行升级。未删除的正式文档按旧 ID 回填，包含 ready、review、uncertain。已删除、旧演示和 Dify 记录未回填。重复迁移保持一致，故意制造哈希错配后回滚，修正后恢复。未在生产 PostgreSQL 上操作。
- 本机切换前无进行中或排队任务，正式库无文档。使用 SQLite 备份接口复制数据库，另存原件、改动前的源码及变更清单，位置为本机忽略目录 `data/backups/phase1-20261214-104233/`。从备份恢复到临时目录，执行两次 `init_db()`。暂停原 worker 后同步源码，开发 API 自动重载，重启单个新版 worker。实际库迁移基线为 `20261214_document_versions`。
- 恢复副本及实际库都通过 `integrity_check` 和 `foreign_key_check`。按旧字段逐行核对 8 张业务表，共 12 个任务、4 份候选、4 份文档、6 个会话、20 条消息、2 个空间、3 个主题和 3 条文档主题关系。排除动态心跳表。2 份原件的 SHA-256 与备份相同。正式空间没有旧文档，正式版本回填路径由合成数据覆盖。
- 通过 8000 直连和 5173 前端代理检查健康、配置及空文档列表，均成功，当前有一个活跃 worker。设置显示 `unconfigured`，仍缺 Tavily 1 项、RAGFlow 3 项、生成模型 3 项。两个命令行工具均在缺 RAGFlow 配置时以退出码 1 给出提示，未执行远端请求或实际绑定。

### 浏览器与未验事项

隔离界面用合成接口响应在 1320 × 980、390 × 844 各检查 9 个状态，无横向溢出或页面运行错误。留存[桌面引用列表](screenshots/phase1-citation-states-desktop.png)、[失效摘录](screenshots/phase1-preview-withdrawn-mobile.png)、[回答状态](screenshots/phase1-answer-states-mobile.png)、[待绑定](screenshots/phase1-settings-unbound-mobile.png)和[绑定命令](screenshots/phase1-settings-commands-desktop.png)。这组截图用于说明显示效果。其后另补 SSE 故障消息处理，以前端测试覆盖。

同步后在本机 5173 的实际设置页用上述两种尺寸仅发 GET 请求，核对三项服务待配置、抓取依赖已检测、两条绑定命令、刷新后 7 个缺项和在线心跳，未见页面错误或横向溢出。未输入真实密钥、发起真实采集、上传、问答或删除。下一步按[接入说明](../README.md#首次绑定空间)绑定测试空间，用一份公开资料复验全流程，并执行[真实资料评测](evaluation.md)。尚未重制 Windows 包、实机验收、推送远端或部署。

## 第二阶段重构验收（2026-12-14）

北京时间 2026-12-14，macOS arm64、Python 3.12.14、Node.js 24.19.0、Chromium 156。对应[第二阶段目标](architecture-upgrade-proposal.md#五实施顺序与交付标准)及[现行任务和接口说明](architecture.md#任务与请求恢复)。先在隔离副本开发并验收，再同步本机工作区。测试数据、浏览器验收和本机已有数据分别核对。

### 回归与构建

| 命令或环境 | 结果 |
| --- | --- |
| `PYTHONPATH=backend .venv/bin/python -B -m pytest -p no:cacheprovider -q backend/tests --tb=short` | 主工作区 389 项通过，使用临时 SQLite |
| 下方 PostgreSQL 专项 | 主工作区 89 项通过，其中 85 项为同一用例在另一种数据库上复验，另有 4 项并发专项 |
| `npm --prefix frontend test` | 主工作区 53 项通过，包括跨页复核、断网重连、问答恢复、中文输入法与回车提交 |
| `PYTHONPATH=backend .venv/bin/python -B -m app.generate_catalog_types --check` | 分页响应与前端类型一致 |
| `npm --prefix frontend run build` | 同版临时副本类型检查及生产构建通过，浏览器使用这份构建产物。未替换主工作区 dist |

```bash
ZHIYU_TEST_POSTGRES=1 PYTHONPATH=backend .venv/bin/python -B -m pytest -p no:cacheprovider -q \
  backend/tests/test_space_binding.py backend/tests/test_candidate_assessment.py \
  backend/tests/test_evidence_versions.py backend/tests/test_phase_one_flow.py \
  backend/tests/postgres_races.py backend/tests/test_document_list_queries.py \
  backend/tests/test_catalog.py backend/tests/test_job_steps.py backend/tests/test_operations.py --tb=short
```

使用缓存镜像运行隔离 PostgreSQL 16.15。专项结束后已核对临时容器移除。两类数据库都使用合成业务数据和模拟外部响应。

### 列表查询与页面

[计数回归](../backend/tests/test_document_list_queries.py)使用 SQLAlchemy 事件统计每个请求执行的 SELECT。主目录另用 pytest 的 JUnit 属性复核实际次数。[目录契约](../backend/tests/test_catalog.py)覆盖关键词、状态、任务、跨空间、游标、增删及兼容响应。

| 场景 | 实测 |
| --- | --- |
| 100 个任务、1,000 份合成候选和 1,000 份文档 | 资料库首屏 20 行，1 次目录 HTTP 请求、2 次 SELECT。文档分页 3 次 SELECT。两份目录分别遍历 1,000 行，无重复或遗漏 |
| 1 行及 20 行文档 | 原接口从 3 / 41 次降到 2 / 2 次。新版分页接口均为 3 次，含筛选统计与批量主题，达到每页不超过 5 次的目标 |
| 页面空闲 | 隔离浏览器打开资料库，首屏只访问配置、活跃任务和 1 次目录。随后 18.2 秒仅访问 1 次配置，未重复拉取目录或逐条查任务详情 |

查询次数不代表生产延迟或吞吐能力。本次没有测生产网络或多实例负载。

另用一次性 Playwright 脚本访问本地临时 FastAPI、构建后的前端和独立 SQLite。注入测试配置，准备 100 个任务、1,000 份候选和 200 份文档。1320 × 980 及 390 × 844 均验证标题点击后才取正文、翻页、跨页勾选、清单移除、搜索回到第一页，以及知识库前后翻页。手机端拦截首次入库响应，在服务端已返回 202 后让浏览器收到网络错误。两次 POST 复用一个请求号，数据库仅有一个导入任务和一个操作记录。处理任务后观察到按该 ID 轮询。页面无运行错误或整页横向溢出。

界面留存[桌面资料库](screenshots/phase2-materials-1320.png)、[手机资料库](screenshots/phase2-materials-390.png)、[跨页清单](screenshots/phase2-selection-390.png)和[知识库文件表](screenshots/phase2-documents-1320.png)。这些截图为合成数据，截图环境未启常驻 worker，任务由测试脚本驱动。常驻 worker 验收另列。

### 断线与任务恢复

- [请求记录测试](../backend/tests/test_operations.py)覆盖相同请求并发、主动再次提交、不同输入冲突、跨空间隔离、失败事务回滚、重复删除保护、问答回放、断开生成和启动恢复。重放历史回答时按当前版本重查引用。[浏览器请求测试](../frontend/tests/operations.test.mjs)验证仅存请求号、动作与摘要，断流查询原结果，不自动重复生成。
- [分步任务测试](../backend/tests/test_job_steps.py)覆盖同名 worker 过期代次、失败项独立重试、解析等待让出执行权、删除优先、上传和解析发出后中断、删除前后竞态。修正了删除已开始却写入新上传意图的问题。另复现读取已完成的解析片段失败后再次提交解析，改为区分同版本已完成的解析和需要重建的版本。
- [远端响应测试](../backend/tests/test_ragflow.py)覆盖 HTTP 成功但业务码为超时、服务错误或未知值。写入结果不明时保留已提交意图，只读请求保持原错误处理。
- 常驻进程演练使用一次性脚本、全新 SQLite 及原件目录，阻断外部网络并模拟搜索和抓取。第一个 `worker.main` 完成 3 次搜索和网址 A，网址 B 阻塞时只强制停止这个临时子进程。第 4 代租约到期后新进程领取第 5 代，仅重新读取 B，最终 2/2 份合格、5/5 步骤完成。已经持久化的查询和 A 没有再执行。

### 升级与本机切换

1. [升级测试](../backend/tests/test_version_migration.py)覆盖仅添加表和索引的 SQLite 升级、自动备份与重复执行。隔离 PG 演练从模拟第一阶段库开始，包含 4 个任务、3 份资料、3 份文档及版本、1 个会话和 3 条旧答。API 和 worker 初始化进程竞争迁移锁，均成功。核对新表和 4 个索引，重复两次后旧数据、引用状态及迁移时间未变化。注入未知版本后迁移拒绝并回滚，移除模拟未知版本后可重新执行。
2. 本机切换前没有待处理任务，正式库为空。数据库、2 份原件、原有变更文件和清单备份在本机忽略目录 `data/backups/phase2-20261214-110926/`。先用副本恢复并重复升级，再暂停旧 worker、同步源码，开发 API 自动重载并启动单个新版 worker。实际库已登记两条迁移，新增 `job_steps`、`operations` 和 4 个索引。对比原有 9 张业务表所有字段、原迁移记录及原件哈希均一致，排除动态心跳。完整性与外键检查通过。
3. 主目录 8000 与 5173 代理的健康、配置、活跃任务、旧文档和分页接口均正常。检测到一个活跃 worker。两种浏览器尺寸在实际 5173 仅发 GET，检查资料库、知识库、设置和对话，未见报错或整页横向溢出。当前仍缺 7 项服务配置，正式库无文档，未使用本机业务库提交测试资料。

未连接真实 Tavily、Crawl4AI、RAGFlow 或生成模型，未改真实密钥，未推送远端、重新制作 Windows 包或进行目标机验收。下一步按[接入指南](../README.md#首次绑定空间)验证真实资料与上传对账，再按[真实评测计划](evaluation.md)完成效果实验。
