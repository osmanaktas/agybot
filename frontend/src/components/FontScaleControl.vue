<script setup lang="ts">
import { computed } from 'vue'
import { useFontScale } from '../fontScale'

withDefaults(
  defineProps<{
    compact?: boolean
  }>(),
  { compact: false },
)

const { uiScale, increase, decrease, reset, minScale, maxScale } = useFontScale()
const pctLabel = computed(() => `${Math.round(uiScale.value * 100)}%`)
</script>

<template>
  <div class="font-trick" :class="{ compact }" role="group" aria-label="Yazı boyutu">
    <button
      type="button"
      class="font-trick-btn"
      title="Yazıyı küçült"
      :disabled="uiScale <= minScale"
      @click="decrease"
    >
      A−
    </button>
    <button
      type="button"
      class="font-trick-pct"
      title="Varsayılan yazı boyutuna dön"
      @click="reset"
    >
      {{ pctLabel }}
    </button>
    <button
      type="button"
      class="font-trick-btn"
      title="Yazıyı büyüt"
      :disabled="uiScale >= maxScale"
      @click="increase"
    >
      A+
    </button>
  </div>
</template>
