import { computed, reactive, ref, watch, type Ref } from 'vue'
import type { Config, CollectionInput, Job } from './types'

export interface CollectionTurn {
  id: string; createdAt: string; request: string; params: CollectionInput
  warnings: string[]; jobId?: string; cancelled?: boolean
}

export function useDrafts(
  config: Ref<Config | null>, conversationId: Ref<string | null>, submitting: Ref<boolean>, jobs: Ref<Job[]>,
) {
  const form = reactive<CollectionInput>({ topic: '', count: 10, language: 'zh', purpose: '工程实践', time_range: 'all', material_type: 'all', topic_ids: [] })
  const flowEntries = ref<CollectionTurn[]>([])
  const draftTurn = computed(() => [...flowEntries.value].reverse().find(turn => !turn.jobId && !turn.cancelled))
  function lastConversationKey() { return flowKey('last-conversation') }
  watch(conversationId, id => { if(!config.value)return; try{ if(id)localStorage.setItem(lastConversationKey(),id);else localStorage.removeItem(lastConversationKey()) }catch{} },{flush:'sync'})
  function flowKey(id: string) {
    const space = config.value?.knowledge_space?.id || 'default'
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
    syncConfirmedTurns()
    if (draftTurn.value) Object.assign(form, draftTurn.value.params)
  }

  // Match the server receipt before offering a restored draft for confirmation.
  // A previously accepted job can survive a missing response or browser storage.
  function syncConfirmedTurns() {
    if (!conversationId.value) return
    let changed = false
    for (const job of jobs.value) {
      if (job.kind !== 'collection' || job.payload.conversation_id !== conversationId.value) continue
      const { client_turn_id: id, topic, count, language, time_range, purpose, material_type, topic_ids } = job.payload
      if (typeof id !== 'string' || !id || typeof topic !== 'string') continue
      const existing = flowEntries.value.find(turn => turn.id === id || turn.jobId === job.id)
      if (existing?.jobId === job.id) continue
      if (existing) {
        existing.jobId = job.id
        existing.cancelled = false
      } else {
        flowEntries.value.push({
          id, createdAt: job.created_at, request: '收集「' + topic + '」相关资料', warnings: [], jobId: job.id,
          params: {
            topic, count: Number(count), language: String(language || 'all'), time_range: String(time_range || 'all'),
            purpose: String(purpose || ''), material_type: String(material_type || 'all'),
            topic_ids: Array.isArray(topic_ids) ? topic_ids.filter(id => typeof id === 'string') : [],
          },
        })
      }
      changed = true
    }
    if (changed) {
      flowEntries.value.sort((a, b) => a.createdAt.localeCompare(b.createdAt))
      persistFlows()
    }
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

  return {
    form, flowEntries, draftTurn, lastConversationKey, flowKey, persistFlows,
    restoreFlows, syncConfirmedTurns, editDraft, cancelDraft,
  }
}
