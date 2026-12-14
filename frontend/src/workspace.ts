import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ApiError, errorMessage } from './api.ts'
import { parseCollectionIntent } from './collectionIntent.ts'
import { useOperations } from './operations.ts'
import { useServiceStatus } from './useServiceStatus.ts'
import { useJobs } from './useJobs.ts'
import { useMaterials, useDocuments } from './useCatalog.ts'
import { usePreview } from './usePreview.ts'
import { useDocumentActions } from './useDocumentActions.ts'
import { useConversation } from './useConversation.ts'
import { useDrafts, type CollectionTurn } from './useDrafts.ts'
import type { ChatScope, CollectionInput, Job } from './types'

type Page = 'chat' | 'materials' | 'library' | 'topics' | 'settings'

export function useWorkspace() {
  const pageFromHash = (): Page => {
    const hash = location.hash.slice(1)
    return ['materials', 'library', 'topics', 'chat', 'settings'].includes(hash) ? hash as Page : 'chat'
  }
  const page = ref<Page>(pageFromHash())
  const mobileMenu = ref(false)
  const initialLoading = ref(true)
  const error = ref('')
  const notice = ref('')
  const submitting = ref(false)
  const importing = ref(false)
  const chatScope = ref<ChatScope>('all')
  const chatTopicIds = ref<string[]>([])
  const chatDocumentIds = ref<string[]>([])
  const lifeController = new AbortController()
  let pollTimer: ReturnType<typeof setTimeout> | undefined
  let alive = true
  const signal = lifeController.signal
  const service = useServiceStatus(signal)
  const { config, connected, refreshConfig, maxResults, collectionSetupMessage } = service
  const ops = useOperations(() => config.value?.knowledge_space?.id || 'default')
  let pollingPaused = false
  let connecting = false
  let restoring = false
  const tracker = useJobs(signal, reportJobError)
  const { jobs, trackJob, retrying } = tracker
  const chat = useConversation(ops, connected, error, showError, signal)
  const { conversationId, messages, question, loadingConversation, sending, scrollChat, ensureConversation, sendQuestion } = chat
  const drafts = useDrafts(config, conversationId, submitting, jobs)
  const { form, flowEntries, draftTurn, persistFlows, restoreFlows, editDraft, cancelDraft } = drafts
  const previews = usePreview(signal)
  const { drawer, closeDrawer } = previews
  function resetListScroll() { closeDrawer(); void resetPageScroll(page.value) }
  const context = { signal, report: showError, resetScroll: resetListScroll }
  const materials = useMaterials({ ...context, active: () => page.value === 'materials' }, announce)
  const { selected, materialJob, refreshCatalog } = materials
  const libraryOpen = () => page.value === 'library' || page.value === 'topics'
  const library = useDocuments({ ...context, active: libraryOpen })
  const actions = useDocumentActions(ops, tracker, signal, error, showError, announce, refreshCatalog, library.refreshDocuments)
  const { deleting, deleteTarget, reviewing, reviewTarget, topicCreateOpen, creatingTopic, editorTarget, savingMetadata } = actions
  const canCollect = computed(() => !collectionSetupMessage.value && !submitting.value)
  const chatTool = ref<'materials' | 'library' | null>(null)
  const interpreting = ref(false)
  let loadedChat = false
  let recoveredId: string | undefined

  async function resetPageScroll(next: Page) {
    await nextTick()
    if (!alive || page.value !== next) return
    if (next === 'chat') await scrollChat()
    else {
      const body = document.querySelector<HTMLElement>('.workspace-body')
      if (body) body.scrollTop = 0
    }
  }
  async function loadConversation(id: string) {
    persistFlows()
    if (await chat.loadConversation(id)) {
      restoreFlows(id)
      chatTool.value = null
      await scrollChat()
    }
  }
  function newConversation() {
    if (sending.value || interpreting.value || submitting.value) return
    persistFlows()
    chat.clearConversation()
    flowEntries.value = []
    chatTool.value = null
    chatScope.value = 'all'
    chatTopicIds.value = []
    chatDocumentIds.value = []
    selected.value = new Set()
    page.value = 'chat'
    location.hash = 'chat'
    error.value = ''
    recoveredId = undefined
  }
  async function restoreChat() {
    await Promise.all([tracker.restoreJobs(true), chat.refreshConversations()])
    if (!alive || page.value !== 'chat') return
    loadedChat = true
    if (sending.value || loadingConversation.value || interpreting.value) return
    if (conversationId.value) {
      drafts.syncConfirmedTurns()
      await chat.refreshCurrentMessages()
      return
    }
    let id = recoveredId
    recoveredId = undefined
    if (!id) {
      try { id = localStorage.getItem(drafts.lastConversationKey()) || undefined } catch { /* Optional browser storage. */ }
    }
    if (id && chat.conversations.value.some(row => row.id === id)) await loadConversation(id)
  }
  async function enterPage(next: Page, changed: boolean, reload = false) {
    if (changed) void resetPageScroll(next)
    if (restoring) return
    if (next === 'materials') return refreshCatalog()
    if (libraryOpen()) return library.refreshDocuments()
    if (next !== 'chat') return
    if (reload || (!loadedChat && !initialLoading.value)) await restoreChat()
    else if (conversationId.value && !sending.value) await chat.refreshCurrentMessages()
    if (changed) await resetPageScroll(next)
  }
  function go(next: Page) {
    const changed = page.value !== next
    closeDrawer()
    page.value = next
    location.hash = next
    mobileMenu.value = false
    error.value = ''
    notice.value = ''
    return enterPage(next, changed).catch(showError)
  }
  function hashChanged() {
    const next = pageFromHash()
    if (page.value === next) return
    closeDrawer()
    page.value = next
    mobileMenu.value = false
    void enterPage(next, true).catch(showError)
  }

  function showError(reason: unknown) {
    if (!alive || (reason instanceof DOMException && reason.name === 'AbortError')) return
    error.value = errorMessage(reason)
  }
  function reportJobError(reason: unknown) {
    const status = reason instanceof ApiError ? reason.status ?? 0 : 0
    if (!status || status === 408 || status === 429 || status >= 500) pollingPaused = true
    showError(reason)
  }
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
  function languageName(value: string) { return ({ zh: '中文', en: '英文', mixed: '中英混合', unknown: '语言待核验' } as Record<string, string>)[value] || value || '语言待核验' }
  function fileSize(value: number | null | undefined) { if (!value) return ''; return value < 1024 * 1024 ? `${Math.ceil(value / 1024)} KB` : `${(value / 1024 / 1024).toFixed(1)} MB` }

  async function startCollection() {
    const turn = draftTurn.value
    if (!turn || !validCollection.value || !canCollect.value) return
    error.value = ''
    notice.value = ''
    submitting.value = true
    try {
      const job = await ops.request<Job>('/collections', {
        method: 'POST', signal,
        body: JSON.stringify({ ...form, topic: form.topic.trim(), count: Number(form.count),
          conversation_id: conversationId.value, client_turn_id: turn.id }),
      })
      trackJob(job)
      turn.jobId = job.id
      persistFlows()
    } catch (reason) { showError(reason) }
    finally { submitting.value = false }
  }
  async function retryCollection(job: Job) {
    if (!tracker.terminal(job) || !job.step_summary?.retryable || retrying.value.has(job.id)) return
    retrying.value.add(job.id)
    error.value = ''
    try {
      trackJob(await ops.request<Job>('/collections/' + encodeURIComponent(job.id) + '/retry', { method: 'POST', signal }))
      announce('已提交重试，已完成的步骤会保留。')
    } catch (reason) { showError(reason) }
    finally { retrying.value.delete(job.id) }
  }
  function showCollectionJob(job: Pick<Job, 'id'>) {
    materials.clearMaterialFilters()
    materialJob.value = job.id
    return go('materials')
  }
  async function importSelected(confirmed = false) {
    if (importing.value || materials.catalogLoading.value || !connected.value) return
    error.value = ''
    importing.value = true
    try {
      const ids = await materials.verifySelection(confirmed === true)
      if (!ids.length || page.value !== 'materials' || signal.aborted) return
      const result = await ops.request<{ job: Job; document_ids: string[]; skipped: number }>('/imports', {
        method: 'POST', signal, body: JSON.stringify({ material_ids: ids }),
      })
      trackJob(result.job)
      selected.value = new Set([...selected.value].filter(id => !ids.includes(id)))
      announce(`已提交 ${Math.max(0, result.document_ids.length - result.skipped)} 份资料，正在后台处理${result.skipped ? `；${result.skipped} 份已存在，已跳过` : ''}。通过核验并完成索引后可用于问答。`)
      await refreshCatalog()
    } catch (reason) { showError(reason) }
    finally { importing.value = false }
  }

  function escapeKey(event: KeyboardEvent) {
    if (document.querySelector('dialog[open]')) return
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
    if (!alive || connecting) return
    if (pollingPaused || !connected.value) {
      if (service.due()) await connect(true)
      return
    }
    const completed = await tracker.pollJobs()
    if (!alive) return
    for (const job of completed) {
      if (job.status === 'failed') error.value = job.error || job.message || '后台处理失败，请查看任务详情。'
      else if (job.message) announce(job.message)
    }
    const updates: Promise<void>[] = []
    if (!pollingPaused && service.due()) updates.push(refreshConfig())
    if (page.value === 'materials' && completed.some(job => job.kind !== 'collection' || materialJob.value === 'all' || materialJob.value === job.id)) {
      updates.push(refreshCatalog())
    }
    if (libraryOpen() && completed.some(job => job.kind !== 'collection')) updates.push(library.refreshDocuments())
    await Promise.all(updates)
  }
  function schedulePoll() {
    if (alive) pollTimer = setTimeout(() => { void poll().catch(showError).finally(schedulePoll) }, 2500)
  }
  async function connect(automatic = false) {
    if (connecting) return
    connecting = true
    restoring = true
    error.value = ''
    try {
      await refreshConfig()
      if (!alive) return
      const receipts = await ops.recover()
      if (!alive) return
      for (const item of receipts) if (item.job) trackJob(item.job)
      const restored = receipts.reverse().find(item => item.conversation_id && ['chat', 'collection'].includes(item.action))
      if (restored && !conversationId.value) recoveredId = restored.conversation_id || undefined
      if (restored?.action === 'chat') {
        announce(restored.status === 'interrupted' ? '上次回答已中断，可在对话中重新提问。' : '已找回上次问答，请在对话中查看。')
      } else if (receipts.some(item => item.job_id)) announce('已找回上次提交的任务。')
      else if (!initialLoading.value) announce('服务连接已刷新。')
      pollingPaused = false
      await tracker.restoreJobs(false).catch(reportJobError)
      restoring = false
      if (alive && !(automatic && pollingPaused)) await enterPage(page.value, false, true)
    } catch (reason) { showError(reason) }
    finally { connecting = false; restoring = false }
  }

  onMounted(async () => {
    window.addEventListener('hashchange', hashChanged)
    window.addEventListener('keydown', escapeKey)
    await connect()
    initialLoading.value = false
    schedulePoll()
  })
  onBeforeUnmount(() => {
    alive = false
    clearTimeout(pollTimer)
    lifeController.abort()
    window.removeEventListener('hashchange', hashChanged)
    window.removeEventListener('keydown', escapeKey)
  })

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
  async function confirmCollection() { if (!draftTurn.value || submitting.value || !validCollection.value) return; draftTurn.value.params = {...form,topic_ids:[...form.topic_ids]}; persistFlows(); await startCollection(); await scrollChat() }
  function openChatTool(tool: 'materials' | 'library') {
    chatTool.value = null
    if (tool === 'materials') materials.clearMaterialFilters()
    return go(tool)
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
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
    event.preventDefault()
    return submitComposer()
  }
  function openConversation(id: string) { if (sending.value || interpreting.value || submitting.value) return; page.value = 'chat'; location.hash = 'chat'; mobileMenu.value = false; void loadConversation(id) }
  function jobForTurn(turn: CollectionTurn) { return jobs.value.find(job => job.id === turn.jobId) }

  return reactive({
    ...service, ...tracker, ...chat, ...drafts, ...previews, ...materials, ...library, ...actions,
    page, mobileMenu, initialLoading, error, notice, submitting, importing, go, hashChanged,
    showError, announce, shortDate, domain, safeUrl, typeName, statusLabel, statusClass, languageName, fileSize,
    loadConversation, openConversation, newConversation, chatScope, chatTopicIds, chatDocumentIds,
    startCollection, confirmCollection, retryCollection, showCollectionJob, importSelected, jobForTurn, canCollect,
    chatTool, interpreting, validCollection, chatTimeline, openChatTool, canSubmitComposer, composerBlockedReason,
    submitComposer, unifiedComposerKey, poll, reconnect: () => connect(),
  })
}
export type Workspace = ReturnType<typeof useWorkspace>
