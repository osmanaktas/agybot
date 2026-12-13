<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from '../i18n'
import BotLogo from './BotLogo.vue'
import FontScaleControl from './FontScaleControl.vue'

const props = defineProps<{
  chats: any[]
  activeChatId: string | null
  workspaces: any[]
  defaultWorkspace: string
  nativeConvs: any[]
  loadingNative: boolean
  redisConnected: boolean
}>()

const emit = defineEmits<{
  (e: 'select', chatId: string): void
  (e: 'create', workspace: string): void
  (e: 'delete', chatId: string): void
  (e: 'back-to-chat'): void
  (e: 'toggle-sidebar'): void
  (e: 'load-native'): void
  (e: 'import-native', conv: any): void
}>()

const { locale, t, setLocale, getDateLocale } = useI18n()

const activeTab = ref<'panel' | 'terminal'>('panel')
const query = ref('')
const nativeQuery = ref('')
const wsFilter = ref('all')
const onlyRunning = ref(false)
const createWs = ref('')

watch(
  () => props.defaultWorkspace,
  (ws) => {
    if (ws && !createWs.value) createWs.value = ws
  },
  { immediate: true },
)

watch(activeTab, (tVal) => {
  if (tVal === 'terminal' && props.nativeConvs.length === 0 && !props.loadingNative) {
    emit('load-native')
  }
})

const runningCount = computed(() => props.chats.filter((c) => c.is_running).length)

const availableProjects = computed(() => {
  const seen = new Map<string, string>()
  for (const ws of props.workspaces || []) {
    if (ws.path) seen.set(ws.path, ws.name || shortWs(ws.path))
  }
  for (const c of props.chats) {
    if (c.workspace && !seen.has(c.workspace)) {
      seen.set(c.workspace, shortWs(c.workspace))
    }
  }
  return Array.from(seen.entries()).map(([path, name]) => ({ path, name }))
})

const filteredChats = computed(() => {
  const q = query.value.trim().toLowerCase()
  return props.chats.filter((c) => {
    if (onlyRunning.value && !c.is_running) return false
    if (wsFilter.value !== 'all' && c.workspace !== wsFilter.value) return false
    if (!q) return true
    return (
      (c.title || '').toLowerCase().includes(q) ||
      (c.workspace || '').toLowerCase().includes(q) ||
      (c.last_preview || '').toLowerCase().includes(q) ||
      (c.agy_conversation_id || '').toLowerCase().includes(q)
    )
  })
})

const filteredNative = computed(() => {
  const q = nativeQuery.value.trim().toLowerCase()
  if (!q) return props.nativeConvs
  return props.nativeConvs.filter(
    (nc) =>
      (nc.title || '').toLowerCase().includes(q) ||
      (nc.conversation_id || '').toLowerCase().includes(q),
  )
})

function shortWs(path: string): string {
  if (!path) return ''
  const parts = path.split('/').filter(Boolean)
  return parts[parts.length - 1] || path
}

function fmtDate(iso: string): string {
  if (!iso) return ''
  try {
    return new Date(iso).toLocaleString(getDateLocale(), {
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
    })
  } catch {
    return ''
  }
}

function confirmDelete(chat: any) {
  if (window.confirm(t.value.chatsPage.confirmDelete(chat.title))) {
    emit('delete', chat.id)
  }
}
</script>

<template>
  <section class="main-pane">
    <header class="topbar">
      <div class="topbar-left">
        <button class="btn btn-ghost mobile-only icon-btn" :title="t.common.menu" @click="emit('toggle-sidebar')">☰</button>
        <button
          v-if="activeChatId"
          class="btn btn-ghost topbar-back-btn"
          :title="t.chatsPage.backToChatTitle"
          @click="emit('back-to-chat')"
        >
          {{ t.chatsPage.backToChat }}
        </button>
        <div class="topbar-title-group">
          <h2 class="topbar-page-title">{{ t.chatsPage.title }}</h2>
          <span class="pill">{{ chats.length }}</span>
          <span v-if="runningCount > 0" class="pill pill-blue">
            <span class="pulse-dot running"></span>
            {{ runningCount }} {{ t.common.active }}
          </span>
        </div>
      </div>

      <div class="topbar-right">
        <div class="lang-seg hide-xs">
          <button type="button" class="lang-seg-btn" :class="{ active: locale === 'tr' }" @click="setLocale('tr')">TR</button>
          <button type="button" class="lang-seg-btn" :class="{ active: locale === 'en' }" @click="setLocale('en')">EN</button>
        </div>
        <FontScaleControl compact />
        <button class="btn btn-primary" @click="emit('create', createWs || defaultWorkspace)">
          {{ t.chatsPage.newChat }}
        </button>
      </div>
    </header>

    <div class="chats-page-scroll">
      <div class="chats-page-inner">
        <div class="chats-page-toolbar">
          <div class="seg-tabs">
            <button
              type="button"
              class="seg-tab"
              :class="{ active: activeTab === 'panel' }"
              @click="activeTab = 'panel'"
            >
              💬 {{ t.chatsPage.tabPanel }}
              <span class="seg-count">{{ chats.length }}</span>
            </button>
            <button
              type="button"
              class="seg-tab"
              :class="{ active: activeTab === 'terminal' }"
              @click="activeTab = 'terminal'"
            >
              🖥 {{ t.chatsPage.tabTerminal }}
              <span v-if="nativeConvs.length" class="seg-count">{{ nativeConvs.length }}</span>
            </button>
          </div>

          <div v-if="redisConnected" class="pill pill-green">
            {{ t.chatsPage.redisSyncBadge }}
          </div>
        </div>

        <template v-if="activeTab === 'panel'">
          <div class="chats-filter-bar">
            <input
              v-model="query"
              class="input chats-search-input"
              :placeholder="t.chatsPage.searchPlaceholder"
            />
            <button
              type="button"
              class="btn"
              :class="onlyRunning ? 'btn-primary' : 'btn-ghost'"
              @click="onlyRunning = !onlyRunning"
            >
              ⚡ {{ t.chatsPage.onlyRunning }} ({{ runningCount }})
            </button>
          </div>

          <div v-if="availableProjects.length > 0" class="ws-filter-pills">
            <button
              type="button"
              class="ws-chip"
              :class="{ active: wsFilter === 'all' }"
              @click="wsFilter = 'all'"
            >
              {{ t.chatsPage.allProjects }}
            </button>
            <button
              v-for="proj in availableProjects"
              :key="proj.path"
              type="button"
              class="ws-chip"
              :class="{ active: wsFilter === proj.path }"
              @click="wsFilter = proj.path"
            >
              📁 {{ proj.name }}
            </button>
          </div>

          <div v-if="filteredChats.length === 0" class="chats-empty-box">
            <BotLogo :size="58" :animated="true" :glow="true" uid="chats-empty" />
            <h3>{{ chats.length === 0 ? t.chatsPage.emptyTitle : t.chatsPage.emptyFilterTitle }}</h3>
            <p>
              {{ chats.length === 0 ? t.chatsPage.emptyDesc : t.chatsPage.emptyFilterDesc }}
            </p>
            <div class="chats-empty-actions">
              <button
                v-if="query || wsFilter !== 'all' || onlyRunning"
                type="button"
                class="btn btn-ghost"
                @click="query = ''; wsFilter = 'all'; onlyRunning = false"
              >
                {{ t.chatsPage.clearFilters }}
              </button>
              <button
                type="button"
                class="btn btn-primary"
                @click="emit('create', wsFilter !== 'all' ? wsFilter : (createWs || defaultWorkspace))"
              >
                {{ t.chatsPage.startNewChat }}
              </button>
            </div>
          </div>

          <div v-else class="chats-grid">
            <article
              v-for="chat in filteredChats"
              :key="chat.id"
              class="chat-card"
              :class="{ current: chat.id === activeChatId, running: chat.is_running }"
              @click="emit('select', chat.id)"
            >
              <div class="chat-card-top">
                <div class="chat-card-title-row">
                  <span v-if="chat.is_running" class="pulse-dot running" :title="t.chatsPage.runningTooltip"></span>
                  <h3 class="chat-card-title">{{ chat.title }}</h3>
                </div>
                <div class="chat-card-badges">
                  <span v-if="chat.id === activeChatId" class="pill pill-blue">{{ t.chatsPage.badgeOpen }}</span>
                  <span class="pill">📁 {{ shortWs(chat.workspace) }}</span>
                </div>
              </div>

              <div v-if="chat.is_running && chat.active_status" class="chat-card-live">
                <span class="pulse-dot running"></span>
                <span>{{ chat.active_status }}</span>
              </div>

              <p class="chat-card-preview">
                {{ chat.last_preview || t.chatsPage.noMessagesYet }}
              </p>

              <div class="chat-card-footer">
                <div class="chat-card-meta">
                  <span>{{ chat.message_count || 0 }} {{ t.chatsPage.messageCount }}</span>
                  <span>·</span>
                  <span>{{ fmtDate(chat.updated_at) }}</span>
                  <template v-if="chat.agy_conversation_id">
                    <span>·</span>
                    <span class="mono-id">{{ chat.agy_conversation_id.slice(0, 8) }}</span>
                  </template>
                </div>

                <div class="chat-card-actions" @click.stop>
                  <a
                    :href="`/?chat=${encodeURIComponent(chat.id)}`"
                    target="_blank"
                    rel="noopener"
                    class="btn btn-ghost btn-xs"
                    :title="t.chatsPage.openNewTab"
                  >
                    ↗
                  </a>
                  <button
                    type="button"
                    class="btn btn-ghost btn-xs"
                    @click="emit('select', chat.id)"
                  >
                    {{ t.common.open }}
                  </button>
                  <button
                    type="button"
                    class="btn btn-danger btn-xs"
                    :title="t.chatsPage.deleteChatTitle"
                    @click="confirmDelete(chat)"
                  >
                    🗑
                  </button>
                </div>
              </div>
            </article>
          </div>
        </template>

        <template v-else>
          <div class="native-info-banner">
            <span>{{ t.chatsPage.terminalBanner }}</span>
            <button
              type="button"
              class="btn btn-ghost btn-xs"
              :disabled="loadingNative"
              @click="emit('load-native')"
            >
              {{ loadingNative ? t.common.loading : `↻ ${t.common.refresh}` }}
            </button>
          </div>

          <div class="chats-filter-bar">
            <input
              v-model="nativeQuery"
              class="input chats-search-input"
              :placeholder="t.chatsPage.terminalSearchPlaceholder"
            />
          </div>

          <div v-if="loadingNative" class="chats-empty-box">
            <p>{{ t.chatsPage.terminalLoading }}</p>
          </div>

          <div v-else-if="filteredNative.length === 0" class="chats-empty-box">
            <h3>{{ t.chatsPage.terminalEmptyTitle }}</h3>
            <p>{{ t.chatsPage.terminalEmptyDesc }}</p>
          </div>

          <div v-else class="chats-grid">
            <article
              v-for="nc in filteredNative"
              :key="nc.conversation_id"
              class="chat-card"
            >
              <div class="chat-card-top">
                <h3 class="chat-card-title">{{ nc.title }}</h3>
                <span class="pill">{{ nc.size }}</span>
              </div>
              <div class="chat-card-footer">
                <div class="chat-card-meta">
                  <span>{{ nc.modified }}</span>
                  <span>·</span>
                  <span class="mono-id">{{ nc.conversation_id.slice(0, 8) }}</span>
                </div>
                <button
                  type="button"
                  class="btn btn-primary btn-xs"
                  @click="emit('import-native', nc)"
                >
                  {{ t.chatsPage.importAndContinue }}
                </button>
              </div>
            </article>
          </div>
        </template>
      </div>
    </div>
  </section>
</template>
