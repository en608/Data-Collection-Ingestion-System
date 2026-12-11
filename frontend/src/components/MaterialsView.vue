<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ArrowLeft, ArrowRight, FileText, FolderOpen, LoaderCircle, Pencil, RefreshCw, Search } from '@lucide/vue'
import type { Workspace } from '../workspace'
import type { Material } from '../types'
import DocumentPreview from './DocumentPreview.vue'
import '../library-views.css'

const props = defineProps<{ w: Workspace }>()
const previewPanel = ref<HTMLElement | null>(null)
const choices = computed(() => props.w.materialCatalog.filter(item => props.w.eligible(item) && props.w.selected.has(item.id)))
const pendingCount = computed(() => choices.value.filter(item => item.quality_status === 'pending').length)
const visibleChoices = computed(() => props.w.filteredCatalog.filter(props.w.eligible))
const allVisibleSelected = computed(() => visibleChoices.value.length > 0 && visibleChoices.value.every(item => props.w.selected.has(item.id)))
const someVisibleSelected = computed(() => visibleChoices.value.some(item => props.w.selected.has(item.id)))
function toggleVisible() {
  const next = new Set(props.w.selected)
  if (allVisibleSelected.value) {
    for (const item of visibleChoices.value) next.delete(item.id)
  } else {
    let omitted = false
    for (const item of visibleChoices.value) {
      if (next.has(item.id)) continue
      if (next.size < 20) next.add(item.id)
      else omitted = true
    }
    if (omitted) props.w.announce('一次最多选择 20 份资料，已保留其他勾选；其余资料可分批入库。')
  }
  props.w.selected = next
}
function label(item: Material) {
  if (item.document_id && !item.can_reselect) { const status = props.w.documents.find(doc => doc.id === item.document_id)?.status || item.document_status; return status ? props.w.statusLabel(status) : '已提交入库' }
  if (item.quality_status === 'pending') return '待核验'
  if (item.quality_status === 'eligible') return item.can_reselect ? '可重新提交' : '可入库'
  return '不符合采集要求'
}
function badge(item: Material) {
  if (item.document_id && !item.can_reselect) return 'lv-neutral'
  return item.quality_status === 'eligible' ? 'lv-success' : item.quality_status === 'pending' ? 'lv-warning' : 'lv-neutral'
}
async function openPreview(item: Material) {
  await props.w.preview('material', item)
  await nextTick()
  if (window.innerWidth < 1000) previewPanel.value?.scrollIntoView({ block: 'start', behavior: 'smooth' })
}
function clearFilters() { props.w.materialJob = 'all'; props.w.materialQuery = ''; props.w.materialLanguage = 'all'; props.w.materialType = 'all'; props.w.materialStatus = 'all'; props.w.materialTopic = 'all' }
</script>

<template>
  <section class="lv-page" aria-label="资料库">
    <header class="lv-page-heading"><div><h1>资料库</h1><p>查看采集到的原文，选择值得加入知识库的资料。</p></div><button type="button" class="lv-button" @click="w.go('chat')"><ArrowLeft :size="15" />返回对话</button></header>
    <div class="lv-toolbar">
      <label class="lv-search"><Search :size="17" /><input v-model="w.materialQuery" type="search" placeholder="搜索标题或来源" aria-label="搜索采集资料" /></label>
      <select v-model="w.materialStatus" aria-label="筛选入库状态"><option value="all">全部资料</option><option value="pending">可入库</option><option value="submitted">已提交入库</option><option value="rejected">不符合采集要求</option></select>
      <button type="button" class="lv-icon-button" :disabled="w.catalogLoading" aria-label="刷新采集资料" @click="w.refreshCatalog().catch(w.showError)"><RefreshCw :size="17" :class="{ 'lv-spin': w.catalogLoading }" /></button>
    </div>
    <p v-if="w.materialJob!=='all'" class="lv-help-text">当前采集任务：{{w.jobs.find(job=>job.id===w.materialJob)?.payload.topic || '所选任务'}} <button class="lv-text-button" @click="w.materialJob='all'">查看全部任务</button></p>
    <div class="lv-content-grid">
      <section class="lv-list-panel" aria-label="采集资料列表">
        <header class="lv-list-heading"><label class="lv-select-all"><input type="checkbox" :checked="allVisibleSelected" :indeterminate="someVisibleSelected && !allVisibleSelected" :disabled="!visibleChoices.length || w.importing" @change="toggleVisible" /><span>选择当前结果</span></label><span>{{ w.filteredCatalog.length }} 份资料</span></header>
        <div v-if="w.catalogLoading && !w.materialCatalog.length" class="lv-empty" role="status"><LoaderCircle :size="26" class="lv-spin" /><p>正在整理采集记录…</p></div>
        <div v-else-if="!w.filteredCatalog.length" class="lv-empty"><FolderOpen :size="34" :stroke-width="1.4" /><h3>{{ w.materialCatalog.length ? '没有符合条件的资料' : '从一次资料收集开始' }}</h3><p>{{ w.materialCatalog.length ? '试试其他关键词，或清除筛选条件。' : '在对话中描述你想了解的领域，采集结果会保存在这里。' }}</p><button v-if="w.materialCatalog.length" type="button" class="lv-button" @click="clearFilters">清除筛选</button><button v-else type="button" class="lv-button" @click="w.go('chat')">去对话中收集 <ArrowRight :size="15" /></button></div>
        <div v-else class="lv-material-list">
          <article v-for="item in w.filteredCatalog" :key="item.id" class="lv-material-row" :class="{ selected: w.selected.has(item.id) && w.eligible(item), previewed: w.drawer?.materialId === item.id, unavailable: !w.eligible(item) && !item.document_id }">
            <input type="checkbox" :checked="w.selected.has(item.id) && w.eligible(item)" :disabled="!w.eligible(item) || w.importing" :aria-label="`选择资料：${item.title}`" @change="w.toggleMaterial(item.id)" />
            <FileText class="lv-file-icon" :size="24" :stroke-width="1.5" />
            <div class="lv-document-info"><button type="button" class="lv-title-button" @click="openPreview(item)">{{ item.title }}</button><p class="lv-meta">{{ w.languageName(item.detected_language) }} · {{ w.typeName(item.content_type) }} · {{ w.domain(item.url) }}</p><p class="lv-meta">发表时间：{{ item.published_at ? w.shortDate(item.published_at) : '待核验' }}<span v-if="item.has_file"> · {{ item.file_name || '原文件' }}</span></p><p v-if="item.quality_notes?.length" class="lv-quality-note">{{ item.quality_notes.join('；') }}</p></div>
            <div class="lv-material-actions"><span class="lv-badge" :class="badge(item)">{{ label(item) }}</span><button type="button" class="lv-icon-button" :disabled="w.importing" :aria-label="`编辑资料信息：${item.title}`" title="核对资料类型和解析方式" @click="w.openEditor('material', item)"><Pencil :size="15" /></button></div>
          </article>
        </div>
        <p class="lv-list-note">展示最近 100 次采集任务中的资料；资料数以实际保留结果为准。</p>
      </section>
      <div ref="previewPanel" class="lv-preview-column"><DocumentPreview :w="w" inline /></div>
    </div>
    <footer class="lv-selection-bar"><div><strong>已选择 {{ choices.length }} 份</strong><button v-if="w.selected.size" type="button" class="lv-text-button" :disabled="w.importing" @click="w.selected = new Set()">取消选择</button></div><button type="button" class="lv-button lv-primary" :disabled="!choices.length || choices.length > 20 || w.importing || !w.connected" @click="w.importSelected"><LoaderCircle v-if="w.importing" :size="15" class="lv-spin" />{{ w.importing ? '正在提交…' : `将 ${choices.length} 份资料加入知识库` }}<ArrowRight v-if="!w.importing" :size="16" /></button></footer>
    <p class="lv-help-text">每次最多提交 20 份。未入库资料不会参与知识库问答。<span v-if="pendingCount">所选资料中 {{ pendingCount }} 份待核验，提交解析后仍需检查。</span><span v-else>入库后还需完成解析与核验。</span></p>
  </section>
</template>
