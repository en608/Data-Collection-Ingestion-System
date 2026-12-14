<script setup lang="ts">
import { computed } from 'vue'
import { ArrowUp, ArrowRight, Check, FileText, LoaderCircle } from '@lucide/vue'
import { answerStatusLabel, evidenceState } from '../citations'
import type { Workspace } from '../workspace'
const props = defineProps<{w:Workspace}>()
const countOptions = computed(() => [5,10,20].filter(value => value <= props.w.maxResults))
const languages = [{value:'all',label:'不限'},{value:'zh',label:'中文'},{value:'en',label:'英文'}]
const times = [{value:'all',label:'不限'},{value:'day',label:'近一天'},{value:'week',label:'近一周'},{value:'month',label:'近一月'},{value:'year',label:'近一年'}]
const types = [{value:'all',label:'不限'},{value:'paper',label:'论文'},{value:'technical',label:'技术文档'},{value:'article',label:'网页文章'},{value:'faq',label:'问答资料'}]
function setMessages(el:unknown) { props.w.messagesEl = el instanceof HTMLElement ? el : null }
function setComposer(el:unknown) { props.w.composerEl = el instanceof HTMLTextAreaElement ? el : null }
</script>
<template>
  <div :ref="setMessages" class="conversation-surface">
    <div class="conversation-column">
      <div v-if="w.loadingConversation" class="conversation-empty"><LoaderCircle class="spin" :size="22"/>正在读取对话…</div>
      <section v-else-if="!w.chatTimeline.length" class="conversation-empty simple-conversation-empty">
        <p>描述你想收集的资料，或直接向知识库提问。</p>
      </section>
      <template v-for="entry in w.chatTimeline" :key="entry.id">
        <article v-if="entry.type === 'message' && entry.message" class="chat-entry" :class="entry.message.role">
          <span v-if="entry.message.role==='assistant'" class="entry-avatar"><FileText :size="19"/></span>
          <div class="entry-body">
            <strong v-if="entry.message.role==='assistant'">知域
              <span v-if="answerStatusLabel(entry.message.answer_status)" class="answer-status">{{ answerStatusLabel(entry.message.answer_status) }}</span>
            </strong>
            <div class="entry-text">{{ entry.message.content || w.answerStatus || '正在整理回答…' }}</div>
            <div v-if="entry.message.sources.length" class="source-cards">
              <button v-for="source in entry.message.sources" :key="source.id" type="button" class="source-card"
                      :class="{ withdrawn: evidenceState(source).historical }" @click="w.previewSource(source)">
                <span class="source-number">{{ source.id }}</span>
                <div><strong>{{ source.title }}</strong><small>{{ evidenceState(source).card }}</small></div>
                <ArrowRight :size="14"/>
              </button>
            </div>
          </div>
        </article>
        <template v-else-if="entry.turn">
          <article class="chat-entry user"><div class="entry-body"><div class="entry-text">{{ entry.turn.request }}</div></div></article>
          <article class="chat-entry assistant"><span class="entry-avatar"><FileText :size="19"/></span><div class="entry-body"><strong>知域</strong>
            <template v-if="entry.turn === w.draftTurn">
              <p class="entry-text">可以。请确认采集条件，也可以直接回复修改。</p>
              <form class="collection-confirmation" @submit.prevent="w.confirmCollection()">
                <div class="confirmation-heading"><h2>确认采集条件</h2><span>目标份数，不足时会报告实际结果</span></div>
                <label class="draft-topic"><span>采集主题</span><input :value="w.form.topic" @input="w.editDraft('topic',($event.target as HTMLInputElement).value)" placeholder="例如：RAG 技术的工程实践" minlength="2" maxlength="200" required :disabled="w.submitting"/></label>
                <div class="choice-group" role="group" aria-label="收集数量"><span class="choice-label">收集数量</span><div class="choice-options"><button v-for="count in countOptions" :key="count" type="button" class="choice-button" :class="{selected:w.form.count===count}" :aria-pressed="w.form.count===count" :disabled="w.submitting" @click="w.editDraft('count',count)"><Check v-if="w.form.count===count" :size="14"/>{{count}} 份</button><label class="custom-count">自定义<input aria-label="自定义收集数量" type="number" :min="1" :max="w.maxResults" :value="w.form.count" @input="w.editDraft('count',($event.target as HTMLInputElement).value)" :disabled="w.submitting"/></label></div></div>
                <div class="choice-group" role="group" aria-label="资料语言"><span class="choice-label">资料语言</span><div class="choice-options"><button v-for="option in languages" :key="option.value" type="button" class="choice-button" :class="{selected:w.form.language===option.value}" :aria-pressed="w.form.language===option.value" @click="w.editDraft('language',option.value)" :disabled="w.submitting"><Check v-if="w.form.language===option.value" :size="14"/>{{option.label}}</button></div></div>
                <div class="choice-group" role="group" aria-label="时间范围"><span class="choice-label">时间范围</span><div class="choice-options"><button v-for="option in times" :key="option.value" type="button" class="choice-button" :class="{selected:w.form.time_range===option.value}" :aria-pressed="w.form.time_range===option.value" @click="w.editDraft('time_range',option.value)" :disabled="w.submitting"><Check v-if="w.form.time_range===option.value" :size="14"/>{{option.label}}</button></div></div>
                <div class="choice-group" role="group" aria-label="资料类型"><span class="choice-label">资料类型</span><div class="choice-options"><button v-for="option in types" :key="option.value" type="button" class="choice-button" :class="{selected:w.form.material_type===option.value}" :aria-pressed="w.form.material_type===option.value" @click="w.editDraft('material_type',option.value)" :disabled="w.submitting"><Check v-if="w.form.material_type===option.value" :size="14"/>{{option.label}}</button></div></div>
                <div v-if="entry.turn.warnings.length" class="confirmation-warning" role="alert"><p v-for="warning in entry.turn.warnings" :key="warning">{{warning}}</p></div>
                <p v-if="Number(w.form.count)<1 || Number(w.form.count)>w.maxResults || !Number.isInteger(Number(w.form.count))" class="confirmation-warning">请选择 1～{{w.maxResults}} 的整数份数。</p>
                <p class="confirmation-hint">采集完成后，先预览原文，再选择是否入库。</p>
                <p v-if="w.collectionSetupMessage" class="confirmation-warning" role="status">{{ w.collectionSetupMessage }} <button type="button" class="text-link" @click="w.go('settings')">前往设置</button></p>
                <div class="confirmation-footer"><button type="button" class="text-link" @click="w.cancelDraft()" :disabled="w.submitting">取消这次采集</button><button type="submit" class="button primary" :disabled="!w.validCollection || !w.canCollect"><LoaderCircle v-if="w.submitting" class="spin" :size="16"/>确认并开始收集<ArrowRight :size="15"/></button></div>
              </form>
            </template>
            <p v-else-if="entry.turn.cancelled" class="entry-text">这次采集已取消，尚未提交任务。</p>
            <div v-else class="collection-result">
              <div class="collection-result-heading"><strong>{{entry.turn.params.topic}}</strong><span v-if="w.jobForTurn(entry.turn)" class="status-tag" :class="w.statusClass(w.jobForTurn(entry.turn)!.status)">{{w.statusLabel(w.jobForTurn(entry.turn)!.status)}}</span></div>
              <p>目标 {{entry.turn.params.count}} 份 · {{languages.find(option=>option.value===entry.turn!.params.language)?.label}} · {{times.find(option=>option.value===entry.turn!.params.time_range)?.label || '不限时间'}} · {{types.find(option=>option.value===entry.turn!.params.material_type)?.label}}</p>
              <p v-if="w.jobForTurn(entry.turn)">{{w.jobForTurn(entry.turn)!.message}}</p>
              <div v-if="w.jobForTurn(entry.turn) && !w.terminal(w.jobForTurn(entry.turn)!)" class="progress-track" role="progressbar" :aria-valuenow="w.jobForTurn(entry.turn)!.progress" aria-valuemin="0" aria-valuemax="100"><span class="progress-fill" :style="{width:`${w.jobForTurn(entry.turn)!.progress}%`}"></span></div>
              <p v-if="w.jobForTurn(entry.turn)?.error" class="confirmation-warning">{{w.jobForTurn(entry.turn)?.error}}</p>
              <p v-if="w.jobForTurn(entry.turn)?.step_summary?.total" class="collection-count-summary">
                已完成 {{ w.jobForTurn(entry.turn)!.step_summary!.completed }} / {{ w.jobForTurn(entry.turn)!.step_summary!.total }} 个步骤
                <span v-if="w.jobForTurn(entry.turn)!.step_summary!.failed"> · {{ w.jobForTurn(entry.turn)!.step_summary!.failed }} 个失败</span>
              </p>
              <div class="simple-collection-actions">
                <button v-if="w.jobForTurn(entry.turn)?.step_summary?.retryable && w.terminal(w.jobForTurn(entry.turn)!)" type="button" class="button secondary" :disabled="w.retrying.has(entry.turn.jobId!)" @click="w.retryCollection(w.jobForTurn(entry.turn)!)">重试失败步骤</button>
                <button v-if="entry.turn.jobId" type="button" class="button secondary" @click="w.showCollectionJob({ id: entry.turn.jobId })">去资料库查看<ArrowRight :size="14"/></button>
                <button v-else type="button" class="button secondary" @click="w.go('materials')">查看资料库<ArrowRight :size="14"/></button>
                <button type="button" class="text-link" @click="w.go('library')">查看知识库</button>
              </div>
            </div>
          </div></article>
        </template>
      </template>
    </div>
  </div>
  <div class="composer-dock">
    <div class="conversation-composer simple-conversation-composer">
      <textarea :ref="setComposer" v-model="w.question" rows="2" maxlength="3000" aria-label="对话输入" placeholder="描述你想收集的资料，或直接提问…" :disabled="w.sending || w.interpreting || w.loadingConversation" @keydown="w.unifiedComposerKey"/>
      <button type="button" class="send-button" aria-label="发送消息" :disabled="!w.canSubmitComposer" :title="w.composerBlockedReason || '发送消息'" @click="w.submitComposer()"><LoaderCircle v-if="w.sending || w.interpreting" class="spin" :size="18"/><ArrowUp v-else :size="19"/></button>
    </div>
    <p class="composer-note">Enter 发送 · Shift + Enter 换行</p>
  </div>
</template>

<style scoped>
.answer-status { margin-left: 6px; color: #616772; font-size: 12px; font-weight: 400; }
.chat-entry .source-card.withdrawn { opacity: 1; }
.chat-entry .source-card.withdrawn small { color: #73572f; }
</style>
