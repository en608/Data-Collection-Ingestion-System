import assert from 'node:assert/strict'
import { afterEach, beforeEach, test } from 'node:test'
import { useOperations } from '../src/operations.ts'

const original = globalThis.fetch
const storage = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
const entries = new Map()
const input = { conversation_id: null, question: '只保留请求号和摘要' }
const post = { method: 'POST', body: JSON.stringify({ topic: '专用测试关键词' }) }

beforeEach(() => {
  entries.clear()
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: {
    getItem: key => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
    removeItem: key => entries.delete(key),
  } })
})
afterEach(() => {
  globalThis.fetch = original
  if (storage) Object.defineProperty(globalThis, 'sessionStorage', storage)
  else delete globalThis.sessionStorage
})

test('a lost submission reuses its key until acknowledgment, a later deliberate action gets a new one', async () => {
  const ids = []
  const ops = useOperations(() => 'a')
  globalThis.fetch = async (_, options) => {
    ids.push(options.headers['Idempotency-Key'])
    if (ids.length === 1) throw new TypeError('connection closed')
    return Response.json({ id: '1' })
  }
  assert.deepEqual(await ops.request('/collections', post), { id: '1' })
  await ops.request('/collections', post)
  assert.ok(ids[0])
  assert.equal(ids[0], ids[1])
  assert.notEqual(ids[1], ids[2])
  assert.equal(entries.size, 0)
})

test('after reload look up a lost request without persisting its body or crossing spaces', async () => {
  let key
  let calls = 0
  globalThis.fetch = async (_, options) => {
    calls++
    key = options.headers['Idempotency-Key']
    throw new TypeError('offline')
  }
  await assert.rejects(useOperations(() => 'a').request('/collections', post))
  assert.equal(calls, 2)
  assert.ok(!JSON.stringify([...entries]).includes('专用测试关键词'))
  assert.deepEqual(await useOperations(() => 'other').recover(), [])
  globalThis.fetch = async (path, options) => {
    assert.equal(path, '/api/operations/collection/' + key)
    assert.equal(options.method, undefined)
    return Response.json({ status: 'accepted', job: { id: 'saved' } })
  }
  const receipts = await useOperations(() => 'a').recover()
  assert.equal(receipts[0].job.id, 'saved')
  assert.equal(entries.size, 0)
})

test('an incomplete SSE answer is recovered from its receipt with no second POST', async () => {
  const events = []
  let key
  let writes = 0
  globalThis.fetch = async (path, options) => {
    if (path === '/api/chat/messages') {
      writes++
      key = options.headers['Idempotency-Key']
      return new Response('event: status\ndata: {"message":"处理中"}\n\n')
    }
    assert.equal(path, '/api/operations/chat/' + key)
    assert.ok(!JSON.stringify([...entries]).includes(input.question))
    return Response.json({ status: 'completed', conversation_id: 'c', message: { id: 'saved', content: '原回答' } })
  }
  await useOperations(() => 'one').streamChat(input, event => events.push(event), new AbortController().signal)
  assert.equal(writes, 1)
  assert.deepEqual(events.map(row => row.event), ['status', 'meta', 'done'])
  assert.equal(events.at(-1).data.message.id, 'saved')
  assert.equal(entries.size, 0)
})

test('a conflicting input does not replace its answer with a previous result', async () => {
  let calls = 0
  globalThis.fetch = async () => {
    calls++
    return Response.json({ detail: '内容冲突' }, { status: 409 })
  }
  await assert.rejects(useOperations(() => 'one').streamChat(input, () => assert.fail(), new AbortController().signal), /内容冲突/)
  assert.equal(calls, 1)
  assert.equal(entries.size, 0)
})

test('an interrupted answer is reported, never replayed on its own', async () => {
  let calls = 0
  globalThis.fetch = async path => {
    if (path === '/api/chat/messages') { calls++; throw new TypeError('lost') }
    return Response.json({ status: 'interrupted', conversation_id: 'c' })
  }
  await assert.rejects(useOperations(() => 'one').streamChat(input, () => {}, new AbortController().signal), /已中断/)
  assert.equal(calls, 1)
  assert.equal(entries.size, 0)
})
