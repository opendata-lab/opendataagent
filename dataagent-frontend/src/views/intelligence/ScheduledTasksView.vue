<template>
  <section class="schedules-page">
    <header class="schedules-header">
      <div>
        <h1 class="schedules-title">定时任务</h1>
        <p class="schedules-subtitle">管理我创建的定时任务并在收件箱查看最新执行结果；新建任务请在对话页点击顶部「定时」。</p>
      </div>
      <el-button :loading="loading" @click="loadAll">刷新</el-button>
    </header>

    <div class="schedules-grid">
      <div class="schedules-panel">
        <div class="schedules-panel__head">
          <h2>我的定时任务</h2>
          <span class="schedules-count">{{ schedules.length }}</span>
        </div>
        <div v-if="!loading && !schedules.length" class="schedules-empty" data-testid="schedules-empty">
          暂无定时任务。可在 Chat 页面打开任意会话，点击顶部「定时」按钮创建。
        </div>
        <ul v-else class="schedule-list" data-testid="schedule-list">
          <li
            v-for="item in schedules"
            :key="item.schedule_id"
            class="schedule-card"
            :class="{ 'is-selected': selectedScheduleId === item.schedule_id, 'is-disabled': !item.enabled }"
            :data-testid="`schedule-item-${item.schedule_id}`"
          >
            <div class="schedule-card__top">
              <div class="schedule-card__title-wrap">
                <span class="schedule-card__name">{{ item.name }}</span>
                <el-tag size="small" effect="plain">{{ RUN_MODE_LABELS[item.run_mode] || RUN_MODE_LABELS.current_topic }}</el-tag>
                <el-tag v-if="item.last_run_status" size="small" :type="scheduleStatusMeta(item.last_run_status).type">
                  {{ scheduleStatusMeta(item.last_run_status).label }}
                </el-tag>
                <span v-else class="schedule-never-run">尚未执行</span>
              </div>
              <el-switch
                :model-value="item.enabled"
                :loading="togglingId === item.schedule_id"
                :data-testid="`schedule-toggle-${item.schedule_id}`"
                aria-label="启停定时任务"
                @change="(val) => handleToggle(item, val)"
              />
            </div>
            <div class="schedule-card__meta">
              <button type="button" class="schedule-topic-link" @click="openConversation(item.topic_id, item.agent_id)">
                {{ item.topic_title || item.topic_id }}
              </button>
              <span v-if="item.agent?.name" class="schedule-meta-sep">· {{ item.agent.name }}</span>
            </div>
            <div class="schedule-card__timing">
              <span>{{ describeCron(item.cron_expr) }}（{{ item.timezone }}）</span>
              <span v-if="item.enabled && item.next_run_at">下次：{{ formatShortDateTime(item.next_run_at) }}</span>
              <span v-else-if="!item.enabled">已暂停</span>
            </div>
            <div v-if="item.last_error_message" class="schedule-card__error" :title="item.last_error_message">{{ item.last_error_message }}</div>
            <div class="schedule-card__actions">
              <el-button link size="small" @click="toggleFilterSchedule(item.schedule_id)">
                {{ selectedScheduleId === item.schedule_id ? '查看全部记录' : '只看此任务记录' }}
              </el-button>
              <el-button link size="small" type="primary" :data-testid="`schedule-edit-${item.schedule_id}`" @click="openEdit(item)">编辑</el-button>
              <el-button link size="small" type="danger" :data-testid="`schedule-delete-${item.schedule_id}`" @click="handleDelete(item)">删除</el-button>
            </div>
          </li>
        </ul>
      </div>

      <div class="schedules-panel">
        <div class="schedules-panel__head">
          <h2>最近执行</h2>
          <span v-if="unreadCount" class="schedules-unread-pill" data-testid="runs-unread-count">未读 {{ unreadCount }}</span>
          <el-button v-if="selectedScheduleId" link size="small" class="schedules-clear-filter" @click="toggleFilterSchedule('')">清除筛选</el-button>
        </div>
        <div v-if="!loading && !logs.length" class="schedules-empty" data-testid="runs-empty">暂无执行记录。</div>
        <ul v-else class="run-list" data-testid="run-list">
          <li
            v-for="run in logs"
            :key="run.schedule_log_id"
            class="run-item"
            :class="{ 'is-unread': !run.is_read }"
            :data-testid="`run-item-${run.schedule_log_id}`"
            :data-unread="String(!run.is_read)"
            @click="handleOpenRun(run)"
          >
            <div class="run-item__top">
              <span v-if="!run.is_read" class="run-unread-dot" aria-label="未读" />
              <span class="run-item__title">{{ run.schedule_name || run.schedule_id }}</span>
              <el-tag size="small" :type="scheduleStatusMeta(run.status).type">{{ scheduleStatusMeta(run.status).label }}</el-tag>
              <span class="run-item__time">{{ formatShortDateTime(run.started_at || run.created_at) }}</span>
            </div>
            <div class="run-item__meta">
              <span>{{ RUN_MODE_LABELS[run.run_mode] || RUN_MODE_LABELS.current_topic }}</span>
              <span v-if="run.topic_title">· {{ run.topic_title }}</span>
              <span v-if="run.agent?.name">· {{ run.agent.name }}</span>
            </div>
            <div v-if="run.error_message" class="run-item__error">{{ run.error_message }}</div>
          </li>
        </ul>
      </div>
    </div>

    <ScheduleFormDialog
      v-if="editDialogOpen"
      v-model="editDialogOpen"
      :schedule="editingSchedule"
      :default-timezone="systemTimezone"
      :schedule-api="scheduleApi"
      @saved="loadAll"
    />
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { createNl2SqlApiClient, DATAAGENT_CLIENT_HEADERS } from '@/api/nl2sql'
import { conversationLocation } from '@/router/agentContext'
import { setUnreadScheduleCount } from '@/composables/scheduleCounts'
import { formatShortDateTime } from '@/utils/time'
import { RUN_MODE_LABELS, describeCron, scheduleStatusMeta } from '@/utils/scheduleCron'
import ScheduleFormDialog from './ScheduleFormDialog.vue'

const router = useRouter()
const { scheduleApi, runtimeApi } = createNl2SqlApiClient({ defaultHeaders: DATAAGENT_CLIENT_HEADERS })

const loading = ref(false)
const schedules = ref([])
const logs = ref([])
const unreadCount = ref(0)
const selectedScheduleId = ref('')
const togglingId = ref('')
const editDialogOpen = ref(false)
const editingSchedule = ref(null)
const systemTimezone = ref('Asia/Shanghai')

async function loadSchedules() {
  const res = await scheduleApi.query({ page: 1, page_size: 100 })
  schedules.value = Array.isArray(res?.list) ? res.list : []
}

async function loadLogs() {
  const payload = selectedScheduleId.value ? { page: 1, page_size: 50, schedule_id: selectedScheduleId.value } : { page: 1, page_size: 50 }
  const res = await scheduleApi.recentLogs(payload)
  logs.value = Array.isArray(res?.list) ? res.list : []
  unreadCount.value = Number(res?.unread_count || 0)
  if (!selectedScheduleId.value) setUnreadScheduleCount(unreadCount.value)
}

async function loadAll() {
  loading.value = true
  try { await Promise.all([loadSchedules(), loadLogs()]) } catch (error) { ElMessage.error(error?.message || '加载定时任务失败') } finally { loading.value = false }
}

async function handleToggle(item, nextEnabled) {
  togglingId.value = item.schedule_id
  try {
    const updated = await scheduleApi.update(item.schedule_id, {
      topic_id: item.topic_id, name: item.name, message_type: item.message_type || 'text',
      message_content: item.message_content, cron_expr: item.cron_expr, timezone: item.timezone,
      run_mode: item.run_mode || 'current_topic', enabled: Boolean(nextEnabled)
    })
    schedules.value = schedules.value.map((s) => (s.schedule_id === item.schedule_id ? updated : s))
    ElMessage.success(nextEnabled ? '已启用定时任务' : '已暂停定时任务')
  } catch (error) {
    ElMessage.error(error?.response?.data?.detail || error?.message || '更新状态失败')
  } finally {
    togglingId.value = ''
  }
}

function openEdit(item) { editingSchedule.value = item; editDialogOpen.value = true }

async function handleDelete(item) {
  try {
    await ElMessageBox.confirm(`确认删除定时任务「${item.name}」吗？相关执行记录也会一并移除。`, '删除定时任务', { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' })
  } catch { return }
  try {
    await scheduleApi.remove(item.schedule_id)
    if (selectedScheduleId.value === item.schedule_id) selectedScheduleId.value = ''
    ElMessage.success('已删除定时任务')
    await loadAll()
  } catch (error) { ElMessage.error(error?.message || '删除定时任务失败') }
}

async function toggleFilterSchedule(scheduleId) {
  selectedScheduleId.value = selectedScheduleId.value === scheduleId ? '' : scheduleId
  try { await loadLogs() } catch (error) { ElMessage.error(error?.message || '加载执行记录失败') }
}

const openConversation = (topicId, agentId) => { if (topicId) router.push(conversationLocation({ agent_id: agentId || undefined, topic_id: topicId })) }

async function handleOpenRun(run) {
  if (!run.is_read) {
    try {
      const updated = await scheduleApi.markLogRead(run.schedule_log_id)
      run.is_read = true
      run.read_at = updated?.read_at || new Date().toISOString()
      unreadCount.value = Math.max(0, unreadCount.value - 1)
      if (!selectedScheduleId.value) setUnreadScheduleCount(unreadCount.value)
    } catch { /* navigate even if marking read fails transiently */ }
  }
  openConversation(run.topic_id, run.agent_id)
}

onMounted(async () => {
  runtimeApi.getConfig().then((cfg) => { if (cfg?.timezone) systemTimezone.value = String(cfg.timezone) }).catch(() => {})
  await loadAll()
})
</script>

<style scoped>
.schedules-page { max-width: 1240px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
.schedules-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.schedules-title { margin: 0; font-size: 20px; font-weight: 600; color: #0f172a; }
.schedules-subtitle { margin: 4px 0 0; font-size: 13px; color: #64748b; }
.schedules-grid { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr); gap: 16px; align-items: start; }
.schedules-panel { background: #fff; border: 1px solid #dbe3ef; border-radius: 10px; padding: 16px; }
.schedules-panel__head { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
.schedules-panel__head h2 { margin: 0; font-size: 15px; font-weight: 600; color: #1e293b; }
.schedules-count { font-size: 12px; color: #64748b; background: #f1f5f9; border-radius: 999px; padding: 1px 8px; }
.schedules-unread-pill { font-size: 12px; color: #1d4ed8; background: #dbeafe; border-radius: 999px; padding: 1px 8px; font-weight: 500; }
.schedules-clear-filter { margin-left: auto; }
.schedules-empty { padding: 28px 12px; text-align: center; color: #64748b; font-size: 13px; }
.schedule-list, .run-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.schedule-card { border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; display: flex; flex-direction: column; gap: 6px; }
.schedule-card.is-selected { border-color: #3b82f6; background: #f8fbff; }
.schedule-card.is-disabled { opacity: 0.72; }
.schedule-card__top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.schedule-card__title-wrap { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.schedule-card__name { font-size: 14px; font-weight: 600; color: #0f172a; }
.schedule-never-run { font-size: 12px; color: #94a3b8; }
.schedule-card__meta, .schedule-card__timing { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 12px; color: #475569; }
.schedule-topic-link { border: none; background: transparent; padding: 0; color: #2563eb; cursor: pointer; font-size: 12px; }
.schedule-topic-link:hover { text-decoration: underline; }
.schedule-meta-sep { color: #64748b; }
.schedule-card__error, .run-item__error { font-size: 12px; color: #b91c1c; background: #fef2f2; border-radius: 4px; padding: 4px 8px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.schedule-card__actions { display: flex; align-items: center; gap: 8px; margin-top: 2px; }
.run-item { border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 12px; cursor: pointer; display: flex; flex-direction: column; gap: 4px; }
.run-item:hover { border-color: #93c5fd; background: #f8fafc; }
.run-item.is-unread { background: #eff6ff; border-color: #bfdbfe; }
.run-item__top { display: flex; align-items: center; gap: 6px; }
.run-unread-dot { width: 8px; height: 8px; border-radius: 50%; background: #2563eb; flex-shrink: 0; }
.run-item__title { font-size: 13px; font-weight: 600; color: #0f172a; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.run-item__time { margin-left: auto; font-size: 12px; color: #64748b; flex-shrink: 0; }
.run-item__meta { font-size: 12px; color: #475569; display: flex; gap: 6px; flex-wrap: wrap; }
@media (max-width: 960px) { .schedules-grid { grid-template-columns: 1fr; } }
</style>
