import { ApiError, request, streamChat } from './api.ts'
import type { ChatInput, Job, Message, StreamEvent } from './types'

interface Pending { key: string; action: string; fingerprint: string }
interface Receipt {
  action: string
  status: 'running' | 'interrupted' | 'error' | 'completed' | 'accepted'
  conversation_id?: string | null
  job_id?: string | null
  job?: Job | null
  message?: Message | null
}

function actionFor(path: string) {
  if (path === '/collections') return 'collection'
  if (path === '/imports') return 'import'
  if (path === '/conversations') return 'conversation'
  if (path.startsWith('/collections/')) return 'collection_retry'
  if (path.endsWith('/review')) return 'review'
  if (path.endsWith('/retry')) return 'retry'
  if (/^\/documents\/[^/]+$/.test(path)) return 'delete'
  return null
}

function uncertain(error: unknown) {
  return error instanceof TypeError || error instanceof SyntaxError ||
    (error instanceof ApiError && (error.status === undefined || error.status >= 500 || error.status === 408))
}

/** Persist only opaque keys and input hashes, scoped to one browser tab and space. */
export function useOperations(space: () => string) {
  const memory = new Map<string, Pending[]>()
  function read(bucket: string): Pending[] {
    if (memory.has(bucket)) return memory.get(bucket)!
    try {
      const stored = JSON.parse(sessionStorage.getItem(bucket) || '[]')
      if (Array.isArray(stored)) return stored.filter(p => p && typeof p.key === 'string' &&
        typeof p.action === 'string' && typeof p.fingerprint === 'string').slice(-40)
    } catch { /* Private browsing or disabled storage. */ }
    return []
  }
  function save(bucket: string, items: Pending[]) {
    const rows = items.slice(-40)
    memory.set(bucket, rows)
    try {
      if (rows.length) sessionStorage.setItem(bucket, JSON.stringify(rows))
      else sessionStorage.removeItem(bucket)
    } catch { /* The in-memory copy still covers a retry in this session. */ }
  }
  function forget(bucket: string, item: Pending) {
    save(bucket, read(bucket).filter(p => p.key !== item.key))
  }
  const storageKey = () => 'zhiyu:requests:v2:' + space()
  async function start(action: string, input: string) {
    const bucket = storageKey()
    const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(input))
    const fingerprint = Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, '0')).join('')
    const rows = read(bucket)
    const existing = rows.find(p => p.action === action && p.fingerprint === fingerprint)
    if (existing) return { bucket, item: existing }
    const item = { action, fingerprint, key: crypto.randomUUID() }
    save(bucket, [...rows, item])
    return { bucket, item }
  }
  function lookup(item: Pending, signal?: AbortSignal) {
    return request<Receipt>('/operations/' + encodeURIComponent(item.action) + '/' + encodeURIComponent(item.key), { signal })
  }

  async function submit<T>(path: string, options: RequestInit = {}): Promise<T> {
    const action = actionFor(path)
    if (!action || !['POST', 'DELETE'].includes(options.method || '')) return request<T>(path, options)
    const { bucket, item } = await start(action, JSON.stringify([path, options.method, options.body]))
    const send = () => request<T>(path, { ...options, headers: { ...options.headers, 'Idempotency-Key': item.key } })
    try {
      // Only an ambiguous transport failure warrants replay, always with the original key.
      const result = await send().catch(error => {
        if (options.signal?.aborted || !uncertain(error)) throw error
        return send()
      })
      forget(bucket, item)
      return result
    } catch (error) {
      if (!options.signal?.aborted && !uncertain(error)) forget(bucket, item)
      throw error
    }
  }

  async function sendChat(input: ChatInput, onEvent: (ev: StreamEvent) => void, signal: AbortSignal) {
    const { bucket, item } = await start('chat', JSON.stringify(input))
    let terminal = false
    const emit = (ev: StreamEvent) => {
      if (ev.event === 'done' || ev.event === 'error') terminal = true
      onEvent(ev)
    }
    try {
      await streamChat(input, emit, signal, item.key)
      terminal = true
    } catch (reason) {
      if (signal.aborted || terminal) throw reason
      if (!uncertain(reason) && !(reason instanceof ApiError && reason.status === 409 && reason.inProgress)) {
        terminal = true
        throw reason
      }
      // A streamed answer may already be committed. Never start a second generation.
      const receipt = await lookup(item, signal).catch(() => null)
      if (!receipt) throw reason
      if (receipt.conversation_id) emit({ event: 'meta', data: { conversation_id: receipt.conversation_id } })
      if (receipt.message) {
        emit({ event: 'done', data: { message: receipt.message } })
        return
      }
      if (receipt.status === 'interrupted') {
        terminal = true
        throw new ApiError('回答已中断，问题仍保存在对话中。请重新提问。')
      }
      throw new ApiError('回答正在处理，请稍后重新打开此对话查看结果。')
    } finally {
      if (terminal) forget(bucket, item)
    }
  }

  async function recover(): Promise<Receipt[]> {
    const bucket = storageKey()
    const receipts: Receipt[] = []
    for (const item of read(bucket)) {
      if (bucket !== storageKey()) return []
      try {
        const receipt = await lookup(item)
        receipts.push(receipt)
        if (receipt.status !== 'running') forget(bucket, item)
      } catch { /* Never submit an operation automatically on reload. */ }
    }
    return bucket === storageKey() ? receipts : []
  }
  return { request: submit, streamChat: sendChat, recover }
}
