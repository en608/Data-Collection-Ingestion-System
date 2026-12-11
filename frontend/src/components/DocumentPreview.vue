<script setup lang="ts">
import { computed } from 'vue'
import { BookOpen, CircleAlert, Download, ExternalLink, FileText, Layers3, LoaderCircle, X } from '@lucide/vue'
import type { Workspace } from '../workspace'
import '../library-views.css'

const props = withDefaults(defineProps<{ w: Workspace; inline?: boolean }>(), { inline: false })
const detail = computed(() => props.w.drawer)
</script>

<template>
  <section class="lv-preview" :class="{ 'lv-preview-inline': inline }" aria-label="资料内容预览">
    <template v-if="detail">
      <header class="lv-preview-heading">
        <div><p class="lv-eyebrow">{{ detail.kind }}</p><h2>{{ detail.title }}</h2></div>
        <button type="button" class="lv-icon-button" aria-label="关闭资料预览" @click="w.closeDrawer"><X :size="18" /></button>
      </header>
      <div class="lv-preview-source"><span>{{ w.domain(detail.url) }}</span><a v-if="w.safeUrl(detail.url)" :href="w.safeUrl(detail.url)" target="_blank" rel="noopener noreferrer">查看来源 <ExternalLink :size="13" /></a></div>
      <div v-if="detail.canShowChunks || detail.hasFile" class="lv-preview-tabs" aria-label="内容视图">
        <button type="button" :aria-pressed="!detail.view || detail.view === 'content'" :class="{ active: !detail.view || detail.view === 'content' }" :disabled="detail.loading" @click="detail.view = 'content'"><FileText :size="14" />正文</button>
        <button v-if="detail.canShowChunks" type="button" :aria-pressed="detail.view === 'chunks'" :class="{ active: detail.view === 'chunks' }" :disabled="detail.loading" @click="w.showChunks"><Layers3 :size="14" />片段</button>
        <button v-if="detail.hasFile" type="button" :aria-pressed="detail.view === 'file'" :class="{ active: detail.view === 'file' }" :disabled="detail.loading" @click="w.showOriginalFile"><FileText :size="14" />{{ detail.fileMime === 'application/pdf' ? '原始 PDF' : '原文件' }}</button>
      </div>
      <div v-if="detail.loading" class="lv-empty lv-preview-empty" role="status"><LoaderCircle class="lv-spin" :size="24" /><p>正在读取{{ detail.view === 'chunks' ? '文档片段' : detail.view === 'file' ? '原文件' : '正文' }}…</p></div>
      <div v-else-if="detail.view === 'file'" class="lv-preview-file">
        <div v-if="detail.fileError" class="lv-empty lv-preview-error" role="alert"><CircleAlert :size="22" /><p>{{ detail.fileError }}</p><button type="button" class="lv-button" @click="w.showOriginalFile">重新读取</button></div>
        <template v-else-if="detail.fileUrl">
          <div class="lv-file-toolbar"><span>{{ detail.fileName || '原始文件' }}</span><a :href="detail.fileUrl" :download="detail.fileName || 'original-file'"><Download :size="14" />下载</a></div>
          <iframe v-if="detail.fileMime === 'application/pdf'" :src="detail.fileUrl" title="原始 PDF 预览" class="lv-pdf"></iframe>
          <div v-else class="lv-empty"><FileText :size="26" /><h3>原文件已获取</h3><p>此格式暂不支持页面内预览，请下载后查看。</p></div>
        </template>
        <div v-else class="lv-empty"><p>尚未取得原文件。</p><button type="button" class="lv-button" @click="w.showOriginalFile">重新读取</button></div>
      </div>
      <div v-else-if="detail.view === 'chunks'" class="lv-preview-scroll">
        <div v-if="detail.chunkError" class="lv-empty lv-preview-error" role="alert"><CircleAlert :size="22" /><p>{{ detail.chunkError }}</p><button type="button" class="lv-button" @click="w.showChunks">重新读取</button></div>
        <template v-else>
          <p class="lv-preview-note">来自知识库的实际片段，请结合原文核对上下文。</p>
          <p class="lv-chunk-count">共 {{ detail.chunkTotal ?? 0 }} 个片段，显示 {{ detail.chunks?.length ?? 0 }} 个（最多 50 个）</p>
          <article v-for="chunk in detail.chunks" :key="chunk.position" class="lv-chunk">
            <header><span>片段 {{ chunk.position }}</span><span v-if="!chunk.enabled" class="lv-badge lv-neutral">已停用</span></header>
            <p>{{ chunk.content }}</p>
          </article>
          <div v-if="!detail.chunks?.length" class="lv-empty"><p>尚未读取到可用片段。</p></div>
        </template>
      </div>
      <div v-else class="lv-preview-scroll lv-original-text">{{ detail.content || '暂无正文内容。' }}</div>
      <footer class="lv-preview-footer"><BookOpen :size="14" /><span>以原文为依据，核对内容后再使用。</span></footer>
    </template>
    <div v-else class="lv-empty lv-preview-empty"><BookOpen :size="29" :stroke-width="1.4" /><h3>在这里查看原文</h3><p>点击左侧资料标题，查看正文、原文件或知识库片段。</p></div>
  </section>
</template>
