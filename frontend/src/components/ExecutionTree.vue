<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useI18n } from '../i18n'

const props = defineProps<{
  steps: any[]
  topics?: string[]
  thinking?: string
  active?: boolean
  activeStatus?: string
  durationSeconds?: number | null
  globalExpanded?: boolean
}>()

const { t } = useI18n()

const localExpanded = ref(false)
const openNodes = reactive<Record<string, boolean>>({})
const openSubNodes = reactive<Record<string, boolean>>({})

watch(
  () => props.globalExpanded,
  (val) => {
    if (typeof val === 'boolean') {
      localExpanded.value = val
    }
  },
  { immediate: true },
)

const isExpanded = computed(() => localExpanded.value)

const effectiveTopics = computed(() => {
  const out: string[] = []
  for (const tp of props.topics || []) {
    if (tp && !out.includes(tp)) out.push(tp)
  }
  for (const s of props.steps || []) {
    if (s.kind === 'thinking') {
      if (Array.isArray(s.topics) && s.topics.length) {
        for (const tp of s.topics) {
          if (tp && !out.includes(tp)) out.push(tp)
        }
      } else if (s.title && !out.includes(s.title)) {
        out.push(s.title)
      }
    }
  }
  return out
})

const toolCount = computed(() => (props.steps || []).filter((s) => s.kind === 'tool').length)
const thinkCount = computed(() => (props.steps || []).filter((s) => s.kind === 'thinking').length)

const hasAnything = computed(
  () =>
    props.active ||
    (props.steps && props.steps.length > 0) ||
    effectiveTopics.value.length > 0 ||
    Boolean(props.thinking),
)

const summaryHeadline = computed(() => {
  if (props.active) {
    return (
      props.activeStatus ||
      (effectiveTopics.value.length
        ? t.value.tree.thinkingTopic(effectiveTopics.value[effectiveTopics.value.length - 1])
        : t.value.tree.thinking)
    )
  }
  const parts: string[] = []
  if (props.steps && props.steps.length) parts.push(`${props.steps.length} ${t.value.tree.stepsWord}`)
  if (toolCount.value) parts.push(`${toolCount.value} ${t.value.tree.toolsWord}`)
  if (thinkCount.value) parts.push(`${thinkCount.value} ${t.value.tree.thinkingWord}`)
  if (props.durationSeconds) parts.push(`${props.durationSeconds}s`)
  return parts.length ? `${t.value.tree.flowSummary} · ${parts.join(' · ')}` : t.value.tree.flowDetail
})

const toolSteps = computed(() => (props.steps || []).filter((s) => s.kind === 'tool'))
const MAX_STRIP_TOPICS = 6
const MAX_STRIP_TOOLS = 12
const visibleTopics = computed(() =>
  effectiveTopics.value.length > MAX_STRIP_TOPICS
    ? effectiveTopics.value.slice(-MAX_STRIP_TOPICS)
    : effectiveTopics.value,
)
const hiddenToolsCount = computed(() => Math.max(0, toolSteps.value.length - MAX_STRIP_TOOLS))
const visibleToolSteps = computed(() =>
  hiddenToolsCount.value > 0 ? toolSteps.value.slice(-MAX_STRIP_TOOLS) : toolSteps.value,
)

function focusNode(stepId: string) {
  localExpanded.value = true
  openNodes[stepId] = true
}

function toggleTree() {
  localExpanded.value = !localExpanded.value
}

function toggleNode(id: string) {
  openNodes[id] = !openNodes[id]
}

function toggleSub(key: string) {
  openSubNodes[key] = !openSubNodes[key]
}

function expandAll(val: boolean) {
  for (const s of props.steps || []) {
    openNodes[s.id] = val
    openSubNodes[`${s.id}:params`] = val
    openSubNodes[`${s.id}:output`] = val
  }
}

function nodeIcon(step: any): string {
  if (step.kind === 'init') return '🚀'
  if (step.kind === 'thinking') return '💭'
  if (step.kind === 'tool') return step.state === 'ACTIVE' ? '⏳' : '⚡'
  return '•'
}

function hasNodeDetails(step: any): boolean {
  return Boolean(step.detail || step.parameters || step.output || (step.topics && step.topics.length))
}
</script>

<template>
  <div v-if="hasAnything" class="exec-tree-wrap" :class="{ live: active }">
    <div class="exec-tree-bar" @click="toggleTree">
      <div class="exec-bar-left">
        <span class="tree-pm-btn" :title="isExpanded ? t.tree.hideDetail : t.tree.showDetail">
          {{ isExpanded ? '−' : '+' }}
        </span>
        <span v-if="active" class="pulse-dot running"></span>
        <span v-else class="pulse-dot" style="background: var(--green);"></span>
        <span class="exec-headline">{{ summaryHeadline }}</span>
      </div>
      <button
        type="button"
        class="exec-detail-toggle"
        @click.stop="toggleTree"
      >
        {{ isExpanded ? t.tree.hideDetail : t.tree.showDetail }}
        <kbd class="kbd-hint">Ctrl+O</kbd>
      </button>
    </div>

    <div v-if="effectiveTopics.length || toolSteps.length" class="topic-strip">
      <button
        v-if="hiddenToolsCount > 0"
        type="button"
        class="topic-pill"
        style="color: #94a3b8; border-style: dashed;"
        @click="localExpanded = true"
      >
        {{ t.tree.earlierSteps(hiddenToolsCount) }}
      </button>
      <button
        v-for="(topic, idx) in visibleTopics"
        :key="'t-' + idx"
        type="button"
        class="topic-pill"
        :title="topic"
        @click="localExpanded = true"
      >
        💭 {{ topic }}
      </button>
      <button
        v-for="ts in visibleToolSteps"
        :key="'s-' + ts.id"
        type="button"
        class="topic-pill"
        style="color: #93c5fd; border-color: #223552;"
        :title="ts.title"
        @click="focusNode(ts.id)"
      >
        {{ ts.state === 'ACTIVE' ? '⏳' : '⚡' }} {{ ts.title }}
      </button>
    </div>

    <div v-if="isExpanded" class="exec-tree-body">
      <div v-if="steps && steps.length" class="exec-tree-controls">
        <span class="exec-tree-count">{{ t.tree.stepTree }} ({{ steps.length }})</span>
        <div style="display: flex; gap: 6px;">
          <button type="button" class="mini-link" @click="expandAll(true)">{{ t.tree.expandAll }}</button>
          <button type="button" class="mini-link" @click="expandAll(false)">{{ t.tree.collapseAll }}</button>
        </div>
      </div>

      <ul v-if="steps && steps.length" class="tree-ul">
        <li v-for="step in steps" :key="step.id" class="tree-li">
          <div class="tree-node-row" @click="hasNodeDetails(step) && toggleNode(step.id)">
            <span
              class="tree-pm-sm"
              :class="{ muted: !hasNodeDetails(step) }"
            >
              {{ !hasNodeDetails(step) ? '·' : openNodes[step.id] ? '−' : '+' }}
            </span>
            <span class="tree-icon">{{ nodeIcon(step) }}</span>
            <span class="tree-title">{{ step.title }}</span>
            <span class="tree-meta">
              <span v-if="step.state === 'ACTIVE'" class="pill pill-blue pill-xs">{{ t.tree.runningPill }}</span>
              <span v-else-if="step.duration_seconds != null">{{ step.duration_seconds }}s</span>
              <span v-if="step.thinking_tokens"> · {{ step.thinking_tokens }} tok</span>
            </span>
          </div>

          <div v-if="openNodes[step.id]" class="tree-children">
            <template v-if="step.kind === 'thinking'">
              <div v-if="step.topics && step.topics.length" class="tree-sub-topics">
                <div v-for="(tp, ti) in step.topics" :key="ti" class="tree-sub-topic-row">• {{ tp }}</div>
              </div>
              <pre v-if="step.detail" class="tree-pre">{{ step.detail }}</pre>
            </template>

            <template v-else-if="step.kind === 'init'">
              <div v-if="step.detail" class="tree-note">{{ step.detail }}</div>
            </template>

            <template v-else-if="step.kind === 'tool'">
              <div v-if="step.parameters" class="tree-sub-branch">
                <div class="tree-sub-row" @click="toggleSub(`${step.id}:params`)">
                  <span class="tree-pm-sm">{{ openSubNodes[`${step.id}:params`] ? '−' : '+' }}</span>
                  <span class="tree-sub-label">{{ t.tree.parameters }}</span>
                </div>
                <pre v-if="openSubNodes[`${step.id}:params`]" class="tree-pre">{{ step.parameters }}</pre>
              </div>

              <div v-if="step.output" class="tree-sub-branch">
                <div class="tree-sub-row" @click="toggleSub(`${step.id}:output`)">
                  <span class="tree-pm-sm">{{ openSubNodes[`${step.id}:output`] ? '−' : '+' }}</span>
                  <span class="tree-sub-label">{{ t.tree.outputChars(step.output.length) }}</span>
                </div>
                <pre v-if="openSubNodes[`${step.id}:output`]" class="tree-pre">{{ step.output }}</pre>
              </div>
            </template>
          </div>
        </li>
      </ul>

      <pre v-else-if="thinking" class="tree-pre">{{ thinking }}</pre>
      <div v-else class="exec-tree-wait">
        {{ t.tree.waitingSteps }}
      </div>
    </div>
  </div>
</template>
