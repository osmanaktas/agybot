<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { apiFetch, getToken, onUnauthorized, setToken, streamChatEvents, streamGlobalEvents } from './api'
import { useI18n } from './i18n'
import LoginView from './components/LoginView.vue'
import ChatSidebar from './components/ChatSidebar.vue'
import ChatView from './components/ChatView.vue'
import ChatsPage from './components/ChatsPage.vue'
import AgentInspector from './components/AgentInspector.vue'
import SudoVaultModal from './components/SudoVaultModal.vue'

const { t } = useI18n()
const authenticated = ref(false)
const checkingAuth = ref(true)

const currentView = ref<'chat' | 'chats'>('chat')
const chats = ref<any[]>([])
const activeChatId = ref<string | null>(null)
const activeChat = ref<any | null>(null)
const messages = ref<any[]>([])
const brainFiles = ref<any[]>([])

const overview = ref<any | null>(null)
const defaultWorkspace = ref('')
const maxUploadMb = ref(95)
const usage = ref<any | null>(null)
const loadingUsage = ref(false)
const models = ref<{ id: string; label: string }[]>([])
const defaultModel = ref('Gemini 4 Hydrogen (Medium)')
const skills = ref<any[]>([])
const rules = ref<any[]>([])
const nativeConvs = ref<any[]>([])
const loadingNative = ref(false)

const sidebarOpen = ref(false)
const inspectorOpen = ref(window.innerWidth > 1280)
const sudoModalOpen = ref(false)

function handleSudoUpdated(st: any) {
  if (overview.value) {
    overview.value = { ...overview.value, sudo_vault: st }
  }
}

const streaming = reactive({
  active: false,
  reconnecting: false,
  content: '',
  thinking: '',
  topics: [] as string[],
  activeStatus: '',
  toolCalls: [] as any[],
  steps: [] as any[],
  toolsCount: 0,
  startedAt: null as string | null,
  error: null as string | null,
})

let streamCtrl: AbortController | null = null
let globalCtrl: AbortController | null = null
let fallbackSyncTimer: number | null = null
let lastStreamActivityAt = 0
let lastResumeSyncAt = 0
let syncingChatRest = false

function syncUrl(view: 'chat' | 'chats', chatId: string | null, replace = false) {
  try {
    const url = new URL(window.location.href)
    if (view === 'chats') {
      url.searchParams.set('view', 'chats')
      url.searchParams.delete('chat')
    } else {
      url.searchParams.delete('view')
      if (chatId) {
        url.searchParams.set('chat', chatId)
      } else {
        url.searchParams.delete('chat')
      }
    }
    const next = `${url.pathname}${url.search}`
    if (replace) {
      window.history.replaceState({}, '', next)
    } else if (`${window.location.pathname}${window.location.search}` !== next) {
      window.history.pushState({}, '', next)
    }
  } catch {
    // ignore history errors
  }
}

function handlePopState() {
  if (!authenticated.value) return
  const params = new URLSearchParams(window.location.search)
  const v = params.get('view')
  const cid = params.get('chat')
  if (v === 'chats') {
    currentView.value = 'chats'
    sidebarOpen.value = false
  } else {
    currentView.value = 'chat'
    if (cid && cid !== activeChatId.value) {
      selectChat(cid, false)
    }
  }
}

function openChatsPage() {
  currentView.value = 'chats'
  sidebarOpen.value = false
  syncUrl('chats', null)
  loadChats()
}

function openChatView() {
  currentView.value = 'chat'
  sidebarOpen.value = false
  syncUrl('chat', activeChatId.value)
}

function startGlobalSync() {
  globalCtrl?.abort()
  globalCtrl = streamGlobalEvents(
    (ev) => {
      if (ev.type === 'sync' && Array.isArray(ev.active_runs)) {
        const byId = new Map(ev.active_runs.map((r: any) => [r.chat_id, r]))
        chats.value = chats.value.map((c) => {
          const r: any = byId.get(c.id)
          return {
            ...c,
            is_running: Boolean(r),
            run_status: r ? r.status : null,
            active_status: r ? r.active_status : null,
          }
        })
        if (activeChatId.value && byId.has(activeChatId.value) && !streaming.active) {
          attachStream(activeChatId.value)
        }
      } else if (ev.type === 'chat_started' || ev.type === 'chat_progress') {
        const found = chats.value.some((c) => c.id === ev.chat_id)
        if (!found) {
          loadChats()
        } else {
          chats.value = chats.value.map((c) =>
            c.id === ev.chat_id
              ? { ...c, is_running: true, run_status: ev.status || 'running', active_status: ev.active_status || c.active_status }
              : c,
          )
        }
        if (activeChatId.value === ev.chat_id) {
          if (!streaming.active) {
            attachStream(ev.chat_id)
          } else {
            if (ev.active_status && Date.now() - lastStreamActivityAt > 4000) {
              streaming.activeStatus = ev.active_status
            }
            if (Date.now() - lastStreamActivityAt > 10000) {
              attachStream(ev.chat_id, true)
            }
          }
        }
      } else if (ev.type === 'chat_done' || ev.type === 'chat_stopped' || ev.type === 'chat_error') {
        chats.value = chats.value.map((c) =>
          c.id === ev.chat_id ? { ...c, is_running: false, run_status: null, active_status: null } : c,
        )
        loadChats()
        if (activeChatId.value === ev.chat_id) {
          syncActiveChatFromRest(ev.chat_id, false)
        }
      }
    },
    () => {
      loadChats()
      if (activeChatId.value && currentView.value === 'chat') {
        syncActiveChatFromRest(activeChatId.value, true)
      }
    },
  )
}

function stopFallbackSync() {
  if (fallbackSyncTimer !== null) {
    window.clearInterval(fallbackSyncTimer)
    fallbackSyncTimer = null
  }
}

function resetStream() {
  stopFallbackSync()
  streamCtrl?.abort()
  streamCtrl = null
  lastStreamActivityAt = 0
  streaming.active = false
  streaming.reconnecting = false
  streaming.content = ''
  streaming.thinking = ''
  streaming.topics = []
  streaming.activeStatus = ''
  streaming.toolCalls = []
  streaming.steps = []
  streaming.toolsCount = 0
  streaming.startedAt = null
  streaming.error = null
}

function applyRunSnapshot(snap: any) {
  if (!snap) return
  streaming.active = true
  streaming.reconnecting = false
  streaming.content = snap.content || ''
  streaming.thinking = snap.thinking || ''
  streaming.topics = Array.isArray(snap.topics) ? snap.topics : []
  streaming.activeStatus = snap.active_status || t.value.chat.running
  streaming.toolCalls = Array.isArray(snap.tool_calls) ? snap.tool_calls : []
  streaming.steps = Array.isArray(snap.steps) ? snap.steps : []
  streaming.toolsCount = snap.tools_count || 0
  streaming.startedAt = snap.started_at || null
  streaming.error = snap.error || null
  if (snap.agy_conversation_id && activeChat.value) {
    activeChat.value.agy_conversation_id = snap.agy_conversation_id
  }
}

async function syncActiveChatFromRest(chatId: string, reattachIfStale = false) {
  if (!chatId || activeChatId.value !== chatId || syncingChatRest) return
  syncingChatRest = true
  try {
    const res = await apiFetch(`/api/chats/${encodeURIComponent(chatId)}`)
    if (activeChatId.value !== chatId) return
    activeChat.value = res.chat
    messages.value = res.messages || []
    brainFiles.value = res.brain_files || []

    const run = res.active_run
    if (run && (run.status === 'running' || run.status === 'queued')) {
      applyRunSnapshot(run)
      if (reattachIfStale && (!streamCtrl || Date.now() - lastStreamActivityAt > 8000)) {
        attachStream(chatId, true)
      }
    } else if (streaming.active) {
      resetStream()
      loadChats()
      loadOverview(res.chat?.workspace)
    }
  } catch {
    // ignore transient poll failures
  } finally {
    syncingChatRest = false
  }
}

function handleResumeSync() {
  if (!authenticated.value || document.visibilityState === 'hidden') return
  const now = Date.now()
  if (now - lastResumeSyncAt < 1500) return
  lastResumeSyncAt = now
  loadChats().catch(() => {})
  if (activeChatId.value && currentView.value === 'chat') {
    syncActiveChatFromRest(activeChatId.value, true)
  }
}

function upsertLiveStep(step: any) {
  if (!step || !step.id) return
  const idx = streaming.steps.findIndex((s) => s.id === step.id)
  if (idx >= 0) {
    const copy = [...streaming.steps]
    copy[idx] = { ...copy[idx], ...step }
    streaming.steps = copy
  } else {
    streaming.steps = [...streaming.steps, step]
  }
}

function logout() {
  resetStream()
  globalCtrl?.abort()
  globalCtrl = null
  setToken('')
  authenticated.value = false
  chats.value = []
  activeChatId.value = null
  activeChat.value = null
  messages.value = []
  currentView.value = 'chat'
}

onUnauthorized(() => {
  logout()
})

async function bootstrap() {
  authenticated.value = true
  await Promise.all([loadChats(), loadOverview(), loadModels()])
  startGlobalSync()
  loadUsage(false)

  const params = new URLSearchParams(window.location.search)
  const wantedView = params.get('view')
  const wantedChat = params.get('chat')

  if (wantedView === 'chats') {
    currentView.value = 'chats'
    if (chats.value.length > 0 && !activeChatId.value) {
      activeChatId.value = chats.value[0].id
      activeChat.value = chats.value[0]
    }
  } else if (wantedChat && chats.value.some((c) => c.id === wantedChat)) {
    await selectChat(wantedChat, false)
    syncUrl('chat', wantedChat, true)
  } else if (chats.value.length > 0 && !activeChatId.value) {
    await selectChat(chats.value[0].id, false)
    syncUrl('chat', chats.value[0].id, true)
  }
}

async function loadChats() {
  const res = await apiFetch<{ chats: any[] }>('/api/chats')
  chats.value = res.chats || []
}

async function loadOverview(workspace?: string) {
  const ws = workspace || activeChat.value?.workspace || defaultWorkspace.value || ''
  const q = ws ? `?workspace=${encodeURIComponent(ws)}` : ''
  const [ov, sk, rl] = await Promise.all([
    apiFetch(`/api/agent/overview${q}`),
    apiFetch(`/api/agent/skills${q}`),
    apiFetch(`/api/agent/rules${q}`),
  ])
  overview.value = ov
  if (ov?.default_workspace) defaultWorkspace.value = ov.default_workspace
  if (ov?.max_upload_mb) maxUploadMb.value = ov.max_upload_mb
  skills.value = sk.skills || []
  rules.value = rl.rules || []
  if (ov?.settings?.active_model) defaultModel.value = ov.settings.active_model
}

async function loadModels() {
  try {
    const res = await apiFetch('/api/agent/models')
    models.value = res.models || []
    if (res.active_model) defaultModel.value = res.active_model
  } catch {
    // non-fatal
  }
}

async function loadUsage(refresh = false) {
  loadingUsage.value = true
  try {
    usage.value = await apiFetch(`/api/agent/usage?refresh=${refresh ? 'true' : 'false'}`)
  } catch (err: any) {
    usage.value = { ok: false, error: err?.message || t.value.inspector.quotaError, groups: [] }
  } finally {
    loadingUsage.value = false
  }
}

async function loadNativeConvs() {
  loadingNative.value = true
  try {
    const res = await apiFetch('/api/agent/native-conversations?limit=30')
    nativeConvs.value = res.conversations || []
  } catch {
    nativeConvs.value = []
  } finally {
    loadingNative.value = false
  }
}

async function selectChat(chatId: string, pushUrl = true) {
  resetStream()
  activeChatId.value = chatId
  currentView.value = 'chat'
  sidebarOpen.value = false
  if (pushUrl) syncUrl('chat', chatId)
  const res = await apiFetch(`/api/chats/${encodeURIComponent(chatId)}`)
  activeChat.value = res.chat
  messages.value = res.messages || []
  brainFiles.value = res.brain_files || []
  loadOverview(res.chat.workspace)

  if (res.active_run && (res.active_run.status === 'running' || res.active_run.status === 'queued')) {
    applyRunSnapshot(res.active_run)
    attachStream(chatId, true)
  }
}

async function createChat(workspace: string) {
  const res = await apiFetch('/api/chats', {
    method: 'POST',
    body: JSON.stringify({ workspace: workspace || defaultWorkspace.value || undefined }),
  })
  await loadChats()
  await selectChat(res.chat.id)
}

async function importNativeConv(nc: any) {
  const res = await apiFetch('/api/chats', {
    method: 'POST',
    body: JSON.stringify({
      title: nc.title || `AGY ${nc.conversation_id.slice(0, 8)}`,
      workspace: activeChat.value?.workspace || defaultWorkspace.value || undefined,
      agy_conversation_id: nc.conversation_id,
    }),
  })
  await loadChats()
  await selectChat(res.chat.id)
}

async function deleteChat(chatId: string) {
  await apiFetch(`/api/chats/${encodeURIComponent(chatId)}`, { method: 'DELETE' })
  if (activeChatId.value === chatId) {
    resetStream()
    activeChatId.value = null
    activeChat.value = null
    messages.value = []
    brainFiles.value = []
  }
  await loadChats()
  if (currentView.value === 'chat' && !activeChatId.value && chats.value.length > 0) {
    await selectChat(chats.value[0].id)
  }
}

async function updateActiveChat(fields: Record<string, any>) {
  if (!activeChatId.value) return
  const res = await apiFetch(`/api/chats/${encodeURIComponent(activeChatId.value)}`, {
    method: 'PATCH',
    body: JSON.stringify(fields),
  })
  activeChat.value = res.chat
  await loadChats()
  if (fields.workspace) loadOverview(fields.workspace)
}

function attachStream(chatId: string, preserveUI = false) {
  if (!preserveUI) {
    resetStream()
    streaming.activeStatus = t.value.chat.preparing
  } else {
    stopFallbackSync()
    streamCtrl?.abort()
    streamCtrl = null
  }
  streaming.active = true
  lastStreamActivityAt = Date.now()

  // Safety-net REST fallback ONLY when SSE has been silent >7.5s (e.g. proxy buffering or mobile sleep)
  fallbackSyncTimer = window.setInterval(() => {
    if (!streaming.active || activeChatId.value !== chatId) {
      stopFallbackSync()
      return
    }
    if (Date.now() - lastStreamActivityAt > 7500) {
      syncActiveChatFromRest(chatId, false)
    }
  }, 5000)

  streamCtrl = streamChatEvents(
    chatId,
    (ev) => {
      if (activeChatId.value !== chatId) return
      lastStreamActivityAt = Date.now()
      streaming.reconnecting = false

      if (ev.active_status) streaming.activeStatus = ev.active_status
      if (Array.isArray(ev.topics)) streaming.topics = ev.topics

      if (ev.type === 'snapshot') {
        applyRunSnapshot(ev)
      } else if (ev.type === 'init') {
        streaming.toolsCount = ev.tools_count || 0
        if (ev.conversation_id && activeChat.value) {
          activeChat.value.agy_conversation_id = ev.conversation_id
        }
      } else if (ev.type === 'status_update') {
        if (ev.active_status) streaming.activeStatus = ev.active_status
      } else if (ev.type === 'ping') {
        if (ev.active_status) streaming.activeStatus = ev.active_status
        const remoteSteps = Number(ev.steps_count || 0)
        const remoteContentLen = Number(ev.content_len || 0)
        if (remoteSteps > streaming.steps.length + 1 || remoteContentLen > streaming.content.length + 24) {
          syncActiveChatFromRest(chatId, false)
        }
      } else if (ev.type === 'step_upsert' && ev.step) {
        upsertLiveStep(ev.step)
      } else if (ev.type === 'topics_update') {
        if (Array.isArray(ev.topics)) streaming.topics = ev.topics
      } else if (ev.type === 'thinking_delta') {
        streaming.thinking += ev.delta || ''
      } else if (ev.type === 'text_delta') {
        streaming.content += ev.delta || ''
      } else if (ev.type === 'media_cleaned' && ev.message_id) {
        messages.value = messages.value.map((m) =>
          m.id === ev.message_id
            ? {
                ...m,
                attachments: (m.attachments || []).map((a: any) => ({ ...a, cleaned: true })),
              }
            : m,
        )
      } else if (ev.type === 'tool_call' && ev.tool_call) {
        streaming.toolCalls = [...streaming.toolCalls, ev.tool_call]
      } else if (ev.type === 'done' || ev.type === 'error') {
        if (ev.message) {
          const exists = messages.value.some((m) => m.id === ev.message.id)
          if (!exists) messages.value = [...messages.value, ev.message]
          resetStream()
          loadChats()
          loadOverview(activeChat.value?.workspace)
        } else {
          resetStream()
          loadChats()
          syncActiveChatFromRest(chatId, false)
        }
      } else if (ev.type === 'idle') {
        resetStream()
        syncActiveChatFromRest(chatId, false)
      }
    },
    () => {
      if (streaming.active && activeChatId.value === chatId) {
        syncActiveChatFromRest(chatId, true)
      }
    },
    (err) => {
      streaming.error = err.message
      resetStream()
    },
    (state) => {
      if (activeChatId.value !== chatId) return
      streaming.reconnecting = state === 'reconnecting'
    },
  )
}

async function sendPrompt(payload: { prompt: string; upload_ids?: string[]; model?: string; effort?: string; mode?: string }) {
  if (!activeChatId.value) return
  const chatId = activeChatId.value
  const res = await apiFetch(`/api/chats/${encodeURIComponent(chatId)}/messages`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  activeChat.value = res.chat
  messages.value = [...messages.value, res.user_message]
  attachStream(chatId)
  loadChats().catch(() => {})
}

async function quickStart(payload: { prompt: string; upload_ids?: string[] }) {
  const res = await apiFetch('/api/chats', {
    method: 'POST',
    body: JSON.stringify({ workspace: defaultWorkspace.value || undefined }),
  })
  await loadChats()
  await selectChat(res.chat.id)
  await sendPrompt(payload)
}

async function stopActiveRun() {
  if (!activeChatId.value) return
  await apiFetch(`/api/chats/${encodeURIComponent(activeChatId.value)}/stop`, { method: 'POST' })
}

onMounted(async () => {
  window.addEventListener('popstate', handlePopState)
  document.addEventListener('visibilitychange', handleResumeSync)
  window.addEventListener('online', handleResumeSync)
  window.addEventListener('focus', handleResumeSync)
  const tok = getToken()
  if (tok) {
    try {
      await apiFetch('/api/auth/me')
      await bootstrap()
    } catch {
      setToken('')
      authenticated.value = false
    }
  }
  checkingAuth.value = false
})

onBeforeUnmount(() => {
  window.removeEventListener('popstate', handlePopState)
  document.removeEventListener('visibilitychange', handleResumeSync)
  window.removeEventListener('online', handleResumeSync)
  window.removeEventListener('focus', handleResumeSync)
  resetStream()
  globalCtrl?.abort()
})
</script>

<template>
  <div v-if="checkingAuth" class="login-shell">
    <div class="loading-hint">{{ t.common.loading }}</div>
  </div>

  <LoginView v-else-if="!authenticated" @logged-in="bootstrap" />

  <div v-else class="app-shell">
    <div
      class="backdrop"
      :class="{ visible: sidebarOpen || inspectorOpen }"
      @click="sidebarOpen = false; inspectorOpen = false"
    ></div>

    <ChatSidebar
      :chats="chats"
      :active-chat-id="activeChatId"
      :active-chat-title="activeChat?.title || ''"
      :current-view="currentView"
      :inspector-open="inspectorOpen"
      :overview="overview"
      :open="sidebarOpen"
      @select="selectChat"
      @create="createChat"
      @open-chat-view="openChatView"
      @open-chats-page="openChatsPage"
      @toggle-inspector="inspectorOpen = !inspectorOpen; sidebarOpen = false"
      @logout="logout"
      @close="sidebarOpen = false"
    />

    <ChatsPage
      v-if="currentView === 'chats'"
      :chats="chats"
      :active-chat-id="activeChatId"
      :workspaces="overview?.workspaces || []"
      :default-workspace="defaultWorkspace"
      :native-convs="nativeConvs"
      :loading-native="loadingNative"
      :redis-connected="Boolean(overview?.redis?.connected)"
      @select="selectChat"
      @create="createChat"
      @delete="deleteChat"
      @back-to-chat="openChatView"
      @toggle-sidebar="sidebarOpen = !sidebarOpen"
      @load-native="loadNativeConvs"
      @import-native="importNativeConv"
    />

    <ChatView
      v-else
      :chat="activeChat"
      :messages="messages"
      :streaming="streaming"
      :models="models"
      :default-model="defaultModel"
      :default-workspace="defaultWorkspace"
      :max-upload-mb="maxUploadMb"
      :workspaces="overview?.workspaces || []"
      :inspector-open="inspectorOpen"
      :sudo-configured="Boolean(overview?.sudo_vault?.configured)"
      @send="sendPrompt"
      @stop="stopActiveRun"
      @update-chat="updateActiveChat"
      @delete-chat="activeChatId && deleteChat(activeChatId)"
      @toggle-sidebar="sidebarOpen = !sidebarOpen"
      @toggle-inspector="inspectorOpen = !inspectorOpen"
      @open-chats-page="openChatsPage"
      @open-sudo-vault="sudoModalOpen = true"
      @quick-start="quickStart"
    />

    <AgentInspector
      :open="inspectorOpen"
      :workspace="activeChat?.workspace || defaultWorkspace"
      :overview="overview"
      :usage="usage"
      :loading-usage="loadingUsage"
      :skills="skills"
      :rules="rules"
      :brain-files="brainFiles"
      @close="inspectorOpen = false"
      @refresh-overview="loadOverview(activeChat?.workspace)"
      @refresh-usage="loadUsage(true)"
      @open-sudo-vault="sudoModalOpen = true"
    />

    <SudoVaultModal
      :open="sudoModalOpen"
      :initial-status="overview?.sudo_vault || null"
      @close="sudoModalOpen = false"
      @updated="handleSudoUpdated"
    />
  </div>
</template>
