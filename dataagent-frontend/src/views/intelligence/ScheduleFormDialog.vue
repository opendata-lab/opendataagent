<template>
  <el-dialog v-model="open" :title="isEdit ? '编辑定时任务' : '创建定时任务'" width="min(560px, calc(100vw - 32px))" append-to-body>
    <el-form label-position="top" @submit.prevent="handleSubmit">
      <div class="schedule-topic-banner" data-testid="schedule-topic-banner">
        <span class="schedule-topic-banner__label">所属会话</span>
        <span class="schedule-topic-banner__value">{{ topicDisplayLabel }}</span>
        <span v-if="agentDisplayName" class="schedule-topic-banner__agent">{{ agentDisplayName }}</span>
      </div>
      <el-form-item label="任务名称" required>
        <el-input v-model="form.name" data-testid="schedule-name-input" placeholder="例如：每日核心指标晨报" maxlength="120" />
      </el-form-item>
      <el-form-item label="发送消息" required>
        <el-input v-model="form.message" data-testid="schedule-message-input" type="textarea" :rows="3" placeholder="到点后将自动发送给智能体的消息内容" />
      </el-form-item>
      <el-form-item label="执行周期" required>
        <div class="schedule-preset-bar">
          <el-radio-group v-model="form.presetKind" size="small" data-testid="schedule-preset-kind">
            <el-radio-button label="daily">每天</el-radio-button>
            <el-radio-button label="weekly">每周</el-radio-button>
            <el-radio-button label="monthly">每月</el-radio-button>
            <el-radio-button label="cron">高级 Cron</el-radio-button>
          </el-radio-group>
        </div>
        <div v-if="form.presetKind !== 'cron'" class="schedule-preset-controls">
          <el-select v-if="form.presetKind === 'weekly'" v-model="form.weekday" data-testid="schedule-weekday-select" class="schedule-preset-select">
            <el-option v-for="opt in WEEKDAY_OPTIONS" :key="opt.value" :label="opt.label" :value="opt.value" />
          </el-select>
          <el-select v-else-if="form.presetKind === 'monthly'" v-model="form.monthDay" data-testid="schedule-monthday-select" class="schedule-preset-select">
            <el-option v-for="day in 31" :key="day" :label="`每月 ${day} 日`" :value="day" />
          </el-select>
          <input v-model="form.time" type="time" class="schedule-time-input" data-testid="schedule-time-input" aria-label="执行时间">
          <span class="schedule-cron-preview" data-testid="schedule-cron-preview">Cron: {{ effectiveCron }}</span>
        </div>
        <el-input v-else v-model="form.customCron" data-testid="schedule-custom-cron-input" placeholder="5 段 cron 表达式，如 0 9 * * 1-5" spellcheck="false" />
      </el-form-item>
      <div class="schedule-row-split">
        <el-form-item label="时区" class="schedule-row-item">
          <el-select v-model="form.timezone" filterable allow-create default-first-option data-testid="schedule-timezone-select">
            <el-option v-for="tz in timezoneOptions" :key="tz" :label="tz" :value="tz" />
          </el-select>
        </el-form-item>
        <el-form-item label="状态" class="schedule-row-item is-narrow">
          <el-switch v-model="form.enabled" active-text="启用" inactive-text="暂停" />
        </el-form-item>
      </div>
      <el-form-item label="执行模式" required>
        <el-radio-group v-model="form.runMode" class="schedule-mode-group" data-testid="schedule-run-mode">
          <el-radio label="current_topic" border>
            <span class="schedule-mode-title">回到当前会话</span>
            <span class="schedule-mode-desc">每次追加到原会话，保留历史上下文</span>
          </el-radio>
          <el-radio label="new_topic" border>
            <span class="schedule-mode-title">每次新开会话</span>
            <span class="schedule-mode-desc">每次为同智能体新建独立会话</span>
          </el-radio>
        </el-radio-group>
      </el-form-item>
      <div v-if="errorText" role="alert" class="schedule-form-error">{{ errorText }}</div>
    </el-form>
    <template #footer>
      <el-button @click="open = false">取消</el-button>
      <el-button type="primary" :loading="saving" data-testid="schedule-submit-btn" @click="handleSubmit">
        {{ isEdit ? '保存修改' : '创建定时任务' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { createNl2SqlApiClient, DATAAGENT_CLIENT_HEADERS } from '@/api/nl2sql'
import { COMMON_TIMEZONES, WEEKDAY_OPTIONS, buildCronFromPreset, extractScheduleMessageText, parseCronToPreset } from '@/utils/scheduleCron'

const props = defineProps({
  topic: { type: Object, default: null },
  schedule: { type: Object, default: null },
  defaultTimezone: { type: String, default: 'Asia/Shanghai' },
  scheduleApi: { type: Object, default: null }
})
const emit = defineEmits(['saved'])
const open = defineModel({ type: Boolean, required: true })

const defaultApi = createNl2SqlApiClient({ defaultHeaders: DATAAGENT_CLIENT_HEADERS }).scheduleApi
const api = computed(() => props.scheduleApi || defaultApi)
const isEdit = computed(() => Boolean(props.schedule?.schedule_id))
const saving = ref(false)
const errorText = ref('')

const form = reactive({
  topicId: '', name: '', message: '', presetKind: 'daily', time: '09:00',
  weekday: 1, monthDay: 1, customCron: '0 9 * * *', timezone: 'Asia/Shanghai', runMode: 'current_topic', enabled: true
})

const topicDisplayLabel = computed(() => isEdit.value ? (props.schedule?.topic_title || props.schedule?.topic_id || '当前会话') : (props.topic?.title || props.topic?.topic_id || '当前会话'))
const agentDisplayName = computed(() => isEdit.value ? (props.schedule?.agent?.name || '') : (props.topic?.agent_name || props.topic?.agent?.name || ''))
const timezoneOptions = computed(() => {
  const list = [...COMMON_TIMEZONES]
  for (const tz of [props.defaultTimezone, form.timezone]) {
    const clean = String(tz || '').trim()
    if (clean && !list.includes(clean)) list.unshift(clean)
  }
  return list
})
const effectiveCron = computed(() => buildCronFromPreset({ kind: form.presetKind, time: form.time, weekday: form.weekday, monthDay: form.monthDay, customCron: form.customCron }))

function syncFormFromProps() {
  errorText.value = ''
  if (props.schedule?.schedule_id) {
    const parsed = parseCronToPreset(props.schedule.cron_expr)
    Object.assign(form, {
      topicId: String(props.schedule.topic_id || ''), name: String(props.schedule.name || ''),
      message: extractScheduleMessageText(props.schedule.message_content),
      presetKind: parsed.kind, time: parsed.time, weekday: parsed.weekday, monthDay: parsed.monthDay, customCron: parsed.customCron,
      timezone: String(props.schedule.timezone || props.defaultTimezone || 'Asia/Shanghai'),
      runMode: props.schedule.run_mode === 'new_topic' ? 'new_topic' : 'current_topic',
      enabled: props.schedule.enabled !== false
    })
    return
  }
  Object.assign(form, {
    topicId: String(props.topic?.topic_id || ''), name: String(props.topic?.title || '').trim(), message: '',
    presetKind: 'daily', time: '09:00', weekday: 1, monthDay: 1, customCron: '0 9 * * *',
    timezone: String(props.defaultTimezone || 'Asia/Shanghai'), runMode: 'current_topic', enabled: true
  })
}

watch(() => [open.value, props.schedule, props.topic, props.defaultTimezone], ([isOpen]) => { if (isOpen) syncFormFromProps() }, { immediate: true })

async function handleSubmit() {
  errorText.value = ''
  const name = form.name.trim(); const message = form.message.trim(); const cronExpr = effectiveCron.value.trim()
  if (!form.topicId) { errorText.value = '缺少关联会话，无法保存定时任务'; return }
  if (!name) { errorText.value = '请输入任务名称'; return }
  if (!message) { errorText.value = '请输入要发送的消息内容'; return }
  if (cronExpr.split(/\s+/).length !== 5) { errorText.value = '请输入有效的 5 段 Cron 表达式'; return }

  saving.value = true
  try {
    const payload = {
      topic_id: form.topicId, name, message_type: 'text', message_content: message, cron_expr: cronExpr,
      timezone: form.timezone.trim() || props.defaultTimezone || 'Asia/Shanghai', run_mode: form.runMode, enabled: form.enabled
    }
    const saved = isEdit.value ? await api.value.update(props.schedule.schedule_id, payload) : await api.value.create(payload)
    ElMessage.success(isEdit.value ? '定时任务已更新' : '定时任务已创建')
    emit('saved', saved)
    open.value = false
  } catch (error) {
    errorText.value = error?.response?.data?.detail || error?.message || '保存定时任务失败'
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.schedule-topic-banner { display: flex; align-items: center; gap: 8px; padding: 8px 12px; margin-bottom: 14px; border-radius: 6px; background: #f8fafc; border: 1px solid #e2e8f0; font-size: 13px; }
.schedule-topic-banner__label { color: #64748b; flex-shrink: 0; }
.schedule-topic-banner__value { font-weight: 500; color: #0f172a; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.schedule-topic-banner__agent { margin-left: auto; color: #475569; background: #e2e8f0; border-radius: 4px; padding: 1px 6px; font-size: 12px; flex-shrink: 0; }
.schedule-preset-bar { margin-bottom: 10px; }
.schedule-preset-controls { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.schedule-preset-select { width: 120px; }
.schedule-time-input { height: 32px; padding: 0 10px; border: 1px solid #dcdfe6; border-radius: 4px; font-size: 14px; color: #1e293b; }
.schedule-cron-preview { font-size: 12px; color: #64748b; font-family: ui-monospace, SFMono-Regular, monospace; }
.schedule-row-split { display: flex; gap: 16px; }
.schedule-row-item { flex: 1 1 auto; }
.schedule-row-item.is-narrow { flex: 0 0 140px; }
.schedule-mode-group { display: flex; flex-direction: column; gap: 8px; width: 100%; align-items: stretch; }
.schedule-mode-group :deep(.el-radio) { height: auto; margin-right: 0; padding: 10px 12px; align-items: flex-start; }
.schedule-mode-title { display: block; font-weight: 500; color: #0f172a; }
.schedule-mode-desc { display: block; font-size: 12px; color: #64748b; margin-top: 2px; }
.schedule-form-error { color: #dc2626; font-size: 13px; margin-top: 4px; }
</style>
