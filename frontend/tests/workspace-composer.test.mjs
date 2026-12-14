import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'
import { createSSRApp, nextTick } from 'vue'
import { renderToString } from 'vue/server-renderer'

import { useWorkspace } from '../src/workspace.ts'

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
    if (['/api/conversations', '/api/collections'].includes(url)) return Response.json([])
    if (url === '/api/materials?limit=20') return Response.json({ items: [], total: 0, next_cursor: null })
    if (url === '/api/v2/documents?limit=20') return Response.json({ items: [], total: 0, next_cursor: null, counts: { documents: 0 } })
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
  await Promise.all([w.unifiedComposerKey(enter), w.unifiedComposerKey(enter)])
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
  assert.deepEqual(requests.map(item => item.url), [
    '/api/materials?limit=20', '/api/v2/documents?limit=20', '/api/materials?limit=20',
  ])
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

test('source previews identify the cited version and distinguish withdrawn and unverified evidence', async () => {
  const w = await workspace()
  const source = { id: '3', title: '测试手册', url: 'https://example.org', excerpt: '原始片段', version_id: 'v1', segment_id: 'chunk-7' }
  w.previewSource({ ...source, available: true, availability: 'current' })
  assert.match(w.drawer.kind, /回答引用/)
  assert.match(w.drawer.content, /原始片段.*v1.*chunk-7/s)
  w.previewSource({ ...source, available: false, availability: 'withdrawn' })
  assert.match(w.drawer.kind, /来源已失效/)
  assert.match(w.drawer.content, /版本已不可用.*原始片段.*v1/s)
  w.previewSource({ ...source, available: false, availability: 'unverified', version_id: null })
  assert.match(w.drawer.kind, /版本待核实/)
  assert.match(w.drawer.content, /无法确认.*原始片段/s)
  assert.doesNotMatch(w.drawer.content, /版本已不可用|v1/)
  w.previewSource({ ...source, available: true, version_id: null })
  assert.match(w.drawer.kind, /版本待核实/)
})

test('answer labels distinguish missing evidence, partial results and failed publication', async () => {
  const { answerStatusLabel } = await import('../src/citations.ts')
  assert.equal(answerStatusLabel(undefined), '')
  assert.equal(answerStatusLabel('answered'), '')
  assert.equal(answerStatusLabel('partial'), '部分回答')
  assert.equal(answerStatusLabel('no_evidence'), '未找到相关资料')
  assert.equal(answerStatusLabel('insufficient'), '证据不足')
  assert.equal(answerStatusLabel('invalid_citations'), '引用核验未通过')
  assert.equal(answerStatusLabel('withdrawn'), '来源已变更')
  assert.equal(answerStatusLabel('error'), '生成失败')
})

test('an explicit failed answer keeps the history message and alert but discards provisional citations', async () => {
  const w = await workspace()
  globalThis.fetch = async () => new Response([
    'event: meta\ndata: {"conversation_id":"chat-failed"}\n\n',
    'event: sources\ndata: {"sources":[{"id":"1","title":"上传说明"}]}\n\n',
    'event: delta\ndata: {"text":"待校验的内容 [1]"}\n\n',
    'event: error\ndata: {"answer_status":"error","message":"模型请求超时"}\n\n',
  ].join(''), { headers: { 'Content-Type': 'text/event-stream' } })
  w.question = '如何上传资料？'
  await w.submitComposer()
  assert.equal(w.conversationId, 'chat-failed')
  assert.equal(w.messages.length, 2)
  const answer = w.messages.at(-1)
  assert.equal(answer.role, 'assistant')
  assert.equal(answer.answer_status, 'error')
  assert.equal(answer.content, '问答服务暂不可用，请稍后重试。')
  assert.deepEqual(answer.sources, [])
  assert.equal(w.error, '模型请求超时')
  assert.equal(w.sending, false)
})

test('an unclassified stream error does not synthesize a saved failure message', async () => {
  const w = await workspace()
  globalThis.fetch = async () => new Response('event: error\ndata: {"message":"请求失败"}\n\n')
  w.question = '引用如何核查？'
  await w.submitComposer()
  assert.deepEqual(w.messages.map(message => message.role), ['user'])
  assert.equal(w.error, '请求失败')
})

function task(id, kind, status, payload = {}) {
  return { id, kind, status, payload, created_at: '2026-12-14T01:00:00.000Z', updated_at: '2026-12-14T01:01:00.000Z' }
}

test('only active jobs are polled by id and terminal updates refresh one visible affected page', async () => {
  const w = await workspace()
  const requests = []
  const config = w.config
  const active = [task('first', 'import', 'running'), task('second', 'delete', 'queued')]
  let status = 'running'
  globalThis.fetch = async url => {
    requests.push(url)
    if (url === '/api/config') return Response.json(config)
    if (url === '/api/jobs?active=true') return Response.json(active)
    if (url === '/api/v2/documents?limit=20') return Response.json({ items: [], total: 0, next_cursor: null, counts: { documents: 0 } })
    if (url.endsWith('/collect')) return Response.json(task('collect', 'collection', 'completed'))
    const job = active.find(item => url === '/api/jobs/' + item.id)
    if (job) return Response.json({ ...job, status })
    throw new Error('Unexpected request ' + url)
  }
  w.page = 'library'
  await w.reconnect()
  assert.deepEqual(requests.splice(0), ['/api/config', '/api/jobs?active=true', '/api/v2/documents?limit=20'])
  w.trackJob(task('old', 'collection', 'completed'))
  await w.poll()
  assert.deepEqual(requests.splice(0).sort(), ['/api/jobs/first', '/api/jobs/second'])
  status = 'completed'
  await w.poll()
  assert.deepEqual(requests.splice(0).sort(), ['/api/jobs/first', '/api/jobs/second', '/api/v2/documents?limit=20'])
  w.trackJob(task('collect', 'collection', 'running'))
  await w.poll()
  assert.deepEqual(requests.splice(0), ['/api/jobs/collect'])
  await w.poll()
  await w.poll()
  assert.deepEqual(requests, [])
  assert.equal(w.error, '')
})

test('draft id and conversation accompany confirmation, then a lost response is reconciled from job payload', async () => {
  const w = await workspace()
  mockAnswerRequests()
  w.question = '帮我收集10份RAG资料'
  await w.submitComposer()
  const turnId = w.draftTurn.id
  const submissions = []
  const config = w.config
  let job
  globalThis.fetch = async (url, options) => {
    if (url === '/api/collections' && options.method === 'POST') {
      submissions.push(options.headers['Idempotency-Key'])
      job = task('collect', 'collection', 'failed', JSON.parse(options.body))
      job.step_summary = { total: 3, completed: 2, failed: 1, retryable: true }
      throw new TypeError('lost response')
    }
    if (url === '/api/config') return Response.json(config)
    if (url.startsWith('/api/operations/collection/')) return Response.json({ action: 'collection', job_id: 'collect', status: 'accepted' })
    if (url === '/api/jobs?active=true') return Response.json([])
    if (url === '/api/collections') return Response.json([job])
    if (url === '/api/conversations') return Response.json([{ id: w.conversationId }])
    if (url === '/api/conversations/' + w.conversationId) return Response.json({ messages: [] })
    if (url === '/api/collections/collect/retry' && options.method === 'POST') {
      submissions.push(options.headers['Idempotency-Key'])
      return Response.json({ ...job, status: 'queued', step_summary: undefined })
    }
    throw new Error('Unexpected request ' + url)
  }
  await w.confirmCollection()
  assert.equal(submissions.length, 2)
  assert.ok(submissions[0])
  assert.equal(submissions[0], submissions[1])
  assert.equal(job.payload.conversation_id, w.conversationId)
  assert.equal(job.payload.client_turn_id, turnId)
  assert.ok(w.draftTurn)
  await w.reconnect()
  assert.equal(w.error, '')
  assert.equal(w.draftTurn, undefined)
  assert.equal(w.flowEntries.length, 1)
  assert.equal(w.flowEntries[0].jobId, 'collect')
  const failed = w.jobForTurn(w.flowEntries[0])
  assert.ok(failed.step_summary.retryable)
  await Promise.all([w.retryCollection(failed), w.retryCollection(failed)])
  assert.equal(submissions.length, 3)
  assert.ok(submissions[2])
  assert.notEqual(submissions[2], submissions[0])
  assert.equal(w.jobForTurn(w.flowEntries[0]).status, 'queued')
  assert.equal(w.error, '')
})

test('reconnect without stream metadata restores the original conversation without resubmitting the question', async () => {
  const w = await workspace()
  const config = w.config
  const message = { role: 'assistant', id: 'a1', content: '已保存的回答', sources: [] }
  let submissions = 0
  let disconnected = true
  globalThis.fetch = async (url, options) => {
    if (options?.method === 'POST') {
      submissions++
      throw new TypeError('connection lost before meta')
    }
    if (disconnected) throw new TypeError('offline')
    if (url === '/api/config') return Response.json(config)
    if (url.startsWith('/api/operations/chat/')) return Response.json({ action: 'chat', conversation_id: 'restored', status: 'completed' })
    if (url === '/api/jobs?active=true' || url === '/api/collections') return Response.json([])
    if (url === '/api/conversations') return Response.json([{ id: 'restored' }])
    if (url === '/api/conversations/restored') return Response.json({ messages: [message] })
    throw new Error('Unexpected request ' + url)
  }
  w.question = '如何检查资料？'
  await w.submitComposer()
  assert.equal(w.conversationId, null)
  disconnected = false
  await w.reconnect()
  assert.equal(w.conversationId, 'restored')
  assert.equal(w.messages.at(-1).id, 'a1')
  assert.match(w.notice, /找回/)
  assert.equal(submissions, 1)
  assert.equal(w.error, '')
})

test('offline polling pauses and reconnect reconciles only missing jobs, including terminal and expired IDs', async () => {
  const w = await workspace()
  const config = w.config
  const requests = []
  const running = task('long', 'import', 'running')
  const finished = task('finished', 'import', 'running')
  const expired = task('expired', 'delete', 'running')
  let phase = 'before'
  globalThis.fetch = async url => {
    requests.push(url)
    if (phase === 'offline') throw new TypeError('offline')
    if (url === '/api/config') return Response.json(config)
    if (url === '/api/jobs?active=true') return Response.json(phase === 'before' ? [running, finished, expired] : [running])
    if (url === '/api/jobs/finished') return Response.json({ ...finished, status: 'completed' })
    if (url === '/api/jobs/expired') return Response.json({ detail: 'expired' }, { status: 404 })
    if (url === '/api/jobs/long') return Response.json({ ...running, status: 'completed' })
    if (url === '/api/materials?limit=20') return Response.json({ items: [], total: 0, next_cursor: null })
    throw new Error('Unexpected request ' + url)
  }
  w.page = 'materials'
  await w.reconnect()
  assert.deepEqual(requests.splice(0), ['/api/config', '/api/jobs?active=true', '/api/materials?limit=20'])
  phase = 'offline'
  await w.poll()
  assert.equal(requests.splice(0).length, 3)
  await w.poll()
  assert.deepEqual(requests, [])
  phase = 'restored'
  await w.reconnect()
  assert.deepEqual(requests.splice(0).sort(), ['/api/config', '/api/jobs?active=true', '/api/jobs/expired', '/api/jobs/finished', '/api/materials?limit=20'].sort())
  assert.equal(w.jobs.length, 2)
  assert.equal(w.jobs.find(item => item.id === 'finished').status, 'completed')
  await w.poll()
  assert.deepEqual(requests.splice(0), ['/api/jobs/long', '/api/materials?limit=20'])
  await w.poll()
  assert.deepEqual(requests, [])
})

test('only explicit cross-page confirmation imports the full reviewed selection, once and with a request key', async () => {
  const w = await workspace()
  const first = { id: 'a', job_id: 'one', quality_status: 'eligible' }
  const second = { id: 'b', job_id: 'one', quality_status: 'pending' }
  const posts = []
  const lookups = []
  globalThis.fetch = async (url, options) => {
    if (url === '/api/imports') {
      posts.push({ key: options.headers['Idempotency-Key'], body: JSON.parse(options.body) })
      return Response.json({ job: task('import', 'import', 'queued'), document_ids: ['d1', 'd2'], skipped: 0 })
    }
    const { pathname, searchParams } = new URL(url, 'http://fixture.invalid')
    if (pathname !== '/api/materials') throw new Error('Unexpected request ' + url)
    if (searchParams.has('ids')) {
      lookups.push(searchParams.getAll('ids'))
      return Response.json({ items: [second, first], total: 2, next_cursor: null })
    }
    return Response.json(searchParams.has('cursor')
      ? { items: [second], total: 2, next_cursor: null }
      : { items: [first], total: 2, next_cursor: 'next' })
  }
  await w.showCollectionJob({ id: 'one' })
  w.toggleMaterial('a')
  await w.turnCatalog(1)
  w.toggleMaterial('b')
  assert.equal(w.hiddenCount, 1)
  await w.importSelected()
  assert.equal(posts.length, 0)
  assert.equal(lookups.length, 0)
  await Promise.all([w.importSelected(true), w.importSelected(true)])
  assert.equal(w.error, '')
  assert.deepEqual(lookups, [['a', 'b']])
  assert.equal(posts.length, 1)
  assert.ok(posts[0].key)
  assert.deepEqual(posts[0].body, { material_ids: ['a', 'b'] })
  assert.equal(w.selected.size, 0)
  assert.equal(w.jobs[0].id, 'import')
})
