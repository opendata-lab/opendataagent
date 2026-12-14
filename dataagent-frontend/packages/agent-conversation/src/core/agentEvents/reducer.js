/**
 * Neutral Pi AgentEvent -> the same chat blocks the SDK stream produces.
 *
 * The Pi data plane writes `record_type: "pi_event"` rows into the same
 * da_agent_sdk_record table as the SDK path. Rendering must not be able to tell
 * which engine ran a turn, so this reducer deliberately produces the *identical*
 * block shape as `v2StreamParser` — `output`/`is_error`/`inputJson`, not
 * `result`/`error`. The render adapter `blockToToolProp` reads `block.output`
 * and `block.is_error`; a block that used different names would render every
 * Pi tool call as a permanently pending call with no output.
 *
 * That equality is not a convention to remember: the shared fixture at
 * contracts/sdk-block-projection/cases.json carries "pi " cases whose
 * expected output is byte-identical to their SDK counterparts, and both this
 * reducer and the backend projection are held to it.
 */

/** Neutral event types, mirroring contracts/agent-events/v1. */
export const AgentEventType = Object.freeze({
  RUN_STARTED: 'run.started',
  TURN_STARTED: 'turn.started',
  CONTENT_DELTA: 'content.delta',
  CONTENT_STARTED: 'content.started',
  CONTENT_COMPLETED: 'content.completed',
  TOOL_STARTED: 'tool.started',
  TOOL_COMPLETED: 'tool.completed',
  TOOL_DENIED: 'tool.denied',
  USAGE_UPDATED: 'usage.updated',
  TURN_COMPLETED: 'turn.completed',
  RUN_COMPLETED: 'run.completed',
  RUN_FAILED: 'run.failed',
  RUN_CANCELLED: 'run.cancelled',
  RUN_SUSPENDED: 'run.suspended',
  RUN_RETRYING: 'run.retrying',
  CONTEXT_COMPACTION_STARTED: 'context.compaction_started',
  CONTEXT_COMPACTION_COMPLETED: 'context.compaction_completed',
})

const TERMINAL_TYPES = new Set([
  AgentEventType.RUN_COMPLETED,
  AgentEventType.RUN_FAILED,
  AgentEventType.RUN_CANCELLED,
  AgentEventType.RUN_SUSPENDED,
])

/**
 * Apply one `pi_event` record to the chat state.
 *
 * @param {object} state  Created by createChatState() in v2StreamParser
 * @param {object} record { record_type: 'pi_event', event_type, data }
 */
export function reducePiEvent(state, record) {
  const type = String(record.event_type || '')
  const data = record.data || {}

  if (!state._piContentBlocks) {
    // Pi addresses content blocks by an opaque content_id rather than the SDK's
    // integer index, so it needs its own lookup. Underscore-prefixed so the
    // canonical projection drops it, exactly as the backend does with _idx.
    state._piContentBlocks = {}
  }
  if (!state._piTurns) state._piTurns = {}

  // A retry notice lasts until the run shows any sign of progress or ends.
  if (type !== AgentEventType.RUN_RETRYING && type !== AgentEventType.USAGE_UPDATED) {
    state.retryText = ''
  }
  // A compaction notice lasts until compaction finishes, the run makes progress, or ends.
  if (type !== AgentEventType.CONTEXT_COMPACTION_STARTED && type !== AgentEventType.USAGE_UPDATED) {
    state.compactionText = ''
  }

  switch (type) {
    case AgentEventType.CONTEXT_COMPACTION_STARTED: {
      state.compactionText = '正在压缩会话…'
      for (const block of state.blocks) {
        if (block.status === 'streaming') block.status = 'done'
      }
      break
    }

    case AgentEventType.CONTEXT_COMPACTION_COMPLETED: {
      state.compactionText = ''
      break
    }

    case AgentEventType.RUN_RETRYING: {
      const attempt = Number(data.attempt) || 0
      const max = Number(data.max_attempts) || 0
      state.retryText = `模型服务连接异常，正在重试（${attempt}/${max}）…`
      // The retry replaces the failed attempt's turn. Its partial text would
      // otherwise sit above the new reply, which starts over.
      const discarded = state._piTurns?.[String(data.discard_turn_id || '')]
      if (discarded) {
        // In place: the message holds the same blocks array (message.blocks),
        // and a new array would leave it showing the discarded text.
        const dropped = new Set(discarded.blocks)
        _removeInPlace(state.blocks, block => dropped.has(block))
        _removeInPlace(state.turns, turn => turn === discarded)
        delete state._piTurns[String(data.discard_turn_id)]
        state._piContentBlocks = {}
      }
      // Anything else still open stays as it was; closing it lets the
      // activity line (which carries the notice) show beneath it.
      for (const block of state.blocks) {
        if (block.status === 'streaming') block.status = 'done'
      }
      break
    }

    case AgentEventType.RUN_STARTED: {
      state.status = 'streaming'
      if (!state.blocks.length) state.startupPhase = 'connecting'
      break
    }

    case AgentEventType.TURN_STARTED: {
      const turnId = String(data.turn_id || '')
      const turn = { turnIndex: state.turns.length, blocks: [], status: 'streaming' }
      Object.defineProperty(turn, '_turnId', { value: turnId, writable: true, configurable: true, enumerable: false })
      state.turns.push(turn)
      if (turnId) state._piTurns[turnId] = turn
      state._piContentBlocks = {}
      if (!state.blocks.length) state.startupPhase = 'thinking'
      break
    }

    case AgentEventType.CONTENT_STARTED:
    case AgentEventType.CONTENT_DELTA: {
      const turn = _turnForEvent(state, data)
      if (!turn) break
      const isReasoning = String(data.kind || '') === 'reasoning'
      // 'text', not the backend's 'main_text': the two projections use
      // different names for this block and the shared fixture normalizes each
      // to the same canonical kind.
      const blockType = isReasoning ? 'thinking' : 'text'
      const key = _contentKey(turn, data)
      let block = key ? state._piContentBlocks[key] : null
      if (!block || block.type !== blockType) {
        block = _newBlock(turn, blockType)
        turn.blocks.push(block)
        state.blocks.push(block)
        if (key) state._piContentBlocks[key] = block
      }
      if (type === AgentEventType.CONTENT_DELTA) {
        // A live snapshot (stream opened or reconnected mid-block) carries the
        // block's full text so far in `text`; it replaces, an ordinary delta appends.
        if (Object.prototype.hasOwnProperty.call(data, 'text')) {
          block.content = String(data.text || '')
        } else {
          block.content += String(data.delta || '')
        }
      }
      break
    }

    case AgentEventType.CONTENT_COMPLETED: {
      const turn = _turnForEvent(state, data)
      if (!turn) break
      const blockType = String(data.kind || '') === 'reasoning' ? 'thinking' : 'text'
      const key = _contentKey(turn, data)
      let block = key ? state._piContentBlocks[key] : null
      if (!block || block.type !== blockType) {
        block = _newBlock(turn, blockType)
        turn.blocks.push(block)
        state.blocks.push(block)
        if (key) state._piContentBlocks[key] = block
      }
      if (Object.prototype.hasOwnProperty.call(data, 'text')) {
        block.content = String(data.text || '')
      }
      block.status = 'done'
      break
    }

    case AgentEventType.TOOL_STARTED: {
      const existing = _findToolBlock(state, data.tool_call_id)
      if (existing) {
        if (data.tool_name) existing.name = String(data.tool_name)
        if (typeof data.tool_title === 'string' && data.tool_title) existing.tool_title = data.tool_title
        if (Object.prototype.hasOwnProperty.call(data, 'input')) existing.input = data.input ?? null
        existing.output = null
        existing.is_error = false
        delete existing.awaiting_approval
        delete existing.approval_status
        existing.status = 'streaming'
        break
      }
      const turn = _turnForEvent(state, data)
      if (!turn) break
      const block = _newBlock(turn, 'tool_use')
      block.id = String(data.tool_call_id || '')
      block.name = String(data.tool_name || 'Tool')
      if (typeof data.tool_title === 'string' && data.tool_title) block.tool_title = data.tool_title
      block.input = data.input ?? null
      turn.blocks.push(block)
      state.blocks.push(block)
      break
    }

    case AgentEventType.TOOL_COMPLETED: {
      const block = _findToolBlock(state, data.tool_call_id)
      if (block) {
        block.output = data.output ?? null
        block.is_error = Boolean(data.is_error)
        if (data.awaiting_approval) {
          block.awaiting_approval = true
          delete block.approval_status
        } else if (data.not_executed) {
          delete block.awaiting_approval
          block.approval_status = 'not_executed'
        } else {
          delete block.awaiting_approval
          delete block.approval_status
        }
        block.status = 'done'
      }
      break
    }

    case AgentEventType.TOOL_DENIED: {
      const block = _findToolBlock(state, data.tool_call_id)
      if (block) {
        block.output = String(data.reason || '工具调用被工作区边界策略拒绝')
        block.is_error = true
        block.status = 'done'
      }
      break
    }

    case AgentEventType.USAGE_UPDATED: {
      state.usage = data.usage ?? state.usage
      break
    }

    case AgentEventType.TURN_COMPLETED: {
      _finishTurn(_turnForEvent(state, data, false))
      break
    }

    case AgentEventType.RUN_FAILED: {
      state.status = 'error'
      const rawMessage = data.message || data.error_code || '执行出错'
      if (rawMessage === 'CELL_LOSS' || (data.error_code === 'CELL_LOSS' && (!data.message || data.message === 'CELL_LOSS'))) {
        state.errorText = '后台服务异常中断，请联系管理员'
      } else {
        state.errorText = String(rawMessage)
      }
      break
    }

    default:
      // Unknown types are ignored on purpose. Records written before
      // tool.progress was removed still carry it, and a stored event must never
      // be able to break replay of the events around it.
      break
  }

  if (state.blocks.length) state.startupPhase = ''

  if (TERMINAL_TYPES.has(type)) {
    state.startupPhase = ''
    // A suspended run is terminal too: leaving it 'streaming' would spin the
    // UI forever waiting for events that will never arrive.
    if (type !== AgentEventType.RUN_FAILED) {
      state.status = 'done'
    }
    for (const block of state.blocks) {
      if (block.status === 'streaming') block.status = 'done'
      if (block.type === 'tool_use' && block.awaiting_approval) {
        delete block.awaiting_approval
        block.approval_status = 'not_executed'
      }
    }
  }
}

function _currentTurn(state) {
  if (!state.turns.length) {
    // Tolerate a missing turn.started so a dropped event costs one grouping,
    // not the whole answer.
    const turn = { turnIndex: 0, blocks: [], status: 'streaming' }
    Object.defineProperty(turn, '_turnId', { value: '', writable: true, configurable: true, enumerable: false })
    state.turns.push(turn)
  }
  return state.turns[state.turns.length - 1]
}

/**
 * A block carrying every field the SDK path's blocks carry.
 *
 * turnIndex and blockIndex are not cosmetic: the chat template keys its v-for
 * on `block.blockIndex + '-' + ti` and derives the thinking-panel toggle id from
 * it. Omitting them makes every block in a turn share the key "undefined-0",
 * which makes Vue reuse the wrong DOM nodes and makes one thinking block's
 * toggle expand all of them.
 */
function _newBlock(turn, type) {
  return {
    turnIndex: turn.turnIndex ?? 0,
    blockIndex: turn.blocks.length,
    type,
    content: '',
    status: 'streaming',
    id: null,
    name: null,
    inputJson: '',
    input: null,
    output: null,
    is_error: false,
  }
}

function _turnForEvent(state, data, create = true) {
  const turnId = String(data?.turn_id || '')
  if (turnId && state._piTurns?.[turnId]) return state._piTurns[turnId]
  if (!create) return turnId ? null : state.turns.at(-1)
  const turn = _currentTurn(state)
  if (turnId && !turn._turnId) {
    turn._turnId = turnId
    state._piTurns[turnId] = turn
  }
  return turn
}

function _contentKey(turn, data) {
  const contentId = String(data?.content_id || '')
  return contentId ? `${String(turn?._turnId || data?.turn_id || '')}:${contentId}` : ''
}

function _removeInPlace(list, shouldRemove) {
  for (let i = list.length - 1; i >= 0; i -= 1) {
    if (shouldRemove(list[i])) list.splice(i, 1)
  }
}

function _finishTurn(turn) {
  if (!turn) return
  turn.status = 'done'
  for (const block of turn.blocks || []) {
    if (block.status === 'streaming') block.status = 'done'
  }
}

function _findToolBlock(state, toolCallId) {
  const id = String(toolCallId || '')
  if (!id) return null
  for (let i = state.blocks.length - 1; i >= 0; i -= 1) {
    const block = state.blocks[i]
    if (block.type === 'tool_use' && block.id === id) return block
  }
  return null
}
