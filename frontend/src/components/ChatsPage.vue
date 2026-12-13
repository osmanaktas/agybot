<script setup lang="ts">
import { computed, ref, watch } from 'vue'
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

watch(activeTab, (t) => {
  if (t === 'terminal' && props.nativeConvs.length === 0 && !props.loadingNative) {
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
    return new Date(iso).toLocaleString('tr-TR', {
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
  if (window.confirm(`"${chat.title}" sohbetini silmek istediğinize emin misiniz?`)) {
    emit('delete', chat.id)
  }
}
</script>

<template>
  <section class="main-pane">
    <header class="topbar">
      <div class="topbar-left">
        <button class="btn btn-ghost mobile-only icon-btn" title="Menü" @click="emit('toggle-sidebar')">☰</button>
        <button
          v-if="activeChatId"
          class="btn btn-ghost topbar-back-btn"
          title="Aktif sohbete dön"
          @click="emit('back-to-chat')"
        >
          ← Sohbet
        </button>
        <div class="topbar-title-group">
          <h2 class="topbar-page-title">Son Sohbetler</h2>
          <span class="pill">{{ chats.length }}</span>
          <span v-if="runningCount > 0" class="pill pill-blue">
            <span class="pulse-dot running"></span>
            {{ runningCount }} aktif
          </span>
        </div>
      </div>

      <div class="topbar-right">
        <FontScaleControl compact />
        <button class="btn btn-primary" @click="emit('create', createWs || defaultWorkspace)">
          + Yeni Sohbet
        </button>
      </div>
    </header>

    <div class="chats-page-scroll">
      <div class="chats-page-inner">
        <!-- Sub-navigation & quick new chat bar -->
        <div class="chats-page-toolbar">
          <div class="seg-tabs">
            <button
              type="button"
              class="seg-tab"
              :class="{ active: activeTab === 'panel' }"
              @click="activeTab = 'panel'"
            >
              💬 Panel Sohbetleri
              <span class="seg-count">{{ chats.length }}</span>
            </button>
            <button
              type="button"
              class="seg-tab"
              :class="{ active: activeTab === 'terminal' }"
              @click="activeTab = 'terminal'"
            >
              🖥 Terminal AGY Oturumları
              <span v-if="nativeConvs.length" class="seg-count">{{ nativeConvs.length }}</span>
            </button>
          </div>

          <div v-if="redisConnected" class="pill pill-green">
            Redis Canlı Senkron ✓
          </div>
        </div>

        <!-- TAB 1: PANEL CHATS -->
        <template v-if="activeTab === 'panel'">
          <div class="chats-filter-bar">
            <input
              v-model="query"
              class="input chats-search-input"
              placeholder="Sohbet başlığı, içerik veya proje ara..."
            />
            <button
              type="button"
              class="btn"
              :class="onlyRunning ? 'btn-primary' : 'btn-ghost'"
              @click="onlyRunning = !onlyRunning"
            >
              ⚡ Çalışanlar ({{ runningCount }})
            </button>
          </div>

          <div v-if="availableProjects.length > 0" class="ws-filter-pills">
            <button
              type="button"
              class="ws-chip"
              :class="{ active: wsFilter === 'all' }"
              @click="wsFilter = 'all'"
            >
              Tüm Projeler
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
            <h3>{{ chats.length === 0 ? 'Henüz sohbet başlatılmadı' : 'Aramayla eşleşen sohbet yok' }}</h3>
            <p>
              {{
                chats.length === 0
                  ? 'Bir proje seçip yeni bir AGY sohbeti oluşturarak başlayabilirsiniz.'
                  : 'Arama veya proje filtresini temizleyip tekrar deneyin.'
              }}
            </p>
            <div class="chats-empty-actions">
              <button
                v-if="query || wsFilter !== 'all' || onlyRunning"
                type="button"
                class="btn btn-ghost"
                @click="query = ''; wsFilter = 'all'; onlyRunning = false"
              >
                Filtreleri Temizle
              </button>
              <button
                type="button"
                class="btn btn-primary"
                @click="emit('create', wsFilter !== 'all' ? wsFilter : (createWs || defaultWorkspace))"
              >
                + Yeni Sohbet Başlat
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
                  <span v-if="chat.is_running" class="pulse-dot running" title="Arka planda çalışıyor"></span>
                  <h3 class="chat-card-title">{{ chat.title }}</h3>
                </div>
                <div class="chat-card-badges">
                  <span v-if="chat.id === activeChatId" class="pill pill-blue">Açık</span>
                  <span class="pill">📁 {{ shortWs(chat.workspace) }}</span>
                </div>
              </div>

              <div v-if="chat.is_running && chat.active_status" class="chat-card-live">
                <span class="pulse-dot running"></span>
                <span>{{ chat.active_status }}</span>
              </div>

              <p class="chat-card-preview">
                {{ chat.last_preview || 'Henüz mesaj yok — açıp yazmaya başlayın.' }}
              </p>

              <div class="chat-card-footer">
                <div class="chat-card-meta">
                  <span>{{ chat.message_count || 0 }} mesaj</span>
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
                    title="Yeni sekmede aç"
                  >
                    ↗
                  </a>
                  <button
                    type="button"
                    class="btn btn-ghost btn-xs"
                    @click="emit('select', chat.id)"
                  >
                    Aç
                  </button>
                  <button
                    type="button"
                    class="btn btn-danger btn-xs"
                    title="Sohbeti sil"
                    @click="confirmDelete(chat)"
                  >
                    🗑
                  </button>
                </div>
              </div>
            </article>
          </div>
        </template>

        <!-- TAB 2: TERMINAL AGY SESSIONS -->
        <template v-else>
          <div class="native-info-banner">
            <span>
              Sunucuda terminalden açılmış geçmiş <code>agy</code> oturumlarıdır. Yalnızca disk kaydıdır (RAM/CPU kullanmaz);
              herhangi birini panele aktarıp aynı bağlamla devam edebilirsiniz.
            </span>
            <button
              type="button"
              class="btn btn-ghost btn-xs"
              :disabled="loadingNative"
              @click="emit('load-native')"
            >
              {{ loadingNative ? 'Yükleniyor...' : '↻ Yenile' }}
            </button>
          </div>

          <div class="chats-filter-bar">
            <input
              v-model="nativeQuery"
              class="input chats-search-input"
              placeholder="Terminal oturumu başlığı veya UUID ara..."
            />
          </div>

          <div v-if="loadingNative" class="chats-empty-box">
            <p>Terminal oturumları okunuyor...</p>
          </div>

          <div v-else-if="filteredNative.length === 0" class="chats-empty-box">
            <h3>Terminal AGY oturumu bulunamadı</h3>
            <p>Sunucuda terminal üzerinden açılmış uygun oturum yok veya arama eşleşmedi.</p>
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
                  Panele Aktar →
                </button>
              </div>
            </article>
          </div>
        </template>
      </div>
    </div>
  </section>
</template>
