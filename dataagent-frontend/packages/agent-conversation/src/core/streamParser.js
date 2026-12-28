/**
 * v2StreamParser — parses native Anthropic SDK block events from the /sdk-events/stream endpoint.
 *
 * The backend writes StreamEvent.event dicts directly, so the frontend receives the Anthropic
 * streaming protocol without any intermediate "magic event" transformation:
 *
 *   message_start → content_block_start → content_block_delta… → content_block_stop
 *   → message_delta → message_stop
 *   tool_result record (after each UserMessage with tool results)
 *   done record (after ResultMessage)
 *
 * Records written by the Pi data plane (record_type "pi_event") carry neutral
 * agent events instead and are reduced by agentEvents/reducer.js into the same
 * block shapes, so nothing downstream of this module knows which engine ran.
 */

import { reducePiEvent } from './agentEvents/reducer.js'

const SKILL_LAUNCH_OUTPUT_RE = /^Launching skill(?::\s*(.+))?$/i

export const DEFAULT_ACTIVITY_LABEL = '正在处理…'

const STARTUP_PHASE_LABELS = Object.freeze({
  preparing: '正在准备环境…',
  connecting: '正在连接工具…',
  thinking: '正在思考…',
})

/**
 * Activity copy while a streaming turn has produced no content yet.
 * Priority: retry notice > compaction notice > non-default host label > startup phase > default label.
 */
export function resolveInitialActivityLabel(state, activityLabel = DEFAULT_ACTIVITY_LABEL) {
  if (state?.retryText) return state.retryText
  if (state?.compactionText) return state.compactionText
  if (activityLabel && activityLabel !== DEFAULT_ACTIVITY_LABEL) return activityLabel
  const phase = state && Object.prototype.hasOwnProperty.call(state, 'startupPhase')
    ? state.startupPhase
    : 'preparing'
  return STARTUP_PHASE_LABELS[phase] || activityLabel || DEFAULT_ACTIVITY_LABEL
}

/**
 * Create a fresh chat state for one assistant message.
 * One state object maps to one user question + all AI reply turns.
 */
export function createChatState() {
  return {
    /** All turns in this response (one turn = one message_start…message_stop cycle). */
    turns: [],
    /** Flat list of all blocks across all turns — convenient for looking up by id. */
    blocks: [],
    /** Final stream status: 'idle' | 'streaming' | 'done' | 'error' */
    status: 'idle',
    /** Token usage from the last message_delta. */
    usage: null,
    /** Error text if record_type === 'error'. */
    errorText: null,
    /** Model retry notice while a transient failure is being retried. */
    retryText: '',
    /** Context compaction notice while earlier messages are being summarized. */
    compactionText: '',
    /** Startup phase before the first block: 'preparing' | 'connecting' | 'thinking' | '' */
    startupPhase: 'preparing',
  }
}

/**
 * Process one record from the /sdk-events/stream endpoint into the given state.
 * Mutates state in place (designed for Vue reactivity via reactive() or ref()).
 *
 * @param {object} state  Created by createChatState()
 * @param {object} record Raw SSE record parsed from JSON
 */
export function processV2Record(state, record) {
  if (record.record_type === 'stream') {
    _handleStreamEvent(state, record.data || {})
  } else if (record.record_type === 'pi_event' || record.record_type === 'agent_event') {
    // Rows written by an engine adapter. 'pi_event' is the pre-envelope name;
    // both carry the same neutral events. Dispatching here rather than at each
    // call site keeps every consumer (web chat, widget, history replay)
    // engine-agnostic for free, and mirrors the backend projection, which also
    // handles both engines in one function.
    reducePiEvent(state, record)
  } else if (record.record_type === 'tool_result') {
    _handleToolResult(state, record.data || {})
  } else if (record.record_type === 'permission_request') {
    _handlePermissionRequest(state, record.data || {})
  } else if (record.record_type === 'permission_decision') {
    _handlePermissionDecision(state, record.data || {})
  } else if (record.record_type === 'question_request') {
    _handleQuestionRequest(state, record.data || {})
  } else if (record.record_type === 'question_answer') {
    _handleQuestionAnswer(state, record.data || {})
  } else if (record.record_type === 'delegation') {
    _handleDelegation(state, record.data || {})
  } else if (record.record_type === 'done') {
    state.status = (record.data || {}).is_error ? 'error' : 'done'
    state.startupPhase = ''
  } else if (record.record_type === 'error') {
    state.status = 'error'
    state.errorText = String((record.data || {}).message || '未知错误')
    state.startupPhase = ''
  }
  if (state.blocks.length) state.startupPhase = ''
}

function _handlePermissionRequest(state, data) {
  const currentTurn = state.turns.at(-1)
  const block = {
    turnIndex: currentTurn ? currentTurn.turnIndex : 0,
    blockIndex: currentTurn ? currentTurn.blocks.length : state.blocks.length,
    type: 'permission_request',
    content: '',
    status: 'done',
    requestId: data.request_id || '',
    ...(data.tool_call_id ? { tool_call_id: String(data.tool_call_id) } : {}),
    tool_name: data.tool_name || '',
    ...(typeof data.tool_title === 'string' && data.tool_title ? { tool_title: data.tool_title } : {}),
    ...(Object.prototype.hasOwnProperty.call(data, 'destructive') ? { destructive: Boolean(data.destructive) } : {}),
    risk_level: data.risk_level || 'high',
    title: data.title || '',
    summary: data.summary || '',
    payload_preview: data.payload_preview ?? null,
    deadline_at: data.deadline_at || '',
    decision: 'pending',
    note: '',
    decided_at: '',
    source: '',
    ...(data.child_task_id ? { child_task_id: String(data.child_task_id) } : {}),
    ...(data.child_topic_id ? { child_topic_id: String(data.child_topic_id) } : {}),
    ...(data.agent_id ? { agent_id: String(data.agent_id) } : {}),
    ...(data.agent_name ? { agent_name: String(data.agent_name) } : {}),
  }
  if (currentTurn) currentTurn.blocks.push(block)
  state.blocks.push(block)
}

function _handlePermissionDecision(state, data) {
  const requestId = data.request_id || ''
  const block = state.blocks.find((b) => b.type === 'permission_request' && b.requestId === requestId)
  if (!block) return
  block.decision = data.decision || 'pending'
  block.note = data.note || ''
  block.decided_at = data.decided_at || ''
  block.source = data.source || 'user'
  if (data.remember) block.remember = String(data.remember)
  if (block.tool_call_id) {
    let toolBlock = null
    for (let i = state.blocks.length - 1; i >= 0; i -= 1) {
      const candidate = state.blocks[i]
      if (candidate.type === 'tool_use' && candidate.id === block.tool_call_id) {
        toolBlock = candidate
        break
      }
    }
    if (toolBlock && toolBlock.awaiting_approval) {
      if (block.decision === 'deny') {
        delete toolBlock.awaiting_approval
        toolBlock.approval_status = 'denied'
      } else if (block.decision === 'timeout') {
        delete toolBlock.awaiting_approval
        toolBlock.approval_status = 'not_executed'
      }
    }
  }
}

function _handleQuestionRequest(state, data) {
  const currentTurn = state.turns.at(-1)
  const block = {
    turnIndex: currentTurn ? currentTurn.turnIndex : 0,
    blockIndex: currentTurn ? currentTurn.blocks.length : state.blocks.length,
    type: 'question_request',
    content: '',
    status: 'done',
    requestId: data.request_id || '',
    questions: Array.isArray(data.questions) ? data.questions : [],
    deadline_at: data.deadline_at || '',
    answers: [],
    answered: false,
    answered_at: '',
    source: '',
    ...(data.child_task_id ? { child_task_id: String(data.child_task_id) } : {}),
    ...(data.child_topic_id ? { child_topic_id: String(data.child_topic_id) } : {}),
    ...(data.agent_id ? { agent_id: String(data.agent_id) } : {}),
    ...(data.agent_name ? { agent_name: String(data.agent_name) } : {}),
  }
  if (currentTurn) currentTurn.blocks.push(block)
  state.blocks.push(block)
}

function _handleQuestionAnswer(state, data) {
  const requestId = data.request_id || ''
  const block = state.blocks.find((b) => b.type === 'question_request' && b.requestId === requestId)
  if (!block) return
  block.answers = Array.isArray(data.answers) ? data.answers : []
  block.answered = true
  block.answered_at = data.answered_at || ''
  block.source = data.source || 'user'
}

function _handleDelegation(state, data) {
  const childTaskId = String(data.child_task_id || '')
  let block = childTaskId
    ? state.blocks.find((b) => b.type === 'delegation' && b.child_task_id === childTaskId)
    : null
  if (!block) {
    const currentTurn = state.turns.at(-1)
    block = {
      turnIndex: currentTurn ? currentTurn.turnIndex : 0,
      blockIndex: currentTurn ? currentTurn.blocks.length : state.blocks.length,
      type: 'delegation',
      content: '',
      delegation_no: Number(data.delegation_no || 0),
      agent_id: String(data.agent_id || ''),
      agent_name: String(data.agent_name || ''),
      child_topic_id: String(data.child_topic_id || ''),
      child_task_id: childTaskId,
      status: String(data.status || 'running'),
      ...(data.task ? { task: String(data.task) } : {}),
      ...(data.tool_call_id ? { tool_call_id: String(data.tool_call_id) } : {}),
      ...(Object.prototype.hasOwnProperty.call(data, 'truncated') ? { truncated: Boolean(data.truncated) } : {}),
    }
    if (currentTurn) currentTurn.blocks.push(block)
    state.blocks.push(block)
    return
  }
  if (data.status) block.status = String(data.status)
  if (data.agent_name) block.agent_name = String(data.agent_name)
  if (data.child_topic_id) block.child_topic_id = String(data.child_topic_id)
  if (Object.prototype.hasOwnProperty.call(data, 'truncated')) block.truncated = Boolean(data.truncated)
}

function _handleStreamEvent(state, evt) {
  const etype = evt.type
  if (!etype) return

  if (etype === 'message_start') {
    state.status = 'streaming'
    if (!state.blocks.length) state.startupPhase = 'thinking'
    state.turns.push({ turnIndex: state.turns.length, blocks: [], status: 'streaming' })
    return
  }

  const currentTurn = state.turns.at(-1)
  if (!currentTurn) return

  if (etype === 'content_block_start') {
    const cb = evt.content_block || {}
    const block = {
      turnIndex: currentTurn.turnIndex,
      blockIndex: typeof evt.index === 'number' ? evt.index : currentTurn.blocks.length,
      type: cb.type || 'text',   // 'thinking' | 'text' | 'tool_use'
      content: '',
      status: 'streaming',
      // tool_use fields
      id: cb.id || null,
      name: cb.name || null,
      inputJson: '',
      input: null,
      output: null,
      is_error: false,
    }
    currentTurn.blocks.push(block)
    state.blocks.push(block)
    return
  }

  if (etype === 'content_block_delta') {
    const block = _findBlock(currentTurn, evt.index)
    if (!block) return
    const d = evt.delta || {}
    if (d.type === 'thinking_delta') {
      block.content += d.thinking || ''
    } else if (d.type === 'text_delta') {
      block.content += d.text || ''
    } else if (d.type === 'input_json_delta') {
      block.inputJson += d.partial_json || ''
    }
    return
  }

  if (etype === 'content_block_stop') {
    const block = _findBlock(currentTurn, evt.index)
    if (!block) return
    block.status = 'done'
    if (block.type === 'tool_use' && block.inputJson) {
      try {
        block.input = JSON.parse(block.inputJson)
      } catch {
        block.input = block.inputJson
      }
    }
    return
  }

  if (etype === 'message_delta') {
    if (evt.usage) state.usage = evt.usage
    return
  }

  if (etype === 'message_stop') {
    currentTurn.status = 'done'
  }
}

function _handleToolResult(state, data) {
  const toolUseId = data.tool_use_id
  if (!toolUseId) return
  let block = state.blocks.find((b) => b.type === 'tool_use' && b.id === toolUseId)
  if (!block) {
    block = _createSyntheticToolBlock(state, data)
  }
  block.output = data.content
  block.is_error = Boolean(data.is_error)
}

function _createSyntheticToolBlock(state, data) {
  const currentTurn = _ensureCurrentTurn(state)
  const skillName = _extractSkillLaunchName(data.content)
  const block = {
    turnIndex: currentTurn.turnIndex,
    blockIndex: currentTurn.blocks.length,
    type: 'tool_use',
    content: '',
    status: 'done',
    id: data.tool_use_id,
    name: skillName != null ? 'Skill' : 'Tool',
    inputJson: '',
    input: skillName ? { skill: skillName } : null,
    output: null,
    is_error: false,
  }
  currentTurn.blocks.push(block)
  state.blocks.push(block)
  return block
}

function _ensureCurrentTurn(state) {
  let currentTurn = state.turns.at(-1)
  if (!currentTurn || currentTurn.status === 'done') {
    currentTurn = { turnIndex: state.turns.length, blocks: [], status: 'streaming' }
    state.turns.push(currentTurn)
    if (state.status === 'idle') state.status = 'streaming'
  }
  return currentTurn
}

function _extractSkillLaunchName(output) {
  if (typeof output !== 'string') return null
  const match = output.trim().match(SKILL_LAUNCH_OUTPUT_RE)
  if (!match) return null
  return String(match[1] || '').trim()
}

function _findBlock(turn, index) {
  if (typeof index !== 'number') return turn.blocks.at(-1) || null
  return turn.blocks.find((b) => b.blockIndex === index) || null
}

/**
 * Convert a v2 tool_use block to the prop shape expected by ToolOutputRenderer.
 */
export function blockToToolProp(block) {
  const hasOutput = block.output != null
  let status
  if (block.awaiting_approval) {
    status = 'awaiting_approval'
  } else if (block.approval_status === 'denied') {
    status = 'denied'
  } else if (block.approval_status === 'not_executed') {
    status = 'not_executed'
  } else if (hasOutput) {
    status = block.is_error ? 'failed' : 'success'
  } else if (block.status === 'done') {
    status = 'pending'
  } else {
    status = 'streaming'
  }
  return {
    name: block.name,
    tool_title: block.tool_title,
    input: block.input,
    output: block.output,
    status,
    id: block.id,
    _callComplete: block.status === 'done',
    _runtimeStarted: hasOutput,
    _startedAt: null,
  }
}
