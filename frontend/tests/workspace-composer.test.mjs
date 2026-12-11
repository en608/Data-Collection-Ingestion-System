import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'
import { registerHooks } from 'node:module'
import { setImmediate } from 'node:timers/promises'
import { createSSRApp, nextTick } from 'vue'
import { renderToString } from 'vue/server-renderer'

// Match Vite's extensionless local TS resolution for this Node-only integration test.
const workspaceUrl = new URL('../src/workspace.ts', import.meta.url).href
const hook = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL === workspaceUrl && ['./api', './collectionIntent'].includes(specifier)) {
      return nextResolve(`${specifier}.ts`, context)
    }
    return nextResolve(specifier, context)
  },
})
const { useWorkspace } = await import(workspaceUrl)
hook.deregister()
const originalFetch = globalThis.fetch
const originalLocation = Object.getOwnPropertyDescriptor(globalThis, 'location')
const originalStorage = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
const originalDocument = Object.getOwnPropertyDescriptor(globalThis, 'document')
afterEach(() => {
  globalThis.fetch = originalFetch
  for (const [name, descriptor] of [['location', originalLocation], ['localStorage', originalStorage], ['document', originalDocument]]) {
    if (descriptor) Object.defineProperty(globalThis, name, descriptor)
    else delete globalThis[name]
  }
})

async function workspace() {
  Object.defineProperty(globalThis, 'location', { value: { hash: '#chat' }, configurable: true })
  Object.defineProperty(globalThis, 'document', { value: { querySelector: () => null }, configurable: true })
  const values = new Map()
  Object.defineProperty(globalThis, 'localStorage', { value: {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  }, configurable: true })
  let result
  // SSR supplies a setup context without mounting or running background requests.
  await renderToString(createSSRApp({ setup() { result = useWorkspace(); return () => null } }))
  result.connected = true
  result.config = {
    mode: 'live', version: 'test', limits: { max_results: 20 },
    capabilities: { search: true, crawl: true, knowledge: true, llm: true },
    worker: { online: true, last_seen: null }, counts: { materials: 0, documents: 0, ready: 0 }, missing_config: [],
  }
  return result
}

function mockAnswerRequests() {
  const requests = []
  globalThis.fetch = async (url, options) => {
    const body = options?.body ? JSON.parse(options.body) : undefined
    requests.push({ url, method: options?.method || 'GET', body })
    if (url === '/api/chat/messages') {
      const answer = { id: `answer-${requests.length}`, role: 'assistant', content: '这是知识库回答。', sources: [], created_at: new Date().toISOString() }
      const frame = (event, data) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
      return new Response(frame('meta', { conversation_id: 'conversation-test' }) + frame('done', { message: answer }), { headers: { 'Content-Type': 'text/event-stream' } })
    }
    if (url === '/api/conversations' && options?.method === 'POST') return Response.json({ id: 'conversation-test', title: 'RAG 采集', created_at: new Date().toISOString() })
    if (['/api/conversations', '/api/collections', '/api/documents'].includes(url)) return Response.json([])
    throw new Error(`Unexpected request: ${url}`)
  }
  return requests
}

test('ordinary questions use the whole current knowledge base despite legacy scope selections', async () => {
  const w = await workspace()
  const requests = mockAnswerRequests()
  for (const scope of ['documents', 'topics']) {
    w.chatScope = scope
    w.chatDocumentIds = ['old-document']
    w.chatTopicIds = ['old-topic']
    w.question = 'RAG 是什么？'
    assert.equal(w.canSubmitComposer, true)
    await w.submitComposer()
    assert.equal(w.messages.at(-1).content, '这是知识库回答。')
    assert.equal(w.error, '')
  }
  w.chatDocumentIds = []
  w.chatTopicIds = []
  w.question = '说明检索增强生成的作用'
  assert.equal(w.canSubmitComposer, true)
  await w.submitComposer()
  const submitted = requests.filter(request => request.url === '/api/chat/messages')
  assert.equal(submitted.length, 3)
  for (const { body } of submitted) {
    assert.equal(body.scope, 'all')
    assert.deepEqual(body.topic_ids, [])
    assert.deepEqual(body.document_ids, [])
  }
  assert.equal(w.flowEntries.length, 0)
})

test('Enter submits the same all-scope question once and respects IME and Shift+Enter', async () => {
  const w = await workspace()
  w.chatScope = 'documents'
  w.question = '介绍文档切分方法'
  const requests = mockAnswerRequests()
  let prevented = 0
  const enter = { key: 'Enter', shiftKey: false, isComposing: false, preventDefault() { prevented++ } }
  w.unifiedComposerKey({ ...enter, isComposing: true })
  w.unifiedComposerKey({ ...enter, shiftKey: true })
  assert.equal(prevented, 0)
  assert.equal(requests.length, 0)
  w.unifiedComposerKey(enter)
  w.unifiedComposerKey(enter)
  await setImmediate()
  const submitted = requests.filter(request => request.url === '/api/chat/messages')
  assert.equal(submitted.length, 1)
  assert.equal(submitted[0].body.question, '介绍文档切分方法')
  assert.equal(submitted[0].body.scope, 'all')
  assert.deepEqual(submitted[0].body.document_ids, [])
  assert.equal(w.sending, false)
  assert.equal(w.messages.at(-1).content, '这是知识库回答。')
})

test('automatic collection creates an editable draft without starting collection before confirmation', async () => {
  const w = await workspace()
  const requests = mockAnswerRequests()
  w.question = '帮我收集10份RAG资料'
  assert.equal(w.canSubmitComposer, true)
  await w.submitComposer()
  assert.equal(w.flowEntries.length, 1)
  assert.equal(w.draftTurn.params.count, 10)
  assert.deepEqual(requests.map(({ url, method }) => [url, method]), [['/api/conversations', 'POST']])
  w.question = '改成5份英文论文'
  assert.equal(w.canSubmitComposer, true)
  await w.submitComposer()
  assert.equal(w.draftTurn.params.count, 5)
  assert.equal(w.draftTurn.params.language, 'en')
  assert.equal(w.draftTurn.params.material_type, 'paper')
  assert.equal(requests.length, 1)
  w.question = '取消收集'
  await w.submitComposer()
  assert.equal(w.draftTurn, undefined)
  assert.equal(w.flowEntries[0].cancelled, true)
  assert.equal(requests.length, 1)
})

test('missing collection services block confirmation and direct starts while preserving the draft', async () => {
  const w = await workspace()
  const requests = mockAnswerRequests()
  w.question = '帮我收集10份RAG资料'
  await w.submitComposer()
  for (const [capability, label] of [['search', '搜索服务'], ['knowledge', 'RAGFlow 知识库'], ['crawl', '网页解析依赖']]) {
    w.config.capabilities[capability] = false
    assert.equal(w.canCollect, false)
    assert.ok(w.collectionSetupMessage.includes(label))
    await w.confirmCollection()
    await w.startCollection()
    w.question = '确认收集'
    await w.submitComposer()
    assert.ok(w.draftTurn)
    assert.equal(w.draftTurn.jobId, undefined)
    assert.equal(requests.filter(request => request.url === '/api/collections' && request.method === 'POST').length, 0)
    w.config.capabilities[capability] = true
  }
  assert.equal(w.collectionSetupMessage, '')
  assert.equal(w.canCollect, true)
  // Answer-model setup is separate; it must not block collecting source material.
  w.config.capabilities.llm = false
  assert.equal(w.canCollect, true)
})

test('questions about collection remain knowledge questions without creating collection drafts', async () => {
  const w = await workspace()
  const requests = mockAnswerRequests()
  const questions = ['如何收集资料？', '请解释资料采集系统', '为什么需要清洗采集到的文档？']
  for (const question of questions) {
    w.question = question
    await w.submitComposer()
  }
  assert.deepEqual(requests.filter(request => request.method === 'POST').map(request => [request.url, request.body.question]), questions.map(question => ['/api/chat/messages', question]))
  assert.equal(w.flowEntries.length, 0)
})

test('library management commands navigate to standalone pages and never import hidden selections', async () => {
  const w = await workspace()
  const requests = mockAnswerRequests()
  for (const [command, page] of [['打开资料库', 'materials'], ['查看知识库', 'library'], ['将所选资料入库', 'materials']]) {
    w.page = 'chat'
    w.chatTool = 'library'
    w.selected = new Set(['old-hidden-selection'])
    w.question = command
    await w.submitComposer()
    assert.equal(w.page, page)
    assert.equal(globalThis.location.hash, page)
    assert.equal(w.chatTool, null)
    assert.equal(w.question, '')
  }
  assert.match(w.notice, /资料库.*勾选资料/)
  assert.ok(requests.length > 0)
  assert.ok(requests.every(request => request.method === 'GET'))
  assert.equal(w.messages.length, 0)
})

test('starting a new conversation discards invisible legacy scope and selected materials', async () => {
  const w = await workspace()
  w.conversationId = 'old-conversation'
  w.chatScope = 'documents'
  w.chatDocumentIds = ['old-document']
  w.chatTopicIds = ['old-topic']
  w.selected = new Set(['old-material'])
  w.question = '旧输入'
  w.newConversation()
  assert.equal(w.conversationId, null)
  assert.equal(w.chatScope, 'all')
  assert.deepEqual([...w.chatDocumentIds], [])
  assert.deepEqual([...w.chatTopicIds], [])
  assert.equal(w.selected.size, 0)
  assert.equal(w.question, '')
  assert.equal(w.page, 'chat')
})

test('shared readiness guard still blocks empty input, unavailable service and concurrent operations', async () => {
  const w = await workspace()
  w.question = '  '
  assert.equal(w.canSubmitComposer, false)
  w.question = '打开资料库'
  assert.equal(w.canSubmitComposer, true)
  for (const state of ['interpreting', 'sending', 'submitting', 'loadingConversation']) {
    w[state] = true
    assert.equal(w.canSubmitComposer, false, state)
    w[state] = false
  }
  w.connected = false
  assert.equal(w.canSubmitComposer, false)
  assert.match(w.composerBlockedReason, /服务尚未连接/)
})

test('page switches reset the shared scroll position while chat returns to its latest content', async () => {
  const w = await workspace()
  const body = { scrollTop: 420 }
  Object.defineProperty(globalThis, 'document', { value: { querySelector: selector => selector === '.workspace-body' ? body : null }, configurable: true })
  w.page = 'materials'
  w.go('settings')
  await nextTick()
  assert.equal(body.scrollTop, 0)
  body.scrollTop = 210
  w.go('settings') // Refreshing the same page is not a new navigation.
  await nextTick()
  assert.equal(body.scrollTop, 210)
  w.messagesEl = { scrollTop: 0, scrollHeight: 640 }
  globalThis.location.hash = '#chat'
  w.hashChanged()
  await nextTick()
  await nextTick()
  assert.equal(w.messagesEl.scrollTop, 640)
  assert.equal(body.scrollTop, 210)
})
