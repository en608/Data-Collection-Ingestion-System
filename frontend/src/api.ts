import type { ChatInput, StreamEvent } from './types'

export class ApiError extends Error {
  readonly status?: number
  readonly inProgress: boolean
  constructor(message: string, status?: number, inProgress = false) {
    super(message)
    this.status = status
    this.inProgress = inProgress
  }
}

async function failure(response: Response): Promise<ApiError> {
  let message = `请求失败（${response.status}）`
  try {
    const body = await response.json()
    if (typeof body.detail === 'string') message = body.detail
    else if (Array.isArray(body.detail)) message = body.detail.map((item: { msg?: string }) => item.msg || '参数错误').join('；')
  } catch { /* Keep the HTTP status when the response is not JSON. */ }
  return new ApiError(message, response.status, response.headers.get('X-Operation-State') === 'running')
}

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api${path}`, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...options.headers },
  })
  if (!response.ok) throw await failure(response)
  return response.json() as Promise<T>
}

export function errorMessage(error: unknown): string {
  if (error instanceof TypeError) return '无法连接服务，请检查后端是否启动。'
  return error instanceof Error ? error.message : '操作失败，请稍后重试。'
}

export async function requestFile(path: string, signal: AbortSignal): Promise<Blob> {
  const response = await fetch(`/api${path}`, { signal, credentials: 'same-origin' })
  if (!response.ok) throw await failure(response)
  return response.blob()
}

export async function streamChat(
  input: ChatInput,
  onEvent: (event: StreamEvent) => void,
  signal: AbortSignal,
  requestId?: string,
): Promise<void> {
  const response = await fetch('/api/chat/messages', {
    method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream',
      ...(requestId ? { 'Idempotency-Key': requestId } : {}) },
    body: JSON.stringify(input), signal,
  })
  if (!response.ok) throw await failure(response)
  if (!response.body) throw new ApiError('服务没有返回回答内容。')
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  let finished = false
  const dispatch = (frame: string) => {
    let event = 'message'
    const data: string[] = []
    for (const line of frame.split('\n')) {
      if (line.startsWith('event:')) event = line.slice(6).trim()
      if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
    }
    if (!data.length) return
    if (data.join('\n') === '[DONE]') { finished = true; return }
    let parsed: Record<string, unknown>
    try { parsed = JSON.parse(data.join('\n')) as Record<string, unknown> }
    catch { throw new ApiError('回答流格式异常，请重试。') }
    if (event === 'done') finished = true
    onEvent({ event, data: parsed })
    if (event === 'error') throw new ApiError(String(parsed.message || '回答生成失败。'))
  }
  try {
    while (true) {
      const { done, value } = await reader.read()
      pending += done ? decoder.decode() : decoder.decode(value, { stream: true })
      // Normalize CRLF after joining chunks so a split CR/LF remains intact.
      pending = pending.replace(/\r\n/g, '\n')
      let boundary: number
      while ((boundary = pending.indexOf('\n\n')) >= 0) {
        const frame = pending.slice(0, boundary)
        pending = pending.slice(boundary + 2)
        dispatch(frame)
      }
      if (done) {
        if (pending.trim()) dispatch(pending)
        break
      }
    }
    if (!finished) throw new ApiError('回答连接提前结束，当前内容可能不完整。')
  } finally {
    await reader.cancel().catch(() => undefined)
    reader.releaseLock()
  }
}
