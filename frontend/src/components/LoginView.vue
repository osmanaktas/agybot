<script setup lang="ts">
import { ref } from 'vue'
import { apiFetch, setToken } from '../api'

const emit = defineEmits<{ (e: 'logged-in'): void }>()

const password = ref('')
const loading = ref(false)
const error = ref('')

async function handleLogin() {
  if (!password.value.trim() || loading.value) return
  loading.value = true
  error.value = ''
  try {
    const res = await apiFetch<{ token: string }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ password: password.value }),
    })
    setToken(res.token)
    password.value = ''
    emit('logged-in')
  } catch (err: any) {
    error.value = err?.message || 'Giriş başarısız.'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-shell">
    <form class="login-card" @submit.prevent="handleLogin">
      <div class="login-hero">
        <div class="bot-logo-lg" aria-hidden="true">
          <svg viewBox="0 0 64 64" width="60" height="60" fill="none" xmlns="http://www.w3.org/2000/svg">
            <defs>
              <linearGradient id="botFrame" x1="6" y1="6" x2="58" y2="58" gradientUnits="userSpaceOnUse">
                <stop offset="0%" stop-color="#1e293b" />
                <stop offset="100%" stop-color="#0f172a" />
              </linearGradient>
              <linearGradient id="botEye" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="#60a5fa" />
                <stop offset="100%" stop-color="#34d399" />
              </linearGradient>
            </defs>
            <rect x="4" y="10" width="56" height="44" rx="16" fill="url(#botFrame)" stroke="#334155" stroke-width="2" />
            <rect x="10" y="17" width="44" height="30" rx="11" fill="#070b12" stroke="#1e293b" stroke-width="1.5" />
            <rect class="bot-eye" x="19" y="25" width="9" height="14" rx="4.5" fill="url(#botEye)" />
            <rect class="bot-eye" x="36" y="25" width="9" height="14" rx="4.5" fill="url(#botEye)" />
            <circle cx="22.5" cy="28.5" r="1.6" fill="#e0f2fe" opacity="0.9" />
            <circle cx="39.5" cy="28.5" r="1.6" fill="#e0f2fe" opacity="0.9" />
          </svg>
        </div>
        <h1>AGYBot</h1>
      </div>

      <input
        id="pw"
        v-model="password"
        class="input"
        type="password"
        autocomplete="current-password"
        placeholder="Şifre"
        autofocus
      />

      <button
        type="submit"
        class="btn btn-primary"
        style="width: 100%; margin-top: 12px; padding: 11px;"
        :disabled="loading || !password.trim()"
      >
        {{ loading ? 'Giriş yapılıyor...' : 'Giriş Yap' }}
      </button>

      <div v-if="error" class="error-banner">{{ error }}</div>
    </form>
  </div>
</template>
