import { describe, it, expect, vi, beforeAll } from 'vitest'
import { nextTick } from 'vue'
import { defineAgentConversation, DEFAULT_TAG } from '../element.js'
import { ConversationError } from '../transport/errors.js'

beforeAll(() => {
  defineAgentConversation()
})

const settle = async (ticks = 12) => {
  for (let i = 0; i < ticks; i += 1) await Promise.resolve()
  await new Promise((resolve) => setTimeout(resolve, 20))
  for (let i = 0; i < ticks; i += 1) await Promise.resolve()
  await nextTick()
}

/**
 * A transport whose runs stay open until the test ends them, so the element
 * is "running" while the test queues messages.
 */
const makeTransport = () => {
  const ends = new Map()
  let next = 0
  const transport = {
    loadConversation: vi.fn(async () => ({ messages: [], run: null })),
    sendMessage: vi.fn(async () => ({ taskId: `t-${++next}`, status: 'running', detail: '' })),
    cancelRun: vi.fn(async ({ taskId }) => {
      ends.get(taskId)?.('cancelled')
      return { taskId, status: 'cancelled', detail: '' }
    }),
    submitInteraction: vi.fn(async () => {}),
    fileUrl: (p) => `/files/${p}`,
    streamEvents: async function* ({ taskId }) {
      const status = await new Promise((resolve) => ends.set(taskId, resolve))
      yield { type: 'terminal', run: { taskId, status, detail: '' } }
    },
  }
  return { transport, end: (taskId, status = 'finished') => ends.get(taskId)?.(status) }
}

const mount = (transport) => {
  const el = document.createElement(DEFAULT_TAG)
  Object.assign(el, { endpoint: '/conv/q', transportFactory: () => transport })
  document.body.appendChild(el)
  return el
}

const type = async (el, text) => {
  el.value = text
  await settle()
}
const sendButton = (el) => el.shadowRoot.querySelector('[part~="send-button"]')
const queueTexts = (el) => [...el.shadowRoot.querySelectorAll('[part~="queue-item"] .dac-queue-text')].map((n) => n.textContent)
const sentContents = (transport) => transport.sendMessage.mock.calls.map(([request]) => request.content)

describe('message queue', () => {
  it('queues while a run is active and sends after it finishes', async () => {
    const { transport, end } = makeTransport()
    const el = mount(transport)
    await settle()

    await type(el, '第一条')
    sendButton(el).click()
    await settle()
    expect(sentContents(transport)).toEqual(['第一条'])

    await type(el, '第二条')
    expect(sendButton(el).getAttribute('title')).toBe('加入队列')
    sendButton(el).click()
    await settle()
    await type(el, '第三条')
    sendButton(el).click()
    await settle()

    expect(sentContents(transport)).toEqual(['第一条'])
    expect(queueTexts(el)).toEqual(['第二条', '第三条'])
    expect(el.value).toBe('')

    end('t-1')
    await settle()
    expect(sentContents(transport)).toEqual(['第一条', '第二条'])
    expect(queueTexts(el)).toEqual(['第三条'])

    end('t-2')
    await settle()
    expect(sentContents(transport)).toEqual(['第一条', '第二条', '第三条'])
    expect(queueTexts(el)).toEqual([])
    el.remove()
  })

  it('立即 stops the running task and sends that message next', async () => {
    const { transport } = makeTransport()
    const el = mount(transport)
    await settle()

    await type(el, '开始')
    sendButton(el).click()
    await settle()
    for (const text of ['甲', '乙']) {
      await type(el, text)
      sendButton(el).click()
      await settle()
    }

    const items = el.shadowRoot.querySelectorAll('[part~="queue-send-now"]')
    items[1].click()
    await settle()

    expect(transport.cancelRun).toHaveBeenCalledWith({ taskId: 't-1' })
    expect(sentContents(transport)).toEqual(['开始', '乙'])
    expect(queueTexts(el)).toEqual(['甲'])
    el.remove()
  })

  it('pauses after a failed run instead of sending into it', async () => {
    const { transport, end } = makeTransport()
    const el = mount(transport)
    await settle()

    await type(el, '开始')
    sendButton(el).click()
    await settle()
    await type(el, '后续')
    sendButton(el).click()
    await settle()

    end('t-1', 'failed')
    await settle()
    expect(sentContents(transport)).toEqual(['开始'])
    expect(el.shadowRoot.querySelector('.dac-queue-paused')).not.toBeNull()

    el.shadowRoot.querySelector('[part~="queue-send-now"]').click()
    await settle()
    expect(sentContents(transport)).toEqual(['开始', '后续'])
    el.remove()
  })

  it('edit puts a queued message back into the input; remove drops it', async () => {
    const { transport } = makeTransport()
    const el = mount(transport)
    await settle()

    await type(el, '开始')
    sendButton(el).click()
    await settle()
    for (const text of ['改这条', '删这条']) {
      await type(el, text)
      sendButton(el).click()
      await settle()
    }

    el.shadowRoot.querySelectorAll('[part~="queue-remove"]')[1].click()
    await settle()
    el.shadowRoot.querySelector('[part~="queue-edit"]').click()
    await settle()
    expect(queueTexts(el)).toEqual([])
    expect(el.value).toBe('改这条')
    el.remove()
  })

  it('retries a queued send while the host answers 409 busy, without reporting an error', async () => {
    const { transport, end } = makeTransport()
    const busy = new ConversationError('conversation_unavailable', '上一轮结果还在处理，请稍候', '', 409)
    const el = mount(transport)
    const errors = []
    el.addEventListener('dataagent-error', (event) => errors.push(event.detail))
    await settle()

    await type(el, '开始')
    sendButton(el).click()
    await settle()
    await type(el, '排队')
    sendButton(el).click()
    await settle()

    const original = transport.sendMessage.getMockImplementation()
    transport.sendMessage.mockImplementationOnce(async () => { throw busy })
    transport.sendMessage.mockImplementation(original)
    end('t-1')
    await settle()
    expect(sentContents(transport)).toEqual(['开始', '排队'])
    expect(queueTexts(el)).toEqual(['排队'])

    await new Promise((resolve) => setTimeout(resolve, 1100))
    await settle()
    expect(sentContents(transport)).toEqual(['开始', '排队', '排队'])
    expect(queueTexts(el)).toEqual([])
    expect(errors).toEqual([])
    el.remove()
  })

  it('edit restores queued attachments as well as text, and blocks edit when attachments are staged', async () => {
    const { transport } = makeTransport()
    transport.uploadFiles = vi.fn(async (files) => files.map((f) => ({ name: f.name, relPath: `uploads/${f.name}` })))
    const el = mount(transport)
    const errors = []
    el.addEventListener('dataagent-error', (event) => errors.push(event.detail))
    await settle()

    await type(el, '运行中')
    sendButton(el).click()
    await settle()

    const fileInput = el.shadowRoot.querySelector('input[type="file"]')
    const picked = new File(['csv'], '报表.csv', { type: 'text/csv' })
    Object.defineProperty(fileInput, 'files', { value: [picked], configurable: true })
    fileInput.dispatchEvent(new Event('change'))
    await settle()
    await type(el, '带附件排队')
    sendButton(el).click()
    await settle()

    expect(el.shadowRoot.querySelectorAll('.dac-chip')).toHaveLength(0)
    expect(el.shadowRoot.querySelector('.dac-queue-files')?.textContent).toContain('1 个附件')

    // Stage another file -> edit must be blocked so staged attachment is not lost
    const staged = new File(['x'], '已选.csv', { type: 'text/csv' })
    Object.defineProperty(fileInput, 'files', { value: [staged], configurable: true })
    fileInput.dispatchEvent(new Event('change'))
    await settle()
    el.shadowRoot.querySelector('[part~="queue-edit"]').click()
    await settle()
    expect(errors.some((e) => e.code === 'QUEUE_EDIT_BLOCKED')).toBe(true)
    expect(queueTexts(el)).toEqual(['带附件排队'])

    // Remove staged file -> edit now restores BOTH text and queued attachment
    el.shadowRoot.querySelector('.dac-chip-remove').click()
    await settle()
    el.shadowRoot.querySelector('[part~="queue-edit"]').click()
    await settle()

    expect(queueTexts(el)).toEqual([])
    expect(el.value).toBe('带附件排队')
    expect([...el.shadowRoot.querySelectorAll('.dac-chip-name')].map((n) => n.textContent)).toEqual(['报表.csv'])
    el.remove()
  })

  it('立即 cancels the running task and waits for its terminal status before sending the chosen item', async () => {
    const { transport, end } = makeTransport()
    // cancelRun only accepts cancellation (status stays running until stream terminal arrives)
    transport.cancelRun = vi.fn(async ({ taskId }) => ({ taskId, status: 'running', detail: '' }))
    const el = mount(transport)
    await settle()

    await type(el, '开始')
    sendButton(el).click()
    await settle()
    for (const text of ['甲', '乙']) {
      await type(el, text)
      sendButton(el).click()
      await settle()
    }

    el.shadowRoot.querySelectorAll('[part~="queue-send-now"]')[1].click()
    await settle()

    // Cancel was sent, but since t-1 has not reached terminal yet, 乙 must wait!
    expect(transport.cancelRun).toHaveBeenCalledWith({ taskId: 't-1' })
    expect(sentContents(transport)).toEqual(['开始'])

    // Once t-1 reaches terminal cancelled, 乙 is dispatched next and 甲 remains queued
    end('t-1', 'cancelled')
    await settle()
    expect(sentContents(transport)).toEqual(['开始', '乙'])
    expect(queueTexts(el)).toEqual(['甲'])
    el.remove()
  })

  it('preserves the next queued run messages when the previous run terminal refresh resolves late', async () => {
    const { transport, end } = makeTransport()
    let releaseRefresh
    transport.loadConversation
      .mockResolvedValueOnce({ messages: [], run: null })
      .mockImplementationOnce(() => new Promise((resolve) => { releaseRefresh = resolve }))
    const el = mount(transport)
    await settle()

    await type(el, '第一条')
    sendButton(el).click()
    await settle()
    await type(el, '第二条')
    sendButton(el).click()
    await settle()

    // End t-1 -> refreshMessages for t-1 starts AND flushQueue starts t-2
    end('t-1', 'finished')
    await settle()
    expect(sentContents(transport)).toEqual(['第一条', '第二条'])
    expect(el.shadowRoot.textContent).toContain('第二条')

    // Now t-1's late refresh resolves (even with 4 messages!) -> must NOT clobber t-2's live messages
    releaseRefresh({
      messages: [
        { id: 'u1-persisted', role: 'user', content: '第一条' },
        { id: 'a1-persisted', role: 'assistant', taskId: 't-1', content: '第一条完成', attachments: [{ name: 'out.csv', relPath: 'output/out.csv' }] },
        { id: 'u2-stale', role: 'user', content: '第二条' },
        { id: 'a2-stale', role: 'assistant', taskId: 't-2', content: '' },
      ],
      run: { taskId: 't-1', status: 'finished', detail: '' }
    })
    await settle()

    expect(el.shadowRoot.textContent).toContain('第一条完成')
    expect(el.shadowRoot.textContent).toContain('第二条')
    expect(el.shadowRoot.querySelector('.dac-attachment-name')?.textContent).toContain('out.csv')
    el.remove()
  })

  it('hydrates finished turn content, blocks, and status from raw snake_case snapshot rows without clobbering the next queued run', async () => {
    const { transport, end } = makeTransport()
    let releaseRefresh
    transport.loadConversation
      .mockResolvedValueOnce({ messages: [], run: null })
      .mockImplementationOnce(() => new Promise((resolve) => { releaseRefresh = resolve }))
    const el = mount(transport)
    await settle()

    await type(el, '第一条')
    sendButton(el).click()
    await settle()
    await type(el, '第二条')
    sendButton(el).click()
    await settle()

    end('t-1', 'finished')
    await settle()
    expect(sentContents(transport)).toEqual(['第一条', '第二条'])

    releaseRefresh({
      messages: [
        { message_id: 'u1-db', sender_type: 'user', content: '第一条' },
        {
          message_id: 'a1-db',
          sender_type: 'assistant',
          task_id: 't-1',
          status: 'success',
          content: '',
          blocks: [{ type: 'main_text', text: '快照补全回答' }],
          attachments: [{ name: 'report.csv', rel_path: 'output/report.csv' }],
          finished_at: '2026-12-08T10:00:00Z',
        },
      ],
      run: { taskId: 't-1', status: 'finished', detail: '' }
    })
    await settle()

    expect(el.shadowRoot.textContent).toContain('快照补全回答')
    expect(el.shadowRoot.textContent).toContain('第二条')
    expect(el.shadowRoot.querySelector('.dac-attachment-name')?.textContent).toContain('report.csv')
    // t-2 is still running (stop button visible)
    expect(el.shadowRoot.querySelector('[part~="stop-button"]')).not.toBeNull()
    el.remove()
  })

  it('keeps @ target and quote scoped per queued item and restores them on edit', async () => {
    const { transport, end } = makeTransport()
    const restoredQuotes = []
    const el = mount(transport)
    el.composerConfig = {
      mentionAgents: [
        { agent_id: 'agent_finance', name: '财务问数', description: '成本' },
        { agent_id: 'agent_sales', name: '销售问数', description: '退货' },
      ],
    }
    el.addEventListener('dataagent-restore-quote', (e) => restoredQuotes.push(e.detail.quotedTopic))
    await settle()

    // First turn running
    await type(el, '首轮问题')
    sendButton(el).click()
    await settle()

    // Enqueue item 1 with @财务问数
    el.shadowRoot.querySelector('[data-action="mention"]').click()
    await settle()
    el.shadowRoot.querySelectorAll('.dac-mention-item')[0].dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    await settle()
    await type(el, '11 月成本')
    sendButton(el).click()
    await settle()

    // Enqueue item 2 plain (must NOT inherit @财务问数!)
    await type(el, '上月退货率')
    sendButton(el).click()
    await settle()

    expect(el.shadowRoot.querySelectorAll('.dac-queue-tag')).toHaveLength(1)
    expect(el.shadowRoot.querySelector('.dac-queue-tag')?.textContent).toBe('@财务问数')

    // Edit item 1 -> restores @财务问数 chip and content, then re-enqueue
    el.shadowRoot.querySelectorAll('[part~="queue-edit"]')[0].click()
    await settle()
    expect(el.value).toBe('11 月成本')
    expect(el.shadowRoot.querySelector('.dac-target-chip')?.textContent).toContain('@财务问数')
    sendButton(el).click()
    await settle()

    // Finish t-1 -> item 2 ('上月退货率', now first) runs without targetAgentId, then item 1 runs with agent_finance
    end('t-1', 'finished')
    await settle()
    expect(transport.sendMessage.mock.calls[1][0]).toMatchObject({ content: '上月退货率' })
    expect(transport.sendMessage.mock.calls[1][0].targetAgentId).toBeUndefined()

    end('t-2', 'finished')
    await settle()
    expect(transport.sendMessage.mock.calls[2][0]).toMatchObject({
      content: '11 月成本',
      targetAgentId: 'agent_finance',
    })
    expect(restoredQuotes).toEqual([])
    el.remove()
  })
})
