<script setup lang="ts">
import { ChevronLeft, ChevronRight } from '@lucide/vue'
defineProps<{ page: number; total: number; unit: string; hasNext: boolean; loading: boolean }>()
defineEmits<{ turn: [direction: number] }>()
</script>

<template>
  <nav class="list-pager" aria-label="列表分页">
    <span aria-live="polite">共 {{ total }} {{ unit }}</span>
    <div v-if="page > 1 || hasNext">
      <button type="button" aria-label="上一页" :disabled="loading || page < 2" @click="$emit('turn', -1)"><ChevronLeft :size="15" />上一页</button>
      <span>第 {{ page }} 页</span>
      <button type="button" aria-label="下一页" :disabled="loading || !hasNext" @click="$emit('turn', 1)">下一页<ChevronRight :size="15" /></button>
    </div>
  </nav>
</template>

<style scoped>
.list-pager, .list-pager div, .list-pager button { display: flex; align-items: center; gap: 8px; }
.list-pager { flex-wrap: wrap; justify-content: space-between; padding: 12px 16px; border-top: 1px solid #edf0f2; color: #646b74; font-size: 12px; }
.list-pager button { border: 1px solid #dfe2e5; border-radius: 7px; background: white; color: #303238; font-size: 12px; line-height: 1.5; padding: 7px 9px; gap: 2px; }
.list-pager button:hover:not(:disabled) { background: #f5f6f7; }
.list-pager button:disabled { opacity: .45; cursor: not-allowed; }
@media (max-width: 600px) {
  .list-pager { padding: 10px; }
  .list-pager div { gap: 6px; }
  .list-pager button { padding: 7px 5px; }
}
</style>
