<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronDown, Database, FileText, FolderTree, X } from '@lucide/vue'
import type { ChatScope, Document, Topic } from '../types'
import TopicPicker from './TopicPicker.vue'

const props = defineProps<{ scope: ChatScope; topicIds: string[]; documentIds: string[]; topics: Topic[]; documents: Document[]; disabled: boolean }>()
const emit = defineEmits<{ 'update:scope': [value: ChatScope]; 'update:topicIds': [value: string[]]; 'update:documentIds': [value: string[]] }>()
const expanded = ref(false)
const query = ref('')
const readyDocuments = computed(() => props.documents.filter(item => item.status === 'ready'))
const filteredDocuments = computed(() => readyDocuments.value.filter(item => item.title.toLowerCase().includes(query.value.toLowerCase())))
const label = computed(() => props.scope === 'all' ? '全部可用资料' : props.scope === 'topics' ? `指定主题 · ${props.topicIds.length} 个` : `指定文档 · ${props.documentIds.length} 份`)
const incomplete = computed(() => props.scope === 'topics' ? !props.topicIds.length : props.scope === 'documents' ? !props.documentIds.length : false)
function changeScope(scope: ChatScope) { emit('update:scope', scope); expanded.value = scope !== 'all' }
function toggleDocument(id: string) { emit('update:documentIds', props.documentIds.includes(id) ? props.documentIds.filter(value => value !== id) : [...props.documentIds, id]) }
</script>

<template>
  <div class="scope-selector" :class="{ incomplete }">
    <div class="scope-selector-top"><span class="scope-label"><Database :size="13" />检索范围</span><div class="scope-tabs"><button type="button" :class="{ active: scope === 'all' }" :disabled="disabled" @click="changeScope('all')">全部资料</button><button type="button" :class="{ active: scope === 'topics' }" :disabled="disabled" @click="changeScope('topics')">按主题</button><button type="button" :class="{ active: scope === 'documents' }" :disabled="disabled" @click="changeScope('documents')">按文档</button></div><button v-if="scope !== 'all'" type="button" class="scope-expand" :disabled="disabled" @click="expanded = !expanded">{{ label }}<ChevronDown :size="13" :class="{ rotated: expanded }" /></button></div>
    <div v-if="expanded && scope !== 'all'" class="scope-options">
      <div class="scope-options-heading"><span>{{ scope === 'topics' ? '可选择多个主题，检索这些主题关联的可用文档。' : '只在勾选的可用文档中查找答案。' }}</span><button type="button" class="icon-button" aria-label="收起范围选择" @click="expanded = false"><X :size="13" /></button></div>
      <TopicPicker v-if="scope === 'topics'" :topics="topics" :model-value="topicIds" :disabled="disabled" compact @update:model-value="emit('update:topicIds', $event)" />
      <template v-else><input v-model="query" class="scope-document-search" placeholder="搜索可用文档" aria-label="搜索问答范围中的文档" :disabled="disabled" /><div class="scope-document-list"><label v-for="item in filteredDocuments" :key="item.id"><input type="checkbox" :checked="documentIds.includes(item.id)" :disabled="disabled" @change="toggleDocument(item.id)" /><FileText :size="13" /><span>{{ item.title }}</span></label><p v-if="!filteredDocuments.length">{{ readyDocuments.length ? '没有匹配的文档。' : '当前没有可用于问答的文档。' }}</p></div></template>
    </div>
    <p v-if="incomplete" class="scope-warning">请至少选择一个{{ scope === 'topics' ? '主题' : '文档' }}后再发送问题。</p>
  </div>
</template>
