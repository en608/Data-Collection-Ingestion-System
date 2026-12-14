import { computed, nextTick, ref, type Ref } from 'vue'
import { request } from './api.ts'
import type { useOperations } from './operations.ts'
import type { Conversation, Message, Source } from './types'

export function useConversation(
  ops: ReturnType<typeof useOperations>, connected: Ref<boolean>, error: Ref<string>,
  showError: (reason: unknown) => void, signal: AbortSignal,
) {
  const conversations = ref<Conversation[]>([])
  const conversationId = ref<string | null>(null)
  const messages = ref<Message[]>([])
  const loadingConversation = ref(false)
  const question = ref('')
  const sending = ref(false)
  const answerStatus = ref('')
  const messagesEl = ref<HTMLElement | null>(null)
  const composerEl = ref<HTMLTextAreaElement | null>(null)
  const canAsk = computed(() => connected.value && !sending.value && !loadingConversation.value)
  let chatController: AbortController | null = null
  let conversationController: AbortController | null = null
  let generation = 0
  signal.addEventListener('abort', () => {
    chatController?.abort()
    conversationController?.abort()
  }, { once: true })

  async function refreshConversations() {
    const current = ++generation
    const result = await request<Conversation[]>('/conversations', { signal })
    if (current === generation && !signal.aborted) conversations.value = result
  }
  function clearConversation() {
    conversationController?.abort()
    loadingConversation.value = false
    conversationId.value = null
    messages.value = []
    question.value = ''
    void nextTick(() => composerEl.value?.focus())
  }
  async function loadConversation(id: string) {
    if (sending.value) return
    conversationController?.abort(); conversationController = new AbortController()
    const thisController = conversationController
    loadingConversation.value = true; error.value = ''
    try {
      const result = await request<{ conversation: Conversation; messages: Message[] }>(`/conversations/${encodeURIComponent(id)}`, { signal: thisController.signal })
      if (thisController.signal.aborted) return
      conversationId.value = id
      messages.value = result.messages
      await scrollChat()
      return !thisController.signal.aborted
    } catch (reason) { if (!thisController.signal.aborted) showError(reason) }
    finally { if (conversationController === thisController) loadingConversation.value = false }
  }
  async function refreshCurrentMessages() {
    const id = conversationId.value
    if (!id) return
    const lastMessage = messages.value.at(-1)?.id
    const result = await request<{messages:Message[]}>(`/conversations/${encodeURIComponent(id)}`,{signal})
    if (conversationId.value === id && !sending.value && messages.value.at(-1)?.id === lastMessage) messages.value = result.messages
  }
  async function ensureConversation(title: string) {
    if (conversationId.value) return
    const result = await ops.request<Conversation>('/conversations', {method:'POST',signal,body:JSON.stringify({title:title.slice(0,80)})})
    generation++
    conversationId.value = result.id
    conversations.value = [result,...conversations.value.filter(item => item.id !== result.id)]
  }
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
      await ops.streamChat({ conversation_id: conversationId.value, question: text, scope: 'all', topic_ids: [], document_ids: [] }, ({ event, data }) => {
        const message = messages.value.find(item => item.id === localId)
        if (event === 'meta' && typeof data.conversation_id === 'string') conversationId.value = data.conversation_id
        if (event === 'status') answerStatus.value = String(data.message || '')
        if (event === 'delta' && message) message.content += String(data.text || '')
        if (event === 'sources' && message && Array.isArray(data.sources)) message.sources = data.sources as Source[]
        if (event === 'error' && data.answer_status === 'error' && message) {
          // streamChat also throws the detailed error for the existing alert.
          message.answer_status = 'error'
          message.content = '问答服务暂不可用，请稍后重试。'
          message.sources = []
        }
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
  return {
    conversations, conversationId, messages, loadingConversation, question, sending, answerStatus, messagesEl, composerEl,
    refreshConversations, refreshCurrentMessages, clearConversation, loadConversation, ensureConversation, scrollChat, sendQuestion,
  }
}
