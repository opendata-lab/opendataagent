<template>
  <div class="admin-topics">
    <div class="admin-topics__header">
      <div>
        <div class="admin-topics__title">会话记录</div>
        <div class="admin-topics__subtitle">按助手、来源和用户筛选全部会话，点击只读查看完整对话</div>
      </div>
      <div class="admin-topics__filters">
        <el-select
          v-model="filters.agentId"
          clearable
          placeholder="全部助手"
          class="admin-topics__select"
          data-testid="admin-topics-agent"
        >
          <el-option v-for="agent in agents" :key="agent.agent_id" :label="agent.name" :value="agent.agent_id" />
        </el-select>
        <el-select
          v-model="filters.source"
          placeholder="全部来源"
          class="admin-topics__select-sm"
          data-testid="admin-topics-source"
        >
          <el-option label="全部来源" value="" />
          <el-option label="平台" value="web" />
          <el-option label="Widget" value="widget" />
          <el-option label="MCP" value="remote" />
        </el-select>
        <el-select
          v-model="filters.userId"
          clearable
          filterable
          remote
          reserve-keyword
          :remote-method="fetchUsers"
          :loading="usersLoading"
          placeholder="全部用户"
          class="admin-topics__select"
          data-testid="admin-topics-user"
          @visible-change="(v) => v && fetchUsers('')"
        >
          <el-option v-for="u in userOptions" :key="u.value" :label="u.label" :value="u.value" />
        </el-select>
      </div>
    </div>

    <div class="admin-topics__body">
      <aside class="admin-topics__list-pane">
        <div v-if="loading && !topics.length" class="admin-topics__empty">加载中…</div>
        <div v-else-if="!topics.length" class="admin-topics__empty">暂无会话记录</div>
        <div v-else class="admin-topics__list">
          <button
            v-for="topic in topics"
            :key="topic.topic_id"
            type="button"
            class="admin-topics__row"
            :class="{ active: topic.topic_id === activeTopicId }"
            :data-testid="`admin-topic-${topic.topic_id}`"
            @click="selectTopic(topic.topic_id)"
          >
            <div class="admin-topics__row-top">
              <span class="admin-topics__row-title" :title="topic.title">{{ topic.title || '新话题' }}</span>
              <span class="admin-topics__row-time">{{ formatTime(topic.updated_at || topic.created_at) }}</span>
            </div>
            <div class="admin-topics__row-meta">
              <span class="admin-topics__tag">{{ agentLabel(topic) }}</span>
              <span class="admin-topics__badge">{{ TOPIC_SOURCE_LABELS[topic.source] || '平台' }}</span>
              <span class="admin-topics__owner">{{ ownerLabel(topic) }}</span>
            </div>
          </button>
          <button
            v-if="hasMore"
            type="button"
            class="admin-topics__more"
            data-testid="admin-topics-more"
            :disabled="loadingMore"
            @click="loadMore"
          >
            {{ loadingMore ? '加载中…' : `加载更多（${topics.length} / ${total}）` }}
          </button>
        </div>
      </aside>

      <section class="admin-topics__detail-pane">
        <div v-if="!activeTopicId" class="admin-topics__placeholder">请选择左侧会话查看只读详情</div>
        <template v-else>
          <div class="admin-topics__detail-head">
            <span class="admin-topics__tag">{{ agentLabel(activeTopic) }}</span>
            <strong class="admin-topics__detail-title">{{ activeTopic?.title || activeTopicId }}</strong>
            <span class="admin-topics__detail-owner" data-testid="admin-topic-readonly">
              {{ ownerLabel(activeTopic) }} · 只读
            </span>
          </div>
          <dataagent-conversation
            ref="conversationRef"
            class="admin-topics__conversation conversation-surface"
            :endpoint="activeTopicId"
            :disabled="true"
            :transportFactory.prop="auditTransportFactory"
            @dataagent-ready="handleReady"
          >
            <span slot="empty">暂无消息</span>
          </dataagent-conversation>
        </template>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { dataagentApi } from '@/api/dataagent'
import { createNl2SqlAuditTransport } from '@/views/intelligence/nl2sqlTransport'
import { normalizeTopic, TOPIC_SOURCE_LABELS } from '@/views/intelligence/topicHelpers'
import { formatRelativeTime } from '@/utils/time'

const PAGE_SIZE = 20
const route = useRoute()
const router = useRouter()

const agents = ref([])
const topics = ref([])
const total = ref(0)
const page = ref(1)
const loading = ref(false)
const loadingMore = ref(false)
const userOptions = ref([])
const usersLoading = ref(false)
const filters = reactive({ agentId: '', source: '', userId: '' })

const activeTopicId = ref('')
const activeTopicDetail = ref(null)
const pendingMessageId = ref('')
const conversationRef = ref(null)

let listSeq = 0
const hasMore = computed(() => topics.value.length < total.value)
const activeTopic = computed(() => (
  topics.value.find((t) => t.topic_id === activeTopicId.value) || activeTopicDetail.value
))

const formatTime = (value) => formatRelativeTime(value)
const agentLabel = (topic) => {
  if (!topic) return '—'
  return topic.agent?.name || agents.value.find((a) => a.agent_id === topic.agent_id)?.name || topic.agent_id || '默认助手'
}
const ownerLabel = (topic) => {
  if (!topic) return '系统'
  return topic.user_display_name || topic.username || topic.auth_display_name
    || (topic.user_id != null ? `#${topic.user_id}` : '')
    || topic.auth_user_id || topic.external_user_id
    || (topic.visitor_id ? `访客 ${String(topic.visitor_id).slice(0, 8)}` : '系统')
}

function normalizeQuery(value) {
  const first = Array.isArray(value) ? value[0] : value
  return String(first || '').trim()
}

function queryParams(targetPage) {
  const params = { page: targetPage, page_size: PAGE_SIZE, source: filters.source }
  if (filters.agentId) params.agent_id = filters.agentId
  if (filters.userId) params.user_id = Number(filters.userId)
  return params
}

async function loadAgents() {
  try {
    const data = await dataagentApi.listAgentProfiles()
    const list = Array.isArray(data) ? data : (data?.items || data?.list || [])
    agents.value = list.filter((a) => a?.agent_id)
  } catch {
    agents.value = []
  }
}

async function fetchUsers(keyword = '') {
  usersLoading.value = true
  try {
    const data = await dataagentApi.listUsers({ keyword: String(keyword || '').trim(), page: 1, page_size: 100 })
    userOptions.value = (Array.isArray(data?.items) ? data.items : []).map((row) => ({
      value: String(row.id),
      label: row.display_name && row.display_name !== row.username ? `${row.display_name}（${row.username}）` : row.username,
    }))
  } catch {
    userOptions.value = []
  } finally {
    usersLoading.value = false
  }
}

async function loadTopics() {
  const seq = ++listSeq
  loading.value = true
  loadingMore.value = false
  try {
    const data = await dataagentApi.listAdminTopics(queryParams(1))
    if (seq !== listSeq) return
    page.value = 1
    total.value = Number(data?.total || 0)
    topics.value = (Array.isArray(data?.items) ? data.items : []).map(normalizeTopic).filter((t) => t.topic_id)
  } catch (error) {
    if (seq !== listSeq) return
    topics.value = []
    if (!error?.__odwNotified) ElMessage.error(error?.message || '加载会话记录失败')
  } finally {
    if (seq === listSeq) loading.value = false
  }
}

async function loadMore() {
  if (!hasMore.value || loadingMore.value) return
  const seq = listSeq
  const nextPage = page.value + 1
  loadingMore.value = true
  try {
    const data = await dataagentApi.listAdminTopics(queryParams(nextPage))
    if (seq !== listSeq) return
    page.value = nextPage
    total.value = Number(data?.total || 0)
    const known = new Set(topics.value.map((t) => t.topic_id))
    const incoming = (Array.isArray(data?.items) ? data.items : []).map(normalizeTopic)
      .filter((t) => t.topic_id && !known.has(t.topic_id))
    topics.value = [...topics.value, ...incoming]
  } catch {
    // non-fatal
  } finally {
    if (seq === listSeq) loadingMore.value = false
  }
}

async function openTopicById(topicId, messageId = '') {
  const normalizedId = normalizeQuery(topicId)
  if (!normalizedId) return
  pendingMessageId.value = normalizeQuery(messageId)
  activeTopicId.value = normalizedId
  const existing = topics.value.find((t) => t.topic_id === normalizedId)
  if (existing) {
    activeTopicDetail.value = existing
    return
  }
  try {
    const fetched = await dataagentApi.getAdminTopic(normalizedId)
    if (activeTopicId.value === normalizedId && fetched?.topic_id) {
      activeTopicDetail.value = normalizeTopic(fetched)
    }
  } catch (error) {
    if (activeTopicId.value === normalizedId && !error?.__odwNotified) {
      ElMessage.warning('无法加载该会话详情')
    }
  }
}

async function selectTopic(topicId) {
  await openTopicById(topicId)
  const nav = router.replace({ path: route.path || '/settings/topics', query: { topic_id: topicId } })
  if (nav?.catch) nav.catch(() => {})
}

function auditTransportFactory(topicId) {
  return createNl2SqlAuditTransport(dataagentApi, topicId)
}

async function handleReady() {
  const msgId = pendingMessageId.value
  if (!msgId) return
  pendingMessageId.value = ''
  await nextTick()
  await conversationRef.value?.focusMessage?.(msgId)
}

watch(() => [filters.agentId, filters.source, filters.userId], () => {
  void loadTopics()
})

watch(() => [route.query.topic_id, route.query.message_id], ([tid, mid]) => {
  const normalizedId = normalizeQuery(tid)
  if (normalizedId) void openTopicById(normalizedId, mid)
})

onMounted(async () => {
  await Promise.all([loadAgents(), loadTopics()])
  const linkedId = normalizeQuery(route.query.topic_id)
  if (linkedId) await openTopicById(linkedId, route.query.message_id)
})
</script>

<style scoped>
.admin-topics { display: flex; flex-direction: column; gap: 14px; height: calc(100vh - 48px); min-height: 480px; }
.admin-topics__header { display: flex; justify-content: space-between; align-items: flex-end; gap: 12px; flex-wrap: wrap; }
.admin-topics__title { font-size: 18px; font-weight: 600; color: #0f172a; }
.admin-topics__subtitle { color: #64748b; font-size: 13px; margin-top: 4px; }
.admin-topics__filters { display: flex; gap: 8px; flex-wrap: wrap; }
.admin-topics__select { width: 180px; }
.admin-topics__select-sm { width: 120px; }
.admin-topics__body {
  flex: 1; min-height: 0; display: grid; grid-template-columns: 320px minmax(0, 1fr);
  border: 1px solid #dbe3ef; border-radius: 12px; background: #ffffff; overflow: hidden;
}
.admin-topics__list-pane { border-right: 1px solid #eef2f6; overflow-y: auto; padding: 8px; }
.admin-topics__list { display: flex; flex-direction: column; gap: 4px; }
.admin-topics__row {
  width: 100%; border: none; border-radius: 8px; padding: 9px 10px; background: transparent;
  text-align: left; cursor: pointer; display: flex; flex-direction: column; gap: 4px;
}
.admin-topics__row:hover { background: #f1f5f9; }
.admin-topics__row.active { background: #e8eef8; }
.admin-topics__row-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.admin-topics__row-title { flex: 1; min-width: 0; font-size: 13px; font-weight: 500; color: #0f172a; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.admin-topics__row-time { flex: none; font-size: 11px; color: #94a3b8; }
.admin-topics__row-meta { display: flex; align-items: center; gap: 6px; font-size: 11px; color: #64748b; }
.admin-topics__tag { padding: 1px 6px; border-radius: 8px; background: #e3eafa; color: #2f5fc4; font-size: 11px; }
.admin-topics__badge { padding: 1px 5px; border-radius: 6px; background: #eef2f7; color: #526175; font-size: 10px; }
.admin-topics__owner { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.admin-topics__more { margin-top: 6px; padding: 7px; border: 1px solid #dbe3ef; border-radius: 6px; background: #fff; color: #475569; font-size: 12px; cursor: pointer; }
.admin-topics__empty, .admin-topics__placeholder { padding: 36px 16px; text-align: center; color: #94a3b8; font-size: 13px; }
.admin-topics__detail-pane { display: flex; flex-direction: column; min-height: 0; min-width: 0; }
.admin-topics__detail-head { display: flex; align-items: center; gap: 10px; padding: 12px 18px; border-bottom: 1px solid #eef2f6; }
.admin-topics__detail-title { flex: 1; min-width: 0; font-size: 14px; color: #0f172a; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.admin-topics__detail-owner { flex: none; font-size: 12px; color: #64748b; }
.admin-topics__conversation { flex: 1; min-height: 0; min-width: 0; display: block; --dac-content-padding-inline: 24px; }
.admin-topics__conversation::part(composer),
.admin-topics__conversation::part(suggestions) { display: none; }
</style>
