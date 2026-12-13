<script setup lang="ts">
import { ref } from 'vue'
import { apiFetch, setToken } from '../api'
import { useI18n } from '../i18n'
import BotLogo from './BotLogo.vue'

const emit = defineEmits<{ (e: 'logged-in'): void }>()
const { locale, t, setLocale } = useI18n()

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
    error.value = err?.message || t.value.login.failed
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-shell">
    <form class="login-card" @submit.prevent="handleLogin">
      <div class="login-lang-row">
        <div class="lang-seg">
          <button type="button" class="lang-seg-btn" :class="{ active: locale === 'tr' }" @click="setLocale('tr')">TR</button>
          <button type="button" class="lang-seg-btn" :class="{ active: locale === 'en' }" @click="setLocale('en')">EN</button>
        </div>
      </div>

      <div class="login-hero">
        <BotLogo :size="68" :animated="true" :glow="true" uid="login" />
        <h1>AGYBot</h1>
      </div>

      <input
        id="pw"
        v-model="password"
        class="input"
        type="password"
        autocomplete="current-password"
        :placeholder="t.login.passwordPlaceholder"
        autofocus
      />

      <button
        type="submit"
        class="btn btn-primary login-submit-btn"
        :disabled="loading || !password.trim()"
      >
        {{ loading ? t.login.submitting : t.login.submit }}
      </button>

      <div v-if="error" class="error-banner">{{ error }}</div>
    </form>
  </div>
</template>
