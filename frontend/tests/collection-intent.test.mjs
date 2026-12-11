import assert from 'node:assert/strict'
import { test } from 'node:test'
import { parseCollectionIntent } from '../src/collectionIntent.ts'

const draft = { topic: 'RAG', count: 10, language: 'zh', time_range: 'all', material_type: 'all', purpose: '', topic_ids: [] }

test('extracts a complete Chinese collection request without submitting or mutating a draft', () => {
  const result = parseCollectionIntent('帮我收集10份关于RAG的中文论文，近一年')
  assert.equal(result.kind, 'collect')
  assert.deepEqual(result.patch, { topic: 'RAG', count: 10, language: 'zh', time_range: 'year', material_type: 'paper' })
  assert.deepEqual(result.warnings, [])
})

test('keeps a topic editable when the request omits quantity and other conditions', () => {
  const result = parseCollectionIntent('帮我收集一些 RAG 领域的资料')
  assert.deepEqual(result, { kind: 'collect', patch: { topic: 'RAG' }, warnings: [] })
  assert.deepEqual(parseCollectionIntent('请收集一些资料').patch, { topic: '' })
})

test('recognizes polite requests but does not treat knowledge questions as collection commands', () => {
  assert.equal(parseCollectionIntent('你能帮我收集10份RAG资料吗').kind, 'collect')
  assert.equal(parseCollectionIntent('可以帮我收集10份RAG资料吗').kind, 'collect')
  for (const text of ['如何收集资料', '请解释资料采集系统', '帮我解释资料采集系统', '我想了解如何收集资料', '收集资料有哪些方法？', '搜索算法是什么？', '为什么 RAG 需要收集资料？', '不要收集 RAG 资料', '取消收集资料']) {
    assert.deepEqual(parseCollectionIntent(text), { kind: 'question', patch: {}, warnings: [] }, text)
  }
})

test('recognizes synonyms and Chinese quantities, including 两 and twenty', () => {
  for (const [command, count] of [['请搜集两份知识图谱资料', 2], ['帮我采集十篇英文论文，关于RAG', 10], ['麻烦你查找二十份机器学习资料', 20]]) {
    assert.equal(parseCollectionIntent(command).patch.count, count, command)
  }
})

test('updates only explicitly changed fields and never overwrites the existing topic with parameter text', () => {
  const result = parseCollectionIntent('改成20份英文论文，不限时间', { draft })
  assert.equal(result.kind, 'update')
  assert.deepEqual(result.patch, { count: 20, language: 'en', time_range: 'all', material_type: 'paper' })
  assert.deepEqual(result.warnings, [])
  assert.equal(draft.topic, 'RAG')
  assert.equal(draft.count, 10)
})

test('short parameter responses require an active draft', () => {
  assert.equal(parseCollectionIntent('20份英文论文').kind, 'question')
  assert.equal(parseCollectionIntent('20份英文论文', { draft }).kind, 'update')
  assert.deepEqual(parseCollectionIntent('不限时间', { draft }).patch, { time_range: 'all' })
  assert.deepEqual(parseCollectionIntent('语言：英文', { draft }).patch, { language: 'en' })
  assert.deepEqual(parseCollectionIntent('主题改为知识图谱', { draft }).patch, { topic: '知识图谱' })
})

test('knowledge questions remain questions even while a collection draft is open', () => {
  for (const text of ['RAG 是什么？', '中文论文有什么用？', '如何收集10份英文论文？', '论文和网页文章有什么区别？']) {
    assert.deepEqual(parseCollectionIntent(text, { draft }), { kind: 'question', patch: {}, warnings: [] }, text)
  }
})

test('quantity bounds are reported without silently clamping the request', () => {
  for (const [text, expected] of [['收集30份RAG资料', 30], ['收集零份RAG资料', 0], ['收集-1份RAG资料', -1], ['收集2.5份RAG资料', 2.5], ['收集一百份RAG资料', 100]]) {
    const result = parseCollectionIntent(text)
    assert.equal(result.patch.count, expected, text)
    assert.match(result.warnings.join(' '), /1～20.*整数/, text)
  }
  assert.match(parseCollectionIntent('收集10份RAG资料', { maxResults: 5 }).warnings.join(' '), /1～5/)
})

test('the schema hard limit remains twenty even if a caller supplies a higher limit', () => {
  assert.match(parseCollectionIntent('收集30份RAG资料', { maxResults: 40 }).warnings.join(' '), /1～20/)
})

test('supports only precise relative date windows and leaves unsupported dates unresolved', () => {
  for (const [text, expected] of [['近一天', 'day'], ['过去一周', 'week'], ['最近一个月', 'month'], ['近一年', 'year'], ['近7天', 'week'], ['近30天', 'month'], ['不限时间', 'all']]) {
    const result = parseCollectionIntent(`收集10份RAG资料，${text}`)
    assert.equal(result.patch.time_range, expected, text)
    assert.deepEqual(result.warnings, [], text)
  }
  for (const text of ['近三年', '近两个月', '近半年', '本月', '今年', '2024年以来', '2024年到2025年', '2024-01-01至2025-01-01', '2024-2025', '自定义日期', '最新']) {
    const result = parseCollectionIntent(`收集10份RAG资料，${text}`, { draft })
    assert.equal(result.kind, 'collect', text)
    assert.equal(result.patch.time_range, undefined, text)
    assert.match(result.warnings.join(' '), /时间条件暂不支持/, text)
  }
})

test('ambiguous ranges, counts, languages and types require user confirmation', () => {
  assert.match(parseCollectionIntent('收集RAG近一年和近一月的资料').warnings.join(' '), /不同的时间条件/)
  assert.match(parseCollectionIntent('收集5篇论文和10篇网页资料').warnings.join(' '), /多个收集数量/)
  assert.match(parseCollectionIntent('收集中英文RAG论文').warnings.join(' '), /重新选择一种语言/)
  assert.match(parseCollectionIntent('收集RAG论文和网页文章').warnings.join(' '), /一种资料类型/)
  assert.match(parseCollectionIntent('不限', { draft }).warnings.join(' '), /请说明/)
})

test('does not silently infer a new topic from an ambiguous update', () => {
  const result = parseCollectionIntent('改成知识图谱', { draft })
  assert.equal(result.kind, 'update')
  assert.equal(result.patch.topic, undefined)
  assert.match(result.warnings.join(' '), /主题改为/)
})

test('does not remove Chinese from 中文分词, and preserves technical topic names', () => {
  assert.deepEqual(parseCollectionIntent('收集中文分词领域的资料').patch, { topic: '中文分词' })
  assert.equal(parseCollectionIntent('收集10份RAG 2.0相关的资料').patch.topic, 'RAG 2.0')
})

test('explicit unrestricted choices map to supported backend enum values', () => {
  const result = parseCollectionIntent('收集10份RAG资料，不限语言，不限类型，不限时间')
  assert.equal(result.patch.language, 'all')
  assert.equal(result.patch.material_type, 'all')
  assert.equal(result.patch.time_range, 'all')
  assert.deepEqual(result.warnings, [])
})

test('blank and whitespace input have no side effects', () => {
  for (const text of ['', '  ', '\n\t']) assert.deepEqual(parseCollectionIntent(text, { draft }), { kind: 'question', patch: {}, warnings: [] })
})

test('quantity intervals cannot silently become their upper or lower endpoint', () => {
  for (const text of ['收集3-5份RAG资料', '收集三到五篇RAG论文']) {
    const result = parseCollectionIntent(text)
    assert.equal(result.patch.count, undefined)
    assert.match(result.warnings.join(' '), /数量范围暂不支持/)
  }
})

test('explicit topic changes preserve literal field-like words within a topic', () => {
  assert.deepEqual(parseCollectionIntent('主题改为中文技术文档评估', { draft }).patch, { topic: '中文技术文档评估' })
  assert.deepEqual(parseCollectionIntent('主题改为资料采集系统，20份', { draft }).patch, { topic: '资料采集系统', count: 20 })
  assert.equal(parseCollectionIntent('收集资料采集系统相关的资料').patch.topic, '资料采集系统')
})

test('parameter labels are not appended to the search topic', () => {
  const result = parseCollectionIntent('收集RAG资料，语言为中文，时间为近一年，类型为论文')
  assert.equal(result.patch.topic, 'RAG')
  assert.equal(result.patch.language, 'zh')
  assert.equal(result.patch.time_range, 'year')
  assert.equal(result.patch.material_type, 'paper')
})
