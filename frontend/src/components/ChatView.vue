<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { apiFetch, uploadTempMedia } from '../api'
import { useI18n } from '../i18n'
import BotLogo from './BotLogo.vue'
import ExecutionTree from './ExecutionTree.vue'
import FontScaleControl from './FontScaleControl.vue'

marked.setOptions({ breaks: true, gfm: true })

interface PendingAttachment {
  localId: string
  uploadId: string | null
  name: string
  sizeBytes: number
  mediaType: 'image' | 'video' | 'pdf' | 'document'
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
    reconnecting?: boolean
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
  sudoConfigured?: boolean
}>()

const emit = defineEmits<{
  (e: 'send', payload: { prompt: string; upload_ids?: string[]; model?: string; effort?: string; mode?: string }): void
  (e: 'stop'): void
  (e: 'update-chat', fields: Record<string, any>): void
  (e: 'delete-chat'): void
  (e: 'toggle-sidebar'): void
  (e: 'toggle-inspector'): void
  (e: 'open-chats-page'): void
  (e: 'open-sudo-vault'): void
  (e: 'quick-start', payload: { prompt: string; upload_ids?: string[] }): void
}>()

const { localePreference, t, setLocale } = useI18n()

const draft = ref('')
const scrollEl = ref<HTMLElement | null>(null)
const textareaEl = ref<HTMLTextAreaElement | null>(null)
const fileInputEl = ref<HTMLInputElement | null>(null)
const settingsMenuRef = ref<HTMLElement | null>(null)
const settingsOpen = ref(false)
const advancedOpen = ref(false)

watch(settingsOpen, (open) => {
  if (!open) advancedOpen.value = false
})
const copiedConvId = ref(false)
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

const activeWorkspaceShort = computed(() => {
  const p = selectedWorkspace.value || ''
  const parts = p.split('/').filter(Boolean)
  return parts[parts.length - 1] || p
})

function renderMd(raw: string): string {
  const html = marked.parse(raw || '') as string
  return DOMPurify.sanitize(html)
}

function fmtTokens(usage: any): string {
  if (!usage || !usage.total_tokens) return ''
  const tk = Number(usage.total_tokens)
  return tk >= 1000 ? `${(tk / 1000).toFixed(1)}K tok` : `${tk} tok`
}

function fmtSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return `${bytes} B`
}

function scrollToBottom(force = false) {
  nextTick(() => {
    const el = scrollEl.value
    if (!el) return
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    if (force || distFromBottom < 220) {
      el.scrollTop = el.scrollHeight
    }
  })
}

watch(() => props.messages.length, () => scrollToBottom(true))
watch(() => props.streaming.content, () => scrollToBottom(false))
watch(() => props.streaming.steps.length, () => scrollToBottom(false))

function autoResizeTextarea() {
  const el = textareaEl.value
  if (!el) return
  el.style.height = 'auto'
  const maxH = 280
  const next = Math.min(el.scrollHeight, maxH)
  el.style.height = `${Math.max(42, next)}px`
}

watch(draft, () => {
  nextTick(autoResizeTextarea)
})

function mediaIcon(mediaType?: string): string {
  if (mediaType === 'video') return '🎬'
  if (mediaType === 'image') return '🖼'
  if (mediaType === 'pdf') return '📕'
  return '📄'
}

function fileExtBadge(name: string, mediaType?: string): string {
  const idx = name.lastIndexOf('.')
  if (idx > 0 && idx < name.length - 1) {
    return name.slice(idx + 1, idx + 6).toUpperCase()
  }
  return mediaType === 'pdf' ? 'PDF' : 'FILE'
}

function handleGlobalKeydown(e: KeyboardEvent) {
  if (e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === 'o') {
    e.preventDefault()
    globalDetailOpen.value = !globalDetailOpen.value
  } else if (e.key === 'Escape' && settingsOpen.value) {
    settingsOpen.value = false
  }
}

function handleOutsideClick(e: MouseEvent) {
  if (!settingsOpen.value) return
  if (settingsMenuRef.value && !settingsMenuRef.value.contains(e.target as Node)) {
    settingsOpen.value = false
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleGlobalKeydown)
  document.addEventListener('mousedown', handleOutsideClick)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleGlobalKeydown)
  document.removeEventListener('mousedown', handleOutsideClick)
  for (const pf of pendingFiles.value) {
    pf.abort?.()
    if (pf.previewUrl) URL.revokeObjectURL(pf.previewUrl)
  }
})

async function copyConvId() {
  if (!props.chat?.agy_conversation_id) return
  try {
    await navigator.clipboard.writeText(props.chat.agy_conversation_id)
    copiedConvId.value = true
    setTimeout(() => {
      copiedConvId.value = false
    }, 1500)
  } catch {
    // ignore clipboard errors
  }
}

function triggerFilePicker() {
  fileInputEl.value?.click()
}

const ALLOWED_FILE_EXT_RE =
  /\.(jpe?g|png|webp|gif|bmp|heic|avif|svg|mp4|webm|mov|m4v|mkv|avi|3gp|pdf|txt|md|markdown|rst|rtf|csv|tsv|doc|docx|xls|xlsx|ppt|pptx|odt|ods|odp|epub|tex|json|jsonl|ndjson|yaml|yml|toml|xml|ini|cfg|conf|env|log|properties|ics|vcf|diff|patch|html|htm|css|scss|less|js|mjs|cjs|jsx|ts|tsx|vue|svelte|py|rb|php|go|rs|java|kt|swift|c|cc|cpp|h|hpp|cs|sql|sh|bash|zsh|ps1|graphql|proto|tf|hcl)$/i
const BLOCKED_FILE_EXT_RE = /\.(exe|dll|so|dylib|msi|dmg|iso|apk|deb|rpm|com|bat|cmd|bin|img)$/i

const FILE_ACCEPT_ATTR =
  'image/*,video/*,.pdf,.txt,.md,.markdown,.rst,.rtf,.csv,.tsv,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.odt,.ods,.odp,.epub,.tex,.json,.jsonl,.yaml,.yml,.toml,.xml,.ini,.cfg,.conf,.env,.log,.html,.htm,.css,.scss,.js,.jsx,.ts,.tsx,.vue,.py,.rb,.php,.go,.rs,.java,.kt,.swift,.c,.cpp,.h,.cs,.sql,.sh,.diff,.patch'

function enqueueFiles(files: FileList | File[]) {
  const arr = Array.from(files || [])
  for (const file of arr) {
    const isBlocked = BLOCKED_FILE_EXT_RE.test(file.name)
    const isImg = file.type.startsWith('image/') || /\.(jpe?g|png|webp|gif|bmp|heic|avif|svg)$/i.test(file.name)
    const isVid = file.type.startsWith('video/') || /\.(mp4|webm|mov|m4v|mkv|avi|3gp)$/i.test(file.name)
    const isPdf = file.type === 'application/pdf' || /\.pdf$/i.test(file.name)
    const isDoc =
      !isBlocked &&
      (file.type.startsWith('text/') ||
        ALLOWED_FILE_EXT_RE.test(file.name) ||
        file.type.includes('json') ||
        file.type.includes('xml') ||
        file.type.includes('officedocument') ||
        file.type.includes('msword') ||
        file.type.includes('ms-excel') ||
        file.type.includes('ms-powerpoint'))

    const localId = `${Date.now()}-${Math.random().toString(16).slice(2, 8)}`
    const previewUrl = isImg ? URL.createObjectURL(file) : null
    const detectedType: PendingAttachment['mediaType'] = isImg
      ? 'image'
      : isVid
        ? 'video'
        : isPdf
          ? 'pdf'
          : 'document'

    const item: PendingAttachment = {
      localId,
      uploadId: null,
      name: file.name,
      sizeBytes: file.size,
      mediaType: detectedType,
      previewUrl,
      status: 'uploading',
      progress: 0,
      loadedBytes: 0,
      error: null,
    }

    if (isBlocked || (!isImg && !isVid && !isPdf && !isDoc)) {
      item.status = 'error'
      item.error = t.value.chat.onlyMediaSupported
      pendingFiles.value.push(item)
      continue
    }

    if (file.size > props.maxUploadMb * 1024 * 1024) {
      item.status = 'error'
      item.error = t.value.chat.maxSizeErr(props.maxUploadMb)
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
        target.error = err?.message || t.value.chat.uploadFailed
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

function renameActiveChat() {
  if (!props.chat) return
  settingsOpen.value = false
  const next = window.prompt(t.value.chat.renameTitle, props.chat.title)
  if (next && next.trim() && next.trim() !== props.chat.title) {
    emit('update-chat', { title: next.trim() })
  }
}

function confirmDeleteActive() {
  if (!props.chat) return
  settingsOpen.value = false
  if (window.confirm(t.value.chat.confirmDelete(props.chat.title))) {
    emit('delete-chat')
  }
}
</script>

<template>
  <section class="main-pane">
    <!-- Clean Single-Row Topbar -->
    <header class="topbar">
      <div class="topbar-left">
        <button class="btn btn-ghost mobile-only icon-btn" :title="t.common.menu" @click="emit('toggle-sidebar')">☰</button>

        <template v-if="chat">
          <div class="topbar-chat-title" :title="chat.title">
            {{ chat.title }}
          </div>
          <span v-if="activeWorkspaceShort" class="pill topbar-ws-pill" :title="selectedWorkspace">
            📁 {{ activeWorkspaceShort }}
          </span>
        </template>
        <div v-else class="topbar-chat-title">{{ t.chat.newChat }}</div>
      </div>

      <div class="topbar-right">
        <!-- Global Font Size UI Trick -->
        <FontScaleControl compact />

        <!-- Collapsible Settings Dropdown Menu -->
        <div ref="settingsMenuRef" class="settings-menu-wrap">
          <button
            type="button"
            class="btn settings-trigger-btn"
            :class="settingsOpen ? 'btn-primary' : 'btn-ghost'"
            :aria-expanded="settingsOpen"
            @click="settingsOpen = !settingsOpen"
          >
            <span>⚙</span>
            <span class="settings-btn-label">{{ t.chat.settings }}</span>
            <span class="caret">{{ settingsOpen ? '▴' : '▾' }}</span>
          </button>

          <div v-if="settingsOpen" class="settings-dropdown" role="menu">
            <template v-if="chat">
              <div class="dropdown-section">
                <div class="dropdown-section-title">{{ t.chat.chatSettings }}</div>

                <label class="dropdown-field">
                  <span class="dropdown-label">{{ t.chat.workspace }}</span>
                  <select v-model="selectedWorkspace" class="select-sm dropdown-select">
                    <option v-for="ws in workspaces" :key="ws.path" :value="ws.path">📁 {{ ws.name }}</option>
                  </select>
                </label>

                <label class="dropdown-field">
                  <span class="dropdown-label">{{ t.chat.model }}</span>
                  <select v-model="selectedModel" class="select-sm dropdown-select">
                    <option value="">{{ t.chat.defaultModel(defaultModel) }}</option>
                    <option v-for="m in models" :key="m.id" :value="m.id">{{ m.label }}</option>
                  </select>
                </label>

                <div class="dropdown-field">
                  <span class="dropdown-label">{{ t.chat.mode }}</span>
                  <div class="mode-seg">
                    <button
                      v-for="m in ['accept-edits', 'auto', 'plan']"
                      :key="m"
                      type="button"
                      class="mode-seg-btn"
                      :class="{ active: selectedMode === m }"
                      @click="selectedMode = m"
                    >
                      {{ m }}
                    </button>
                  </div>
                </div>
              </div>
            </template>

            <div class="dropdown-section">
              <div class="dropdown-section-title">{{ t.chat.appearanceAndFlow }}</div>

              <div class="dropdown-row">
                <span class="dropdown-row-label">{{ t.font.label }}</span>
                <FontScaleControl />
              </div>

              <button
                type="button"
                class="dropdown-action"
                @click="globalDetailOpen = !globalDetailOpen"
              >
                <span>{{ globalDetailOpen ? t.chat.hideDetails : t.chat.showDetails }}</span>
                <span class="pill pill-xs" :class="globalDetailOpen ? 'pill-blue' : ''">
                  {{ globalDetailOpen ? t.common.on : 'Ctrl+O' }}
                </span>
              </button>
            </div>

            <div class="dropdown-section">
              <div class="dropdown-section-title">{{ t.chat.tools }}</div>

              <button
                type="button"
                class="dropdown-action"
                @click="emit('toggle-inspector'); settingsOpen = false"
              >
                <span>⚙ {{ t.chat.agentPanel }}</span>
                <span class="pill pill-xs" :class="inspectorOpen ? 'pill-blue' : ''">
                  {{ inspectorOpen ? t.common.on : t.common.open }}
                </span>
              </button>

              <button
                type="button"
                class="dropdown-action"
                @click="emit('open-chats-page'); settingsOpen = false"
              >
                <span>🗂 {{ t.chat.recentChatsPage }}</span>
                <span class="dropdown-hint">→</span>
              </button>

              <button
                type="button"
                class="dropdown-action"
                @click="emit('open-sudo-vault'); settingsOpen = false"
              >
                <span>🔐 {{ t.chat.sudoVault }}</span>
                <span class="pill pill-xs" :class="sudoConfigured ? 'pill-green' : ''">
                  {{ sudoConfigured ? t.common.configured : t.common.notConfigured }}
                </span>
              </button>

              <button
                v-if="chat?.agy_conversation_id"
                type="button"
                class="dropdown-action"
                :title="chat.agy_conversation_id"
                @click="copyConvId"
              >
                <span>🔗 {{ t.chat.sessionId }}</span>
                <span class="pill pill-blue pill-xs mono-id">
                  {{ copiedConvId ? t.common.copied : chat.agy_conversation_id.slice(0, 8) }}
                </span>
              </button>
            </div>

            <div class="dropdown-section dropdown-advanced-section">
              <button
                type="button"
                class="dropdown-disclosure-btn"
                :aria-expanded="advancedOpen"
                @click="advancedOpen = !advancedOpen"
              >
                <span>{{ t.chat.advancedSettings }}</span>
                <span class="caret">{{ advancedOpen ? '▴' : '▸' }}</span>
              </button>

              <div v-if="advancedOpen" class="dropdown-advanced-body">
                <div class="dropdown-row">
                  <span class="dropdown-row-label">{{ t.chat.interfaceLanguage }}</span>
                  <div class="lang-seg">
                    <button
                      type="button"
                      class="lang-seg-btn"
                      :class="{ active: localePreference === 'auto' }"
                      @click="setLocale('auto')"
                    >
                      {{ t.common.auto }}
                    </button>
                    <button
                      type="button"
                      class="lang-seg-btn"
                      :class="{ active: localePreference === 'tr' }"
                      @click="setLocale('tr')"
                    >
                      TR
                    </button>
                    <button
                      type="button"
                      class="lang-seg-btn"
                      :class="{ active: localePreference === 'en' }"
                      @click="setLocale('en')"
                    >
                      EN
                    </button>
                  </div>
                </div>
                <div class="dropdown-subhint">{{ t.chat.languageAutoHint }}</div>
              </div>
            </div>

            <div v-if="chat" class="dropdown-section dropdown-danger-zone">
              <button
                type="button"
                class="dropdown-action"
                @click="renameActiveChat"
              >
                <span>✏️ {{ t.chat.renameChat }}</span>
              </button>
              <button
                type="button"
                class="dropdown-action danger"
                @click="confirmDeleteActive"
              >
                <span>🗑 {{ t.chat.deleteThisChat }}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </header>

    <!-- Messages -->
    <div ref="scrollEl" class="messages-scroll">
      <div v-if="!chat || (messages.length === 0 && !streaming.active)" class="empty-state">
        <div class="empty-hero-logo">
          <BotLogo :size="80" :animated="true" :glow="true" uid="empty-hint" />
        </div>
        <h2>{{ t.chat.emptyTitle }}</h2>
        <div class="quick-grid">
          <button
            v-for="qp in t.chat.quickPrompts"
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
                  <span>{{ mediaIcon(att.media_type) }}</span>
                  <span class="msg-att-name">{{ att.name }}</span>
                  <span class="msg-att-size">{{ fmtSize(att.size_bytes) }}</span>
                  <span v-if="att.cleaned" class="att-cleaned-tag" :title="t.chat.cleanedTooltip">{{ t.chat.cleanedTag }}</span>
                  <span v-else class="att-live-tag">{{ t.chat.tempTag }}</span>
                </span>
              </div>
              <div class="user-msg-text">{{ msg.content }}</div>
            </template>
            <template v-else>
              <div class="msg-header">
                <span class="msg-sender">AGY</span>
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
          <div class="msg-bubble streaming-bubble">
            <div class="msg-header">
              <span class="streaming-badge">
                <span class="pulse-dot running"></span>
                {{ streaming.reconnecting ? t.chat.reconnecting : t.chat.working }}{{ streaming.steps.length ? ` · ${streaming.steps.length} ${t.tree.stepsWord}` : streaming.toolsCount ? ` · ${streaming.toolsCount} ${t.chat.toolsWord}` : '' }}
              </span>
              <button class="btn btn-danger btn-xs" @click="emit('stop')">
                ■ {{ t.chat.stop }}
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
            <div v-else class="streaming-placeholder">
              {{ streaming.activeStatus || t.chat.thinking }}
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Spacious 4-5 Line Composer with Universal Paper-Plane Send Icon -->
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
          :accept="FILE_ACCEPT_ATTR"
          multiple
          hidden
          @change="onFileInputChange"
        />

        <!-- Pending media upload tray with live progress bars -->
        <div v-if="pendingFiles.length" class="upload-section">
          <div class="upload-summary-bar">
            <span>
              {{ pendingFiles.length }} {{ t.chat.filesCount }} · {{ fmtSize(totalPendingBytes) }}
              <template v-if="isUploadingAny"> · {{ t.chat.totalUploading(totalUploadPercent) }}</template>
              <template v-else-if="readyUploadIds.length"> · {{ t.chat.readyAutoDelete }}</template>
            </span>
            <button type="button" class="mini-link danger-link" @click="removeAllPending">
              {{ t.chat.clearAll }}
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
              <div v-else class="upload-thumb upload-thumb-doc" :class="`type-${pf.mediaType}`">
                <span class="upload-thumb-icon">{{ mediaIcon(pf.mediaType) }}</span>
                <span class="upload-thumb-ext">{{ fileExtBadge(pf.name, pf.mediaType) }}</span>
              </div>

              <div class="upload-info">
                <div class="upload-name" :title="pf.name">{{ pf.name }}</div>
                <div class="upload-meta">
                  <template v-if="pf.status === 'uploading'">
                    {{ t.chat.uploadingPct(pf.progress) }} · {{ fmtSize(pf.loadedBytes) }} / {{ fmtSize(pf.sizeBytes) }}
                  </template>
                  <template v-else-if="pf.status === 'ready'">
                    <span class="status-ready">{{ t.chat.readyShort }}</span> · {{ fmtSize(pf.sizeBytes) }} · {{ t.chat.deletedAfterReview }}
                  </template>
                  <template v-else>
                    <span class="status-err">{{ pf.error || t.common.error }}</span>
                  </template>
                </div>
                <div v-if="pf.status === 'uploading'" class="upload-prog-track">
                  <div class="upload-prog-fill" :style="{ width: `${pf.progress}%` }"></div>
                </div>
              </div>

              <button
                type="button"
                class="upload-remove-btn"
                :title="t.chat.removeOrCancel"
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
            :title="t.chat.attachTooltip(maxUploadMb)"
            :aria-label="t.chat.attachLabel"
            @click="triggerFilePicker"
          >
            <!-- Universal Paperclip Attachment Icon (Files, PDF, Images, Videos) -->
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48" />
            </svg>
          </button>

          <textarea
            ref="textareaEl"
            v-model="draft"
            class="composer-input"
            rows="1"
            :aria-label="t.chat.inputAriaLabel"
            :disabled="streaming.active"
            @input="autoResizeTextarea"
            @keydown="onKeydown"
            @paste="onPaste"
          ></textarea>

          <button
            v-if="streaming.active"
            type="button"
            class="btn btn-danger composer-icon-send-btn"
            :title="t.chat.stopTitle"
            :aria-label="t.chat.stopTitle"
            @click="emit('stop')"
          >
            <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true">
              <rect x="5" y="5" width="14" height="14" rx="2.5" />
            </svg>
          </button>
          <button
            v-else
            type="button"
            class="btn btn-primary composer-icon-send-btn"
            :disabled="!canSend"
            :title="isUploadingAny ? t.chat.uploadingTitle : t.chat.sendTitle"
            :aria-label="isUploadingAny ? t.chat.uploadingTitle : t.chat.sendTitle"
            @click="handleSend"
          >
            <!-- Spinner while files upload -->
            <svg v-if="isUploadingAny" class="spin-icon" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true">
              <circle cx="12" cy="12" r="9" opacity="0.25" />
              <path d="M21 12a9 9 0 0 0-9-9" stroke-linecap="round" />
            </svg>
            <!-- Universal paper-plane Send icon -->
            <svg v-else viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M22 2 11 13" />
              <path d="M22 2 15 22 11 13 2 9 22 2z" />
            </svg>
          </button>
        </div>
      </div>
    </div>
  </section>
</template>
