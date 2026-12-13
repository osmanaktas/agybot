<script setup lang="ts">
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { apiFetch, getToken, onUnauthorized, setToken, streamChatEvents, streamGlobalEvents } from './api'
import LoginView from './components/LoginView.vue'
import ChatSidebar from './components/ChatSidebar.vue'
import ChatView from './components/ChatView.vue'
import AgentInspector from './components/AgentInspector.vue'

const authenticated = ref(false)
const checkingAuth = ref(true)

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
const inspectorOpen = ref(window.innerWidth > 1100)

const streaming = reactive({
  active: false,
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
        if (activeChatId.value === ev.chat_id && !streaming.active) {
          attachStream(ev.chat_id)
        }
      } else if (ev.type === 'chat_done' || ev.type === 'chat_stopped' || ev.type === 'chat_error') {
        chats.value = chats.value.map((c) =>
          c.id === ev.chat_id ? { ...c, is_running: false, run_status: null, active_status: null } : c,
        )
        loadChats()
        if (activeChatId.value === ev.chat_id && !streaming.active) {
          selectChat(ev.chat_id)
        }
      }
    },
    () => {
      loadChats()
      if (activeChatId.value) selectChat(activeChatId.value)
    },
  )
}

function resetStream() {
  streamCtrl?.abort()
  streamCtrl = null
  streaming.active = false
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
}

onUnauthorized(() => {
  logout()
})

async function bootstrap() {
  authenticated.value = true
  await Promise.all([loadChats(), loadOverview(), loadModels()])
  startGlobalSync()
  loadUsage(false)
  if (chats.value.length > 0 && !activeChatId.value) {
    await selectChat(chats.value[0].id)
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
    usage.value = { ok: false, error: err?.message || 'Kota alınamadı', groups: [] }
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

async function selectChat(chatId: string) {
  resetStream()
  activeChatId.value = chatId
  sidebarOpen.value = false
  const res = await apiFetch(`/api/chats/${encodeURIComponent(chatId)}`)
  activeChat.value = res.chat
  messages.value = res.messages || []
  brainFiles.value = res.brain_files || []
  loadOverview(res.chat.workspace)

  if (res.active_run && (res.active_run.status === 'running' || res.active_run.status === 'queued')) {
    attachStream(chatId)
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
  if (!activeChatId.value && chats.value.length > 0) {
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

function attachStream(chatId: string) {
  resetStream()
  streaming.active = true
  streaming.activeStatus = 'AGY hazırlanıyor...'
  streamCtrl = streamChatEvents(
    chatId,
    (ev) => {
      if (activeChatId.value !== chatId) return
      if (ev.active_status) streaming.activeStatus = ev.active_status
      if (Array.isArray(ev.topics)) streaming.topics = ev.topics

      if (ev.type === 'snapshot') {
        streaming.content = ev.content || ''
        streaming.thinking = ev.thinking || ''
        streaming.topics = ev.topics || []
        streaming.activeStatus = ev.active_status || 'Çalışıyor...'
        streaming.toolCalls = ev.tool_calls || []
        streaming.steps = ev.steps || []
        streaming.toolsCount = ev.tools_count || 0
        streaming.startedAt = ev.started_at || null
        if (ev.agy_conversation_id && activeChat.value) {
          activeChat.value.agy_conversation_id = ev.agy_conversation_id
        }
      } else if (ev.type === 'init') {
        streaming.toolsCount = ev.tools_count || 0
        if (ev.conversation_id && activeChat.value) {
          activeChat.value.agy_conversation_id = ev.conversation_id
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
        }
        resetStream()
        loadChats()
        loadOverview(activeChat.value?.workspace)
      } else if (ev.type === 'idle') {
        resetStream()
      }
    },
    () => {
      if (streaming.active) {
        resetStream()
        if (activeChatId.value) selectChat(activeChatId.value)
      }
    },
    (err) => {
      streaming.error = err.message
      resetStream()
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
  await loadChats()
  attachStream(chatId)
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
  resetStream()
  globalCtrl?.abort()
})
</script>

<template>
  <div v-if="checkingAuth" class="login-shell">
    <div style="color: var(--text-muted); font-size: 13px;">Yükleniyor...</div>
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
      :overview="overview"
      :native-convs="nativeConvs"
      :loading-native="loadingNative"
      :open="sidebarOpen"
      @select="selectChat"
      @create="createChat"
      @delete="deleteChat"
      @import-native="importNativeConv"
      @load-native="loadNativeConvs"
      @logout="logout"
      @close="sidebarOpen = false"
    />

    <ChatView
      :chat="activeChat"
      :messages="messages"
      :streaming="streaming"
      :models="models"
      :default-model="defaultModel"
      :default-workspace="defaultWorkspace"
      :max-upload-mb="maxUploadMb"
      :workspaces="overview?.workspaces || []"
      :inspector-open="inspectorOpen"
      @send="sendPrompt"
      @stop="stopActiveRun"
      @update-chat="updateActiveChat"
      @delete-chat="activeChatId && deleteChat(activeChatId)"
      @toggle-sidebar="sidebarOpen = !sidebarOpen"
      @toggle-inspector="inspectorOpen = !inspectorOpen"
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
    />
  </div>
</template>
