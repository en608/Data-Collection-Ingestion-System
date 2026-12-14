import { computed, ref } from 'vue'
import { request } from './api.ts'
import type { Config } from './types'

export function useServiceStatus(signal: AbortSignal) {
  const config = ref<Config | null>(null)
  const connected = ref(false)
  let lastChecked = 0
  let current = 0

  async function refreshConfig() {
    const generation = ++current
    lastChecked = Date.now()
    try {
      const result = await request<Config>('/config', { signal })
      if (generation === current && !signal.aborted) {
        config.value = result
        connected.value = true
      }
    } catch (error) {
      if (generation !== current || signal.aborted) return
      connected.value = false
      throw error
    }
  }

  const maxResults = computed(() => Math.max(1, Math.min(20, config.value?.limits.max_results || 20)))
  const collectionSetupMessage = computed(() => {
    if (!connected.value) return '尚未连接服务，请检查服务状态。'
    const current = config.value
    if (current?.binding_error) return current.binding_error
    const missing = [!current?.capabilities.search && '搜索服务', !current?.capabilities.knowledge && 'RAGFlow 知识库', !current?.capabilities.crawl && '网页解析依赖'].filter(Boolean)
    return missing.length ? '请先在设置中完成' + missing.join('、') + '的接入。' : ''
  })
  return { config, connected, refreshConfig, maxResults, collectionSetupMessage, due: () => Date.now() - lastChecked >= 15000 }
}
