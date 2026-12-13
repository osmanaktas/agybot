<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { apiFetch } from '../api'
import { useI18n } from '../i18n'

const props = defineProps<{
  open: boolean
  initialStatus?: any | null
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'updated', status: any): void
}>()

const { t, getDateLocale } = useI18n()

const status = ref<any | null>(props.initialStatus || null)
const loadingStatus = ref(false)
const password = ref('')
const showPassword = ref(false)
const saving = ref(false)
const testing = ref(false)
const removing = ref(false)
const errorMsg = ref('')
const successMsg = ref('')

const busy = computed(() => saving.value || testing.value || removing.value)
const isConfigured = computed(() => Boolean(status.value?.configured))
const isCorrupted = computed(() => Boolean(status.value?.corrupted))

watch(
  () => props.initialStatus,
  (val) => {
    if (val && !status.value) status.value = val
  },
)

watch(
  () => props.open,
  (isOpen) => {
    if (isOpen) {
      password.value = ''
      showPassword.value = false
      errorMsg.value = ''
      successMsg.value = ''
      refreshStatus()
    } else {
      password.value = ''
      showPassword.value = false
    }
  },
)

function mapError(code?: string): string {
  if (!code) return t.value.sudo.errGeneric
  if (code === 'authentication_failed') return t.value.sudo.errAuthFailed
  if (code === 'timeout') return t.value.sudo.errTimeout
  return code
}

function fmtDate(iso?: string | null): string {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString(getDateLocale(), {
      year: 'numeric',
      month: 'short',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
    })
  } catch {
    return iso
  }
}

async function refreshStatus() {
  loadingStatus.value = true
  try {
    const res = await apiFetch<{ sudo_vault: any }>('/api/security/sudo')
    status.value = res.sudo_vault
    emit('updated', res.sudo_vault)
  } catch (err: any) {
    errorMsg.value = err?.message || t.value.sudo.errGeneric
  } finally {
    loadingStatus.value = false
  }
}

async function handleSave() {
  if (!password.value || busy.value) return
  saving.value = true
  errorMsg.value = ''
  successMsg.value = ''
  try {
    const res = await apiFetch<{ saved: boolean; sudo_vault: any }>('/api/security/sudo', {
      method: 'POST',
      body: JSON.stringify({ password: password.value, verify: true }),
    })
    password.value = ''
    showPassword.value = false
    status.value = res.sudo_vault
    emit('updated', res.sudo_vault)
    successMsg.value = t.value.sudo.savedOk
  } catch (err: any) {
    errorMsg.value = mapError(err?.message)
  } finally {
    saving.value = false
  }
}

async function handleTest() {
  if (busy.value || !isConfigured.value) return
  testing.value = true
  errorMsg.value = ''
  successMsg.value = ''
  try {
    const res = await apiFetch<{ ok: boolean; reason: string; sudo_vault: any }>('/api/security/sudo/test', {
      method: 'POST',
    })
    status.value = res.sudo_vault
    emit('updated', res.sudo_vault)
    if (res.ok) {
      successMsg.value = t.value.sudo.testOk
    } else {
      errorMsg.value = mapError(res.reason)
    }
  } catch (err: any) {
    errorMsg.value = mapError(err?.message)
  } finally {
    testing.value = false
  }
}

async function handleRemove() {
  if (busy.value) return
  if (!window.confirm(t.value.sudo.confirmRemove)) return
  removing.value = true
  errorMsg.value = ''
  successMsg.value = ''
  try {
    const res = await apiFetch<{ deleted: boolean; sudo_vault: any }>('/api/security/sudo', {
      method: 'DELETE',
    })
    password.value = ''
    showPassword.value = false
    status.value = res.sudo_vault
    emit('updated', res.sudo_vault)
    successMsg.value = t.value.sudo.removedOk
  } catch (err: any) {
    errorMsg.value = mapError(err?.message)
  } finally {
    removing.value = false
  }
}

function handleKeydown(e: KeyboardEvent) {
  if (props.open && e.key === 'Escape' && !busy.value) {
    emit('close')
  }
}

onMounted(() => window.addEventListener('keydown', handleKeydown))
onBeforeUnmount(() => window.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="modal-backdrop"
      role="dialog"
      aria-modal="true"
      :aria-label="t.sudo.title"
      @click.self="!busy && emit('close')"
    >
      <div class="modal-card vault-modal">
        <div class="modal-header">
          <div class="modal-title-wrap">
            <span class="vault-icon-badge">🔐</span>
            <div>
              <h3 class="modal-title">{{ t.sudo.title }}</h3>
              <p class="modal-subtitle">{{ t.sudo.subtitle }}</p>
            </div>
          </div>
          <button
            type="button"
            class="btn btn-ghost btn-xs"
            :disabled="busy"
            :title="t.common.close"
            @click="emit('close')"
          >
            ✕
          </button>
        </div>

        <div class="modal-body">
          <!-- Status summary card -->
          <div class="vault-status-card">
            <div class="kv-row">
              <span class="kv-k">{{ t.sudo.statusLabel }}</span>
              <span
                class="pill"
                :class="
                  isConfigured
                    ? 'pill-green'
                    : isCorrupted
                      ? 'pill-amber'
                      : ''
                "
              >
                <span
                  v-if="isConfigured"
                  class="pulse-dot"
                  style="background: var(--green);"
                ></span>
                {{
                  loadingStatus && !status
                    ? t.common.loading
                    : isConfigured
                      ? t.sudo.statusActive
                      : isCorrupted
                        ? t.sudo.statusCorrupted
                        : t.sudo.statusInactive
                }}
              </span>
            </div>
            <div class="kv-row">
              <span class="kv-k">{{ t.sudo.linuxUser }}</span>
              <span class="kv-v mono-inline">{{ status?.linux_user || '—' }}</span>
            </div>
            <div class="kv-row">
              <span class="kv-k">{{ t.sudo.encryptionLabel }}</span>
              <span class="kv-v mono-inline">{{ status?.algorithm || 'AES-256-GCM' }}</span>
            </div>
            <div v-if="status?.updated_at" class="kv-row">
              <span class="kv-k">{{ t.sudo.updatedAt }}</span>
              <span class="kv-v">{{ fmtDate(status.updated_at) }}</span>
            </div>
          </div>

          <!-- Password input form -->
          <form class="vault-form" autocomplete="off" @submit.prevent="handleSave">
            <label class="dropdown-field">
              <span class="dropdown-label">
                {{ isConfigured ? t.sudo.inputLabelUpdate : t.sudo.inputLabel }}
              </span>
              <div class="vault-pw-wrap">
                <input
                  v-model="password"
                  class="input vault-pw-input"
                  :type="showPassword ? 'text' : 'password'"
                  autocomplete="new-password"
                  spellcheck="false"
                  autocapitalize="off"
                  autocorrect="off"
                  :placeholder="t.sudo.inputPlaceholder"
                  :disabled="busy"
                />
                <button
                  type="button"
                  class="btn btn-ghost btn-xs vault-eye-btn"
                  :title="showPassword ? t.sudo.hidePassword : t.sudo.showPassword"
                  :disabled="busy"
                  @click="showPassword = !showPassword"
                >
                  {{ showPassword ? '🙈' : '👁' }}
                </button>
              </div>
            </label>

            <div class="vault-actions">
              <button
                type="submit"
                class="btn btn-primary"
                :disabled="busy || !password"
              >
                {{ saving ? t.sudo.saving : t.sudo.saveAndVerify }}
              </button>

              <button
                v-if="isConfigured"
                type="button"
                class="btn btn-ghost"
                :disabled="busy"
                @click="handleTest"
              >
                {{ testing ? t.sudo.testing : t.sudo.testBtn }}
              </button>

              <button
                v-if="isConfigured || isCorrupted"
                type="button"
                class="btn btn-danger-ghost"
                :disabled="busy"
                @click="handleRemove"
              >
                {{ removing ? t.sudo.removing : t.sudo.removeBtn }}
              </button>
            </div>
          </form>

          <div v-if="successMsg" class="success-banner">{{ successMsg }}</div>
          <div v-if="errorMsg" class="error-banner">{{ errorMsg }}</div>

          <!-- Security safeguards info -->
          <div class="vault-sec-box">
            <div class="vault-sec-title">🛡 {{ t.sudo.securityNotesTitle }}</div>
            <ul class="vault-sec-list">
              <li v-for="note in t.sudo.securityNotes" :key="note">{{ note }}</li>
            </ul>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>
