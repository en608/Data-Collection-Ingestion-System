import assert from 'node:assert/strict'
import { afterEach, test } from 'node:test'
import { effectScope, reactive, ref } from 'vue'
import { useDocuments, useMaterials } from '../src/useCatalog.ts'

const fetchBefore = globalThis.fetch
afterEach(() => { globalThis.fetch = fetchBefore })

function setup(t, handler) {
  const active = ref(true)
  const controller = new AbortController()
  const scope = effectScope()
  t.after(() => { controller.abort(); scope.stop() })
  const errors = []
  const notices = []
  const requests = []
  const context = {
    signal: controller.signal, active: () => active.value,
    report: error => errors.push(error), resetScroll() {},
  }
  const { materials, library } = scope.run(() => ({
    materials: reactive(useMaterials(context, message => notices.push(message))),
    library: reactive(useDocuments(context)),
  }))
  globalThis.fetch = async (url, options) => {
    const { pathname, searchParams } = new URL(url, 'http://fixture.invalid')
    requests.push({ pathname, params: searchParams, signal: options.signal })
    return Response.json(await handler(searchParams, pathname))
  }
  return { materials, library, errors, notices, requests, active }
}

const row = (id, job_id = 'task') => ({ id, job_id, title: '资料 ' + id, quality_status: 'eligible', content_hash: 'hash-' + id })
const page = (items, next_cursor = null, total = items.length) => ({ items, next_cursor, total })

test('material page requests use an opaque cursor, reset on filters, and do not hydrate any body', async t => {
  const first = Array.from({ length: 20 }, (_, index) => row(String(index)))
  const cursor = 'opaque+value/=??'
  const { materials: m, requests, errors } = setup(t, params =>
    params.has('cursor') ? page([row('20')], null, 21) : page(first, cursor, 21))
  await m.refreshCatalog()
  assert.deepEqual(requests.map(request => request.pathname), ['/api/materials'])
  assert.deepEqual([...requests[0].params], [['limit', '20']])
  assert.equal(m.materialCatalog.length, 20)
  assert.equal(m.catalogTotal, 21)
  await m.turnCatalog(1)
  assert.equal(m.catalogPage, 2)
  assert.equal(m.materialCatalog[0].id, '20')
  assert.equal(requests[1].params.get('cursor'), cursor)
  await m.turnCatalog(-1)
  assert.equal(requests[2].params.has('cursor'), false)
  await m.turnCatalog(1)
  m.materialQuery = '  检索 + 生成  '
  m.materialStatus = 'pending'
  m.materialJob = 'task'
  await m.refreshCatalog()
  assert.equal(m.catalogPage, 1)
  assert.deepEqual(Object.fromEntries(requests.at(-1).params), { limit: '20', q: '检索 + 生成', status: 'pending', job_id: 'task' })
  assert.equal(requests.length, 5)
  assert.deepEqual(errors, [])
})

test('cross-page selections require explicit review and use a single eligibility lookup in selection order', async t => {
  const first = row('first')
  const second = row('second')
  const { materials: m, requests } = setup(t, params => {
    if (params.has('ids')) return page([second, first])
    return params.has('cursor') ? page([second]) : page([first, { ...row('rejected'), quality_status: 'rejected' }], 'more')
  })
  await m.refreshCatalog()
  m.toggleMaterial('first')
  m.toggleMaterial('rejected')
  assert.deepEqual([...m.selected], ['first'])
  await m.turnCatalog(1)
  m.toggleMaterial('second')
  assert.equal(m.hiddenCount, 1)
  assert.deepEqual(m.selectedRows.map(item => item.id), ['first', 'second'])
  assert.deepEqual(await m.verifySelection(false), [])
  assert.equal(requests.length, 2)
  assert.deepEqual(await m.verifySelection(true), ['first', 'second'])
  assert.deepEqual(requests.at(-1).params.getAll('ids'), ['first', 'second'])
  assert.equal(requests.length, 3)
  m.toggleMaterial('first')
  assert.equal(m.hiddenCount, 0)
  assert.deepEqual([...m.selected], ['second'])
})

test('task switch clears hidden choices and invalidates in-flight eligibility checks', async t => {
  const { promise, resolve } = Promise.withResolvers()
  const { materials: m, requests } = setup(t, params => params.has('ids') ? promise : page([row('a')]))
  m.materialJob = 'task'
  await m.refreshCatalog()
  m.toggleMaterial('a')
  const check = m.verifySelection(true)
  assert.equal(requests[1].params.get('job_id'), 'task')
  m.materialJob = 'other-task'
  assert.equal(m.selected.size, 0)
  resolve(page([row('a')]))
  assert.deepEqual(await check, [])
  assert.equal(m.selected.size, 0)
})

test('a changed or unavailable selection blocks the entire batch rather than silently importing fewer rows', async t => {
  const first = row('a')
  const updated = { ...first, content_hash: 'new-hash' }
  const submitted = { ...row('b'), document_id: 'existing' }
  let changed = false
  const { materials: m, notices } = setup(t, () => changed ? page([updated, submitted]) : page([first, row('b')]))
  await m.refreshCatalog()
  m.selected = new Set(['a', 'b'])
  changed = true
  assert.deepEqual(await m.verifySelection(true), [])
  assert.deepEqual([...m.selected], ['a'])
  assert.equal(m.selectedRows[0].content_hash, 'new-hash')
  assert.match(notices.at(-1), /尚未提交/)
})

test('twenty is the batch limit across pages, and stale responses cannot replace a filtered list', async t => {
  const { promise, resolve } = Promise.withResolvers()
  const first = Array.from({ length: 20 }, (_, index) => row(String(index)))
  const { materials: m, requests, notices } = setup(t, params => {
    if (params.get('q') === '旧') return promise
    if (params.has('q')) return page([row('filtered')])
    return params.has('cursor') ? page([row('extra')]) : page(first, 'next')
  })
  await m.refreshCatalog()
  m.selected = new Set(first.map(item => item.id))
  await m.turnCatalog(1)
  m.toggleMaterial('extra')
  assert.equal(m.selected.size, 20)
  assert.equal(m.selected.has('extra'), false)
  assert.match(notices.at(-1), /20/)
  m.materialQuery = '旧'
  const stale = m.refreshCatalog()
  m.materialQuery = '新'
  await m.refreshCatalog()
  assert.ok(requests[2].signal.aborted)
  resolve(page([row('stale')]))
  await stale
  assert.equal(m.materialCatalog[0].id, 'filtered')
  assert.equal(m.hiddenCount, 20)
  assert.equal(m.catalogPage, 1)
})

test('documents use v2 server filtering, keep global totals, and back up after the last row disappears', async t => {
  let deleted = false
  const { library: w, requests, active } = setup(t, params => ({
    ...(params.has('cursor') ? page(deleted ? [] : [{ id: 'last' }], null, deleted ? 1 : 2) :
      page([{ id: 'first' }], deleted ? null : 'next', deleted ? 1 : 2)),
    counts: { documents: 1000 }, latest_import_at: '2026-12-14T01:00:00Z',
  }))
  w.libraryQuery = '文档'
  w.libraryStatus = 'review'
  await w.refreshDocuments()
  assert.equal(requests[0].pathname, '/api/v2/documents')
  assert.deepEqual(Object.fromEntries(requests[0].params), { limit: '20', q: '文档', status: 'review' })
  assert.equal(w.documentsTotal, 2)
  assert.equal(w.documentCount, 1000)
  assert.equal(w.latestImport, '2026-12-14T01:00:00Z')
  await w.turnDocuments(1)
  assert.equal(w.documentsPage, 2)
  deleted = true
  await w.refreshDocuments()
  assert.equal(w.documentsPage, 1)
  assert.equal(w.documents[0].id, 'first')
  assert.equal(w.documentsTotal, 1)
  active.value = false
  await w.refreshDocuments()
  assert.equal(requests.length, 4)
})
