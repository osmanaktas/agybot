<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import ExecutionTree from './ExecutionTree.vue'

marked.setOptions({ breaks: true, gfm: true })

const props = defineProps<{
  chat: any | null
  messages: any[]
  streaming: {
    active: boolean
    content: string
    thinking: string
    topics: string[]
    activeStatus: string
    toolCalls: any[]
    steps: any[]
    toolsCount: number
    startedAt: string | null
    error: string | null
  }
  models: { id: string; label: string }[]
  defaultModel: string
  defaultWorkspace: string
  workspaces: any[]
  inspectorOpen: boolean
}>()

const emit = defineEmits<{
  (e: 'send', payload: { prompt: string; model?: string; effort?: string; mode?: string }): void
  (e: 'stop'): void
  (e: 'update-chat', fields: Record<string, any>): void
  (e: 'delete-chat'): void
  (e: 'toggle-sidebar'): void
  (e: 'toggle-inspector'): void
  (e: 'quick-start', prompt: string): void
}>()

const draft = ref('')
const scrollEl = ref<HTMLElement | null>(null)
const editingTitle = ref(false)
const titleDraft = ref('')
const globalDetailOpen = ref(false)

const selectedModel = computed({
  get: () => props.chat?.model || '',
  set: (v: string) => emit('update-chat', { model: v }),
})

const selectedMode = computed({
  get: () => props.chat?.mode || 'accept-edits',
  set: (v: string) => emit('update-chat', { mode: v }),
})

const selectedWorkspace = computed({
  get: () => props.chat?.workspace || props.defaultWorkspace,
  set: (v: string) => emit('update-chat', { workspace: v }),
})

function renderMd(raw: string): string {
  const html = marked.parse(raw || '') as string
  return DOMPurify.sanitize(html)
}

function fmtTokens(usage: any): string {
  if (!usage || !usage.total_tokens) return ''
  const t = Number(usage.total_tokens)
  return t >= 1000 ? `${(t / 1000).toFixed(1)}K tok` : `${t} tok`
}

function scrollToBottom() {
  nextTick(() => {
    if (scrollEl.value) {
      scrollEl.value.scrollTop = scrollEl.value.scrollHeight
    }
  })
}

watch(() => props.messages.length, scrollToBottom)
watch(() => props.streaming.content, scrollToBottom)
watch(() => props.streaming.steps.length, scrollToBottom)

function handleGlobalKeydown(e: KeyboardEvent) {
  if (e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === 'o') {
    e.preventDefault()
    globalDetailOpen.value = !globalDetailOpen.value
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleGlobalKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleGlobalKeydown)
})

function handleSend() {
  const text = draft.value.trim()
  if (!text || props.streaming.active) return
  draft.value = ''
  if (!props.chat) {
    emit('quick-start', text)
    return
  }
  emit('send', {
    prompt: text,
    model: selectedModel.value || undefined,
    mode: selectedMode.value,
  })
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    handleSend()
  }
}

function startRename() {
  if (!props.chat) return
  titleDraft.value = props.chat.title
  editingTitle.value = true
}

function commitRename() {
  editingTitle.value = false
  if (props.chat && titleDraft.value.trim() && titleDraft.value.trim() !== props.chat.title) {
    emit('update-chat', { title: titleDraft.value.trim() })
  }
}

function confirmDeleteActive() {
  if (!props.chat) return
  if (window.confirm(`"${props.chat.title}" sohbetini silmek istediğinize emin misiniz?`)) {
    emit('delete-chat')
  }
}

const quickPrompts = [
  'Çalışma dizinindeki dosyaları incele ve projenin kısa mimari özetini çıkar.',
  'Git durumunu, son commitleri ve varsa açık değişiklikleri kontrol et.',
  'Sunucunun RAM, disk ve aktif servis durumunu özetle.',
  'Bu projedeki AGENTS.md ve mevcut yapılandırma dosyalarını oku.',
]
</script>

<template>
  <section class="main-pane">
    <!-- Topbar -->
    <header class="topbar">
      <div class="topbar-left">
        <button class="btn btn-ghost mobile-only" style="padding: 6px 10px;" @click="emit('toggle-sidebar')">☰</button>

        <template v-if="chat">
          <input
            v-if="editingTitle"
            v-model="titleDraft"
            class="input"
            style="max-width: 240px; padding: 5px 8px; font-size: 13px;"
            autofocus
            @blur="commitRename"
            @keyup.enter="commitRename"
            @keyup.esc="editingTitle = false"
          />
          <button
            v-else
            style="font-weight: 700; font-size: 14px; text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 220px;"
            title="Başlığı düzenlemek için tıklayın"
            @click="startRename"
          >
            {{ chat.title }}
          </button>
          <span v-if="chat.agy_conversation_id" class="pill pill-blue" :title="chat.agy_conversation_id">
            AGY: {{ chat.agy_conversation_id.slice(0, 8) }}
          </span>
        </template>
        <div v-else style="font-weight: 700; font-size: 14px;">Yeni Sohbet</div>
      </div>

      <div class="topbar-right">
        <select v-if="chat" v-model="selectedWorkspace" class="select-sm" title="Çalışma Dizini">
          <option v-for="ws in workspaces" :key="ws.path" :value="ws.path">📁 {{ ws.name }}</option>
        </select>

        <select v-if="chat" v-model="selectedModel" class="select-sm" title="Model Seçimi">
          <option value="">Varsayılan ({{ defaultModel }})</option>
          <option v-for="m in models" :key="m.id" :value="m.id">{{ m.label }}</option>
        </select>

        <select v-if="chat" v-model="selectedMode" class="select-sm" style="max-width: 118px;" title="Çalışma Modu">
          <option value="accept-edits">accept-edits</option>
          <option value="auto">auto</option>
          <option value="plan">plan</option>
        </select>

        <button
          class="btn"
          :class="globalDetailOpen ? 'btn-primary' : 'btn-ghost'"
          style="padding: 5px 10px; font-size: 12px;"
          title="Tüm akış ağaçlarını aç/kapat (Ctrl+O)"
          @click="globalDetailOpen = !globalDetailOpen"
        >
          {{ globalDetailOpen ? '− Detayı Gizle' : '+ Detayı Göster' }}
        </button>

        <button
          v-if="chat"
          class="btn btn-danger"
          style="padding: 5px 9px; font-size: 12px;"
          title="Bu sohbeti sil"
          @click="confirmDeleteActive"
        >
          Sil
        </button>

        <button
          class="btn"
          :class="inspectorOpen ? 'btn-primary' : 'btn-ghost'"
          style="padding: 6px 11px; font-size: 12px;"
          @click="emit('toggle-inspector')"
        >
          ⚙ Ajan &amp; Skills
        </button>
      </div>
    </header>

    <!-- Messages -->
    <div ref="scrollEl" class="messages-scroll">
      <div v-if="!chat || (messages.length === 0 && !streaming.active)" class="empty-state">
        <h2>AGYBot Çalışma Alanı</h2>
        <p>
          Yerleşik <code>agy</code> oturumuyla doğrudan konuşun, canlı düşünme konu başlıklarını ve adım ağacını (<code>Detayı Göster</code> / <code>Ctrl+O</code>) izleyin.
        </p>
        <div class="quick-grid">
          <button
            v-for="qp in quickPrompts"
            :key="qp"
            class="quick-card"
            @click="draft = qp"
          >
            {{ qp }}
          </button>
        </div>
      </div>

      <div v-else class="messages-inner">
        <div v-for="msg in messages" :key="msg.id" class="msg-wrap" :class="msg.role">
          <div class="msg-bubble">
            <template v-if="msg.role === 'user'">
              {{ msg.content }}
            </template>
            <template v-else>
              <div class="msg-header">
                <span style="font-weight: 600; color: var(--text-muted);">AGY</span>
                <span>
                  <template v-if="msg.duration_seconds">{{ msg.duration_seconds }}s</template>
                  <template v-if="fmtTokens(msg.usage)"> · {{ fmtTokens(msg.usage) }}</template>
                  <template v-if="msg.status && msg.status !== 'done'"> · {{ msg.status }}</template>
                </span>
              </div>

              <ExecutionTree
                :steps="msg.steps || []"
                :thinking="msg.thinking || ''"
                :duration-seconds="msg.duration_seconds"
                :global-expanded="globalDetailOpen"
              />

              <div class="md-body" v-html="renderMd(msg.content)"></div>
            </template>
          </div>
        </div>

        <!-- Live streaming response -->
        <div v-if="streaming.active" class="msg-wrap assistant">
          <div class="msg-bubble" style="border-color: var(--accent);">
            <div class="msg-header">
              <span style="display: inline-flex; align-items: center; gap: 6px; color: #93c5fd; font-weight: 600;">
                <span class="pulse-dot running"></span>
                AGY çalışıyor{{ streaming.toolsCount ? ` · ${streaming.toolsCount} araç` : '' }}
              </span>
              <button class="btn btn-danger" style="padding: 3px 9px; font-size: 11.5px;" @click="emit('stop')">
                ■ Durdur
              </button>
            </div>

            <ExecutionTree
              :steps="streaming.steps"
              :topics="streaming.topics"
              :thinking="streaming.thinking"
              :active="true"
              :active-status="streaming.activeStatus"
              :global-expanded="globalDetailOpen"
            />

            <div v-if="streaming.content" class="md-body" v-html="renderMd(streaming.content)"></div>
            <div v-else style="color: var(--text-dim); font-size: 12.5px; margin-top: 6px;">
              {{ streaming.activeStatus || 'Düşünüyor...' }}
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Composer -->
    <div class="composer-bar">
      <div class="composer-inner">
        <div class="composer-box">
          <textarea
            v-model="draft"
            class="composer-input"
            rows="2"
            placeholder="AGY'ye talimat yazın... (Enter gönderir, Shift+Enter yeni satır)"
            :disabled="streaming.active"
            @keydown="onKeydown"
          ></textarea>

          <button
            v-if="streaming.active"
            class="btn btn-danger"
            style="padding: 8px 14px;"
            @click="emit('stop')"
          >
            ■ Durdur
          </button>
          <button
            v-else
            class="btn btn-primary"
            style="padding: 8px 16px;"
            :disabled="!draft.trim()"
            @click="handleSend"
          >
            Gönder ↑
          </button>
        </div>
      </div>
    </div>
  </section>
</template>
