<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ArrowLeft, ArrowRight, FileText, FolderOpen, LoaderCircle, Pencil, RefreshCw, Search, X } from '@lucide/vue'
import type { Workspace } from '../workspace'
import type { Material } from '../types'
import DocumentPreview from './DocumentPreview.vue'
import ListPager from './ListPager.vue'
import '../library-views.css'

const props = defineProps<{ w: Workspace }>()
const previewPanel = ref<HTMLElement | null>(null)
const review = ref<HTMLDialogElement>()
const choices = computed(() => props.w.selectedRows)
const filtered = computed(() => !!props.w.materialQuery.trim() || props.w.materialStatus !== 'all' || props.w.materialJob !== 'all')
const canSubmit = computed(() => choices.value.length > 0 && choices.value.length <= 20
  && !props.w.importing && props.w.connected && !props.w.catalogLoading && !props.w.catalogFailed)
const pendingCount = computed(() => choices.value.filter(item => item.quality_status === 'pending').length)
const visibleChoices = computed(() => props.w.materialCatalog.filter(props.w.eligible))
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
  if (item.document_id && !item.can_reselect) { const status = item.document_status; return status ? props.w.statusLabel(status) : '已提交入库' }
  if (item.quality_status === 'pending') return '待核验'
  if (item.quality_status === 'eligible') return item.can_reselect ? '可重新提交' : '可入库'
  return '不符合采集要求'
}
function badge(item: Material) {
  if (item.document_id && !item.can_reselect) return 'lv-neutral'
  return item.quality_status === 'eligible' ? 'lv-success' : item.quality_status === 'pending' ? 'lv-warning' : 'lv-neutral'
}
async function openPreview(item: Material) {
  review.value?.close()
  await props.w.preview('material', item)
  await nextTick()
  if (window.innerWidth < 1000) previewPanel.value?.scrollIntoView({ block: 'start', behavior: 'smooth' })
}
function confirmImport() {
  review.value?.close()
  void props.w.importSelected(true)
}
</script>

<template>
  <section class="lv-page" aria-label="资料库">
    <header class="lv-page-heading"><div><h1>资料库</h1><p>查看采集到的原文，选择值得加入知识库的资料。</p></div><button type="button" class="lv-button" @click="w.go('chat')"><ArrowLeft :size="15" />返回对话</button></header>
    <div class="lv-toolbar">
      <label class="lv-search"><Search :size="17" /><input v-model="w.materialQuery" maxlength="200" type="search" placeholder="搜索标题或来源" aria-label="搜索采集资料" /></label>
      <select v-model="w.materialStatus" aria-label="筛选入库状态"><option value="all">全部资料</option><option value="pending">可入库</option><option value="submitted">已提交入库</option><option value="rejected">不符合采集要求</option></select>
      <button type="button" class="lv-icon-button" :disabled="w.catalogLoading" aria-label="刷新采集资料" @click="w.refreshCatalog()"><RefreshCw :size="17" :class="{ 'lv-spin': w.catalogLoading }" /></button>
    </div>
    <p v-if="w.materialJob!=='all'" class="lv-help-text">当前采集任务：{{w.jobs.find(job=>job.id===w.materialJob)?.payload.topic || '所选任务'}} <button class="lv-text-button" @click="w.materialJob='all'">查看全部任务</button></p>
    <div class="lv-content-grid">
      <section class="lv-list-panel" aria-label="采集资料列表">
        <header class="lv-list-heading"><label class="lv-select-all"><input type="checkbox" :checked="allVisibleSelected" :indeterminate="someVisibleSelected && !allVisibleSelected" :disabled="!visibleChoices.length || w.importing" @change="toggleVisible" /><span>选择本页</span></label><span>{{ w.catalogTotal }} 份资料</span></header>
        <div v-if="w.initialLoading || (w.catalogLoading && !w.materialCatalog.length)" class="lv-empty" role="status"><LoaderCircle :size="26" class="lv-spin" /><p>正在读取资料…</p></div>
        <div v-else-if="w.catalogFailed" class="lv-empty" role="status"><h3>暂时无法读取资料</h3><button type="button" class="lv-button" @click="w.refreshCatalog()">重试</button></div>
        <div v-else-if="!w.materialCatalog.length" class="lv-empty"><FolderOpen :size="34" :stroke-width="1.4" /><h3>{{ filtered ? '没有符合条件的资料' : '从一次资料收集开始' }}</h3><p>{{ filtered ? '试试其他关键词，或清除筛选条件。' : '在对话中描述你想了解的领域，采集结果会保存在这里。' }}</p><button v-if="filtered" type="button" class="lv-button" @click="w.clearMaterialFilters()">清除筛选</button><button v-else type="button" class="lv-button" @click="w.go('chat')">去对话中收集 <ArrowRight :size="15" /></button></div>
        <div v-else class="lv-material-list">
          <article v-for="item in w.materialCatalog" :key="item.id" class="lv-material-row" :class="{ selected: w.selected.has(item.id) && w.eligible(item), previewed: w.drawer?.materialId === item.id, unavailable: !w.eligible(item) && !item.document_id }">
            <input type="checkbox" :checked="w.selected.has(item.id) && w.eligible(item)" :disabled="!w.eligible(item) || w.importing" :aria-label="`选择资料：${item.title}`" @change="w.toggleMaterial(item.id)" />
            <FileText class="lv-file-icon" :size="24" :stroke-width="1.5" />
            <div class="lv-document-info"><button type="button" class="lv-title-button" @click="openPreview(item)">{{ item.title }}</button><p class="lv-meta">{{ w.languageName(item.detected_language) }} · {{ w.typeName(item.content_type) }} · {{ w.domain(item.url) }}</p><p class="lv-meta">发表时间：{{ item.published_at ? w.shortDate(item.published_at) : '待核验' }}<span v-if="item.has_file"> · {{ item.file_name || '原文件' }}</span></p><p v-if="item.quality_notes?.length" class="lv-quality-note">{{ item.quality_notes.join('；') }}</p></div>
            <div class="lv-material-actions"><span class="lv-badge" :class="badge(item)">{{ label(item) }}</span><button type="button" class="lv-icon-button" :disabled="w.importing" :aria-label="`编辑资料信息：${item.title}`" title="核对资料类型和解析方式" @click="w.openEditor('material', item)"><Pencil :size="15" /></button></div>
          </article>
        </div>
        <ListPager v-if="w.materialCatalog.length" :page="w.catalogPage" :total="w.catalogTotal" unit="份资料" :has-next="w.catalogNext" :loading="w.catalogLoading" @turn="w.turnCatalog" />
      </section>
      <div ref="previewPanel" class="lv-preview-column"><DocumentPreview :w="w" inline /></div>
    </div>
    <footer class="lv-selection-bar">
      <div>
        <strong aria-live="polite">已选择 {{ choices.length }} 份<span v-if="w.hiddenCount">（本页外 {{ w.hiddenCount }} 份）</span></strong>
        <button v-if="choices.length" type="button" class="lv-text-button" :disabled="w.importing" @click="review?.showModal()">查看清单</button>
        <button v-if="choices.length" type="button" class="lv-text-button" :disabled="w.importing" @click="w.selected = new Set()">取消选择</button>
      </div>
      <button type="button" class="lv-button lv-primary" :disabled="!canSubmit" @click="w.hiddenCount ? review?.showModal() : w.importSelected()">
        <LoaderCircle v-if="w.importing" :size="15" class="lv-spin" />
        {{ w.importing ? '正在提交…' : w.hiddenCount ? '核对并加入知识库' : '将 ' + choices.length + ' 份资料加入知识库' }}
        <ArrowRight v-if="!w.importing" :size="16" />
      </button>
    </footer>
    <dialog ref="review" class="selection-review" aria-labelledby="selection-review-title">
      <header>
        <h2 id="selection-review-title">入库清单 · {{ choices.length }} 份</h2>
        <button type="button" class="lv-icon-button" aria-label="关闭清单" @click="review?.close()"><X :size="18" /></button>
      </header>
      <div class="review-list">
        <p v-if="!choices.length" class="lv-help-text">还没有选择资料。</p>
        <div v-for="item in choices" :key="item.id" class="review-item">
          <div>
            <button type="button" class="lv-title-button" @click="openPreview(item)">{{ item.title }}</button>
            <p class="lv-meta">{{ w.domain(item.url) }} · {{ label(item) }} · {{ w.parserName(item.parser_id) }}</p>
          </div>
          <button type="button" class="lv-text-button" :aria-label="'移除资料 ' + item.title" @click="w.toggleMaterial(item.id)">移除</button>
        </div>
      </div>
      <footer>
        <button type="button" class="lv-button" @click="review?.close()">返回</button>
        <button type="button" class="lv-button lv-primary" :disabled="!canSubmit" @click="confirmImport">确认加入 {{ choices.length }} 份资料</button>
      </footer>
    </dialog>
    <p class="lv-help-text">每次最多提交 20 份。未入库资料不会参与知识库问答。<span v-if="pendingCount">所选资料中 {{ pendingCount }} 份待核验，提交解析后仍需检查。</span><span v-else>入库后还需完成解析与核验。</span></p>
  </section>
</template>

<style scoped>
.lv-selection-bar > div { flex-wrap: wrap; }
.selection-review { width: min(520px, 91vw); max-height: 80dvh; padding: 0 20px; margin: auto; border: 0; border-radius: 15px; color: #25282b; }
.selection-review[open] { display: flex; flex-direction: column; }
.selection-review::backdrop { background: #19212b55; }
.selection-review header, .selection-review footer, .review-item { display: flex; align-items: center; gap: 16px; justify-content: space-between; padding: 14px 0; }
.selection-review h2 { margin: 0; font-size: 17px; }
.selection-review footer { justify-content: flex-end; }
.review-list { overflow: auto; overscroll-behavior: contain; border-block: 1px solid #edf0f2; }
.review-item > div { min-width: 0; overflow-wrap: anywhere; }
.review-item + .review-item { border-top: 1px solid #edf0f2; }
@media (max-width: 620px) {
  .lv-selection-bar .lv-text-button { padding-left: 0; }
}
</style>
