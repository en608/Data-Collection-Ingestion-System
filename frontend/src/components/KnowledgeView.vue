<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowLeft, ArrowRight, BookOpen, ChevronRight, Database, FileText, Layers3, LoaderCircle, RefreshCw, Search, Trash2 } from '@lucide/vue'
import type { Workspace } from '../workspace'
import type { Config, Document } from '../types'
import '../knowledge-view.css'

const props = defineProps<{ w: Workspace }>()
const showFiles = ref(false)
const query = ref('')
const status = ref('all')
const refreshing = ref(false)
const spaceName = computed(() => {
  const config = props.w.config as (Config & { knowledge_space?: { name?: string } }) | null
  const name = config?.knowledge_space?.name?.trim()
  return name === '我的资料库' ? '默认知识库' : name || '当前知识库'
})
const latestImport = computed(() => props.w.liveDocuments.reduce((latest, item) => {
  const timestamp = Date.parse(item.created_at)
  return Number.isFinite(timestamp) && timestamp > latest ? timestamp : latest
}, 0))
const filteredDocuments = computed(() => {
  const keyword = query.value.trim().toLocaleLowerCase()
  return props.w.liveDocuments.filter(item => {
    const matchesQuery = !keyword || `${item.title} ${item.file_name || ''}`.toLocaleLowerCase().includes(keyword)
    const matchesStatus = status.value === 'all'
      || (status.value === 'processing' && ['queued', 'importing', 'indexing', 'deleting'].includes(item.status))
      || (status.value === 'failed' && ['failed', 'uncertain', 'delete_failed'].includes(item.status))
      || item.status === status.value
    return matchesQuery && matchesStatus
  })
})
const dateFormatter = new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
function formatDate(value: string | number) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : dateFormatter.format(date)
}
const busy = (item: Document) => props.w.sending || props.w.documentBusy.has(item.id) || item.status === 'deleting'
async function refresh() {
  refreshing.value = true
  try { await props.w.refreshDocuments() } catch (error) { props.w.showError(error) }
  finally { refreshing.value = false }
}
async function previewChunks(item: Document) {
  await props.w.preview('document', item)
  if (props.w.drawer?.documentId === item.id && props.w.drawer.canShowChunks) await props.w.showChunks()
}
function clearFilters() { query.value = ''; status.value = 'all' }
</script>

<template>
  <section class="kb-page" aria-label="知识库">
    <template v-if="!showFiles">
      <header class="kb-heading">
        <h1>知识库</h1>
        <button type="button" class="kb-button" :disabled="refreshing || w.initialLoading || !w.config" @click="refresh"><RefreshCw :size="15" :class="{ 'kb-spin': refreshing }" />刷新</button>
      </header>
      <div v-if="w.initialLoading || (!w.config && w.connected)" class="kb-empty" role="status"><LoaderCircle :size="26" class="kb-spin" /><p>正在读取知识库…</p></div>
      <div v-else-if="!w.config" class="kb-empty" role="status"><Database :size="32" :stroke-width="1.5" /><h2>暂时无法读取知识库</h2><p>连接恢复后即可查看文件。</p><button type="button" class="kb-button" @click="w.reconnect">重新连接</button></div>
      <div v-else class="kb-cards">
        <button type="button" class="kb-card" :aria-label="`打开${spaceName}文件列表`" @click="showFiles = true">
          <span class="kb-card-top"><span class="kb-card-icon"><Database :size="24" :stroke-width="1.6" /></span><ChevronRight :size="18" class="kb-card-chevron" /></span>
          <strong>{{ spaceName }}</strong>
          <span class="kb-card-count"><FileText :size="15" />{{ w.liveDocuments.length }} 个文件</span>
          <span class="kb-card-date">{{ latestImport ? `最近入库 ${formatDate(latestImport)}` : '暂无文件' }}</span>
        </button>
      </div>
    </template>

    <template v-else>
      <nav class="kb-breadcrumb" aria-label="知识库导航"><button type="button" @click="showFiles = false"><ArrowLeft :size="15" />知识库</button><ChevronRight :size="14" /><span>{{ spaceName }}</span></nav>
      <header class="kb-heading kb-files-heading"><div><h1>文件列表</h1><p>解析完成并通过核验的文档可用于问答。</p></div></header>
      <div class="kb-toolbar">
        <label class="kb-search"><Search :size="17" /><input v-model="query" type="search" aria-label="搜索文件名称" placeholder="搜索文件名称" /></label>
        <select v-model="status" aria-label="筛选文件状态"><option value="all">全部状态</option><option value="ready">可用于问答</option><option value="processing">处理中</option><option value="review">需检查</option><option value="failed">失败或待核对</option></select>
        <button type="button" class="kb-button" :disabled="refreshing || w.initialLoading" @click="refresh"><RefreshCw :size="15" :class="{ 'kb-spin': refreshing }" /><span>刷新</span></button>
      </div>
      <div class="kb-table-panel">
        <div v-if="w.initialLoading" class="kb-empty" role="status"><LoaderCircle :size="26" class="kb-spin" /><p>正在读取文件…</p></div>
        <template v-else-if="filteredDocuments.length">
          <div class="kb-table-scroll" role="region" aria-label="知识库文件表，可横向滚动" tabindex="0">
            <table class="kb-table">
              <thead><tr><th scope="col">名称</th><th scope="col">入库日期</th><th scope="col">分块数</th><th scope="col">解析方式</th><th scope="col">状态</th><th scope="col">操作</th></tr></thead>
              <tbody>
                <tr v-for="item in filteredDocuments" :key="item.id">
                  <td class="kb-name-cell"><button type="button" class="kb-file-name" :title="item.title" @click="w.preview('document', item)"><FileText :size="18" :stroke-width="1.6" /><span>{{ item.title }}</span></button></td>
                  <td class="kb-date-cell">{{ formatDate(item.created_at) }}</td>
                  <td>{{ item.chunk_count ?? '—' }}</td>
                  <td>{{ w.parserName(item.parser_id) }}</td>
                  <td><span class="kb-status" :class="`kb-status-${w.statusClass(item.status)}`" :title="item.error || undefined"><span class="kb-status-dot" />{{ w.statusLabel(item.status) }}</span></td>
                  <td><div class="kb-actions">
                    <button type="button" class="kb-icon-button" :aria-label="`查看原文：${item.title}`" title="查看原文" @click="w.preview('document', item)"><BookOpen :size="16" /></button>
                    <button v-if="['ready', 'review'].includes(item.status)" type="button" class="kb-icon-button" :aria-label="`查看分块：${item.title}`" title="查看分块" @click="previewChunks(item)"><Layers3 :size="16" /></button>
                    <button v-if="item.status === 'review'" type="button" class="kb-text-button" :disabled="busy(item)" @click="w.openReview(item)">核验</button>
                    <button v-if="['failed', 'uncertain', 'delete_failed'].includes(item.status)" type="button" class="kb-text-button" :disabled="busy(item)" @click="w.retryDocument(item)">{{ w.documentBusy.has(item.id) ? '提交中' : '重试' }}</button>
                    <button type="button" class="kb-icon-button kb-delete" :disabled="busy(item) || w.deleting" :aria-label="`删除文件：${item.title}`" title="删除文件" @click="w.deleteTarget = item"><Trash2 :size="16" /></button>
                  </div></td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="kb-table-count">共 {{ filteredDocuments.length }} 个文件</p>
        </template>
        <div v-else class="kb-empty"><FileText :size="32" :stroke-width="1.4" /><h2>{{ w.liveDocuments.length ? '没有符合条件的文件' : '知识库还没有文件' }}</h2><p>{{ w.liveDocuments.length ? '尝试其他关键词或状态。' : '在对话中收集资料，确认后即可入库。' }}</p><button v-if="w.liveDocuments.length" type="button" class="kb-button" @click="clearFilters">清除筛选</button><button v-else type="button" class="kb-button" @click="w.go('chat')">去收集资料<ArrowRight :size="15" /></button></div>
      </div>
    </template>
  </section>
</template>
