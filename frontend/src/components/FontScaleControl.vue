<script setup lang="ts">
import { computed } from 'vue'
import { useFontScale } from '../fontScale'
import { useI18n } from '../i18n'

withDefaults(
  defineProps<{
    compact?: boolean
  }>(),
  { compact: false },
)

const { uiScale, increase, decrease, reset, minScale, maxScale } = useFontScale()
const { t } = useI18n()
const pctLabel = computed(() => `${Math.round(uiScale.value * 100)}%`)
</script>

<template>
  <div class="font-trick" :class="{ compact }" role="group" :aria-label="t.font.ariaLabel">
    <button
      type="button"
      class="font-trick-btn"
      :title="t.font.decrease"
      :disabled="uiScale <= minScale"
      @click="decrease"
    >
      A−
    </button>
    <button
      type="button"
      class="font-trick-pct"
      :title="t.font.reset"
      @click="reset"
    >
      {{ pctLabel }}
    </button>
    <button
      type="button"
      class="font-trick-btn"
      :title="t.font.increase"
      :disabled="uiScale >= maxScale"
      @click="increase"
    >
      A+
    </button>
  </div>
</template>
