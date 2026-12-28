<template>
  <div class="dac-root" part="root" :class="{ 'is-empty': !conversation.messages.value.length }">
    <MessageList
      ref="messageListRef"
      :messages="conversation.messages.value"
      :file-url="fileUrl"
      :disabled="disabled"
      :can-rate="canRate"
      :can-preview-files="canPreviewFiles"
      :show-attachments="showAttachments"
      :activity-label="activityLabel"
      :topic-label="resolveTopicLabel"
      @decide="onDecide"
      @answer="onAnswer"
      @retry="(message) => conversation.retry(message, { settings, clearDraft: false, source: 'retry' }, send)"
      @feedback="({ message, value }) => conversation.submitFeedback(message, value)"
      @preview="(file) => { activePreviewFile = file }"
      @download="downloadFile"
      @copied="(detail) => emit({ name: 'message-copied', detail })"
      @copy-error="() => emit({ name: 'error', detail: { code: 'COPY_FAILED', message: '复制失败，请手动复制' } })"
      @open-topic="(detail) => emit({ name: 'open-topic', detail })"
    >
      <template #empty><slot name="empty">暂无消息</slot></template>
    </MessageList>

    <AttachmentPreview
      v-if="activePreviewFile && canPreviewFiles"
      :file="activePreviewFile"
      :read-file="endpointApi.transport.value.readFile"
      @close="activePreviewFile = null"
    />

    <!-- Openers the host supplies, offered only while there is nothing to read.
         Once a conversation exists they would compete with it for attention. -->
    <div v-if="suggestions.length && !conversation.messages.value.length" class="dac-suggestions" part="suggestions">
      <button
        v-for="text in suggestions"
        :key="text"
        type="button"
        class="dac-suggestion"
        part="suggestion"
        :disabled="disabled || !hasConfiguredModel || composerUploading"
        @click="send(text, { source: 'suggestion' })"
      >{{ text }}</button>
    </div>

    <Composer
      ref="composerRef"
      :model-value="conversation.draft.value"
      :placeholder="placeholder"
      :disabled="disabled || preparing || !endpointApi.ready.value && !endpointResolver"
      :active="conversation.isActive.value"
      :run-detail="conversation.run.value?.detail || ''"
      :config="composerConfig"
      :endpoint-ready="endpointApi.ready.value"
      :ensure-endpoint="endpointApi.ensure"
      :generation="endpointApi.generation.value"
      :context-tokens="contextTokens"
      @update:modelValue="onDraft"
      @send="onComposerSend"
      @cancel="conversation.cancel"
      @settings-change="(value) => { settings = value }"
      @resize="detail => emit({ name: 'composer-resize', detail })"
      @permission-error="(error) => emit({ name: 'error', detail: { code: 'PERMISSION_MODE_FAILED', message: error?.message || '切换权限模式失败' } })"
      @clear-quote="emit({ name: 'clear-quote', detail: {} })"
      @reply-child="emit({ name: 'reply-child', detail: {} })"
    >
      <template #composer-overlay><slot name="composer-overlay" /></template>
      <template #queue>
        <QueuePanel
          v-if="queue.length"
          :items="queue"
          :active="conversation.isActive.value"
          :paused="queuePaused"
          :disabled="disabled"
          @send-now="sendQueuedNow"
          @edit="editQueued"
          @remove="removeQueued"
        />
      </template>
      <template #composer-actions><slot name="composer-actions" /></template>
      <template #composer-toolbar><slot name="composer-toolbar" /></template>
    </Composer>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, provide, ref, toRef, useHost, watch } from 'vue'
import MessageList from './MessageList.vue'
import Composer from './Composer.vue'
import AttachmentPreview from './AttachmentPreview.vue'
import QueuePanel from './QueuePanel.vue'
import { useEndpoint } from '../core/useEndpoint.js'
import { useConversation } from '../core/useConversation.js'
import { TERMINAL_RUN_STATUSES } from '../core/runStatus.js'
import { downloadBlob } from '../utils/fileDownload.js'
import { latestContextTokens } from '../core/contextUsage.js'

const props = defineProps({
  endpoint: { type: String, default: '' },
  placeholder: { type: String, default: '' },
  active: { type: Boolean, default: true },
  disabled: { type: Boolean, default: false },
  // Functions and objects arrive as JS properties, never as attributes.
  endpointResolver: { type: Function, default: null },
  transportFactory: { type: Function, default: null },
  beforeSend: { type: Function, default: null },
  composerConfig: { type: Object, default: () => ({}) },
  /** Hosts that surface generated files elsewhere turn the cards off. */
  showAttachments: { type: Boolean, default: true },
  /** Shown while an open turn has produced nothing yet. */
  activityLabel: { type: String, default: '正在处理…' }
})

const suggestions = computed(() => props.composerConfig?.suggestions || [])
// Omitting providers means the host has no model picker and may rely on its
// own fixed backend model. Supplying an array makes that array authoritative:
// if every provider is disabled or empty, no request has a legal model.
const hasConfiguredModel = computed(() => {
  const configured = props.composerConfig?.providers
  if (!Array.isArray(configured)) return true
  return configured.some((item) => item?.enabled !== false && Array.isArray(item?.models) && item.models.length)
})

const preparing = ref(false)
let disposed = false
const composerRef = ref(null)
const composerUploading = computed(() => Boolean(composerRef.value?.uploading))
const messageListRef = ref(null)
const activePreviewFile = ref(null)
const host = useHost()
let settings = {}

/**
 * Dispatch on the host element with bubbles + composed, which is what lets a
 * host listen from outside the shadow root. Vue's own emit produces a
 * non-bubbling event that never escapes it.
 */
const emit = ({ name, detail }) => {
  host?.dispatchEvent(new CustomEvent(`dataagent-${name}`, {
    detail: detail ?? {},
    bubbles: true,
    composed: true
  }))
}

const endpointApi = useEndpoint({
  endpoint: toRef(props, 'endpoint'),
  endpointResolver: toRef(props, 'endpointResolver'),
  transportFactory: toRef(props, 'transportFactory'),
  onReset: (reason) => {
    activePreviewFile.value = null
    // Files staged for a message belong to the conversation they were staged
    // in. Keep them on lazy creation ('resolve'), because the upload itself
    // may have triggered the creation.
    if (reason !== 'resolve') {
      composerRef.value?.clearAttachments?.()
      composerRef.value?.setTargetAgent?.(null)
    }
    if (reason === 'switch') composerRef.value?.syncPermissionMode?.()
    // Queued messages belong to the conversation they were written in.
    clearQueue()
    conversation.reset()
    // A lazily-created conversation is known to be empty. Loading it here
    // races the first send and can overwrite the local user/assistant turns
    // with an empty snapshot when the load finishes second.
    if (reason === 'resolve') return
    if (reason === 'switch' && !endpointApi.ready.value) return
    if (props.active) return conversation.load()
  }
})

const conversation = useConversation({
  transport: endpointApi.transport,
  generation: endpointApi.generation,
  emit,
  settings: () => settings,
})
const contextTokens = computed(() => latestContextTokens(conversation.messages.value))

// Without these the two waiting states have no exit: a run parked on
// waiting_permission renders a card nobody can answer, and stays parked.
// The picker follows the topic's mode after plan approval so the next
// message does not start another plan.
const POST_PLAN_MODE = 'acceptEdits'

const onDecide = async ({ taskId, requestId, decision, note, remember, plan }) => {
  const payload = { decision }
  if (note) payload.note = note
  if (remember) payload.remember = remember
  const generation = endpointApi.generation.value
  const resolvedTaskId = taskId || conversation.run.value?.taskId
  const isChildInteraction = Boolean(taskId && conversation.run.value?.taskId && taskId !== conversation.run.value.taskId)
  const accepted = await conversation.submitInteraction({
    taskId: resolvedTaskId,
    kind: 'permission',
    requestId,
    payload,
  })
  if (accepted && !isChildInteraction && generation === endpointApi.generation.value && plan && decision === 'allow') {
    composerRef.value?.adoptPermissionMode(POST_PLAN_MODE)
  }
}

const resolveTopicLabel = (id) => props.composerConfig?.topicLabels?.[id] || ''

const onAnswer = ({ taskId, requestId, answers }) =>
  conversation.submitInteraction({
    taskId: taskId || conversation.run.value?.taskId,
    kind: 'question',
    requestId,
    payload: { answers },
  })

const fileUrl = computed(() => (path) => endpointApi.transport.value?.fileUrl?.(path) ?? path)

/**
 * The transport, reachable from any block a message renders.
 *
 * Tool cards sit arbitrarily deep inside a message, so passing it down as props
 * would thread it through every renderer. Providing the ref rather than the
 * current value matters: switching conversations builds a new transport, and a
 * panel that captured the old one at setup would keep talking to the previous
 * conversation.
 */
provide('agentConversationTransport', endpointApi.transport)

// Capability-driven, not configuration-driven: the rating buttons exist only
// when the host's transport can store a rating.
const canRate = computed(() => typeof endpointApi.transport.value?.submitFeedback === 'function')
const canPreviewFiles = computed(() => typeof endpointApi.transport.value?.readFile === 'function')

const downloadFile = async (file) => {
  const activeTransport = endpointApi.transport.value
  const relPath = String(file?.relPath || '')
  if (!relPath || typeof activeTransport?.readFile !== 'function') return
  const filename = String(file?.name || relPath.split('/').pop() || 'download')
  try {
    const blob = await activeTransport.readFile(relPath)
    downloadBlob(blob, filename)
  } catch (error) {
    if (!disposed) {
      emit({ name: 'error', detail: { code: 'FILE_DOWNLOAD_FAILED', message: `下载失败: ${error?.message || error}` } })
    }
  }
}

const onDraft = (value) => {
  conversation.draft.value = value
  emit({ name: 'draft-change', detail: { value } })
}

/**
 * Send, creating the conversation first if the host deferred it.
 *
 * This is the only place endpointResolver is consulted, which is what keeps a
 * host from minting an empty conversation just because a user opened the page.
 */
async function send(content, options = {}) {
  if (!hasConfiguredModel.value || preparing.value || conversation.isActive.value) return false
  if (options.attachments === undefined && composerUploading.value) return false
  const messageContent = String(content ?? conversation.draft.value)
  const attachments = options.attachments ?? composerRef.value?.getAttachments?.() ?? []
  const activeSettings = options.settings ?? settings
  const fromComposer = options.source === 'composer' && options.targetAgentId === undefined && options.quotedTopicId === undefined
  const turnOptions = fromComposer ? (composerRef.value?.getTurnOptions?.() || {}) : {}
  const targetAgentId = options.targetAgentId ?? turnOptions.targetAgent?.agent_id ?? undefined
  const quotedTopicId = options.quotedTopicId ?? turnOptions.quotedTopic?.topic_id ?? undefined
  if (!messageContent.trim() && !attachments.length) return false
  const source = String(options.source || 'api')
  const emitStart = options._emitStart !== false
  const emitEndOnBusy = options._emitEndOnBusy !== false
  preparing.value = true
  let startedEmitted = false
  let acceptedTaskId = ''
  let outcome = false
  const sendDetail = () => ({
    content: messageContent.trim(),
    settings: { ...(activeSettings || {}) },
    attachments: [...attachments],
    source,
    endpoint: endpointApi.resolved.value,
    ...(targetAgentId ? { targetAgentId } : {}),
    ...(quotedTopicId ? { quotedTopicId } : {}),
  })
  try {
    if (typeof props.beforeSend === 'function') {
      const allowed = await props.beforeSend({ content: messageContent, settings: activeSettings, attachments })
      if (allowed === false || disposed) return false
      // A host may have cleared a stale endpoint while preparing. Apply its
      // property write before deciding whether a fresh endpoint is needed.
      await nextTick()
    }
    if (disposed) return false
    if (emitStart) {
      startedEmitted = true
      emit({ name: 'send-start', detail: sendDetail() })
    }
    if (!endpointApi.ready.value) {
      const address = await endpointApi.ensure({
        reason: 'send',
        content: messageContent,
        settings: activeSettings,
        ...(targetAgentId ? { targetAgentId } : {}),
        ...(quotedTopicId ? { quotedTopicId } : {}),
      })
      if (!address || disposed) return false
    }
    const sent = await conversation.send(messageContent, {
      ...options,
      settings: activeSettings,
      attachments,
      ...(targetAgentId ? { targetAgentId } : {}),
      ...(quotedTopicId ? { quotedTopicId } : {}),
      onAccepted: (started) => {
        acceptedTaskId = String(started?.taskId || '')
        emit({ name: 'send-accepted', detail: { ...sendDetail(), taskId: acceptedTaskId } })
      },
    })
    outcome = sent
    if (sent === true) {
      if (options.attachments === undefined) composerRef.value?.clearAttachments?.()
      if (fromComposer) composerRef.value?.clearTurnOptions?.()
    }
    return sent
  } catch (error) {
    if (!disposed) emit({ name: 'error', detail: { code: 'SEND_PREPARATION_FAILED', message: error?.message || '无法提交消息' } })
    return false
  } finally {
    preparing.value = false
    const shouldEmitEnd = !disposed && (startedEmitted || !emitStart) && (outcome !== 'busy' || emitEndOnBusy)
    if (shouldEmitEnd) {
      emit({ name: 'send-end', detail: { ...sendDetail(), accepted: outcome === true, taskId: acceptedTaskId } })
    }
  }
}

// ---- Message queue -------------------------------------------------------
// While a run is active, sending queues the message instead. The queue is sent
// in order after a run finishes successfully; after a failed or cancelled run
// it pauses for the user. 立即 stops the current run and sends that message
// next. Kept in memory: a reload drops it, as in other agent clients.
const queue = ref([])
const queuePaused = ref(false)
let sendNowPending = false
let flushing = false
let queueSeq = 0
// The host may still be settling the previous run (OntoFoundry answers 409
// while it processes a result), so a queued send retries for ~20s first.
const BUSY_RETRY_DELAYS_MS = [1000, 2000, 4000, 6000, 8000]

function emitQueueChange() {
  if (disposed) return
  emit({ name: 'queue-change', detail: { count: queue.value.length, paused: queuePaused.value } })
}

function clearQueue() {
  const hadItems = queue.value.length > 0 || queuePaused.value
  queue.value = []
  queuePaused.value = false
  sendNowPending = false
  if (hadItems) emitQueueChange()
}

function onComposerSend() {
  if (composerUploading.value) return false
  if (!conversation.isActive.value) return send(undefined, { source: 'composer' })
  const content = String(conversation.draft.value)
  const attachments = [...(composerRef.value?.getAttachments?.() ?? [])]
  if (!content.trim() && !attachments.length) return false
  const { targetAgent = null, quotedTopic = null } = composerRef.value?.getTurnOptions?.() || {}
  queue.value = [...queue.value, {
    id: `queued-${++queueSeq}`,
    content,
    attachments,
    settings: { ...settings },
    targetAgent,
    quotedTopic,
    source: 'composer',
  }]
  emitQueueChange()
  onDraft('')
  composerRef.value?.clearAttachments?.()
  composerRef.value?.clearTurnOptions?.()
  return true
}

function removeQueued(id) {
  const next = queue.value.filter((item) => item.id !== id)
  if (next.length === queue.value.length) return
  queue.value = next
  if (!queue.value.length) queuePaused.value = false
  emitQueueChange()
}

function editQueued(id) {
  const item = queue.value.find((entry) => entry.id === id)
  if (!item) return
  // Never overwrite something the user is typing or has staged.
  if (conversation.draft.value.trim() || (composerRef.value?.getAttachments?.()?.length || 0) > 0) {
    emit({ name: 'error', detail: { code: 'QUEUE_EDIT_BLOCKED', message: '请先发送或清空输入框，再编辑排队的消息' } })
    return
  }
  removeQueued(id)
  onDraft(item.content)
  if (item.attachments?.length) composerRef.value?.setAttachments?.(item.attachments)
  composerRef.value?.setTargetAgent?.(item.targetAgent || null)
  if (item.quotedTopic?.topic_id) {
    emit({ name: 'restore-quote', detail: { quotedTopic: item.quotedTopic } })
  }
  composerRef.value?.focus?.()
}

function sendQueuedNow(id) {
  const item = queue.value.find((entry) => entry.id === id)
  if (!item) return
  queue.value = [item, ...queue.value.filter((entry) => entry !== item)]
  queuePaused.value = false
  emitQueueChange()
  if (conversation.isActive.value) {
    sendNowPending = true
    conversation.cancel()
    return
  }
  flushQueue()
}

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

async function flushQueue() {
  if (flushing || !queue.value.length || conversation.isActive.value) return
  flushing = true
  sendNowPending = false
  let startedBusyItem = null
  try {
    const item = queue.value[0]
    for (let attempt = 0; attempt <= BUSY_RETRY_DELAYS_MS.length; attempt += 1) {
      if (disposed || queue.value[0] !== item) {
        if (!disposed && startedBusyItem) {
          emit({
            name: 'send-end',
            detail: {
              content: String(startedBusyItem.content || '').trim(),
              settings: { ...(startedBusyItem.settings || {}) },
              attachments: [...(startedBusyItem.attachments || [])],
              source: String(startedBusyItem.source || 'composer'),
              endpoint: endpointApi.resolved.value,
              accepted: false,
              taskId: '',
            },
          })
        }
        return
      }
      const last = attempt === BUSY_RETRY_DELAYS_MS.length
      const result = await send(item.content, {
        attachments: item.attachments,
        settings: item.settings,
        targetAgentId: item.targetAgent?.agent_id,
        quotedTopicId: item.quotedTopic?.topic_id,
        clearDraft: false,
        quietBusy: !last,
        source: item.source || 'composer',
        _emitStart: attempt === 0,
        _emitEndOnBusy: last,
      })
      if (result === true) {
        startedBusyItem = null
        queue.value = queue.value.filter((entry) => entry !== item)
        emitQueueChange()
        return
      }
      if (result !== 'busy') {
        startedBusyItem = null
        queuePaused.value = true
        emitQueueChange()
        return
      }
      startedBusyItem = item
      await wait(BUSY_RETRY_DELAYS_MS[attempt])
    }
  } finally {
    flushing = false
  }
}

watch(() => conversation.run.value?.status, (status) => {
  if (!TERMINAL_RUN_STATUSES.has(status) || !queue.value.length) return
  if (status === 'finished' || sendNowPending) {
    queuePaused.value = false
    emitQueueChange()
    flushQueue()
  } else {
    queuePaused.value = true
    emitQueueChange()
  }
})

// Releasing the stream when the host parks the element keeps a hidden tab from
// holding a connection open; re-activating reloads to catch up on what it missed.
watch(() => props.active, (isActive) => {
  if (isActive) {
    if (endpointApi.ready.value) conversation.load()
  } else {
    conversation.stopStream()
  }
})

if (endpointApi.ready.value && props.active) conversation.load()

onBeforeUnmount(() => { disposed = true; conversation.stopStream() })

const openPreviewFile = (file) => {
  if (file === null) {
    activePreviewFile.value = null
    return true
  }
  if (!canPreviewFiles.value || !file) return false
  const relPath = String(file.relPath || file.rel_path || '')
  const name = String(file.name || relPath.split('/').pop() || '')
  if (!relPath && !name) return false
  activePreviewFile.value = { ...file, name, relPath }
  return true
}

defineExpose({
  reload: () => endpointApi.reload(),
  sendMessage: (content, options) => send(content, { source: 'api', ...(options || {}) }),
  cancel: () => conversation.cancel(),
  focus: () => composerRef.value?.focus(),
  focusMessage: (messageId, options) => messageListRef.value?.focusMessage(messageId, options),
  previewFile: openPreviewFile,
  getValue: () => conversation.draft.value,
  setValue: (value) => onDraft(String(value ?? ''))
})
</script>

<style>
/* Openers sit above the composer and have to line up with it, so they read the
   same gutters the message column and the composer read. With no inline
   padding they spanned the full element and hung past the input card on both
   sides. */
.dac-suggestions {
  box-sizing: border-box;
  width: 100%;
  max-width: var(--dac-content-max-width, none);
  margin-inline: auto;
  padding-inline: var(--dac-content-padding-inline, 0);
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 10px;
  margin-bottom: 28px;
}
.dac-suggestion {
  display: inline-flex;
  align-items: center;
  padding: 5px 14px;
  border: 1px solid var(--dac-primary, #10b981);
  border-radius: 999px;
  background: #ffffff;
  color: var(--dac-primary, #10b981);
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.4;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
  white-space: nowrap;
}
.dac-suggestion:hover:not(:disabled) {
  background: var(--dac-primary, #10b981);
  color: #ffffff;
  box-shadow: 0 2px 8px rgba(59, 130, 246, 0.25);
}
.dac-suggestion:disabled { cursor: not-allowed; opacity: 0.45; }

/* A conversation with nothing in it is a landing page: greeting, openers and
   composer sit together in the middle, the way the shells have always drawn a
   new chat. Leaving the message area at `flex: 1` pins the greeting to the top
   and strands the composer at the bottom with a gap between them. */
.dac-root.is-empty { justify-content: center; }
.dac-root.is-empty .dac-messages { flex: 0 1 auto; overflow: visible; }

.dac-root {
  position: relative;
  z-index: 0;
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  font-family: var(--dac-font-family, Inter, 'PingFang SC', 'Microsoft YaHei', Arial, sans-serif);
  font-size: var(--dac-font-size, 14px);
  color: var(--dac-text-color, #0f172a);
  background: var(--dac-bg, transparent);
}
</style>
