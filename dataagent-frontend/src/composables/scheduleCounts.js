import { ref } from 'vue'
import { createNl2SqlApiClient, DATAAGENT_CLIENT_HEADERS } from '@/api/nl2sql'

const { scheduleApi } = createNl2SqlApiClient({ defaultHeaders: DATAAGENT_CLIENT_HEADERS })

export const unreadScheduleCount = ref(0)
let sequence = 0

export async function refreshUnreadScheduleCount() {
  const current = ++sequence
  try {
    const result = await scheduleApi.recentLogs({ page: 1, page_size: 1 })
    if (current === sequence) unreadScheduleCount.value = Number(result?.unread_count || 0)
  } catch {
    if (current === sequence) unreadScheduleCount.value = 0
  }
}

export function setUnreadScheduleCount(count) {
  sequence++
  unreadScheduleCount.value = Math.max(0, Number(count) || 0)
}

export function clearUnreadScheduleCount() {
  sequence++
  unreadScheduleCount.value = 0
}
