import type { Message, Source } from './types'

const statusLabels = {
  partial: '部分回答',
  no_evidence: '未找到相关资料',
  insufficient: '证据不足',
  invalid_citations: '引用核验未通过',
  withdrawn: '来源已变更',
  error: '生成失败',
  answered: '',
}

export function answerStatusLabel(status: Message['answer_status']) {
  return status ? statusLabels[status] ?? '' : ''
}

const evidenceStates = {
  current: {
    card: '查看原文证据',
    kind: '回答引用 · 证据片段',
    note: '',
    historical: false,
  },
  withdrawn: {
    card: '来源已失效 · 查看历史摘录',
    kind: '历史引用 · 来源已失效',
    note: '本次回答引用的版本已不可用。以下仅保留当时的摘录。',
    historical: true,
  },
  unverified: {
    card: '版本待核实 · 查看历史摘录',
    kind: '历史引用 · 版本待核实',
    note: '无法确认这条历史记录对应的入库版本。请核对原文后再使用以下摘录。',
    historical: true,
  },
}

export function evidenceState(source: Source) {
  if (source.availability === 'unverified') return evidenceStates.unverified
  if (source.available === false || source.availability === 'withdrawn') return evidenceStates.withdrawn
  // An older response may have only a document-level "available" flag.
  return source.availability === 'current' && source.version_id ? evidenceStates.current : evidenceStates.unverified
}
