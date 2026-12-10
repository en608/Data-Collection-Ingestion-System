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
