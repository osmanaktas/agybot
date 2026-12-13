import { ref } from 'vue'

const STORAGE_KEY = 'agybot_ui_scale'
export const DEFAULT_UI_SCALE = 1.08
export const MIN_UI_SCALE = 0.85
export const MAX_UI_SCALE = 1.55
export const SCALE_STEP = 0.08

function readInitialScale(): number {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const parsed = Number(raw)
      if (Number.isFinite(parsed) && parsed >= MIN_UI_SCALE && parsed <= MAX_UI_SCALE) {
        return Math.round(parsed * 100) / 100
      }
    }
  } catch {
    // ignore storage restrictions
  }
  return DEFAULT_UI_SCALE
}

const uiScale = ref<number>(readInitialScale())

export function applyUiScale(val: number) {
  const clamped = Math.max(MIN_UI_SCALE, Math.min(MAX_UI_SCALE, Math.round(val * 100) / 100))
  uiScale.value = clamped
  document.documentElement.style.setProperty('--ui-scale', String(clamped))
  try {
    localStorage.setItem(STORAGE_KEY, String(clamped))
  } catch {
    // ignore
  }
}

export function initUiScale() {
  applyUiScale(uiScale.value)
}

export function useFontScale() {
  const increase = () => applyUiScale(uiScale.value + SCALE_STEP)
  const decrease = () => applyUiScale(uiScale.value - SCALE_STEP)
  const reset = () => applyUiScale(DEFAULT_UI_SCALE)
  return {
    uiScale,
    increase,
    decrease,
    reset,
    minScale: MIN_UI_SCALE,
    maxScale: MAX_UI_SCALE,
    defaultScale: DEFAULT_UI_SCALE,
  }
}
