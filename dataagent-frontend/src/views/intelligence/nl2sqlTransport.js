import { ACTIVE_RUN_STATUSES, toRunStatus } from '../../../packages/agent-conversation/src/core/runStatus.js'
import { ConversationError, ErrorCode, StreamInterrupted } from '../../../packages/agent-conversation/src/transport/errors.js'

const ACTIVE_MESSAGE_STATUSES = new Set([
  'queued', 'waiting', 'running', 'waiting_input', 'waiting_permission', 'waiting_child',
])
const TERMINAL_MESSAGE_STATUSES = new Set([
  'success', 'finished', 'done', 'failed', 'error', 'cancelled', 'suspended',
])

/** Map the real DataAgent message row into the SDK's public shape. */
const toConversationMessage = (row) => ({
  id: String(row?.message_id || row?.id || ''),
  role: String(row?.sender_type) === 'user' ? 'user' : 'assistant',
  content: String(row?.content || ''),
  blocks: Array.isArray(row?.blocks) ? row.blocks : undefined,
  records: Array.isArray(row?.records) ? row.records : undefined,
  attachments: (row?.attachments || []).map((file) => ({
    name: String(file?.name || file?.rel_path || ''),
    relPath: String(file?.rel_path || ''),
    mediaType: file?.content_type || undefined,
    size: Number(file?.size) || undefined,
  })),
  taskId: row?.task_id ? String(row.task_id) : undefined,
  createdAt: row?.created_at ? String(row.created_at) : undefined,
  finishedAt: row?.finished_at ? String(row.finished_at) : undefined,
  quotedTopicId: row?.quoted_topic_id ? String(row.quoted_topic_id) : undefined,
  status: row?.status ? String(row.status) : undefined,
  error: row?.error ?? undefined,
  feedback: row?.feedback ? String(row.feedback) : '',
  usage: row?.usage || undefined,
  resumeAfterSeq: Number(row?.resume_after_seq) || 0,
})

const loadAllMessages = async (loader) => {
  const rows = []
  let page = 1
  for (;;) {
    const payload = await loader(page)
    const items = Array.isArray(payload?.items) ? payload.items : []
    rows.push(...items)
    const total = Number(payload?.total || 0)
    if (!items.length || rows.length >= total) break
    page += 1
  }
  return rows.map(toConversationMessage)
}

/**
 * Adapts this application's DataAgent client to the SDK transport contract.
 *
 * It lives here, not in the package: this is the one caller that legitimately
 * talks to DataAgent directly, because the widget *is* DataAgent's own UI.
 * Every other host proxies through its own backend, which is what keeps the
 * DataAgent address and credentials out of third-party pages.
 *
 * @param {object} api result of createNl2SqlApiClient
 * @param {string} topicId conversation this transport is bound to
 * @param {object} [context] run parameters the shell owns
 * @param {() => string} [context.getAgentId]
 */
export function createNl2SqlTransport(api, topicId, context = {}) {
  const { getAgentId = () => '' } = context

  const toRunRef = (task, metadata) => {
    if (!task) return null
    return {
      taskId: String(task.task_id || task.taskId || ''),
      status: toRunStatus(task.task_status || task.status),
      detail: String(task.detail || task.error?.message || ''),
      finishedAt: task.finished_at ? String(task.finished_at) : undefined,
      metadata,
    }
  }

  return {
    /**
     * DataAgent pages history at 200 per request and caps at 500, so a single
     * call silently truncates a long conversation. Page to exhaustion.
     */
    async loadConversation() {
      if (!topicId) return { messages: [], run: null }

      const messages = await loadAllMessages(
        (page) => api.topicApi.getTopicMessages(topicId, { page, page_size: 500 }),
      )

      const topic = await api.topicApi.getTopic(topicId)
      const currentTaskId = String(topic?.current_task_id || '')
      let run = currentTaskId
        ? toRunRef({ task_id: currentTaskId, task_status: topic?.current_task_status })
        : null

      // Reconcile the topic header against the freshly loaded assistant rows:
      // 1) A newest assistant row with an active status may override the topic
      //    header only when the header has no task yet (`!currentTaskId`) or
      //    the header's task row exists in the loaded messages and precedes the
      //    latest assistant row. Because messages are fetched before the topic
      //    header, a header task absent from `messages` is newer and must be
      //    kept, and a header that is already terminal/cancelled for the same
      //    task id must never be revived.
      // 2) A topic header still claiming active is overridden when the message
      //    row for that same task_id has already reached a terminal status.
      const findLastIndex = (items, predicate) => {
        for (let i = items.length - 1; i >= 0; i -= 1) {
          if (predicate(items[i])) return i
        }
        return -1
      }
      const latestAssistantIndex = findLastIndex(messages, (item) => item.role === 'assistant')
      const latestAssistant = latestAssistantIndex >= 0 ? messages[latestAssistantIndex] : null
      const latestStatus = String(latestAssistant?.status || '')
      const headerTaskIndex = currentTaskId
        ? findLastIndex(messages, (item) => item.role === 'assistant' && item.taskId === currentTaskId)
        : -1
      const headerPrecedesLatestAssistant = headerTaskIndex >= 0 && headerTaskIndex < latestAssistantIndex

      if (latestAssistant?.taskId && ACTIVE_MESSAGE_STATUSES.has(latestStatus)) {
        if (!currentTaskId || headerPrecedesLatestAssistant) {
          run = toRunRef({ task_id: latestAssistant.taskId, task_status: latestStatus })
        }
      } else if (run && ACTIVE_RUN_STATUSES.has(run.status) && headerTaskIndex >= 0) {
        const matched = messages[headerTaskIndex]
        const matchedStatus = String(matched?.status || '')
        if (TERMINAL_MESSAGE_STATUSES.has(matchedStatus)) {
          run = toRunRef({
            task_id: matched.taskId,
            task_status: matchedStatus,
            error: matched.error,
            finished_at: matched.finishedAt,
          })
        }
      }

      return { messages, run }
    },

    async sendMessage({ content, metadata, attachments = [], settings = {}, targetAgentId, quotedTopicId }) {
      const files = attachments.filter((file) => file?.relPath)
      const text = String(content || '').trim() || (files.length ? '请分析我上传的文件。' : '')
      const attachmentNote = files.length
        ? `\n\n[附件] 用户上传了以下文件（位于当前工作区，可直接读取）：\n${files.map((file) => `- ${file.relPath}`).join('\n')}`
        : ''

      // Provider/model/permission mode come from the SDK composer's one
      // authoritative settings object. Reading shell getters here would create
      // a second state that can disagree with the controls the user operated.
      try {
        const payload = {
          topic_id: topicId,
          content: text + attachmentNote,
          provider_id: settings.provider_id || undefined,
          model: settings.model || undefined,
          agent_id: getAgentId() || undefined,
          permission_mode: settings.permission_mode || undefined,
          debug: false,
        }
        if (targetAgentId) payload.target_agent_id = String(targetAgentId).trim()
        if (quotedTopicId) payload.quoted_topic_id = String(quotedTopicId).trim()
        const submitted = await api.taskApi.deliverMessage(payload)
        return toRunRef({ ...submitted, task_status: submitted?.task_status || 'waiting' }, metadata)
      } catch (error) {
        const status = Number(error?.status || error?.response?.status || 0)
        if (status && !error.status) error.status = status
        throw error
      }
    },

    async cancelRun({ taskId }) {
      return toRunRef(await api.taskApi.cancelTask(taskId))
    },

    async submitInteraction({ taskId, kind, requestId, payload }) {
      if (kind === 'permission') {
        const args = [taskId, requestId, payload?.decision, payload?.note || '']
        if (payload?.remember) args.push(payload.remember)
        await api.taskApi.submitPermissionDecision(...args)
        return
      }
      await api.taskApi.submitQuestionAnswer(taskId, requestId, payload?.answers || [])
    },

    fileUrl(relPath) {
      return api.topicApi.fileUrl(topicId, relPath)
    },

    /**
     * Bridges the client's callback-style stream to an async iterable.
     *
     * `taskApi.streamSdkEvents` pushes records into an `onRecord` callback and
     * resolves when the socket closes. The SDK pulls. A queue plus a waiter
     * connects the two without dropping records that arrive between pulls.
     *
     * Closure alone does not mean the run finished — the same bytes appear
     * when a connection drops — so the task's status decides, and only a
     * genuinely terminal one becomes a terminal item.
     */
    async *streamEvents({ taskId, afterId, signal }) {
      const queue = []
      let notify = null
      let finished = false
      let failure = null

      const push = (record) => {
        queue.push(record)
        notify?.()
        notify = null
      }

      const pump = api.taskApi
        .streamSdkEvents(taskId, { afterId, signal, onRecord: push })
        .then(() => { finished = true })
        .catch((error) => { failure = error; finished = true })
        .finally(() => { notify?.(); notify = null })

      let lastSeq = afterId
      for (;;) {
        if (queue.length) {
          const record = queue.shift()
          if (signal?.aborted) return
          lastSeq = Math.max(lastSeq, Number(record?.seq_id || 0))
          yield { type: 'event', seqId: lastSeq, event: record }
          continue
        }
        if (finished) break
        await new Promise((resolve) => { notify = resolve })
      }

      await pump
      if (signal?.aborted) return
      if (failure) {
        const status = Number(failure?.status || failure?.response?.status || 0)
        if (status === 401 || status === 403) {
          throw new ConversationError(
            ErrorCode.CONVERSATION_UNAVAILABLE,
            failure.message || '未授权，请重新登录',
            '',
            status,
          )
        }
        throw new StreamInterrupted(`事件流中断: ${failure.message || failure}`)
      }

      const task = await api.taskApi.getTask(taskId)
      const status = toRunStatus(task?.task_status)
      if (status === 'finished' || status === 'failed' || status === 'cancelled') {
        yield { type: 'terminal', run: toRunRef(task) }
        return
      }
      throw new StreamInterrupted('上游事件流提前结束，任务仍在运行')
    },

    // Direct access means every optional capability is available here, unlike
    // a host whose backend proxies only what it chose to expose.

    async setPermissionMode(mode) {
      await api.topicApi.updateTopic(topicId, { permission_mode: mode })
    },

    /**
     * Put the picked files in the topic's workspace and hand back references.
     *
     * Uploaded one at a time because that is the endpoint DataAgent exposes;
     * the SDK only needs the references back in order.
     */
    async uploadFiles(files) {
      const uploaded = []
      for (const file of files) {
        const saved = await api.topicApi.uploadFile(topicId, file)
        const relPath = String(saved?.rel_path || '')
        if (!relPath) continue
        uploaded.push({
          name: String(saved?.name || file.name || relPath),
          relPath,
          mediaType: saved?.content_type || file.type || undefined,
          size: Number(saved?.size ?? file.size) || undefined,
        })
      }
      return uploaded
    },

    /**
     * Read a workspace file as bytes, for preview and for download.
     *
     * Goes through fetch rather than handing out a URL because a bare browser
     * navigation cannot carry the Widget headers this runtime requires — the
     * same reason the chat surfaces already download via Blob.
     */
    readFile(relPath) {
      return api.topicApi.fetchFileBlob(topicId, relPath)
    },

    async submitFeedback({ messageId, feedback }) {
      const saved = await api.topicApi.updateMessageFeedback(topicId, messageId, feedback)
      return { feedback: String(saved?.feedback ?? feedback) }
    },
  }
}

/**
 * Read-only adapter for the SPA's widget/all audit views. The admin endpoint
 * owns history access; no mutating capability is exposed, so a disabled SDK
 * element cannot accidentally act on somebody else's conversation.
 */
export function createNl2SqlAuditTransport(adminApi, topicId) {
  const readonly = async () => {
    throw new Error('审计会话为只读')
  }

  return {
    async loadConversation() {
      if (!topicId) return { messages: [], run: null }
      const messages = await loadAllMessages(
        (page) => adminApi.getAdminTopicMessages(topicId, { page, page_size: 500, order: 'asc' }),
      )
      return { messages, run: null }
    },
    sendMessage: readonly,
    cancelRun: readonly,
    submitInteraction: readonly,
    fileUrl(relPath) {
      return adminApi.adminTopicFileUrl(topicId, relPath)
    },
    readFile(relPath) {
      return adminApi.fetchAdminTopicFile(topicId, relPath)
    },
  }
}

/**
 * Read-only adapter for immutable shared conversation snapshots.
 * Mirrors createNl2SqlAuditTransport: optional write methods like
 * submitFeedback are omitted so rating/retry controls never render.
 */
export function createNl2SqlShareTransport(shareApi, shareDetail) {
  const readonly = async () => {
    throw new Error('分享快照为只读')
  }
  const shareId = String(shareDetail?.share_id || '')

  return {
    async loadConversation() {
      const messages = Array.isArray(shareDetail?.messages) ? shareDetail.messages : []
      return { messages, run: null }
    },
    sendMessage: readonly,
    cancelRun: readonly,
    submitInteraction: readonly,
    fileUrl(relPath) {
      return shareApi.shareFileUrl(shareId, relPath)
    },
    readFile(relPath) {
      return shareApi.fetchShareFileBlob(shareId, relPath)
    },
  }
}
