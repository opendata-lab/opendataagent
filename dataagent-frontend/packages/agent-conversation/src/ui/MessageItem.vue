<template>
  <article
    class="dac-message"
    :class="`dac-message-${message.role}`"
    :part="`message message-${message.role}`"
    :data-message-id="message.id"
  >
    <!-- A user turn is plain text. Rendering it as markdown would let a
         pasted snippet change how the page looks. -->
    <div v-if="message.role === 'user'" class="dac-user" part="user-turn">
      <button
        v-if="message.quotedTopicId"
        type="button"
        class="dac-user-quote"
        part="user-quote"
        @click="$emit('open-topic', { topicId: message.quotedTopicId })"
      >↪ 引用子会话：{{ quotedLabel }}</button>
      <div class="dac-bubble" part="bubble user-bubble">{{ message.content }}</div>
      <MessageAttachments
        v-if="showAttachments && message.attachments?.length"
        :attachments="message.attachments"
        :file-url="fileUrl"
        :can-preview-files="canPreviewFiles"
        @preview="(file) => $emit('preview', file)"
        @download="(file) => $emit('download', file)"
      />
      <MessageActions
        :message="message"
        :can-rate="false"
        @copied="(payload) => $emit('copied', payload)"
        @copy-error="(error) => $emit('copy-error', error)"
      />
    </div>

    <div v-else class="dac-assistant" part="assistant-turn">
      <!-- Blocks are the live shape: a streaming turn has them before it has
           any content, and interaction requests only ever exist here. A
           renderer that reads `content` alone shows an empty conversation
           until the run ends, and never shows a permission prompt at all. -->
      <template v-if="blockEntries.length">
        <!-- A finished answer folds its process behind one line; expanding
             shows the same blocks, unchanged. -->
        <button
          v-if="collapsible"
          type="button"
          class="dac-process-toggle"
          part="process-toggle"
          :aria-expanded="processOpen"
          @click="processOpen = !processOpen"
        >
          <span class="dac-process-label">{{ workedLabel }}</span>
          <svg
            class="dac-process-chevron"
            :class="{ 'is-expanded': processOpen }"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            aria-hidden="true"
          >
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 6l6 6-6 6" />
          </svg>
        </button>
        <template v-for="{ block, key } in shownEntries" :key="key">
          <div
            v-if="block.type === 'text'"
            class="dac-bubble"
            part="bubble assistant-bubble"
          >
            <MarkdownText :text="block.content || ''" :streaming="block.status === 'streaming'" :file-url="fileUrl" @rendered="$emit('rendered')" />
            <span v-if="block.status === 'streaming'" class="dac-cursor" part="cursor" aria-hidden="true" />
          </div>
          <ThinkingBlock
            v-else-if="block.type === 'thinking'"
            :block="block"
            :render-version="renderVersion"
            :presentation="presentation"
            :block-key="key"
            :file-url="fileUrl"
            @rendered="$emit('rendered')"
          />
          <ToolOutput
            v-else-if="block.type === 'tool_use' && !isCardToolBlock(block)"
            :tool="toolFor(block)"
            :file-url-resolver="fileUrl"
          />
          <div
            v-else-if="block.type === 'delegation'"
            class="dac-delegation"
            :class="`is-${delegationStatus(block).kind}`"
            part="delegation-card"
            :data-child-topic-id="block.child_topic_id || undefined"
            :data-child-task-id="block.child_task_id || undefined"
          >
            <span class="dac-delegation-avatar" aria-hidden="true">{{ (block.agent_name || '专').slice(0, 1) }}</span>
            <div class="dac-delegation-body">
              <div class="dac-delegation-title">
                <span class="dac-delegation-verb">已交给</span>
                <strong>{{ block.agent_name || block.agent_id || '专家助手' }}</strong>
                <span v-if="block.task">：{{ block.task }}</span>
              </div>
              <div class="dac-delegation-status">{{ delegationStatus(block).text }}</div>
            </div>
            <button
              v-if="block.child_topic_id"
              type="button"
              class="dac-delegation-open"
              part="delegation-open"
              @click="$emit('open-topic', { topicId: block.child_topic_id, agentId: block.agent_id, agentName: block.agent_name })"
            >打开子会话 ↗</button>
          </div>
          <PermissionCard
            v-else-if="block.type === 'permission_request'"
            :block="block"
            :disabled="disabled || message._v2state?.status !== 'streaming'"
            @decide="(payload) => $emit('decide', { ...payload, taskId: block.child_task_id || message.taskId })"
          />
          <QuestionCard
            v-else-if="block.type === 'question_request'"
            :block="block"
            :disabled="disabled || message._v2state?.status !== 'streaming'"
            @answer="(payload) => $emit('answer', { ...payload, taskId: block.child_task_id || message.taskId })"
          />
        </template>
        <div v-if="delegationSources.length" class="dac-sources" part="delegation-sources">
          来源：{{ delegationSources.join('、') }}
        </div>

        <!-- Charts drawn by tool calls stay visible with the conclusion while
             the process is folded, unless the conclusion already draws one. -->
        <ChartSpecView
          v-for="chart in foldedCharts"
          :key="chart.key"
          :spec="chart.spec"
          class="dac-folded-chart"
          part="folded-chart"
        />

        <!-- Trailing activity cue: keeps a loading indicator visible
             when the active run has already rendered content but its tail
             block is not actively streaming (between turns / tool calls).
             Suppressed when waiting for user permission or question input. -->
        <p v-if="showTrailingActivity(message)" class="dac-activity" part="activity">
          <span class="dac-activity-dot" aria-hidden="true" />{{ message._v2state?.retryText || message._v2state?.compactionText || activityLabel }}
        </p>
      </template>

      <!-- An open turn that has not produced anything yet. Without this the
           conversation shows an empty bubble for however long the agent
           spends before its first token, which reads as a stall. -->
      <p v-else-if="isStreaming(message)" class="dac-activity" part="activity">
        <span class="dac-activity-dot" aria-hidden="true" />{{ initialActivityText }}
      </p>

      <div v-else class="dac-bubble" part="bubble assistant-bubble">
        <MarkdownText :text="message.content || ''" :file-url="fileUrl" @rendered="$emit('rendered')" />
      </div>

      <MessageAttachments
        v-if="showAttachments && message.attachments?.length"
        :attachments="message.attachments"
        :file-url="fileUrl"
        :can-preview-files="canPreviewFiles"
        @preview="(file) => $emit('preview', file)"
        @download="(file) => $emit('download', file)"
      />

      <!-- A failed turn keeps whatever it managed to produce; the card is
           appended rather than replacing it, so a run that died mid-answer
           still shows the half it finished. -->
      <div v-if="errorOf(message)" class="dac-error" part="error" role="alert">
        <span class="dac-error-text">{{ errorOf(message) }}</span>
        <button
          v-if="!disabled"
          type="button"
          class="dac-retry"
          part="retry-button"
          @click="$emit('retry', message)"
        >重试</button>
      </div>

      <MessageActions
        v-if="!isStreaming(message)"
        :message="message"
        :can-rate="canRate"
        @feedback="(payload) => $emit('feedback', payload)"
        @copied="(payload) => $emit('copied', payload)"
        @copy-error="(error) => $emit('copy-error', error)"
      />
    </div>
  </article>
</template>

<script setup>
import { computed, ref } from 'vue'
import { extractErrorText } from '../core/message.js'
import { blocksOf } from '../core/blockPresentation.js'
import { conclusionStart, countProcessSteps, formatProcessSummary, isCardToolBlock, isCompletedAnswer } from '../core/processCollapse.js'
import { DEFAULT_ACTIVITY_LABEL, blockToToolProp, resolveInitialActivityLabel } from '../core/streamParser.js'
import { extractChartSpec, extractChartSpecsFromText } from '../core/chartSpec.js'
import MarkdownText from './MarkdownText.vue'
import ChartSpecView from './ChartSpecView.vue'
import ToolOutput from './ToolOutput.vue'
import ThinkingBlock from './ThinkingBlock.vue'
import PermissionCard from './PermissionCard.vue'
import QuestionCard from './QuestionCard.vue'
import MessageActions from './MessageActions.vue'
import MessageAttachments from './MessageAttachments.vue'

const props = defineProps({
  message: { type: Object, required: true },
  renderVersion: { type: Number, default: 0 },
  presentation: { type: Object, required: true },
  fileUrl: { type: Function, default: (p) => p },
  disabled: { type: Boolean, default: false },
  canRate: { type: Boolean, default: false },
  canPreviewFiles: { type: Boolean, default: false },
  /** Hosts that surface generated files elsewhere turn the cards off. */
  showAttachments: { type: Boolean, default: true },
  /** Shown while an open turn has produced nothing yet. */
  activityLabel: { type: String, default: DEFAULT_ACTIVITY_LABEL },
  /** Optional host map/resolver turning a quoted topic_id into a readable label. */
  topicLabel: { type: Function, default: null },
})

defineEmits(['decide', 'answer', 'retry', 'feedback', 'preview', 'download', 'copied', 'copy-error', 'rendered', 'open-topic'])

// renderVersion invalidates raw historical blocks without deep traversal.
const blockEntries = computed(() => {
  props.renderVersion
  return props.presentation.entriesFor(props.message)
})
const processOpen = ref(false)
const splitAt = computed(() => (isCompletedAnswer(props.message) ? conclusionStart(blockEntries.value) : -1))
const collapsible = computed(() => (
  splitAt.value > 0
  && blockEntries.value.slice(0, splitAt.value).some(({ block }) => block.type !== 'delegation' && !isCardToolBlock(block))
))
const shownEntries = computed(() => (
  collapsible.value && !processOpen.value
    ? blockEntries.value.filter(({ block }, idx) => idx >= splitAt.value || block.type === 'delegation')
    : blockEntries.value
))
const delegationSources = computed(() => {
  const names = []
  for (const { block } of blockEntries.value) {
    if (block.type !== 'delegation') continue
    const name = String(block.agent_name || block.agent_id || '').trim()
    if (name && !names.includes(name)) names.push(name)
  }
  return names
})
const quotedLabel = computed(() => {
  const id = props.message?.quotedTopicId
  if (!id) return ''
  return props.topicLabel?.(id) || id
})
const delegationStatus = (block) => {
  const status = String(block?.status || 'running').toLowerCase()
  if (status === 'finished' || status === 'success' || status === 'done') {
    return { kind: 'done', text: block?.truncated ? '✓ 已完成（摘要已截断，点右侧查看完整过程）' : '✓ 已完成' }
  }
  if (status === 'error' || status === 'failed') return { kind: 'error', text: '✕ 执行失败' }
  if (status === 'suspended' || status === 'cancelled') return { kind: 'cancelled', text: '已取消' }
  return { kind: 'running', text: '进行中…' }
}
const foldedCharts = computed(() => {
  if (!collapsible.value || processOpen.value) return []
  if (shownEntries.value.some(({ block }) => extractChartSpecsFromText(block.content).length)) return []
  return blockEntries.value.slice(0, splitAt.value).flatMap(({ block, key }) => {
    if (block.type !== 'tool_use') return []
    const spec = extractChartSpec(block.output)
    return spec && !spec.error ? [{ key, spec }] : []
  })
})
const workedLabel = computed(() => (
  formatProcessSummary(props.message.createdAt, props.message.finishedAt, countProcessSteps(blockEntries.value))
))
const initialActivityText = computed(() => {
  props.renderVersion
  return resolveInitialActivityLabel(props.message?._v2state, props.activityLabel)
})
// Keep unchanged tools stable when another block in this message streams.
const toolProps = new WeakMap()
const toolFor = (block) => {
  const next = blockToToolProp(block)
  const previous = toolProps.get(block)
  if (previous && Object.keys(next).every(key => Object.is(previous[key], next[key]))) return previous
  toolProps.set(block, next)
  return next
}
const isStreaming = (message) => message?._v2state?.status === 'streaming'

const errorOf = (message) => {
  if (message?.role !== 'assistant') return ''
  const state = message?._v2state
  if (state?.status === 'error') return state.errorText || '会话执行失败'
  if (['error', 'failed'].includes(String(message?.status || ''))) {
    return extractErrorText(message?.error) || '会话执行失败'
  }
  return ''
}

const isBlockActivelyProgressing = (block) => {
  if (!block) return false
  if (block.type === 'text' || block.type === 'thinking') return block.status === 'streaming'
  if (block.type === 'tool_use') return !block.awaiting_approval && !block.approval_status && block.output == null
  if (block.type === 'delegation') return String(block.status || 'running') === 'running'
  return false
}

const showTrailingActivity = (message) => {
  if (!isStreaming(message)) return false
  const state = message?._v2state
  if (!state || state.status === 'done' || state.status === 'error') return false
  const blocks = blocksOf(message)
  if (!blocks.length) return false
  const lastBlock = blocks[blocks.length - 1]
  if (lastBlock?.type === 'permission_request' && (lastBlock.decision === 'pending' || !lastBlock.decision)) return false
  if (lastBlock?.type === 'question_request' && !lastBlock.answered) return false
  return !isBlockActivelyProgressing(lastBlock)
}

</script>

<style>
.dac-process-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  align-self: flex-start;
  padding: 4px 6px;
  margin-left: -6px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--dac-text-muted, #64748b);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
.dac-process-toggle:hover {
  background: var(--dac-thinking-hover-bg, #f1f5f9);
  color: var(--dac-text-color, #334155);
}
.dac-process-toggle:focus-visible {
  outline: 2px solid var(--dac-primary-color, #2563eb);
  outline-offset: 1px;
}
.dac-process-chevron {
  width: 14px;
  height: 14px;
  transition: transform 160ms ease;
}
.dac-process-chevron.is-expanded { transform: rotate(90deg); }
.dac-user-quote {
  border: none;
  border-left: 2px solid #cbd5e1;
  background: transparent;
  padding: 2px 8px;
  font: inherit;
  font-size: 12px;
  color: #475569;
  cursor: pointer;
  text-align: left;
}
.dac-user-quote:hover { color: #2563eb; border-left-color: #2563eb; }
.dac-delegation {
  display: flex;
  align-items: center;
  gap: 10px;
  max-width: 640px;
  padding: 10px 12px;
  border: 1px solid #e5eaf1;
  border-radius: 10px;
  background: #ffffff;
}
.dac-delegation-avatar {
  flex: none;
  width: 28px;
  height: 28px;
  border-radius: 7px;
  background: #e3eafa;
  color: #2f5fc4;
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.dac-delegation-body { flex: 1; min-width: 0; }
.dac-delegation-title { font-size: 13px; color: #1f2a37; word-break: break-word; }
.dac-delegation-verb { color: #5b6675; margin-right: 4px; }
.dac-delegation-status { font-size: 12px; margin-top: 2px; color: #2f5fc4; }
.dac-delegation.is-done .dac-delegation-status { color: #2f6b3f; }
.dac-delegation.is-error .dac-delegation-status { color: #b91c1c; }
.dac-delegation.is-cancelled .dac-delegation-status { color: #64748b; }
.dac-delegation-open {
  flex: none;
  border: none;
  background: transparent;
  padding: 4px 6px;
  color: #2f5fc4;
  font: inherit;
  font-size: 12.5px;
  cursor: pointer;
}
.dac-delegation-open:hover { text-decoration: underline; }
.dac-sources { font-size: 12px; color: #64748b; }
</style>
