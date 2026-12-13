<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import BotLogo from './BotLogo.vue'

const props = defineProps<{
  chats: any[]
  activeChatId: string | null
  activeChatTitle: string
  currentView: 'chat' | 'chats'
  inspectorOpen: boolean
  overview: any | null
  open: boolean
}>()

const emit = defineEmits<{
  (e: 'select', chatId: string): void
  (e: 'create', workspace: string): void
  (e: 'open-chat-view'): void
  (e: 'open-chats-page'): void
  (e: 'toggle-inspector'): void
  (e: 'logout'): void
  (e: 'close'): void
}>()

const selectedWs = ref('')

watch(
  () => props.overview?.default_workspace,
  (ws) => {
    if (ws && !selectedWs.value) selectedWs.value = ws
  },
  { immediate: true },
)

const runningChats = computed(() => props.chats.filter((c) => c.is_running))
const runningCount = computed(() => runningChats.value.length)

function shortWs(path: string): string {
  if (!path) return ''
  const parts = path.split('/').filter(Boolean)
  return parts[parts.length - 1] || path
}
</script>

<template>
  <aside class="sidebar" :class="{ open }">
    <div class="sidebar-header">
      <div class="sidebar-top">
        <div class="sidebar-title">
          <BotLogo :size="32" :animated="true" uid="sidebar" />
          <div class="sidebar-brand-text">
            <div class="sidebar-brand-row">
              <span>AGYBot</span>
              <span v-if="runningCount > 0" class="pill pill-blue pill-xs">
                {{ runningCount }} aktif
              </span>
            </div>
            <div class="sidebar-sub">
              {{ overview?.agy_version ? `agy ${overview.agy_version}` : 'Antigravity Web' }}
            </div>
          </div>
        </div>
        <button class="btn btn-ghost mobile-only icon-btn" title="Kapat" @click="emit('close')">✕</button>
      </div>

      <div class="sidebar-new-box">
        <select v-model="selectedWs" class="select-sm sidebar-ws-select" title="Yeni sohbet çalışma dizini">
          <option
            v-for="ws in (overview?.workspaces || [])"
            :key="ws.path"
            :value="ws.path"
          >
            📁 {{ ws.name }}
          </option>
        </select>
        <button class="btn btn-primary sidebar-new-btn" @click="emit('create', selectedWs)">
          + Yeni Sohbet
        </button>
      </div>
    </div>

    <nav class="sidebar-nav" aria-label="Ana menü">
      <div class="sidebar-section-label">Gezinme</div>

      <button
        type="button"
        class="nav-item"
        :class="{ active: currentView === 'chat' }"
        @click="emit('open-chat-view')"
      >
        <span class="nav-item-icon">💬</span>
        <span class="nav-item-body">
          <span class="nav-item-title">Sohbet Ekranı</span>
          <span class="nav-item-sub">{{ activeChatTitle || 'Yeni sohbet' }}</span>
        </span>
      </button>

      <a
        href="/?view=chats"
        class="nav-item nav-link-item"
        :class="{ active: currentView === 'chats' }"
        title="Tüm son sohbetleri ayrı sayfada aç"
        @click.prevent="emit('open-chats-page')"
      >
        <span class="nav-item-icon">🗂</span>
        <span class="nav-item-body">
          <span class="nav-item-title">Son Sohbetler</span>
          <span class="nav-item-sub">Tüm geçmiş &amp; terminal oturumları</span>
        </span>
        <span class="nav-item-trailing">
          <span class="pill pill-xs">{{ chats.length }}</span>
          <span class="nav-arrow">→</span>
        </span>
      </a>

      <button
        type="button"
        class="nav-item"
        :class="{ active: inspectorOpen }"
        @click="emit('toggle-inspector')"
      >
        <span class="nav-item-icon">⚙</span>
        <span class="nav-item-body">
          <span class="nav-item-title">Ajan, Skills &amp; Kota</span>
          <span class="nav-item-sub">
            {{ overview?.skills_count || 0 }} skill · {{ overview?.mcp_servers?.length || 0 }} MCP
          </span>
        </span>
      </button>

      <!-- Live parallel jobs quick-jump (only visible when tasks are running) -->
      <div v-if="runningChats.length > 0" class="sidebar-live-section">
        <div class="sidebar-section-label">
          <span class="pulse-dot running"></span>
          Şu An Çalışanlar ({{ runningChats.length }})
        </div>
        <button
          v-for="rc in runningChats"
          :key="rc.id"
          type="button"
          class="live-job-pill"
          :class="{ active: currentView === 'chat' && rc.id === activeChatId }"
          @click="emit('select', rc.id)"
        >
          <span class="live-job-title">{{ rc.title }}</span>
          <span class="live-job-meta">
            📁 {{ shortWs(rc.workspace) }}
            <template v-if="rc.active_status"> · {{ rc.active_status }}</template>
          </span>
        </button>
      </div>
    </nav>

    <div class="sidebar-footer">
      <div class="sidebar-status-row">
        <span class="pill" :class="overview?.settings?.oauth?.authenticated ? 'pill-green' : 'pill-red'">
          <span class="pulse-dot" :style="{ background: overview?.settings?.oauth?.authenticated ? 'var(--green)' : 'var(--red)' }"></span>
          {{ overview?.settings?.oauth?.authenticated ? `OAuth (${overview?.settings?.linux_user || 'user'})` : 'OAuth Kapalı' }}
        </span>
        <span v-if="overview?.redis?.connected" class="pill pill-green" title="Redis çoklu sohbet senkronizasyonu aktif">
          Redis ✓
        </span>
        <span v-if="overview?.system" class="pill">
          RAM {{ overview.system.ram_available_mb }}MB
        </span>
      </div>
      <div class="sidebar-footer-actions">
        <a
          href="/?view=chats"
          target="_blank"
          rel="noopener"
          class="mini-link"
          title="Son sohbetleri yeni tarayıcı sekmesinde aç"
        >
          Son Sohbetler ↗
        </a>
        <button class="btn btn-ghost btn-xs" @click="emit('logout')">
          Çıkış
        </button>
      </div>
    </div>
  </aside>
</template>
