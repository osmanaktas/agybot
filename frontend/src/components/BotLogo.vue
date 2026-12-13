<script setup lang="ts">
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    size?: number
    animated?: boolean
    glow?: boolean
    uid?: string
  }>(),
  {
    size: 64,
    animated: true,
    glow: false,
    uid: 'bot',
  },
)

const frameId = computed(() => `botFrame-${props.uid}`)
const eyeId = computed(() => `botEye-${props.uid}`)
</script>

<template>
  <div
    class="bot-logo-wrap"
    :class="{ 'bot-logo-glow': glow, 'bot-logo-float': animated && glow }"
    aria-hidden="true"
  >
    <svg
      viewBox="0 0 64 64"
      :width="size"
      :height="size"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      <defs>
        <linearGradient :id="frameId" x1="6" y1="6" x2="58" y2="58" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#1e293b" />
          <stop offset="100%" stop-color="#0f172a" />
        </linearGradient>
        <linearGradient :id="eyeId" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#60a5fa" />
          <stop offset="100%" stop-color="#34d399" />
        </linearGradient>
      </defs>
      <rect
        x="4"
        y="10"
        width="56"
        height="44"
        rx="16"
        :fill="`url(#${frameId})`"
        stroke="#334155"
        stroke-width="2"
      />
      <rect
        x="10"
        y="17"
        width="44"
        height="30"
        rx="11"
        fill="#070b12"
        stroke="#1e293b"
        stroke-width="1.5"
      />
      <rect
        :class="animated ? 'bot-eye' : ''"
        x="19"
        y="25"
        width="9"
        height="14"
        rx="4.5"
        :fill="`url(#${eyeId})`"
      />
      <rect
        :class="animated ? 'bot-eye' : ''"
        x="36"
        y="25"
        width="9"
        height="14"
        rx="4.5"
        :fill="`url(#${eyeId})`"
      />
      <circle :class="animated ? 'bot-eye-glint' : ''" cx="22.5" cy="28.5" r="1.6" fill="#e0f2fe" opacity="0.92" />
      <circle :class="animated ? 'bot-eye-glint' : ''" cx="39.5" cy="28.5" r="1.6" fill="#e0f2fe" opacity="0.92" />
    </svg>
  </div>
</template>
