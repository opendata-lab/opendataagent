import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest'
import { nextTick } from 'vue'
import { defineAgentConversation, DEFAULT_TAG } from '../element.js'

beforeAll(() => {
  defineAgentConversation()
})

const settle = async (ticks = 12) => {
  for (let i = 0; i < ticks; i += 1) await Promise.resolve()
  await nextTick()
}

const HISTORY = [
  { id: 'u-1', role: 'user', content: '最近 30 天的订单趋势' },
  {
    id: 'a-1',
    role: 'assistant',
    content: '订单量环比增长 12%。',
    created_at: '2026-09-22T09:05:00.000Z',
    feedback: ''
  }
]

const makeTransport = (over = {}) => ({
  loadConversation: vi.fn(async () => ({ messages: HISTORY.map((m) => ({ ...m })), run: null })),
  sendMessage: vi.fn(async () => ({ taskId: 't-1', status: 'running', detail: '' })),
  cancelRun: vi.fn(async () => ({ taskId: 't-1', status: 'cancelled', detail: '' })),
  submitInteraction: vi.fn(async () => {}),
  fileUrl: (p) => `/files/${p}`,
  streamEvents: async function* () {},
  ...over
})

const mount = async (transport) => {
  const el = document.createElement(DEFAULT_TAG)
  Object.assign(el, { endpoint: '/conv/a', transportFactory: () => transport })
  document.body.appendChild(el)
  await settle()
  return el
}

let writeText

beforeEach(() => {
  writeText = vi.fn(async () => {})
  vi.stubGlobal('navigator', { clipboard: { writeText } })
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('message actions', () => {
  it('copies the answer text', async () => {
    const el = await mount(makeTransport())

    el.shadowRoot.querySelector('.dac-message-assistant [data-action="copy"]').click()
    await settle()

    expect(writeText).toHaveBeenCalledWith('订单量环比增长 12%。')
    expect(el.shadowRoot.querySelector('.dac-message-assistant [data-action="copy"]').textContent).toContain('已复制')
    el.remove()
  })

  it('copies the user question', async () => {
    const el = await mount(makeTransport())

    el.shadowRoot.querySelector('.dac-message-user [data-action="copy"]').click()
    await settle()

    expect(writeText).toHaveBeenCalledWith('最近 30 天的订单趋势')
    expect(el.shadowRoot.querySelector('.dac-message-user [data-action="copy"]').textContent).toContain('已复制')
    el.remove()
  })

  it('renders the question creation time and the answer finish time from history', async () => {
    const el = await mount(makeTransport({
      loadConversation: async () => ({
        messages: [
          { id: 'u-1', role: 'user', content: 'hello', created_at: '2026-11-27T09:00:00' },
          {
            id: 'a-1', role: 'assistant', content: 'world', created_at: '2026-11-27T09:00:00',
            finished_at: '2026-11-27T09:05:00', updated_at: '2026-11-27T09:15:00',
          }
        ],
        run: null
      })
    }))

    expect(el.shadowRoot.querySelector('.dac-message-user .dac-time').textContent).toBe('09:00')
    const answerTime = el.shadowRoot.querySelector('.dac-message-assistant .dac-time')
    expect(answerTime.textContent).toBe('09:05')
    expect(answerTime.getAttribute('datetime')).toBe('2026-11-27T09:05:00')
    el.remove()
  })

  it('strips chart_spec json when copying assistant answer', async () => {
    const el = await mount(makeTransport({
      loadConversation: async () => ({
        messages: [
          { id: 'u-1', role: 'user', content: '画个图' },
          {
            id: 'a-1',
            role: 'assistant',
            content: '这是分析结果：\n```chart\n{"type":"bar","data":[{"x":"A","y":10}]}\n```\n以上是趋势。',
            created_at: '2026-09-22T09:05:00.000Z'
          }
        ],
        run: null
      })
    }))

    el.shadowRoot.querySelector('.dac-message-assistant [data-action="copy"]').click()
    await settle()

    expect(writeText).toHaveBeenCalledWith('这是分析结果：\n\n以上是趋势。')
    el.remove()
  })

  it('shows the time the answer arrived', async () => {
    const el = await mount(makeTransport())
    expect(el.shadowRoot.querySelector('.dac-time')).toBeTruthy()
    el.remove()
  })

  it('hides rating when the host has nowhere to store it', async () => {
    // Capability-driven: a host without submitFeedback gets no buttons rather
    // than buttons that quietly discard the answer.
    const el = await mount(makeTransport())
    expect(el.shadowRoot.querySelector('[data-action="like"]')).toBeNull()
    el.remove()
  })

  it('records a rating and reports it to the transport', async () => {
    const submitFeedback = vi.fn(async ({ feedback }) => ({ feedback }))
    const el = await mount(makeTransport({ submitFeedback }))

    el.shadowRoot.querySelector('[data-action="like"]').click()
    await settle()

    expect(submitFeedback).toHaveBeenCalledWith({ messageId: 'a-1', feedback: 'like' })
    expect(el.shadowRoot.querySelector('[data-action="like"]').getAttribute('aria-pressed')).toBe('true')
    expect(el.shadowRoot.querySelector('[data-action="like"] svg.dac-thumb')).not.toBeNull()
    expect(el.shadowRoot.querySelector('[data-action="like"]').classList.contains('is-on')).toBe(true)
    el.remove()
  })

  it('clears a rating when the same one is pressed again', async () => {
    const submitFeedback = vi.fn(async ({ feedback }) => ({ feedback }))
    const el = await mount(makeTransport({ submitFeedback }))

    el.shadowRoot.querySelector('[data-action="like"]').click()
    await settle()
    el.shadowRoot.querySelector('[data-action="like"]').click()
    await settle()

    expect(submitFeedback).toHaveBeenLastCalledWith({ messageId: 'a-1', feedback: '' })
    expect(el.shadowRoot.querySelector('[data-action="like"]').getAttribute('aria-pressed')).toBe('false')
    el.remove()
  })

  it('rolls the rating back when saving it fails', async () => {
    // A rating that failed to save looks exactly like one that saved. Without
    // the rollback the user has no way to know to press it again.
    const submitFeedback = vi.fn(async () => { throw new Error('保存失败') })
    const errors = []
    const el = await mount(makeTransport({ submitFeedback }))
    el.addEventListener('dataagent-error', (event) => errors.push(event.detail))

    el.shadowRoot.querySelector('[data-action="like"]').click()
    await settle()

    expect(el.shadowRoot.querySelector('[data-action="like"]').getAttribute('aria-pressed')).toBe('false')
    expect(errors).toHaveLength(1)
    el.remove()
  })

  it('emits dataagent-message-copied and dataagent-message-feedback observation events', async () => {
    const submitFeedback = vi.fn(async ({ feedback }) => ({ feedback }))
    const el = await mount(makeTransport({ submitFeedback }))
    const copiedEvents = []
    const feedbackEvents = []
    el.addEventListener('dataagent-message-copied', (e) => copiedEvents.push(e.detail))
    el.addEventListener('dataagent-message-feedback', (e) => feedbackEvents.push(e.detail))

    el.shadowRoot.querySelector('.dac-message-assistant [data-action="copy"]').click()
    await settle()
    expect(copiedEvents).toEqual([{ messageId: 'a-1', role: 'assistant' }])

    el.shadowRoot.querySelector('[data-action="like"]').click()
    await settle()
    expect(feedbackEvents).toEqual([{ messageId: 'a-1', feedback: 'like' }])

    el.remove()
  })
})

describe('deep linking', () => {
  it('brings a message into view by id, without the host touching the shadow root', async () => {
    const el = await mount(makeTransport())

    const found = await el.focusMessage('a-1')
    await settle()

    expect(found).toBe(true)
    expect(el.shadowRoot.querySelector('[data-message-id="a-1"]').classList.contains('is-focused')).toBe(true)
    el.remove()
  })

  it('reports when the message is not in this conversation', async () => {
    const el = await mount(makeTransport())
    expect(await el.focusMessage('missing')).toBe(false)
    el.remove()
  })

  it('registers CSS Custom Highlight ranges without mutating user bubble DOM and clears after 2s', async () => {
    const originalCSS = globalThis.CSS
    const originalHighlight = globalThis.Highlight
    const registry = new Map()
    class FakeHighlight {
      constructor(...ranges) { this.ranges = ranges }
    }
    globalThis.CSS = { highlights: registry }
    globalThis.Highlight = FakeHighlight
    try {
      const el = await mount(makeTransport({
        loadConversation: async () => ({
          messages: [
            { id: 'u-1', role: 'user', content: '查一下华东区退货率走势' },
            { id: 'a-1', role: 'assistant', content: '华东区退货率环比上升 1.8%' },
          ],
          run: null,
        }),
      }))
      const bubble = el.shadowRoot.querySelector('[data-message-id="u-1"] .dac-bubble')
      const originalChildNodes = bubble.childNodes.length

      vi.useFakeTimers()
      const found = await el.focusMessage('u-1', { query: '退货率' })
      expect(found).toBe(true)
      expect(bubble.childNodes.length).toBe(originalChildNodes)
      expect(bubble.querySelector('mark')).toBeNull()
      expect(registry.has('dac-search')).toBe(true)
      expect(registry.get('dac-search').ranges).toHaveLength(1)
      expect(registry.get('dac-search').ranges[0].toString()).toBe('退货率')

      vi.advanceTimersByTime(2000)
      expect(registry.has('dac-search')).toBe(false)
      expect(el.shadowRoot.querySelector('[data-message-id="u-1"]').classList.contains('is-focused')).toBe(false)
      vi.useRealTimers()
      el.remove()
    } finally {
      globalThis.CSS = originalCSS
      globalThis.Highlight = originalHighlight
    }
  })

  it('falls back to message ring highlight when CSS.highlights is unavailable', async () => {
    const originalCSS = globalThis.CSS
    globalThis.CSS = undefined
    try {
      const el = await mount(makeTransport())
      const found = await el.focusMessage('a-1', { query: 'first' })
      expect(found).toBe(true)
      expect(el.shadowRoot.querySelector('[data-message-id="a-1"]').classList.contains('is-focused')).toBe(true)
      el.remove()
    } finally {
      globalThis.CSS = originalCSS
    }
  })
})
