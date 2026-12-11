# 验证记录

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
