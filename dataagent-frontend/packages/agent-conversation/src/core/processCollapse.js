/**
 * A finished answer folds its working process (thinking, tool calls, cards,
 * intermediate text) behind one line and keeps only the conclusion open.
 *
 * The conclusion is the run of text blocks after the last non-text block. An
 * answer with no process, or one that ends on a tool call rather than text,
 * has nothing to fold behind and is shown as is.
 */
const COLLAPSIBLE_STATUSES = new Set(['finished', 'success', 'done'])

/** Index of the first conclusion entry, or -1 when nothing should fold. */
export function conclusionStart(entries) {
  const list = Array.isArray(entries) ? entries : []
  let start = list.length
  while (start > 0 && list[start - 1]?.block?.type === 'text') start -= 1
  if (start === 0 || start === list.length) return -1
  return start
}

/** Only an answer that ended normally folds; failures and stops stay open. */
export function isCompletedAnswer(message) {
  if (message?.role !== 'assistant') return false
  const state = message?._v2state?.status
  if (state === 'streaming' || state === 'error') return false
  const status = String(message?.status || (state === 'done' ? 'done' : ''))
  return COLLAPSIBLE_STATUSES.has(status)
}

/** 「已工作 X 分 Y 秒」 from the turn's start and finish; '' when unknown. */
export function formatWorkedDuration(startedAt, finishedAt) {
  const start = Date.parse(String(startedAt || ''))
  const end = Date.parse(String(finishedAt || ''))
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return ''
  const total = Math.max(1, Math.round((end - start) / 1000))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  if (hours) return `已工作 ${hours} 小时 ${minutes} 分`
  if (minutes) return `已工作 ${minutes} 分 ${seconds} 秒`
  return `已工作 ${seconds} 秒`
}
