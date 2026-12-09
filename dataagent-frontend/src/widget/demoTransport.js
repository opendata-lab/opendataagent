const uid = () => `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`

export const DEMO_PROVIDERS = [
  {
    provider_id: 'mock',
    display_name: '演示模型 (Mock AI)',
    models: ['mock-gpt-4o', 'mock-claude-3.5'],
    default_model: 'mock-gpt-4o',
    enabled: true,
  },
]

const MOCK_PROGRESS_STEPS = [
  { id: 'tool-0', step: '正在解析问题语义...', label: 'text-to-sql' },
  { id: 'tool-1', step: '正在匹配数据库 Schema...', label: 'text-to-sql' },
  { id: 'tool-2', step: '正在生成执行 SQL 语句...', label: 'run-sql' },
  { id: 'tool-3', step: '已成功获取数据，正在整理报表...', label: 'render-chart' },
]

const buildDemoReply = (text) => `您好！检测到当前处于本地静态演示（Demo）模式，后端 API 服务未连接。

这是模拟的 AI 回复：
- 您提问的内容是：”${text}”
- 智能小组件包含悬浮触发（Floating）、侧边栏内嵌（Inline）、API 控制等多种集成能力。
- 接入真实后端服务时，请在引入小组件的 HTML 中指定正确的 \`data-api-base-url\`。

如有其他疑问，请随时提问！`

const waitWithSignal = (ms, signal, state) => new Promise((resolve) => {
  if (signal?.aborted || state.cancelled) return resolve()
  let done = false
  const finish = () => {
    if (done) return
    done = true
    if (state.wake === finish) state.wake = null
    clearTimeout(timer)
    signal?.removeEventListener?.('abort', finish)
    resolve()
  }
  state.wake = finish
  const timer = setTimeout(finish, ms)
  signal?.addEventListener?.('abort', finish, { once: true })
})

/**
 * In-memory transport backing the built-in `agentId === 'demo'` fallback when
 * the backend is unreachable. Scoped per widget instance so multiple instances
 * on one page stay isolated.
 */
export function createWidgetDemoStore(options = {}) {
  const {
    onReply = () => {},
    stepDelayMs = 500,
    charDelayMs = 15,
  } = options

  const topics = new Map()
  const activeRuns = new Map()

  const ensureRecord = (topicId) => {
    if (!topics.has(topicId)) {
      topics.set(topicId, {
        messages: [],
        run: null,
      })
    }
    return topics.get(topicId)
  }

  const createTopic = (title, permissionMode = 'default') => {
    const topicId = `topic_mock_${uid()}`
    ensureRecord(topicId)
    const now = new Date().toISOString()
    return {
      topic_id: topicId,
      title: title || '新话题',
      permission_mode: permissionMode || 'default',
      message_count: 0,
      last_message_preview: '',
      created_at: now,
      updated_at: now,
    }
  }

  const deleteTopic = (topicId) => {
    topics.delete(topicId)
    for (const [taskId, run] of activeRuns.entries()) {
      if (run.topicId === topicId) {
        run.cancelled = true
        run.wake?.()
        activeRuns.delete(taskId)
      }
    }
  }

  const createTransport = (topicId) => ({
    async loadConversation() {
      const record = ensureRecord(topicId)
      return {
        messages: record.messages.map((m) => ({ ...m })),
        run: record.run ? { ...record.run } : null,
      }
    },

    async sendMessage({ content }) {
      const record = ensureRecord(topicId)
      const text = String(content || '').trim()
      const taskId = `task_mock_${uid()}`
      const now = new Date().toISOString()
      const assistantId = `assistant_mock_${uid()}`
      const userMessage = {
        id: `user_mock_${uid()}`,
        role: 'user',
        content: text,
        createdAt: now,
      }
      const assistantMessage = {
        id: assistantId,
        role: 'assistant',
        content: '',
        taskId,
        status: 'running',
        createdAt: now,
      }
      record.messages.push(userMessage, assistantMessage)
      const runRef = { taskId, status: 'running', detail: '' }
      record.run = runRef
      activeRuns.set(taskId, {
        topicId,
        taskId,
        assistantId,
        text,
        cancelled: false,
        wake: null,
      })
      return { ...runRef }
    },

    async cancelRun({ taskId }) {
      const state = activeRuns.get(taskId)
      const finishedAt = new Date().toISOString()
      if (state) {
        state.cancelled = true
        state.wake?.()
        activeRuns.delete(taskId)
      }
      const record = ensureRecord(topicId)
      const assistant = record.messages.find((m) => m.taskId === taskId)
      if (assistant) {
        assistant.status = 'cancelled'
        assistant.finishedAt = finishedAt
      }
      const cancelledRun = { taskId, status: 'cancelled', detail: '', finishedAt }
      record.run = cancelledRun
      return cancelledRun
    },

    async submitInteraction() {},

    fileUrl(relPath) {
      return String(relPath || '')
    },

    async *streamEvents({ taskId, signal }) {
      const state = activeRuns.get(taskId)
      const record = ensureRecord(topicId)
      if (!state) {
        yield {
          type: 'terminal',
          run: record.run || { taskId, status: 'finished', detail: '', finishedAt: new Date().toISOString() },
        }
        return
      }

      const isCancelled = () => Boolean(state.cancelled || signal?.aborted)
      let seq = 0
      const emitRecord = (event) => ({ type: 'event', seqId: ++seq, event })

      yield emitRecord({ record_type: 'stream', data: { type: 'message_start', usage: {} } })

      for (let i = 0; i < MOCK_PROGRESS_STEPS.length; i += 1) {
        if (isCancelled()) break
        const { id, step, label } = MOCK_PROGRESS_STEPS[i]
        yield emitRecord({
          record_type: 'stream',
          data: { type: 'content_block_start', index: i, content_block: { type: 'tool_use', id, name: label } },
        })
        await waitWithSignal(stepDelayMs, signal, state)
        if (isCancelled()) break
        yield emitRecord({ record_type: 'stream', data: { type: 'content_block_stop', index: i } })
        yield emitRecord({ record_type: 'tool_result', data: { tool_use_id: id, content: `[Demo] 已完成: ${step}` } })
      }

      const replyText = buildDemoReply(state.text)
      if (!isCancelled()) {
        const textIdx = MOCK_PROGRESS_STEPS.length
        yield emitRecord({
          record_type: 'stream',
          data: { type: 'content_block_start', index: textIdx, content_block: { type: 'text' } },
        })
        for (const char of replyText) {
          if (isCancelled()) break
          yield emitRecord({
            record_type: 'stream',
            data: { type: 'content_block_delta', index: textIdx, delta: { type: 'text_delta', text: char } },
          })
          if (charDelayMs > 0) await waitWithSignal(charDelayMs, signal, state)
        }
        if (!isCancelled()) {
          yield emitRecord({ record_type: 'stream', data: { type: 'content_block_stop', index: textIdx } })
          yield emitRecord({ record_type: 'done', data: {} })
        }
      }

      activeRuns.delete(taskId)
      if (signal?.aborted) return

      const finishedAt = new Date().toISOString()
      const finalStatus = state.cancelled ? 'cancelled' : 'finished'
      const assistant = record.messages.find((m) => m.taskId === taskId)
      if (assistant) {
        assistant.status = finalStatus === 'finished' ? 'success' : 'cancelled'
        assistant.finishedAt = finishedAt
        if (finalStatus === 'finished') assistant.content = replyText
      }
      const terminalRun = { taskId, status: finalStatus, detail: '', finishedAt }
      record.run = terminalRun
      if (finalStatus === 'finished') {
        onReply({ id: state.assistantId, content: replyText, topicId, taskId })
      }
      yield { type: 'terminal', run: terminalRun }
    },
  })

  return {
    createTopic,
    deleteTopic,
    createTransport,
  }
}
