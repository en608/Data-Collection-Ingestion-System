<script setup lang="ts">
import { computed } from 'vue'
import { FileText, MessageSquare, FolderOpen, Layers3, Settings2, Plus, Menu, ChevronLeft, X } from '@lucide/vue'
import { useWorkspace } from './workspace'
import ConversationView from './components/ConversationView.vue'
import MaterialsView from './components/MaterialsView.vue'
import KnowledgeView from './components/KnowledgeView.vue'
import SettingsView from './components/SettingsView.vue'
import DocumentPreview from './components/DocumentPreview.vue'
import WorkspaceDialogs from './components/WorkspaceDialogs.vue'
const w = useWorkspace()
const title = computed(() => w.page==='chat' ? w.conversations.find(item=>item.id===w.conversationId)?.title || '新对话' : w.page==='materials'?'资料库':w.page==='settings'?'设置':'知识库')
</script>
<template>
  <div class="app-shell codex-shell" :class="{'context-open':w.mobileMenu && w.page==='chat', 'compact-workspace':w.page!=='chat'}">
    <nav class="app-rail" aria-label="主要导航">
      <button class="brand-mark" aria-label="知域首页" @click="w.go('chat')"><FileText/></button>
      <button class="rail-button" :class="{active:w.page==='chat'}" @click="w.go('chat')"><MessageSquare/><span>对话</span></button>
      <button class="rail-button" :class="{active:w.page==='materials'}" @click="w.materialJob='all';w.materialStatus='all';w.go('materials')"><FolderOpen/><span>资料库</span></button>
      <button class="rail-button" :class="{active:w.page==='library'||w.page==='topics'}" @click="w.go('library')"><Layers3/><span>知识库</span></button>
      <div class="rail-bottom"><button class="rail-button" :class="{active:w.page==='settings'}" @click="w.go('settings')"><Settings2/><span>设置</span></button><span class="rail-avatar" title="个人工作空间">知</span></div>
    </nav>
    <button v-if="w.mobileMenu && w.page==='chat'" class="context-scrim" aria-label="关闭侧边栏" @click="w.mobileMenu=false"></button>
    <aside v-if="w.page==='chat'" class="context-sidebar" aria-label="工作区侧边栏">
      <div class="context-brand"><strong>知域</strong><button class="icon-button mobile-context-toggle" aria-label="收起侧边栏" @click="w.mobileMenu=false"><ChevronLeft :size="18"/></button></div>
      <button class="new-chat" :disabled="w.sending || w.interpreting || w.submitting" @click="w.newConversation();w.mobileMenu=false"><Plus :size="18"/>新对话</button>
      <template v-if="w.page==='chat'">
        <div class="context-label">最近对话</div><p v-if="!w.conversations.length" class="context-empty">新的探索，从这里开始。</p>
        <button v-for="item in w.conversations" :key="item.id" class="context-link history-link" :class="{active:item.id===w.conversationId}" :disabled="w.sending || w.interpreting || w.submitting" @click="w.openConversation(item.id)"><MessageSquare :size="15"/><span>{{item.title}}</span></button>
      </template>
    </aside>
    <section class="workspace-main">
      <header class="workspace-topbar"><button v-if="w.page==='chat'" class="icon-button mobile-context-toggle" aria-label="打开侧边栏" @click="w.mobileMenu=!w.mobileMenu"><Menu :size="19"/></button><h1>{{title}}</h1><div class="topbar-actions"><span class="worker-state" :class="{online:w.config?.worker.online}">{{w.config?.worker.online?'后台在线':'后台未就绪'}}</span></div></header>
      <div v-if="w.error" class="alert alert-error" role="alert"><span>{{w.error}}</span><button v-if="w.config?.missing_config.length" class="text-link" @click="w.go('settings')">前往设置</button><button v-else class="text-link" @click="w.reconnect()">重试连接</button><button class="icon-button" aria-label="关闭错误提示" @click="w.error=''"><X :size="16"/></button></div>
      <div v-if="w.notice" class="workspace-notice" role="status"><span>{{w.notice}}</span><button class="icon-button" aria-label="关闭提示" @click="w.notice=''"><X :size="15"/></button></div>
      <main class="workspace-body" :class="{'chat-workspace':w.page==='chat'}">
        <ConversationView v-if="w.page==='chat'" :w="w"/>
        <MaterialsView v-else-if="w.page==='materials'" :w="w"/>
        <KnowledgeView v-else-if="w.page==='library'||w.page==='topics'" :w="w"/>
        <SettingsView v-else :w="w"/>
      </main>
    </section>
    <div v-if="w.drawer && w.page!=='materials'" class="drawer-overlay" @click.self="w.closeDrawer()"><section class="detail-drawer" role="dialog" aria-modal="true" aria-label="资料详情"><DocumentPreview :w="w"/></section></div>
    <WorkspaceDialogs :w="w"/>
  </div>
</template>

<style scoped>
.app-shell.compact-workspace { grid-template-columns: var(--rail-width) minmax(0, 1fr); }
</style>
