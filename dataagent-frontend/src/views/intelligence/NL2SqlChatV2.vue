<template>
  <div ref="workbenchRef" class="v2-workbench" :class="{ 'artifacts-open': artifactsPanelOpen && activeTopicId }">
    <!-- Plain-chat sidebar: new chat + search + grouped personal Web history -->
    <aside class="v2-sidebar">
      <div class="v2-sidebar-head">
        <button class="v2-btn-new" data-testid="sidebar-new-btn" @click="handleNewTopic">
          <svg class="v2-btn-new-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="14" height="14"><line x1="12" y1="5" x2="12" y2="19" /><line x1="5" y1="12" x2="19" y2="12" /></svg>
          新对话
        </button>
      </div>

      <div class="v2-sidebar-toolbar">
        <button
          type="button"
          class="v2-search-trigger"
          data-testid="sidebar-search-btn"
          @click="openSearchModal"
        >
          <span class="v2-search-trigger-left">
            <svg class="v2-search-trigger-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="14" height="14" aria-hidden="true">
              <circle cx="11" cy="11" r="8" />
              <line x1="21" y1="21" x2="16.65" y2="16.65" />
            </svg>
            <span>搜索会话</span>
          </span>
          <kbd class="v2-search-kbd">{{ searchShortcutLabel }}</kbd>
        </button>
      </div>

      <div class="v2-session-section-head">
        <span class="v2-session-section-title">最近</span>
        <el-popover
          v-model:visible="filterPopoverVisible"
          placement="bottom-end"
          trigger="click"
          :width="240"
          popper-class="v2-filter-popper"
        >
          <template #reference>
            <button
              type="button"
              class="v2-filter-btn"
              :class="{ active: hasActiveFilters }"
              title="筛选与排序"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="14" height="14"><polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3" /></svg>
            </button>
          </template>
          <div class="v2-filter-panel">
            <div class="v2-filter-group">
              <div class="v2-filter-label">状态</div>
              <el-radio-group v-model="filterStatus" size="small" class="v2-filter-radios">
                <el-radio label="">全部</el-radio>
                <el-radio label="running">进行中</el-radio>
                <el-radio label="awaiting">待输入</el-radio>
                <el-radio label="awaiting_permission">待确认</el-radio>
                <el-radio label="error">失败</el-radio>
                <el-radio label="suspended">已取消</el-radio>
                <el-radio label="finished">完成</el-radio>
              </el-radio-group>
            </div>
            <div class="v2-filter-group">
              <div class="v2-filter-label">排序</div>
              <el-radio-group v-model="sortOrder" size="small" class="v2-filter-radios">
                <el-radio label="updated_desc">最近更新</el-radio>
                <el-radio label="created_desc">最近创建</el-radio>
                <el-radio label="title_asc">标题 A-Z</el-radio>
              </el-radio-group>
            </div>
            <div class="v2-filter-actions">
              <button type="button" class="v2-filter-reset" @click="resetFilters">重置</button>
            </div>
          </div>
        </el-popover>
      </div>

      <el-scrollbar class="v2-session-scroll">
        <div class="v2-session-list">
          <button
            v-for="row in groupedTopicRows"
            :key="row.topic.topic_id"
            class="v2-session-item"
            :class="{ active: row.topic.topic_id === activeTopicId, 'is-child': row.isChild }"
            :data-testid="`session-topic-${row.topic.topic_id}`"
            @click="handleSelectTopic(row.topic.topic_id)"
          >
            <span v-if="row.isChild" class="v2-session-indent" aria-hidden="true">↳</span>
            <span v-if="row.agentTag" class="v2-session-agent-tag" :class="{ 'is-child': row.isChild }">{{ row.agentTag }}</span>
            <span class="v2-session-title" :title="row.topic.title">{{ row.topic.title || '新话题' }}</span>
            <span v-if="isTopicWorking(row.topic)" class="v2-session-loading" title="正在分析中...">
              <svg class="v2-session-spinner" viewBox="0 0 24 24" fill="none" stroke="currentColor">
                <circle class="v2-session-spinner-track" cx="12" cy="12" r="10" stroke-width="3" />
                <path class="v2-session-spinner-head" d="M12 2a10 10 0 0 1 10 10" stroke-width="3" stroke-linecap="round" />
              </svg>
            </span>
            <span v-else class="v2-session-meta">
              <span v-if="topicBadgeKind(row.topic) === 'awaiting'" class="v2-session-await" title="等待你的选择">待输入</span>
              <span v-else-if="topicBadgeKind(row.topic) === 'awaiting_permission'" class="v2-session-await is-permission" title="等待你的确认">待确认</span>
              <span v-else-if="topicBadgeKind(row.topic) === 'error'" class="v2-session-dot is-error" title="执行失败" />
              <span v-else-if="topicBadgeKind(row.topic) === 'suspended'" class="v2-session-dot is-suspended" title="已取消" />
              {{ formatTime(row.topic.updated_at || row.topic.created_at) }}
            </span>
          </button>
          <div v-if="!groupedTopicRows.length" class="v2-empty-sessions">暂无话题</div>
        </div>
      </el-scrollbar>
    </aside>

    <!-- Main chat area -->
    <main class="v2-main">
      <div class="v2-main-top-bar">
        <span v-if="isChildTopic" class="v2-child-badge" data-testid="child-topic-badge">{{ currentTopicAgentName }} · 子会话</span>
        <span v-else-if="isDirectLegacyTopic" class="v2-direct-badge" data-testid="direct-topic-badge">{{ currentTopicAgentName }}</span>
        <h2 class="v2-agent-title">{{ mainHeaderTitle }}</h2>
        <span v-if="isChildTopic && currentTopic?.parent_topic_id" class="v2-parent-back" data-testid="parent-back-link">
          来自「我的助手」：<button type="button" class="v2-parent-back-btn" @click="handleSelectTopic(currentTopic.parent_topic_id)">{{ parentTopicTitle }}</button>
        </span>
        <div class="v2-main-actions">
          <el-dropdown trigger="click" placement="bottom-end" @command="handleChatAction">
            <button
              type="button"
              class="v2-more-actions"
              aria-label="更多操作"
              title="更多操作"
            >
              <MoreFilled aria-hidden="true" />
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-if="canShareCurrentTopic" command="share-topic">分享会话</el-dropdown-item>
                <el-dropdown-item
                  v-if="canDigestCurrentTopic"
                  command="digest-topic"
                  :disabled="digestingTopic"
                >
                  {{ digestingTopic ? '正在发起总结…' : '总结这段会话' }}
                </el-dropdown-item>
                <el-dropdown-item command="mcp-config">MCP 配置</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <button
            v-if="canScheduleCurrentTopic"
            type="button"
            class="v2-schedule-btn"
            data-testid="chat-schedule-btn"
            title="为当前会话创建定时任务"
            @click="scheduleDialogOpen = true"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14" aria-hidden="true"><circle cx="12" cy="12" r="9" /><polyline points="12 7 12 12 15 14" /></svg>
            <span>定时</span>
          </button>
          <button
            v-if="activeTopicId"
            type="button"
            class="v2-artifacts-toggle"
            :class="{ active: artifactsPanelOpen }"
            :aria-expanded="artifactsPanelOpen"
            title="会话文件 / 产物"
            @click="toggleArtifactsPanel"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14"><path d="M4 5h6l2 2h8v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5z" /></svg>
            <span>文件</span>
          </button>
        </div>
      </div>

      <!-- `.prop` writes the key verbatim, so these must be camelCase: the
           kebab spelling lands on `el['transport-factory']`, a property nothing
           reads, and the element silently runs with no transport at all. -->
      <dataagent-conversation
        ref="conversationRef"
        class="v2-conversation conversation-surface"
        :endpoint="activeTopicId"
        :placeholder="composerPlaceholder"
        :transportFactory.prop="conversationTransportFactory"
        :endpointResolver.prop="isChildTopic ? null : resolveConversationEndpoint"
        :composerConfig.prop="conversationComposerConfig"
        @dataagent-run-change="handleConversationRunChange"
        @dataagent-complete="handleConversationComplete"
        @dataagent-error="handleConversationError"
        @dataagent-ready="handleConversationReady"
        @dataagent-open-topic="handleOpenChildTopic"
        @dataagent-reply-child="handleReplyFromChild"
        @dataagent-clear-quote="quotedTopic = null"
        @dataagent-restore-quote="handleRestoreQuote"
      >
        <div slot="empty" class="v2-sdk-empty">
          <div v-if="!settings.providers.length" class="v2-config-empty">
            <div class="v2-config-empty-title">还没有可用的模型</div>
            <div class="v2-config-empty-text">请先完成模型配置。</div>
          </div>
          <div class="v2-landing-greeting">有什么可以帮你？</div>
          <div class="v2-landing-suggestions-title">您可以问我以下问题</div>
        </div>
      </dataagent-conversation>
    </main>
    <ChatMcpConfigDialog
      v-if="mcpConfigOpen"
      v-model="mcpConfigOpen"
      :agent-id="activeAgentId"
    />
    <ScheduleFormDialog
      v-if="scheduleDialogOpen"
      v-model="scheduleDialogOpen"
      :topic="currentScheduleTopic"
      :default-timezone="settings.timezone"
      :schedule-api="api.scheduleApi"
    />
    <TopicShareDialog
      v-if="shareDialogOpen"
      v-model="shareDialogOpen"
      :topic-id="activeTopicId"
      :share-api="api.shareApi"
      :has-active-run="isStreaming"
    />
    <TopicSearchModal
      v-model="searchModalOpen"
      agent-id=""
      :recent-topics="searchRecentTopics"
      :search-topics="searchOwnTopics"
      @select="handleSearchSelect"
    />

    <!-- Right-side conversation artifact panel -->
    <aside v-if="artifactsPanelOpen && activeTopicId" class="v2-artifacts-panel" aria-label="会话文件">
      <div class="v2-artifacts-head">
        <span class="v2-artifacts-title">会话文件</span>
        <span class="v2-artifacts-actions">
          <button type="button" title="刷新" @click="refreshArtifacts">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14"><path d="M21 12a9 9 0 1 1-2.64-6.36M21 4v5h-5" /></svg>
          </button>
          <button type="button" title="收起" @click="toggleArtifactsPanel">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14"><line x1="6" y1="6" x2="18" y2="18" /><line x1="18" y1="6" x2="6" y2="18" /></svg>
          </button>
        </span>
      </div>

      <el-scrollbar class="v2-artifacts-scroll">
        <div v-if="artifactsLoading" class="v2-artifacts-empty">加载中…</div>
        <div v-else-if="artifactsError" class="v2-artifacts-empty" role="alert">{{ artifactsError }}</div>
        <div v-else-if="!deliverableArtifacts.length" class="v2-artifacts-empty">暂无文件</div>
        <div v-else class="v2-artifact-tree">
          <div
            v-for="row in artifactRows"
            :key="row.type === 'dir' ? 'd:' + row.path : 'f:' + row.file.rel_path"
            class="v2-artifact-row"
            :class="row.type"
            :style="{ paddingLeft: (row.depth * 16 + 14) + 'px' }"
          >
            <button
              v-if="row.type === 'dir'"
              type="button"
              class="v2-artifact-dir"
              @click="toggleArtifactDir(row.path)"
            >
              <svg class="v2-artifact-chevron" :class="{ open: !collapsedArtifactDirs.has(row.path) }" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="10" height="10"><polyline points="9 18 15 12 9 6" /></svg>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="12" height="12" class="v2-folder-icon">
                <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
              </svg>
              <span class="v2-artifact-dir-name">{{ row.name }}</span>
            </button>
            <div v-else class="v2-artifact-file" @click="openArtifact(row.file)">
              <svg class="v2-artifact-file-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="12" height="12"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6" /></svg>
              <span class="v2-artifact-name" :title="row.name">{{ row.name }}</span>
              <span class="v2-artifact-meta">
                <span class="v2-artifact-tag" :class="row.file.kind">{{ row.file.kind === 'input' ? '上传' : '生成' }}</span>
                <span class="v2-artifact-size">{{ formatBytes(row.file.size) }}</span>
              </span>
              <span class="v2-artifact-row-actions">
                <button
                  type="button"
                  class="v2-artifact-row-btn"
                  title="预览"
                  aria-label="预览"
                  @click.stop="openArtifact(row.file)"
                >
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7Z" /><circle cx="12" cy="12" r="3" /></svg>
                </button>
                <a
                  class="v2-artifact-row-btn"
                  href="#"
                  title="下载"
                  aria-label="下载"
                  @click.stop.prevent="downloadArtifact(row.file)"
                >
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14" /></svg>
                </a>
              </span>
            </div>
          </div>
        </div>
      </el-scrollbar>
    </aside>
  </div>
</template>

<script setup>
import { computed, h, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { MoreFilled } from '@element-plus/icons-vue'
import { createNl2SqlApiClient, DATAAGENT_CLIENT_HEADERS } from '@/api/nl2sql'
import { dataagentApi } from '@/api/dataagent'
import { useAuthStore } from '@/stores/auth'
import { DIGEST_AGENT_ID, digestConversationLocation, formatSkipReason } from '@/components/experience/digestRuns'
import { formatRelativeTime } from '@/utils/time'
import { topicStatusKind } from './topicStatus'
import { normalizeTopic } from './chatMessage'
import { DEFAULT_AGENT_ID, groupTopicsForHistory, topicAgentName } from './topicHelpers.js'
import { PERMISSION_MODE_OPTIONS } from './permissionModes'
import { createNl2SqlTransport } from './nl2sqlTransport'
import { extractLinkedWorkspacePaths, filterDeliverableFiles } from './deliverableFiles'
import ChatMcpConfigDialog from './ChatMcpConfigDialog.vue'
import ScheduleFormDialog from './ScheduleFormDialog.vue'
import TopicSearchModal from './TopicSearchModal.vue'
import TopicShareDialog from './TopicShareDialog.vue'
import { ACTIVE_RUN_STATUSES, buildCommands } from '@opendataagent/agent-conversation'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

// SPA 调用点显式携带 dataagent 标记（auth 启用时后端据此消费会话 Cookie），
// 401 统一跳登录。widget 走自己的入口，不经过这里。
const api = createNl2SqlApiClient({
  timeout: 300000,
  defaultHeaders: DATAAGENT_CLIENT_HEADERS,
  getSessionToken: () => authStore.sessionToken,
  onUnauthorized: () => {
    authStore.clearSession()
    if (route.name !== 'Login') {
      router.push({ path: '/login', query: { redirect: route.fullPath } })
    }
  },
})
const { topicApi, agentApi } = api

// ── State ────────────────────────────────────────────────────────────────────
const agents = ref([])
const settings = reactive({ providers: [], default_provider_id: '', default_model: '', default_context_window: 0, timezone: 'Asia/Shanghai' })
// Session permission mode (latest selection). Default per design: 'default'.
const permissionMode = ref('default')
const topics = ref([])
const activeTopicId = ref('')
const quotedTopic = ref(null)
const mcpConfigOpen = ref(false)
const scheduleDialogOpen = ref(false)
const shareDialogOpen = ref(false)
const searchModalOpen = ref(false)
const ownSearchRecentTopics = ref([])
const digestingTopic = ref(false)
const activeTaskId = ref('')
const isStreaming = computed(() => Boolean(activeTaskId.value))
const conversationRef = ref(null)
const workbenchRef = ref(null)
const pendingFocus = ref({ topicId: '', messageId: '', query: '' })

const isMacPlatform = typeof navigator !== 'undefined' && /mac|iphone|ipad/i.test(navigator.platform || navigator.userAgent || '')
const searchShortcutLabel = isMacPlatform ? '⌘K' : 'Ctrl K'

const filterStatus = ref('')
const sortOrder = ref('updated_desc')
const filterPopoverVisible = ref(false)
const hasActiveFilters = computed(() => filterStatus.value !== '' || sortOrder.value !== 'updated_desc')

const agentNameMap = computed(() => {
  const map = new Map()
  for (const agent of agents.value) {
    if (agent?.agent_id) map.set(agent.agent_id, agent.name || agent.agent_id)
  }
  return map
})

const specialistAgents = computed(() => (
  agents.value
    .filter((agent) => agent?.agent_id && agent.agent_id !== DEFAULT_AGENT_ID && agent.agent_id !== DIGEST_AGENT_ID)
    .sort((a, b) => String(a.name || '').localeCompare(String(b.name || ''), 'zh-CN'))
))

const currentTopic = computed(() => (topics.value || []).find((t) => t.topic_id === activeTopicId.value) || null)
const activeAgentId = computed(() => currentTopic.value?.agent_id || DEFAULT_AGENT_ID)
const isChildTopic = computed(() => Boolean(currentTopic.value?.parent_topic_id))
const isDirectLegacyTopic = computed(() => Boolean(
  currentTopic.value
  && !currentTopic.value.parent_topic_id
  && currentTopic.value.agent_id
  && currentTopic.value.agent_id !== DEFAULT_AGENT_ID
))
const currentTopicAgentName = computed(() => topicAgentName(currentTopic.value, agentNameMap.value) || currentTopic.value?.agent_id || '专家助手')
const parentTopic = computed(() => (
  currentTopic.value?.parent_topic_id
    ? topics.value.find((t) => t.topic_id === currentTopic.value.parent_topic_id) || null
    : null
))
const parentTopicTitle = computed(() => parentTopic.value?.title || '原主会话')
const mainHeaderTitle = computed(() => {
  if (activeTopicId.value) return currentTopic.value?.title || '新对话'
  return '新对话'
})
const composerPlaceholder = computed(() => (
  isDirectLegacyTopic.value
    ? '输入数据问题…（输入 / 调用命令）'
    : '直接提问，或输入 @ 指定助手（输入 / 调用命令）'
))

const canDigestCurrentTopic = computed(() => Boolean(
  authStore.isAdmin && activeTopicId.value && activeAgentId.value !== DIGEST_AGENT_ID
))
const canScheduleCurrentTopic = computed(() => Boolean(activeTopicId.value && !isChildTopic.value))
const canShareCurrentTopic = computed(() => Boolean(activeTopicId.value && !isChildTopic.value))
const currentScheduleTopic = computed(() => (
  activeTopicId.value
    ? { topic_id: activeTopicId.value, title: currentTopic.value?.title || '', agent_name: currentTopicAgentName.value }
    : null
))

// ── Computed ─────────────────────────────────────────────────────────────────
const STATUS_FILTER_KIND = {
  running: 'running',
  awaiting: 'awaiting',
  awaiting_permission: 'awaiting_permission',
  error: 'error',
  suspended: 'suspended',
  finished: '',
}

const searchRecentTopics = computed(() => (
  ownSearchRecentTopics.value.length ? ownSearchRecentTopics.value : topics.value
))

const groupedTopicRows = computed(() => groupTopicsForHistory(topics.value, {
  sortOrder: sortOrder.value,
  filterStatusKind: filterStatus.value ? STATUS_FILTER_KIND[filterStatus.value] : null,
  statusKindOf: (topic) => topicStatusKind(topic?.current_task_status),
  defaultAgentId: DEFAULT_AGENT_ID,
  agentNameMap: agentNameMap.value,
}))

const topicLabels = computed(() => {
  const labels = {}
  for (const t of topics.value) {
    if (!t?.topic_id) continue
    const name = topicAgentName(t, agentNameMap.value)
    labels[t.topic_id] = [name, t.title].filter(Boolean).join(' · ') || t.topic_id
  }
  return labels
})

// Session-list status badge: the active topic shows the spinner while streaming
// locally; any topic whose server status is waiting/running/waiting_child also shows it.
const isTopicWorking = (topic) =>
  (topic?.topic_id === activeTopicId.value && isStreaming.value) ||
  topicStatusKind(topic?.current_task_status) === 'running'
const topicBadgeKind = (topic) => topicStatusKind(topic?.current_task_status)

// ── Time formatting ────────────────────────────────────────────────────────
function formatTime(dateStr) {
  return formatRelativeTime(dateStr)
}

// ── Slash commands ─────────────────────────────────────────────────────────
const slashCommandNames = ref([])
const slashCommands = computed(() => buildCommands(slashCommandNames.value))

async function loadSlashCommands(targetAgentId = activeAgentId.value) {
  const id = String(targetAgentId || '').trim()
  if (!id) {
    slashCommandNames.value = []
    return
  }
  try {
    const data = await agentApi.getAgentSlashCommands(id)
    if (id !== activeAgentId.value) return
    slashCommandNames.value = Array.isArray(data?.slash_commands) ? data.slash_commands : []
  } catch {
    if (id === activeAgentId.value) slashCommandNames.value = []
  }
}

function normalizeQueryValue(value) {
  const first = Array.isArray(value) ? value[0] : value
  return String(first || '').trim()
}

function routeTopicId() {
  return normalizeQueryValue(route.query.topic_id)
}

function routeMessageId() {
  return normalizeQueryValue(route.query.message_id)
}

function replaceRouteTopic(topicId, messageId = '') {
  const query = { ...route.query }
  delete query.view
  delete query.agent_id
  const normalizedTopicId = normalizeQueryValue(topicId)
  const normalizedMessageId = normalizeQueryValue(messageId)

  if (normalizedTopicId) {
    query.topic_id = normalizedTopicId
  } else {
    delete query.topic_id
  }

  if (normalizedMessageId) {
    query.message_id = normalizedMessageId
  } else {
    delete query.message_id
  }

  const navigation = router.replace({
    path: route.path || '/chat',
    query,
  })
  if (navigation?.catch) {
    navigation.catch(() => {})
  }
}

async function triggerCurrentTopicDigest() {
  if (!canDigestCurrentTopic.value || digestingTopic.value) return
  digestingTopic.value = true
  try {
    const res = await dataagentApi.createExperienceDigestRuns({ topic_ids: [activeTopicId.value] })
    const runs = Array.isArray(res?.runs) ? res.runs : []
    const skipped = Array.isArray(res?.skipped) ? res.skipped : []
    if (runs.length) {
      const run = runs[0]
      const targetLocation = digestConversationLocation(run.topic_id)
      const resolvedHref = router.resolve?.(targetLocation)?.href || '/settings/topics'
      ElMessage.success({
        showClose: true,
        duration: 6000,
        message: h('span', [
          `已发起总结（${run.source_task_count} 个任务） `,
          h(
            'a',
            {
              href: resolvedHref,
              style: 'color: #2563eb; text-decoration: underline; margin-left: 6px; cursor: pointer;',
              onClick: (event) => {
                event.preventDefault()
                router.push?.(targetLocation)
              }
            },
            '查看总结会话'
          )
        ])
      })
    } else if (skipped.length) {
      ElMessage.warning(formatSkipReason(skipped[0].reason))
    } else {
      ElMessage.warning('没有符合条件的已完成任务')
    }
  } catch (error) {
    if (!error?.__odwNotified) ElMessage.error(error?.message || '发起总结失败，请重试')
  } finally {
    digestingTopic.value = false
  }
}

async function handleChatAction(command) {
  if (command === 'mcp-config') {
    mcpConfigOpen.value = true
    return
  }
  if (command === 'digest-topic') {
    await triggerCurrentTopicDigest()
    return
  }
  if (command === 'share-topic') {
    if (canShareCurrentTopic.value) shareDialogOpen.value = true
  }
}

function clearPendingFocus() {
  pendingFocus.value = { topicId: '', messageId: '', query: '' }
}

async function focusMessage(messageId, query = '') {
  const normalizedMessageId = normalizeQueryValue(messageId)
  if (!normalizedMessageId) return false
  await nextTick()
  const result = query
    ? conversationRef.value?.focusMessage?.(normalizedMessageId, { query })
    : conversationRef.value?.focusMessage?.(normalizedMessageId)
  return Boolean(await result)
}

async function tryFocusMessage(targetTopicId, messageId, query = '') {
  const normalizedTopicId = normalizeQueryValue(targetTopicId)
  const normalizedMessageId = normalizeQueryValue(messageId)
  if (!normalizedTopicId || !normalizedMessageId) return
  pendingFocus.value = { topicId: normalizedTopicId, messageId: normalizedMessageId, query: String(query || '').trim() }
  const found = await focusMessage(normalizedMessageId, query)
  if (
    found
    && pendingFocus.value.topicId === normalizedTopicId
    && pendingFocus.value.messageId === normalizedMessageId
  ) {
    clearPendingFocus()
  }
}

async function openSearchModal() {
  searchModalOpen.value = true
  try {
    const data = await topicApi.listTopics({ page: 1, page_size: 20 })
    const raw = Array.isArray(data?.list) ? data.list : (Array.isArray(data) ? data : [])
    ownSearchRecentTopics.value = raw.map(normalizeTopic).filter((t) => t.topic_id)
  } catch {
    ownSearchRecentTopics.value = []
  }
}

function searchOwnTopics(params) {
  return topicApi.searchTopics(params)
}

let suppressRouteFocusId = ''

async function handleSearchSelect({ topicId, messageId, query }) {
  const normalizedTopicId = normalizeQueryValue(topicId)
  const normalizedMessageId = normalizeQueryValue(messageId)
  if (!normalizedTopicId) return
  if (normalizedTopicId === activeTopicId.value) {
    suppressRouteFocusId = normalizedMessageId
    replaceRouteTopic(normalizedTopicId, normalizedMessageId)
    if (normalizedMessageId) await tryFocusMessage(normalizedTopicId, normalizedMessageId, query)
    return
  }
  suppressRouteFocusId = normalizedMessageId
  await selectTopic(normalizedTopicId, { messageId: normalizedMessageId, query })
  replaceRouteTopic(normalizedTopicId, normalizedMessageId)
}

function handleGlobalSearchShortcut(event) {
  const root = workbenchRef.value
  if (!root) return
  if (!((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && String(event.key || '').toLowerCase() === 'k')) {
    return
  }
  const path = typeof event.composedPath === 'function' ? event.composedPath() : []
  const inWorkspace = path.length
    ? path.includes(root)
    : (event.target instanceof Node && root.contains(event.target))
  if (!inWorkspace) return
  event.preventDefault()
  void openSearchModal()
}

// ── Data loading ───────────────────────────────────────────────────────────
async function loadSettings() {
  try {
    const config = await api.runtimeApi.getConfig()
    const enabledProviders = Array.isArray(config?.providers)
      ? config.providers.filter((p) => p?.enabled !== false && Array.isArray(p?.models) && p.models.length)
      : []
    settings.providers = enabledProviders
    settings.default_provider_id = String(config?.default_provider_id || enabledProviders[0]?.provider_id || '')
    settings.default_model = String(config?.default_model || enabledProviders[0]?.default_model || enabledProviders[0]?.models?.[0] || '')
    settings.default_context_window = Number(config?.default_context_window) || 0
    settings.timezone = String(config?.timezone || 'Asia/Shanghai')
  } catch {
    // non-fatal
  }
}

async function loadAgents() {
  try {
    const list = await agentApi.listAgents()
    agents.value = (Array.isArray(list) ? list : []).map((a) => ({
      agent_id: String(a?.agent_id || ''),
      name: String(a?.name || '默认助手'),
      description: String(a?.description || ''),
      is_default: Boolean(a?.is_default),
      is_builtin: Boolean(a?.is_builtin),
      preset_questions: Array.isArray(a?.preset_questions) ? a.preset_questions.filter(Boolean) : [],
    })).filter((a) => a.agent_id)
  } catch {
    agents.value = []
  }
}

async function loadTopics(options = {}) {
  const { selectDefault = false, skipRouteTopic = false } = options
  try {
    const data = await topicApi.listTopics({ include_children: true })
    const rawTopics = Array.isArray(data?.list) ? data.list : (Array.isArray(data) ? data : [])
    const loaded = rawTopics.map(normalizeTopic).filter((topic) => topic.topic_id)
    const openTopic = currentTopic.value && !loaded.some((t) => t.topic_id === currentTopic.value.topic_id)
      ? currentTopic.value
      : null
    topics.value = openTopic ? [openTopic, ...loaded] : loaded
    const requestedTopicId = skipRouteTopic ? '' : routeTopicId()
    if (requestedTopicId) {
      const validTopicId = await validateRequestedTopic(requestedTopicId)
      if (validTopicId) await selectTopic(validTopicId, { messageId: routeMessageId() })
    } else if (selectDefault && topics.value.length && !activeTopicId.value) {
      await selectTopic(topics.value[0].topic_id)
    }
  } catch {
    // non-fatal
  }
}

async function validateRequestedTopic(topicId) {
  const normalizedTopicId = normalizeQueryValue(topicId)
  if (!normalizedTopicId) return ''
  let topic = topics.value.find((item) => item.topic_id === normalizedTopicId) || null
  if (!topic) {
    try {
      topic = normalizeTopic(await topicApi.getTopic(normalizedTopicId))
    } catch (error) {
      if (error?.response?.status === 404 || error?.status === 404) {
        ElMessage.warning('该会话不存在或你没有访问权限')
        replaceRouteTopic('')
        return ''
      }
      return normalizedTopicId
    }
  }
  if (topic?.topic_id && !topics.value.some((item) => item.topic_id === topic.topic_id)) {
    topics.value = [topic, ...topics.value]
  }
  return normalizedTopicId
}

function resetActiveConversationView() {
  activeTopicId.value = ''
  activeTaskId.value = ''
  quotedTopic.value = null
  clearPendingFocus()
  closeArtifactPreview()
}

async function ensureTopicListed(topicId) {
  const normalizedTopicId = normalizeQueryValue(topicId)
  if (!normalizedTopicId) return
  if (topics.value.some((topic) => String(topic?.topic_id || '') === normalizedTopicId)) return
  try {
    const topic = await topicApi.getTopic(normalizedTopicId)
    if (topic?.topic_id) {
      const normalized = normalizeTopic(topic)
      topics.value = [normalized, ...topics.value.filter((t) => t.topic_id !== normalized.topic_id)]
    }
  } catch {
    // The message list can still load even when the topic summary lookup fails.
  }
}

async function selectTopic(topicId, options = {}) {
  const normalizedTopicId = normalizeQueryValue(topicId)
  if (!normalizedTopicId) return
  if (!options.keepQuote) quotedTopic.value = null
  const messageId = normalizeQueryValue(options.messageId)
  pendingFocus.value = messageId
    ? { topicId: normalizedTopicId, messageId, query: String(options.query || '').trim() }
    : { topicId: '', messageId: '', query: '' }
  activeTaskId.value = ''
  await ensureTopicListed(normalizedTopicId)
  activeTopicId.value = normalizedTopicId
}

// ── Suggestions ───────────────────────────────────────────────────────────
const DEFAULT_SUGGESTIONS = [
  '最近 30 天工作流发布次数趋势',
  '各数据层表数量对比',
  '各工作流发布操作类型占比',
  '有哪些失败的任务实例',
]

const suggestions = computed(() => {
  const defaultAgent = agents.value.find((a) => a.agent_id === DEFAULT_AGENT_ID || a.is_default)
  const questions = Array.isArray(defaultAgent?.preset_questions) ? defaultAgent.preset_questions.filter(Boolean) : []
  return questions.length ? questions : DEFAULT_SUGGESTIONS
})

function resetFilters() {
  filterStatus.value = ''
  sortOrder.value = 'updated_desc'
}

// ── Topic management ───────────────────────────────────────────────────────
async function handleNewTopic() {
  resetActiveConversationView()
  replaceRouteTopic('')
}

async function handleSelectTopic(topicId, options = {}) {
  const normalizedTopicId = normalizeQueryValue(topicId)
  if (!normalizedTopicId) return
  if (normalizedTopicId === activeTopicId.value) {
    if (!options.keepQuote) quotedTopic.value = null
    clearPendingFocus()
    replaceRouteTopic(normalizedTopicId)
    return
  }
  await selectTopic(normalizedTopicId, options)
  replaceRouteTopic(normalizedTopicId)
}

async function handleOpenChildTopic(event) {
  const targetId = normalizeQueryValue(event?.detail?.topicId)
  if (targetId) await handleSelectTopic(targetId)
}

async function handleReplyFromChild() {
  const child = currentTopic.value
  if (!child?.parent_topic_id) return
  quotedTopic.value = {
    topic_id: child.topic_id,
    title: child.title || '子会话',
    agent_name: currentTopicAgentName.value,
  }
  await handleSelectTopic(child.parent_topic_id, { keepQuote: true })
  await nextTick()
  conversationRef.value?.focus?.()
}

function handleRestoreQuote(event) {
  const restored = event?.detail?.quotedTopic
  if (restored?.topic_id) quotedTopic.value = restored
}

watch(currentTopic, (topic) => {
  if (topic && topic.permission_mode) permissionMode.value = topic.permission_mode
}, { immediate: true })

watch(activeAgentId, (id) => {
  void loadSlashCommands(id)
})

// ── Conversation files: composer upload + right-side artifact panel ──────────
const conversationComposerConfig = computed(() => {
  const mainChat = !isChildTopic.value && !isDirectLegacyTopic.value
  return {
    providers: settings.providers,
    default_provider_id: settings.default_provider_id,
    default_model: settings.default_model,
    defaultContextWindow: settings.default_context_window,
    permissionModes: PERMISSION_MODE_OPTIONS,
    permissionMode: currentTopic.value?.permission_mode || permissionMode.value,
    slashCommands: slashCommands.value,
    suggestions: suggestions.value,
    mentionAgents: mainChat ? specialistAgents.value : [],
    quotedTopic: mainChat ? quotedTopic.value : null,
    replyTarget: isChildTopic.value
      ? { parent_topic_id: currentTopic.value.parent_topic_id, agent_name: currentTopicAgentName.value }
      : null,
    topicLabels: topicLabels.value,
    uploadBeforeConversation: true,
  }
})

function conversationTransportFactory(topicId) {
  const transport = createNl2SqlTransport(api, topicId, {
    getAgentId: () => topics.value.find((t) => t.topic_id === topicId)?.agent_id || DEFAULT_AGENT_ID,
  })
  return {
    ...transport,
    async loadConversation() {
      const snapshot = await transport.loadConversation()
      if (topicId === activeTopicId.value) {
        linkedWorkspacePaths.value = extractLinkedWorkspacePaths(snapshot?.messages)
      }
      return snapshot
    },
    async *streamEvents(params) {
      for await (const item of transport.streamEvents(params)) {
        if (item?.type === 'event' && item.event?.event_type === 'tool.completed') {
          scheduleArtifactsRefresh(topicId)
        }
        yield item
      }
    },
  }
}

async function resolveConversationEndpoint(context = {}) {
  if (isChildTopic.value) return ''
  if (activeTopicId.value) return activeTopicId.value
  const content = String(context.content || '').trim()
  const created = normalizeTopic(await topicApi.createTopic(content ? content.slice(0, 60) : '新话题', {
    agent_id: DEFAULT_AGENT_ID,
    permission_mode: context.settings?.permission_mode || permissionMode.value || undefined,
  }))
  if (!created.topic_id) throw new Error('创建话题未返回 topic_id')
  topics.value = [created, ...topics.value.filter((topic) => topic.topic_id !== created.topic_id)]
  activeTopicId.value = created.topic_id
  permissionMode.value = created.permission_mode || permissionMode.value
  replaceRouteTopic(created.topic_id)
  return created.topic_id
}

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

function updateActiveTopicRun(detail = {}) {
  const topic = currentTopic.value
  if (!topic) return
  topic.current_task_id = String(detail.taskId || topic.current_task_id || '')
  topic.current_task_status = SDK_TO_TOPIC_STATUS[detail.status] || String(detail.status || '')
  topic.updated_at = new Date().toISOString()
}

function handleConversationRunChange(event) {
  const detail = event?.detail || {}
  const active = ACTIVE_RUN_STATUSES.has(detail.status)
  activeTaskId.value = active ? String(detail.taskId || '') : ''
  updateActiveTopicRun(detail)
}

async function handleConversationComplete(event) {
  const detail = event?.detail || {}
  activeTaskId.value = ''
  updateActiveTopicRun(detail)
  await addLinksFromLatestAnswers()
  if (artifactsPanelOpen.value) await refreshArtifacts()
  await loadTopics({ selectDefault: false, skipRouteTopic: true })
}

function handleConversationError(event) {
  const message = String(event?.detail?.message || '会话请求失败')
  ElMessage.error(`请求失败: ${message}`)
}

function handleConversationReady() {
  const { topicId, messageId, query } = pendingFocus.value
  if (!messageId) return
  if (topicId && topicId !== activeTopicId.value) {
    clearPendingFocus()
    return
  }
  clearPendingFocus()
  void focusMessage(messageId, query)
}

const ARTIFACTS_PREF_KEY = 'nl2sql.artifactsPanelOpen'
const artifactsPanelOpen = ref(readArtifactsPref())
const artifacts = ref([])
const linkedWorkspacePaths = ref(new Set())
const deliverableArtifacts = computed(() => filterDeliverableFiles(artifacts.value, linkedWorkspacePaths.value))
const collapsedArtifactDirs = ref(new Set())
// Nested tree built from each deliverable file's rel_path segments; root-level
// files (no '/') stay as depth-0 leaves rather than a synthetic '/' folder.
const artifactTree = computed(() => {
  const root = { children: new Map() }
  for (const file of deliverableArtifacts.value) {
    const parts = String(file.rel_path || '').split('/')
    let node = root
    let path = ''
    for (let i = 0; i < parts.length - 1; i++) {
      path = path ? `${path}/${parts[i]}` : parts[i]
      if (!node.children.has(parts[i])) {
        node.children.set(parts[i], { type: 'dir', name: parts[i], path, children: new Map() })
      }
      node = node.children.get(parts[i])
    }
    const fileName = parts[parts.length - 1]
    node.children.set(`file:${fileName}`, { type: 'file', name: fileName, file })
  }
  return root
})
// Flattens the tree into rows with a depth, skipping children of collapsed dirs.
const artifactRows = computed(() => {
  const rows = []
  function walk(node, depth) {
    const dirs = []
    const files = []
    for (const child of node.children.values()) {
      if (child.type === 'dir') dirs.push(child)
      else files.push(child)
    }
    dirs.sort((a, b) => a.name.localeCompare(b.name))
    files.sort((a, b) => a.name.localeCompare(b.name))
    for (const dir of dirs) {
      rows.push({ type: 'dir', name: dir.name, path: dir.path, depth })
      if (!collapsedArtifactDirs.value.has(dir.path)) walk(dir, depth + 1)
    }
    for (const file of files) {
      rows.push({ type: 'file', name: file.name, file: file.file, depth })
    }
  }
  walk(artifactTree.value, 0)
  return rows
})
function toggleArtifactDir(path) {
  const next = new Set(collapsedArtifactDirs.value)
  if (next.has(path)) next.delete(path)
  else next.add(path)
  collapsedArtifactDirs.value = next
}
const artifactsLoading = ref(false)
const artifactsError = ref('')
let artifactListSequence = 0
let artifactsRefreshTimer = null
let artifactsRefreshInFlight = false
let artifactsRefreshPendingTopicId = ''

function clearScheduledArtifactsRefresh() {
  if (artifactsRefreshTimer !== null) {
    clearTimeout(artifactsRefreshTimer)
    artifactsRefreshTimer = null
  }
  artifactsRefreshPendingTopicId = ''
}

function scheduleArtifactsRefresh(topicId) {
  if (!artifactsPanelOpen.value || !topicId || topicId !== activeTopicId.value) return
  if (artifactsRefreshInFlight) {
    artifactsRefreshPendingTopicId = topicId
    return
  }
  if (artifactsRefreshTimer !== null) return
  artifactsRefreshTimer = setTimeout(() => {
    artifactsRefreshTimer = null
    if (!artifactsPanelOpen.value || topicId !== activeTopicId.value) return
    void refreshArtifacts()
  }, 0)
}

function readArtifactsPref() {
  try { return localStorage.getItem(ARTIFACTS_PREF_KEY) === '1' } catch (_e) { return false }
}

function toggleArtifactsPanel() {
  artifactsPanelOpen.value = !artifactsPanelOpen.value
  try { localStorage.setItem(ARTIFACTS_PREF_KEY, artifactsPanelOpen.value ? '1' : '0') } catch (_e) { /* ignore */ }
  if (artifactsPanelOpen.value) refreshArtifacts()
  else clearScheduledArtifactsRefresh()
}

async function refreshArtifacts() {
  const seq = ++artifactListSequence
  const topicId = activeTopicId.value
  artifactsError.value = ''
  if (!topicId) { artifacts.value = []; artifactsLoading.value = false; return }
  artifactsLoading.value = true
  artifactsRefreshInFlight = true
  try {
    const res = await topicApi.listFiles(topicId)
    if (seq !== artifactListSequence || topicId !== activeTopicId.value) return
    artifacts.value = Array.isArray(res?.files) ? res.files : []
  } catch {
    if (seq === artifactListSequence && topicId === activeTopicId.value) {
      artifactsError.value = '会话文件加载失败，请刷新重试。'
    }
  } finally {
    if (seq === artifactListSequence) {
      artifactsLoading.value = false
      artifactsRefreshInFlight = false
      const pendingTopic = artifactsRefreshPendingTopicId
      artifactsRefreshPendingTopicId = ''
      if (pendingTopic && pendingTopic === activeTopicId.value && artifactsPanelOpen.value) {
        scheduleArtifactsRefresh(pendingTopic)
      }
    }
  }
}

function readArtifactBlob(topicId, relPath) {
  return topicApi.fetchFileBlob(topicId, relPath)
}

// 登录态下浏览器裸链接导航带不上 dataagent 标记头，SPA 的文件下载统一走
// fetch → Blob → a[download]（设计文档 3.6）。widget 保留裸 fileUrl 不动。
async function downloadArtifactBlob(relPath, fileName = '') {
  const topicId = activeTopicId.value
  if (!topicId || !relPath) return
  try {
    const blob = await readArtifactBlob(topicId, relPath)
    const objectUrl = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = objectUrl
    anchor.download = fileName || String(relPath).split('/').pop() || 'download'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(objectUrl)
  } catch (error) {
    if (!error?.__odwNotified) ElMessage.error('下载失败: ' + (error?.message || error))
  }
}

function downloadArtifact(file) {
  return downloadArtifactBlob(file?.rel_path, file?.name)
}

function openArtifact(file) {
  if (!activeTopicId.value || !file) return
  conversationRef.value?.previewFile?.({
    name: file.name,
    relPath: file.rel_path,
    mediaType: file.content_type,
    size: file.size,
  })
}
function closeArtifactPreview() {
  conversationRef.value?.previewFile?.(null)
}

function formatBytes(size) {
  const n = Number(size) || 0
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(1)} MB`
}

// Refresh artifacts when a run finishes (new files may have been generated) and
// reset the panel when switching conversations.
watch(isStreaming, (now, prev) => {
  if (!prev || now) return
  addLinksFromLatestAnswers()
  if (artifactsPanelOpen.value) refreshArtifacts()
})

// The streamed answer is not re-read through loadConversation, so pick up the
// files it links from the latest stored messages once the run ends.
async function addLinksFromLatestAnswers() {
  const topicId = activeTopicId.value
  if (!topicId) return
  try {
    const page = await topicApi.getTopicMessages(topicId, { page: 1, page_size: 4, order: 'desc' })
    if (topicId !== activeTopicId.value) return
    const linked = extractLinkedWorkspacePaths(Array.isArray(page?.items) ? page.items : [])
    if (linked.size) linkedWorkspacePaths.value = new Set([...linkedWorkspacePaths.value, ...linked])
  } catch {
    // Links from earlier loads stay; output/ and uploads/ files are listed regardless.
  }
}
watch(activeTopicId, () => {
  clearScheduledArtifactsRefresh()
  artifactListSequence += 1
  artifactsRefreshInFlight = false
  closeArtifactPreview()
  artifacts.value = []
  linkedWorkspacePaths.value = new Set()
  if (artifactsPanelOpen.value) refreshArtifacts()
})

// ── Lifecycle ─────────────────────────────────────────────────────────────
onMounted(async () => {
  window.addEventListener('keydown', handleGlobalSearchShortcut)
  await Promise.all([
    loadSettings(),
    loadTopics({ selectDefault: false }),
    loadAgents(),
  ])
  void loadSlashCommands(activeAgentId.value)
})

onBeforeUnmount(() => {
  clearScheduledArtifactsRefresh()
  window.removeEventListener('keydown', handleGlobalSearchShortcut)
})

watch(
  () => [route.query.topic_id, route.query.message_id],
  async ([topicId, messageId]) => {
    const normalizedTopicId = normalizeQueryValue(topicId)
    const normalizedMessageId = normalizeQueryValue(messageId)
    if (!normalizedTopicId) return
    const validTopicId = await validateRequestedTopic(normalizedTopicId)
    if (!validTopicId) return
    if (validTopicId !== activeTopicId.value) {
      await selectTopic(validTopicId, { messageId: normalizedMessageId })
      return
    }
    if (normalizedMessageId) {
      if (suppressRouteFocusId === normalizedMessageId) {
        suppressRouteFocusId = ''
        return
      }
      if (pendingFocus.value.topicId === activeTopicId.value && pendingFocus.value.messageId === normalizedMessageId) return
      void tryFocusMessage(activeTopicId.value, normalizedMessageId)
    }
  }
)
</script>

<style scoped src="./conversationPresentation.css"></style>
<style scoped>
/* ── Root layout ─────────────────────────────────────────────────────────── */
.v2-agent-welcome {
  height: 100%;
  min-height: 0;
  overflow: auto;
  display: grid;
  place-items: center;
  box-sizing: border-box;
  padding: clamp(32px, 7vh, 72px) 24px;
  border: 1px solid var(--odw-border);
  border-radius: 18px;
  background: var(--odw-bg-page);
  font-family: 'IBM Plex Sans', 'PingFang SC', 'Hiragino Sans GB', sans-serif;
}

.v2-agent-welcome-inner {
  width: min(900px, 100%);
  margin: auto;
  text-align: center;
}

.v2-agent-welcome-logo-wrap {
  width: 88px;
  height: 88px;
  margin: 0 auto 30px;
  display: grid;
  place-items: center;
  border-radius: 24px;
  background: linear-gradient(145deg, var(--odw-primary-light), var(--odw-primary-dark));
  box-shadow: 0 16px 34px rgba(44, 82, 130, 0.2);
}

.v2-agent-welcome-logo {
  width: 52px;
  height: 52px;
  object-fit: contain;
  filter: drop-shadow(0 3px 6px rgba(15, 23, 42, 0.18));
}

.v2-agent-welcome h1 {
  margin: 0;
  color: var(--odw-text-primary);
  font-size: clamp(28px, 3vw, 38px);
  font-weight: 700;
  letter-spacing: -0.02em;
}

.v2-agent-welcome p {
  max-width: 680px;
  margin: 20px auto 34px;
  color: var(--odw-text-secondary);
  font-size: 17px;
  line-height: 1.8;
}

.v2-agent-welcome-selector {
  min-height: 54px;
}

.v2-agent-welcome-hint {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  margin-top: 28px;
  color: var(--odw-text-secondary);
  font-size: 14px;
}

.v2-workbench {
  height: 100%;
  min-height: 0;
  display: grid;
  grid-template-columns: 260px 1fr;
  border: 1px solid #E5EAF1;
  border-radius: 18px;
  overflow: hidden;
  background: #F4F5F7;
  box-shadow: 0 8px 20px rgba(15, 23, 42, 0.035);
  font-family: 'IBM Plex Sans', 'PingFang SC', 'Hiragino Sans GB', sans-serif;
}

.v2-workbench.artifacts-open { grid-template-columns: 260px 1fr 340px; }

@media (min-width: 1280px) {
  .v2-workbench { grid-template-columns: 300px 1fr; }
  .v2-workbench.artifacts-open { grid-template-columns: 300px 1fr 360px; }
}

/* ── Conversation artifacts panel ────────────────────────────────────────── */
.v2-artifacts-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-left: 1px solid #E5EAF1;
  background: #FBFCFD;
}
.v2-artifacts-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  border-bottom: 1px solid #EDF0F4;
}
.v2-artifacts-title { font-size: 13px; font-weight: 600; color: #1F2937; }
.v2-artifacts-actions { display: flex; gap: 4px; }
.v2-artifacts-actions button {
  display: inline-flex; align-items: center; justify-content: center;
  width: 26px; height: 26px; border: none; border-radius: 7px;
  background: transparent; color: #6B7280; cursor: pointer;
}
.v2-artifacts-actions button:hover { background: #EEF1F5; color: #111827; }
.v2-artifacts-scroll { flex: 1; min-height: 0; }
.v2-artifacts-empty { padding: 24px 14px; color: #9AA4B2; font-size: 13px; text-align: center; }
/* ── Artifact tree (right panel file browser) ────────────────────────────── */
.v2-artifact-tree { display: flex; flex-direction: column; }
.v2-artifact-row { border-bottom: 1px solid #F1F3F6; }
.v2-artifact-dir {
  display: flex; align-items: center; gap: 6px; width: 100%;
  padding: 8px 14px 8px 0; border: none; background: transparent; cursor: pointer;
  text-align: left; font-size: 11px; font-weight: 600; color: #6B7280;
  text-transform: uppercase;
}
.v2-artifact-dir:hover { color: #4338CA; }
.v2-artifact-chevron { flex: none; color: #9AA4B2; transition: transform 0.15s ease; }
.v2-artifact-chevron.open { transform: rotate(90deg); }
.v2-folder-icon { color: #9AA4B2; flex: none; }
.v2-artifact-dir-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v2-artifact-file {
  display: flex; align-items: center; gap: 8px; width: 100%;
  padding: 10px 14px 10px 0; cursor: pointer;
}
.v2-artifact-file:hover { background: #F2F5F9; }
.v2-artifact-file-icon { flex: none; color: #4F46E5; }
.v2-artifact-name {
  flex: 1; min-width: 0; font-size: 13px; color: #1F2937;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.v2-artifact-meta { display: flex; align-items: center; gap: 6px; }
.v2-artifact-tag {
  font-size: 11px; padding: 1px 6px; border-radius: 6px;
  background: #EEF2FF; color: #4F46E5;
}
.v2-artifact-tag.input { background: #ECFDF3; color: #047857; }
.v2-artifact-size { font-size: 11px; color: #9AA4B2; }
.v2-artifact-row-actions { flex: none; display: flex; align-items: center; gap: 2px; }
.v2-artifact-row-btn {
  display: inline-flex; align-items: center; justify-content: center;
  width: 24px; height: 24px; border: none; border-radius: 6px;
  background: transparent; color: #6B7280; cursor: pointer;
}
.v2-artifact-row-btn:hover { background: #E6EAF0; color: #111827; }

/* ── Message attachments (generated files: preview + download) ───────────── */
.v2-msg-attachments { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
.v2-msg-attachment {
  display: inline-flex; align-items: center; gap: 8px;
  max-width: 320px; padding: 8px 12px;
  border: 1px solid #E5EAF1; border-radius: 10px;
  background: #F8FAFC; color: #1F2937; font-size: 13px;
  text-decoration: none;
}
.v2-msg-attachment.is-clickable { cursor: pointer; }
.v2-msg-attachment:hover { background: #EEF2F7; border-color: #D4DCE6; }
.v2-msg-attachment-icon { flex: none; color: #4F46E5; }
.v2-msg-attachment-name {
  min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.v2-msg-attachment-size { flex: none; font-size: 11px; color: #9AA4B2; }
.v2-msg-attachment-actions { flex: none; display: flex; align-items: center; gap: 2px; }
.v2-msg-attachment-btn {
  display: inline-flex; align-items: center; justify-content: center;
  width: 22px; height: 22px; border: none; border-radius: 6px;
  background: transparent; color: #6B7280; cursor: pointer;
}
.v2-msg-attachment-btn:hover { background: #E6EAF0; color: #111827; }

/* ── Composer attachments ────────────────────────────────────────────────── */
.v2-attach-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
.v2-attach-chip {
  display: inline-flex; align-items: center; gap: 5px;
  max-width: 220px; padding: 4px 8px; border-radius: 8px;
  background: #EEF2F7; color: #374151; font-size: 12px;
}
.v2-attach-chip.is-uploading { opacity: 0.75; }
.v2-attach-chip.is-error { background: #FEF2F2; color: #B91C1C; }
.v2-attach-name { max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v2-attach-state { font-size: 11px; color: #6B7280; }
.v2-attach-remove { border: none; background: transparent; color: #6B7280; cursor: pointer; font-size: 14px; line-height: 1; padding: 0 2px; }
.v2-attach-remove:hover { color: #111827; }
.v2-file-input { display: none; }
.v2-attach-btn {
  display: inline-flex; align-items: center; justify-content: center;
  width: 26px; height: 26px; flex: none; border: none; border-radius: 6px;
  background: transparent; color: #8a96a6; cursor: pointer;
  transition: background var(--odw-transition), color var(--odw-transition);
}
.v2-attach-btn:hover:not(:disabled) { background: #EEF1F5; color: #4a5568; }
.v2-attach-btn:disabled { opacity: 0.5; cursor: not-allowed; }

/* ── Chat toolbar actions ─────────────────────────────────────────────────── */
.v2-main-actions {
  display: flex;
  align-items: center;
  flex: none;
  gap: 6px;
}

.v2-schedule-btn,
.v2-artifacts-toggle,
.v2-more-actions {
  display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  height: 32px; padding: 0 10px; border: 1px solid #E5EAF1; border-radius: 8px;
  background: #fff; color: #4B5563; font-size: 12px; cursor: pointer;
}
.v2-more-actions { width: 32px; padding: 0; }
.v2-more-actions svg { width: 16px; height: 16px; }
.v2-more-actions:disabled { opacity: 0.5; cursor: default; }
.v2-schedule-btn:hover,
.v2-artifacts-toggle:hover,
.v2-more-actions:hover:not(:disabled) { background: #F4F6F9; }
.v2-more-actions:focus-visible { outline: 2px solid #4338CA; outline-offset: 2px; }
.v2-artifacts-toggle.active { border-color: #C7D2FE; background: #EEF2FF; color: #4338CA; }

/* ── Sidebar ─────────────────────────────────────────────────────────────── */
.v2-sidebar {
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding: 16px 12px;
  background: #ffffff;
  border-right: 1px solid #E5EAF1;
}

.v2-sidebar-head {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 4px 8px 16px;
}

.v2-agent-select {
  width: 100%;
}

.v2-agent-icon {
  width: 16px;
  height: 16px;
}

.v2-btn-new {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  width: 100%;
  padding: 6px 12px;
  border: none;
  border-radius: 6px;
  background: var(--odw-primary);
  color: #fff;
  font-size: 13px;
  cursor: pointer;
  transition: background var(--odw-transition);
}

.v2-btn-new-icon {
  flex-shrink: 0;
}

.v2-btn-new:hover { background: var(--odw-primary-light); }

/* ── Search trigger + recent heading + filter ────────────────────────────── */
.v2-sidebar-toolbar {
  display: flex;
  align-items: center;
  padding: 0 8px 10px;
}

.v2-search-trigger {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  box-sizing: border-box;
  padding: 7px 10px;
  border: 1px solid #dbe3ef;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 13px;
  cursor: pointer;
  transition: border-color var(--odw-transition), background var(--odw-transition), color var(--odw-transition);
}

.v2-search-trigger:hover {
  border-color: #cbd5e1;
  background: #f1f5f9;
  color: #334155;
}

.v2-search-trigger-left {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.v2-search-trigger-icon {
  flex: none;
}

.v2-search-kbd {
  flex: none;
  padding: 1px 5px;
  border: 1px solid #dbe3ef;
  border-radius: 5px;
  background: #ffffff;
  color: #94a3b8;
  font-family: inherit;
  font-size: 11px;
  line-height: 1.4;
}

.v2-session-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 2px 10px 6px;
}

.v2-session-section-title {
  font-size: 12px;
  font-weight: 600;
  color: #64748b;
}

.v2-filter-source {
  width: 100%;
  padding: 5px 8px;
  border: 1px solid #dbe3ef;
  border-radius: 6px;
  background: #fff;
  color: #414d60;
  font: inherit;
}

.v2-filter-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: #8a96a6;
  cursor: pointer;
  transition: border-color var(--odw-transition), color var(--odw-transition), background var(--odw-transition);
}

.v2-filter-btn:hover {
  background: #f1f5f9;
  color: #475569;
}

.v2-filter-btn:hover { border-color: var(--odw-primary); color: var(--odw-primary); }
.v2-filter-btn.active { border-color: var(--odw-primary); color: var(--odw-primary); }

.v2-filter-panel { display: flex; flex-direction: column; gap: 14px; }
.v2-filter-group { display: flex; flex-direction: column; gap: 8px; }
.v2-filter-label { font-size: 12px; font-weight: 600; color: #8C8C8C; }
.v2-filter-radios { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; }
.v2-filter-radios :deep(.el-radio) { margin-right: 0; height: 26px; }
.v2-filter-select { width: 100%; }

.v2-filter-actions { display: flex; justify-content: flex-end; border-top: 1px solid #eef1f5; padding-top: 10px; }

.v2-filter-reset {
  padding: 4px 12px;
  border: 1px solid #dbe3ef;
  border-radius: 6px;
  background: #ffffff;
  color: #606878;
  font-size: 12px;
  cursor: pointer;
  transition: border-color var(--odw-transition), color var(--odw-transition);
}

.v2-filter-reset:hover { border-color: var(--odw-primary); color: var(--odw-primary); }

.v2-session-scroll { flex: 1; min-height: 0; }

.v2-session-list { display: flex; flex-direction: column; gap: 2px; padding: 0 8px 8px; }

.v2-session-item {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border: none;
  border-radius: 8px;
  background: transparent;
  cursor: pointer;
  text-align: left;
  transition: background var(--odw-transition);
}

.v2-session-item:hover { background: #f0f3f8; }
.v2-session-item.active { background: #e8eef8; }
.v2-session-item.is-child {
  padding: 6px 10px 6px 18px;
}
.v2-session-indent {
  flex: none;
  font-size: 12px;
  color: #9aa5b4;
}
.v2-session-agent-tag {
  flex: none;
  max-width: 112px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  padding: 0 6px;
  border-radius: 8px;
  font-size: 11px;
  line-height: 17px;
  background: #e3eafa;
  color: #2f5fc4;
}
.v2-session-item.is-child .v2-session-title {
  font-size: 12.5px;
}
.v2-child-badge,
.v2-direct-badge {
  flex: none;
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 12px;
  background: #e3eafa;
  color: #2f5fc4;
}
.v2-parent-back {
  flex: none;
  font-size: 12px;
  color: #5b6675;
}
.v2-parent-back-btn {
  border: none;
  background: transparent;
  padding: 0;
  color: #2f5fc4;
  font: inherit;
  cursor: pointer;
}
.v2-parent-back-btn:hover { text-decoration: underline; }

.v2-session-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  color: #1F1F1F;
}

.v2-session-meta { flex-shrink: 0; font-size: 11px; color: #8C8C8C; }
.v2-session-origin { flex-shrink: 0; display: inline-flex; align-items: center; gap: 4px; max-width: 40%; }
.v2-session-source-badge {
  flex-shrink: 0;
  padding: 0 5px;
  border-radius: 7px;
  font-size: 10px;
  line-height: 15px;
  color: #526175;
  background: #eef2f7;
}
.v2-session-owner {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: #8C8C8C;
}
.v2-session-dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 5px; vertical-align: middle; }
.v2-session-dot.is-error { background: #F56C6C; }
.v2-session-dot.is-suspended { background: #A0AABF; }
.v2-session-await {
  display: inline-block;
  margin-right: 5px;
  padding: 0 6px;
  border-radius: 8px;
  font-size: 11px;
  line-height: 16px;
  color: #2f7bf0;
  background: #e6f0ff;
  vertical-align: middle;
}
.v2-session-await.is-permission { color: #b9770e; background: #fdf1dd; }

.v2-session-loading {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.v2-session-spinner {
  width: 14px;
  height: 14px;
  color: var(--odw-primary);
  animation: v2-spin 1s linear infinite;
}

.v2-session-spinner-track {
  stroke: rgba(0, 0, 0, 0.05);
}

.v2-session-spinner-head {
  stroke: currentColor;
}

@keyframes v2-spin {
  to { transform: rotate(360deg); }
}

.v2-empty-sessions { padding: 16px 10px; font-size: 13px; color: #8C8C8C; text-align: center; }
.v2-session-more {
  margin-top: 4px;
  padding: 8px 10px;
  border: none;
  border-radius: 6px;
  background: transparent;
  font-size: 12px;
  color: #8C8C8C;
  cursor: pointer;
}
.v2-session-more:hover:not(:disabled) { background: #F5F5F5; color: #595959; }
.v2-session-more:disabled { cursor: default; }

/* ── Main ────────────────────────────────────────────────────────────────── */
.v2-main {
  display: flex;
  flex-direction: column;
  min-height: 0;
  /* A grid item defaults to `min-width: auto`, i.e. min-content, so one long
     shell command in a tool block stretches this column past its track and the
     grid clips the overflow. The old shell never hit it because it rendered
     messages itself inside a width-constrained container; the element passes
     that content straight through. */
  min-width: 0;
  background: #ffffff;
  position: relative;
}

/* The element manages its own internal scrolling, but only inside the box the
   host gives it. Without these it is a `flex: 0 1 auto` item sized by content:
   a long shell command in a tool block widens it past the viewport, and the
   messages grow downward until the composer is pushed off screen. `min-width`
   is the one that stops wide content from expanding a flex item. */
.v2-conversation {
  display: block;
  flex: 1;
  min-height: 0;
  min-width: 0;

  /* The page's own measurements, handed to the element. They were
     `.v2-messages-inner` and `.v2-composer-wrap` before the migration, and
     sharing one pair of values is what keeps the message column and the
     composer aligned with each other. */
  --dac-content-max-width: 1280px;
  --dac-content-padding-inline: clamp(40px, 5%, 64px);
  --dac-content-padding-block: 24px;
  --dac-message-gap: 24px;
}

.v2-main-top-bar {
  position: relative;
  z-index: 11;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 14px 24px 12px;
  border-bottom: 1px solid #eef1f5;
  background: #ffffff;
  flex-shrink: 0;
}

.v2-agent-title {
  flex: 1;
  min-width: 0;
  margin: 0;
  color: #162131;
  font-size: 15px;
  font-weight: 600;
  line-height: 34px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ── Messages ────────────────────────────────────────────────────────────── */
.v2-messages { flex: 1; min-height: 0; }

.v2-messages-inner {
  padding-top: 24px;
  padding-bottom: 180px;
  padding-inline: clamp(40px, 5%, 64px);
  max-width: 1280px;
  margin: 0 auto;
  width: 100%;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  gap: 24px;
}

/* ── Landing (new chat) ──────────────────────────────────────────────────── */
.v2-landing-greeting {
  font-size: 26px;
  font-weight: 600;
  color: #1e293b;
  text-align: center;
  letter-spacing: -0.2px;
  margin-bottom: 24px;
}

.v2-landing-agent-name {
  color: var(--odw-primary);
}

.v2-landing-suggestions-title {
  text-align: center;
  color: #64748b;
  font-size: 13px;
  margin-bottom: 12px;
  margin-top: 0;
}

.v2-landing-suggestions {
  width: 100%;
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 10px;
  margin-bottom: 28px;
}

.v2-suggestion-pill {
  display: inline-flex;
  align-items: center;
  padding: 5px 14px;
  border: 1px solid var(--odw-primary);
  border-radius: 999px;
  background: #ffffff;
  color: var(--odw-primary);
  font-size: 12px;
  font-weight: 500;
  line-height: 1.4;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
  white-space: nowrap;
}

.v2-suggestion-pill:hover:not(:disabled) {
  background: var(--odw-primary);
  color: #ffffff;
  box-shadow: 0 2px 8px rgba(59, 130, 246, 0.25);
}

.v2-suggestion-pill:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.v2-config-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 0 0 24px;
  gap: 8px;
}

.v2-config-empty-title { font-size: 15px; font-weight: 600; color: #334155; }
.v2-config-empty-text { font-size: 13px; color: #8C8C8C; }

/* ── Message rows ────────────────────────────────────────────────────────── */
.v2-msg-row { display: flex; }

.v2-msg-row.is-target-message {
  border-radius: 12px;
  background: rgba(32, 80, 166, 0.06);
  box-shadow: 0 0 0 1px rgba(32, 80, 166, 0.16);
  padding: 8px;
  margin: -8px;
}

.v2-msg-user { justify-content: flex-end; }

.v2-user-shell { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; max-width: 72%; }

.v2-user-bubble {
  padding: 10px 16px;
  border-radius: 16px 16px 4px 16px;
  background: linear-gradient(135deg, var(--odw-primary) 0%, var(--odw-primary-dark) 100%);
  color: #fff;
  font-size: 14px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}

.v2-msg-assistant { justify-content: flex-start; }

.v2-assistant-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  /* Hold a stable max width so the message does not resize when the thinking
     panel or a tool call is expanded/collapsed. width:100% is capped by
     max-width:88%, and the column's children stretch to fill it. */
  width: 100%;
  max-width: 88%;
  min-width: 0;
}

.v2-msg-footer {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 2px 0;
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.16s ease;
}

.v2-msg-row:hover .v2-msg-footer,
.v2-msg-footer:focus-within {
  opacity: 1;
  pointer-events: auto;
}
.v2-msg-time { font-size: 11px; color: #A0AABF; }

/* ── Message tools ───────────────────────────────────────────────────────── */
.v2-message-tool {
  width: 24px;
  height: 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: #A0AABF;
  cursor: pointer;
  transition: background-color 0.16s ease, border-color 0.16s ease, color 0.16s ease;
}

.v2-message-tool svg {
  width: 13px;
  height: 13px;
  stroke-width: 1.8;
}

.v2-message-tool:hover, .v2-message-tool.active {
  border-color: #D9E2F2;
  background: #ffffff;
  color: var(--odw-primary);
}

.v2-message-tool.v2-message-feedback-dislike.active {
  color: #e63946;
}

/* ── Thinking (深度思考) panel ────────────────────────────────────────────── */
.v2-process-panel {
  border: 1px solid #dbe3ef;
  border-radius: 10px;
  overflow: hidden;
  background: #f9fafc;
}

.v2-process-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 10px 14px;
  border: none;
  background: transparent;
  cursor: pointer;
  font-size: 13px;
  color: #334155;
  font-weight: 500;
  text-align: left;
  transition: background var(--odw-transition);
}

.v2-process-summary:hover { background: #eff1f5; }

.v2-process-label {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  font-weight: 600;
}

.v2-badge-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--odw-primary);
  animation: v2-pulse 1.4s ease-in-out infinite;
}

@keyframes v2-pulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.5; transform: scale(0.85); }
}

.v2-process-preview {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: #8C8C8C;
  font-weight: 400;
}

.v2-chevron {
  flex-shrink: 0;
  width: 16px;
  height: 16px;
  color: #8C8C8C;
  transition: transform var(--odw-transition);
}

.v2-chevron.expanded { transform: rotate(180deg); }

.v2-process-content { max-height: min(360px, 50vh); }

.v2-process-thought {
  padding: 12px 16px;
  font-size: 13px;
  line-height: 1.65;
  color: #595959;
}

.v2-process-thought :deep(p) { margin: 0 0 8px; }
.v2-process-thought :deep(p:last-child) { margin: 0; }

/* ── Tool output row ─────────────────────────────────────────────────────── */
.v2-tool-row { border-radius: 10px; overflow: hidden; }

/* ── Text block ──────────────────────────────────────────────────────────── */
.v2-text-block {
  font-size: 14px;
  line-height: 1.65;
  color: #162131;
}

.v2-text-block :deep(p) { margin: 0 0 10px; }
.v2-text-block :deep(p:last-child) { margin: 0; }
.v2-text-block :deep(pre) {
  background: #f3f7fb;
  border-radius: 8px;
  padding: 12px 16px;
  overflow-x: auto;
  font-size: 13px;
}
.v2-text-block :deep(code) {
  font-family: 'JetBrains Mono', 'Fira Code', monospace;
  font-size: 13px;
  padding: 2px 6px;
  border-radius: 6px;
  background: color-mix(in srgb, var(--odw-primary) 8%, transparent);
  color: var(--odw-primary);
}
.v2-text-block :deep(table) { border-collapse: collapse; width: 100%; margin: 10px 0; }
.v2-text-block :deep(th), .v2-text-block :deep(td) { border: 1px solid #dbe3ef; padding: 6px 12px; font-size: 13px; }
.v2-text-block :deep(th) { background: #f4f7fb; font-weight: 600; }

/* ── Error card ──────────────────────────────────────────────────────────── */
.v2-error-card {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 14px;
  border-radius: 8px;
  background: rgba(254, 242, 242, 0.9);
  border: 1px solid rgba(252, 165, 165, 0.5);
  font-size: 13px;
  color: #7f1d1d;
}

.v2-error-label {
  flex-shrink: 0;
  font-weight: 600;
  color: #b91c1c;
}

.v2-error-text {
  flex: 1;
  min-width: 0;
  word-break: break-word;
}

.v2-error-retry {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
  padding: 4px 10px;
  border: 1px solid rgba(252, 165, 165, 0.8);
  border-radius: 7px;
  background: #fff;
  color: #b91c1c;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: background var(--odw-transition), border-color var(--odw-transition);
}

.v2-error-retry:hover:not(:disabled) {
  background: #fef2f2;
  border-color: #f87171;
}

.v2-error-retry:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

/* ── Cursor ──────────────────────────────────────────────────────────────── */
.v2-cursor {
  display: inline-block;
  color: var(--odw-primary);
  font-weight: 700;
  animation: v2-blink 1s step-end infinite;
  margin-left: 2px;
}

@keyframes v2-blink {
  0%, 100% { opacity: 1; }
  50% { opacity: 0; }
}

.v2-readonly-label {
  font-size: 12px;
  color: #526175;
  flex: none;
}

.v2-conversation.is-readonly::part(composer),
.v2-conversation.is-readonly::part(suggestions) {
  display: none;
}

/* ── Composer ────────────────────────────────────────────────────────────── */
.v2-composer-bar {
  position: absolute;
  bottom: 0;
  left: 0;
  width: 100%;
  z-index: 10;
  padding-top: 32px;
  background: linear-gradient(180deg, rgba(255, 255, 255, 0) 0%, rgba(255, 255, 255, 0.85) 30%, #ffffff 50%);
  transition: background 0.3s ease;
  border-top: none;
}

.v2-composer-bar.is-landing {
  top: 0;
  padding-top: 0;
  background: transparent;
  display: flex;
  align-items: center;
  justify-content: center;
}

.v2-composer-wrap {
  max-width: 1280px;
  margin: 0 auto;
  width: 100%;
  box-sizing: border-box;
  padding-block: 10px 12px;
  padding-inline: clamp(40px, 5%, 64px);
  transition: max-width 0.3s ease;
}

/* Keep the landing composer at the same width as the in-conversation composer
   so the input box does not jump wider after the first message is sent. */
.v2-composer-bar.is-landing .v2-composer-wrap {
  max-width: 1280px;
}

.v2-composer {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 6px;
  padding: 12px 14px 10px 16px;
  border: 1px solid #dde2ea;
  border-radius: 16px;
  background: #ffffff;
  transition: border-color var(--odw-transition), box-shadow var(--odw-transition);
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.04);
}

.v2-composer-inline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.v2-composer:focus-within {
  border-color: #b0bbcc;
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.08);
}

.v2-textarea {
  flex: none;
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  border: none;
  outline: none;
  background: transparent;
  resize: none;
  font-size: 14px;
  line-height: 1.55;
  color: #162131;
  font-family: inherit;
  min-height: 22px;
  max-height: 160px;
  overflow-y: auto;
}

.v2-textarea::placeholder { color: #A0AABF; }

.v2-composer-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 6px;
  padding-inline: 4px;
}

.v2-composer-toolbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.v2-perm-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: none;
  background: transparent;
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 12px;
  color: #8a96a6;
  cursor: pointer;
  transition: color var(--odw-transition), background var(--odw-transition);
}
.v2-perm-pill:hover {
  color: #4a5568;
  background: #eef1f5;
}
.v2-perm-pill-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #e6a23c;
}
.v2-perm-pill-dot.bypassPermissions { background: #c0392b; }
.v2-perm-pill-dot.plan { background: #909399; }
.v2-perm-pill-dot.acceptEdits { background: #e6a23c; }
.v2-perm-pill-dot.default { background: #409eff; }
.v2-perm-opt { display: flex; flex-direction: column; line-height: 1.3; padding: 2px 0; }
.v2-perm-opt-label { font-size: 13px; }
.v2-perm-opt-desc { font-size: 11px; color: #909399; }

.v2-composer-hint {
  color: #9aa5b1;
  font-size: 11px;
  line-height: 1.4;
  white-space: nowrap;
}

.v2-composer-toolbar-right {
  display: flex;
  align-items: center;
  gap: 6px;
}

.v2-model-btn {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #8a96a6;
  font-size: 12px;
  cursor: pointer;
  transition: color var(--odw-transition), background var(--odw-transition);
  max-width: 160px;
}

.v2-model-btn:hover { color: #4a5568; background: #eef1f5; }

.v2-model-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.v2-send-btn {
  width: 30px;
  height: 30px;
  border: none;
  border-radius: 8px;
  background: #e8eaed;
  color: #606878;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: background var(--odw-transition), color var(--odw-transition), transform var(--odw-transition);
}

.v2-send-btn:not(:disabled):not(.v2-cancel-btn) {
  background: linear-gradient(135deg, var(--odw-primary) 0%, var(--odw-primary-dark) 100%);
  color: #fff;
}

.v2-send-btn:disabled { opacity: 0.4; cursor: default; }
.v2-send-btn:not(:disabled):hover { transform: scale(1.06); }
.v2-send-btn:active { transform: scale(0.94); }

.v2-cancel-btn {
  background: linear-gradient(135deg, #7f1d1d 0%, #b91c1c 100%) !important;
  color: #fff !important;
}

/* ── Typing indicator ────────────────────────────────────────────────────── */
.v2-typing-indicator {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 8px 2px;
}

.v2-typing-indicator span {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--odw-primary);
  opacity: 0.35;
  animation: v2-typing 1.2s ease-in-out infinite;
}

.v2-typing-indicator span:nth-child(2) { animation-delay: 0.2s; }
.v2-typing-indicator span:nth-child(3) { animation-delay: 0.4s; }

/* Trailing variant sits below already-rendered content; a touch of top spacing
   separates it from the preceding block. */
.v2-typing-indicator-trailing { padding-top: 4px; }

@keyframes v2-typing {
  0%, 60%, 100% { transform: translateY(0); opacity: 0.35; }
  30% { transform: translateY(-5px); opacity: 1; }
}

/* ── Responsive ──────────────────────────────────────────────────────────── */
@media (max-width: 960px) {
  .v2-workbench { grid-template-columns: 1fr; }
  .v2-sidebar { display: none; }
}

@media (max-width: 640px) {
  .v2-agent-welcome {
    padding: 28px 16px;
    border-radius: 14px;
  }
  .v2-agent-welcome-logo-wrap {
    width: 72px;
    height: 72px;
    margin-bottom: 24px;
    border-radius: 20px;
  }
  .v2-agent-welcome-logo { width: 44px; height: 44px; }
  .v2-agent-welcome p { margin-block: 14px 28px; font-size: 15px; }
  .v2-main-top-bar { padding-inline: 16px; }
  .v2-messages-inner { padding-top: 16px; padding-bottom: 160px; padding-inline: 16px; }
  .v2-composer-wrap { padding-block: 10px 14px; padding-inline: 16px; }
  .v2-user-shell { max-width: 90%; }
  .v2-assistant-body { max-width: 100%; }
  .v2-landing-greeting { font-size: 18px; }
  .v2-landing-suggestions { grid-template-columns: 1fr; }
}
</style>
