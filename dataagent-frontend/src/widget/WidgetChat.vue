<template>
  <div
    ref="workbenchRef"
    class="query-workbench"
    :class="{
      'is-inline': isInline,
      'is-floating': !isInline,
      'is-narrow-inline': isNarrowInline,
      'is-history-open': historyVisible
    }"
  >
    <div v-if="historyVisible && !loginRequired" class="query-sidebar-backdrop" @click="closeHistory" />

    <aside v-if="historyVisible && !loginRequired" class="query-sidebar" aria-label="历史会话">
      <div class="query-sidebar-head">
        <button class="query-btn-new" type="button" data-testid="new-conversation" @click="newConversation">
          新建会话
        </button>
      </div>

      <div class="query-sidebar-search">
        <button
          type="button"
          class="query-search-btn"
          data-testid="widget-search-trigger"
          @click="openSearchModal"
        >
          <svg class="query-search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="14" height="14" aria-hidden="true">
            <circle cx="11" cy="11" r="8" />
            <line x1="21" y1="21" x2="16.65" y2="16.65" />
          </svg>
          <span>搜索话题</span>
        </button>
      </div>

      <div class="query-session-scroll">
        <div class="query-session-list">
          <button
            v-for="row in groupedTopicRows"
            :key="row.topic.topic_id"
            class="query-session-item"
            type="button"
            :class="{ active: row.topic.topic_id === topicId, 'is-child': row.isChild }"
            :data-testid="`history-topic-${row.topic.topic_id}`"
            @click="selectTopic(row.topic.topic_id)"
          >
            <div class="query-session-item-main">
              <span v-if="row.isChild" class="query-session-indent" aria-hidden="true">↳</span>
              <span v-if="row.isChild && row.agentTag" class="query-session-agent-tag">{{ row.agentTag }}</span>
              <div class="query-session-title">{{ truncate(row.topic.title || '新话题', 26) }}</div>
              <span v-if="topicBadgeKind(row.topic) === 'awaiting'" class="query-session-tag is-awaiting">待处理</span>
              <span v-else-if="topicBadgeKind(row.topic) === 'awaiting_permission'" class="query-session-tag is-permission">待授权</span>
              <span v-else-if="unviewedFinishedTopicIds.has(row.topic.topic_id)" class="query-session-tag is-completed">已就绪</span>
            </div>
            <div v-if="isTopicWorking(row.topic)" class="query-session-loading" title="正在分析中...">
              <svg class="query-session-spinner" viewBox="0 0 24 24" fill="none" stroke="currentColor">
                <circle class="query-session-spinner-track" cx="12" cy="12" r="10" stroke-width="3" />
                <path class="query-session-spinner-head" d="M12 2a10 10 0 0 1 10 10" stroke-width="3" stroke-linecap="round" />
              </svg>
            </div>
            <div v-else class="query-session-meta">
              <span v-if="topicBadgeKind(row.topic) === 'error'" class="query-session-dot is-error" title="执行失败" />
              <span v-else-if="topicBadgeKind(row.topic) === 'suspended'" class="query-session-dot is-suspended" title="已取消" />
              {{ formatTime(row.topic.updated_at || row.topic.created_at) }}
            </div>
          </button>
          <div v-if="!groupedTopicRows.length" class="query-empty-sessions">暂无话题</div>
        </div>
      </div>
    </aside>

    <main class="query-main">
      <div v-if="showInlineHistoryBar" class="query-inline-topbar">
        <button
          class="query-inline-history-btn"
          type="button"
          data-testid="inline-history-toggle"
          aria-label="历史会话"
          title="历史会话"
          :aria-expanded="historyVisible ? 'true' : 'false'"
          @click="toggleInlineHistory"
        >
          <svg class="query-inline-history-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M3 3v5h5" />
            <path d="M3.05 13A9 9 0 1 0 6 5.3L3 8" />
            <path d="M12 7v5l4 2" />
          </svg>
          <span>历史会话</span>
          <span v-if="props.state.unreadNoticeCount > 0" class="odw-badge-dot is-completed" title="有后台会话已完成" />
          <span v-else-if="props.state.workingCount > 0" class="odw-badge-dot is-working" title="后台任务进行中" />
        </button>
      </div>

      <transition name="odw-capsule-anim">
        <div
          v-if="activeCapsuleNotice && !loginRequired"
          class="query-notice-capsule"
          :class="`is-${activeCapsuleNotice.kind}`"
          role="status"
        >
          <span class="query-notice-icon">{{ activeCapsuleNotice.icon }}</span>
          <div class="query-notice-info">
            <strong class="query-notice-title">{{ activeCapsuleNotice.title }}</strong>
            <span class="query-notice-desc">{{ activeCapsuleNotice.desc }}</span>
          </div>
          <button
            type="button"
            class="query-notice-action"
            @click="handleViewCapsule(activeCapsuleNotice.topicId)"
          >
            {{ activeCapsuleNotice.actionText || '查看' }}
          </button>
          <button
            type="button"
            class="query-notice-close"
            aria-label="关闭通知"
            @click="dismissCapsule"
          >
            &times;
          </button>
        </div>
      </transition>

      <div v-if="loginRequired" class="query-login-required" data-testid="widget-login-required">
        <Lock class="query-login-required-icon" aria-hidden="true" />
        <div class="query-login-required-title">请先登录</div>
        <div class="query-login-required-text">登录后即可使用智能问数</div>
        <a v-if="loginUrl" class="query-login-required-action" :href="loginUrl">前往登录</a>
        <button v-else class="query-login-required-action" type="button" @click="reloadPage">刷新页面</button>
      </div>

      <template v-else>
        <div v-if="isChildTopic" class="query-child-bar" data-testid="widget-child-bar">
          <span class="query-child-badge">{{ currentTopicAgentName }} · 子会话</span>
          <button
            v-if="currentTopic?.parent_topic_id"
            type="button"
            class="query-child-back-btn"
            data-testid="widget-parent-back"
            @click="selectTopic(currentTopic.parent_topic_id)"
          >来自「我的助手」：{{ parentTopicTitle }}</button>
        </div>
        <div v-if="copyNotice" class="query-copy-toast" role="status">{{ copyNotice }}</div>

        <div v-if="errorText" class="query-error-card query-error-banner" role="alert">
          <span class="query-error-label">错误</span>
          <span>{{ errorText }}</span>
        </div>

        <!-- `.prop` writes camelCase JS properties directly on the custom element. -->
        <dataagent-widget-conversation
          ref="conversationRef"
          class="widget-conversation"
          :endpoint="topicId"
          placeholder="输入数据问题…（输入 / 调用命令）"
          :transportFactory.prop="conversationTransportFactory"
          :endpointResolver.prop="isChildTopic ? null : resolveConversationEndpoint"
          :composerConfig.prop="conversationComposerConfig"
          @dataagent-ready="handleConversationReady"
          @dataagent-send-start="handleSendStart"
          @dataagent-send-accepted="handleSendAccepted"
          @dataagent-send-end="handleSendEnd"
          @dataagent-run-change="handleConversationRunChange"
          @dataagent-complete="handleConversationComplete"
          @dataagent-error="handleConversationError"
          @dataagent-message-copied="handleMessageCopied"
          @dataagent-message-feedback="handleMessageFeedback"
          @dataagent-queue-change="handleQueueChange"
          @dataagent-open-topic="handleOpenChildTopic"
          @dataagent-reply-child="handleReplyFromChild"
          @dataagent-clear-quote="quotedTopic = null"
          @dataagent-restore-quote="handleRestoreQuote"
        >
          <div slot="empty" class="query-sdk-empty">
            <div v-if="configLoaded && !hasAvailableModel" class="query-config-empty">
              <div class="query-config-empty-title">还没有可用的模型</div>
              <div class="query-config-empty-text">请先完成模型配置。</div>
            </div>
            <div class="query-landing-greeting">您好，我是<span class="query-landing-agent-name">{{ agentName }}</span>。</div>
            <div class="query-landing-suggestions-title">您可以问我以下问题</div>
          </div>
        </dataagent-widget-conversation>
      </template>
    </main>

    <TopicSearchModal
      v-if="!loginRequired"
      v-model="searchModalOpen"
      :agent-id="agentId"
      :agent-name="agentName"
      :recent-topics="widgetRecentTopics"
      :search-topics="searchWidgetTopics"
      :contained="true"
      @select="handleSearchSelect"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { Lock } from '@element-plus/icons-vue'
import { ACTIVE_RUN_STATUSES, buildCommands, defineAgentConversation } from '@opendataagent/agent-conversation'
import { createNl2SqlApiClient } from '@/api/nl2sql'
import { createNl2SqlTransport } from '@/views/intelligence/nl2sqlTransport'
import { useTopicList } from '@/views/intelligence/useTopicList'
import TopicSearchModal from '@/views/intelligence/TopicSearchModal.vue'
import { DEFAULT_AGENT_ID, normalizeTopic, topicAgentName } from '@/views/intelligence/topicHelpers'
import { PERMISSION_MODE_OPTIONS } from '@/views/intelligence/permissionModes'
import { formatRelativeTime } from '@/utils/time'
import { isWidgetLoginRequired, normalizePermissionMode } from './config'
import { createWidgetDemoStore, DEMO_PROVIDERS } from './demoTransport'

const WIDGET_CONVERSATION_TAG = 'dataagent-widget-conversation'

if (typeof customElements !== 'undefined') {
  defineAgentConversation(WIDGET_CONVERSATION_TAG)
}

const props = defineProps({
  config: {
    type: Object,
    required: true
  },
  state: {
    type: Object,
    required: true
  }
})

const emit = defineEmits(['event', 'consumed-outbound'])

const DEFAULT_SUGGESTIONS = [
  '各数据层表数量对比',
  '最近 30 天工作流发布次数趋势',
  '各工作流发布操作类型占比'
]
const TOPIC_STATUS_REFRESH_INTERVAL_MS = 3000
const SDK_TO_TOPIC_STATUS = {
  queued: 'waiting',
  running: 'running',
  waiting_input: 'waiting_input',
  waiting_permission: 'waiting_permission',
  waiting_child: 'waiting_child',
  finished: 'finished',
  failed: 'error',
  cancelled: 'suspended',
}

let unmounted = false
let sessionEpoch = 0

const loginRequired = ref(isWidgetLoginRequired(props.config))
const requireLogin = () => {
  if (loginRequired.value) return
  sessionEpoch += 1
  loginRequired.value = true
  props.state.loginRequired = true
  props.state.historyOpen = false
  activeTaskId.value = ''
  activeRunStatus.value = ''
  sendInFlight.value = false
  emit('event', { name: 'login:required' })
}

const api = createNl2SqlApiClient({
  baseURL: props.config.apiBaseUrl,
  timeout: 300000,
  defaultHeaders: props.config.headers,
  getSessionToken: () => sessionEpoch,
  onUnauthorized: requireLogin
})

const isInline = computed(() => props.config.displayMode === 'inline')
const agentId = computed(() => String(props.config.agentId || '').trim())
const loginUrl = computed(() => String(props.config.loginUrl || '').trim())
const reloadPage = () => window.location.reload()

const conversationRef = ref(null)
const topicId = ref('')
const quotedTopic = ref(null)
const activeTaskId = ref('')
const activeRunStatus = ref('')
const sendInFlight = ref(false)
const errorText = ref('')
const copyNotice = ref('')
const demoMode = ref(false)
const configLoaded = ref(false)
const searchModalOpen = ref(false)
const pendingFocus = ref({ topicId: '', messageId: '', query: '' })
const widgetRecentTopics = computed(() => {
  const current = agentId.value
  if (!current) return topics.value
  return topics.value.filter((t) => !t?.agent_id || String(t.agent_id) === current)
})

const runtimeConfig = reactive({
  providers: [],
  default_provider_id: '',
  default_model: '',
  default_context_window: 0,
})

const agentPresetQuestions = ref([])
const slashCommandNames = ref([])
const agentName = ref('智能数据助手')
const suggestions = computed(() => (
  agentPresetQuestions.value.length ? agentPresetQuestions.value : DEFAULT_SUGGESTIONS
))
const slashCommands = computed(() => buildCommands(slashCommandNames.value))
const permissionMode = ref(normalizePermissionMode(props.config?.permissionMode))

const hasAvailableModel = computed(() => (
  runtimeConfig.providers.some((p) => p?.enabled !== false && Array.isArray(p?.models) && p.models.length > 0)
))

// Only queued/running count as "working" for the topic spinner and background
// completion notice transitions; parked waiting_input / waiting_permission runs
// surface their own awaiting/permission badges while keeping isBusy true.
const workingTaskId = computed(() => (
  ['queued', 'running', 'waiting_child'].includes(activeRunStatus.value)
    ? activeTaskId.value
    : ''
))
const isBusy = computed(() => Boolean(activeTaskId.value) && ACTIVE_RUN_STATUSES.has(activeRunStatus.value))

const {
  topics,
  searchKeyword,
  filteredTopics,
  groupedTopicRows,
  activeTopic,
  isTopicWorking,
  topicBadgeKind,
  setTopicTaskStatus,
  moveTopicToTop,
  upsertTopicAtTop,
  refreshTopics: refreshTopicList,
} = useTopicList({
  api,
  topicId,
  activeTaskId: workingTaskId,
  listTopicsParams: () => ({
    page: 1,
    page_size: 50,
    agent_id: agentId.value || undefined,
    ...(agentId.value === DEFAULT_AGENT_ID ? { include_children: true } : {}),
  }),
})

const INLINE_NARROW_BREAKPOINT = 600
const workbenchRef = ref(null)
const isNarrowInline = ref(false)
let workbenchResizeObserver = null

const syncNarrowInline = (measuredWidth) => {
  if (!isInline.value) {
    isNarrowInline.value = false
    return
  }
  const width = Number.isFinite(measuredWidth)
    ? measuredWidth
    : (workbenchRef.value?.getBoundingClientRect?.()?.width || 0)
  const nextNarrow = width > 0 && width <= INLINE_NARROW_BREAKPOINT
  if (nextNarrow && !isNarrowInline.value) {
    props.state.historyOpen = false
  }
  isNarrowInline.value = nextNarrow
}

const currentTopic = activeTopic
const isChildTopic = computed(() => Boolean(currentTopic.value?.parent_topic_id))
const currentTopicAgentName = computed(() => topicAgentName(currentTopic.value) || currentTopic.value?.agent_id || '专家助手')
const parentTopicTitle = computed(() => {
  const pid = currentTopic.value?.parent_topic_id
  if (!pid) return '原主会话'
  return topics.value.find((t) => t.topic_id === pid)?.title || '原主会话'
})
const topicLabels = computed(() => {
  const labels = {}
  for (const t of topics.value) {
    if (!t?.topic_id) continue
    labels[t.topic_id] = [topicAgentName(t), t.title].filter(Boolean).join(' · ') || t.topic_id
  }
  return labels
})
const showInlineHistoryBar = computed(() => isInline.value && isNarrowInline.value && !loginRequired.value)
const historyVisible = computed(() => (isInline.value && !isNarrowInline.value) || Boolean(props.state.historyOpen))
const hasWorkingTopicRecord = computed(() => topics.value.some((topic) => isTopicWorking(topic)))

watch(topicId, (value) => { props.state.topicId = value || null }, { immediate: true, flush: 'sync' })
watch(isBusy, (value) => { props.state.isBusy = value }, { immediate: true })
watch(
  loginRequired,
  (value) => {
    props.state.loginRequired = value
    if (value) {
      props.state.historyOpen = false
      searchModalOpen.value = false
    }
  },
  { immediate: true }
)
watch(currentTopic, (topic) => {
  if (topic?.permission_mode) permissionMode.value = topic.permission_mode
}, { immediate: true })

const truncate = (value, max) => {
  const text = String(value || '新话题')
  return text.length > max ? `${text.slice(0, max)}...` : text
}
const formatTime = (value) => formatRelativeTime(value)

const demoStore = createWidgetDemoStore({
  onReply: ({ id, content }) => {
    if (unmounted) return
    emit('event', { name: 'message', payload: { id, content } })
  },
})

const conversationComposerConfig = computed(() => ({
  providers: runtimeConfig.providers,
  default_provider_id: runtimeConfig.default_provider_id,
  default_model: runtimeConfig.default_model,
  defaultContextWindow: runtimeConfig.default_context_window,
  permissionModes: PERMISSION_MODE_OPTIONS,
  permissionMode: currentTopic.value?.permission_mode || permissionMode.value,
  slashCommands: slashCommands.value,
  suggestions: suggestions.value,
  quotedTopic: !isChildTopic.value ? quotedTopic.value : null,
  replyTarget: isChildTopic.value
    ? { parent_topic_id: currentTopic.value.parent_topic_id, agent_name: currentTopicAgentName.value }
    : null,
  topicLabels: topicLabels.value,
  uploadBeforeConversation: !demoMode.value,
}))

// Keep factory and resolver references stable for the widget instance lifetime.
function conversationTransportFactory(targetTopicId) {
  if (demoMode.value || String(targetTopicId || '').startsWith('topic_mock_')) {
    return demoStore.createTransport(targetTopicId)
  }
  return createNl2SqlTransport(api, targetTopicId, {
    getAgentId: () => topics.value.find((t) => t.topic_id === targetTopicId)?.agent_id || agentId.value,
  })
}

async function resolveConversationEndpoint(context = {}) {
  if (loginRequired.value || unmounted) return ''
  if (topicId.value) return topicId.value
  const epochAtStart = sessionEpoch
  const content = String(context.content || '').trim()
  const requestedMode = context.settings?.permission_mode || permissionMode.value || undefined
  const title = content ? truncate(content, 60) : '新话题'

  if (demoMode.value) {
    const mockTopic = demoStore.createTopic(title, requestedMode)
    if (unmounted || loginRequired.value || epochAtStart !== sessionEpoch || topicId.value) return ''
    upsertTopicAtTop(mockTopic)
    topicId.value = mockTopic.topic_id
    return mockTopic.topic_id
  }

  const created = normalizeTopic(await api.topicApi.createTopic(title, {
    agent_id: agentId.value || undefined,
    permission_mode: requestedMode,
  }))
  if (!created.topic_id) throw new Error('创建话题未返回 topic_id')
  // Guard against switching, new conversation, logout, or destroy while createTopic was in flight.
  if (unmounted || loginRequired.value || epochAtStart !== sessionEpoch || topicId.value) {
    return ''
  }
  upsertTopicAtTop(created)
  topicId.value = created.topic_id
  if (created.permission_mode) permissionMode.value = created.permission_mode
  return created.topic_id
}

// Track runs genuinely observed as active so loading an already-finished topic
// never produces a synthetic send/completion notification, and deduplicate terminals.
const observedActiveRuns = new Set()
const handledTerminalRuns = new Set()
const nextComposerSource = ref('typed')

const runKeyFor = (targetTopicId, taskId) => `${String(targetTopicId || '')}:${String(taskId || '')}`

const updateTopicOnAcceptedSend = (targetTopicId, content, taskId) => {
  const target = topics.value.find((item) => item.topic_id === targetTopicId)
  if (!target) return
  if (content && (!target.title || target.title === '新话题')) {
    target.title = truncate(content, 60)
  }
  target.current_task_id = taskId
  target.current_task_status = 'waiting'
  if (content) target.last_message_preview = content
  target.message_count = Number(target.message_count || 0) + 1
  target.updated_at = new Date().toISOString()
  moveTopicToTop(target.topic_id)
}

const clearPendingFocus = () => {
  pendingFocus.value = { topicId: '', messageId: '', query: '' }
}

const focusMessageInWidget = async (messageId, query = '') => {
  const normalizedId = String(messageId || '').trim()
  if (!normalizedId) return false
  await nextTick()
  const result = query
    ? conversationRef.value?.focusMessage?.(normalizedId, { query })
    : conversationRef.value?.focusMessage?.(normalizedId)
  return Boolean(await result)
}

const tryFocusMessageInWidget = async (targetTopicId, messageId, query = '') => {
  const normalizedTopicId = String(targetTopicId || '').trim()
  const normalizedId = String(messageId || '').trim()
  if (!normalizedTopicId || !normalizedId) return
  pendingFocus.value = { topicId: normalizedTopicId, messageId: normalizedId, query: String(query || '').trim() }
  const found = await focusMessageInWidget(normalizedId, query)
  if (
    found
    && pendingFocus.value.topicId === normalizedTopicId
    && pendingFocus.value.messageId === normalizedId
  ) {
    clearPendingFocus()
  }
}

const openSearchModal = () => {
  if (loginRequired.value) return
  searchModalOpen.value = true
}

const searchWidgetTopics = async (params) => {
  if (demoMode.value) {
    const q = String(params?.q || '').trim().toLowerCase()
    if (!q) return { items: [], next_cursor: null, has_more: false }
    const items = topics.value
      .filter((t) => String(t.title || '').toLowerCase().includes(q))
      .map((t) => ({
        topic_id: t.topic_id,
        title: t.title || '新话题',
        title_highlights: [],
        updated_at: t.updated_at || t.created_at || '',
        match_kind: 'title',
        message_id: null,
        sender_type: null,
        snippet: null,
      }))
    return { items, next_cursor: null, has_more: false }
  }
  return api.topicApi.searchTopics(params)
}

function handleConversationReady() {
  errorText.value = ''
  const { topicId: targetTopicId, messageId, query } = pendingFocus.value
  if (!messageId) return
  if (targetTopicId && targetTopicId !== topicId.value) {
    clearPendingFocus()
    return
  }
  clearPendingFocus()
  void focusMessageInWidget(messageId, query)
}

function handleSendStart(event) {
  sendInFlight.value = true
  const detail = event?.detail || {}
  const rawSource = String(detail.source || 'typed')
  let inputSource = 'typed'
  if (rawSource === 'suggestion') {
    inputSource = 'suggestion'
  } else if (rawSource === 'outbound' || rawSource === 'api') {
    inputSource = 'outbound'
  } else if (rawSource === 'composer' && nextComposerSource.value === 'outbound') {
    inputSource = 'outbound'
  }
  nextComposerSource.value = 'typed'
  errorText.value = ''

  try {
    props.state.track?.('message_send', {
      input_source: inputSource,
      length: String(detail.content || '').length,
      provider_id: String(detail.settings?.provider_id || ''),
      model: String(detail.settings?.model || ''),
      topic_id: String(detail.endpoint || topicId.value || '') || null,
    })
  } catch { /* best-effort */ }
}

function handleSendAccepted(event) {
  const detail = event?.detail || {}
  const taskId = String(detail.taskId || '')
  const targetTopicId = String(detail.endpoint || topicId.value || '')
  const text = String(detail.content || '')
  if (taskId) {
    observedActiveRuns.add(runKeyFor(targetTopicId, taskId))
    activeTaskId.value = taskId
    activeRunStatus.value = 'queued'
  }
  if (targetTopicId) {
    updateTopicOnAcceptedSend(targetTopicId, text, taskId)
  }
  emit('event', { name: 'message:sent', payload: { taskId, text } })
}

function handleSendEnd() {
  sendInFlight.value = false
}

function handleConversationRunChange(event) {
  const detail = event?.detail || {}
  const taskId = String(detail.taskId || '')
  const status = String(detail.status || '')
  const currentTopicId = topicId.value
  const active = ACTIVE_RUN_STATUSES.has(status)

  if (active && taskId) {
    observedActiveRuns.add(runKeyFor(currentTopicId, taskId))
    activeTaskId.value = taskId
    activeRunStatus.value = status
    if (currentTopicId) {
      const target = topics.value.find((item) => item.topic_id === currentTopicId)
      if (target) {
        target.current_task_id = taskId
        target.current_task_status = SDK_TO_TOPIC_STATUS[status] || status
      }
    }
    return
  }

  if (!active && (!taskId || activeTaskId.value === taskId)) {
    activeTaskId.value = ''
    activeRunStatus.value = ''
  }
  if (currentTopicId && taskId && observedActiveRuns.has(runKeyFor(currentTopicId, taskId))) {
    setTopicTaskStatus(currentTopicId, SDK_TO_TOPIC_STATUS[status] || status)
  }
}

function handleConversationComplete(event) {
  const detail = event?.detail || {}
  const taskId = String(detail.taskId || '')
  const status = String(detail.status || '')
  const currentTopicId = topicId.value

  if (!taskId || activeTaskId.value === taskId) {
    activeTaskId.value = ''
    activeRunStatus.value = ''
  }

  const key = runKeyFor(currentTopicId, taskId)
  if (!taskId || !observedActiveRuns.has(key) || handledTerminalRuns.has(key)) return
  handledTerminalRuns.add(key)

  if (currentTopicId) {
    setTopicTaskStatus(currentTopicId, SDK_TO_TOPIC_STATUS[status] || status)
  }

  // Emit message:done for finished and backend failed terminal states;
  // explicit cancellation (cancelled/suspended) never emitted it in the legacy engine.
  if ((status === 'finished' || status === 'failed') && !demoMode.value) {
    emit('event', { name: 'message:done', payload: { taskId } })
  }

  if (!demoMode.value && !loginRequired.value) {
    void loadSlashCommands()
    void refreshTopicsSafe()
  }
}

function handleConversationError(event) {
  const message = String(event?.detail?.message || '请求失败')
  emit('event', { name: 'error', payload: message })
}

let copyNoticeTimer = null
const showCopyNotice = (message) => {
  copyNotice.value = String(message || '已复制')
  if (copyNoticeTimer) window.clearTimeout(copyNoticeTimer)
  copyNoticeTimer = window.setTimeout(() => {
    copyNotice.value = ''
    copyNoticeTimer = null
  }, 1400)
}

function handleMessageCopied(event) {
  const detail = event?.detail || {}
  showCopyNotice('已复制')
  emit('event', { name: 'message:copied', payload: { id: String(detail.messageId || '') } })
}

function handleMessageFeedback(event) {
  const detail = event?.detail || {}
  emit('event', {
    name: 'message:feedback',
    payload: { id: String(detail.messageId || ''), feedback: String(detail.feedback || '') },
  })
}

const queueCount = ref(0)
const queuePaused = ref(false)
function handleQueueChange(event) {
  const detail = event?.detail || {}
  queueCount.value = Number(detail.count || 0)
  queuePaused.value = Boolean(detail.paused)
}

// ---- Draft prefill & host outbound pending message -------------------------
const pendingOutboundMessage = ref('')
const deliveringOutbound = ref(false)

const applyPendingDraft = () => {
  if (!props.state.draftSignal || loginRequired.value) return
  const el = conversationRef.value
  if (!el) return
  const draftText = props.state.requestedDraft || ''
  props.state.requestedDraft = ''
  props.state.draftSignal = 0
  nextComposerSource.value = draftText ? 'outbound' : 'typed'
  el.value = draftText
  el.focus?.()
}

watch(
  () => [props.state.draftSignal, conversationRef.value, loginRequired.value],
  () => applyPendingDraft(),
  { immediate: true, flush: 'post' }
)

const canDeliverPendingOutbound = computed(() => (
  Boolean(pendingOutboundMessage.value)
  && !loginRequired.value
  && Boolean(conversationRef.value)
  && configLoaded.value
  && hasAvailableModel.value
  && !isBusy.value
  && !sendInFlight.value
  && !deliveringOutbound.value
  && (queueCount.value === 0 || queuePaused.value)
))

const deliverPendingOutbound = async () => {
  if (!canDeliverPendingOutbound.value) return
  const text = pendingOutboundMessage.value.trim()
  if (!text) return
  pendingOutboundMessage.value = ''
  deliveringOutbound.value = true
  try {
    // Wait for Vue to flush updated `.prop` bindings (e.g. composerConfig.providers)
    // onto `<dataagent-widget-conversation>` before calling `sendMessage()`.
    await nextTick()
    if (unmounted || loginRequired.value) return
    if (isBusy.value || sendInFlight.value || (queueCount.value > 0 && !queuePaused.value)) {
      if (!pendingOutboundMessage.value) pendingOutboundMessage.value = text
      return
    }
    const el = conversationRef.value
    if (!el || typeof el.sendMessage !== 'function') return
    const accepted = await el.sendMessage(text, { source: 'outbound', clearDraft: false })
    if (!accepted && !unmounted && !loginRequired.value && !pendingOutboundMessage.value) {
      if (isBusy.value || sendInFlight.value || (queueCount.value > 0 && !queuePaused.value)) {
        pendingOutboundMessage.value = text
      }
    }
  } finally {
    deliveringOutbound.value = false
  }
}

watch(
  () => props.state.outboundMessage,
  (value) => {
    const text = String(value || '').trim()
    if (!text) return
    pendingOutboundMessage.value = text
    emit('consumed-outbound')
    void deliverPendingOutbound()
  },
  { immediate: true }
)

watch(canDeliverPendingOutbound, (ready) => {
  if (ready) void deliverPendingOutbound()
}, { flush: 'post' })

// ---- History drawer, notifications, and background status polling ----------
const closeHistory = () => {
  props.state.historyOpen = false
}

const toggleInlineHistory = () => {
  props.state.historyOpen = !props.state.historyOpen
  if (props.state.historyOpen) {
    props.state.track?.('history_open')
    emit('event', { name: 'history:open' })
  } else {
    props.state.track?.('history_close')
    emit('event', { name: 'history:close' })
  }
}

const prevTopicStatusMap = new Map()
const unviewedFinishedTopicIds = ref(new Set())
const activeCapsuleNotice = ref(null)
let capsuleTimer = null

const dismissCapsule = () => {
  activeCapsuleNotice.value = null
  if (capsuleTimer) {
    clearTimeout(capsuleTimer)
    capsuleTimer = null
  }
}

const showCapsule = (notice) => {
  dismissCapsule()
  activeCapsuleNotice.value = notice
  if (!props.state.isOpen) {
    props.state.activeLauncherNotice = {
      topicId: notice.topicId,
      icon: notice.icon,
      title: notice.title,
      desc: notice.desc,
    }
  }
  capsuleTimer = setTimeout(() => {
    activeCapsuleNotice.value = null
    capsuleTimer = null
  }, 8000)
}

const syncNoticeCounts = () => {
  props.state.unreadNoticeCount = unviewedFinishedTopicIds.value.size
}

const clearTopicNotice = (targetTopicId) => {
  if (!targetTopicId) return
  let changed = false
  if (unviewedFinishedTopicIds.value.has(targetTopicId)) {
    unviewedFinishedTopicIds.value.delete(targetTopicId)
    changed = true
  }
  if (activeCapsuleNotice.value?.topicId === targetTopicId) {
    dismissCapsule()
  }
  if (props.state.activeLauncherNotice?.topicId === targetTopicId) {
    props.state.activeLauncherNotice = null
  }
  if (changed) {
    syncNoticeCounts()
  }
}

const handleViewCapsule = async (targetTopicId) => {
  if (!targetTopicId) return
  clearTopicNotice(targetTopicId)
  closeHistory()
  if (targetTopicId !== topicId.value) {
    await selectTopic(targetTopicId)
  }
}

const selectTopic = async (targetTopicId, options = {}) => {
  if (!targetTopicId) return
  if (!options.keepQuote) quotedTopic.value = null
  const focusId = String(options.messageId || '').trim()
  const focusQuery = String(options.query || '').trim()
  clearTopicNotice(targetTopicId)
  closeHistory()
  if (targetTopicId === topicId.value) {
    if (focusId) await tryFocusMessageInWidget(targetTopicId, focusId, focusQuery)
    return
  }
  pendingFocus.value = focusId
    ? { topicId: String(targetTopicId), messageId: focusId, query: focusQuery }
    : { topicId: '', messageId: '', query: '' }
  sessionEpoch += 1
  errorText.value = ''
  activeTaskId.value = ''
  activeRunStatus.value = ''
  queueCount.value = 0
  queuePaused.value = false
  if (!demoMode.value && !topics.value.some((t) => t.topic_id === targetTopicId)) {
    try {
      const fetched = await api.topicApi.getTopic(targetTopicId)
      if (fetched?.topic_id) upsertTopicAtTop(normalizeTopic(fetched))
    } catch {
      // Conversation messages can still load even if summary refresh fails.
    }
  }
  topicId.value = targetTopicId
}

const handleOpenChildTopic = async (event) => {
  const targetId = String(event?.detail?.topicId || '').trim()
  if (targetId) await selectTopic(targetId)
}

const handleReplyFromChild = async () => {
  const child = currentTopic.value
  if (!child?.parent_topic_id) return
  quotedTopic.value = {
    topic_id: child.topic_id,
    title: child.title || '子会话',
    agent_name: currentTopicAgentName.value,
  }
  await selectTopic(child.parent_topic_id, { keepQuote: true })
  await nextTick()
  conversationRef.value?.focus?.()
}

const handleRestoreQuote = (event) => {
  const restored = event?.detail?.quotedTopic
  if (restored?.topic_id) quotedTopic.value = restored
}

const handleSearchSelect = async ({ topicId: targetTopicId, messageId, query }) => {
  const normalizedTopicId = String(targetTopicId || '').trim()
  if (!normalizedTopicId) return
  if (!demoMode.value && !topics.value.some((t) => t.topic_id === normalizedTopicId)) {
    try {
      const fetched = await api.topicApi.getTopic(normalizedTopicId)
      if (fetched?.topic_id) upsertTopicAtTop(normalizeTopic(fetched))
    } catch {
      // Conversation messages can still load even if summary refresh fails.
    }
  }
  await selectTopic(normalizedTopicId, { messageId, query })
}

const newConversation = async () => {
  sessionEpoch += 1
  errorText.value = ''
  searchKeyword.value = ''
  quotedTopic.value = null
  activeTaskId.value = ''
  activeRunStatus.value = ''
  queueCount.value = 0
  queuePaused.value = false
  nextComposerSource.value = 'typed'
  permissionMode.value = normalizePermissionMode(props.config?.permissionMode)
  topicId.value = ''
  closeHistory()
}

const deleteConversation = async (targetTopicId) => {
  if (!targetTopicId) return
  if (demoMode.value || String(targetTopicId).startsWith('topic_mock_')) {
    demoStore.deleteTopic(targetTopicId)
  } else {
    await api.topicApi.deleteTopic(targetTopicId)
  }
  topics.value = topics.value.filter((item) => item.topic_id !== targetTopicId)
  clearTopicNotice(targetTopicId)
  if (topicId.value !== targetTopicId) return
  sessionEpoch += 1
  activeTaskId.value = ''
  activeRunStatus.value = ''
  queueCount.value = 0
  queuePaused.value = false
  topicId.value = topics.value[0]?.topic_id || ''
}

const refreshTopicsSafe = async () => {
  if (demoMode.value || loginRequired.value || unmounted) return
  try {
    await refreshTopicList()
  } catch {
    // Keep the current list; transient refresh errors do not wipe history.
  }
}

const loadTopics = async () => {
  if (demoMode.value || loginRequired.value || unmounted) return
  try {
    await refreshTopicList()
  } catch (error) {
    if (unmounted || loginRequired.value) return
    topics.value = []
    if (agentId.value !== 'demo') {
      errorText.value = String(error?.message || '加载历史会话失败')
      emit('event', { name: 'error', payload: errorText.value })
    }
  }
}

const loadConfig = async () => {
  try {
    const config = await api.runtimeApi.getConfig()
    if (unmounted || loginRequired.value) return
    const enabledProviders = Array.isArray(config?.providers)
      ? config.providers.filter((p) => p?.enabled !== false && Array.isArray(p?.models) && p.models.length)
      : []
    runtimeConfig.providers = enabledProviders
    runtimeConfig.default_provider_id = config?.default_provider_id || enabledProviders[0]?.provider_id || ''
    runtimeConfig.default_model = config?.default_model || enabledProviders[0]?.default_model || enabledProviders[0]?.models?.[0] || ''
    runtimeConfig.default_context_window = Number(config?.default_context_window) || 0
    demoMode.value = false
    configLoaded.value = true
  } catch (error) {
    if (unmounted || loginRequired.value) return
    if (agentId.value === 'demo') {
      demoMode.value = true
      runtimeConfig.providers = DEMO_PROVIDERS
      runtimeConfig.default_provider_id = 'mock'
      runtimeConfig.default_model = 'mock-gpt-4o'
      errorText.value = ''
      configLoaded.value = true
      console.warn('[DataAgentWidget] Running in DEMO Mock mode because backend is unreachable.')
    } else {
      runtimeConfig.providers = []
      runtimeConfig.default_provider_id = ''
      runtimeConfig.default_model = ''
      configLoaded.value = true
      errorText.value = String(error?.message || '加载智能问数配置失败')
      emit('event', { name: 'error', payload: errorText.value })
    }
  }
}

const loadSlashCommands = async () => {
  const id = agentId.value
  if (!id || id === 'demo' || demoMode.value || loginRequired.value) {
    slashCommandNames.value = []
    return
  }
  try {
    const data = await api.agentApi.getAgentSlashCommands(id)
    if (unmounted || loginRequired.value) return
    slashCommandNames.value = Array.isArray(data?.slash_commands) ? data.slash_commands : []
  } catch {
    slashCommandNames.value = []
  }
}

let topicStatusRefreshTimer = null
const stopTopicStatusRefresh = () => {
  if (!topicStatusRefreshTimer) return
  window.clearInterval(topicStatusRefreshTimer)
  topicStatusRefreshTimer = null
}
const refreshTopicStatuses = async () => {
  if (!hasWorkingTopicRecord.value || demoMode.value || loginRequired.value) {
    stopTopicStatusRefresh()
    return
  }
  await refreshTopicsSafe()
}
const startTopicStatusRefresh = () => {
  if (topicStatusRefreshTimer || demoMode.value) return
  topicStatusRefreshTimer = window.setInterval(() => {
    void refreshTopicStatuses()
  }, TOPIC_STATUS_REFRESH_INTERVAL_MS)
}
watch(
  hasWorkingTopicRecord,
  (value) => {
    if (value) startTopicStatusRefresh()
    else stopTopicStatusRefresh()
  },
  { immediate: true }
)

watch(
  () => topics.value,
  (newTopics) => {
    let working = 0
    if (!Array.isArray(newTopics)) return

    for (const t of newTopics) {
      const tid = t?.topic_id
      if (!tid) continue
      const currentKind = topicBadgeKind(t)
      const isWorking = isTopicWorking(t)
      const prev = prevTopicStatusMap.get(tid)

      if (isWorking) {
        working += 1
      }

      if (prev) {
        const wasWorking = prev.isWorking
        if (wasWorking && !isWorking) {
          if (tid !== topicId.value || !props.state.isOpen) {
            const shortTitle = truncate(t.title || '数据分析', 16)
            if (currentKind === 'awaiting') {
              unviewedFinishedTopicIds.value.add(tid)
              showCapsule({
                topicId: tid,
                title: shortTitle,
                desc: '需要您补充信息',
                kind: 'awaiting',
                icon: '💬',
                actionText: '去处理'
              })
            } else if (currentKind === 'awaiting_permission') {
              unviewedFinishedTopicIds.value.add(tid)
              showCapsule({
                topicId: tid,
                title: shortTitle,
                desc: '等待权限确认',
                kind: 'permission',
                icon: '🛡️',
                actionText: '去授权'
              })
            } else if (currentKind === 'error') {
              showCapsule({
                topicId: tid,
                title: shortTitle,
                desc: '执行失败',
                kind: 'error',
                icon: '⚠️',
                actionText: '查看'
              })
            } else {
              unviewedFinishedTopicIds.value.add(tid)
              showCapsule({
                topicId: tid,
                title: shortTitle,
                desc: '分析已完成',
                kind: 'success',
                icon: '✨',
                actionText: '查看'
              })
            }
          }
        }
      }

      prevTopicStatusMap.set(tid, {
        kind: currentKind,
        isWorking,
        title: t.title
      })
    }

    props.state.workingCount = working
    syncNoticeCounts()
  },
  { deep: true, immediate: true }
)

// ---- Controller signal bridges ---------------------------------------------
watch(
  () => props.state.cancelSignal,
  (value) => {
    if (!value) return
    void conversationRef.value?.cancel?.()
  }
)

watch(
  () => props.state.newConversationSignal,
  (value) => {
    if (!value) return
    void newConversation()
  }
)

// The panel is hidden, not unmounted, while minimized: reload the list on reopen.
watch(
  () => props.state.isOpen,
  (open, wasOpen) => {
    if (open && wasOpen === false && !loginRequired.value && !demoMode.value) {
      void refreshTopicsSafe()
    }
  }
)

// Opening the panel shows the current topic, so its notice counts as viewed,
// unless the same open also navigates away (launcher notice, selectConversation, newConversation).
watch(
  () => [props.state.isOpen, props.state.selectConversationSignal, props.state.newConversationSignal],
  ([open, selectSignal, newSignal], [wasOpen, prevSelectSignal, prevNewSignal]) => {
    if (!open || wasOpen || loginRequired.value || !topicId.value) return
    if (selectSignal !== prevSelectSignal || newSignal !== prevNewSignal) return
    clearTopicNotice(topicId.value)
  }
)

watch(
  () => props.state.selectConversationSignal,
  (value) => {
    if (!value) return
    void selectTopic(props.state.requestedTopicId)
  }
)

watch(
  () => props.state.deleteConversationSignal,
  (value) => {
    if (!value) return
    void deleteConversation(props.state.deleteRequestedTopicId)
  }
)

onMounted(async () => {
  if (isInline.value && workbenchRef.value) {
    syncNarrowInline()
    if (typeof ResizeObserver === 'function') {
      workbenchResizeObserver = new ResizeObserver((entries) => {
        const entry = entries[0]
        const boxSize = Array.isArray(entry?.borderBoxSize) ? entry.borderBoxSize[0] : entry?.borderBoxSize
        const width = boxSize?.inlineSize ?? entry?.contentRect?.width
        syncNarrowInline(width)
      })
      workbenchResizeObserver.observe(workbenchRef.value)
    }
  }
  if (loginRequired.value) return
  await loadConfig()
  if (unmounted || loginRequired.value) return
  if (agentId.value && agentId.value !== 'demo' && !demoMode.value) {
    try {
      const agentProfile = await api.agentApi.getAgent(agentId.value)
      if (!unmounted && !loginRequired.value) {
        if (agentProfile?.name) agentName.value = String(agentProfile.name)
        const questions = Array.isArray(agentProfile?.preset_questions)
          ? agentProfile.preset_questions.filter(Boolean)
          : []
        agentPresetQuestions.value = questions.slice(0, 3)
      }
    } catch {
      // non-fatal, fall back to defaults
    }
    void loadSlashCommands()
  }
  if (!demoMode.value) {
    void loadTopics()
  }
})

onBeforeUnmount(() => {
  unmounted = true
  sessionEpoch += 1
  workbenchResizeObserver?.disconnect()
  workbenchResizeObserver = null
  stopTopicStatusRefresh()
  if (copyNoticeTimer) window.clearTimeout(copyNoticeTimer)
  if (capsuleTimer) window.clearTimeout(capsuleTimer)
})
</script>

<style scoped>
.query-copy-toast {
  position: absolute;
  top: 14px;
  left: 50%;
  z-index: 20;
  transform: translateX(-50%);
  padding: 6px 12px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.88);
  color: #fff;
  font-size: 12px;
  line-height: 1.4;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.18);
  pointer-events: none;
}
</style>
