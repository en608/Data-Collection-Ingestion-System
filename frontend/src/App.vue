<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import {
  ArrowDown, ArrowRight, ArrowUp, BookOpen, Check, CheckCheck, CheckCircle2, ChevronDown,
  ChevronRight, CircleAlert, Clock3, Database, ExternalLink, FileText, FolderOpen,
  Layers3, Library, LoaderCircle, Menu, MessageSquare, Plus, RefreshCw, Search,
  Settings2, ShieldCheck, SlidersHorizontal, Sparkles, Square, Trash2, X, FolderTree, Pencil, Download,
} from '@lucide/vue'
import { errorMessage, request, requestFile, streamChat } from './api'
import type { ChatScope, CollectionInput, Config, Conversation, Document, Job, Material, Message, Source, Topic } from './types'
import TopicPicker from './components/TopicPicker.vue'
import ScopeSelector from './components/ScopeSelector.vue'

type Page = 'collect' | 'library' | 'topics' | 'chat' | 'settings'
const navigation = [
  { id: 'collect' as Page, title: '收集资料', icon: Search, subtitle: '发现与筛选' },
  { id: 'library' as Page, title: '我的知识库', icon: Library, subtitle: '整理与管理' },
  { id: 'topics' as Page, title: '主题管理', icon: FolderTree, subtitle: '组织研究方向' },
  { id: 'chat' as Page, title: '知识问答', icon: MessageSquare, subtitle: '让知识成为答案' },
]
const pageFromHash = (): Page => ['collect', 'library', 'topics', 'chat', 'settings'].includes(location.hash.slice(1)) ? location.hash.slice(1) as Page : 'collect'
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

const demo = computed(() => config.value?.mode === 'demo')
const maxResults = computed(() => config.value?.limits.max_results || 20)
const currentTitle = computed(() => page.value === 'settings' ? '服务与设置' : navigation.find(item => item.id === page.value)?.title || '')
const eligible = (item: Material) => ['eligible', 'pending'].includes(item.quality_status) && (!item.document_id || item.can_reselect === true)
const qualifying = computed(() => materials.value.filter(eligible))
const allSelected = computed(() => qualifying.value.length > 0 && qualifying.value.every(item => selected.value.has(item.id)))
const visibleMaterials = computed(() => materials.value.filter(item => collectionTab.value === 'qualified' ? eligible(item) : collectionTab.value === 'selected' ? selected.value.has(item.id) : true))
const liveDocuments = computed(() => documents.value.filter(item => item.status !== 'deleted'))
const readyCount = computed(() => liveDocuments.value.filter(item => item.status === 'ready').length)
const processingCount = computed(() => liveDocuments.value.filter(item => ['queued', 'importing', 'indexing', 'deleting'].includes(item.status)).length)
const filteredDocuments = computed(() => liveDocuments.value.filter(item =>
  (libraryTopic.value === 'all' || (item.topic_ids || []).includes(libraryTopic.value)) &&
  (!libraryQuery.value || `${item.title} ${item.url}`.toLowerCase().includes(libraryQuery.value.toLowerCase())) &&
  (libraryStatus.value === 'all' || (libraryStatus.value === 'processing' ? ['queued', 'importing', 'indexing', 'deleting'].includes(item.status) : libraryStatus.value === 'failed' ? ['failed', 'uncertain', 'delete_failed'].includes(item.status) : item.status === libraryStatus.value)),
))
const terminal = (job: Job | null) => !job || ['completed', 'succeeded', 'success', 'failed', 'uncertain', 'cancelled', 'canceled', 'partial'].includes(job.status)
const activeProgress = computed(() => Math.max(0, Math.min(100, activeJob.value?.progress || 0)))
const busyJobs = computed(() => pendingJobs.value.filter(job => !terminal(job)))
const hasPendingDocuments = () => liveDocuments.value.some(item => ['queued', 'importing', 'indexing', 'deleting'].includes(item.status))
const selectedPendingCount = computed(() => materials.value.filter(item => selected.value.has(item.id) && item.quality_status === 'pending').length)
const canAsk = computed(() => connected.value && !sending.value && !loadingConversation.value && (chatScope.value === 'all' || (chatScope.value === 'topics' ? chatTopicIds.value.length > 0 : chatDocumentIds.value.length > 0)))
const scopeSummary = computed(() => chatScope.value === 'all' ? '全部可用资料' : chatScope.value === 'topics' ? `${chatTopicIds.value.length} 个主题` : `${chatDocumentIds.value.length} 份指定文档`)
const canCollect = computed(() => connected.value && (!!demo.value || !!config.value?.capabilities.search) && !submitting.value)
const configRows = computed(() => [
  { name: '搜索服务', key: 'TAVILY_API_KEY', active: config.value?.capabilities.search, detail: '发现相关网页与文档' },
  { name: '网页解析', key: 'Crawl4AI', active: config.value?.capabilities.crawl, detail: '提取页面正文和结构' },
  { name: 'RAGFlow 知识库', key: 'RAGFLOW_API_BASE / RAGFLOW_API_KEY / RAGFLOW_DATASET_ID', active: config.value?.capabilities.knowledge, detail: '导入资料、建立索引与检索' },
  { name: '语言模型', key: 'LLM_API_KEY / LLM_MODEL', active: config.value?.capabilities.llm, detail: '基于检索到的证据组织回答' },
])

function go(next: Page) { page.value = next; location.hash = next; mobileMenu.value = false; error.value = ''; notice.value = ''; if (next === 'library') void refreshDocuments().catch(showError); if (next === 'chat' && conversationId.value && !sending.value) void loadConversation(conversationId.value) }
function hashChanged() { const next = pageFromHash(); if (page.value === next) return; page.value = next; mobileMenu.value = false; if (next === 'library') void refreshDocuments().catch(showError); if (next === 'chat' && conversationId.value && !sending.value) void loadConversation(conversationId.value) }
function showError(reason: unknown) { if (!alive || (reason instanceof DOMException && reason.name === 'AbortError')) return; error.value = errorMessage(reason) }
function announce(text: string) { notice.value = text }
function shortDate(value: string | null) {
  if (!value) return '日期未知'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(date)
}
function domain(url: string) { try { const hostname = new URL(url).hostname; return hostname.endsWith('.invalid') ? '本地演示资料' : hostname.replace(/^www\./, '') } catch { return '来源资料' } }
function safeUrl(url: string) { try { const parsed = new URL(url); return ['https:', 'http:'].includes(parsed.protocol) && !parsed.hostname.endsWith('.invalid') ? parsed.href : undefined } catch { return undefined } }
function typeName(type: string) { return ({ faq: '问答资料', article: '文章', webpage: '网页', web: '网页', pdf: 'PDF 文档', paper: '论文', report: '研究报告', tutorial: '技术教程', technical: '技术文档', table: '表格', book: '书籍', presentation: '演示文稿', laws: '法规', unknown: '待确认类型' } as Record<string, string>)[type] || type || '文档' }
function statusLabel(status: string) { return ({ queued: '等待处理', pending: '等待处理', running: '正在处理', importing: '正在导入', indexing: '建立索引中', ready: '可用于问答', review: '需检查', completed: '已完成', succeeded: '已完成', success: '已完成', failed: '处理失败', uncertain: '结果待核对', deleting: '删除同步中', delete_failed: '删除失败', deleted: '已删除', cancelled: '已取消', partial: '部分完成' } as Record<string, string>)[status] || status }
function statusClass(status: string) { return ['ready', 'completed', 'succeeded', 'success'].includes(status) ? 'success' : ['failed', 'delete_failed'].includes(status) ? 'danger' : ['uncertain', 'partial', 'review'].includes(status) ? 'warning' : 'neutral' }
function policyName(policy: string) { return ({ 'general-structure-v1': '结构化段落', 'faq-pair-v1': '完整问答', general: '通用切分', paragraph: '段落切分', faq: '完整问答', paper: '章节切分', parent_child: '父子切分', hierarchical: '父子切分', article: '段落切分', custom: '结构化切分', automatic: '自动切分' } as Record<string, string>)[policy] || policy || '待分配' }
function toggleMaterial(id: string) { const copy = new Set(selected.value); copy.has(id) ? copy.delete(id) : copy.add(id); selected.value = copy }
function toggleAll() { selected.value = allSelected.value ? new Set() : new Set(qualifying.value.map(item => item.id)) }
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
    if (page.value === 'collect' && !form.topic_ids.includes(result.id)) form.topic_ids = [...form.topic_ids, result.id]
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
    selected.value = new Set([...selected.value].filter(selectedId => result.materials.some(item => item.id === selectedId && eligible(item))))
    const existing = jobs.value.findIndex(job => job.id === id)
    if (existing >= 0) jobs.value[existing] = result.job
  } catch (reason) { if (!thisController.signal.aborted) showError(reason) }
  finally { if (thisController === collectionController) loadingCollection.value = false }
}
async function startCollection() {
  if (!form.topic.trim() || !canCollect.value) return
  error.value = ''; notice.value = ''; submitting.value = true
  try {
    const job = await request<Job>('/collections', { method: 'POST', body: JSON.stringify({ ...form, topic: form.topic.trim(), count: Math.max(1, Math.min(maxResults.value, Number(form.count) || 10)) }), signal: lifeController.signal })
    activeJob.value = job; materials.value = []; selected.value = new Set(); collectionTab.value = 'all'
    jobs.value = [job, ...jobs.value.filter(item => item.id !== job.id)]
    await loadCollection(job.id)
  } catch (reason) { showError(reason) }
  finally { submitting.value = false }
}
async function importSelected() {
  if (!selected.value.size || importing.value) return
  error.value = ''; importing.value = true
  try {
    const result = await request<{ job: Job; document_ids: string[]; skipped: number }>('/imports', { method: 'POST', body: JSON.stringify({ material_ids: [...selected.value] }), signal: lifeController.signal })
    pendingJobs.value = [result.job, ...pendingJobs.value.filter(item => item.id !== result.job.id)]
    selected.value = new Set()
    announce(`已提交 ${Math.max(0, result.document_ids.length - result.skipped)} 份资料，正在后台处理${result.skipped ? `；${result.skipped} 份已存在，已跳过` : ''}。通过核验并完成索引后可用于问答。`)
    await Promise.all([refreshDocuments(), activeJob.value ? loadCollection(activeJob.value.id, true) : Promise.resolve()])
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
  conversationController?.abort(); conversationController = new AbortController()
  const thisController = conversationController
  loadingConversation.value = true; error.value = ''
  try {
    const result = await request<{ conversation: Conversation; messages: Message[] }>(`/conversations/${encodeURIComponent(id)}`, { signal: thisController.signal })
    if (!thisController.signal.aborted) { conversationId.value = id; messages.value = result.messages; await scrollChat() }
  } catch (reason) { if (!thisController.signal.aborted) showError(reason) }
  finally { if (conversationController === thisController) loadingConversation.value = false }
}
function newConversation() { if (sending.value) return; conversationController?.abort(); conversationId.value = null; messages.value = []; question.value = ''; error.value = ''; loadingConversation.value = false; void nextTick(() => composerEl.value?.focus()) }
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
    await streamChat({ conversation_id: conversationId.value, question: text, scope: chatScope.value, topic_ids: chatScope.value === 'topics' ? [...chatTopicIds.value] : [], document_ids: chatScope.value === 'documents' ? [...chatDocumentIds.value] : [] }, ({ event, data }) => {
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
    const modal = document.querySelector<HTMLElement>('[aria-modal="true"]')
    const targets = [...(modal?.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]') || [])]
    if (!targets.length) { event.preventDefault(); return }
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
  if (jobs.value.length) await loadCollection(jobs.value[0]!.id)
  initialLoading.value = false
  if (alive) void poll()
})
onBeforeUnmount(() => {
  alive = false; clearTimeout(pollTimer); clearFilePreview(); lifeController.abort(); collectionController?.abort(); previewController?.abort(); chatController?.abort(); conversationController?.abort()
  window.removeEventListener('hashchange', hashChanged); window.removeEventListener('keydown', escapeKey)
})
</script>

<template>
  <div class="workspace">
    <button v-if="mobileMenu" class="mobile-backdrop" aria-label="关闭导航" @click="mobileMenu = false"></button>
    <aside class="sidebar" :class="{ expanded: mobileMenu }">
      <a class="brand" href="#collect" @click.prevent="go('collect')">
        <span class="brand-mark"><Layers3 :size="25" :stroke-width="1.7" /></span>
        <span><strong>知域<span class="brand-dot">.</span></strong><small>知识，从探索开始</small></span>
      </a>
      <div class="nav-label">我的工作空间</div>
      <nav aria-label="主导航">
        <button v-for="item in navigation" :key="item.id" class="nav-item" :class="{ active: page === item.id }" @click="go(item.id)">
          <component :is="item.icon" :size="19" :stroke-width="1.7" /><span>{{ item.title }}</span><ChevronRight v-if="page === item.id" :size="14" />
        </button>
      </nav>
      <div class="sidebar-library">
        <div class="sidebar-section-title"><span>知识积累</span><BookOpen :size="14" /></div>
        <div class="knowledge-count">{{ config?.counts.ready ?? readyCount }}<span>份可用资料</span></div>
        <div class="sidebar-rule"></div>
        <p>每一份收藏，<br />都是下一次答案的依据。</p>
        <button class="text-link" @click="go('library')">查看知识库 <ArrowRight :size="14" /></button>
      </div>
      <div class="sidebar-bottom">
        <button class="nav-item settings-nav" :class="{ active: page === 'settings' }" @click="go('settings')"><Settings2 :size="19" :stroke-width="1.7" /><span>服务与设置</span></button>
        <div class="workspace-identity"><span class="avatar">知</span><div><strong>个人工作空间</strong><small>{{ config?.version ? `v${config.version}` : 'DOMAIN KNOWLEDGE' }}</small></div><span class="connection-dot" :class="{ online: connected }" :title="connected ? '服务已连接' : '服务未连接'"></span></div>
      </div>
    </aside>

    <div class="main-shell">
      <header class="topbar">
        <div class="breadcrumb"><button class="icon-button mobile-toggle" aria-label="打开导航" @click="mobileMenu = !mobileMenu"><Menu :size="21" /></button><span>工作空间</span><ChevronRight :size="13" /><strong>{{ currentTitle }}</strong></div>
        <div class="topbar-right"><span class="mode-indicator" :class="{ demo }"><span></span>{{ !connected && !initialLoading ? '服务未连接' : config ? (demo ? '演示环境' : '真实模式') : '连接服务中' }}</span><span class="topbar-divider"></span><span class="small-avatar">知</span></div>
      </header>
      <div v-if="demo" class="demo-banner"><CircleAlert :size="15" /><span><strong>演示模式</strong> · 仅使用固定 RAG 示例资料，不会联网或调用模型。</span><button @click="go('settings')">连接真实服务 <ArrowRight :size="13" /></button></div>
      <div v-else-if="config && !config.worker.online" class="demo-banner warning-banner"><CircleAlert :size="15" /><span>后台任务进程未连接，收集和入库任务可能等待处理。</span><button @click="go('settings')">查看状态 <ArrowRight :size="13" /></button></div>
      <div v-if="error" class="alert alert-error" role="alert"><CircleAlert :size="18" /><span>{{ error }}</span><button class="text-link" @click="reconnect">重新连接</button><button class="icon-button" aria-label="关闭提示" @click="error = ''"><X :size="16" /></button></div>
      <div v-if="notice" class="alert alert-success" role="status"><CheckCircle2 :size="18" /><span>{{ notice }}</span><button class="icon-button" aria-label="关闭提示" @click="notice = ''"><X :size="16" /></button></div>

      <main v-if="page === 'collect'" class="page-content collection-page">
        <div class="page-heading"><div><div class="eyebrow">DISCOVER & COLLECT</div><h1>收集有价值的资料<span class="heading-dot">.</span></h1><p>告诉我们你想研究什么，筛选可靠资料，再收入自己的知识库。</p></div><div class="heading-stat"><span>{{ jobs.length.toString().padStart(2, '0') }}</span><small>次探索记录</small></div></div>
        <div class="collection-layout">
          <section class="collection-main">
            <form class="collection-form card" @submit.prevent="startCollection">
              <div class="section-label"><span class="label-icon"><Sparkles :size="16" /></span><h2>开启新的探索</h2><span class="section-caption">搜索 · 筛选 · 整理</span></div>
              <label class="field-label" for="topic">你想收集哪个领域的资料？</label>
              <div class="topic-input"><Search :size="20" /><input id="topic" v-model="form.topic" minlength="2" maxlength="200" required placeholder="例如：RAG 技术的工程实践与评估方法" autocomplete="off" /></div>
              <div class="suggestions"><span>试试</span><button type="button" @click="sampleTopic('RAG 技术的工程实践与评估方法')">RAG 工程实践</button><button type="button" @click="sampleTopic('大语言模型智能体的设计与应用')">AI Agent</button><button type="button" @click="sampleTopic('知识图谱与检索增强生成')">知识图谱</button></div>
              <div class="collection-topics"><div class="topic-field-heading"><span><FolderTree :size="13" />归属主题 <small>选填，可多选</small></span><button type="button" class="text-link" @click="openTopicCreate"><Plus :size="12" />新建主题</button></div><TopicPicker v-model="form.topic_ids" :topics="topics" compact empty-text="尚未创建主题，可以先收集再归档。" /><p v-if="!form.topic_ids.length" class="field-hint">可按主题归档，也可以先收集资料，再整理主题关系。</p></div>
              <div class="form-options"><label><span>收集数量</span><div class="number-field"><input v-model.number="form.count" type="number" min="1" :max="maxResults" required /><span>份</span></div></label><label><span>资料语言</span><select v-model="form.language"><option value="zh">中文</option><option value="en">英文</option><option value="all">不限语言</option></select></label><label><span>时间范围</span><select v-model="form.time_range"><option value="all">不限时间</option><option value="year">近一年</option><option value="month">近一个月</option><option value="week">近一周</option></select></label><label><span>资料类型</span><select v-model="form.material_type"><option value="all">综合资料</option><option value="article">文章与教程</option><option value="paper">论文与报告</option><option value="faq">问答与指南</option></select></label></div>
              <div class="form-footer"><label class="purpose-field"><SlidersHorizontal :size="15" /><span>收集用途</span><select v-model="form.purpose"><option>工程实践</option><option>入门学习</option><option>学术研究</option><option>行业分析</option></select></label><button class="button primary" type="submit" :disabled="!form.topic.trim() || !canCollect"><LoaderCircle v-if="submitting" class="spin" :size="17" /><Search v-else :size="17" />{{ submitting ? '正在创建任务' : demo ? '体验示例收集' : '开始收集' }}<ArrowRight :size="16" /></button></div>
              <div v-if="!initialLoading && !connected" class="inline-warning">请先启动后端服务，再开始收集。</div>
              <div v-else-if="config && !demo && !config.capabilities.search" class="inline-warning">搜索服务尚未配置，请在“服务与设置”查看所需配置。</div>
            </form>

            <div v-if="activeJob" class="job-progress card" :class="{ 'job-complete': terminal(activeJob) }">
              <div class="job-progress-top"><span class="progress-symbol"><CheckCheck v-if="activeJob.status === 'completed'" :size="19" /><CircleAlert v-else-if="activeJob.status === 'failed'" :size="19" /><LoaderCircle v-else-if="!terminal(activeJob)" class="spin" :size="19" /><FileText v-else :size="19" /></span><div><strong>{{ activeJob.payload.topic || '资料收集任务' }}</strong><p>{{ activeJob.message || statusLabel(activeJob.status) }}</p></div><span class="status-tag" :class="statusClass(activeJob.status)">{{ statusLabel(activeJob.status) }}</span></div>
              <div v-if="!terminal(activeJob)" class="progress-track"><div :style="{ width: `${activeProgress}%` }"></div></div>
              <div v-if="activeJob.error" class="inline-warning">{{ activeJob.error }}</div>
            </div>

            <section class="results-section">
              <div class="results-heading"><div><h2>收集结果 <span class="count-pill">{{ materials.length }}</span></h2><p>{{ materials.length ? '预览并选择值得保留的资料，确认后自动建立索引。' : '探索的结果将在这里汇集。' }}</p></div><button v-if="activeJob" class="icon-button" title="刷新结果" aria-label="刷新收集结果" :disabled="loadingCollection" @click="loadCollection(activeJob.id, true)"><RefreshCw :size="17" :class="{ spin: loadingCollection }" /></button></div>
              <div v-if="materials.length" class="results-toolbar"><div class="tabs"><button :class="{ active: collectionTab === 'all' }" @click="collectionTab = 'all'">全部 {{ materials.length }}</button><button :class="{ active: collectionTab === 'qualified' }" @click="collectionTab = 'qualified'">可选择 {{ qualifying.length }}</button><button :class="{ active: collectionTab === 'selected' }" @click="collectionTab = 'selected'">已选择 {{ selected.size }}</button></div><label class="select-all"><input type="checkbox" :checked="allSelected" :disabled="!qualifying.length" @change="toggleAll" />全选可选资料</label></div>
              <div v-if="loadingCollection && !materials.length" class="empty-state card compact"><LoaderCircle class="spin" :size="26" /><h3>正在读取收集结果</h3></div>
              <div v-else-if="!materials.length" class="empty-state card"><div class="empty-art"><span></span><FolderOpen :size="34" :stroke-width="1.3" /></div><h3>{{ activeJob && !terminal(activeJob) ? '正在发现值得收藏的内容' : '你的下一份知识，从这里开始' }}</h3><p>{{ activeJob && !terminal(activeJob) ? '系统正在搜索、提取并筛选资料，结果会自动更新。' : '输入感兴趣的领域，资料会先进入待选列表。\n由你决定，哪些内容值得进入知识库。' }}</p><div class="empty-steps"><span>发现资料</span><ChevronRight :size="12" /><span>人工筛选</span><ChevronRight :size="12" /><span>知识沉淀</span></div></div>
              <div v-else-if="!visibleMaterials.length" class="empty-state card compact"><CheckCheck :size="28" /><h3>这里暂时没有资料</h3><p>切换筛选条件，或从全部资料中进行选择。</p></div>
              <div v-else class="material-list"><article v-for="item in visibleMaterials" :key="item.id" class="material-card" :class="{ selected: selected.has(item.id) }"><label class="material-checkbox"><input type="checkbox" :checked="selected.has(item.id)" :disabled="!eligible(item)" :aria-label="`选择 ${item.title}`" @change="toggleMaterial(item.id)" /></label><div class="material-body"><div class="material-meta"><span class="source-favicon"><FileText :size="12" /></span><span>{{ demo ? domain(item.url) : item.source_domain || domain(item.url) }}</span><span class="meta-dot">·</span><span>{{ typeName(item.content_type) }}</span><span class="material-language">{{ languageName(item.detected_language) }}</span><span v-if="item.published_at" class="material-date">{{ shortDate(item.published_at) }}</span></div><button class="material-title" @click="preview('material', item)">{{ item.title }}</button><div v-if="item.topic_ids?.length" class="topic-tags"><span v-for="id in item.topic_ids" :key="id"><FolderTree :size="10" />{{ topicName(id) }}</span></div><p class="material-summary">{{ item.summary || '查看正文了解资料内容。' }}</p><div v-if="item.relevance_reason" class="relevance"><Sparkles :size="13" /><span>{{ item.relevance_reason }}</span></div><div class="material-parse-meta"><span>解析方式：{{ parserName(item.parser_id) }}</span><span v-if="item.has_file">已保留原文件 {{ fileSize(item.file_size) }}</span></div><div v-if="item.quality_notes?.length" class="quality-notes">{{ item.quality_notes.join(' · ') }}</div><div class="material-bottom"><span v-if="item.can_reselect" class="status-tag warning">已有待检查文档 · 可按本次条件重新核验</span><span v-else-if="item.document_id" class="status-tag success"><Check :size="12" />已提交入库</span><span v-else-if="item.quality_status === 'rejected'" class="status-tag danger">不满足收集条件</span><span v-else-if="item.quality_status === 'pending'" class="status-tag warning">待核验 · 可选择入库</span><span v-else class="body-length">{{ item.word_count.toLocaleString() }} 字 · 正文已获取</span><div class="material-actions"><button v-if="!item.document_id" @click="openEditor('material', item)">修正类型 <Pencil :size="12" /></button><button @click="preview('material', item)">预览正文 <BookOpen :size="13" /></button><a v-if="safeUrl(item.url)" :href="safeUrl(item.url)" target="_blank" rel="noopener noreferrer">原文 <ExternalLink :size="13" /></a></div></div></div></article></div>
              <p v-if="selectedPendingCount" class="pending-selection-note"><CircleAlert :size="13" />已选择 {{ selectedPendingCount }} 份待核验资料。它们完成解析后仍需检查，通过后才参与问答。</p><div v-if="selected.size" class="selection-bar"><span class="selection-count"><CheckCheck :size="18" />已选择 <strong>{{ selected.size }}</strong> 份资料</span><button class="text-button" @click="selected = new Set()">清空选择</button><button class="button primary" :disabled="importing || (!demo && !config?.capabilities.knowledge)" @click="importSelected"><LoaderCircle v-if="importing" class="spin" :size="16" /><Plus v-else :size="16" />{{ importing ? '正在提交' : '存入知识库' }}</button></div>
            </section>
          </section>

          <aside class="collection-aside">
            <section class="how-card"><span class="aside-kicker">FROM INFORMATION TO KNOWLEDGE</span><h3>收集之后，<br />让资料真正可用。</h3><div class="workflow-step"><span>01</span><div><strong>发现与筛选</strong><p>搜索候选，提取正文并去重。</p></div></div><div class="workflow-step"><span>02</span><div><strong>由你确认入库</strong><p>预览内容，只保留有价值的资料。</p></div></div><div class="workflow-step"><span>03</span><div><strong>带着依据回答</strong><p>检索知识库，每个答案可追溯。</p></div></div><div class="how-footer"><ShieldCheck :size="16" /><span>未选择的资料不会进入问答</span></div></section>
            <section class="history-section"><div class="section-label"><Clock3 :size="16" /><h2>最近探索</h2><span class="history-count">{{ jobs.length }}</span></div><div v-if="!jobs.length" class="history-empty">你的探索记录会保留在这里。</div><button v-for="job in jobs.slice(0, 8)" :key="job.id" class="history-item" :class="{ active: activeJob?.id === job.id }" @click="loadCollection(job.id)"><span class="history-dot" :class="statusClass(job.status)"></span><span><strong>{{ job.payload.topic || '资料收集' }}</strong><small>{{ shortDate(job.created_at) }} · {{ statusLabel(job.status) }}</small></span><ChevronRight :size="14" /></button></section>
            <div v-if="busyJobs.length" class="background-notice"><LoaderCircle class="spin" :size="15" /><span>{{ busyJobs.length }} 个入库或同步任务正在后台处理</span></div>
          </aside>
        </div>
      </main>

      <main v-else-if="page === 'library'" class="page-content">
        <div class="page-heading"><div><div class="eyebrow">YOUR KNOWLEDGE, ORGANIZED</div><h1>每一份资料，都有价值<span class="heading-dot">.</span></h1><p>管理已收藏的资料，查看处理进度，随时追溯原始内容。</p></div><button class="button primary" @click="go('collect')"><Plus :size="17" />收集新资料</button></div>
        <div class="stats-grid"><div class="stat-card"><span class="stat-icon"><Library :size="21" /></span><div><p>已收藏资料</p><strong>{{ liveDocuments.length }}<small>份</small></strong></div></div><div class="stat-card"><span class="stat-icon green"><CheckCheck :size="21" /></span><div><p>可用于问答</p><strong>{{ readyCount }}<small>份</small></strong></div></div><div class="stat-card"><span class="stat-icon amber"><Layers3 :size="21" /></span><div><p>正在处理</p><strong>{{ processingCount }}<small>份</small></strong></div></div></div>
        <section class="library-panel card"><div class="library-toolbar"><div class="search-field"><Search :size="17" /><input v-model="libraryQuery" placeholder="搜索资料标题或来源" aria-label="搜索知识库资料" /></div><div class="library-filters"><select v-model="libraryTopic" aria-label="筛选主题"><option value="all">全部主题</option><option v-for="topic in topics" :key="topic.id" :value="topic.id">{{ topicPath(topic) }}</option></select><select v-model="libraryStatus" aria-label="筛选处理状态"><option value="all">全部状态</option><option value="ready">可用于问答</option><option value="processing">正在处理</option><option value="review">需检查</option><option value="failed">需要处理</option></select><button class="icon-button" aria-label="刷新资料列表" @click="refreshDocuments().catch(showError)"><RefreshCw :size="17" /></button></div></div><div v-if="!filteredDocuments.length" class="empty-state"><div class="empty-art"><span></span><Library :size="34" :stroke-width="1.3" /></div><h3>{{ liveDocuments.length ? '没有符合条件的资料' : '先为你的知识库添加一些资料' }}</h3><p>{{ liveDocuments.length ? '换一个关键词或状态筛选条件。' : '从一次收集开始，预览并选择值得保留的内容。' }}</p><button v-if="!liveDocuments.length" class="button secondary" @click="go('collect')">开始收集 <ArrowRight :size="15" /></button></div><div v-else class="document-table"><div class="document-table-head"><span>资料名称与来源</span><span>处理策略</span><span>状态</span><span>操作</span></div><article v-for="item in filteredDocuments" :key="item.id" class="document-row"><div class="document-name"><span class="file-icon"><FileText :size="21" /></span><div><button @click="preview('document', item)">{{ item.title }}</button><p>{{ domain(item.url) }} <span>·</span> {{ shortDate(item.created_at) }}</p><div v-if="item.topic_ids?.length" class="topic-tags"><span v-for="id in item.topic_ids" :key="id">{{ topicName(id) }}</span></div><p v-if="item.status === 'review'" class="document-review-note">解析已完成，需核验资料后开放检索。</p><p v-if="item.error" class="document-error">{{ item.error }}</p></div></div><div class="document-policy"><strong>{{ parserName(item.parser_id) }}</strong><small>{{ item.chunk_count ?? '—' }} 个片段</small></div><div><span class="status-tag" :class="statusClass(item.status)"><LoaderCircle v-if="['queued', 'importing', 'indexing', 'deleting'].includes(item.status)" class="spin" :size="12" />{{ statusLabel(item.status) }}</span></div><div class="document-actions"><button v-if="item.status === 'review'" class="icon-button review-action" title="补充信息并重新核验" :aria-label="`重新核验 ${item.title}`" @click="openReview(item)"><ShieldCheck :size="16" /></button><button class="icon-button" title="编辑关联主题" :aria-label="`编辑 ${item.title} 的主题`" @click="openEditor('document', item)"><FolderTree :size="16" /></button><button v-if="['failed', 'uncertain', 'delete_failed'].includes(item.status)" class="icon-button" :disabled="documentBusy.has(item.id)" title="重试处理" aria-label="重试处理" @click="retryDocument(item)"><RefreshCw :size="16" :class="{ spin: documentBusy.has(item.id) }" /></button><button class="icon-button" title="预览正文" aria-label="预览正文" @click="preview('document', item)"><BookOpen :size="16" /></button><button class="icon-button delete-action" title="删除资料" aria-label="删除资料" :disabled="item.status === 'deleting'" @click="deleteTarget = item"><Trash2 :size="16" /></button></div></article></div><div class="library-footer"><ShieldCheck :size="14" /><span>仅“可用于问答”的资料参与检索。删除操作会同步知识库索引。</span><span class="document-total">共 {{ filteredDocuments.length }} 份资料</span></div></section>
      </main>

      <main v-else-if="page === 'topics'" class="page-content topics-page">
        <div class="page-heading"><div><div class="eyebrow">ORGANIZE BY TOPIC</div><h1>把研究方向，整理成体系<span class="heading-dot">.</span></h1><p>主题可以关联多份资料，也可以分成子主题，让收集和问答范围更清楚。</p></div><button class="button primary" @click="openTopicCreate"><Plus :size="16" />新建主题</button></div>
        <div v-if="!topics.length" class="empty-state card"><div class="empty-art"><span></span><FolderTree :size="34" /></div><h3>创建你的第一个研究主题</h3><p>例如“人工智能”，再建立“RAG”和“智能体”等子主题。
收集时选择主题，问答时可以按主题限定范围。</p><button class="button secondary" @click="openTopicCreate"><Plus :size="15" />创建主题</button></div>
        <div v-else class="topic-grid"><article v-for="topic in topics" :key="topic.id" class="topic-card card"><div class="topic-card-heading"><span class="topic-card-icon"><FolderTree :size="20" /></span><span v-if="topic.parent_id" class="status-tag neutral">子主题</span><span v-else class="status-tag success">一级主题</span></div><p v-if="topic.parent_id" class="topic-parent">{{ topicPath(topic).split(' / ').slice(0, -1).join(' / ') }}</p><h2>{{ topic.name }}</h2><div class="topic-aliases"><span v-for="alias in topic.aliases" :key="alias">{{ alias }}</span><span v-if="!topic.aliases?.length" class="no-alias">未设置别名</span></div><div class="topic-card-footer"><span>{{ liveDocuments.filter(item => item.topic_ids?.includes(topic.id)).length }} 份关联资料</span><button class="text-link" @click="libraryTopic = topic.id; go('library')">查看资料 <ArrowRight :size="13" /></button></div></article></div>
      </main>

      <main v-else-if="page === 'chat'" class="chat-page">
        <aside class="conversation-sidebar"><div class="conversation-title"><h2>知识问答</h2><MessageSquare :size="17" /></div><button class="button new-chat-button" :disabled="sending" @click="newConversation"><Plus :size="17" />开启新对话</button><div class="nav-label">最近对话</div><div v-if="!conversations.length" class="conversation-empty">从一个好问题开始。</div><button v-for="item in conversations" :key="item.id" class="conversation-item" :class="{ active: conversationId === item.id }" :disabled="sending" @click="loadConversation(item.id)"><MessageSquare :size="15" /><span>{{ item.title }}</span></button><div class="chat-scope"><span class="scope-dot"></span><div><strong>当前知识范围</strong><p>{{ config?.counts.ready ?? readyCount }} 份已完成索引的资料</p></div><button class="icon-button" aria-label="查看知识库" @click="go('library')"><ChevronRight :size="15" /></button></div></aside>
        <section class="chat-main"><div class="chat-topline"><span><span class="scope-dot"></span>基于你的知识库回答</span><span><ShieldCheck :size="14" />来源可追溯</span></div><div class="chat-mobile-actions"><select :value="conversationId || ''" :disabled="sending" aria-label="选择历史对话" @change="($event.target as HTMLSelectElement).value ? loadConversation(($event.target as HTMLSelectElement).value) : newConversation()"><option value="">新对话</option><option v-for="item in conversations" :key="item.id" :value="item.id">{{ item.title }}</option></select><button :disabled="sending" @click="newConversation"><Plus :size="14" />新对话</button></div><div ref="messagesEl" class="messages-scroll"><div v-if="loadingConversation" class="empty-state"><LoaderCircle class="spin" :size="26" /><p>正在读取对话</p></div><div v-else-if="!messages.length" class="chat-welcome"><span class="chat-symbol"><Layers3 :size="34" :stroke-width="1.5" /></span><div class="eyebrow">ASK WITH CONFIDENCE</div><h1>让收藏的知识，<br />回应你的好奇。</h1><p>提出问题，我们会从已入库的资料中寻找依据，<br />并附上可查看的引用来源。</p><div class="question-suggestions"><button @click="useQuestion(demo ? '什么是 RAG？为什么需要检索增强生成？' : '请总结知识库资料中的核心观点。')"><BookOpen :size="18" /><span>梳理核心观点<small>从已有资料中提炼重点</small></span><ArrowRight :size="16" /></button><button @click="useQuestion(demo ? 'RAG 文档切分如何保留上下文？' : '这些资料中有哪些可落地的实践建议？请给出依据。')"><Sparkles :size="18" /><span>寻找实践建议<small>把知识转化为可行的思路</small></span><ArrowRight :size="16" /></button></div></div><div v-else class="message-list"><article v-for="(item, index) in messages" :key="item.id" class="chat-message" :class="item.role"><div class="message-avatar"><Layers3 v-if="item.role === 'assistant'" :size="18" /><span v-else>我</span></div><div class="message-body"><div class="message-author">{{ item.role === 'assistant' ? '知域' : '你' }}<small v-if="item.role === 'assistant'">知识库助手</small></div><div v-if="!item.content && sending && index === messages.length - 1" class="answer-pending"><LoaderCircle class="spin" :size="16" /><span>{{ answerStatus || '正在生成回答…' }}</span></div><div v-else class="message-content">{{ item.content }}</div><div v-if="item.sources?.length" class="sources-block"><div class="sources-label"><BookOpen :size="13" />引用来源 <span>{{ item.sources.length }}</span></div><div class="source-cards"><button v-for="(source, sourceIndex) in item.sources" :key="`${source.id}-${sourceIndex}`" class="source-card" :class="{ withdrawn: source.available === false }" @click="previewSource(source)"><span class="source-number">{{ sourceIndex + 1 }}</span><span><strong>{{ source.title }}</strong><small>{{ source.available === false ? '已移出知识库 · 历史证据' : `${domain(source.url)} · 查看证据片段` }}</small></span><ChevronRight :size="14" /></button></div></div></div></article></div></div><div class="composer-area"><ScopeSelector v-model:scope="chatScope" v-model:topic-ids="chatTopicIds" v-model:document-ids="chatDocumentIds" :topics="topics" :documents="liveDocuments" :disabled="sending || loadingConversation" /><form class="composer" @submit.prevent="sendQuestion"><textarea ref="composerEl" v-model="question" :disabled="sending || loadingConversation" maxlength="3000" rows="2" placeholder="向你的知识库提问…" aria-label="向知识库提问" @keydown="composerKey"></textarea><div class="composer-bottom"><span><Database :size="13" />{{ scopeSummary }}<small v-if="demo">· 演示资料</small></span><button class="send-button" type="submit" :disabled="!question.trim() || !canAsk" aria-label="发送问题"><LoaderCircle v-if="sending" class="spin" :size="18" /><ArrowUp v-else :size="20" /></button></div></form><p class="composer-hint">资料不足时会明确说明。请结合引用核对答案。<span>Enter 发送 · Shift + Enter 换行</span></p></div></section>
      </main>

      <main v-else class="page-content settings-page"><div class="page-heading"><div><div class="eyebrow">WORKSPACE SETTINGS</div><h1>让每个环节，连接就绪<span class="heading-dot">.</span></h1><p>查看服务状态与运行模式。密钥在后端环境配置，页面只显示连接状态。</p></div><button class="button secondary" @click="reconnect"><RefreshCw :size="16" />刷新状态</button></div><section class="settings-overview card"><span class="settings-mode-icon"><Settings2 :size="25" /></span><div><h2>{{ config ? (demo ? '当前使用演示模式' : '当前使用真实服务') : '尚未连接后端' }}</h2><p>{{ demo ? '搜索、资料与回答均由后端示例数据驱动，不会请求外部网站或真实知识库。' : '收集与问答会通过已配置的外部服务执行。' }}</p></div><span class="status-tag" :class="connected ? 'success' : 'danger'">{{ connected ? '后端已连接' : '连接失败' }}</span></section><div class="settings-columns"><section class="card service-panel"><div class="section-label"><Layers3 :size="17" /><h2>服务连接</h2></div><div v-for="service in configRows" :key="service.name" class="service-row"><div><strong>{{ service.name }}</strong><p>{{ service.detail }}</p><code>{{ service.key }}</code></div><span class="status-tag" :class="demo ? 'neutral' : service.active ? 'success' : 'warning'">{{ demo ? '演示替代' : service.active ? '已配置' : '待配置' }}</span></div><div class="service-row"><div><strong>后台任务进程</strong><p>处理收集、文档索引与删除同步</p><code>{{ config?.worker.last_seen ? `最近心跳 ${shortDate(config.worker.last_seen)}` : '尚无心跳记录' }}</code></div><span class="status-tag" :class="config?.worker.online ? 'success' : 'warning'">{{ config?.worker.online ? '运行中' : '未连接' }}</span></div></section><section class="settings-guide card"><h2>连接真实服务</h2><p>在项目的后端环境文件中填写配置，重启服务后刷新此页面。</p><ol><li><strong>切换运行模式</strong><span>将 APP_MODE 设置为 live。</span></li><li><strong>配置搜索与模型</strong><span>填写搜索服务、语言模型的密钥和模型名称。</span></li><li><strong>连接 RAGFlow</strong><span>填写知识库地址、ID 和 API Key。系统检索 RAGFlow 片段后，通过已配置模型生成回答。</span></li><li><strong>启动后台任务进程</strong><span>确保 worker 在线，再执行完整收集与入库流程。</span></li></ol><div v-if="config?.missing_config.length" class="missing-config"><strong>后端报告的缺失配置</strong><code v-for="item in config.missing_config" :key="item">{{ item }}</code></div><div class="settings-note"><ShieldCheck :size="17" /><p>密钥不经过浏览器存储。完整运行说明和配置字段以项目 README 与 .env.example 为准。</p></div></section></div></main>
      <footer v-if="page !== 'chat'" class="page-footer"><span>知域 · 让知识有迹可循</span><span>COLLECT THOUGHTFULLY. ANSWER WITH SOURCES.</span></footer>
    </div>

    <div v-if="drawer" class="drawer-overlay" @click.self="closeDrawer"><section class="detail-drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title"><header><div><span class="eyebrow">{{ drawer.kind }}</span><h2 id="drawer-title">{{ drawer.title }}</h2></div><button class="icon-button" aria-label="关闭预览" @click="closeDrawer"><X :size="21" /></button></header><div class="drawer-source"><span>{{ domain(drawer.url) }}</span><a v-if="safeUrl(drawer.url)" :href="safeUrl(drawer.url)" target="_blank" rel="noopener noreferrer">打开原文 <ExternalLink :size="14" /></a></div><div v-if="drawer.canShowChunks || drawer.hasFile" class="drawer-view-tabs"><button :class="{ active: drawer.view === 'content' }" :disabled="drawer.loading" @click="drawer.view = 'content'"><FileText :size="14" />完整正文</button><button v-if="drawer.hasFile" :class="{ active: drawer.view === 'file' }" :disabled="drawer.loading" @click="showOriginalFile"><FileText :size="14" />{{ drawer.fileMime === 'application/pdf' ? '原始 PDF' : '原始文件' }}</button><button v-if="drawer.canShowChunks" :class="{ active: drawer.view === 'chunks' }" :disabled="drawer.loading" @click="showChunks"><Layers3 :size="14" />查看切片</button></div><div v-if="drawer.loading" class="drawer-loading"><LoaderCircle class="spin" :size="28" /><p>{{ drawer.view === 'chunks' ? '正在读取文档切片…' : drawer.view === 'file' ? '正在读取原始文件…' : '正在读取正文…' }}</p></div><div v-else-if="drawer.view === 'file'" class="drawer-file"><div v-if="drawer.fileError" class="chunk-error"><CircleAlert :size="18" /><p>{{ drawer.fileError }}</p><button class="button secondary" @click="showOriginalFile">重新读取</button></div><template v-else-if="drawer.fileUrl"><div class="file-preview-toolbar"><span>{{ drawer.fileName || '原始文件' }}</span><a :href="drawer.fileUrl" :download="drawer.fileName || 'original-file'" class="text-link"><Download :size="13" />下载原文件</a></div><iframe v-if="drawer.fileMime === 'application/pdf'" :src="drawer.fileUrl" title="原始 PDF 预览" class="pdf-preview"></iframe><div v-else class="empty-state"><FileText :size="30" /><h3>原文件已获取</h3><p>此格式暂不支持内嵌预览，可以下载后打开。</p></div></template></div><div v-else-if="drawer.view === 'chunks'" class="drawer-chunks"><div v-if="drawer.chunkError" class="chunk-error"><CircleAlert :size="18" /><p>{{ drawer.chunkError }}</p><button class="button secondary" @click="showChunks">重新读取</button></div><template v-else><div class="chunks-description"><strong>{{ drawer.chunkEngine === 'demo' ? '本地演示段落' : 'RAGFlow 实际文档片段' }}</strong><p>{{ drawer.chunkEngine === 'demo' ? '以下段落用于演示预览，不代表 RAGFlow 的实际切分结果。' : '以下内容从 RAGFlow 索引读取，可用于检查句子、条件和上下文是否完整。' }}</p><span>共 {{ drawer.chunkTotal ?? 0 }} 个片段，当前显示 {{ drawer.chunks?.length ?? 0 }} 个（最多 50 个）</span></div><article v-for="chunk in drawer.chunks" :key="chunk.position" class="chunk-card"><header><span>片段 {{ chunk.position }}</span><span class="status-tag" :class="chunk.enabled ? 'success' : 'neutral'">{{ chunk.enabled ? '已启用' : '已停用' }}</span></header><div>{{ chunk.content }}</div></article><p v-if="!drawer.chunks?.length" class="chunks-empty">没有读取到有效片段。</p></template></div><div v-else class="drawer-content">{{ drawer.content || '暂无正文内容。' }}</div></section></div>
    <div v-if="topicCreateOpen" class="modal-overlay" @click.self="!creatingTopic && (topicCreateOpen = false)"><form class="metadata-dialog card" role="dialog" aria-modal="true" aria-labelledby="topic-dialog-title" @submit.prevent="createTopic"><header><div><span class="eyebrow">NEW TOPIC</span><h2 id="topic-dialog-title">创建研究主题</h2></div><button type="button" class="icon-button" aria-label="关闭主题创建" :disabled="creatingTopic" @click="topicCreateOpen = false"><X :size="19" /></button></header><label class="modal-field"><span>主题名称</span><input v-model="newTopicDraft.name" required maxlength="80" placeholder="例如：检索增强生成" /></label><label class="modal-field"><span>父主题 <small>选填</small></span><select v-model="newTopicDraft.parent_id"><option value="">无，创建一级主题</option><option v-for="topic in topics" :key="topic.id" :value="topic.id">{{ topicPath(topic) }}</option></select></label><label class="modal-field"><span>别名 <small>选填，最多 12 个，用逗号分隔</small></span><input v-model="newTopicDraft.aliases" maxlength="500" placeholder="例如：RAG，检索增强" /></label><p v-if="error" class="modal-inline-error" role="alert">{{ error }}</p><div class="dialog-actions"><button type="button" class="button secondary" :disabled="creatingTopic" @click="topicCreateOpen = false">取消</button><button class="button primary" type="submit" :disabled="creatingTopic || !newTopicDraft.name.trim()"><LoaderCircle v-if="creatingTopic" class="spin" :size="15" />创建主题</button></div></form></div>
    <div v-if="editorTarget" class="modal-overlay" @click.self="!savingMetadata && (editorTarget = null)"><form class="metadata-dialog card" role="dialog" aria-modal="true" aria-labelledby="metadata-dialog-title" @submit.prevent="saveMetadata"><header><div><span class="eyebrow">DOCUMENT DETAILS</span><h2 id="metadata-dialog-title">{{ editorTarget.kind === 'material' ? '修正资料信息' : '编辑关联主题' }}</h2></div><button type="button" class="icon-button" aria-label="关闭资料编辑" :disabled="savingMetadata" @click="editorTarget = null"><X :size="19" /></button></header><p class="editing-title">{{ editorTarget.item.title }}</p><template v-if="editorTarget.kind === 'material'"><label class="modal-field"><span>资料类型</span><select v-model="editorDraft.content_type"><option v-for="type in materialTypes" :key="type" :value="type">{{ typeName(type) }}</option></select></label><label class="modal-field"><span>解析方式</span><select v-model="editorDraft.parser_id" @change="editorDraft.qa_confirmed = false"><option v-for="parser in availableParsers" :key="parser.value" :value="parser.value">{{ parser.label }}</option></select><small>可用解析方式已按原文件格式筛选。网页 Markdown 默认使用通用文档。</small><small v-if="editorDraft.parser_id === 'qa'" class="qa-format-note">问答对解析要求规范的问题与答案格式。普通 FAQ 建议先用通用文档，后端会校验格式。</small></label><label v-if="editorDraft.parser_id === 'qa'" class="qa-confirmation"><input v-model="editorDraft.qa_confirmed" type="checkbox" /><span>已核对：Markdown 每个问题为标题，其后为答案</span></label></template><div class="modal-field"><span>关联主题 <small>可多选</small></span><TopicPicker v-model="editorDraft.topic_ids" :topics="topics" :disabled="savingMetadata" /></div><p v-if="error" class="modal-inline-error" role="alert">{{ error }}</p><div class="dialog-actions"><button type="button" class="button secondary" :disabled="savingMetadata" @click="editorTarget = null">取消</button><button class="button primary" type="submit" :disabled="savingMetadata || (editorTarget.kind === 'material' && editorDraft.parser_id === 'qa' && !editorDraft.qa_confirmed)"><LoaderCircle v-if="savingMetadata" class="spin" :size="15" />保存修改</button></div></form></div>
    <div v-if="reviewTarget" class="modal-overlay" @click.self="!reviewing && (reviewTarget = null)"><form class="metadata-dialog card" role="dialog" aria-modal="true" aria-labelledby="review-dialog-title" @submit.prevent="submitReview"><header><div><span class="eyebrow">VERIFY DOCUMENT</span><h2 id="review-dialog-title">补充信息并重新核验</h2></div><button type="button" class="icon-button" aria-label="关闭核验表单" :disabled="reviewing" @click="reviewTarget = null"><X :size="19" /></button></header><p class="editing-title">{{ reviewTarget.title }}</p><p class="review-instructions">请先查看正文或原文件，再补充确认的信息。字段可以留空，系统仍会重新检查；提交不会直接将资料设为可用。</p><p v-if="reviewTarget.error" class="review-current-error">当前原因：{{ reviewTarget.error }}</p><label class="modal-field"><span>确认资料类型 <small>选填</small></span><select v-model="reviewDraft.content_type"><option value="">保持现有类型，重新核验</option><option v-for="type in materialTypes" :key="type" :value="type">{{ typeName(type) }}</option></select></label><label class="modal-field"><span>原文发布日期 <small>选填</small></span><input v-model="reviewDraft.published_at" type="date" /><small>只填写原文能够确认的日期，未知时请留空。</small></label><p v-if="error" class="modal-inline-error" role="alert">{{ error }}</p><div class="dialog-actions"><button type="button" class="button secondary" :disabled="reviewing" @click="reviewTarget = null">取消</button><button class="button primary" type="submit" :disabled="reviewing"><LoaderCircle v-if="reviewing" class="spin" :size="15" />提交并重新核验</button></div></form></div>
    <div v-if="deleteTarget" class="modal-overlay" @click.self="!deleting && (deleteTarget = null)"><section class="confirm-dialog" role="alertdialog" aria-modal="true" aria-labelledby="delete-title"><span class="delete-symbol"><Trash2 :size="25" /></span><h2 id="delete-title">删除这份资料？</h2><p>“{{ deleteTarget.title }}”将从知识库中移除，并同步删除检索索引。完成后将不再用于回答。</p><div class="dialog-actions"><button class="button secondary" :disabled="deleting" @click="deleteTarget = null">保留资料</button><button class="button danger-button" :disabled="deleting" @click="confirmDelete"><LoaderCircle v-if="deleting" class="spin" :size="16" />{{ deleting ? '正在提交' : '确认删除' }}</button></div></section></div>
  </div>
</template>
