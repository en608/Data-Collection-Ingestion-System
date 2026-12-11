import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import {
  ArrowDown, ArrowRight, ArrowUp, BookOpen, Check, CheckCheck, CheckCircle2, ChevronDown,
  ChevronRight, CircleAlert, Clock3, Database, ExternalLink, FileText, FolderOpen,
  Layers3, Library, LoaderCircle, Menu, MessageSquare, Plus, RefreshCw, Search,
  Settings2, ShieldCheck, SlidersHorizontal, Sparkles, Square, Trash2, X, FolderTree, Pencil, Download,
} from '@lucide/vue'
import { parseCollectionIntent } from './collectionIntent'
import { errorMessage, request, requestFile, streamChat } from './api'
import type { ChatScope, CollectionInput, Config, Conversation, Document, Job, Material, Message, Source, Topic } from './types'


export function useWorkspace() {
type Page = 'chat' | 'materials' | 'library' | 'topics' | 'settings'
const navigation = [
  { id: 'chat' as Page, title: '对话', icon: MessageSquare },
  { id: 'materials' as Page, title: '资料库', icon: FolderOpen },
  { id: 'library' as Page, title: '知识库', icon: Layers3 },
]
const pageFromHash = (): Page => {
  const hash = location.hash.slice(1)
  return ['materials', 'library', 'topics', 'chat', 'settings'].includes(hash) ? hash as Page : 'chat'
}
const page = ref<Page>(pageFromHash())
const mobileMenu = ref(false)
const config = ref<Config | null>(null)
const connected = ref(false)
const initialLoading = ref(true)
const error = ref('')
const notice = ref('')
const submitting = ref(false)
const importing = ref(false)
const form = reactive<CollectionInput>({ topic: '', count: 10, language: 'zh', purpose: '工程实践', time_range: 'all', material_type: 'all', topic_ids: [] })
const jobs = ref<Job[]>([])
const activeJob = ref<Job | null>(null)
const materials = ref<Material[]>([])
const selected = ref<Set<string>>(new Set())
const loadingCollection = ref(false)
const collectionTab = ref<'all' | 'qualified' | 'selected'>('all')
const pendingJobs = ref<Job[]>([])
const documents = ref<Document[]>([])
const libraryQuery = ref('')
const libraryStatus = ref('all')
const libraryTopic = ref('all')
const topics = ref<Topic[]>([])
const topicCreateOpen = ref(false)
const creatingTopic = ref(false)
const newTopicDraft = reactive({ name: '', parent_id: '', aliases: '' })
const editorTarget = ref<{ kind: 'material'; item: Material } | { kind: 'document'; item: Document } | null>(null)
const editorDraft = reactive({ content_type: 'article', parser_id: 'general', topic_ids: [] as string[], qa_confirmed: false })
const savingMetadata = ref(false)
const parserOptions = [
  { value: 'general', label: '通用文档' }, { value: 'paper', label: '论文' },
  { value: 'manual', label: '手册' }, { value: 'qa', label: '问答对' },
]
const materialTypes = ['article', 'technical', 'paper', 'faq', 'table', 'unknown']
const availableParsers = computed(() => {
  const item = editorTarget.value?.item
  if (!item) return parserOptions.filter(parser => parser.value === 'general')
  const mime = item.file_mime || ''
  const isPdf = mime === 'application/pdf'
  const isOffice = mime === 'application/msword' || mime.startsWith('application/vnd.openxmlformats-officedocument') || mime.startsWith('application/vnd.ms-')
  const isMarkdown = !item.has_file || ['text/markdown', 'text/x-markdown'].includes(mime) || /\.md$/i.test(item.file_name || '')
  const allowed = isPdf ? ['general', 'paper', 'manual'] : isOffice ? ['general', 'manual'] : isMarkdown ? ['general', 'qa'] : ['general']
  return parserOptions.filter(parser => allowed.includes(parser.value))
})
const chatScope = ref<ChatScope>('all')
const chatTopicIds = ref<string[]>([])
const chatDocumentIds = ref<string[]>([])
const conversations = ref<Conversation[]>([])
const conversationId = ref<string | null>(null)
const messages = ref<Message[]>([])
const loadingConversation = ref(false)
const question = ref('')
const sending = ref(false)
const answerStatus = ref('')
const messagesEl = ref<HTMLElement | null>(null)
const composerEl = ref<HTMLTextAreaElement | null>(null)
interface Drawer {
  title: string; url: string; content: string; kind: string; loading: boolean
  documentId?: string; materialId?: string; canShowChunks?: boolean
  view?: 'content' | 'chunks' | 'file'; chunkEngine?: 'demo' | 'ragflow'; chunkTotal?: number
  chunks?: { position: number; content: string; enabled: boolean }[]; chunkError?: string
  hasFile?: boolean; fileName?: string; fileMime?: string; fileUrl?: string; fileError?: string
}
const drawer = ref<Drawer | null>(null)
const deleteTarget = ref<Document | null>(null)
const deleting = ref(false)
const reviewTarget = ref<Document | null>(null)
const reviewDraft = reactive({ content_type: '', published_at: '' })
const reviewing = ref(false)
const documentBusy = ref<Set<string>>(new Set())
const lifeController = new AbortController()
let collectionController: AbortController | null = null
let previewController: AbortController | null = null
let chatController: AbortController | null = null
let conversationController: AbortController | null = null
let pollTimer: ReturnType<typeof setTimeout> | undefined
let alive = true
let lastConfigRefresh = 0
let lastDocumentsRefresh = 0

const maxResults = computed(() => Math.max(1,Math.min(20,config.value?.limits.max_results || 20)))
const currentTitle = computed(() => page.value === 'settings' ? '服务与设置' : navigation.find(item => item.id === page.value)?.title || '')
const eligible = (item: Material) => ['eligible', 'pending'].includes(item.quality_status) && (!item.document_id || item.can_reselect === true)
const qualifying = computed(() => materials.value.filter(eligible))
const allSelected = computed(() => qualifying.value.length > 0 && qualifying.value.every(item => selected.value.has(item.id)))
const visibleMaterials = computed(() => materials.value.filter(item => collectionTab.value === 'qualified' ? eligible(item) : collectionTab.value === 'selected' ? selected.value.has(item.id) : true))
const liveDocuments = computed(() => documents.value.filter(item => item.status !== 'deleted'))
const readyCount = computed(() => liveDocuments.value.filter(item => item.status === 'ready').length)
const processingCount = computed(() => liveDocuments.value.filter(item => ['queued', 'importing', 'indexing', 'deleting'].includes(item.status)).length)
const filteredDocuments = computed(() => liveDocuments.value.filter(item =>
  (libraryTopic.value === 'all' || matchesTopic(item.topic_ids, libraryTopic.value)) &&
  (!libraryQuery.value || `${item.title} ${item.url}`.toLowerCase().includes(libraryQuery.value.toLowerCase())) &&
  (libraryStatus.value === 'all' || (libraryStatus.value === 'processing' ? ['queued', 'importing', 'indexing', 'deleting'].includes(item.status) : libraryStatus.value === 'failed' ? ['failed', 'uncertain', 'delete_failed'].includes(item.status) : item.status === libraryStatus.value)),
))
const terminal = (job: Job | null) => !job || ['completed', 'succeeded', 'success', 'failed', 'uncertain', 'cancelled', 'canceled', 'partial'].includes(job.status)
const activeProgress = computed(() => Math.max(0, Math.min(100, activeJob.value?.progress || 0)))
const busyJobs = computed(() => pendingJobs.value.filter(job => !terminal(job)))
const hasPendingDocuments = () => liveDocuments.value.some(item => ['queued', 'importing', 'indexing', 'deleting'].includes(item.status))
const selectedPendingCount = computed(() => materialCatalog.value.filter(item => selected.value.has(item.id) && item.quality_status === 'pending').length)
const canAsk = computed(() => connected.value && !sending.value && !loadingConversation.value)
const scopeSummary = computed(() => chatScope.value === 'all' ? '全部可用资料' : chatScope.value === 'topics' ? `${chatTopicIds.value.length} 个主题` : `${chatDocumentIds.value.length} 份指定文档`)
const collectionSetupMessage = computed(() => {
  if (!connected.value) return '尚未连接服务，请检查服务状态。'
  const missing = [!config.value?.capabilities.search && '搜索服务', !config.value?.capabilities.knowledge && 'RAGFlow 知识库', !config.value?.capabilities.crawl && '网页解析依赖'].filter(Boolean)
  return missing.length ? `请先在设置中完成${missing.join('、')}的接入。` : ''
})
const canCollect = computed(() => !collectionSetupMessage.value && !submitting.value)
const configRows = computed(() => [
  { name: '搜索服务', key: 'TAVILY_API_KEY', active: config.value?.capabilities.search, detail: '发现相关网页与文档' },
  { name: '网页解析', key: 'Crawl4AI', active: config.value?.capabilities.crawl, detail: '提取页面正文和结构' },
  { name: 'RAGFlow 知识库', key: 'RAGFLOW_API_BASE / RAGFLOW_API_KEY / RAGFLOW_DATASET_ID', active: config.value?.capabilities.knowledge, detail: '导入资料、建立索引与检索' },
  { name: '语言模型', key: 'LLM_API_KEY / LLM_MODEL', active: config.value?.capabilities.llm, detail: '基于检索到的证据组织回答' },
])

async function resetPageScroll(next: Page) {
  await nextTick()
  if (!alive || page.value !== next) return
  if (next === 'chat') await scrollChat()
  else {
    const body = document.querySelector<HTMLElement>('.workspace-body')
    if (body) body.scrollTop = 0
  }
}
function enterPage(next: Page, changed: boolean) {
  if (next === 'materials') void refreshCatalog().catch(showError)
  if (next === 'library') void refreshDocuments().catch(showError)
  if (next === 'chat' && conversationId.value && !sending.value) {
    void refreshCurrentMessages().catch(showError).then(() => { if (changed) return resetPageScroll(next) })
  } else if (changed) void resetPageScroll(next)
}
function go(next: Page) { const changed = page.value !== next; closeDrawer(); page.value = next; location.hash = next; mobileMenu.value = false; error.value = ''; notice.value = ''; enterPage(next, changed) }
function hashChanged() { const next = pageFromHash(); if (page.value === next) return; page.value = next; mobileMenu.value = false; enterPage(next, true) }
function showError(reason: unknown) { if (!alive || (reason instanceof DOMException && reason.name === 'AbortError')) return; error.value = errorMessage(reason) }
function announce(text: string) { notice.value = text }
function shortDate(value: string | null) {
  if (!value) return '日期未知'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(date)
}
function domain(url: string) { try { const hostname = new URL(url).hostname; return hostname.endsWith('.invalid') ? '测试资料来源' : hostname.replace(/^www\./, '') } catch { return '来源资料' } }
function safeUrl(url: string) { try { const parsed = new URL(url); return ['https:', 'http:'].includes(parsed.protocol) && !parsed.hostname.endsWith('.invalid') ? parsed.href : undefined } catch { return undefined } }
function typeName(type: string) { return ({ faq: '问答资料', article: '文章', webpage: '网页', web: '网页', pdf: 'PDF 文档', paper: '论文', report: '研究报告', tutorial: '技术教程', technical: '技术文档', table: '表格', book: '书籍', presentation: '演示文稿', laws: '法规', unknown: '待确认类型' } as Record<string, string>)[type] || type || '文档' }
function statusLabel(status: string) { return ({ queued: '等待处理', pending: '等待处理', running: '正在处理', importing: '正在导入', indexing: '建立索引中', ready: '可用于问答', review: '需检查', completed: '已完成', succeeded: '已完成', success: '已完成', failed: '处理失败', uncertain: '结果待核对', deleting: '删除同步中', delete_failed: '删除失败', deleted: '已删除', cancelled: '已取消', partial: '部分完成' } as Record<string, string>)[status] || status }
function statusClass(status: string) { return ['ready', 'completed', 'succeeded', 'success'].includes(status) ? 'success' : ['failed', 'delete_failed'].includes(status) ? 'danger' : ['uncertain', 'partial', 'review'].includes(status) ? 'warning' : 'neutral' }
function policyName(policy: string) { return ({ 'general-structure-v1': '结构化段落', 'faq-pair-v1': '完整问答', general: '通用切分', paragraph: '段落切分', faq: '完整问答', paper: '章节切分', parent_child: '父子切分', hierarchical: '父子切分', article: '段落切分', custom: '结构化切分', automatic: '自动切分' } as Record<string, string>)[policy] || policy || '待分配' }
function toggleMaterial(id: string) {
  const item = materialCatalog.value.find(row => row.id === id) || materials.value.find(row => row.id === id)
  if (!item || !eligible(item)) return
  const copy = new Set(selected.value)
  if (copy.has(id)) copy.delete(id)
  else if (copy.size >= 20) { announce('一次最多选择 20 份资料入库，请分批提交。'); return }
  else copy.add(id)
  selected.value = copy
}
function toggleAll() { selected.value = allSelected.value ? new Set() : new Set(qualifying.value.slice(0, 20).map(item => item.id)) }
function sampleTopic(topic: string) { form.topic = topic; document.getElementById('topic')?.focus() }

function topicName(id: string) { return topics.value.find(item => item.id === id)?.name || '未命名主题' }
function topicPath(topic: Topic) {
  const path = [topic.name], seen = new Set([topic.id])
  let parentId = topic.parent_id
  while (parentId && !seen.has(parentId)) {
    const parent = topics.value.find(item => item.id === parentId)
    if (!parent) break
    seen.add(parentId); path.unshift(parent.name); parentId = parent.parent_id
  }
  return path.join(' / ')
}
function parserName(id: string) { return parserOptions.find(item => item.value === id)?.label || id || '待选择' }
function languageName(value: string) { return ({ zh: '中文', en: '英文', mixed: '中英混合', unknown: '语言待核验' } as Record<string, string>)[value] || value || '语言待核验' }
function fileSize(value: number | null | undefined) { if (!value) return ''; return value < 1024 * 1024 ? `${Math.ceil(value / 1024)} KB` : `${(value / 1024 / 1024).toFixed(1)} MB` }
function openTopicCreate() { error.value = ''; newTopicDraft.name = ''; newTopicDraft.parent_id = ''; newTopicDraft.aliases = ''; topicCreateOpen.value = true }
async function refreshTopics() { const result = await request<Topic[]>('/topics', { signal: lifeController.signal }); if (alive) topics.value = result }
async function createTopic() {
  if (!newTopicDraft.name.trim() || creatingTopic.value) return
  creatingTopic.value = true; error.value = ''
  try {
    const result = await request<Topic>('/topics', { method: 'POST', body: JSON.stringify({ name: newTopicDraft.name.trim(), parent_id: newTopicDraft.parent_id || null, aliases: newTopicDraft.aliases.split(/[,，、\n]/).map(item => item.trim()).filter(Boolean) }), signal: lifeController.signal })
    topics.value = [...topics.value.filter(item => item.id !== result.id), result]
    if (page.value === 'chat' && !form.topic_ids.includes(result.id)) form.topic_ids = [...form.topic_ids, result.id]
    topicCreateOpen.value = false; announce(`已创建主题“${result.name}”。`)
  } catch (reason) { showError(reason) } finally { creatingTopic.value = false }
}
function openEditor(kind: 'material' | 'document', item: Material | Document) {
  error.value = ''
  editorTarget.value = kind === 'material' ? { kind, item: item as Material } : { kind, item: item as Document }
  editorDraft.content_type = item.content_type; editorDraft.parser_id = item.parser_id || 'general'; editorDraft.topic_ids = [...(item.topic_ids || [])]; editorDraft.qa_confirmed = false
  if (!availableParsers.value.some(parser => parser.value === editorDraft.parser_id)) editorDraft.parser_id = 'general'
}
async function saveMetadata() {
  if (!editorTarget.value || savingMetadata.value) return
  if (editorTarget.value.kind === 'material' && editorDraft.parser_id === 'qa' && !editorDraft.qa_confirmed) { error.value = '请先核对 Markdown 问答格式并勾选确认。'; return }
  savingMetadata.value = true; error.value = ''
  const target = editorTarget.value
  try {
    if (target.kind === 'material') {
      const result = await request<Material>(`/materials/${encodeURIComponent(target.item.id)}`, { method: 'PATCH', body: JSON.stringify({ content_type: editorDraft.content_type, parser_id: editorDraft.parser_id, topic_ids: editorDraft.topic_ids, ...(editorDraft.parser_id === 'qa' ? { qa_confirmed: editorDraft.qa_confirmed } : {}) }), signal: lifeController.signal })
      const index = materials.value.findIndex(item => item.id === result.id); if (index >= 0) materials.value[index] = result
      const catalogIndex = materialCatalog.value.findIndex(item => item.id === result.id); if (catalogIndex >= 0) materialCatalog.value[catalogIndex] = result
      if (!eligible(result)) selected.value = new Set([...selected.value].filter(id => id !== result.id))
      announce('已更新资料类型、解析方式和主题。入库前请核对正文或原文件。')
    } else {
      const result = await request<Document>(`/documents/${encodeURIComponent(target.item.id)}/topics`, { method: 'PATCH', body: JSON.stringify({ topic_ids: editorDraft.topic_ids }), signal: lifeController.signal })
      const index = documents.value.findIndex(item => item.id === result.id); if (index >= 0) documents.value[index] = result
      announce('文档的主题关系已更新。')
    }
    editorTarget.value = null
  } catch (reason) { showError(reason) } finally { savingMetadata.value = false }
}
function clearFilePreview() { if (drawer.value?.fileUrl) URL.revokeObjectURL(drawer.value.fileUrl) }
async function showOriginalFile() {
  if (!drawer.value?.materialId || !drawer.value.hasFile) return
  drawer.value.view = 'file'
  if (drawer.value.fileUrl || drawer.value.loading) return
  previewController?.abort(); previewController = new AbortController()
  const thisController = previewController
  drawer.value.loading = true; drawer.value.fileError = ''
  try {
    const blob = await requestFile(`/materials/${encodeURIComponent(drawer.value.materialId)}/file`, thisController.signal)
    const pdf = (await blob.slice(0, 5).text()) === '%PDF-'
    if (!thisController.signal.aborted && drawer.value) {
      drawer.value.fileMime = pdf ? 'application/pdf' : 'application/octet-stream'
      drawer.value.fileUrl = URL.createObjectURL(new Blob([blob], { type: drawer.value.fileMime }))
    }
  } catch (reason) { if (!thisController.signal.aborted && drawer.value) drawer.value.fileError = errorMessage(reason) }
  finally { if (!thisController.signal.aborted && drawer.value) drawer.value.loading = false }
}

async function refreshConfig() {
  const result = await request<Config>('/config', { signal: lifeController.signal })
  if (!alive) return
  config.value = result; connected.value = true; lastConfigRefresh = Date.now()
}
async function refreshDocuments() {
  const result = await request<Document[]>('/documents', { signal: lifeController.signal })
  if (alive) { documents.value = result; lastDocumentsRefresh = Date.now(); chatDocumentIds.value = chatDocumentIds.value.filter(id => result.some(item => item.id === id && item.status === 'ready')) }
}
async function refreshConversations() {
  const result = await request<Conversation[]>('/conversations', { signal: lifeController.signal })
  if (alive) conversations.value = result
}
async function refreshJobs() {
  const result = await request<Job[]>('/collections', { signal: lifeController.signal })
  if (alive) jobs.value = result
}
async function loadCollection(id: string, quiet = false) {
  collectionController?.abort()
  collectionController = new AbortController()
  const thisController = collectionController
  if (!quiet) { loadingCollection.value = true; selected.value = new Set(); collectionTab.value = 'all' }
  try {
    const result = await request<{ job: Job; materials: Material[] }>(`/collections/${encodeURIComponent(id)}`, { signal: thisController.signal })
    if (thisController.signal.aborted || !alive) return
    activeJob.value = result.job; materials.value = result.materials
    mergeCatalog(id, result.materials)
    selected.value = new Set([...selected.value].filter(selectedId => materialCatalog.value.some(item => item.id === selectedId && eligible(item))))
    const existing = jobs.value.findIndex(job => job.id === id)
    if (existing >= 0) jobs.value[existing] = result.job
  } catch (reason) { if (!thisController.signal.aborted) showError(reason) }
  finally { if (thisController === collectionController) loadingCollection.value = false }
}
async function startCollection() {
  if (!validCollection.value || !canCollect.value) return
  error.value = ''; notice.value = ''; submitting.value = true
  try {
    const job = await request<Job>('/collections', { method: 'POST', body: JSON.stringify({ ...form, topic: form.topic.trim(), count: Number(form.count) }), signal: lifeController.signal })
    activeJob.value = job; materials.value = []; selected.value = new Set(); collectionTab.value = 'all'
    jobs.value = [job, ...jobs.value.filter(item => item.id !== job.id)]
    if (draftTurn.value) { draftTurn.value.params = { ...form, topic_ids: [...form.topic_ids] }; draftTurn.value.jobId = job.id; persistFlows() }
    await loadCollection(job.id)
  } catch (reason) { showError(reason) }
  finally { submitting.value = false }
}
async function importSelected(onlyJob?: unknown) {
  const jobId = typeof onlyJob === 'string' ? onlyJob : null
  const ids = [...selected.value].filter(id => materialCatalog.value.some(item => item.id === id && eligible(item) && (!jobId || item.job_id === jobId)))
  if (!ids.length || importing.value) return
  if (ids.length > 20) { announce('一次最多选择 20 份，请分批入库。'); return }
  error.value = ''; importing.value = true
  try {
    const result = await request<{ job: Job; document_ids: string[]; skipped: number }>('/imports', { method: 'POST', body: JSON.stringify({ material_ids: ids }), signal: lifeController.signal })
    pendingJobs.value = [result.job, ...pendingJobs.value.filter(item => item.id !== result.job.id)]
    selected.value = new Set([...selected.value].filter(id => !ids.includes(id)))
    if (catalogPromise) await catalogPromise
    announce(`已提交 ${Math.max(0, result.document_ids.length - result.skipped)} 份资料，正在后台处理${result.skipped ? `；${result.skipped} 份已存在，已跳过` : ''}。通过核验并完成索引后可用于问答。`)
    await Promise.all([refreshDocuments(), refreshCatalog()])
    if (activeJob.value) await loadCollection(activeJob.value.id, true)
  } catch (reason) { showError(reason) }
  finally { importing.value = false }
}
async function preview(kind: 'material' | 'document', item: Material | Document) {
  clearFilePreview(); previewController?.abort(); previewController = new AbortController()
  const thisController = previewController
  drawer.value = { title: item.title, url: item.url, content: '', kind: kind === 'material' ? '资料预览' : '知识库文档', loading: true, documentId: kind === 'document' ? item.id : undefined, canShowChunks: kind === 'document' && ['ready', 'review'].includes((item as Document).status), materialId: kind === 'material' ? item.id : (item as Document).material_id, hasFile: item.has_file, fileName: item.file_name || undefined, fileMime: item.file_mime || undefined, view: 'content' }
  try {
    const result = await request<{ content: string; has_file?: boolean; file_name?: string; file_mime?: string }>(`/${kind === 'material' ? 'materials' : 'documents'}/${encodeURIComponent(item.id)}`, { signal: thisController.signal })
    if (!thisController.signal.aborted && drawer.value) { drawer.value.content = result.content; drawer.value.hasFile = result.has_file ?? drawer.value.hasFile; drawer.value.fileName = result.file_name || drawer.value.fileName; drawer.value.fileMime = result.file_mime || drawer.value.fileMime; drawer.value.loading = false }
  } catch (reason) {
    if (!thisController.signal.aborted && drawer.value) { drawer.value.content = errorMessage(reason); drawer.value.loading = false }
  }
}
function previewSource(source: Source) { clearFilePreview(); previewController?.abort(); drawer.value = { title: source.title, url: source.url, content: source.available === false ? `此片段是历史回答时的证据快照。原资料已移出当前知识库，不再参与新的检索。\n\n${source.excerpt}` : source.excerpt, kind: source.available === false ? '历史引用 · 资料已移出知识库' : '回答引用 · 证据片段', loading: false } }
async function showChunks() {
  if (!drawer.value?.documentId || !drawer.value.canShowChunks) return
  drawer.value.view = 'chunks'
  if (drawer.value.chunks || drawer.value.loading) return
  previewController?.abort(); previewController = new AbortController()
  const thisController = previewController
  drawer.value.loading = true; drawer.value.chunkError = ''
  try {
    const result = await request<{ engine: 'demo' | 'ragflow'; total: number; items: { position: number; content: string; enabled: boolean }[] }>(`/documents/${encodeURIComponent(drawer.value.documentId)}/chunks`, { signal: thisController.signal })
    if (!thisController.signal.aborted && drawer.value) {
      drawer.value.chunks = result.items; drawer.value.chunkEngine = result.engine; drawer.value.chunkTotal = result.total
    }
  } catch (reason) { if (!thisController.signal.aborted && drawer.value) drawer.value.chunkError = errorMessage(reason) }
  finally { if (!thisController.signal.aborted && drawer.value) drawer.value.loading = false }
}
function closeDrawer() { previewController?.abort(); clearFilePreview(); drawer.value = null }
async function retryDocument(item: Document) {
  if (documentBusy.value.has(item.id)) return
  documentBusy.value = new Set([...documentBusy.value, item.id]); error.value = ''
  try {
    const result = await request<{ job: Job }>(`/documents/${encodeURIComponent(item.id)}/retry`, { method: 'POST', signal: lifeController.signal })
    pendingJobs.value = [result.job, ...pendingJobs.value]
    announce('已提交重新处理任务。'); await refreshDocuments()
  } catch (reason) { showError(reason) }
  finally { const copy = new Set(documentBusy.value); copy.delete(item.id); documentBusy.value = copy }
}
function openReview(item: Document) { error.value = ''; reviewDraft.content_type = ''; reviewDraft.published_at = ''; reviewTarget.value = item }
async function submitReview() {
  if (!reviewTarget.value || reviewing.value) return
  reviewing.value = true; error.value = ''
  try {
    const body: Record<string, string> = {}
    if (reviewDraft.content_type) body.content_type = reviewDraft.content_type
    if (reviewDraft.published_at) body.published_at = reviewDraft.published_at
    const result = await request<{ job_id: string; document_id: string }>(`/documents/${encodeURIComponent(reviewTarget.value.id)}/review`, { method: 'POST', body: JSON.stringify(body), signal: lifeController.signal })
    const job = await request<Job>(`/jobs/${encodeURIComponent(result.job_id)}`, { signal: lifeController.signal })
    pendingJobs.value = [job, ...pendingJobs.value.filter(item => item.id !== job.id)]
    reviewTarget.value = null; announce('已提交补充信息，系统将重新核验。只有通过核验的文档才会参与问答。'); await refreshDocuments()
  } catch (reason) { showError(reason) } finally { reviewing.value = false }
}
async function confirmDelete() {
  if (!deleteTarget.value || deleting.value) return
  deleting.value = true; error.value = ''
  try {
    const result = await request<{ job: Job }>(`/documents/${encodeURIComponent(deleteTarget.value.id)}`, { method: 'DELETE', signal: lifeController.signal })
    pendingJobs.value = [result.job, ...pendingJobs.value]; deleteTarget.value = null
    announce('删除任务已提交，正在同步知识库。'); await refreshDocuments()
  } catch (reason) { showError(reason) }
  finally { deleting.value = false }
}
async function loadConversation(id: string) {
  if (sending.value) return
  collectionController?.abort(); loadingCollection.value = false
  conversationController?.abort(); conversationController = new AbortController()
  const thisController = conversationController
  loadingConversation.value = true; error.value = ''
  try {
    const result = await request<{ conversation: Conversation; messages: Message[] }>(`/conversations/${encodeURIComponent(id)}`, { signal: thisController.signal })
    if (!thisController.signal.aborted) { persistFlows(); conversationId.value = id; messages.value = result.messages; restoreFlows(id); chatTool.value = null; await scrollChat() }
  } catch (reason) { if (!thisController.signal.aborted) showError(reason) }
  finally { if (conversationController === thisController) loadingConversation.value = false }
}
function newConversation() { if (sending.value || interpreting.value || submitting.value) return; persistFlows(); collectionController?.abort(); loadingCollection.value = false; conversationController?.abort(); conversationId.value = null; flowEntries.value = []; chatTool.value = null; chatScope.value = 'all'; chatTopicIds.value = []; chatDocumentIds.value = []; messages.value = []; question.value = ''; selected.value = new Set(); activeJob.value = null; materials.value = []; page.value = 'chat'; location.hash = 'chat'; error.value = ''; loadingConversation.value = false; void nextTick(() => composerEl.value?.focus()) }
async function scrollChat() { await nextTick(); if (messagesEl.value) messagesEl.value.scrollTop = messagesEl.value.scrollHeight }
async function sendQuestion() {
  const text = question.value.trim()
  if (!text || !canAsk.value) return
  sending.value = true; error.value = ''; answerStatus.value = '正在检索知识库…'; question.value = ''
  const now = new Date().toISOString()
  messages.value.push({ id: `local-user-${Date.now()}`, role: 'user', content: text, sources: [], created_at: now })
  const localId = `local-answer-${Date.now()}`
  messages.value.push({ id: localId, role: 'assistant', content: '', sources: [], created_at: now })
  chatController = new AbortController()
  await scrollChat()
  try {
    await streamChat({ conversation_id: conversationId.value, question: text, scope: 'all', topic_ids: [], document_ids: [] }, ({ event, data }) => {
      const message = messages.value.find(item => item.id === localId)
      if (event === 'meta' && typeof data.conversation_id === 'string') conversationId.value = data.conversation_id
      if (event === 'status') answerStatus.value = String(data.message || '')
      if (event === 'delta' && message) message.content += String(data.text || '')
      if (event === 'sources' && message && Array.isArray(data.sources)) message.sources = data.sources as Source[]
      if (event === 'done' && data.message && typeof data.message === 'object') {
        const index = messages.value.findIndex(item => item.id === localId)
        if (index >= 0) messages.value[index] = data.message as unknown as Message
      }
      void scrollChat()
    }, chatController.signal)
    await refreshConversations()
  } catch (reason) {
    showError(reason)
    messages.value = messages.value.filter(item => item.id !== localId || item.content.length > 0)
  } finally { sending.value = false; answerStatus.value = ''; await scrollChat() }
}
function useQuestion(text: string) { question.value = text; void nextTick(() => composerEl.value?.focus()) }
function composerKey(event: KeyboardEvent) { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); void sendQuestion() } }
function escapeKey(event: KeyboardEvent) {
  if (event.key === 'Escape') { closeDrawer(); if (!deleting.value) deleteTarget.value = null; if (!creatingTopic.value) topicCreateOpen.value = false; if (!savingMetadata.value) editorTarget.value = null; if (!reviewing.value) reviewTarget.value = null; mobileMenu.value = false }
  if (event.key === 'Tab' && (drawer.value || deleteTarget.value || topicCreateOpen.value || editorTarget.value || reviewTarget.value)) {
    const modals = document.querySelectorAll<HTMLElement>('[aria-modal="true"]'); const modal = modals[modals.length - 1]
    const targets = [...(modal?.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]') || [])]
    if (!modal || !targets.length) return
    const first = targets[0]!, last = targets[targets.length - 1]!
    if (event.shiftKey && (document.activeElement === first || !modal?.contains(document.activeElement))) { event.preventDefault(); last.focus() }
    else if (!event.shiftKey && (document.activeElement === last || !modal?.contains(document.activeElement))) { event.preventDefault(); first.focus() }
  }
}
let previousFocus: HTMLElement | null = null
watch(() => !!drawer.value || !!deleteTarget.value || topicCreateOpen.value || !!editorTarget.value || !!reviewTarget.value, async opened => {
  if (opened) { previousFocus = document.activeElement as HTMLElement; await nextTick(); document.querySelector<HTMLElement>('[aria-modal="true"] button')?.focus() }
  else previousFocus?.focus()
})

async function poll() {
  if (!alive) return
  try {
    const operations: Promise<unknown>[] = []
    if (!terminal(activeJob.value) && !loadingCollection.value && activeJob.value) operations.push(loadCollection(activeJob.value.id, true))
    if (Date.now() - lastConfigRefresh > 15000) operations.push(refreshConfig())
    if (jobs.value.some(job => !terminal(job))) operations.push(refreshJobs())
    if ((page.value === 'library' || hasPendingDocuments() || busyJobs.value.length) && Date.now() - lastDocumentsRefresh > 2000) operations.push(refreshDocuments())
    for (const job of busyJobs.value) operations.push(request<Job>(`/jobs/${encodeURIComponent(job.id)}`, { signal: lifeController.signal }).then(result => {
      const index = pendingJobs.value.findIndex(item => item.id === job.id)
      if (index >= 0) pendingJobs.value[index] = result
      if (terminal(result)) {
        if (result.status === 'failed') error.value = result.error || result.message || '后台处理失败，请在知识库查看详情。'
        else announce(result.message || '后台处理已完成。')
        void refreshConfig().catch(showError)
      }
    }))
    const results = await Promise.allSettled(operations)
    const rejected = results.find(result => result.status === 'rejected')
    if (rejected?.status === 'rejected' && alive) { connected.value = false; showError(rejected.reason) }
  } finally { if (alive) pollTimer = setTimeout(() => { void poll() }, 2500) }
}
async function reconnect() { error.value = ''; try { await Promise.all([refreshConfig(), refreshJobs(), refreshDocuments(), refreshConversations(), refreshTopics()]); announce('服务连接已刷新。') } catch (reason) { connected.value = false; showError(reason) } }

onMounted(async () => {
  window.addEventListener('hashchange', hashChanged); window.addEventListener('keydown', escapeKey)
  const results = await Promise.allSettled([refreshConfig(), refreshJobs(), refreshDocuments(), refreshConversations(), refreshTopics()])
  for (const result of results) if (result.status === 'rejected') showError(result.reason)
  if (page.value === 'materials') await refreshCatalog()
  if (page.value === 'chat') { try { const last = localStorage.getItem(lastConversationKey()); if(last && conversations.value.some(item=>item.id===last)) await loadConversation(last) } catch {} }
  initialLoading.value = false
  if (alive) void poll()
})
onBeforeUnmount(() => {
  alive = false; clearTimeout(pollTimer); clearFilePreview(); lifeController.abort(); collectionController?.abort(); previewController?.abort(); chatController?.abort(); conversationController?.abort()
  window.removeEventListener('hashchange', hashChanged); window.removeEventListener('keydown', escapeKey)
})

interface CollectionTurn {
  id: string; createdAt: string; request: string; params: CollectionInput
  warnings: string[]; jobId?: string; cancelled?: boolean
}
const materialCatalog = ref<Material[]>([])
const catalogLoading = ref(false)
const materialQuery = ref('')
const materialLanguage = ref('all')
const materialType = ref('all')
const materialStatus = ref('all')
const materialTopic = ref('all')
const materialJob = ref('all')
const chatTool = ref<'materials' | 'library' | null>(null)
const interpreting = ref(false)
const flowEntries = ref<CollectionTurn[]>([])
const draftTurn = computed(() => [...flowEntries.value].reverse().find(turn => !turn.jobId && !turn.cancelled))
type ComposerAction = 'question' | 'collection' | 'materials' | 'library' | 'import' | 'confirm' | 'cancel'
interface ComposerRequest { action: ComposerAction; intent?: ReturnType<typeof parseCollectionIntent> }
function resolveComposerRequest(): ComposerRequest {
  const text = question.value.trim()
  if (/^(?:查看|打开|管理)(?:我的)?(?:资料库|已收集资料)[。！]?$/u.test(text)) return { action: 'materials' }
  if (/^(?:查看|打开|管理)(?:我的)?知识库[。！]?$/u.test(text)) return { action: 'library' }
  if (/^(?:把|将)?(?:已选|所选|选中的)(?:资料)?(?:加入知识库|入库)[。！]?$/u.test(text)) return { action: 'import' }
  if (draftTurn.value && /^(?:确认|开始|确认并开始收集|开始收集|就这样|确认采集)[。！]?$/u.test(text)) return { action: 'confirm' }
  if (draftTurn.value && /^(?:取消|取消采集|取消收集)[。！]?$/u.test(text)) return { action: 'cancel' }
  const intent = parseCollectionIntent(text, { draft: draftTurn.value?.params, maxResults: maxResults.value })
  return intent.kind !== 'question' ? { action: 'collection', intent } : { action: 'question' }
}
const composerRequest = computed(resolveComposerRequest)
const composerBlockedReason = computed(() => {
  if (!connected.value) return '服务尚未连接，请先检查连接状态。'
  if (interpreting.value || sending.value || submitting.value || loadingConversation.value) return '当前操作尚未完成，请稍后再发送。'
  return ''
})
const canSubmitComposer = computed(() => !!question.value.trim() && !composerBlockedReason.value)
const validCollection = computed(() => form.topic.trim().length >= 2 && form.topic.trim().length <= 200 && Number.isInteger(Number(form.count)) && Number(form.count) >= 1 && Number(form.count) <= Math.min(20,maxResults.value) && !draftTurn.value?.warnings.length)
const chatTimeline = computed(() => [
  ...messages.value.map(message => ({ type: 'message' as const, id: message.id, date: message.created_at, message, turn: undefined })),
  ...flowEntries.value.map(turn => ({ type: 'collection' as const, id: turn.id, date: turn.createdAt, turn, message: undefined })),
].sort((a,b) => a.date.localeCompare(b.date)))
const filteredCatalog = computed(() => materialCatalog.value.filter(item =>
  (materialJob.value === 'all' || item.job_id === materialJob.value) &&
  (!materialQuery.value || `${item.title} ${item.source_domain} ${item.url}`.toLowerCase().includes(materialQuery.value.toLowerCase())) &&
  (materialStatus.value === 'all' || (materialStatus.value === 'pending' ? eligible(item) : materialStatus.value === 'submitted' ? !!item.document_id && !item.can_reselect : materialStatus.value === 'rejected' ? item.quality_status === 'rejected' : item.quality_status === materialStatus.value))
))
function matchesTopic(ids: string[], id: string) { return (ids || []).some(value => value === id || topics.value.find(t => t.id === value)?.parent_id === id) }
function mergeCatalog(jobId: string, rows: Material[]) {
  materialCatalog.value = [...materialCatalog.value.filter(item => item.job_id !== jobId), ...rows]
}
let catalogPromise: Promise<void> | null = null
async function refreshCatalog(): Promise<void> {
  if (catalogPromise) { await catalogPromise; return }
  catalogLoading.value = true
  catalogPromise = (async () => {
    await refreshJobs()
    const recent = [...jobs.value]
    let failures = 0
    for (let start = 0; start < recent.length && alive; start += 6) {
      const results = await Promise.allSettled(recent.slice(start,start+6).map(job => request<{ job: Job; materials: Material[] }>(`/collections/${encodeURIComponent(job.id)}`, { signal: lifeController.signal })))
      if (!alive) break
      for (const result of results) {
        if (result.status === 'fulfilled') mergeCatalog(result.value.job.id, result.value.materials)
        else failures++
      }
    }
    selected.value = new Set([...selected.value].filter(id => materialCatalog.value.some(item => item.id === id && eligible(item))))
    if (failures && alive) announce(`${failures} 个采集记录暂未读取完整，可点击刷新重试。`)
  })()
  try { await catalogPromise } finally { catalogPromise = null; catalogLoading.value = false }
}
function showCollectionJob(job: Job) { materialJob.value = job.id; materialQuery.value = ''; materialStatus.value = 'all'; materialTopic.value = 'all'; materialLanguage.value = 'all'; materialType.value = 'all'; go('materials'); void loadCollection(job.id) }
function selectedForJob(jobId: string) { return materialCatalog.value.filter(item => item.job_id === jobId && selected.value.has(item.id) && eligible(item)) }
function saveDraftOptions() { if(draftTurn.value) { draftTurn.value.params={...form,topic_ids:[...form.topic_ids]};persistFlows() } }
function lastConversationKey() { return flowKey('last-conversation') }
watch(conversationId, id => { if(!config.value)return; try{ if(id)localStorage.setItem(lastConversationKey(),id);else localStorage.removeItem(lastConversationKey()) }catch{} },{flush:'sync'})
function flowKey(id: string) {
  const space = (config.value as (Config & { knowledge_space?: { id: string } }) | null)?.knowledge_space?.id || 'default'
  return `zhiyu:flow:v1:${config.value?.mode || 'unknown'}:${space}:${id}`
}
function persistFlows() {
  if (!conversationId.value || !config.value) return
  try { localStorage.setItem(flowKey(conversationId.value), JSON.stringify(flowEntries.value.slice(-50))) }
  catch { /* The flow still works when browser storage is unavailable. */ }
}
function restoreFlows(id: string) {
  try {
    const stored = JSON.parse(localStorage.getItem(flowKey(id)) || '[]')
    flowEntries.value = Array.isArray(stored) ? stored.filter(turn => typeof turn.id === 'string' && typeof turn.request === 'string' && typeof turn.createdAt === 'string' && typeof turn.params?.topic === 'string' && Array.isArray(turn.warnings) && (!turn.jobId || typeof turn.jobId === 'string')).slice(-50) : []
  } catch { flowEntries.value = [] }
  if (draftTurn.value) Object.assign(form, draftTurn.value.params)
  const lastJob = [...flowEntries.value].reverse().find(turn => turn.jobId)?.jobId
  if (lastJob) void loadCollection(lastJob).catch(showError)
  else { collectionController?.abort(); loadingCollection.value = false; activeJob.value = null; materials.value = [] }
}
async function refreshCurrentMessages() {
  const id = conversationId.value
  if (!id) return
  const lastMessage = messages.value.at(-1)?.id
  const result = await request<{messages:Message[]}>(`/conversations/${encodeURIComponent(id)}`,{signal:lifeController.signal})
  if (conversationId.value === id && !sending.value && messages.value.at(-1)?.id === lastMessage) messages.value = result.messages
}
async function ensureConversation(title: string) {
  if (conversationId.value) return
  const result = await request<Conversation>('/conversations', {method:'POST',body:JSON.stringify({title:title.slice(0,80)})})
  conversationId.value = result.id
  conversations.value = [result,...conversations.value.filter(item => item.id !== result.id)]
}
function editDraft(key: keyof CollectionInput, value: string | number) {
  if (!draftTurn.value || submitting.value) return
  if (key === 'count') form.count = Number(value)
  else if (key === 'topic') form.topic = String(value)
  else if (key === 'language') form.language = String(value)
  else if (key === 'time_range') form.time_range = String(value)
  else if (key === 'material_type') form.material_type = String(value)
  const pattern = key === 'count' ? /数量|份数|整数/ : key === 'language' ? /语言|中英文/ : key === 'time_range' ? /日期|时间|年|月|周|天/ : key === 'material_type' ? /类型/ : /主题/
  draftTurn.value.warnings = draftTurn.value.warnings.filter(warning => !pattern.test(warning))
  draftTurn.value.params = { ...form, topic_ids: [...form.topic_ids] }; persistFlows()
}
function cancelDraft() { if (draftTurn.value && !submitting.value) { draftTurn.value.cancelled = true; persistFlows() } }
async function confirmCollection() { if (!draftTurn.value || submitting.value || !validCollection.value) return; draftTurn.value.params = {...form,topic_ids:[...form.topic_ids]}; persistFlows(); await startCollection(); await scrollChat() }
async function openChatTool(tool: 'materials' | 'library') {
  chatTool.value = null; go(tool)
  if (tool === 'materials') await refreshCatalog()
  else await refreshDocuments()
}
async function submitComposer() {
  const text = question.value.trim()
  if (!canSubmitComposer.value) { if (text && composerBlockedReason.value) announce(composerBlockedReason.value); return }
  const submission = composerRequest.value
  if (submission.action === 'materials' || submission.action === 'library') { question.value = ''; await openChatTool(submission.action); return }
  if (submission.action === 'import') { question.value = ''; await openChatTool('materials'); announce('请在资料库预览并勾选资料，再点击加入知识库。'); return }
  if (submission.action === 'confirm') { question.value = ''; await confirmCollection(); return }
  if (submission.action === 'cancel') { question.value = ''; cancelDraft(); return }
  if (submission.action === 'collection' && submission.intent) {
      const intent = submission.intent
      interpreting.value = true; error.value = ''
      try {
        await ensureConversation(text)
        if (intent.kind === 'update' && draftTurn.value) {
          for (const [key,value] of Object.entries(intent.patch)) { if (typeof value === 'string' || typeof value === 'number') editDraft(key as keyof CollectionInput,value) }
          draftTurn.value.params = {...form,topic_ids:[...form.topic_ids]}
          draftTurn.value.warnings = [...new Set([...draftTurn.value.warnings,...intent.warnings])]
          draftTurn.value.request += `\n${text}`
        } else {
          cancelDraft()
          Object.assign(form,{topic:'',count:Math.min(10,maxResults.value),language:'zh',purpose:'工程实践',time_range:'all',material_type:'all',topic_ids:[]},intent.kind === 'question' ? {topic:text} : intent.patch)
          flowEntries.value.push({id:crypto.randomUUID(),createdAt:new Date().toISOString(),request:text,params:{...form,topic_ids:[...form.topic_ids]},warnings:intent.warnings})
        }
        question.value = ''; chatTool.value = null; persistFlows(); await scrollChat()
      } catch(reason) { showError(reason) } finally { interpreting.value = false }
      return
  }
  await sendQuestion()
}
function unifiedComposerKey(event: KeyboardEvent) {
  if(event.key === 'Enter' && !event.shiftKey && !event.isComposing) {event.preventDefault();void submitComposer()}
}
function openConversation(id: string) { if (sending.value || interpreting.value || submitting.value) return; page.value = 'chat'; location.hash = 'chat'; mobileMenu.value = false; void loadConversation(id) }
function jobForTurn(turn: CollectionTurn) { return activeJob.value?.id === turn.jobId ? activeJob.value : jobs.value.find(job => job.id === turn.jobId) }
function newCollectionPrompt() { question.value = '帮我收集 RAG 领域的资料'; void nextTick(() => composerEl.value?.focus()) }

return reactive({ navigation, pageFromHash, page, mobileMenu, config, connected, initialLoading, error, notice, submitting, importing, form, jobs, activeJob, materials, selected, loadingCollection, collectionTab, pendingJobs, documents, libraryQuery, libraryStatus, libraryTopic, topics, topicCreateOpen, creatingTopic, newTopicDraft, editorTarget, editorDraft, savingMetadata, parserOptions, materialTypes, availableParsers, chatScope, chatTopicIds, chatDocumentIds, conversations, conversationId, messages, loadingConversation, question, sending, answerStatus, messagesEl, composerEl, drawer, deleteTarget, deleting, reviewTarget, reviewDraft, reviewing, documentBusy, lifeController, maxResults, currentTitle, eligible, qualifying, allSelected, visibleMaterials, liveDocuments, readyCount, processingCount, filteredDocuments, terminal, activeProgress, busyJobs, hasPendingDocuments, selectedPendingCount, canAsk, scopeSummary, canCollect, collectionSetupMessage, configRows, go, hashChanged, showError, announce, shortDate, domain, safeUrl, typeName, statusLabel, statusClass, policyName, toggleMaterial, toggleAll, sampleTopic, topicName, topicPath, parserName, languageName, fileSize, openTopicCreate, refreshTopics, createTopic, openEditor, saveMetadata, clearFilePreview, showOriginalFile, refreshConfig, refreshDocuments, refreshConversations, refreshJobs, loadCollection, startCollection, importSelected, preview, previewSource, showChunks, closeDrawer, retryDocument, openReview, submitReview, confirmDelete, loadConversation, newConversation, scrollChat, sendQuestion, useQuestion, composerKey, escapeKey, poll, reconnect, materialCatalog, catalogLoading, materialQuery, materialLanguage, materialType, materialStatus, materialTopic, materialJob, chatTool, interpreting, flowEntries, draftTurn, validCollection, chatTimeline, filteredCatalog, matchesTopic, mergeCatalog, refreshCatalog, showCollectionJob, selectedForJob, saveDraftOptions, lastConversationKey, flowKey, persistFlows, restoreFlows, refreshCurrentMessages, ensureConversation, editDraft, cancelDraft, confirmCollection, openChatTool, canSubmitComposer, composerBlockedReason, submitComposer, unifiedComposerKey, openConversation, jobForTurn, newCollectionPrompt })
}
export type Workspace = ReturnType<typeof useWorkspace>
