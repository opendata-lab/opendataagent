import { computed, reactive, ref, shallowRef, triggerRef } from 'vue'
import { ACTIVE_RUN_STATUSES, TERMINAL_RUN_STATUSES, isTerminal } from './runStatus.js'
import { createChatState, processV2Record } from './streamParser.js'
import { normalizeConversationMessage } from './message.js'
import { ErrorCode, StreamInterrupted } from '../transport/errors.js'

/** What the retry button sends: the agent continues the stopped run. */
const RETRY_CONTENT = '继续'

const RETRY_DELAYS_MS = [1000, 2000, 4000]
const POLL_INTERVAL_MS = 3000
const PROGRESS_RECORD_TYPES = new Set(['stream', 'tool_result', 'pi_event', 'agent_event'])

const runStatusFromEvent = (event, currentStatus) => {
  const type = String(event?.record_type || '')
  if (type === 'permission_request') return 'waiting_permission'
  if (type === 'question_request') return 'waiting_input'
  if (type === 'permission_decision' || type === 'question_answer') {
    return event?.data?.child_task_id ? 'waiting_child' : 'running'
  }
  if (type === 'delegation') {
    return String(event?.data?.status || 'running') === 'running' ? 'waiting_child' : 'running'
  }
  if (PROGRESS_RECORD_TYPES.has(type) && currentStatus !== 'running') return 'running'
  return ''
}

/**
 * A single conversation: its messages, the run in flight, and the stream that
 * feeds both.
 *
 * Scope is deliberately one conversation. Listing, creating and switching
 * between conversations belong to the product shell — the widget has a history
 * drawer, OntoFoundry has its own session picker, and neither shape belongs in
 * a package the other has to carry.
 *
 * @param {object} options
 * @param {import('vue').Ref<object|null>} options.transport
 * @param {import('vue').Ref<number>} options.generation bumped when the
 *   conversation changes; anything in flight drops its result if it no longer
 *   matches, so a slow response from the previous conversation cannot land here.
 * @param {(payload: object) => void} options.emit
 * @param {import('vue').Ref<object>|(() => object)|object} [options.settings]
 */
export function useConversation({ transport, generation, emit, settings }) {
  const messages = ref([])
  const run = shallowRef(null)
  const draft = ref('')
  const loading = ref(false)

  const resolveSettings = () => {
    if (typeof settings === 'function') return settings()
    if (settings && typeof settings === 'object' && 'value' in settings) return settings.value
    return settings || {}
  }

  // Metadata the host attached when starting a run, remembered so it can be
  // handed back on completion. Rebuilt from the snapshot on load, because
  // in-memory state does not survive the page reload a long run outlives.
  const runMetadata = new Map()

  let abort = null
  let pollTimer = null

  // Streamed events are applied once per frame, not once per event. A run
  // emits hundreds of token deltas a second (and replays all of them when a
  // running conversation is reopened); applying each in its own tick made Vue
  // re-render the whole list per token and froze the page for seconds.
  let pending = []
  let frame = null
  // A timer rather than requestAnimationFrame: it behaves the same in every
  // host, and a hidden tab still catches up instead of buffering a whole run.
  const nextFrame = (callback) => setTimeout(callback, 16)
  const cancelFrame = clearTimeout

  function flushEvents() {
    if (frame !== null) {
      cancelFrame(frame)
      frame = null
    }
    if (!pending.length) return
    const batch = pending
    pending = []
    const touched = new Set()
    for (const { taskId, event } of batch) {
      const assistant = assistantFor(taskId)
      if (!assistant) continue
      processV2Record(assistant._v2state, event)
      touched.add(assistant)
    }
    for (const assistant of touched) {
      assistant.renderVersion = (assistant.renderVersion || 0) + 1
    }
    if (touched.size) triggerRef(messages)
  }

  function queueEvent(taskId, event) {
    pending.push({ taskId, event })
    if (frame === null) frame = nextFrame(() => { frame = null; flushEvents() })
  }

  const isActive = computed(() => Boolean(run.value && ACTIVE_RUN_STATUSES.has(run.value.status)))
  const canSend = computed(() => Boolean(transport.value) && !isActive.value)

  const stale = (at) => at !== generation.value

  /** A live assistant turn whose blocks the stream parser writes into. */
  const openAssistant = (taskId) => ({
    id: `local-assistant-${taskId || Date.now()}`,
    role: 'assistant',
    content: '',
    taskId,
    status: 'queued',
    // Streaming from the moment it opens, not from its first block. Leaving it
    // 'idle' made the turn indistinguishable from a finished one before any
    // token arrived: no waiting indicator, and copy / rating offered on an
    // answer that did not exist yet.
    renderVersion: 0,
    _v2state: reactive({ ...createChatState(), status: 'streaming' }),
  })

  const normalizeMessages = (items) => (Array.isArray(items) ? items : []).map(normalizeConversationMessage)

  const assistantFor = (taskId) =>
    [...messages.value].reverse().find(
      (message) => message.role === 'assistant' && message.taskId === taskId,
    )

  /**
   * Move the open assistant turn to a terminal state alongside its run.
   *
   * Every way a run can end has to come through here. A turn left on
   * 'streaming' keeps its cursor and waiting indicator, and withholds copy and
   * rating, on an answer that is finished — so "the run ended" and "the turn
   * ended" must not be two separate things a caller can forget to do.
   */
  const closeTurn = (taskId, status, detail, finishedAt) => {
    const assistant = assistantFor(taskId)
    if (!assistant) return
    assistant.status = status
    assistant._v2state.startupPhase = ''
    // The collapsed answer reads its working time from this; a terminal
    // event without a timestamp falls back to when the client saw it end.
    assistant.finishedAt = finishedAt || assistant.finishedAt || new Date().toISOString()
    if (status === 'failed') {
      assistant._v2state.status = 'error'
      assistant._v2state.errorText = detail || '会话执行失败'
    } else {
      assistant._v2state.status = 'done'
    }
    for (const block of assistant._v2state.blocks) {
      if (block.status === 'streaming') block.status = 'done'
      if (block.type === 'tool_use' && block.awaiting_approval) {
        delete block.awaiting_approval
        block.approval_status = 'not_executed'
      }
    }
    assistant.renderVersion = (assistant.renderVersion || 0) + 1
    triggerRef(messages)
  }

  const fail = (error) => {
    emit({
      name: 'error',
      detail: {
        code: error?.code || ErrorCode.PROTOCOL_ERROR,
        message: error?.message || String(error),
        hint: error?.hint || ''
      }
    })
  }

  const setRun = (next) => {
    const previous = run.value
    run.value = next
    if (!next) return
    if (!previous || previous.status !== next.status || previous.taskId !== next.taskId) {
      emit({ name: 'run-change', detail: { taskId: next.taskId, status: next.status, detail: next.detail } })
    }
    if (TERMINAL_RUN_STATUSES.has(next.status)) {
      emit({
        name: 'complete',
        detail: {
          taskId: next.taskId,
          status: next.status,
          metadata: next.metadata || runMetadata.get(next.taskId)
        }
      })
    }
  }

  const stopStream = () => {
    abort?.abort()
    abort = null
    pending = []
    if (frame !== null) {
      cancelFrame(frame)
      frame = null
    }
    if (pollTimer) {
      clearTimeout(pollTimer)
      pollTimer = null
    }
  }

  function reset() {
    stopStream()
    messages.value = []
    run.value = null
    runMetadata.clear()
    loading.value = false
  }

  async function load() {
    const at = generation.value
    if (!transport.value) return
    loading.value = true
    try {
      const snapshot = await transport.value.loadConversation()
      if (stale(at)) return
      messages.value = normalizeMessages(snapshot.messages)
      if (snapshot.run?.metadata && snapshot.run.taskId) {
        runMetadata.set(snapshot.run.taskId, snapshot.run.metadata)
      }
      setRun(snapshot.run)
      emit({ name: 'ready', detail: {} })
      if (snapshot.run && ACTIVE_RUN_STATUSES.has(snapshot.run.status)) {
        let assistant = assistantFor(snapshot.run.taskId)
        if (!assistant) {
          assistant = openAssistant(snapshot.run.taskId)
          messages.value = [...messages.value, assistant]
        }
        // The run is authoritative even if the stored row still says finished.
        // Promote a completed snapshot back to a writable live state on resume.
        assistant._v2state = reactive({ ...assistant._v2state })
        assistant.status = snapshot.run.status
        assistant._v2state.status = 'streaming'
        // Resume where the persisted turn left off. Restarting at 0 replays
        // thinking, tool calls and answer text the turn already contains, so
        // leaving a running conversation and coming back doubled everything.
        subscribe(snapshot.run.taskId, Number(assistant.resumeAfterSeq) || 0, at)
      }
    } catch (error) {
      if (!stale(at)) fail(error)
    } finally {
      if (!stale(at)) loading.value = false
    }
  }

  /**
   * Follow a run to its terminal frame, reconnecting across interruptions.
   *
   * Only an explicit terminal item ends this. An interrupted stream retries
   * from the last sequence id, and once the retries are spent it falls back to
   * polling the snapshot — a run that outlives its connection still has to
   * reach the host.
   */
  async function subscribe(taskId, afterId, at, attempt = 0) {
    if (stale(at) || !transport.value) return
    abort = new AbortController()
    let lastSeq = afterId

    try {
      for await (const item of transport.value.streamEvents({ taskId, afterId: lastSeq, signal: abort.signal })) {
        if (stale(at)) return
        if (item.type === 'event') {
          lastSeq = Math.max(lastSeq, item.seqId || 0)
          const eventStatus = runStatusFromEvent(item.event, run.value?.status)
          if (
            eventStatus
            && run.value?.taskId === taskId
            && !TERMINAL_RUN_STATUSES.has(run.value.status)
            && run.value.status !== eventStatus
          ) {
            setRun({ ...run.value, status: eventStatus })
          }
          // Reduce into the open assistant turn so tool calls, thinking and
          // text appear as they stream. Emitting the raw event and nothing
          // else is what left the element showing an empty conversation until
          // the run ended.
          queueEvent(taskId, item.event)
          emit({ name: 'agent-event', detail: item.event })
          continue
        }
        flushEvents()
        closeTurn(taskId, item.run.status, item.run.detail, item.run.finishedAt)
        setRun({ ...item.run, metadata: item.run.metadata || runMetadata.get(item.run.taskId) })
        await refreshMessages(at, taskId)
        return
      }
    } catch (error) {
      if (stale(at)) return
      flushEvents()
      if (!(error instanceof StreamInterrupted)) {
        closeTurn(taskId, 'failed', error?.message)
        // The run has to end with the stream. Leaving it on its last active
        // status keeps isActive true forever, which disables the composer and
        // makes retry refuse — an error the user can see but cannot act on.
        setRun({
          taskId,
          status: 'failed',
          detail: error?.message || '会话执行失败',
          metadata: run.value?.metadata || runMetadata.get(taskId)
        })
        return fail(error)
      }

      fail(error)
      const delay = RETRY_DELAYS_MS[attempt]
      if (delay !== undefined) {
        pollTimer = setTimeout(() => subscribe(taskId, lastSeq, at, attempt + 1), delay)
        return
      }
      poll(at)
    }
  }

  /** Last resort once reconnection is exhausted: ask for the snapshot instead. */
  function poll(at) {
    pollTimer = setTimeout(async () => {
      if (stale(at) || !transport.value) return
      try {
        const snapshot = await transport.value.loadConversation()
        if (stale(at)) return
        messages.value = normalizeMessages(snapshot.messages)
        setRun(snapshot.run)
        if (snapshot.run && ACTIVE_RUN_STATUSES.has(snapshot.run.status)) poll(at)
      } catch {
        poll(at)
      }
    }, POLL_INTERVAL_MS)
  }

  /**
   * Replace the live turns with the server's version once a run ends.
   *
   * A snapshot that has not caught up yet must not win. The backend persists
   * the assistant row slightly after the run closes, so a refetch can return
   * fewer turns than were just streamed — overwriting unconditionally makes
   * the answer the user watched arrive flash and vanish.
   */
  async function refreshMessages(at, expectedTaskId = '') {
    try {
      const snapshot = await transport.value.loadConversation()
      if (stale(at)) return
      if (expectedTaskId && run.value?.taskId !== expectedTaskId) {
        // A newer run has already started (for example from the message queue).
        // Never overwrite the live run's messages; replace only the finished
        // assistant turn with the normalized snapshot row (accepting the same
        // raw `sender_type` / `task_id` shapes normal snapshot loading accepts).
        const snapshotItems = Array.isArray(snapshot?.messages) ? snapshot.messages : []
        const rawFinished = [...snapshotItems].reverse().find((item) => {
          const role = String(item?.role || item?.sender_type || 'user') === 'assistant' ? 'assistant' : 'user'
          const taskId = String(item?.taskId || item?.task_id || '')
          return role === 'assistant' && taskId === expectedTaskId
        })
        let localIndex = -1
        for (let i = messages.value.length - 1; i >= 0; i -= 1) {
          const item = messages.value[i]
          if (item?.role === 'assistant' && item?.taskId === expectedTaskId) {
            localIndex = i
            break
          }
        }
        if (rawFinished && localIndex >= 0) {
          const localFinished = messages.value[localIndex]
          const hydrated = normalizeConversationMessage(rawFinished)
          hydrated.renderVersion = (localFinished.renderVersion || 0) + 1
          if (!hydrated.finishedAt && localFinished.finishedAt) {
            hydrated.finishedAt = localFinished.finishedAt
          }
          const nextMessages = [...messages.value]
          nextMessages[localIndex] = hydrated
          messages.value = nextMessages
        }
        return
      }
      if (snapshot.messages.length >= messages.value.length) {
        messages.value = normalizeMessages(snapshot.messages)
      }
    } catch (error) {
      if (!stale(at)) fail(error)
    }
  }

  /**
   * Resolves true once sent, false on failure. With quietBusy, a 409 (the host
   * is still settling the previous run) resolves 'busy' without reporting an
   * error, so the message queue can try again shortly.
   */
  async function send(content, { metadata, clearDraft = true, attachments = [], settings: callSettings, targetAgentId, quotedTopicId, quietBusy = false, onAccepted } = {}) {
    const text = String(content ?? draft.value).trim()
    const files = Array.isArray(attachments) ? attachments.filter((file) => file?.relPath) : []
    if ((!text && !files.length) || !canSend.value) return false
    const at = generation.value

    try {
      const activeSettings = callSettings ?? resolveSettings()
      const request = { content: text, metadata }
      if (files.length) request.attachments = files
      if (activeSettings && Object.keys(activeSettings).length) request.settings = { ...activeSettings }
      if (targetAgentId) request.targetAgentId = String(targetAgentId).trim()
      if (quotedTopicId) request.quotedTopicId = String(quotedTopicId).trim()
      const started = await transport.value.sendMessage(request)
      if (stale(at)) return false
      if (clearDraft) draft.value = ''
      if (started?.taskId && metadata) runMetadata.set(started.taskId, metadata)
      onAccepted?.(started)
      setRun(started)
      // Show the user's turn and an assistant placeholder immediately. Waiting
      // for a refetch would leave the conversation visually frozen for the
      // length of the run.
      messages.value = [
        ...messages.value,
        {
          id: `local-user-${Date.now()}`,
          role: 'user',
          content: text,
          attachments: files,
          ...(request.quotedTopicId ? { quotedTopicId: request.quotedTopicId } : {}),
          createdAt: new Date().toISOString(),
        },
        { ...openAssistant(started?.taskId), createdAt: new Date().toISOString() },
      ]
      if (started?.taskId) subscribe(started.taskId, 0, at)
      return true
    } catch (error) {
      if (quietBusy && error?.status === 409) return 'busy'
      if (!stale(at)) fail(error)
      return false
    }
  }

  // The topic already holds the failed request and what the run did before it
  // stopped. Sending that request again would ask twice; the agent is asked to
  // continue instead.
  async function retry(message, options = {}, sendMessage = send) {
    if (!message || isActive.value) return false
    const index = messages.value.findIndex((item) => item.id === message.id)
    const asked = messages.value.slice(0, index < 0 ? messages.value.length : index).some((item) => item?.role === 'user')
    if (!asked) return false
    return sendMessage(RETRY_CONTENT, {
      attachments: [],
      settings: options.settings ?? resolveSettings(),
      ...options,
    })
  }

  async function cancel() {
    if (!run.value?.taskId || !transport.value) return
    const at = generation.value
    try {
      const taskId = run.value.taskId
      const next = await transport.value.cancelRun({ taskId })
      if (stale(at) || run.value?.taskId !== taskId) return
      // Cancellation may only have been accepted. Keep receiving the terminal
      // event rather than stranding the composer on an active run with no
      // stream. A terminal event can also win the race with this response.
      if (!isTerminal(next.status)) {
        if (!isTerminal(run.value?.status)) setRun(next)
        return
      }
      stopStream()
      // The turn has to end with the run. Cancelling only the run leaves the
      // open assistant streaming forever: a blinking cursor and "正在处理" on an
      // answer that was stopped, and no copy or rating on what it did produce.
      closeTurn(taskId, next.status, next.detail, next.finishedAt)
      setRun(next)
    } catch (error) {
      if (!stale(at)) fail(error)
    }
  }

  /** Resolves true once the transport accepted the answer, false otherwise. */
  async function submitInteraction(payload) {
    if (!transport.value) return false
    try {
      await transport.value.submitInteraction(payload)
      return true
    } catch (error) {
      const { requestId, kind } = payload || {}
      if (requestId) {
        for (const msg of messages.value) {
          const blocks = msg?._v2state?.blocks || []
          for (const block of blocks) {
            if (block.requestId === requestId) {
              block._submitFailed = Date.now()
              // A plan's summary is the plan itself; its card shows the failure on its own.
              if ((kind === 'permission' || block.type === 'permission_request') && block.risk_level !== 'plan') {
                if ((block.decision || 'pending') === 'pending') {
                  const summaryText = block.summary || ''
                  if (!summaryText.includes('[提交失败，请重试]')) {
                    block.summary = summaryText ? `${summaryText}\n[提交失败，请重试]` : '[提交失败，请重试]'
                  }
                }
              }
            }
          }
        }
        triggerRef(messages)
      }
      fail(error)
      return false
    }
  }

  /**
   * Record a thumbs up/down, clearing it when the same one is pressed twice.
   *
   * Applied optimistically and rolled back on failure: a rating is a one-click
   * aside, and waiting on a round trip to acknowledge it reads as a dead button.
   * Rolling back matters just as much — a rating that silently failed to save
   * looks identical to one that saved, and the user never knows to press again.
   */
  async function submitFeedback(message, value) {
    if (!message || typeof transport.value?.submitFeedback !== 'function') return false
    const previous = String(message.feedback || '')
    const next = previous === String(value || '') ? '' : String(value || '')

    message.feedback = next
    triggerRef(messages)
    const at = generation.value
    try {
      const saved = await transport.value.submitFeedback({ messageId: message.id, feedback: next })
      if (stale(at)) return false
      message.feedback = String(saved?.feedback ?? next)
      triggerRef(messages)
      emit({ name: 'message-feedback', detail: { messageId: message.id, feedback: message.feedback } })
      return true
    } catch (error) {
      if (stale(at)) return false
      message.feedback = previous
      triggerRef(messages)
      fail(error)
      return false
    }
  }

  return {
    messages, run, draft, loading,
    isActive, canSend,
    load, reset, send, retry, cancel, submitInteraction, submitFeedback,
    stopStream
  }
}
