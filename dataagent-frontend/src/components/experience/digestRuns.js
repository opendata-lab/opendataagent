import { conversationLocation } from '@/router/agentContext'

export const DIGEST_AGENT_ID = 'agent_experience_digest'
export const MAX_MANUAL_DIGEST_TOPICS = 20

export const SKIP_REASON_LABELS = Object.freeze({
  no_eligible_tasks: '没有符合条件的已完成任务',
  not_found: '会话不存在或不可见',
  digest_topic: '总结会话本身不可再总结',
  cap_exceeded: '超出单次最多 10 个助手上限',
  enqueue_failed: '入队失败，请稍后重试'
})

export function formatSkipReason(reason) {
  return SKIP_REASON_LABELS[reason] || reason || '已跳过'
}

export function parseTopicIdsInput(raw) {
  const seen = new Set()
  const result = []
  for (const part of String(raw || '').split(/[\s,，;；]+/)) {
    const id = part.trim()
    if (id && !seen.has(id)) {
      seen.add(id)
      result.push(id)
    }
  }
  return result
}

export function formatLocalCalendarDate(dateObj) {
  const year = dateObj.getFullYear()
  const month = String(dateObj.getMonth() + 1).padStart(2, '0')
  const day = String(dateObj.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

export function defaultYesterdayDate(now = new Date()) {
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1)
  return formatLocalCalendarDate(d)
}

export function defaultExportDateRange(now = new Date(), lookbackDays = 30) {
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - lookbackDays)
  return {
    from: formatLocalCalendarDate(start),
    to: formatLocalCalendarDate(end)
  }
}

export function digestConversationLocation(topicId, digestAgentId = DIGEST_AGENT_ID) {
  return conversationLocation({
    agent_id: digestAgentId || DIGEST_AGENT_ID,
    topic_id: topicId
  })
}
