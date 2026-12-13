<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { apiFetch, uploadTempMedia } from '../api'
import ExecutionTree from './ExecutionTree.vue'

marked.setOptions({ breaks: true, gfm: true })

interface PendingAttachment {
  localId: string
  uploadId: string | null
  name: string
  sizeBytes: number
  mediaType: 'image' | 'video'
  previewUrl: string | null
  status: 'uploading' | 'ready' | 'error'
  progress: number
  loadedBytes: number
  error: string | null
  abort?: () => void
}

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
  maxUploadMb: number
  workspaces: any[]
  inspectorOpen: boolean
}>()

const emit = defineEmits<{
  (e: 'send', payload: { prompt: string; upload_ids?: string[]; model?: string; effort?: string; mode?: string }): void
  (e: 'stop'): void
  (e: 'update-chat', fields: Record<string, any>): void
  (e: 'delete-chat'): void
  (e: 'toggle-sidebar'): void
  (e: 'toggle-inspector'): void
  (e: 'quick-start', payload: { prompt: string; upload_ids?: string[] }): void
}>()

const draft = ref('')
const scrollEl = ref<HTMLElement | null>(null)
const fileInputEl = ref<HTMLInputElement | null>(null)
const editingTitle = ref(false)
const titleDraft = ref('')
const globalDetailOpen = ref(false)
const isDragging = ref(false)
const pendingFiles = ref<PendingAttachment[]>([])

const isUploadingAny = computed(() => pendingFiles.value.some((f) => f.status === 'uploading'))
const readyUploadIds = computed(() =>
  pendingFiles.value.filter((f) => f.status === 'ready' && f.uploadId).map((f) => f.uploadId as string),
)
const totalPendingBytes = computed(() => pendingFiles.value.reduce((acc, f) => acc + f.sizeBytes, 0))
const totalLoadedBytes = computed(() =>
  pendingFiles.value.reduce((acc, f) => acc + (f.status === 'ready' ? f.sizeBytes : f.loadedBytes), 0),
)
const totalUploadPercent = computed(() =>
  totalPendingBytes.value > 0 ? Math.min(100, Math.round((totalLoadedBytes.value / totalPendingBytes.value) * 100)) : 0,
)
const canSend = computed(
  () => !props.streaming.active && !isUploadingAny.value && (Boolean(draft.value.trim()) || readyUploadIds.value.length > 0),
)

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

function fmtSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return `${bytes} B`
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
  for (const pf of pendingFiles.value) {
    pf.abort?.()
    if (pf.previewUrl) URL.revokeObjectURL(pf.previewUrl)
  }
})

function triggerFilePicker() {
  fileInputEl.value?.click()
}

function enqueueFiles(files: FileList | File[]) {
  const arr = Array.from(files || [])
  for (const file of arr) {
    const isImg = file.type.startsWith('image/') || /\.(jpe?g|png|webp|gif|bmp|heic|avif)$/i.test(file.name)
    const isVid = file.type.startsWith('video/') || /\.(mp4|webm|mov|m4v|mkv|avi|3gp)$/i.test(file.name)
    const localId = `${Date.now()}-${Math.random().toString(16).slice(2, 8)}`
    const previewUrl = isImg ? URL.createObjectURL(file) : null

    const item: PendingAttachment = {
      localId,
      uploadId: null,
      name: file.name,
      sizeBytes: file.size,
      mediaType: isVid && !isImg ? 'video' : 'image',
      previewUrl,
      status: 'uploading',
      progress: 0,
      loadedBytes: 0,
      error: null,
    }

    if (!isImg && !isVid) {
      item.status = 'error'
      item.error = 'Yalnızca resim ve video dosyaları desteklenir.'
      pendingFiles.value.push(item)
      continue
    }

    if (file.size > props.maxUploadMb * 1024 * 1024) {
      item.status = 'error'
      item.error = `En fazla ${props.maxUploadMb} MB yüklenebilir.`
      pendingFiles.value.push(item)
      continue
    }

    pendingFiles.value.push(item)

    const { promise, abort } = uploadTempMedia(file, (p) => {
      const target = pendingFiles.value.find((x) => x.localId === localId)
      if (!target) return
      target.progress = p.percent
      target.loadedBytes = p.loaded
    })
    item.abort = abort

    promise
      .then((uploaded) => {
        const target = pendingFiles.value.find((x) => x.localId === localId)
        if (!target) {
          if (uploaded?.id) apiFetch(`/api/uploads/${encodeURIComponent(uploaded.id)}`, { method: 'DELETE' }).catch(() => {})
          return
        }
        target.uploadId = uploaded.id
        target.mediaType = uploaded.media_type
        target.progress = 100
        target.loadedBytes = target.sizeBytes
        target.status = 'ready'
        target.abort = undefined
      })
      .catch((err: any) => {
        const target = pendingFiles.value.find((x) => x.localId === localId)
        if (!target) return
        target.status = 'error'
        target.error = err?.message || 'Yükleme başarısız'
        target.abort = undefined
      })
  }
}

function onFileInputChange(e: Event) {
  const input = e.target as HTMLInputElement
  if (input.files && input.files.length) {
    enqueueFiles(input.files)
  }
  input.value = ''
}

function onDrop(e: DragEvent) {
  isDragging.value = false
  if (e.dataTransfer?.files && e.dataTransfer.files.length) {
    enqueueFiles(e.dataTransfer.files)
  }
}

function onPaste(e: ClipboardEvent) {
  const items = e.clipboardData?.files
  if (items && items.length) {
    enqueueFiles(items)
  }
}

async function removePending(localId: string) {
  const idx = pendingFiles.value.findIndex((x) => x.localId === localId)
  if (idx === -1) return
  const item = pendingFiles.value[idx]
  item.abort?.()
  if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
  pendingFiles.value.splice(idx, 1)
  if (item.uploadId) {
    apiFetch(`/api/uploads/${encodeURIComponent(item.uploadId)}`, { method: 'DELETE' }).catch(() => {})
  }
}

async function removeAllPending() {
  const copy = [...pendingFiles.value]
  for (const item of copy) {
    await removePending(item.localId)
  }
}

function clearSentPending() {
  for (const pf of pendingFiles.value) {
    if (pf.previewUrl) URL.revokeObjectURL(pf.previewUrl)
  }
  pendingFiles.value = pendingFiles.value.filter((x) => x.status === 'uploading')
}

function handleSend() {
  if (!canSend.value) return
  const text = draft.value.trim()
  const uploadIds = [...readyUploadIds.value]
  draft.value = ''
  clearSentPending()

  if (!props.chat) {
    emit('quick-start', { prompt: text, upload_ids: uploadIds })
    return
  }
  emit('send', {
    prompt: text,
    upload_ids: uploadIds,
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
          Yerleşik <code>agy</code> oturumuyla doğrudan konuşun, <strong>resim veya video</strong> yükleyip inceletin (değerlendirme sonrası sunucudan otomatik silinir), canlı düşünme konu başlıklarını ve adım ağacını izleyin.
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
              <div v-if="msg.attachments && msg.attachments.length" class="msg-atts">
                <span v-for="att in msg.attachments" :key="att.id" class="msg-att-chip">
                  <span>{{ att.media_type === 'video' ? '🎬' : '🖼' }}</span>
                  <span class="msg-att-name">{{ att.name }}</span>
                  <span style="opacity: 0.75;">{{ fmtSize(att.size_bytes) }}</span>
                  <span v-if="att.cleaned" class="att-cleaned-tag" title="Geçici dosya sunucudan silindi">✓ silindi</span>
                  <span v-else class="att-live-tag">geçici</span>
                </span>
              </div>
              <div>{{ msg.content }}</div>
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

    <!-- Composer with Image/Video Upload & Progress -->
    <div
      class="composer-bar"
      :class="{ dragging: isDragging }"
      @dragover.prevent="isDragging = true"
      @dragleave.prevent="isDragging = false"
      @drop.prevent="onDrop"
    >
      <div class="composer-inner">
        <input
          ref="fileInputEl"
          type="file"
          accept="image/*,video/*"
          multiple
          hidden
          @change="onFileInputChange"
        />

        <!-- Pending media upload tray with live progress bars -->
        <div v-if="pendingFiles.length" style="display: flex; flex-direction: column; gap: 6px;">
          <div style="display: flex; align-items: center; justify-content: space-between; font-size: 11.5px; color: var(--text-muted); padding: 0 2px;">
            <span>
              {{ pendingFiles.length }} dosya · {{ fmtSize(totalPendingBytes) }}
              <template v-if="isUploadingAny"> · Toplam %{{ totalUploadPercent }} yükleniyor</template>
              <template v-else-if="readyUploadIds.length"> · Gönderime hazır (değerlendirme sonrası otomatik silinir)</template>
            </span>
            <button type="button" class="mini-link" style="color: #fca5a5;" @click="removeAllPending">
              Tümünü Temizle
            </button>
          </div>
          <div class="upload-tray">
          <div
            v-for="pf in pendingFiles"
            :key="pf.localId"
            class="upload-card"
            :class="pf.status"
          >
            <img v-if="pf.previewUrl" :src="pf.previewUrl" class="upload-thumb" alt="" />
            <div v-else class="upload-thumb upload-thumb-vid">
              {{ pf.mediaType === 'video' ? '🎬' : '🖼' }}
            </div>

            <div class="upload-info">
              <div class="upload-name" :title="pf.name">{{ pf.name }}</div>
              <div class="upload-meta">
                <template v-if="pf.status === 'uploading'">
                  Yükleniyor %{{ pf.progress }} · {{ fmtSize(pf.loadedBytes) }} / {{ fmtSize(pf.sizeBytes) }}
                </template>
                <template v-else-if="pf.status === 'ready'">
                  <span style="color: #6ee7b7;">✓ Hazır</span> · {{ fmtSize(pf.sizeBytes) }} · inceleme sonrası silinir
                </template>
                <template v-else>
                  <span style="color: #fca5a5;">{{ pf.error || 'Hata' }}</span>
                </template>
              </div>
              <div v-if="pf.status === 'uploading'" class="upload-prog-track">
                <div class="upload-prog-fill" :style="{ width: `${pf.progress}%` }"></div>
              </div>
            </div>

            <button
              type="button"
              class="upload-remove-btn"
              title="Kaldır / İptal Et"
              @click="removePending(pf.localId)"
            >
              ✕
            </button>
          </div>
          </div>
        </div>

        <div class="composer-box">
          <button
            type="button"
            class="media-attach-btn"
            :disabled="streaming.active"
            :title="`Resim veya video yükle (en fazla ${maxUploadMb} MB — AGY inceledikten sonra silinir)`"
            @click="triggerFilePicker"
          >
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <rect x="3" y="3" width="18" height="18" rx="3" />
              <circle cx="8.5" cy="8.5" r="1.5" />
              <path d="m21 15-5-5L5 21" />
            </svg>
            <span class="media-btn-label">Medya</span>
          </button>

          <textarea
            v-model="draft"
            class="composer-input"
            rows="2"
            placeholder="AGY'ye yazın veya resim/video ekleyin... (Enter gönderir)"
            :disabled="streaming.active"
            @keydown="onKeydown"
            @paste="onPaste"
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
            :disabled="!canSend"
            @click="handleSend"
          >
            {{ isUploadingAny ? 'Yükleniyor...' : 'Gönder ↑' }}
          </button>
        </div>
      </div>
    </div>
  </section>
</template>
