import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'
import { request, requestFile, streamChat } from '../src/api.ts'

const originalFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = originalFetch })

function streamResponse(text, chunkSize = 1) {
  const bytes = new TextEncoder().encode(text)
  return new Response(new ReadableStream({
    start(controller) {
      for (let index = 0; index < bytes.length; index += chunkSize) controller.enqueue(bytes.slice(index, index + chunkSize))
      controller.close()
    },
  }), { headers: { 'content-type': 'text/event-stream' } })
}

test('SSE survives split UTF-8 characters, CRLF boundaries, and multiple events per chunk', async () => {
  const text = ': heartbeat\r\n\r\nevent: meta\r\ndata: {"conversation_id":"123"}\r\n\r\nevent: delta\r\ndata: {"text":"知识来自证据"}\r\n\r\nevent: done\r\ndata: {"message":{"content":"知识来自证据"}}\r\n\r\n'
  for (const chunkSize of [1, 2, 7, 2048]) {
    globalThis.fetch = async () => streamResponse(text, chunkSize)
    const events = []
    await streamChat({ conversation_id: null, question: '什么是知识？' }, event => events.push(event), new AbortController().signal)
    assert.equal(events.length, 3)
    assert.equal(events[1].data.text, '知识来自证据')
    assert.equal(events[2].event, 'done')
  }
})

test('SSE reports incomplete answers instead of silently accepting a disconnected stream', async () => {
  globalThis.fetch = async () => streamResponse('event: delta\ndata: {"text":"部分内容"}\n\n')
  await assert.rejects(() => streamChat({ conversation_id: null, question: '测试' }, () => {}, new AbortController().signal), /连接提前结束/)
})

test('SSE propagates the server error without inventing a successful answer', async () => {
  globalThis.fetch = async () => streamResponse('event: error\ndata: {"message":"模型服务未配置"}\n\n')
  await assert.rejects(() => streamChat({ conversation_id: null, question: '测试' }, () => {}, new AbortController().signal), /模型服务未配置/)
})

test('API exposes validation errors from the backend', async () => {
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: [{ msg: '数量超出限制' }] }), { status: 422 })
  await assert.rejects(() => request('/collections'), /数量超出限制/)
})

test('chat preserves explicit scope selections in the API request', async () => {
  let submitted
  globalThis.fetch = async (_url, options) => {
    submitted = JSON.parse(options.body)
    return streamResponse('event: done\ndata: {"message":{"content":"范围内回答"}}\n\n')
  }
  await streamChat({ conversation_id: 'conversation-1', question: '只分析这两份资料', scope: 'documents', topic_ids: [], document_ids: ['document-a', 'document-b'] }, () => {}, new AbortController().signal)
  assert.equal(submitted.scope, 'documents')
  assert.deepEqual(submitted.document_ids, ['document-a', 'document-b'])
  assert.deepEqual(submitted.topic_ids, [])
})

test('original file requests retain same-origin authentication and preserve bytes', async () => {
  let requestOptions
  const bytes = new TextEncoder().encode('%PDF-1.7\noriginal bytes')
  globalThis.fetch = async (_url, options) => {
    requestOptions = options
    return new Response(bytes, { headers: { 'content-type': 'application/pdf' } })
  }
  const file = await requestFile('/materials/m1/file', new AbortController().signal)
  assert.equal(requestOptions.credentials, 'same-origin')
  assert.deepEqual(new Uint8Array(await file.arrayBuffer()), bytes)
  globalThis.fetch = async () => new Response(JSON.stringify({ detail: '需要服务访问令牌' }), { status: 401 })
  await assert.rejects(() => requestFile('/materials/m1/file', new AbortController().signal), /需要服务访问令牌/)
})
