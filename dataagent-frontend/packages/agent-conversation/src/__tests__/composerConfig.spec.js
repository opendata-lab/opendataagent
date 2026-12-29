import { describe, it, expect, vi, beforeAll, afterEach } from 'vitest'
import { nextTick } from 'vue'
import { pickOption, pickedValue } from './pickerHelpers.js'
import { defineAgentConversation, DEFAULT_TAG } from '../element.js'
import { buildCommands } from '../core/slashCommands.js'

beforeAll(() => {
  defineAgentConversation()
})

afterEach(async () => {
  for (const el of document.body.querySelectorAll(DEFAULT_TAG)) {
    el.remove()
  }
  // Let Vue unmount the custom elements before jsdom tears down the document.
  await nextTick()
})

const settle = async (ticks = 12) => {
  for (let i = 0; i < ticks; i += 1) await Promise.resolve()
  await nextTick()
}

const makeTransport = (over = {}) => ({
  loadConversation: vi.fn(async () => ({ messages: [], run: null })),
  sendMessage: vi.fn(async () => ({ taskId: 't-1', status: 'running', detail: '' })),
  cancelRun: vi.fn(async () => ({ taskId: 't-1', status: 'cancelled', detail: '' })),
  submitInteraction: vi.fn(async () => {}),
  fileUrl: (p) => `/files/${p}`,
  streamEvents: async function* () {},
  ...over
})

const CONFIG = {
  // The exact shapes NL2SqlChatV2 already holds: `settings.providers` from the
  // runtime config, PERMISSION_MODE_OPTIONS, and buildCommands() output. A host
  // passes what it has; nothing here needs an adapter.
  providers: [
    { provider_id: 'anthropic', models: ['sonnet', 'opus'] },
    { provider_id: 'deepseek', models: ['v4-pro'] }
  ],
  permissionModes: [
    { value: 'default', label: 'Default', desc: '写操作前确认' },
    { value: 'bypassPermissions', label: 'Bypass permissions' }
  ],
  slashCommands: buildCommands(['compact', 'clear', 'cost']),
  suggestions: ['分析最近 30 天的订单趋势']
}

const mount = async (assign = {}) => {
  const el = document.createElement(DEFAULT_TAG)
  Object.assign(el, { endpoint: '/conv/a', ...assign })
  document.body.appendChild(el)
  await settle()
  return el
}

const key = (el, init) => {
  const input = el.shadowRoot.querySelector('.dac-input')
  const event = new KeyboardEvent('keydown', { cancelable: true, bubbles: true, ...init })
  input.dispatchEvent(event)
  return event
}

const items = (el) => [...el.shadowRoot.querySelectorAll('.dac-slash-item')]

/**
 * Type into the composer the way a person does.
 *
 * The menu opens on input, not on the draft changing: setting `element.value`
 * from host code is not typing, and should not pop a command menu over the
 * conversation.
 */
const type = async (el, text) => {
  const input = el.shadowRoot.querySelector('.dac-input')
  input.value = text
  input.dispatchEvent(new Event('input'))
  await settle()
}

const chooseModel = async (el, value) => {
  el.shadowRoot.querySelector('[data-control="model"]').click()
  await settle()
  el.shadowRoot.querySelector(`[data-value="${value}"]`).click()
  await settle()
}

describe('composer configuration', () => {
  it('renders nothing extra when the host configures nothing', async () => {
    // Capability-driven: OntoFoundry has one model and no slash commands, and
    // must not inherit a picker with nothing in it.
    const el = await mount({ transportFactory: () => makeTransport() })

    expect(el.shadowRoot.querySelector('[data-control="model"]')).toBeNull()
    expect(el.shadowRoot.querySelector('[data-control="permission-mode"]')).toBeNull()
    expect(el.shadowRoot.querySelector('.dac-suggestions')).toBeNull()
    el.remove()
  })

  it('withholds the controls the host switches off, keeping the rest', async () => {
    // OntoFoundry's case: the platform picks the model and there is nothing to
    // upload through the chat, but the permission mode still belongs to the
    // person driving the run.
    const el = await mount({
      transportFactory: () => makeTransport({ uploadFiles: vi.fn(async () => []) }),
      composerConfig: { ...CONFIG, controls: { attach: false, model: false } }
    })

    expect(el.shadowRoot.querySelector('[data-action="attach"]')).toBeNull()
    expect(el.shadowRoot.querySelector('input[type="file"]')).toBeNull()
    expect(el.shadowRoot.querySelector('[data-control="model"]')).toBeNull()
    expect(el.shadowRoot.querySelector('[data-control="permission-mode"]')).not.toBeNull()
    el.remove()
  })

  it('still sends the configured model when its picker is hidden', async () => {
    // Hiding the picker withholds the choice, not the model: a run with no
    // model is a run the backend rejects.
    const transport = makeTransport()
    const el = await mount({
      transportFactory: () => transport,
      composerConfig: {
        ...CONFIG,
        default_provider_id: 'deepseek',
        default_model: 'v4-pro',
        controls: { model: false }
      }
    })

    await el.sendMessage('开始建模')
    await settle()

    expect(transport.sendMessage.mock.calls[0][0].settings).toMatchObject({
      provider_id: 'deepseek',
      model: 'v4-pro'
    })
    el.remove()
  })

  it('sends the current model and permission mode with the message', async () => {
    const transport = makeTransport()
    const el = await mount({ transportFactory: () => transport, composerConfig: CONFIG })

    await chooseModel(el, 'deepseek::v4-pro')

    await el.sendMessage('开始建模')
    await settle()

    expect(transport.sendMessage).toHaveBeenCalledWith(expect.objectContaining({
      content: '开始建模',
      settings: { provider_id: 'deepseek', model: 'v4-pro', permission_mode: 'default' }
    }))
    el.remove()
  })

  it('defaults to the first option the host offers', async () => {
    // An unset value would send a message with no model while the picker
    // plainly shows one selected.
    const transport = makeTransport()
    const el = await mount({ transportFactory: () => transport, composerConfig: CONFIG })

    await el.sendMessage('你好')
    await settle()

    expect(transport.sendMessage.mock.calls[0][0].settings).toEqual({
      provider_id: 'anthropic', model: 'sonnet', permission_mode: 'default'
    })
    el.remove()
  })

  it('uses the runtime configured provider and model instead of array order', async () => {
    const transport = makeTransport()
    const el = await mount({
      transportFactory: () => transport,
      composerConfig: {
        ...CONFIG,
        default_provider_id: 'deepseek',
        default_model: 'v4-pro'
      }
    })

    await el.sendMessage('你好')
    await settle()

    expect(transport.sendMessage.mock.calls[0][0].settings).toEqual({
      provider_id: 'deepseek', model: 'v4-pro', permission_mode: 'default'
    })
    el.remove()
  })

  it('excludes disabled runtime providers before choosing the default', async () => {
    const transport = makeTransport()
    const el = await mount({
      transportFactory: () => transport,
      composerConfig: {
        providers: [
          { provider_id: 'disabled', models: ['old-model'], enabled: false },
          { provider_id: 'ready', models: ['live-model'], enabled: true },
        ],
        default_provider_id: 'disabled',
        default_model: 'old-model',
      }
    })

    el.shadowRoot.querySelector('[data-control="model"]').click()
    await settle()
    const options = [...el.shadowRoot.querySelectorAll('.dac-option-menu [role="option"]')]
    expect(options.map((option) => option.dataset.value)).toEqual(['ready::live-model'])

    await el.sendMessage('你好')
    await settle()

    expect(transport.sendMessage).toHaveBeenCalledWith(expect.objectContaining({
      settings: { provider_id: 'ready', model: 'live-model' }
    }))
    el.remove()
  })

  it('blocks suggestions, typing and programmatic send when an explicit provider list has no model', async () => {
    const transport = makeTransport()
    const el = await mount({
      transportFactory: () => transport,
      composerConfig: {
        providers: [{ provider_id: 'disabled', models: ['old-model'], enabled: false }],
        suggestions: ['分析订单'],
      }
    })

    expect(el.shadowRoot.querySelector('.dac-input').disabled).toBe(true)
    expect(el.shadowRoot.querySelector('.dac-send').disabled).toBe(true)
    expect(el.shadowRoot.querySelector('.dac-suggestion').disabled).toBe(true)

    await el.sendMessage('不应发送')
    await settle()

    expect(transport.sendMessage).not.toHaveBeenCalled()
    el.remove()
  })

  it('still sends when providers are omitted for a fixed-model host', async () => {
    const transport = makeTransport()
    const el = await mount({ transportFactory: () => transport, composerConfig: {} })

    expect(el.shadowRoot.querySelector('.dac-input').disabled).toBe(false)
    await el.sendMessage('使用宿主固定模型')
    await settle()

    expect(transport.sendMessage).toHaveBeenCalledWith(expect.objectContaining({
      content: '使用宿主固定模型'
    }))
    el.remove()
  })

  it('offers the host openers only while the conversation is empty', async () => {
    const transport = makeTransport()
    const el = await mount({ transportFactory: () => transport, composerConfig: CONFIG })

    const suggestion = el.shadowRoot.querySelector('.dac-suggestion')
    expect(suggestion.textContent).toContain('订单趋势')

    suggestion.click()
    await settle()

    expect(transport.sendMessage).toHaveBeenCalledWith(
      expect.objectContaining({ content: '分析最近 30 天的订单趋势' })
    )
    expect(el.shadowRoot.querySelector('.dac-suggestions')).toBeNull()
    el.remove()
  })
})

describe('custom model picker', () => {
  it('supports keyboard selection, Escape and outside click without a native select', async () => {
    const el = await mount({ transportFactory: () => makeTransport(), composerConfig: CONFIG })
    const trigger = el.shadowRoot.querySelector('[data-control="model"]')
    expect(trigger.tagName).toBe('BUTTON')
    trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }))
    await settle()
    const first = el.shadowRoot.querySelector('[data-value="anthropic::sonnet"]')
    first.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }))
    await settle()
    el.shadowRoot.querySelector('[data-value="anthropic::opus"]').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
    await settle()
    expect(trigger.textContent).toContain('opus')
    expect(trigger.getAttribute('aria-expanded')).toBe('false')
    trigger.click()
    await settle()
    trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await settle()
    expect(el.shadowRoot.querySelector('.dac-option-menu')).toBeNull()
    trigger.click()
    await settle()
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true, composed: true }))
    await settle()
    expect(el.shadowRoot.querySelector('.dac-option-menu')).toBeNull()
    el.remove()
  })
})

describe('slash commands', () => {
  it('allows ordinary typing and editing without submitting a message', async () => {
    const transport = makeTransport()
    const el = await mount({ transportFactory: () => transport, composerConfig: CONFIG })
    await type(el, '问题')
    for (const name of ['/', 'a', 'Backspace', 'Delete', 'ArrowLeft', 'ArrowRight', 'Tab']) {
      expect(key(el, { key: name }).defaultPrevented).toBe(false)
      await settle()
      expect(el.value).toBe('问题')
      expect(transport.sendMessage).not.toHaveBeenCalled()
    }
    await type(el, '/')
    expect(items(el)).toHaveLength(3)
    expect(key(el, { key: 'c' }).defaultPrevented).toBe(false)
    await type(el, '/comp')
    expect(items(el)).toHaveLength(1)
    expect(transport.sendMessage).not.toHaveBeenCalled()
    key(el, { key: 'Enter' })
    await settle()
    expect(el.value).toBe('/compact ')
    expect(transport.sendMessage).not.toHaveBeenCalled()
    key(el, { key: 'Enter' })
    await settle()
    expect(transport.sendMessage).toHaveBeenCalledTimes(1)
    el.remove()
  })

  it('stays hidden when the host supplies none', async () => {
    const el = await mount({ transportFactory: () => makeTransport() })
    await type(el, '/comp')

    expect(el.shadowRoot.querySelector('.dac-slash')).toBeNull()
    el.remove()
  })

  it('filters as the user types', async () => {
    const el = await mount({ transportFactory: () => makeTransport(), composerConfig: CONFIG })

    await type(el, '/c')
    expect(items(el).map((n) => n.textContent)).toHaveLength(3)

    await type(el, '/co')
    expect(items(el)).toHaveLength(2)

    await type(el, '/comp')
    expect(items(el)).toHaveLength(1)
    el.remove()
  })

  it('does not open for prose that merely contains a slash', async () => {
    const el = await mount({ transportFactory: () => makeTransport(), composerConfig: CONFIG })
    await type(el, '统计 2026/09 的订单')

    expect(el.shadowRoot.querySelector('.dac-slash')).toBeNull()
    el.remove()
  })

  it('moves through the list and accepts with Enter instead of sending', async () => {
    const transport = makeTransport()
    const el = await mount({ transportFactory: () => transport, composerConfig: CONFIG })

    await type(el, '/c')
    key(el, { key: 'ArrowDown' })
    await settle()
    expect(items(el)[1].classList.contains('is-active')).toBe(true)

    key(el, { key: 'Enter' })
    await settle()

    expect(el.value).toBe('/clear ')
    expect(transport.sendMessage).not.toHaveBeenCalled()
    el.remove()
  })

  it('leaves Enter alone while an IME candidate is open', async () => {
    // Enter has three meanings in this input. Committing a Chinese candidate
    // must never be read as picking a command.
    const el = await mount({ transportFactory: () => makeTransport(), composerConfig: CONFIG })
    await type(el, '/c')

    const event = key(el, { key: 'Enter', keyCode: 229 })
    await settle()

    expect(event.defaultPrevented).toBe(false)
    expect(el.value).toBe('/c')
    el.remove()
  })

  it('closes on Escape and reopens when the user keeps typing', async () => {
    const el = await mount({ transportFactory: () => makeTransport(), composerConfig: CONFIG })

    await type(el, '/c')
    key(el, { key: 'Escape' })
    await settle()
    expect(el.shadowRoot.querySelector('.dac-slash')).toBeNull()

    await type(el, '/cl')
    expect(el.shadowRoot.querySelector('.dac-slash')).toBeTruthy()
    el.remove()
  })

  it('accepts a command by clicking it', async () => {
    const el = await mount({ transportFactory: () => makeTransport(), composerConfig: CONFIG })
    await type(el, '/co')

    items(el)[1].dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))
    await settle()

    expect(el.value).toBe('/cost ')
    el.remove()
  })
})

describe('slash behaviour matches the shells it replaces', () => {
  it('matches anywhere in the name, not just the start', async () => {
    // The existing menu filters by case-insensitive substring. A prefix-only
    // match silently drops commands a user is used to finding by their middle
    // (`/example-platform-tools` typed as "platform").
    const el = await mount({ transportFactory: () => makeTransport(), composerConfig: CONFIG })
    await type(el, '/ost')

    expect(items(el)).toHaveLength(1)
    expect(items(el)[0].textContent).toContain('/cost')
    el.remove()
  })

  it('accepts with Tab as well as Enter', async () => {
    const el = await mount({ transportFactory: () => makeTransport(), composerConfig: CONFIG })
    await type(el, '/comp')
    key(el, { key: 'Tab' })
    await settle()

    expect(el.value).toBe('/compact ')
    el.remove()
  })

  it('follows the pointer, so clicking picks what is highlighted', async () => {
    const el = await mount({ transportFactory: () => makeTransport(), composerConfig: CONFIG })
    await type(el, '/c')

    items(el)[2].dispatchEvent(new MouseEvent('mouseenter', { bubbles: true }))
    await settle()
    expect(items(el)[2].classList.contains('is-active')).toBe(true)

    key(el, { key: 'Enter' })
    await settle()
    expect(el.value).toBe('/cost ')
    el.remove()
  })

  it('shows the hint the shells show for built-ins', async () => {
    const el = await mount({ transportFactory: () => makeTransport(), composerConfig: CONFIG })
    await type(el, '/compact')

    expect(items(el)[0].textContent).toContain('压缩对话历史')
    el.remove()
  })
})

describe('composer layout', () => {
  it('puts attach and permission on the left, model, context ring and send on the right', async () => {
    const transport = makeTransport({
      loadConversation: vi.fn(async () => ({
        messages: [{ id: 'a1', role: 'assistant', content: '好', status: 'finished', usage: { context_tokens: 64000 } }],
        run: null,
      })),
    })
    const el = await mount({
      transportFactory: () => transport,
      composerConfig: {
        ...CONFIG,
        providers: CONFIG.providers.map((p) => ({ ...p, context_windows: Object.fromEntries((p.models || []).map((m) => [m, 256000])) })),
      },
    })
    const left = el.shadowRoot.querySelector('[part~="actions"]')
    const right = el.shadowRoot.querySelector('[part~="side"]')
    expect(left.querySelector('[data-control="permission-mode"]')).not.toBeNull()
    expect(right.querySelector('[data-control="model"]')).not.toBeNull()
    expect(right.querySelector('[part~="context-ring"]')).not.toBeNull()
    expect(right.querySelector('[part~="send-button"]')).not.toBeNull()
    expect(left.querySelector('[data-control="model"]')).toBeNull()
    // Closed pickers show an icon and the option's short text, not a native select.
    expect(el.shadowRoot.querySelector('select')).toBeNull()
    expect(left.querySelector('[data-control="permission-mode"] .dac-option-icon svg')).not.toBeNull()
    expect(right.querySelector('[data-control="model"] .dac-option-icon svg')).not.toBeNull()
  })
})

describe('permission mode', () => {
  it('persists the choice when the host can store it', async () => {
    const setPermissionMode = vi.fn(async () => {})
    const transport = makeTransport({ setPermissionMode })
    const el = await mount({ transportFactory: () => transport, composerConfig: CONFIG })

    await pickOption(el.shadowRoot, 'permission-mode', 'bypassPermissions')
    await settle()

    expect(setPermissionMode).toHaveBeenCalledWith('bypassPermissions')
    expect(pickedValue(el.shadowRoot, 'permission-mode')).toBe('bypassPermissions')
    el.remove()
  })

  it('rolls back when the save fails', async () => {
    // The shell showed a toast and kept the new value on screen, so the picker
    // claimed a mode the server had not accepted and the next run quietly used
    // the old one.
    const transport = makeTransport({
      setPermissionMode: vi.fn(async () => { throw new Error('保存失败') })
    })
    const errors = []
    const el = await mount({ transportFactory: () => transport, composerConfig: CONFIG })
    el.addEventListener('dataagent-error', (event) => errors.push(event.detail))

    await pickOption(el.shadowRoot, 'permission-mode', 'bypassPermissions')
    await settle()

    expect(pickedValue(el.shadowRoot, 'permission-mode')).toBe('default')
    expect(errors).toHaveLength(1)
    el.remove()
  })

  it('shows the mode this conversation was saved with', async () => {
    // Switching conversations must not leave the previous one's mode selected.
    const el = await mount({
      transportFactory: () => makeTransport(),
      composerConfig: { ...CONFIG, permissionMode: 'bypassPermissions' }
    })

    expect(pickedValue(el.shadowRoot, 'permission-mode'))
      .toBe('bypassPermissions')
    el.remove()
  })

  it('still works when the host cannot persist it', async () => {
    const transport = makeTransport()
    const el = await mount({ transportFactory: () => transport, composerConfig: CONFIG })

    await pickOption(el.shadowRoot, 'permission-mode', 'bypassPermissions')
    await settle()

    await el.sendMessage('开始')
    await settle()

    expect(transport.sendMessage.mock.calls[0][0].settings.permission_mode)
      .toBe('bypassPermissions')
    el.remove()
  })
})

describe('textarea auto-resize', () => {
  it('starts at rows=1 and auto-resizes up to 160px', async () => {
    const el = await mount({ transportFactory: () => makeTransport() })
    const textarea = el.shadowRoot.querySelector('.dac-input')

    expect(textarea.getAttribute('rows')).toBe('1')

    // Simulate multi-line input expanding scrollHeight
    Object.defineProperty(textarea, 'scrollHeight', { value: 120, configurable: true, writable: true })
    textarea.value = 'line 1\nline 2\nline 3'
    textarea.dispatchEvent(new Event('input'))
    await settle()
    await new Promise(requestAnimationFrame)

    expect(textarea.style.height).toBe('120px')

    // Very long input capped at 160px
    textarea.scrollHeight = 300
    textarea.value = '更多输入\n'.repeat(20)
    textarea.dispatchEvent(new Event('input'))
    await settle()
    await new Promise(requestAnimationFrame)

    expect(textarea.style.height).toBe('160px')

    // Cleared content shrinks back down
    textarea.scrollHeight = 38
    textarea.value = ''
    textarea.dispatchEvent(new Event('input'))
    await settle()
    await new Promise(requestAnimationFrame)

    expect(textarea.style.height).toBe('38px')

    el.remove()
  })
})

describe('after a plan is approved', () => {
  const MODES = [
    { value: 'plan', label: '计划' },
    { value: 'default', label: '执行' },
    { value: 'acceptEdits', label: '自动接受编辑' },
  ]
  const planRun = (submitInteraction = vi.fn(async () => {})) => makeTransport({
    submitInteraction,
    streamEvents: async function* () {
      yield { type: 'event', seqId: 1, event: { record_type: 'stream', data: { type: 'message_start', usage: {} } } }
      yield {
        type: 'event',
        seqId: 2,
        event: {
          record_type: 'permission_request',
          data: { request_id: 'plan-1', tool_name: 'ExitPlanMode', risk_level: 'plan', summary: '# 计划\n1. 抽取订单' },
        },
      }
      await new Promise(() => {})
    },
  })
  const approve = async (el) => {
    const button = el.shadowRoot.querySelector('.dac-plan-choice.primary')
    expect(button, 'the plan card must offer approval').toBeTruthy()
    button.click()
    await flush()
  }
  const picker = (el) => el.shadowRoot.querySelector('[data-control="permission-mode"]')
  // Streamed events are flushed on a timer, not a microtask.
  const flush = async () => {
    await settle()
    await new Promise((resolve) => setTimeout(resolve, 20))
    await settle()
  }

  it('moves the picker to acceptEdits without saving it', async () => {
    const transport = { ...planRun(), setPermissionMode: vi.fn(async () => {}) }
    const el = await mount({ transportFactory: () => transport, composerConfig: { permissionModes: MODES, permissionMode: 'plan' } })
    await el.sendMessage('建模')
    await flush()

    await approve(el)
    expect(transport.submitInteraction).toHaveBeenCalledWith(expect.objectContaining({ requestId: 'plan-1', payload: { decision: 'allow' } }))
    expect(picker(el).getAttribute('data-value')).toBe('acceptEdits')
    expect(transport.setPermissionMode).not.toHaveBeenCalled()
    el.remove()
  })

  it('keeps the new conversation permission mode when an earlier approval resolves', async () => {
    let resolveApproval
    const approval = new Promise((resolve) => { resolveApproval = resolve })
    const first = planRun(vi.fn(() => approval))
    const second = makeTransport()
    const el = await mount({
      transportFactory: (endpoint) => endpoint === '/conv/a' ? first : second,
      composerConfig: { permissionModes: MODES, permissionMode: 'plan' },
    })
    try {
      await el.sendMessage('建模')
      await flush()
      await approve(el)
      expect(first.submitInteraction).toHaveBeenCalledTimes(1)

      el.composerConfig = { permissionModes: MODES, permissionMode: 'default' }
      el.endpoint = '/conv/b'
      await settle()
      expect(second.loadConversation).toHaveBeenCalledTimes(1)
      expect(picker(el).getAttribute('data-value')).toBe('default')

      resolveApproval()
      await settle()
      expect(picker(el).getAttribute('data-value')).toBe('default')
    } finally {
      el.remove()
    }
  })

  it('keeps the picker when the approval fails', async () => {
    const transport = planRun(vi.fn(async () => { throw new Error('offline') }))
    const el = await mount({ transportFactory: () => transport, composerConfig: { permissionModes: MODES, permissionMode: 'plan' } })
    await el.sendMessage('建模')
    await flush()

    await approve(el)
    expect(picker(el).getAttribute('data-value')).toBe('plan')
    el.remove()
  })

  it('keeps acceptEdits across unrelated composerConfig object refreshes, and restores saved mode on switch', async () => {
    const transport = { ...planRun(), setPermissionMode: vi.fn(async () => {}) }
    const el = await mount({ transportFactory: () => transport, composerConfig: { permissionModes: MODES, permissionMode: 'plan' } })
    await el.sendMessage('建模')
    await flush()

    await approve(el)
    expect(picker(el).getAttribute('data-value')).toBe('acceptEdits')

    // Host recomputes composerConfig with a fresh object (e.g. after topic list refresh)
    el.composerConfig = { permissionModes: MODES, permissionMode: 'plan', suggestions: ['新推荐'] }
    await settle()
    expect(picker(el).getAttribute('data-value')).toBe('acceptEdits')

    // Switching to another conversation whose saved mode is also 'plan' restores 'plan'
    el.endpoint = '/conv/b'
    await settle()
    expect(picker(el).getAttribute('data-value')).toBe('plan')
    el.remove()
  })

  it('keeps the picker when the host does not offer acceptEdits', async () => {
    const transport = planRun()
    const modes = MODES.filter((item) => item.value !== 'acceptEdits')
    const el = await mount({ transportFactory: () => transport, composerConfig: { permissionModes: modes, permissionMode: 'plan' } })
    await el.sendMessage('建模')
    await flush()

    await approve(el)
    expect(picker(el).getAttribute('data-value')).toBe('plan')
    el.remove()
  })
})

describe('main-assistant composer mentions, quote bar, and child reply bar', () => {
  const MENTION_AGENTS = [
    { agent_id: 'agent_sales', name: '销售问数', description: '订单与退货' },
    { agent_id: 'agent_finance', name: '财务问数', description: '成本与入账' },
  ]

  it('opens @ mention list, sends targetAgentId once, and clears for the next turn', async () => {
    const transport = makeTransport({
      streamEvents: async function* () {
        yield { type: 'terminal', run: { taskId: 't-1', status: 'finished', detail: '' } }
      },
    })
    const el = await mount({
      transportFactory: () => transport,
      composerConfig: { ...CONFIG, mentionAgents: MENTION_AGENTS },
    })

    await type(el, '@财')
    const menuItems = [...el.shadowRoot.querySelectorAll('.dac-mention-item')]
    expect(menuItems).toHaveLength(1)
    expect(menuItems[0].textContent).toContain('财务问数')
    key(el, { key: 'Enter' })
    await settle()

    expect(el.shadowRoot.querySelector('.dac-target-chip')?.textContent).toContain('@财务问数')
    await type(el, '11 月成本是多少')
    key(el, { key: 'Enter' })
    await settle()

    expect(transport.sendMessage).toHaveBeenCalledWith(expect.objectContaining({
      content: '11 月成本是多少',
      targetAgentId: 'agent_finance',
    }))
    // Cleared for next turn
    expect(el.shadowRoot.querySelector('.dac-target-chip')).toBeNull()
    await type(el, '上月华东退货率')
    key(el, { key: 'Enter' })
    await settle()
    expect(transport.sendMessage.mock.calls[1][0].targetAgentId).toBeUndefined()
    el.remove()
  })

  it('shows removable quote bar and child reply bar', async () => {
    const transport = makeTransport()
    const cleared = []
    const replied = []
    const el = await mount({
      transportFactory: () => transport,
      composerConfig: {
        ...CONFIG,
        quotedTopic: { topic_id: 'child-1', title: '华东退货率', agent_name: '销售问数' },
      },
    })
    el.addEventListener('dataagent-clear-quote', () => cleared.push(true))
    el.addEventListener('dataagent-reply-child', () => replied.push(true))

    expect(el.shadowRoot.querySelector('.dac-quote-bar')?.textContent).toContain('销售问数 · 华东退货率')
    el.shadowRoot.querySelector('.dac-quote-clear').click()
    await settle()
    expect(cleared).toHaveLength(1)

    el.composerConfig = { ...CONFIG, replyTarget: { parent_topic_id: 'parent-1', agent_name: '销售问数' } }
    await settle()
    expect(el.shadowRoot.querySelector('.dac-input')).toBeNull()
    el.shadowRoot.querySelector('[part~="child-reply-button"]').click()
    await settle()
    expect(replied).toHaveLength(1)
    el.remove()
  })
})
