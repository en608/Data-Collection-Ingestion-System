import { ref } from 'vue'
import { evidenceState } from './citations.ts'
import { errorMessage, request, requestFile } from './api.ts'
import type { Document, Material, Source } from './types'

interface Drawer {
  title: string; url: string; content: string; kind: string; loading: boolean
  documentId?: string; materialId?: string; canShowChunks?: boolean
  view?: 'content' | 'chunks' | 'file'; chunkEngine?: 'demo' | 'ragflow'; chunkTotal?: number
  chunks?: { position: number; content: string; enabled: boolean }[]; chunkError?: string
  hasFile?: boolean; fileName?: string; fileMime?: string; fileUrl?: string; fileError?: string
}
export function usePreview(signal: AbortSignal) {
  let previewController: AbortController | null = null
  const drawer = ref<Drawer | null>(null)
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
  function previewSource(source: Source) {
    clearFilePreview()
    previewController?.abort()
    const { kind, note } = evidenceState(source)
    const identity = [
      source.version_id && `入库版本  ${source.version_id}`,
      source.segment_id && `证据片段  ${source.segment_id}`,
    ].filter(Boolean).join('\n')
    const content = [note, source.excerpt, identity].filter(Boolean).join('\n\n')
    drawer.value = { title: source.title, url: source.url, kind, content, loading: false }
  }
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

  signal.addEventListener('abort', closeDrawer, { once: true })
  return { drawer, closeDrawer, showOriginalFile, showChunks, preview, previewSource }
}
