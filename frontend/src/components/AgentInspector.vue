<script setup lang="ts">
import { computed, ref } from 'vue'
import { apiFetch } from '../api'

const props = defineProps<{
  open: boolean
  workspace: string
  overview: any | null
  usage: any | null
  loadingUsage: boolean
  skills: any[]
  rules: any[]
  brainFiles: any[]
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'refresh-overview'): void
  (e: 'refresh-usage'): void
}>()

const tab = ref<'status' | 'skills' | 'permissions' | 'mcp'>('status')
const skillSearch = ref('')
const skillSource = ref('all')
const selectedSkill = ref<any | null>(null)
const loadingSkill = ref(false)
const expandedRuleId = ref<string | null>(null)

const skillSources = computed(() => {
  const s = new Set<string>()
  for (const sk of props.skills) s.add(sk.source)
  return ['all', ...Array.from(s)]
})

const filteredSkills = computed(() => {
  const q = skillSearch.value.trim().toLowerCase()
  return props.skills.filter((sk) => {
    if (skillSource.value !== 'all' && sk.source !== skillSource.value) return false
    if (!q) return true
    return (
      (sk.name || '').toLowerCase().includes(q) ||
      (sk.description || '').toLowerCase().includes(q) ||
      (sk.source || '').toLowerCase().includes(q)
    )
  })
})

async function openSkill(sk: any) {
  loadingSkill.value = true
  selectedSkill.value = { ...sk, content: 'Yükleniyor...' }
  try {
    const data = await apiFetch(
      `/api/agent/skills/${encodeURIComponent(sk.id)}?workspace=${encodeURIComponent(props.workspace)}`,
    )
    selectedSkill.value = data
  } catch (err: any) {
    selectedSkill.value = { ...sk, content: `Hata: ${err?.message || err}` }
  } finally {
    loadingSkill.value = false
  }
}

function pctClass(pct: number | null | undefined): string {
  if (pct == null) return ''
  if (pct <= 15) return 'crit'
  if (pct <= 35) return 'warn'
  return ''
}

function fmtReset(iso: string): string {
  if (!iso) return ''
  try {
    return new Date(iso).toLocaleString('tr-TR', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
  } catch {
    return iso
  }
}
</script>

<template>
  <aside v-if="open" class="inspector open">
    <div style="padding: 12px 14px; border-bottom: 1px solid var(--border); display: flex; align-items: center; justify-content: space-between;">
      <div>
        <div style="font-weight: 700; font-size: 14px;">AGY Ajan &amp; Yetki Denetçisi</div>
        <div style="font-size: 11px; color: var(--text-dim); font-family: var(--mono);">{{ workspace }}</div>
      </div>
      <div style="display: flex; gap: 6px;">
        <button class="btn btn-ghost" style="padding: 5px 8px; font-size: 12px;" title="Yenile" @click="emit('refresh-overview')">↻</button>
        <button class="btn btn-ghost" style="padding: 5px 9px; font-size: 12px;" @click="emit('close')">✕</button>
      </div>
    </div>

    <div class="inspector-tabs">
      <button class="tab-btn" :class="{ active: tab === 'status' }" @click="tab = 'status'">Durum &amp; Kota</button>
      <button class="tab-btn" :class="{ active: tab === 'skills' }" @click="tab = 'skills'">Skills ({{ skills.length }})</button>
      <button class="tab-btn" :class="{ active: tab === 'permissions' }" @click="tab = 'permissions'">Yetkiler &amp; Kurallar</button>
      <button class="tab-btn" :class="{ active: tab === 'mcp' }" @click="tab = 'mcp'">MCP ({{ overview?.mcp_servers?.length || 0 }})</button>
    </div>

    <div class="inspector-body">
      <!-- TAB 1: STATUS & QUOTA -->
      <template v-if="tab === 'status'">
        <div class="info-card">
          <h4>
            <span>AGY Oturum Durumu</span>
            <span class="pill" :class="overview?.settings?.oauth?.authenticated ? 'pill-green' : 'pill-red'">
              {{ overview?.settings?.oauth?.authenticated ? 'Bağlı' : 'Oturum Yok' }}
            </span>
          </h4>
          <div class="kv-row"><span class="kv-k">CLI Sürümü</span><span class="kv-v">{{ overview?.agy_version || '-' }}</span></div>
          <div class="kv-row"><span class="kv-k">Linux Kullanıcısı</span><span class="kv-v">{{ overview?.settings?.linux_user || '-' }}</span></div>
          <div class="kv-row">
            <span class="kv-k">Redis Senkronizasyon</span>
            <span class="pill" :class="overview?.redis?.connected ? 'pill-green' : 'pill-amber'">
              {{ overview?.redis?.connected ? `Bağlı (v${overview.redis.version || 'OK'})` : 'Kapalı' }}
            </span>
          </div>
          <div class="kv-row"><span class="kv-k">Aktif Paralel Sohbet</span><span class="kv-v">{{ overview?.active_runs?.length || 0 }} / {{ overview?.max_concurrent_runs || 3 }}</span></div>
          <div class="kv-row"><span class="kv-k">Varsayılan Model</span><span class="kv-v">{{ overview?.settings?.active_model || '-' }}</span></div>
          <div class="kv-row"><span class="kv-k">.gemini Dizini</span><span class="kv-v">{{ overview?.settings?.gemini_dir || '~/.gemini' }}</span></div>
          <div class="kv-row"><span class="kv-k">OAuth Son Güncelleme</span><span class="kv-v">{{ fmtReset(overview?.settings?.oauth?.updated_at) || '-' }}</span></div>
        </div>

        <div class="info-card">
          <h4>
            <span>Canlı Kota (/usage · 0 Token)</span>
            <button class="btn btn-ghost" style="padding: 2px 8px; font-size: 11px;" :disabled="loadingUsage" @click="emit('refresh-usage')">
              {{ loadingUsage ? '...' : 'Yenile' }}
            </button>
          </h4>
          <div v-if="!usage" style="font-size: 12px; color: var(--text-dim);">Kota bilgisi yükleniyor...</div>
          <div v-else-if="!usage.ok" style="font-size: 12px; color: #fca5a5;">{{ usage.error || 'Kota okunamadı' }}</div>
          <template v-else>
            <div v-for="grp in usage.groups" :key="grp.name" style="display: flex; flex-direction: column; gap: 6px; padding-top: 4px;">
              <div style="font-weight: 600; font-size: 12.5px;">{{ grp.name }}</div>
              <div v-for="b in grp.buckets" :key="b.id + b.window" style="display: flex; flex-direction: column; gap: 3px;">
                <div class="kv-row" style="font-size: 11.5px;">
                  <span class="kv-k">{{ b.window }}</span>
                  <span class="kv-v">
                    %{{ b.remaining_pct ?? '?' }}
                    <span v-if="b.reset_time" style="color: var(--text-dim);"> ({{ fmtReset(b.reset_time) }})</span>
                  </span>
                </div>
                <div class="progress-track">
                  <div class="progress-fill" :class="pctClass(b.remaining_pct)" :style="{ width: `${b.remaining_pct ?? 0}%` }"></div>
                </div>
              </div>
            </div>
          </template>
        </div>

        <div v-if="overview?.system" class="info-card">
          <h4><span>Sunucu Sağlığı &amp; Süreçler</span></h4>
          <div class="kv-row">
            <span class="kv-k">RAM Kullanımı</span>
            <span class="kv-v">{{ overview.system.ram_used_mb }} / {{ overview.system.ram_total_mb }} MB (%{{ overview.system.ram_used_pct }})</span>
          </div>
          <div class="progress-track">
            <div class="progress-fill" :class="overview.system.ram_used_pct > 85 ? 'crit' : overview.system.ram_used_pct > 70 ? 'warn' : ''" :style="{ width: `${overview.system.ram_used_pct}%` }"></div>
          </div>
          <div class="kv-row"><span class="kv-k">Load Average</span><span class="kv-v">{{ overview.system.load_avg.join(', ') }}</span></div>
          <div class="kv-row"><span class="kv-k">PSI Memory avg10</span><span class="kv-v">{{ overview.system.psi_mem_avg10 }}</span></div>
          <div class="kv-row"><span class="kv-k">Aktif AGY Süreci</span><span class="kv-v">{{ overview.system.agy_process_count }}</span></div>
        </div>

        <div v-if="brainFiles.length" class="info-card">
          <h4><span>Aktif Oturum Brain Dosyaları</span></h4>
          <div v-for="bf in brainFiles" :key="bf.name" class="kv-row">
            <span class="kv-k" style="font-family: var(--mono); font-size: 11.5px;">{{ bf.name }}</span>
            <span class="kv-v">{{ (bf.size_bytes / 1024).toFixed(1) }} KB</span>
          </div>
        </div>
      </template>

      <!-- TAB 2: SKILLS -->
      <template v-else-if="tab === 'skills'">
        <template v-if="selectedSkill">
          <button class="btn btn-ghost" style="align-self: flex-start; padding: 5px 10px; font-size: 12px;" @click="selectedSkill = null">
            ← Tüm Skills Listesi
          </button>
          <div class="info-card">
            <div style="font-weight: 700; font-size: 14px;">{{ selectedSkill.name }}</div>
            <div style="display: flex; gap: 6px; flex-wrap: wrap;">
              <span class="pill pill-blue">{{ selectedSkill.source }}</span>
              <span class="pill">{{ (selectedSkill.size_bytes / 1024).toFixed(1) }} KB</span>
            </div>
            <div style="font-family: var(--mono); font-size: 11px; color: var(--text-dim); word-break: break-all;">
              {{ selectedSkill.path }}
            </div>
            <div class="code-block">{{ loadingSkill ? 'Yükleniyor...' : selectedSkill.content }}</div>
          </div>
        </template>
        <template v-else>
          <div style="display: flex; gap: 6px;">
            <input v-model="skillSearch" class="input" style="padding: 7px 10px; font-size: 12.5px;" placeholder="Skill ara (cloudflare, firebase, ...)..." />
            <select v-model="skillSource" class="select-sm" style="max-width: 130px;">
              <option v-for="src in skillSources" :key="src" :value="src">{{ src === 'all' ? 'Tümü' : src }}</option>
            </select>
          </div>
          <div style="font-size: 11.5px; color: var(--text-dim);">{{ filteredSkills.length }} / {{ skills.length }} skill listeleniyor (içerik için tıklayın)</div>
          <button v-for="sk in filteredSkills" :key="sk.id" class="skill-item" @click="openSkill(sk)">
            <div style="display: flex; justify-content: space-between; align-items: center; gap: 6px;">
              <span class="skill-name">{{ sk.name }}</span>
              <span class="pill" style="font-size: 10px;">{{ sk.source }}</span>
            </div>
            <div class="skill-desc">{{ sk.description || sk.path }}</div>
          </button>
        </template>
      </template>

      <!-- TAB 3: PERMISSIONS & RULES -->
      <template v-else-if="tab === 'permissions'">
        <div class="info-card">
          <h4><span>AGY Yetkileri (settings.json)</span></h4>
          <div class="kv-row">
            <span class="kv-k">Non-Workspace Erişim</span>
            <span class="pill" :class="overview?.settings?.allow_non_workspace_access ? 'pill-green' : 'pill-amber'">
              {{ overview?.settings?.allow_non_workspace_access ? 'Açık' : 'Kapalı' }}
            </span>
          </div>
          <div class="kv-row"><span class="kv-k">Güvenilen Dizin Sayısı</span><span class="kv-v">{{ overview?.settings?.trusted_workspaces_count || 0 }}</span></div>
          <div class="kv-row"><span class="kv-k">İzinli Komut Kuralı</span><span class="kv-v">{{ overview?.settings?.allow_rules_count || 0 }}</span></div>

          <details class="thinking-box" style="margin: 6px 0 0;">
            <summary>Güvenilen Çalışma Alanları ({{ overview?.settings?.trusted_workspaces_count || 0 }})</summary>
            <div class="thinking-body">{{ (overview?.settings?.trusted_workspaces || []).join('\n') || 'Yok' }}</div>
          </details>

          <details class="thinking-box" style="margin: 4px 0 0;">
            <summary>İzin Verilen Komutlar ({{ overview?.settings?.allow_rules_count || 0 }})</summary>
            <div class="thinking-body">{{ (overview?.settings?.allow_rules || []).join('\n') || 'Yok' }}</div>
          </details>
        </div>

        <div class="info-card">
          <h4><span>GEMINI.md, AGENTS.md &amp; Kurallar ({{ rules.length }})</span></h4>
          <div v-if="rules.length === 0" style="font-size: 12px; color: var(--text-dim);">Kural dosyası bulunamadı.</div>
          <div v-for="r in rules" :key="r.id" style="border: 1px solid var(--border); border-radius: 8px; overflow: hidden;">
            <button
              style="width: 100%; padding: 8px 10px; display: flex; justify-content: space-between; align-items: center; background: #0d121a; font-size: 12.5px; font-weight: 600;"
              @click="expandedRuleId = expandedRuleId === r.id ? null : r.id"
            >
              <span>📄 {{ r.label }}</span>
              <span class="pill" style="font-size: 10px;">{{ r.source }}</span>
            </button>
            <div v-if="expandedRuleId === r.id" class="code-block" style="border: none; border-top: 1px solid var(--border); border-radius: 0;">
              {{ r.content }}
            </div>
          </div>
        </div>
      </template>

      <!-- TAB 4: MCP & PLUGINS -->
      <template v-else-if="tab === 'mcp'">
        <div class="info-card">
          <h4><span>MCP Sunucuları ({{ overview?.mcp_servers?.length || 0 }})</span></h4>
          <div
            v-for="srv in (overview?.mcp_servers || [])"
            :key="srv.source + ':' + srv.name"
            style="border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; background: #0d121a; display: flex; flex-direction: column; gap: 4px;"
          >
            <div style="display: flex; justify-content: space-between; align-items: center;">
              <span style="font-weight: 700; font-size: 13px;">🔌 {{ srv.name }}</span>
              <span class="pill pill-blue" style="font-size: 10px;">{{ srv.transport }}</span>
            </div>
            <div style="font-family: var(--mono); font-size: 11px; color: var(--text-dim); word-break: break-all;">
              {{ srv.server_url || [srv.command, ...(srv.args || [])].join(' ') }}
            </div>
            <div v-if="overview?.cached_mcp_tools?.[srv.name]?.length" style="display: flex; flex-wrap: wrap; gap: 4px; margin-top: 3px;">
              <span v-for="t in overview.cached_mcp_tools[srv.name]" :key="t" class="pill" style="font-size: 10px;">{{ t }}</span>
            </div>
          </div>
        </div>

        <div class="info-card">
          <h4><span>Kurulu Eklentiler ({{ overview?.plugins?.length || 0 }})</span></h4>
          <div v-for="pl in (overview?.plugins || [])" :key="pl.name" class="kv-row">
            <span class="kv-k">🧩 {{ pl.name }}</span>
            <span class="kv-v">{{ pl.version }}</span>
          </div>
        </div>
      </template>
    </div>
  </aside>
</template>
