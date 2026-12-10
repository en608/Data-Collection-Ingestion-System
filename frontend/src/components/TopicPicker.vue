<script setup lang="ts">
import { computed } from 'vue'
import { Check, FolderTree } from '@lucide/vue'
import type { Topic } from '../types'

const props = withDefaults(defineProps<{ topics: Topic[]; modelValue: string[]; disabled?: boolean; emptyText?: string; compact?: boolean }>(), { emptyText: '还没有主题，先创建一个主题。' })
const emit = defineEmits<{ 'update:modelValue': [value: string[]] }>()
const ordered = computed(() => {
  const result: { topic: Topic; depth: number }[] = [], seen = new Set<string>()
  const visit = (parent: string | null, depth: number) => {
    for (const topic of props.topics.filter(item => (item.parent_id || null) === parent).sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))) {
      if (seen.has(topic.id)) continue
      seen.add(topic.id); result.push({ topic, depth }); visit(topic.id, depth + 1)
    }
  }
  visit(null, 0)
  for (const topic of props.topics) if (!seen.has(topic.id)) { seen.add(topic.id); result.push({ topic, depth: 0 }); visit(topic.id, 1) }
  return result
})
function toggle(id: string) {
  if (props.disabled) return
  emit('update:modelValue', props.modelValue.includes(id) ? props.modelValue.filter(value => value !== id) : [...props.modelValue, id])
}
</script>

<template>
  <div v-if="!topics.length" class="topic-picker-empty"><FolderTree :size="16" />{{ emptyText }}</div>
  <div v-else class="topic-picker" :class="{ compact }">
    <button v-for="{ topic, depth } in ordered" :key="topic.id" type="button" class="topic-choice" :class="{ selected: modelValue.includes(topic.id) }" :disabled="disabled" :aria-pressed="modelValue.includes(topic.id)" :title="topic.aliases?.length ? `别名：${topic.aliases.join('、')}` : topic.name" @click="toggle(topic.id)">
      <span class="topic-choice-check"><Check v-if="modelValue.includes(topic.id)" :size="10" /></span><span v-if="depth" class="topic-depth">{{ '›'.repeat(Math.min(depth, 3)) }}</span>{{ topic.name }}
    </button>
  </div>
</template>
