<template>
  <div ref="composerElement" class="dac-composer" part="composer">
    <div class="dac-composer-inner" part="composer-inner">
    <div v-if="replyTarget" class="dac-child-reply" part="child-reply">
      <span class="dac-child-reply-hint">要补充或追问？回复会回到主会话并引用这个子会话，由「{{ replyTarget.agent_name || '专家助手' }}」在这里继续。</span>
      <button
        type="button"
        class="dac-child-reply-btn"
        part="child-reply-button"
        :disabled="disabled"
        @click="$emit('reply-child')"
      >回复</button>
    </div>
    <template v-else>
    <!-- Above the input: overlays that must sit against it, such as a slash
         command menu. Empty for hosts that have none. -->
    <slot name="composer-overlay" />

    <div v-if="mentionVisible" class="dac-mention" part="mention-menu" role="listbox" aria-label="指定助手">
      <div class="dac-mention-head">指定这一轮交给（只列你有权使用的）</div>
      <div v-if="!filteredMentionAgents.length" class="dac-mention-empty">没有匹配的助手</div>
      <button
        v-for="(agent, index) in filteredMentionAgents"
        :key="agent.agent_id"
        type="button"
        class="dac-mention-item"
        :class="{ 'is-active': index === mentionActiveIndex }"
        role="option"
        :aria-selected="index === mentionActiveIndex"
        @mouseenter="mentionActiveIndex = index"
        @mousedown.prevent="selectMentionAgent(agent)"
      >
        <span class="dac-mention-name">{{ agent.name }}</span>
        <span v-if="agent.description" class="dac-mention-desc">{{ agent.description }}</span>
      </button>
    </div>

    <ul v-if="slash.visible.value" class="dac-slash" part="slash-menu" role="listbox">
      <li
        v-for="(command, index) in slash.filtered.value"
        :key="command.id"
        class="dac-slash-item"
        :class="{ 'is-active': index === slash.activeIndex.value }"
        role="option"
        :aria-selected="index === slash.activeIndex.value"
        @mouseenter="slash.setActive(index)"
        @mousedown.prevent="slash.select(command)"
      >
        <span class="dac-slash-name">{{ command.id }}</span>
        <span v-if="command.label" class="dac-slash-label">{{ command.label }}</span>
        <span v-if="command.hint" class="dac-slash-desc">{{ command.hint }}</span>
      </li>
    </ul>

    <ul v-if="attachments.length || uploading" class="dac-chips" part="attachments">
      <li v-for="file in attachments" :key="file.relPath" class="dac-chip">
        <span class="dac-chip-name">{{ file.name }}</span>
        <button
          type="button"
          class="dac-chip-remove"
          :aria-label="`移除 ${file.name}`"
          @click="removeAttachment(file.relPath)"
        >×</button>
      </li>
      <li v-if="uploading" class="dac-chip is-pending">上传中…</li>
    </ul>
    <p v-if="uploadError" class="dac-upload-error" role="alert">{{ uploadError }}</p>

    <div v-if="quotedTopic?.topic_id" class="dac-quote-bar" part="quote-bar">
      <span class="dac-quote-text">↪ 引用子会话：{{ quotedTopicLabel }}（会交给原来的「{{ quotedTopic.agent_name || '专家' }}」在这个子会话里继续）</span>
      <button type="button" class="dac-quote-clear" aria-label="取消引用" @click="$emit('clear-quote')">×</button>
    </div>

    <div v-if="selectedTarget" class="dac-target-bar" part="target-bar">
      <span class="dac-target-chip">
        @{{ selectedTarget.name }}
        <button type="button" class="dac-chip-remove" aria-label="取消指定助手" @click="selectedTarget = null">×</button>
      </span>
    </div>

    <!-- Docked on the input card's top edge: messages waiting to be sent. -->
    <slot name="queue" />

    <div class="dac-input-card">
      <textarea
        ref="inputRef"
        class="dac-input"
        part="input"
        :value="modelValue"
        :placeholder="placeholder"
        :disabled="disabled || !hasConfiguredModel"
        rows="1"
        title="Enter 发送，Shift + Enter 换行"
        @input="onInput($event.target.value)"
        @keydown="onKeydown"
      />
    <!-- Left: attach and permission mode. Right: model, context ring, send. -->
    <div class="dac-composer-footer" part="footer controls">
      <div class="dac-composer-actions" part="actions">
        <!-- Attaching exists only when the host can store a file. -->
        <template v-if="canUpload">
          <input
            ref="fileRef"
            type="file"
            class="dac-file-input"
            multiple
            @change="onFilesPicked"
          />
          <!-- The same plus the shells have always shown. A paperclip would
               be a perfectly good icon and still the wrong one: the control
               has to stay recognisable to people who used the old page. -->
          <button
            type="button"
            class="dac-action-btn"
            part="attach-button"
            data-action="attach"
            title="上传文件"
            aria-label="上传文件"
            :disabled="disabled || uploading"
            @click="fileRef?.click()"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="16" height="16" aria-hidden="true">
              <line x1="12" y1="5" x2="12" y2="19" />
              <line x1="5" y1="12" x2="19" y2="12" />
            </svg>
          </button>
        </template>

        <OptionPicker
          v-if="shows('permissionMode') && permissionModes.length"
          kind="permission"
          control="permission-mode"
          aria-label="权限模式"
          list-label="权限模式"
          :model-value="permissionMode"
          :options="permissionModes"
          :disabled="disabled"
          @update:modelValue="onPermissionChange"
        >
          <template #icon>
            <svg class="dac-perm-icon" :class="`is-${permissionMode}`" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14">
              <path stroke-linecap="round" stroke-linejoin="round" d="M12 3 5 6v5c0 4.4 3 8.3 7 9.5 4-1.2 7-5.1 7-9.5V6l-7-3Z" />
            </svg>
          </template>
        </OptionPicker>

        <button
          v-if="mentionAgents.length"
          type="button"
          class="dac-action-btn dac-mention-btn"
          part="mention-button"
          data-action="mention"
          title="指定助手"
          aria-label="指定助手"
          :disabled="disabled"
          @click="toggleMentionMenu"
        >@</button>

        <slot name="composer-actions" />
      </div>
      <div class="dac-composer-side" part="side">
        <span v-if="runDetail" class="dac-run-detail" part="run-detail">{{ runDetail }}</span>
        <OptionPicker
          v-if="shows('model') && providers.length"
          kind="model"
          control="model"
          aria-label="模型"
          list-label="可用模型"
          placeholder="选择模型"
          align="end"
          :model-value="modelKey"
          :options="modelOptions"
          :disabled="disabled || active"
          @update:modelValue="onModelChange"
        >
          <template #icon>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="14" height="14">
              <path stroke-linecap="round" stroke-linejoin="round" d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9L12 3ZM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8L19 15Z" />
            </svg>
          </template>
        </OptionPicker>
        <ContextRing :used="contextTokens" :window="contextWindow" />
        <button
          v-if="active"
          type="button"
          class="dac-stop dac-send-control"
          part="stop-button"
          title="停止"
          aria-label="停止"
          @click="$emit('cancel')"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="15" height="15" aria-hidden="true">
            <rect x="8" y="8" width="8" height="8" rx="1.5" />
          </svg>
        </button>
        <!-- While a run is active this queues the message; it is sent after the run. -->
        <button
          v-if="!active || hasContent"
          type="button"
          class="dac-send dac-send-control"
          part="send-button"
          :title="active ? '加入队列' : '发送'"
          :aria-label="active ? '加入队列' : '发送'"
          :disabled="!canSend"
          @click="$emit('send')"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="15" height="15" aria-hidden="true">
            <line x1="12" y1="19" x2="12" y2="5" />
            <polyline points="5 12 12 5 19 12" />
          </svg>
        </button>
      </div>
    </div>
    </div>
    <!-- Below the footer: a host's own composer controls. The widget puts its
         permission-mode and model selectors here; those are product choices
         the SDK has no opinion about, so it supplies the space rather than the
         controls. -->
    <slot name="composer-toolbar" />
    </template>
    </div>
  </div>
</template>

<script setup>
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, unref, watch } from 'vue'
import { isPlainEnterSubmit } from '../core/message.js'
import { useSlashCommands } from '../core/slashCommands.js'
import OptionPicker from './OptionPicker.vue'
import ContextRing from './ContextRing.vue'
import { contextWindowFor } from '../core/contextUsage.js'

const props = defineProps({
  modelValue: { type: String, default: '' },
  placeholder: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
  active: { type: Boolean, default: false },
  runDetail: { type: String, default: '' },
  config: { type: Object, default: () => ({}) },
  endpointReady: { type: Boolean, default: false },
  ensureEndpoint: { type: Function, default: null },
  generation: { type: Number, default: 0 },
  /** The latest model call's context size, for the context ring. */
  contextTokens: { type: Number, default: null },
})
const emit = defineEmits(['update:modelValue', 'send', 'cancel', 'settings-change', 'permission-error', 'resize', 'clear-quote', 'reply-child'])

const inputRef = ref(null)
const composerElement = ref(null)
let resizeObserver
let reportFrame = null
onMounted(() => {
  const report = (entries = []) => {
    const box = entries[0]?.borderBoxSize
    const height = (Array.isArray(box) ? box[0] : box)?.blockSize
    emit('resize', { height: height ?? composerElement.value?.getBoundingClientRect().height ?? 0 })
    autoResize()
  }
  // The observer supplies the initial size after layout. Reading synchronously
  // in mounted used to force a full conversation layout before its first paint.
  if (typeof ResizeObserver === 'function') {
    resizeObserver = new ResizeObserver(report)
    resizeObserver.observe(composerElement.value)
  } else {
    reportFrame = requestAnimationFrame(() => { reportFrame = null; report() })
  }
})
onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  if (reportFrame !== null) cancelAnimationFrame(reportFrame)
})

const transport = inject('agentConversationTransport', null)

/**
 * Whether a composer control is offered at all.
 *
 * A control still needs its capability — a model picker without providers has
 * nothing to pick. This only lets a host withhold one it could have shown, so
 * omitting `controls` keeps every capable control visible.
 */
const shows = (name) => props.config?.controls?.[name] !== false

const providers = computed(() =>
  (props.config?.providers || []).filter(
    (item) => item?.enabled !== false && Array.isArray(item?.models) && item.models.length,
  )
)
const hasConfiguredModel = computed(() => !Array.isArray(props.config?.providers) || providers.value.length > 0)
const permissionModes = computed(() => props.config?.permissionModes || [])
const slashCommands = computed(() => props.config?.slashCommands || [])
const mentionAgents = computed(() => Array.isArray(props.config?.mentionAgents) ? props.config.mentionAgents.filter((a) => a?.agent_id && a?.name) : [])
const quotedTopic = computed(() => (props.config?.quotedTopic?.topic_id ? props.config.quotedTopic : null))
const replyTarget = computed(() => (props.config?.replyTarget?.parent_topic_id ? props.config.replyTarget : null))
const quotedTopicLabel = computed(() => {
  const q = quotedTopic.value
  if (!q) return ''
  return [q.agent_name, q.title].filter(Boolean).join(' · ') || q.topic_id
})

const selectedTarget = ref(null)
const mentionOpen = ref(false)
const mentionQuery = ref('')
const mentionActiveIndex = ref(0)
const mentionVisible = computed(() => mentionOpen.value && mentionAgents.value.length > 0 && !replyTarget.value)
const filteredMentionAgents = computed(() => {
  const q = mentionQuery.value.trim().toLowerCase()
  if (!q) return mentionAgents.value
  return mentionAgents.value.filter((a) => (
    String(a.name || '').toLowerCase().includes(q)
    || String(a.description || '').toLowerCase().includes(q)
  ))
})

watch(quotedTopic, (next) => {
  if (next?.topic_id) {
    selectedTarget.value = null
    mentionOpen.value = false
  }
})

function syncMentionFromInput(value) {
  if (!mentionAgents.value.length) {
    mentionOpen.value = false
    return
  }
  const match = String(value || '').match(/(?:^|\s)@([^\s]*)$/)
  if (match) {
    mentionQuery.value = match[1] || ''
    mentionOpen.value = true
    mentionActiveIndex.value = 0
  } else {
    mentionOpen.value = false
    mentionQuery.value = ''
  }
}

function toggleMentionMenu() {
  if (!mentionAgents.value.length) return
  mentionQuery.value = ''
  mentionActiveIndex.value = 0
  mentionOpen.value = !mentionOpen.value
  if (mentionOpen.value) nextTick(() => inputRef.value?.focus?.())
}

function selectMentionAgent(agent) {
  if (!agent?.agent_id) return
  const nextText = String(localDraft.value || '').replace(/(^|\s)@[^\s]*$/, '$1')
  if (nextText !== localDraft.value) inputText.value = nextText
  selectedTarget.value = { agent_id: String(agent.agent_id), name: String(agent.name) }
  mentionOpen.value = false
  mentionQuery.value = ''
  if (quotedTopic.value?.topic_id) emit('clear-quote')
  nextTick(() => { inputRef.value?.focus?.(); autoResize() })
}

const providerId = ref('')
const model = ref('')
const permissionMode = ref('')

// `provider_id::model` is the same composite key the existing dropdown uses; a
// <select> cannot hold two values, and reusing the separator keeps host code
// that already parses it working.
const modelKey = computed(() => (providerId.value && model.value ? `${providerId.value}::${model.value}` : ''))
const contextWindow = computed(() => contextWindowFor(props.config, providerId.value, model.value))
const modelOptions = computed(() => providers.value.flatMap(provider =>
  provider.models.map(name => ({ value: `${provider.provider_id}::${name}`, name, label: `${provider.provider_id} / ${name}` }))
))

// Snake_case because these are the host's own option objects, handed straight
// back. Asking a host to rename fields it already has is the kind of adapter
// that makes adopting the element a rewrite rather than a swap.
const settings = computed(() => {
  const value = {}
  if (providerId.value) value.provider_id = providerId.value
  if (model.value) value.model = model.value
  if (permissionMode.value) value.permission_mode = permissionMode.value
  return value
})

// Restore the runtime's configured defaults. Falling back to the first enabled
// option is only for a genuinely absent/invalid default, matching the existing
// NL2SqlChatV2 loadConfig path.
watch(() => [
  providers.value,
  props.config?.default_provider_id || '',
  props.config?.default_model || '',
], ([list, defaultProviderId, defaultModel], previous = []) => {
  const defaultsChanged = defaultProviderId !== previous[1] || defaultModel !== previous[2]
  const current = list.find((item) => item.provider_id === providerId.value)
  if (!defaultsChanged && current?.models?.includes(model.value)) return
  const selected = list.find((item) => item.provider_id === defaultProviderId) || list[0]
  providerId.value = selected?.provider_id || ''
  model.value = selected?.models?.includes(defaultModel)
    ? defaultModel
    : (selected?.models?.includes(selected?.default_model) ? selected.default_model : (selected?.models?.[0] || ''))
}, { immediate: true })

// The host supplies the conversation's saved mode; switching conversations
// changes it, and the picker has to follow or it shows the previous one's.
// Watch the individual sources (not a newly allocated tuple) so unrelated
// composerConfig refreshes (like topic-list reloads after a turn finishes) do
// not overwrite an adopted post-plan mode or an in-session selection.
const syncPermissionMode = () => {
  const options = permissionModes.value || []
  const saved = props.config?.permissionMode
  if (saved && options.some((item) => item.value === saved)) {
    permissionMode.value = saved
    return
  }
  if (options.some((item) => item.value === permissionMode.value)) return
  permissionMode.value = options[0]?.value || ''
}

watch([permissionModes, () => props.config?.permissionMode], syncPermissionMode, { immediate: true })

watch(settings, (value) => emit('settings-change', value), { immediate: true })

const onModelChange = (value) => {
  const [provider = '', name = ''] = String(value).split('::')
  providerId.value = provider
  model.value = name
}

/**
 * Switch permission mode, persisting it when the host can.
 *
 * Applied optimistically and rolled back if the save fails. The shell it
 * replaces showed a toast and kept the new value on screen, which left the
 * picker claiming a mode the server had not accepted — the next run would then
 * use the old one with nothing on screen saying so.
 */
const permissionModeLabel = computed(() =>
  permissionModes.value.find((item) => item.value === permissionMode.value)?.label || ''
)

let permissionChangeSeq = 0
const onPermissionChange = async (value) => {
  const previous = permissionMode.value
  const next = String(value)
  permissionMode.value = next

  const save = unref(transport)?.setPermissionMode
  if (typeof save !== 'function') return
  const at = props.generation
  const seq = ++permissionChangeSeq
  try {
    await save(next)
  } catch (error) {
    if (props.generation !== at || seq !== permissionChangeSeq) return
    permissionMode.value = previous
    emit('permission-error', error)
  }
}

const canUpload = computed(() =>
  shows('attach') && (
    typeof unref(transport)?.uploadFiles === 'function' ||
    (!props.endpointReady && props.config?.uploadBeforeConversation === true && typeof props.ensureEndpoint === 'function')
  )
)

const fileRef = ref(null)
const attachments = ref([])
const uploading = ref(false)
const uploadError = ref('')
let uploadSeq = 0

const onFilesPicked = async (event) => {
  const picked = [...(event.target.files || [])]
  // Clearing lets the same file be picked again after it was removed;
  // the input reports no change event for an unchanged value.
  event.target.value = ''
  if (!picked.length) return

  const myUploadSeq = ++uploadSeq
  const genBeforeEnsure = props.generation
  uploading.value = true
  uploadError.value = ''
  let genAfterEnsure = genBeforeEnsure
  try {
    if (!props.endpointReady) {
      const currentSettings = settings.value
      const context = Object.keys(currentSettings).length
        ? { reason: 'upload', files: picked, settings: { ...currentSettings } }
        : { reason: 'upload', files: picked }
      const address = await props.ensureEndpoint?.(context)
      if (!address) {
        // Empty address after a generation bump means the user switched
        // conversations while creation was in flight — silently drop.
        if (props.generation !== genBeforeEnsure) return
        throw new Error('无法创建会话，文件未上传')
      }
      genAfterEnsure = props.generation
    }
    const activeTransport = unref(transport)
    if (typeof activeTransport?.uploadFiles !== 'function') {
      throw new Error('当前会话不支持文件上传')
    }
    const uploaded = await activeTransport.uploadFiles(picked)
    if (props.generation !== genAfterEnsure || myUploadSeq !== uploadSeq) return
    const known = new Set(attachments.value.map((file) => file.relPath))
    for (const file of uploaded || []) {
      if (!file?.relPath || known.has(file.relPath)) continue
      attachments.value = [...attachments.value, file]
      known.add(file.relPath)
    }
  } catch (error) {
    // Discard stale errors from an abandoned endpoint after switching.
    if (props.generation !== genAfterEnsure) return
    uploadError.value = error?.message || '上传失败'
  } finally {
    if (myUploadSeq === uploadSeq) uploading.value = false
  }
}

const removeAttachment = (relPath) => {
  attachments.value = attachments.value.filter((file) => file.relPath !== relPath)
}

// A local mirror of the draft, because the menu has to read the text the user
// just typed. Reading the prop would read the previous value: the prop updates
// a tick after `update:modelValue` is emitted, so the menu would filter one
// keystroke behind and never open on the first `/`.
const localDraft = ref(props.modelValue)

let resizeFrame = null
let measuredText, measuredWidth
function autoResize() {
  if (resizeFrame !== null) return
  resizeFrame = requestAnimationFrame(() => {
    resizeFrame = null
    const el = inputRef.value
    if (!el) return
    const text = el.value
    const width = el.clientWidth
    if (text === measuredText && width === measuredWidth) return
    measuredText = text
    measuredWidth = width
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight, 160) + 'px'
  })
}

onBeforeUnmount(() => { if (resizeFrame !== null) cancelAnimationFrame(resizeFrame) })

watch(() => props.modelValue, (value) => {
  if (value !== localDraft.value) localDraft.value = value
  autoResize()
})

onMounted(() => nextTick(autoResize))

const inputText = computed({
  get: () => localDraft.value,
  set: (value) => {
    localDraft.value = value
    emit('update:modelValue', value)
  }
})

const slash = useSlashCommands({
  getCommands: () => slashCommands.value,
  inputText,
  focusInput: () => nextTick(() => { inputRef.value?.focus(); autoResize() })
})

const onInput = (value) => {
  inputText.value = value
  slash.syncFromInput()
  syncMentionFromInput(value)
  autoResize()
}

/**
 * Show a mode the server already applied, such as the one DataAgent switches to
 * after a plan is approved. Nothing is saved, and a mode the host does not
 * offer is ignored.
 */
const adoptPermissionMode = (mode) => {
  if (permissionModes.value.some((item) => item.value === mode)) permissionMode.value = mode
}

defineExpose({
  adoptPermissionMode,
  syncPermissionMode,
  uploading,
  focus: () => nextTick(() => { inputRef.value?.focus(); autoResize() }),
  getSettings: () => settings.value,
  getAttachments: () => attachments.value,
  setAttachments: (list) => { attachments.value = Array.isArray(list) ? [...list] : [] },
  getTurnOptions: () => ({
    targetAgent: selectedTarget.value ? { ...selectedTarget.value } : null,
    quotedTopic: quotedTopic.value ? { ...quotedTopic.value } : null,
  }),
  setTargetAgent: (agent) => {
    selectedTarget.value = agent?.agent_id ? { agent_id: String(agent.agent_id), name: String(agent.name || agent.agent_id) } : null
    mentionOpen.value = false
  },
  clearTurnOptions: () => {
    selectedTarget.value = null
    mentionOpen.value = false
    mentionQuery.value = ''
    if (quotedTopic.value?.topic_id) emit('clear-quote')
  },
  clearAttachments: () => {
    uploadSeq += 1
    attachments.value = []
    uploading.value = false
    uploadError.value = ''
  }
})

const hasContent = computed(() => Boolean(props.modelValue.trim() || attachments.value.length))
const canSend = computed(() => !props.disabled && hasConfiguredModel.value && !uploading.value && hasContent.value)

const onKeydown = (event) => {
  if (mentionVisible.value) {
    const items = filteredMentionAgents.value
    if (event.key === 'Escape') {
      event.preventDefault()
      mentionOpen.value = false
      return
    }
    if (event.key === 'ArrowDown' && items.length) {
      event.preventDefault()
      mentionActiveIndex.value = (mentionActiveIndex.value + 1) % items.length
      return
    }
    if (event.key === 'ArrowUp' && items.length) {
      event.preventDefault()
      mentionActiveIndex.value = (mentionActiveIndex.value - 1 + items.length) % items.length
      return
    }
    if ((event.key === 'Enter' || event.key === 'Tab') && !event.isComposing && items.length) {
      event.preventDefault()
      selectMentionAgent(items[mentionActiveIndex.value] || items[0])
      return
    }
  }
  // The menu gets first refusal: while it is open, Enter and Tab pick a
  // command rather than sending, and the arrows move through it.
  if (slash.handleKeydown(event)) return
  // isPlainEnterSubmit already accounts for IME composition — during Chinese
  // input Enter commits the candidate rather than sending.
  if (!isPlainEnterSubmit(event)) return
  event.preventDefault()
  if (!canSend.value) return
  emit('send')
}
</script>

<style>
.dac-composer {
  border-top: none;
  padding-top: 12px;
  background: transparent;
  transition: background 0.3s ease;
}
.dac-root.is-empty .dac-composer { padding-top: 0; background: transparent; }
.dac-composer-inner {
  box-sizing: border-box;
  width: 100%;
  max-width: var(--dac-content-max-width, none);
  margin: 0 auto;
  padding-block: 10px 12px;
  padding-inline: var(--dac-content-padding-inline, 14px);
}
.dac-input-card {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 6px;
  padding: 12px 14px 10px 16px;
  border: 1px solid #dde2ea;
  border-radius: 8px;
  background: #ffffff;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.04);
}
.dac-input-card:focus-within {
  border-color: #b0bbcc;
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.08);
}
.dac-input {
  flex: none;
  width: 100%;
  min-width: 0;
  border: none;
  padding: 0;
  font-size: 14px;
  line-height: 1.7;
  font-family: inherit;
  resize: none;
  outline: none;
  box-sizing: border-box;
  background: transparent;
  color: #162131;
  min-height: 22px;
  max-height: 160px;
  overflow-y: auto;
}
.dac-input::placeholder { color: #A0AABF; }
.dac-composer-side {
  display: flex;
  flex: 0 1 auto;
  min-width: 0;
  align-items: center;
  gap: 4px;
  margin-left: auto;
}
.dac-composer-side .dac-send-control { flex: none; margin-left: 2px; }
.dac-perm-icon.is-default { color: #409eff; }
.dac-perm-icon.is-acceptEdits { color: #e6a23c; }
.dac-perm-icon.is-plan { color: #909399; }
.dac-perm-icon.is-bypassPermissions { color: #c0392b; }
.dac-composer-footer {
  display: flex;
  flex-wrap: nowrap;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  margin-top: 6px;
  padding-inline: 0;
}
/* In a narrow panel the permission picker keeps only its shield, whose colour
   already tells the mode, so the model name keeps its room. */
.dac-composer-footer { container-type: inline-size; }
@container (max-width: 320px) {
  .dac-composer-actions .dac-option-picker[part~="permission-picker"] .dac-option-label { display: none; }
}
/* One row at any width: the pickers give up label width (ellipsis) before
   anything wraps. A wrapped footer pushed "+" onto a line of its own in the
   narrow widget once the permission label was "Bypass permissions". */
.dac-composer-actions {
  display: flex;
  flex: 1 1 auto;
  min-width: 0;
  flex-wrap: nowrap;
  align-items: center;
  gap: 4px;
}
.dac-composer-actions > .dac-action-btn { flex: none; }
.dac-slash {
  margin: 0 0 8px;
  padding: 4px;
  max-height: 220px;
  overflow-y: auto;
  list-style: none;
  border: 1px solid var(--dac-border-color, #e2e8f0);
  border-radius: var(--dac-input-radius, 10px);
  background: var(--dac-slash-bg, #ffffff);
  box-shadow: 0 8px 24px rgb(15 23 42 / 12%);
}
.dac-slash-item {
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 6px 8px;
  border-radius: 6px;
  cursor: pointer;
}
.dac-slash-item.is-active,
.dac-slash-item:hover {
  background: var(--dac-assistant-bubble-bg, #f1f5f9);
}
.dac-file-input { display: none; }
/* Geometry and colours copied from the shells' own `.v2-attach-btn`. */
.dac-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  flex: none;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--dac-icon-color, #8a96a6);
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
}
.dac-action-btn:hover:not(:disabled) {
  background: var(--dac-icon-hover-bg, #eef1f5);
  color: var(--dac-icon-hover-color, #4a5568);
}
.dac-action-btn:disabled { cursor: not-allowed; opacity: 0.5; }
.dac-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0 0 8px;
  padding: 0;
  list-style: none;
}
.dac-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  border-radius: 999px;
  background: var(--dac-assistant-bubble-bg, #f1f5f9);
  font-size: 12px;
}
.dac-chip.is-pending { color: var(--dac-text-muted, #64748b); }
.dac-chip-name { max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dac-chip-remove {
  border: none;
  background: transparent;
  color: inherit;
  font: inherit;
  line-height: 1;
  cursor: pointer;
}
.dac-upload-error {
  margin: 0 0 8px;
  color: var(--dac-error-color, #b91c1c);
  font-size: 12px;
}
.dac-slash-name { font-weight: 600; }
.dac-slash-label { color: var(--dac-text-color, #0f172a); }
.dac-slash-desc {
  color: var(--dac-text-muted, #64748b);
  font-size: 12px;
}
.dac-run-detail {
  color: var(--dac-text-muted, #64748b);
  font-size: 12px;
}
.dac-send-control {
  width: 30px;
  height: 30px;
  margin-left: auto;
  border: none;
  border-radius: 8px;
  background: #e8eaed;
  color: #606878;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  padding: 0;
  transition: background 0.15s ease, color 0.15s ease, transform 0.15s ease;
}
.dac-send:not(:disabled) {
  background: linear-gradient(135deg, var(--dac-primary, #10b981) 0%, var(--dac-primary-dark, #059669) 100%);
  color: #fff;
}
.dac-send-control:disabled { opacity: 0.4; cursor: default; }
.dac-send-control:not(:disabled):hover { transform: scale(1.06); }
.dac-send-control:active { transform: scale(0.94); }
.dac-stop {
  background: linear-gradient(135deg, #7f1d1d 0%, #b91c1c 100%);
  color: #fff;
}
.dac-mention {
  margin: 0 0 8px;
  padding: 6px;
  max-height: 240px;
  overflow-y: auto;
  border: 1px solid #dbe3ef;
  border-radius: 10px;
  background: #ffffff;
  box-shadow: 0 10px 26px rgb(15 23 42 / 12%);
}
.dac-mention-head { font-size: 12px; color: #5b6675; padding: 4px 8px; }
.dac-mention-empty { font-size: 12px; color: #94a3b8; padding: 8px; text-align: center; }
.dac-mention-item {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 10px;
  border: none;
  border-radius: 6px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  font: inherit;
}
.dac-mention-item.is-active,
.dac-mention-item:hover { background: #f1f5f9; }
.dac-mention-name { font-size: 13px; font-weight: 600; color: #0f172a; }
.dac-mention-desc { font-size: 12px; color: #64748b; }
.dac-mention-btn { font-weight: 600; font-size: 13px; }
.dac-quote-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  padding: 6px 12px;
  border-radius: 8px;
  background: #eef3fc;
  font-size: 12px;
  color: #2f5fc4;
}
.dac-quote-text { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.dac-quote-clear {
  flex: none;
  border: none;
  background: transparent;
  color: inherit;
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
}
.dac-target-bar { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 6px; }
.dac-target-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 9px;
  border-radius: 999px;
  background: #e3eafa;
  color: #2f5fc4;
  font-size: 12px;
  font-weight: 500;
}
.dac-child-reply {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 50px;
  padding: 8px 10px 8px 14px;
  border: 1px solid #dbe3ef;
  border-radius: 12px;
  background: #ffffff;
  font-size: 13px;
  color: #5b6675;
}
.dac-child-reply-hint { flex: 1; min-width: 0; }
.dac-child-reply-btn {
  flex: none;
  height: 34px;
  padding: 0 16px;
  border: none;
  border-radius: 8px;
  background: var(--dac-primary, #2f5fc4);
  color: #ffffff;
  font: inherit;
  font-size: 13.5px;
  cursor: pointer;
}
.dac-child-reply-btn:disabled { opacity: 0.5; cursor: not-allowed; }
</style>
