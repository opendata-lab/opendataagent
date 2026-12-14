export const WEEKDAY_OPTIONS = [
  { value: 1, label: '周一' }, { value: 2, label: '周二' }, { value: 3, label: '周三' },
  { value: 4, label: '周四' }, { value: 5, label: '周五' }, { value: 6, label: '周六' }, { value: 0, label: '周日' }
]
export const COMMON_TIMEZONES = ['Asia/Shanghai', 'UTC', 'Asia/Singapore', 'Asia/Tokyo', 'America/Los_Angeles', 'America/New_York', 'Europe/London']
export const RUN_MODE_LABELS = { current_topic: '回到当前会话', new_topic: '每次新开会话' }
export const SCHEDULE_STATUS_META = {
  completed: { label: '成功', type: 'success' },
  failed: { label: '失败', type: 'danger' },
  waiting_input: { label: '等待处理', type: 'warning' },
  waiting_permission: { label: '等待处理', type: 'warning' },
  running: { label: '运行中', type: 'primary' },
  suspended: { label: '已取消', type: 'info' }
}

const pad2 = (n) => String(n).padStart(2, '0')
export function parseTimeHHMM(time) {
  const m = /^(\d{1,2}):(\d{1,2})$/.exec(String(time || '').trim())
  return m ? { hour: Math.min(23, Math.max(0, Number(m[1]))), minute: Math.min(59, Math.max(0, Number(m[2]))) } : { hour: 9, minute: 0 }
}

export function buildCronFromPreset({ kind = 'daily', time = '09:00', weekday = 1, monthDay = 1, customCron = '' } = {}) {
  if (kind === 'cron') return String(customCron || '').trim()
  const { hour, minute } = parseTimeHHMM(time)
  if (kind === 'weekly') return `${minute} ${hour} * * ${Number.isInteger(Number(weekday)) ? Math.min(6, Math.max(0, Number(weekday))) : 1}`
  if (kind === 'monthly') return `${minute} ${hour} ${Math.min(31, Math.max(1, Number(monthDay) || 1))} * *`
  return `${minute} ${hour} * * *`
}

export function parseCronToPreset(cronExpr) {
  const raw = String(cronExpr || '').trim()
  const p = raw.split(/\s+/)
  if (p.length === 5 && p[3] === '*' && /^\d{1,2}$/.test(p[0]) && /^\d{1,2}$/.test(p[1])) {
    const minute = Number(p[0]); const hour = Number(p[1])
    if (minute <= 59 && hour <= 23) {
      const time = `${pad2(hour)}:${pad2(minute)}`
      if (p[2] === '*' && p[4] === '*') return { kind: 'daily', time, weekday: 1, monthDay: 1, customCron: raw }
      if (p[2] === '*' && /^[0-7]$/.test(p[4])) return { kind: 'weekly', time, weekday: Number(p[4]) === 7 ? 0 : Number(p[4]), monthDay: 1, customCron: raw }
      if (/^\d{1,2}$/.test(p[2]) && p[4] === '*' && Number(p[2]) >= 1 && Number(p[2]) <= 31) return { kind: 'monthly', time, weekday: 1, monthDay: Number(p[2]), customCron: raw }
    }
  }
  return { kind: 'cron', time: '09:00', weekday: 1, monthDay: 1, customCron: raw }
}

export function describeCron(cronExpr) {
  const parsed = parseCronToPreset(cronExpr)
  if (parsed.kind === 'daily') return `每天 ${parsed.time}`
  if (parsed.kind === 'weekly') return `每${WEEKDAY_OPTIONS.find((item) => item.value === parsed.weekday)?.label || `周${parsed.weekday}`} ${parsed.time}`
  if (parsed.kind === 'monthly') return `每月 ${parsed.monthDay} 日 ${parsed.time}`
  return String(cronExpr || '').trim()
}

export function extractScheduleMessageText(content) {
  if (typeof content === 'string') return content
  if (content && typeof content === 'object') {
    for (const key of ['content', 'text', 'value', 'question']) if (typeof content[key] === 'string' && content[key].trim()) return content[key]
    return JSON.stringify(content)
  }
  return ''
}

export const scheduleStatusMeta = (status) => SCHEDULE_STATUS_META[String(status || '').trim()] || { label: '尚未执行', type: 'info' }
