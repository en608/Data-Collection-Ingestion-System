import type { CollectionInput } from './types'

export interface CollectionIntent {
  kind: 'collect' | 'update' | 'question'
  patch: Partial<CollectionInput>
  /** A confirmation card must resolve these warnings before submitting. */
  warnings: string[]
}

const resourceWords = /资料|论文|文献|文档|文章|网页|教程|手册|问答|FAQ/i
const numberSource = '-?\\d+(?:\\.\\d+)?|[零〇一二两三四五六七八九十百千万]+'
const numberValues: Record<string, number> = { 零: 0, 〇: 0, 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9 }

function numberValue(text: string): number {
  if (/^-?\d/.test(text)) return Number(text)
  if (!/[十百千万]/.test(text)) return Number([...text].map(char => numberValues[char]).join(''))
  let total = 0, section = 0, digit = 0
  for (const char of text) {
    if (char in numberValues) digit = numberValues[char]!
    else if (char === '万') { total += (section + digit || 1) * 10000; section = 0; digit = 0 }
    else { section += (digit || 1) * ({ 十: 10, 百: 100, 千: 1000 }[char] || 1); digit = 0 }
  }
  return total + section + digit
}

function requestBody(text: string): string {
  return text
    .replace(/^(?:你好|您好)[!！,，\s]*/, '')
    .replace(/^(?:你)?(?:可以|能不能|能否|可不可以|能)(?:请)?(?:你)?\s*/, '')
    .replace(/^(?:请|麻烦|劳驾)(?:你)?\s*/, '')
    .replace(/^(?:我想要|我想|我要|我需要)(?:你)?\s*/, '')
    .replace(/^(?:(?:帮|替|给)我|帮忙)\s*/, '')
    .replace(/^(?:请|麻烦)\s*/, '')
    .trim()
}

function cleanTopic(text: string): string {
  return text
    .replace(/(?:一些|若干|几份|几篇|一批|相关的?资料|参考资料|学习资料|(?:资料|文献|文档)(?=[\s，,。；;：:!?？!]|$))/g, ' ')
    .replace(/(?:^|[,，;；]\s*)(?:收集数量|数量|资料语言|语言|时间范围|时间|资料类型|文档类型|类型)\s*(?:为|是|[:：])?\s*(?=$|[,，;；])/g, ' ')
    .replace(/^\s*(?:一下|一份|关于|有关|针对|围绕|的|主题(?:是|为|[:：]))\s*/, '')
    .replace(/\s*关于\s*/g, ' ')
    .replace(/[，,。；;：:!?？!]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/(?:领域|方向|相关|方面)?的?\s*(?:吧|吗|好吗|可以吗)?$/, '')
    .trim()
}

/**
 * Conservative, local command recognition, not a general language model.
 * It never submits work, creates a topic, changes a draft, or stores messages.
 * Fields absent from `patch` retain the caller's draft/default values.
 */
export function parseCollectionIntent(
  text: string,
  options: { draft?: CollectionInput; maxResults?: number } = {},
): CollectionIntent {
  const question = (): CollectionIntent => ({ kind: 'question', patch: {}, warnings: [] })
  const normalized = text.normalize('NFKC').trim()
  if (!normalized) return question()
  const body = requestBody(normalized)
  // A question about collecting is not authorization to start collecting.
  if (/^(?:如何|怎么|怎样|为什么|什么是|解释|介绍|说明|分析|总结|对比|告诉我|了解|知道)/.test(body)) return question()
  if (/^(?:不要|别|不需要|不用|停止|取消)/.test(body)) return question()
  const command = /^(?:收集|搜集|采集|搜索|查找|搜一下|找一下|找到|找)(?:一下)?\s*/.exec(body)
  const collecting = !!command && resourceWords.test(body.slice(command[0].length)) &&
    !/(?:是什么|为什么|如何|怎么|怎样|有哪些|有什么|是否|能否|多少种|有什么区别)/.test(body.slice(command[0].length))
  const updatePrefix = /^(?:把)?(?:收集数量|数量|份数|资料语言|语言|时间范围|时间|资料类型|文档类型|类型|收集主题|主题|领域)?\s*(?:改成|改为|换成|换为|调整为|设为|设置为|改到)/.test(body)
  const fieldPrefix = /^(?:收集数量|数量|份数|资料语言|语言|时间范围|时间|资料类型|文档类型|类型|收集主题|主题|领域)\s*(?:是|为|[:：])/.test(body)
  if (!collecting && !options.draft) return question()

  const patch: Partial<CollectionInput> = {}
  const warnings: string[] = []
  let remainder = collecting ? body.slice(command![0].length) : body
  // A named topic is literal text, not a place to infer language or document type.
  const topicChange = !collecting && /^(?:收集主题|主题|领域)\s*(?:改成|改为|换成|换为|调整为|设为|设置为|是|为|[:：])\s*([^,，;；\n]+)(.*)$/.exec(body)
  if (topicChange) { patch.topic = topicChange[1]!.trim().replace(/[。.!！]+$/, ''); remainder = topicChange[2]! }
  const strip = (pattern: RegExp, callback?: (match: RegExpExecArray) => void) => {
    const global = new RegExp(pattern.source, pattern.flags.includes('g') ? pattern.flags : pattern.flags + 'g')
    for (const match of remainder.matchAll(global)) callback?.(match)
    remainder = remainder.replace(global, ' ')
  }
  const limit = Number.isInteger(options.maxResults) && options.maxResults! > 0 ? Math.min(options.maxResults!, 20) : 20

  const counts: number[] = []
  strip(new RegExp(`(${numberSource})\\s*(?:到|至|[-~—])\\s*(${numberSource})\\s*(?:份|篇|条|本|个)`, 'g'),
    () => warnings.push('数量范围暂不支持，请选择一个确定的目标份数。'))
  strip(new RegExp(`(?<![\\d.])(${numberSource})\\s*(?:份|篇|条|本|个)(?!月)`, 'g'), match => counts.push(numberValue(match[1]!)))
  if (counts.length) {
    const count = counts[counts.length - 1]!
    patch.count = count
    if (!Number.isSafeInteger(count) || count < 1 || count > limit) warnings.push(`收集数量必须是 1～${limit} 的整数，请重新选择。`)
    if (counts.length > 1 && !/(?:改成|改为|调整为|换成)/.test(body)) warnings.push('出现了多个收集数量，请确认本次的总份数。')
  }

  let anyLanguage = false
  strip(/(?:不限语言|语言不限|任意语言|所有语言|任何语言|语言不限制)/, () => { anyLanguage = true })
  const languages = new Set<string>()
  strip(/中英文|中英双语|中文和英文|中文与英文|英文和中文/, () => { languages.add('zh'); languages.add('en') })
  strip(/(?:(?:只要|优先|限定|要求|使用|要|用|资料语言|语言)(?:是|为|[:：])?\s*)?(中文|英文|英语|汉语)(?=\s*(?:的)?(?:资料|论文|文献|文档|文章|网页|技术|教程|手册|问答|FAQ)|[\s,，。;；!?？!]|[A-Za-z]|$)/i,
    match => languages.add(['中文', '汉语'].includes(match[1]!) ? 'zh' : 'en'))
  if (anyLanguage) patch.language = 'all'
  else if (languages.size === 1) patch.language = [...languages][0]!
  else if (languages.size > 1) warnings.push('目前支持中文、英文或不限语言，请重新选择一种语言条件。')

  const timeValues: string[] = []
  let unsupportedTime = false
  strip(/(?:时间不限|不限时间|不限日期|日期不限|所有时间|全部时间|不限制时间|任意时间|不限年份)/, () => timeValues.push('all'))
  // Calendar dates cannot be converted to relative windows without changing intent.
  strip(/(?:从|自)?(?:19|20)\d{2}(?:[-/]\d{1,2}[-/]\d{1,2}|年(?:\d{1,2}月(?:\d{1,2}日)?)?)(?:\s*(?:至|到|[-~—])\s*(?:19|20)\d{2}(?:[-/]\d{1,2}[-/]\d{1,2}|年(?:\d{1,2}月(?:\d{1,2}日)?)?))?(?:以来|以后|之后|以前|之前|期间)?|(?:19|20)\d{2}\s*(?:至|到|[-~—])\s*(?:19|20)\d{2}|自定义(?:日期|时间)(?:范围)?/,
    () => { unsupportedTime = true })
  strip(new RegExp(`(?:最近|近|过去|过去的)\\s*(${numberSource})?\\s*(?:个)?(天|日|周|星期|月|年)(?:内|以来|之内)?`, 'g'), match => {
    const amount = match[1] ? numberValue(match[1]) : 1
    const unit = match[2]!
    const days = amount * ({ 天: 1, 日: 1, 周: 7, 星期: 7, 月: 30, 年: 365 }[unit] || 0)
    const value = ({ 1: 'day', 7: 'week', 30: 'month', 365: 'year' } as Record<number, string>)[days]
    if (value) timeValues.push(value)
    else unsupportedTime = true
  })
  strip(/近半年|最近半年|过去半年|本周|上周|本月|上个月|今年|去年|今天|今日|近期|最新/, () => { unsupportedTime = true })
  if (unsupportedTime) warnings.push('该时间条件暂不支持，请选择不限时间、近一天、近一周、近一月或近一年。')
  else if (new Set(timeValues).size > 1) warnings.push('出现了不同的时间条件，请确认一个时间范围。')
  else if (timeValues.length) patch.time_range = timeValues[0]!

  let anyType = false
  strip(/不限类型|类型不限|不限资料类型|资料类型不限|所有类型|全部类型|任意类型/, () => { anyType = true })
  const types = new Set<string>()
  strip(/技术文档|技术手册|技术教程|开发文档|官方文档|手册|教程/, () => types.add('technical'))
  strip(/论文/, () => types.add('paper'))
  strip(/网页文章|网页|文章/, () => types.add('article'))
  strip(/问答资料|问答文档|问答|FAQ/i, () => types.add('faq'))
  if (anyType) patch.material_type = 'all'
  else if (types.size === 1) patch.material_type = [...types][0]!
  else if (types.size > 1) warnings.push('目前一次采集支持一种资料类型，请选择一种或不限类型。')

  if (collecting) {
    patch.topic = cleanTopic(remainder)
    return { kind: 'collect', patch, warnings }
  }
  if (topicChange) return { kind: 'update', patch, warnings }
  const residue = remainder
    .replace(/^(?:把)?(?:收集数量|数量|份数|资料语言|语言|时间范围|时间|资料类型|文档类型|类型)?\s*(?:改成|改为|换成|换为|调整为|设为|设置为|改到|是|为|[:：])?\s*/, '')
    .replace(/(?:只要|优先|改成|改为|换成|换为|调整为|以及|还有|再|的|吧|就行|即可|好|和|与)|[\s,，。;；:：]/g, '')
  const hasConditions = Object.keys(patch).length > 0 || warnings.length > 0
  if (updatePrefix || fieldPrefix || (hasConditions && !residue)) {
    if (residue) warnings.push('未能明确识别修改内容；修改主题请说“主题改为…”，其余条件可直接在确认卡中选择。')
    return { kind: 'update', patch, warnings }
  }
  if (/^不限[。.!！]?$/.test(body)) return { kind: 'update', patch: {}, warnings: ['请说明是不限制语言、时间，还是资料类型。'] }
  return question()
}
