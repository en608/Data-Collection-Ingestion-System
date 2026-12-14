<script setup lang="ts">
import { computed, ref } from 'vue'
import { Activity, ArrowLeft, BookOpen, Database, Globe, LockKeyhole, RefreshCw, Sparkles } from '@lucide/vue'
import type { Workspace } from '../workspace'
import '../library-views.css'

const props = defineProps<{ w: Workspace }>()
const refreshing = ref(false)
const services = [
  { name: 'Tavily 搜索', capability: 'search', icon: Globe, keys: 'TAVILY_API_KEY', detail: '搜索与采集主题相关的网页和文档。', guidance: '填写自己的 Tavily 搜索服务密钥。' },
  { name: 'Crawl4AI 网页抓取', capability: 'crawl', icon: BookOpen, keys: 'Crawl4AI', detail: '提取网页正文与结构，保留可核对的原文。', guidance: '运行环境需安装 Crawl4AI 与浏览器依赖；此状态仅表示后端检测到了 Crawl4AI 包。' },
  { name: 'RAGFlow 知识库', capability: 'knowledge', icon: Database, keys: 'RAGFLOW_API_BASE / RAGFLOW_API_KEY / RAGFLOW_DATASET_ID', detail: '解析文档、建立索引并检索知识库片段。', guidance: '使用项目兼容的 RAGFlow v1.0.0-rc3。已有资料时，更换实例或 Dataset 需使用新的业务空间。' },
  { name: '回答模型', capability: 'llm', icon: Sparkles, keys: 'LLM_API_BASE / LLM_API_KEY / LLM_MODEL', detail: '根据检索到的原文证据组织回答。', guidance: '填写兼容 Chat Completions 的接口地址、密钥和模型名称。' },
] as const
const binding = computed(() => props.w.connected ? props.w.config?.binding : undefined)
const missingKeys = computed(() => props.w.config?.missing_config.filter(key => key !== 'KNOWLEDGE_SPACE_BINDING') ?? [])
const verificationTime = computed(() => {
  const value = binding.value?.verified_at
  if (!value) return ''
  return new Date(value).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'medium' })
})
function serviceStatus(capability: typeof services[number]['capability']) {
  if (!props.w.connected || !props.w.config) return '待确认'
  if (capability === 'knowledge') {
    if (binding.value?.status === 'conflict') return '绑定冲突'
    if (binding.value?.status === 'unbound') return '待绑定'
    if (binding.value?.status === 'bound') return '已绑定'
  }
  const ready = props.w.config.capabilities[capability]
  if (capability === 'crawl') return ready ? '已检测到依赖' : '待安装依赖'
  return ready ? '已配置' : '待配置'
}
async function refresh() {
  refreshing.value = true
  try {
    await props.w.refreshConfig()
    props.w.error = ''
  } catch (error) {
    props.w.connected = false
    props.w.showError(error)
  } finally {
    refreshing.value = false
  }
}
</script>

<template>
  <section class="lv-page lv-settings-page" aria-label="设置">
    <header class="lv-page-heading"><div><h1>服务配置</h1><p>查看搜索、网页抓取、知识库与回答模型的配置状态。</p></div><button type="button" class="lv-button" :disabled="refreshing" @click="refresh"><RefreshCw :size="15" :class="{ 'lv-spin': refreshing }" />{{ refreshing ? '正在刷新…' : '刷新状态' }}</button></header>
    <div class="lv-settings-services">
      <section v-for="service in services" :key="service.name" class="lv-service-card">
        <header><component :is="service.icon" :size="21" :stroke-width="1.6" /><h2>{{ service.name }}</h2><span class="lv-badge" :class="!w.connected || !w.config ? 'lv-neutral' : w.config.capabilities[service.capability] ? 'lv-success' : 'lv-warning'">{{ serviceStatus(service.capability) }}</span></header>
        <p>{{ service.detail }}</p>
        <template v-if="service.capability === 'knowledge' && binding">
          <p v-if="binding.status === 'bound'" class="lv-binding">
            空间 {{ w.config?.knowledge_space?.id }} 已绑定当前配置的 Dataset。
            <template v-if="verificationTime">{{ verificationTime }} 通过了版本、Dataset 和文档列表读取检查。刷新状态只读取上次记录。</template>
            <template v-else>已有绑定可继续使用，尚无读取权限验证记录。</template>
          </p>
          <p v-else-if="binding.status === 'unbound'" class="lv-binding">空间 {{ w.config?.knowledge_space?.id }} 的接入参数已齐备。请在服务端核对目标并运行绑定命令，再刷新状态。</p>
          <p v-else-if="binding.status === 'conflict'" class="lv-binding" role="alert">{{ w.config?.binding_error }}</p>
        </template>
        <details class="lv-configuration-detail"><summary>{{ service.capability === 'knowledge' ? '配置说明与绑定命令' : '配置说明' }}</summary><div><p>{{ service.capability === 'crawl' ? '后端运行依赖：' : '在项目根目录的 .env 中填写以下项目：' }}</p><code>{{ service.keys }}</code><p>{{ service.guidance }}</p>
          <template v-if="service.capability === 'knowledge'">
            <p>在项目根目录按部署方式选择一条命令。核对空间、实例和 Dataset 后输入 yes。命令将检查版本和读取权限，然后绑定新空间或更新同一目标的验证时间。</p>
            <p>Docker Compose</p><code>docker compose exec api python -m app.bind_space</code>
            <p>macOS 或 Linux 本地开发</p><code>PYTHONPATH=backend .venv/bin/python -m app.bind_space</code>
          </template>
        </div></details>
      </section>
      <section class="lv-service-card lv-worker-card"><header><Activity :size="21" :stroke-width="1.6" /><h2>后台任务 worker</h2><span class="lv-badge" :class="!w.connected || !w.config ? 'lv-neutral' : w.config.worker.online ? 'lv-success' : 'lv-warning'">{{ !w.connected || !w.config ? '待确认' : w.config.worker.online ? '在线' : '离线' }}</span></header><p>处理采集、文档解析与删除同步。后台任务在线，长任务才能继续执行。</p><small>{{ w.config?.worker.last_seen ? `最近心跳：${w.shortDate(w.config.worker.last_seen)}` : '尚无心跳记录' }}</small></section>
    </div>
    <div v-if="missingKeys.length" class="lv-missing-config" role="status"><strong>尚需配置</strong><div><code v-for="key in missingKeys" :key="key">{{ key }}</code></div></div>
    <details class="lv-settings-guide"><summary>如何配置服务</summary><div><p>此页面只读取配置状态。“已配置”表示参数齐备，尚不代表服务连接或调用成功。</p><ol><li>在项目根目录的 <code>.env</code> 中填写 Tavily、RAGFlow 与回答模型参数；首次配置可复制 <code>.env.example</code>，已有配置则保留原数据库密码，并使用正确的业务空间与 Dataset。</li><li>重启 API 和 worker，然后点击“刷新状态”。</li><li>首次使用新空间时按知识库卡片中的说明完成绑定，再用一篇公开资料验证采集、入库与问答流程。</li></ol><p>详细字段和步骤请查看项目中的 <code>README.md</code>、<code>.env.example</code> 与 <code>docs/ragflow-deployment.md</code>。</p></div></details>
    <footer class="lv-settings-footer"><p><LockKeyhole :size="16" />密钥由后端管理，页面不展示或保存已有密钥。</p><button type="button" class="lv-button" @click="w.go('chat')"><ArrowLeft :size="15" />返回对话</button></footer>
  </section>
</template>

<style scoped>
.lv-binding { overflow-wrap: anywhere; }
</style>
