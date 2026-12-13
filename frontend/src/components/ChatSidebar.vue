<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = defineProps<{
  chats: any[]
  activeChatId: string | null
  overview: any | null
  nativeConvs: any[]
  loadingNative: boolean
  open: boolean
}>()

const emit = defineEmits<{
  (e: 'select', chatId: string): void
  (e: 'create', workspace: string): void
  (e: 'delete', chatId: string): void
  (e: 'import-native', conv: any): void
  (e: 'load-native'): void
  (e: 'logout'): void
  (e: 'close'): void
}>()

const query = ref('')
const selectedWs = ref('')
const showNative = ref(false)

watch(
  () => props.overview?.default_workspace,
  (ws) => {
    if (ws && !selectedWs.value) selectedWs.value = ws
  },
  { immediate: true },
)

const runningCount = computed(() => props.chats.filter((c) => c.is_running).length)

const filteredChats = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return props.chats
  return props.chats.filter(
    (c) =>
      (c.title || '').toLowerCase().includes(q) ||
      (c.workspace || '').toLowerCase().includes(q) ||
      (c.last_preview || '').toLowerCase().includes(q),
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
    const d = new Date(iso)
    return d.toLocaleString('tr-TR', { month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit' })
  } catch {
    return ''
  }
}

function toggleNative() {
  showNative.value = !showNative.value
  if (showNative.value && props.nativeConvs.length === 0) {
    emit('load-native')
  }
}

function confirmDelete(chat: any) {
  if (window.confirm(`"${chat.title}" sohbetini silmek istediğinize emin misiniz?`)) {
    emit('delete', chat.id)
  }
}
</script>

<template>
  <aside class="sidebar" :class="{ open }">
    <div class="sidebar-header">
      <div class="sidebar-top">
        <div class="sidebar-title">
          <div class="bot-logo-sm" aria-hidden="true">
            <svg viewBox="0 0 64 64" width="30" height="30" fill="none" xmlns="http://www.w3.org/2000/svg">
              <rect x="4" y="10" width="56" height="44" rx="16" fill="#131c2b" stroke="#334155" stroke-width="2.5" />
              <rect x="10" y="17" width="44" height="30" rx="11" fill="#070b12" />
              <rect x="19" y="25" width="9" height="14" rx="4.5" fill="#38bdf8" />
              <rect x="36" y="25" width="9" height="14" rx="4.5" fill="#34d399" />
            </svg>
          </div>
          <div>
            <div style="display: flex; align-items: center; gap: 6px;">
              <span>AGYBot</span>
              <span v-if="runningCount > 0" class="pill pill-blue" style="font-size: 10px; padding: 1px 6px;">
                {{ runningCount }} aktif
              </span>
            </div>
            <div style="font-size: 11px; color: var(--text-dim); font-weight: 500;">
              {{ overview?.agy_version ? `agy ${overview.agy_version}` : 'Antigravity Web' }}
            </div>
          </div>
        </div>
        <button class="btn btn-ghost mobile-only" style="padding: 5px 9px;" @click="emit('close')">✕</button>
      </div>

      <div style="display: flex; gap: 6px;">
        <select v-model="selectedWs" class="select-sm" style="flex: 1; max-width: none;" title="Yeni sohbet çalışma dizini">
          <option
            v-for="ws in (overview?.workspaces || [])"
            :key="ws.path"
            :value="ws.path"
          >
            📁 {{ ws.name }}
          </option>
        </select>
        <button class="btn btn-primary" style="padding: 6px 11px; white-space: nowrap;" @click="emit('create', selectedWs)">
          + Yeni
        </button>
      </div>

      <input v-model="query" class="input" style="padding: 7px 10px; font-size: 12.5px;" placeholder="Sohbetlerde ara..." />
    </div>

    <div class="sidebar-scroll">
      <div v-if="filteredChats.length === 0" style="padding: 18px 8px; text-align: center; color: var(--text-dim); font-size: 12.5px;">
        Henüz sohbet yok. "+ Yeni" ile başlayın.
      </div>

      <div
        v-for="chat in filteredChats"
        :key="chat.id"
        class="chat-item"
        :class="{ active: chat.id === activeChatId }"
        @click="emit('select', chat.id)"
      >
        <div class="chat-item-row">
          <span v-if="chat.is_running" class="pulse-dot running" title="Çalışıyor"></span>
          <span class="chat-item-title">{{ chat.title }}</span>
          <button
            class="chat-del-btn"
            title="Sohbeti Sil"
            @click.stop="confirmDelete(chat)"
          >
            🗑
          </button>
        </div>
        <div class="chat-item-meta">
          <span>📁 {{ shortWs(chat.workspace) }}</span>
          <span>·</span>
          <span>{{ chat.message_count || 0 }} msj</span>
          <span style="margin-left: auto;">{{ fmtDate(chat.updated_at) }}</span>
        </div>
        <div
          v-if="chat.is_running && chat.active_status"
          style="font-size: 11px; color: #93c5fd; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;"
        >
          {{ chat.active_status }}
        </div>
      </div>

      <div style="margin-top: 10px; border-top: 1px solid var(--border); padding-top: 8px;">
        <button
          class="btn btn-ghost"
          style="width: 100%; justify-content: space-between; padding: 7px 10px; font-size: 12px;"
          @click="toggleNative"
        >
          <span>Terminal AGY Oturumları</span>
          <span>{{ showNative ? '▾' : '▸' }}</span>
        </button>
        <div v-if="showNative" style="margin-top: 6px; display: flex; flex-direction: column; gap: 4px;">
          <div v-if="loadingNative" style="font-size: 11.5px; color: var(--text-dim); padding: 6px;">Yükleniyor...</div>
          <button
            v-for="nc in nativeConvs"
            :key="nc.conversation_id"
            class="chat-item"
            style="padding: 7px 9px;"
            title="Bu terminal oturumunu panele aktar ve devam et"
            @click="emit('import-native', nc)"
          >
            <div class="chat-item-title" style="font-size: 12px;">{{ nc.title }}</div>
            <div class="chat-item-meta">
              <span>{{ nc.modified }}</span>
              <span>·</span>
              <span>{{ nc.size }}</span>
            </div>
          </button>
        </div>
      </div>
    </div>

    <div class="sidebar-footer">
      <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap;">
        <span class="pill" :class="overview?.settings?.oauth?.authenticated ? 'pill-green' : 'pill-red'">
          <span class="pulse-dot" :style="{ background: overview?.settings?.oauth?.authenticated ? 'var(--green)' : 'var(--red)' }"></span>
          {{ overview?.settings?.oauth?.authenticated ? `OAuth Açık (${overview?.settings?.linux_user || 'user'})` : 'OAuth Kapalı' }}
        </span>
        <span v-if="overview?.redis?.connected" class="pill pill-green" title="Redis çoklu sohbet senkronizasyonu aktif">
          Redis ✓
        </span>
        <span v-if="overview?.system" class="pill">
          RAM {{ overview.system.ram_available_mb }}MB
        </span>
      </div>
      <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px;">
        <span style="font-size: 11px; color: var(--text-dim); overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
          {{ overview?.skills_count || 0 }} skill · {{ overview?.mcp_servers?.length || 0 }} MCP
        </span>
        <button class="btn btn-ghost" style="padding: 4px 9px; font-size: 11.5px;" @click="emit('logout')">
          Çıkış
        </button>
      </div>
    </div>
  </aside>
</template>
