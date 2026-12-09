<template>
  <!-- How full this conversation's context is. Hidden until a model call has
       reported a size. Hover, focus or click opens the detail card. -->
  <span
    v-if="ratio !== null"
    ref="root"
    class="dac-context"
    part="context"
    @mouseenter="open = true"
    @mouseleave="open = pinned"
  >
    <button
      type="button"
      class="dac-context-ring"
      :class="{ 'is-high': ratio >= HIGH }"
      part="context-ring"
      :aria-label="`上下文已用 ${percent}%`"
      :aria-expanded="open"
      aria-haspopup="dialog"
      @click="toggle"
      @focus="open = true"
      @blur="open = pinned"
      @keydown.escape="close"
    >
      <svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
        <circle class="dac-context-track" cx="10" cy="10" r="7.5" fill="none" stroke-width="2.5" />
        <circle
          class="dac-context-fill"
          cx="10" cy="10" r="7.5" fill="none" stroke-width="2.5"
          :stroke-dasharray="`${CIRCUMFERENCE * ratio} ${CIRCUMFERENCE}`"
          transform="rotate(-90 10 10)"
          stroke-linecap="round"
        />
      </svg>
    </button>
    <div v-if="open" class="dac-context-card" part="context-card" role="dialog" aria-label="上下文用量">
      <div class="dac-context-head">
        <span class="dac-context-title">上下文</span>
        <span class="dac-context-percent" :class="{ 'is-high': ratio >= HIGH }">{{ percent }}%</span>
      </div>
      <div class="dac-context-bar" aria-hidden="true">
        <span :class="{ 'is-high': ratio >= HIGH }" :style="{ width: `${percent}%` }" />
      </div>
      <div class="dac-context-row">
        <span>已用</span>
        <span class="dac-context-num">{{ formatTokenCount(used) }} / {{ formatTokenCount(window) }} tokens</span>
      </div>
      <div class="dac-context-row">
        <span>剩余</span>
        <span class="dac-context-num">{{ formatTokenCount(Math.max(0, window - used)) }}</span>
      </div>
      <p class="dac-context-note">
        约 {{ formatTokenCount(compactAt) }} 时自动压缩，较早的对话会被总结后继续。
      </p>
    </div>
  </span>
</template>
<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { compactionPoint, formatTokenCount } from '../core/contextUsage.js'

const props = defineProps({
  used: { type: Number, default: null },
  window: { type: Number, default: null },
})
const HIGH = 0.8
const CIRCUMFERENCE = 2 * Math.PI * 7.5
const root = ref(null)
const open = ref(false)
const pinned = ref(false)
const ratio = computed(() => {
  if (!Number.isFinite(props.used) || !Number.isFinite(props.window) || props.window <= 0 || props.used < 0) return null
  return Math.min(1, props.used / props.window)
})
const percent = computed(() => Math.round((ratio.value || 0) * 100))
const compactAt = computed(() => compactionPoint(props.window))
function toggle() { pinned.value = !pinned.value; open.value = pinned.value }
function close() { pinned.value = false; open.value = false }
function onOutside(event) { if (pinned.value && !event.composedPath().includes(root.value)) close() }
onMounted(() => document.addEventListener('pointerdown', onOutside))
onBeforeUnmount(() => document.removeEventListener('pointerdown', onOutside))
</script>
<style>
.dac-context { position: relative; display: inline-flex; flex: none; }
.dac-context-ring { display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 28px; padding: 0; border: 0; border-radius: 6px; background: transparent; color: var(--dac-primary, #3b82f6); cursor: pointer; }
.dac-context-ring:hover, .dac-context-ring[aria-expanded="true"] { background: var(--dac-thinking-hover-bg, #f1f5f9); }
.dac-context-ring:focus-visible { outline: 2px solid var(--dac-primary, #3b82f6); outline-offset: 1px; }
.dac-context-ring.is-high { color: #d97706; }
.dac-context-track { stroke: #e2e8f0; }
.dac-context-fill { stroke: currentColor; transition: stroke-dasharray 200ms ease; }
.dac-context-card { position: absolute; right: 0; bottom: calc(100% + 8px); z-index: 20; width: 240px; padding: 12px; border: 1px solid #e2e8f0; border-radius: 10px; background: #fff; box-shadow: 0 8px 24px rgb(15 23 42 / 12%); color: #334155; font-size: 12px; line-height: 1.5; cursor: default; }
.dac-context-head { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 8px; }
.dac-context-title { font-weight: 600; font-size: 13px; }
.dac-context-percent { font-weight: 600; font-variant-numeric: tabular-nums; color: var(--dac-primary, #3b82f6); }
.dac-context-percent.is-high { color: #d97706; }
.dac-context-bar { height: 6px; margin-bottom: 10px; overflow: hidden; border-radius: 999px; background: #e2e8f0; }
.dac-context-bar span { display: block; height: 100%; border-radius: inherit; background: var(--dac-primary, #3b82f6); }
.dac-context-bar span.is-high { background: #d97706; }
.dac-context-row { display: flex; justify-content: space-between; gap: 12px; color: #64748b; }
.dac-context-num { color: #334155; font-variant-numeric: tabular-nums; }
.dac-context-note { margin: 8px 0 0; padding-top: 8px; border-top: 1px solid #f1f5f9; color: #64748b; font-size: 11px; }
</style>
