import { computed, ref, reactive, type Ref } from 'vue'
import { request } from './api.ts'
import type { useOperations } from './operations.ts'
import type { useJobs } from './useJobs.ts'
import type { Document, Material, Topic, Job } from './types'

export function useDocumentActions(
  ops: ReturnType<typeof useOperations>, tracker: ReturnType<typeof useJobs>, signal: AbortSignal,
  error: Ref<string>, showError: (reason: unknown) => void, announce: (text: string) => void,
  refreshCatalog: () => Promise<void>, refreshDocuments: () => Promise<void>,
) {
  const { trackJob, followJob } = tracker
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
  const deleteTarget = ref<Document | null>(null)
  const deleting = ref(false)
  const reviewTarget = ref<Document | null>(null)
  const reviewDraft = reactive({ content_type: '', published_at: '' })
  const reviewing = ref(false)
  const documentBusy = ref<Set<string>>(new Set())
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
  function openTopicCreate() { error.value = ''; newTopicDraft.name = ''; newTopicDraft.parent_id = ''; newTopicDraft.aliases = ''; topicCreateOpen.value = true }
  async function refreshTopics() { const result = await request<Topic[]>('/topics', { signal }); if (!signal.aborted) topics.value = result }
  async function createTopic() {
    if (!newTopicDraft.name.trim() || creatingTopic.value) return
    creatingTopic.value = true; error.value = ''
    try {
      const result = await request<Topic>('/topics', { method: 'POST', body: JSON.stringify({ name: newTopicDraft.name.trim(), parent_id: newTopicDraft.parent_id || null, aliases: newTopicDraft.aliases.split(/[,，、\n]/).map(item => item.trim()).filter(Boolean) }), signal })
      topics.value = [...topics.value.filter(item => item.id !== result.id), result]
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
        await request<Material>(`/materials/${encodeURIComponent(target.item.id)}`, { method: 'PATCH', body: JSON.stringify({ content_type: editorDraft.content_type, parser_id: editorDraft.parser_id, topic_ids: editorDraft.topic_ids, ...(editorDraft.parser_id === 'qa' ? { qa_confirmed: editorDraft.qa_confirmed } : {}) }), signal })
        await refreshCatalog()
        announce('已更新资料类型、解析方式和主题。入库前请核对正文或原文件。')
      } else {
        await request<Document>(`/documents/${encodeURIComponent(target.item.id)}/topics`, { method: 'PATCH', body: JSON.stringify({ topic_ids: editorDraft.topic_ids }), signal })
        await refreshDocuments()
        announce('文档的主题关系已更新。')
      }
      editorTarget.value = null
    } catch (reason) { showError(reason) } finally { savingMetadata.value = false }
  }
  async function retryDocument(item: Document) {
    if (documentBusy.value.has(item.id)) return
    documentBusy.value = new Set([...documentBusy.value, item.id]); error.value = ''
    try {
      const result = await ops.request<{ job: Job }>(`/documents/${encodeURIComponent(item.id)}/retry`, { method: 'POST', signal })
      trackJob(result.job)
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
      const result = await ops.request<{ job_id: string; document_id: string }>(`/documents/${encodeURIComponent(reviewTarget.value.id)}/review`, { method: 'POST', body: JSON.stringify(body), signal })
      followJob(result.job_id)
      reviewTarget.value = null; announce('已提交补充信息，系统将重新核验。只有通过核验的文档才会参与问答。'); await refreshDocuments()
    } catch (reason) { showError(reason) } finally { reviewing.value = false }
  }
  async function confirmDelete() {
    if (!deleteTarget.value || deleting.value) return
    deleting.value = true; error.value = ''
    try {
      const result = await ops.request<{ job: Job }>(`/documents/${encodeURIComponent(deleteTarget.value.id)}`, { method: 'DELETE', signal })
      trackJob(result.job); deleteTarget.value = null
      announce('删除任务已提交，正在同步知识库。'); await refreshDocuments()
    } catch (reason) { showError(reason) }
    finally { deleting.value = false }
  }
  return {
    topics, topicCreateOpen, creatingTopic, newTopicDraft, createTopic, topicPath, parserName,
    openTopicCreate, refreshTopics, editorTarget, editorDraft, savingMetadata, materialTypes, availableParsers,
    openEditor, saveMetadata, deleteTarget, deleting, confirmDelete, reviewTarget, reviewDraft, reviewing,
    submitReview, openReview, documentBusy, retryDocument,
  }
}
