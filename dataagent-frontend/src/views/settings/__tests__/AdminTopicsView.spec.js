import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import { defineAgentConversation } from '@opendataagent/agent-conversation'

beforeAll(() => {
  defineAgentConversation()
})

const apiMocks = vi.hoisted(() => ({
  listAgentProfiles: vi.fn(),
  listUsers: vi.fn(),
  listAdminTopics: vi.fn(),
  getAdminTopic: vi.fn(),
  getAdminTopicMessages: vi.fn(),
  adminTopicFileUrl: vi.fn(),
  fetchAdminTopicFile: vi.fn(),
}))

const routeState = vi.hoisted(() => ({
  path: '/settings/topics',
  query: {},
}))
const routerReplace = vi.hoisted(() => vi.fn())

vi.mock('@/api/dataagent', () => ({ dataagentApi: apiMocks }))
vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ replace: routerReplace }),
}))

import AdminTopicsView from '../AdminTopicsView.vue'

const wrappers = []
const mountView = async () => {
  const wrapper = mount(AdminTopicsView, {
    attachTo: document.body,
    global: { plugins: [ElementPlus] },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return wrapper
}

describe('AdminTopicsView', () => {
  afterEach(() => {
    while (wrappers.length) wrappers.pop().unmount()
  })

  beforeEach(() => {
    Object.values(apiMocks).forEach((fn) => fn.mockReset())
    routerReplace.mockReset()
    routeState.query = {}
    apiMocks.listAgentProfiles.mockResolvedValue([
      { agent_id: 'agent_default', name: '默认助手' },
      { agent_id: 'agent_sales', name: '销售问数' },
    ])
    apiMocks.listUsers.mockResolvedValue({
      items: [{ id: 2, username: 'alice', display_name: 'Alice' }],
    })
    apiMocks.listAdminTopics.mockResolvedValue({
      items: [
        {
          topic_id: 't-sales-1',
          title: '华东退货率',
          agent_id: 'agent_sales',
          agent: { agent_id: 'agent_sales', name: '销售问数' },
          source: 'web',
          user_id: 2,
          username: 'alice',
          user_display_name: 'Alice',
          updated_at: '2026-12-28T08:00:00Z',
        },
      ],
      total: 1,
      page: 1,
      page_size: 20,
    })
    apiMocks.getAdminTopic.mockResolvedValue({
      topic_id: 'digest-1',
      title: '每日经验总结',
      agent_id: 'agent_experience_digest',
      agent: { agent_id: 'agent_experience_digest', name: '经验总结' },
      source: 'web',
      updated_at: '2026-12-28T07:00:00Z',
    })
    apiMocks.getAdminTopicMessages.mockResolvedValue({
      topic_id: 't-sales-1',
      page: 1,
      page_size: 500,
      total: 1,
      items: [
        { message_id: 'm1', sender_type: 'assistant', content: '退货率 4.8%', created_at: '2026-12-28T08:00:00Z' },
      ],
    })
  })

  it('filters paged admin topics by agent, source, and user and opens read-only cross-user details', async () => {
    const wrapper = await mountView()
    expect(apiMocks.listAdminTopics).toHaveBeenCalledWith({ page: 1, page_size: 20, source: '' })

    wrapper.vm.$.setupState.filters.agentId = 'agent_sales'
    wrapper.vm.$.setupState.filters.source = 'web'
    wrapper.vm.$.setupState.filters.userId = '2'
    await flushPromises()
    expect(apiMocks.listAdminTopics).toHaveBeenLastCalledWith({
      page: 1,
      page_size: 20,
      source: 'web',
      agent_id: 'agent_sales',
      user_id: 2,
    })

    await wrapper.get('[data-testid="admin-topic-t-sales-1"]').trigger('click')
    await flushPromises()
    expect(apiMocks.getAdminTopicMessages).toHaveBeenCalledWith('t-sales-1', expect.objectContaining({ page: 1 }))
    expect(wrapper.get('[data-testid="admin-topic-readonly"]').text()).toContain('Alice · 只读')
    const el = wrapper.element.querySelector('dataagent-conversation')
    expect(el.disabled).toBe(true)
  })

  it('opens deep-linked digest or feedback topic directly without agent selection', async () => {
    routeState.query = { topic_id: 'digest-1', message_id: 'm1' }
    const wrapper = await mountView()
    expect(apiMocks.getAdminTopic).toHaveBeenCalledWith('digest-1')
    expect(apiMocks.getAdminTopicMessages).toHaveBeenCalledWith('digest-1', expect.any(Object))
    expect(wrapper.text()).toContain('每日经验总结')
    expect(wrapper.element.querySelector('dataagent-conversation').disabled).toBe(true)
  })
})
