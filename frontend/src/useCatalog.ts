import { computed, ref, shallowRef, watch } from 'vue'
import { request } from './api.ts'
import type { MaterialPage, DocumentPage } from './catalog.generated'
import type { Material } from './types'

const PAGE_SIZE = 20
const MAX_SELECTION = 20

interface ListContext {
  active: () => boolean
  signal: AbortSignal
  report: (error: unknown) => void
  resetScroll: () => void
}

function usePage<T extends MaterialPage | DocumentPage>(path: string, context: ListContext, job?: () => string) {
  const query = ref('')
  const status = ref('all')
  const result = shallowRef<T>()
  const loading = ref(false)
  const failed = ref(false)
  const cursors = ref([''])
  const pageNumber = computed(() => cursors.value.length)
  const hasNext = computed(() => !!result.value?.next_cursor)
  const total = computed(() => result.value?.total ?? 0)
  let activeRequest: AbortController | undefined
  let timer: ReturnType<typeof setTimeout> | undefined

  function cancel() {
    clearTimeout(timer)
    activeRequest?.abort()
    loading.value = false
  }
  context.signal.addEventListener('abort', cancel, { once: true })

  async function load(history: string[], scroll: boolean) {
    cancel()
    if (!context.active() || context.signal.aborted) return
    const controller = activeRequest = new AbortController()
    loading.value = true
    failed.value = false
    const params = new URLSearchParams({ limit: String(PAGE_SIZE) })
    if (query.value.trim()) params.set('q', query.value.trim())
    if (status.value !== 'all') params.set('status', status.value)
    const task = job?.()
    if (task && task !== 'all') params.set('job_id', task)
    try {
      const cursor = history.at(-1)
      if (cursor) params.set('cursor', cursor)
      const response = await request<T>(path + '?' + params, { signal: controller.signal })
      if (controller.signal.aborted || !context.active()) return
      // A deletion or a status change can remove the last item on a page.
      if (!response.items.length && cursor) {
        const lastPage = Math.max(1, Math.ceil(response.total / PAGE_SIZE))
        await load(history.slice(0, Math.min(lastPage, history.length - 1)), true)
        return
      }
      cursors.value = history
      result.value = response
      if (scroll) context.resetScroll()
    } catch (reason) {
      if (!controller.signal.aborted && context.active()) {
        failed.value = true
        context.report(reason)
      }
    } finally {
      if (controller === activeRequest) loading.value = false
    }
  }

  function refresh() { return load(cursors.value, false) }
  function turn(direction: number) {
    if (loading.value) return
    if (direction < 0 && pageNumber.value > 1) return load(cursors.value.slice(0, -1), true)
    if (direction > 0 && result.value?.next_cursor) return load([...cursors.value, result.value.next_cursor], true)
  }
  watch([() => query.value.trim(), status, () => job?.()], ([text], [oldText]) => {
    cancel()
    cursors.value = ['']
    result.value = undefined
    failed.value = false
    if (context.active() && !context.signal.aborted) {
      context.resetScroll()
      loading.value = true
      timer = setTimeout(refresh, text === oldText ? 0 : 250)
    }
  }, { flush: 'sync' })
  watch(context.active, visible => { if (!visible) cancel() }, { flush: 'sync' })

  return { query, status, result, loading, failed, total, pageNumber, hasNext, refresh, turn }
}

export function useDocuments(context: ListContext) {
  const list = usePage<DocumentPage>('/v2/documents', context)
  const documents = computed(() => list.result.value?.items ?? [])
  return {
    documents,
    documentCount: computed(() => list.result.value?.counts.documents),
    latestImport: computed(() => list.result.value?.latest_import_at),
    libraryQuery: list.query, libraryStatus: list.status,
    documentsLoading: list.loading, documentsFailed: list.failed,
    documentsTotal: list.total, documentsPage: list.pageNumber, documentsNext: list.hasNext,
    refreshDocuments: list.refresh, turnDocuments: list.turn,
  }
}

export function eligible(item: Material) {
  return ['eligible', 'pending'].includes(item.quality_status) && (!item.document_id || item.can_reselect === true)
}

export function useMaterials(context: ListContext, announce: (message: string) => void) {
  const materialJob = ref('all')
  const list = usePage<MaterialPage>('/materials', context, () => materialJob.value)
  const rows = computed(() => list.result.value?.items ?? [])
  const selectedRows = shallowRef<Material[]>([])
  function select(ids: Set<string>) {
    const byId = new Map([...selectedRows.value, ...rows.value].map(item => [item.id, item]))
    const next = Array.from(ids, id => byId.get(id)).filter((item): item is Material =>
      !!item && eligible(item) && (materialJob.value === 'all' || item.job_id === materialJob.value))
    if (next.length > MAX_SELECTION) announce('一次最多选择 20 份资料入库，请分批提交。')
    selectedRows.value = next.slice(0, MAX_SELECTION)
  }
  const selected = computed({
    get: () => new Set(selectedRows.value.map(item => item.id)),
    set: select,
  })
  const hiddenCount = computed(() => selectedRows.value.filter(item => !rows.value.some(row => row.id === item.id)).length)
  watch(materialJob, () => { selectedRows.value = [] }, { flush: 'sync' })
  watch(rows, () => {
    if (!selectedRows.value.length || !rows.value.length) return
    const size = selected.value.size
    select(selected.value)
    if (size !== selected.value.size) announce('部分资料已不可入库，已从清单中移除。')
  }, { flush: 'sync' })

  function toggleMaterial(id: string) {
    const ids = new Set(selected.value)
    if (ids.has(id)) ids.delete(id)
    else ids.add(id)
    selected.value = ids
  }
  function clearMaterialFilters() {
    materialJob.value = 'all'
    list.query.value = ''
    list.status.value = 'all'
  }

  // Cross-page choices are snapshots. Reconcile them in one request, without
  // silently submitting a smaller set if a row has changed or expired.
  async function verifySelection(confirmed: boolean) {
    const chosen = selectedRows.value
    if (!context.active() || list.loading.value || list.failed.value || !chosen.length ||
      chosen.length > MAX_SELECTION || (hiddenCount.value && !confirmed)) return []
    const params = new URLSearchParams({ limit: String(MAX_SELECTION) })
    if (materialJob.value !== 'all') params.set('job_id', materialJob.value)
    for (const item of chosen) params.append('ids', item.id)
    const { items } = await request<MaterialPage>('/materials?' + params, { signal: context.signal })
    if (chosen !== selectedRows.value || !context.active() || context.signal.aborted ||
      list.loading.value || list.failed.value || (hiddenCount.value && !confirmed)) return []
    const byId = new Map(items.filter(eligible).map(row => [row.id, row]))
    const next = chosen.flatMap(item => byId.get(item.id) ?? [])
    if (next.length !== chosen.length || next.some((item, index) => {
      const prior = chosen[index]!
      return prior.job_id !== item.job_id || prior.content_hash !== item.content_hash ||
        prior.title !== item.title || prior.url !== item.url || prior.document_id !== item.document_id ||
        prior.quality_status !== item.quality_status || prior.parser_id !== item.parser_id || prior.content_type !== item.content_type
    })) {
      selectedRows.value = next
      announce('资料状态发生变化，尚未提交。请核对更新后的清单。')
      await list.refresh()
      return []
    }
    return chosen.map(item => item.id)
  }

  return {
    selected, selectedRows, hiddenCount, eligible, toggleMaterial, clearMaterialFilters, verifySelection,
    materialJob, materialQuery: list.query, materialStatus: list.status,
    materialCatalog: rows, catalogLoading: list.loading, catalogFailed: list.failed,
    catalogTotal: list.total, catalogPage: list.pageNumber, catalogNext: list.hasNext,
    refreshCatalog: list.refresh, turnCatalog: list.turn,
  }
}
