import { describe, expect, it, vi, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import TopicSearchModal from '../TopicSearchModal.vue'

const flushPromises = () => new Promise((resolve) => setTimeout(resolve, 0))

afterEach(() => {
  vi.useRealTimers()
})

describe('TopicSearchModal', () => {
  it('shows recent topics on empty input and renders scoped footer', () => {
    const searchTopics = vi.fn()
    const wrapper = mount(TopicSearchModal, {
      props: {
        modelValue: true,
        agentId: 'agent_ops',
        agentName: '运营助手',
        recentTopics: [
          { topic_id: 't1', title: '上周退货复盘', updated_at: '2026-12-20T08:00:00Z' },
          { topic_id: 't2', title: 'Q4 营收汇总', updated_at: '2026-12-19T08:00:00Z' },
        ],
        searchTopics,
      },
    })

    expect(wrapper.findAll('.tsm-item')).toHaveLength(2)
    expect(wrapper.get('[data-testid="topic-search-footer"]').text()).toContain('仅搜索「运营助手」下的本人会话')
    expect(searchTopics).not.toHaveBeenCalled()
  })

  it('debounces server search, highlights code-point offsets, pages with load more, and emits select', async () => {
    vi.useFakeTimers()
    const searchTopics = vi.fn()
      .mockResolvedValueOnce({
        items: [
          {
            topic_id: 't_title',
            title: '📊 退货率专题',
            title_highlights: [[2, 5]],
            updated_at: '2026-12-20T08:00:00Z',
            match_kind: 'title',
            message_id: null,
            sender_type: null,
            snippet: null,
          },
          {
            topic_id: 't_msg',
            title: '月度复盘',
            title_highlights: [],
            updated_at: '2026-12-21T08:00:00Z',
            match_kind: 'content',
            message_id: 'msg_9',
            sender_type: 'assistant',
            snippet: { text: '…华东区退货率环比上升…', highlights: [[4, 7]] },
          },
        ],
        next_cursor: 'cur_2',
        has_more: true,
      })
      .mockResolvedValueOnce({
        items: [
          {
            topic_id: 't_msg_2',
            title: '周报汇总',
            title_highlights: [],
            updated_at: '2026-12-18T08:00:00Z',
            match_kind: 'content',
            message_id: 'msg_2',
            sender_type: 'user',
            snippet: { text: '查一下退货率', highlights: [[3, 6]] },
          },
        ],
        next_cursor: null,
        has_more: false,
      })

    const wrapper = mount(TopicSearchModal, {
      props: {
        modelValue: true,
        agentId: 'agent_ops',
        agentName: '运营助手',
        recentTopics: [],
        searchTopics,
      },
    })

    await wrapper.get('[data-testid="topic-search-input"]').setValue('退货率')
    vi.advanceTimersByTime(250)
    await vi.runAllTimersAsync()
    await nextTick()

    expect(searchTopics).toHaveBeenCalledWith({ agent_id: 'agent_ops', q: '退货率', limit: 20 })
    const marks = wrapper.findAll('.tsm-mark').map((n) => n.text())
    expect(marks).toEqual(['退货率', '退货率'])
    expect(wrapper.get('[data-testid="topic-search-snippet"]').text()).toContain('助手：')

    await wrapper.get('[data-testid="topic-search-load-more"]').trigger('click')
    await nextTick()
    expect(searchTopics).toHaveBeenLastCalledWith({
      agent_id: 'agent_ops',
      q: '退货率',
      cursor: 'cur_2',
      limit: 20,
    })
    expect(wrapper.findAll('.tsm-item')).toHaveLength(3)
    expect(wrapper.find('[data-testid="topic-search-load-more"]').exists()).toBe(false)

    // Keyboard ArrowDown -> Enter selects second item (t_msg)
    const dialog = wrapper.get('[data-testid="topic-search-modal"]')
    await dialog.trigger('keydown', { key: 'ArrowDown' })
    await dialog.trigger('keydown', { key: 'Enter' })

    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false])
    expect(wrapper.emitted('select')?.[0]).toEqual([{
      topicId: 't_msg',
      messageId: 'msg_9',
      query: '退货率',
      matchKind: 'content',
    }])
  })

  it('shows empty-state message and discards stale responses', async () => {
    let resolveFirst
    const firstPromise = new Promise((resolve) => { resolveFirst = resolve })
    const searchTopics = vi.fn()
      .mockReturnValueOnce(firstPromise)
      .mockResolvedValueOnce({ items: [], next_cursor: null, has_more: false })

    const wrapper = mount(TopicSearchModal, {
      props: {
        modelValue: true,
        agentId: 'agent_ops',
        agentName: '运营助手',
        recentTopics: [],
        searchTopics,
        contained: true,
      },
    })

    expect(wrapper.get('[data-testid="topic-search-backdrop"]').classes()).toContain('is-contained')

    const input = wrapper.get('[data-testid="topic-search-input"]')
    await input.setValue('旧词')
    await new Promise((r) => setTimeout(r, 250))
    await input.setValue('不存在XYZ')
    await new Promise((r) => setTimeout(r, 250))
    await flushPromises()
    await nextTick()

    // Resolve stale first request after second already completed
    resolveFirst({
      items: [{ topic_id: 'stale', title: '旧词', title_highlights: [], updated_at: '', match_kind: 'title' }],
      next_cursor: null,
      has_more: false,
    })
    await flushPromises()
    await nextTick()

    expect(wrapper.get('[data-testid="topic-search-empty"]').text()).toBe(
      '「运营助手」里没有包含「不存在XYZ」的会话',
    )

    // Esc and backdrop close
    await wrapper.get('[data-testid="topic-search-modal"]').trigger('keydown', { key: 'Escape' })
    expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false])
  })
})
