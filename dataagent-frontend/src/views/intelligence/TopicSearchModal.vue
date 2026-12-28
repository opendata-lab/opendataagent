<template>
  <div
    v-if="modelValue"
    class="tsm-backdrop"
    :class="{ 'is-contained': contained }"
    data-testid="topic-search-backdrop"
    @click.self="close"
  >
    <div
      class="tsm-dialog"
      role="dialog"
      aria-modal="true"
      aria-label="搜索会话"
      data-testid="topic-search-modal"
      @keydown="handleKeydown"
    >
      <div class="tsm-header">
        <svg class="tsm-search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <circle cx="11" cy="11" r="8" /><line x1="21" y1="21" x2="16.65" y2="16.65" />
        </svg>
        <input
          ref="inputRef"
          v-model="query"
          class="tsm-input"
          type="text"
          :placeholder="scopedByAgent ? `在「${displayAgentName}」中搜索会话标题或消息…` : '搜索会话标题或消息…'"
          aria-label="搜索会话关键词"
          data-testid="topic-search-input"
        >
        <button v-if="query" type="button" class="tsm-clear-btn" aria-label="清空搜索词" @click="clearQuery">&times;</button>
        <button type="button" class="tsm-close-btn" aria-label="关闭搜索" @click="close">Esc</button>
      </div>

      <div ref="listRef" class="tsm-body">
        <div v-if="!trimmedQuery" class="tsm-section-label">最近会话</div>

        <div v-if="loading && !displayItems.length" class="tsm-state" data-testid="topic-search-loading">搜索中…</div>
        <div v-else-if="errorText" class="tsm-state is-error" role="alert">{{ errorText }}</div>
        <div v-else-if="isCurrentSearchResult && !results.length" class="tsm-state" data-testid="topic-search-empty">
          {{ scopedByAgent ? `「${displayAgentName}」里没有包含「${trimmedQuery}」的会话` : `没有包含「${trimmedQuery}」的会话` }}
        </div>
        <div v-else-if="!trimmedQuery && !displayItems.length" class="tsm-state" data-testid="topic-search-empty-recent">暂无最近会话</div>

        <ul v-else class="tsm-list" role="listbox" aria-label="搜索结果">
          <li v-for="(item, idx) in displayItems" :key="item.topic_id" role="option" :aria-selected="idx === activeIndex">
            <button
              type="button"
              class="tsm-item"
              :class="{ 'is-active': idx === activeIndex }"
              :data-testid="`topic-search-item-${item.topic_id}`"
              @mouseenter="activeIndex = idx"
              @click="choose(item)"
            >
              <div class="tsm-item-top">
                <span class="tsm-item-title">
                  <template v-for="(seg, sIdx) in splitHighlights(item.title, item.title_highlights)" :key="sIdx">
                    <mark v-if="seg.match" class="tsm-mark">{{ seg.text }}</mark>
                    <template v-else>{{ seg.text }}</template>
                  </template>
                </span>
                <span class="tsm-item-date">{{ formatTime(item.updated_at) }}</span>
              </div>
              <div v-if="item.match_kind === 'content' && item.snippet?.text" class="tsm-item-snippet" data-testid="topic-search-snippet">
                <span class="tsm-item-sender">{{ item.sender_type === 'user' ? '我' : '助手' }}：</span>
                <template v-for="(seg, sIdx) in splitHighlights(item.snippet.text, item.snippet.highlights)" :key="sIdx">
                  <mark v-if="seg.match" class="tsm-mark">{{ seg.text }}</mark>
                  <template v-else>{{ seg.text }}</template>
                </template>
              </div>
            </button>
          </li>
        </ul>

        <div v-if="isCurrentSearchResult && hasMore" class="tsm-more-wrap">
          <button type="button" class="tsm-more-btn" data-testid="topic-search-load-more" :disabled="loadingMore" @click="loadMore">
            {{ loadingMore ? '加载中…' : '加载更多' }}
          </button>
        </div>
      </div>

      <div class="tsm-footer" data-testid="topic-search-footer">
        <span class="tsm-scope">{{ scopedByAgent ? `仅搜索「${displayAgentName}」下的本人会话` : '搜索我的会话' }}</span>
        <span class="tsm-hints">↑↓ 切换 · Enter 打开 · Esc 关闭</span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { formatRelativeTime } from '@/utils/time'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  agentId: { type: String, default: '' },
  agentName: { type: String, default: '智能数据助手' },
  recentTopics: { type: Array, default: () => [] },
  searchTopics: { type: Function, required: true },
  contained: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'select'])

const DEBOUNCE_MS = 220
const PAGE_LIMIT = 20

const inputRef = ref(null)
const listRef = ref(null)
const query = ref('')
const searchedQuery = ref('')
const searchedAgentId = ref('')
const results = ref([])
const nextCursor = ref(null)
const hasMore = ref(false)
const loading = ref(false)
const loadingMore = ref(false)
const errorText = ref('')
const activeIndex = ref(0)
let debounceTimer = null
let requestSeq = 0

const scopedByAgent = computed(() => Boolean(String(props.agentId || '').trim()))
const displayAgentName = computed(() => String(props.agentName || '').trim() || '智能数据助手')
const trimmedQuery = computed(() => query.value.trim())
const isCurrentSearchResult = computed(() => (
  Boolean(trimmedQuery.value)
  && searchedQuery.value === trimmedQuery.value
  && searchedAgentId.value === String(props.agentId || '').trim()
))

const normalizedRecent = computed(() => {
  const scopeId = String(props.agentId || '').trim()
  return (Array.isArray(props.recentTopics) ? props.recentTopics : [])
    .filter((t) => t?.topic_id && (!scopeId || !t.agent_id || String(t.agent_id) === scopeId))
    .slice(0, PAGE_LIMIT)
    .map((t) => ({
      topic_id: String(t.topic_id),
      title: String(t.title || '新话题'),
      title_highlights: [],
      updated_at: t.updated_at || t.created_at || '',
      match_kind: 'recent',
      message_id: null,
      sender_type: null,
      snippet: null,
    }))
})
const displayItems = computed(() => (
  trimmedQuery.value
    ? (isCurrentSearchResult.value ? results.value : [])
    : normalizedRecent.value
))

function splitHighlights(text, ranges) {
  const chars = Array.from(String(text || ''))
  if (!chars.length) return []
  if (!Array.isArray(ranges) || !ranges.length) return [{ text: chars.join(''), match: false }]
  const segments = []
  let pos = 0
  for (const span of ranges) {
    const start = Math.max(pos, Math.min(chars.length, Number(span?.[0]) || 0))
    const end = Math.max(start, Math.min(chars.length, Number(span?.[1]) || 0))
    if (start > pos) segments.push({ text: chars.slice(pos, start).join(''), match: false })
    if (end > start) segments.push({ text: chars.slice(start, end).join(''), match: true })
    pos = end
  }
  if (pos < chars.length) segments.push({ text: chars.slice(pos).join(''), match: false })
  return segments
}

const formatTime = (value) => (value ? formatRelativeTime(value) : '')
const clearDebounce = () => { if (debounceTimer) { clearTimeout(debounceTimer); debounceTimer = null } }
const close = () => emit('update:modelValue', false)
const clearQuery = () => { query.value = ''; inputRef.value?.focus?.() }

function resetResults() {
  results.value = []
  searchedQuery.value = ''
  searchedAgentId.value = ''
  nextCursor.value = null
  hasMore.value = false
  loading.value = false
  loadingMore.value = false
  errorText.value = ''
  activeIndex.value = 0
}

function resetState() {
  clearDebounce()
  requestSeq += 1
  query.value = ''
  resetResults()
}

async function runSearch(qText, reqAgentId) {
  const seq = ++requestSeq
  const scopeId = String(reqAgentId || '').trim()
  loading.value = true
  errorText.value = ''
  nextCursor.value = null
  hasMore.value = false
  try {
    const params = { q: qText, limit: PAGE_LIMIT }
    if (scopeId) params.agent_id = scopeId
    const payload = await props.searchTopics(params)
    if (seq !== requestSeq || String(props.agentId || '').trim() !== scopeId || trimmedQuery.value !== qText) return
    results.value = Array.isArray(payload?.items) ? payload.items : []
    nextCursor.value = payload?.next_cursor || null
    hasMore.value = Boolean(payload?.has_more && nextCursor.value)
    searchedQuery.value = qText
    searchedAgentId.value = scopeId
    activeIndex.value = 0
  } catch (err) {
    if (seq !== requestSeq || String(props.agentId || '').trim() !== scopeId || trimmedQuery.value !== qText) return
    results.value = []
    searchedQuery.value = qText
    searchedAgentId.value = scopeId
    errorText.value = String(err?.message || '搜索失败，请稍后重试')
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

async function loadMore() {
  if (!isCurrentSearchResult.value || !hasMore.value || !nextCursor.value || loadingMore.value) return
  const reqQuery = trimmedQuery.value
  const scopeId = String(props.agentId || '').trim()
  const seq = requestSeq
  loadingMore.value = true
  errorText.value = ''
  try {
    const params = { q: reqQuery, cursor: nextCursor.value, limit: PAGE_LIMIT }
    if (scopeId) params.agent_id = scopeId
    const payload = await props.searchTopics(params)
    if (seq !== requestSeq || String(props.agentId || '').trim() !== scopeId || trimmedQuery.value !== reqQuery) return
    const existing = new Set(results.value.map((r) => r.topic_id))
    const incoming = (Array.isArray(payload?.items) ? payload.items : []).filter((r) => r?.topic_id && !existing.has(r.topic_id))
    results.value = [...results.value, ...incoming]
    nextCursor.value = payload?.next_cursor || null
    hasMore.value = Boolean(payload?.has_more && nextCursor.value)
  } catch (err) {
    if (seq !== requestSeq || String(props.agentId || '').trim() !== scopeId || trimmedQuery.value !== reqQuery) return
    errorText.value = String(err?.message || '加载更多失败，请稍后重试')
  } finally {
    if (seq === requestSeq) loadingMore.value = false
  }
}

function choose(item) {
  if (!item?.topic_id) return
  if (trimmedQuery.value && !isCurrentSearchResult.value) return
  const qText = trimmedQuery.value
  const reqAgentId = String(props.agentId || '').trim()
  close()
  emit('select', {
    topicId: String(item.topic_id),
    messageId: item.message_id ? String(item.message_id) : '',
    query: item.match_kind === 'content' ? qText : '',
    matchKind: String(item.match_kind || 'recent'),
    agentId: reqAgentId,
  })
}

function handleKeydown(event) {
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    close()
    return
  }
  const items = displayItems.value
  if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && items.length) {
    event.preventDefault()
    const delta = event.key === 'ArrowDown' ? 1 : -1
    activeIndex.value = (activeIndex.value + delta + items.length) % items.length
    nextTick(() => listRef.value?.querySelector?.('.tsm-item.is-active')?.scrollIntoView?.({ block: 'nearest' }))
    return
  }
  if (event.key === 'Enter' && !event.isComposing && items.length) {
    event.preventDefault()
    choose(items[activeIndex.value] || items[0])
  }
}

watch(() => props.modelValue, (open) => {
  if (open) {
    resetState()
    nextTick(() => inputRef.value?.focus?.())
  } else {
    clearDebounce()
    requestSeq += 1
  }
}, { immediate: true })

watch(() => props.agentId, () => { if (props.modelValue) resetState() })

watch(query, (raw) => {
  if (!props.modelValue) return
  clearDebounce()
  requestSeq += 1
  resetResults()
  const qText = String(raw || '').trim()
  if (!qText) return
  const reqAgentId = props.agentId
  loading.value = true
  debounceTimer = setTimeout(() => { debounceTimer = null; void runSearch(qText, reqAgentId) }, DEBOUNCE_MS)
})

onBeforeUnmount(() => { clearDebounce(); requestSeq += 1 })
</script>

<style scoped>
.tsm-backdrop {
  position: fixed; inset: 0; z-index: 2000;
  display: flex; align-items: flex-start; justify-content: center;
  padding: min(11vh, 96px) 16px 24px;
  background: rgba(15, 23, 42, 0.42); box-sizing: border-box;
}
.tsm-backdrop.is-contained { position: absolute; z-index: 40; padding: 16px 12px; align-items: center; }
.tsm-dialog {
  width: min(580px, 100%); max-height: min(72vh, 560px);
  display: flex; flex-direction: column;
  background: #fff; border: 1px solid #e2e8f0; border-radius: 12px;
  box-shadow: 0 20px 50px rgba(15, 23, 42, 0.22);
  overflow: hidden; color: #162131; font-family: inherit;
}
.tsm-backdrop.is-contained .tsm-dialog { width: min(520px, calc(100% - 8px)); max-height: calc(100% - 8px); }
.tsm-header { display: flex; align-items: center; gap: 8px; padding: 12px 14px; border-bottom: 1px solid #eef2f6; }
.tsm-search-icon { width: 16px; height: 16px; flex: none; color: #64748b; }
.tsm-input { flex: 1; min-width: 0; border: none; outline: none; background: transparent; font-size: 14px; color: #0f172a; }
.tsm-input::placeholder { color: #94a3b8; }
.tsm-clear-btn, .tsm-close-btn {
  flex: none; border: 1px solid #e2e8f0; border-radius: 6px;
  background: #f8fafc; color: #64748b; font-size: 12px; line-height: 1; padding: 4px 7px; cursor: pointer;
}
.tsm-clear-btn { border: none; background: transparent; font-size: 16px; padding: 2px 6px; }
.tsm-clear-btn:hover, .tsm-close-btn:hover { color: #0f172a; background: #eef2f7; }
.tsm-body { flex: 1; min-height: 120px; overflow-y: auto; padding: 8px; }
.tsm-section-label { padding: 4px 10px 6px; font-size: 11px; font-weight: 600; color: #64748b; }
.tsm-state { padding: 32px 16px; text-align: center; font-size: 13px; color: #64748b; }
.tsm-state.is-error { color: #dc2626; }
.tsm-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; }
.tsm-item {
  width: 100%; text-align: left; border: none; border-radius: 8px; background: transparent;
  padding: 9px 11px; cursor: pointer; display: flex; flex-direction: column; gap: 4px; color: inherit;
}
.tsm-item:hover, .tsm-item.is-active { background: #f1f5f9; }
.tsm-item-top { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
.tsm-item-title {
  flex: 1; min-width: 0; font-size: 13.5px; font-weight: 500; color: #0f172a;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.tsm-item-date { flex: none; font-size: 11.5px; color: #94a3b8; }
.tsm-item-snippet {
  font-size: 12.5px; line-height: 1.5; color: #475569;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; word-break: break-word;
}
.tsm-item-sender { font-weight: 500; color: #334155; }
.tsm-mark { background: #fef08a; color: #0f172a; border-radius: 2px; padding: 0 1px; }
.tsm-more-wrap { padding: 8px 0 4px; text-align: center; }
.tsm-more-btn { border: 1px solid #dbe3ef; border-radius: 6px; background: #fff; color: #334155; font-size: 12.5px; padding: 5px 14px; cursor: pointer; }
.tsm-more-btn:hover:not(:disabled) { background: #f8fafc; }
.tsm-more-btn:disabled { opacity: 0.6; cursor: default; }
.tsm-footer {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 8px 14px; border-top: 1px solid #eef2f6; background: #f8fafc; font-size: 11.5px; color: #64748b;
}
.tsm-scope { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tsm-hints { flex: none; color: #94a3b8; }
@media (max-width: 520px) { .tsm-hints { display: none; } }
</style>
