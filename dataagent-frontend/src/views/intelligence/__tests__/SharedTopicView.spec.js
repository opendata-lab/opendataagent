import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { defineAgentConversation } from '@opendataagent/agent-conversation'

beforeAll(() => {
  defineAgentConversation()
})

const shareApiMock = vi.hoisted(() => ({
  getShareDetail: vi.fn(),
  forkShare: vi.fn(),
  revokeShare: vi.fn(),
  shareFileUrl: vi.fn((sid, rel) => `/api/v1/nl2sql/shares/${sid}/files/${rel}`),
  fetchShareFileBlob: vi.fn()
}))

const routeState = vi.hoisted(() => ({ params: { shareId: 'shr_1' } }))
const routerPush = vi.hoisted(() => vi.fn())
const routerReplace = vi.hoisted(() => vi.fn())

vi.mock('@/api/nl2sql', () => ({
  createNl2SqlApiClient: () => ({ shareApi: shareApiMock }),
  DATAAGENT_CLIENT_HEADERS: Object.freeze({ 'X-DataAgent-Client': 'dataagent' })
}))
vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ push: routerPush, replace: routerReplace, currentRoute: { value: { name: 'SharedTopic', fullPath: '/share/shr_1' } } })
}))
vi.mock('element-plus', () => ({
  ElButton: { template: '<button><slot /></button>' },
  ElMessage: { success: vi.fn(), error: vi.fn() }
}))

import SharedTopicView from '../SharedTopicView.vue'

const stubs = {}

const baseDetail = () => ({
  share_id: 'shr_1',
  source_topic_id: 'topic_1',
  owner_user_id: 1,
  owner_display_name: 'Alice',
  agent_id: 'agent_sales',
  agent_name: '销售助手',
  title: 'Q4 营收复盘',
  created_at: '2026-12-20T10:00:00Z',
  messages: [
    { sender_type: 'user', content: '查 Q4 营收', seq_id: 1, attachments: [] },
    {
      sender_type: 'assistant',
      status: 'finished',
      content: '详见 [报告](work/report.md)',
      seq_id: 2,
      feedback: '',
      attachments: [],
      blocks: [{ type: 'main_text', text: '详见 [报告](work/report.md)' }],
      records: []
    }
  ],
  files: [
    { name: 'a.xlsx', rel_path: 'output/a.xlsx', size: 120, content_type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', kind: 'output' },
    { name: 'report.md', rel_path: 'work/report.md', size: 80, content_type: 'text/markdown', kind: 'output' },
    { name: 'tmp.py', rel_path: 'scratch/tmp.py', size: 40, content_type: 'text/x-python', kind: 'output' }
  ],
  can_fork: true,
  cannot_fork_reason: null,
  can_revoke: true
})

describe('SharedTopicView', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    routeState.params.shareId = 'shr_1'
  })

  it('renders readonly conversation without rating/retry controls, filters deliverables, forks and revokes', async () => {
    shareApiMock.getShareDetail.mockResolvedValue(baseDetail())
    shareApiMock.forkShare.mockResolvedValue({ topic_id: 'topic_fork_1', agent_id: 'agent_sales' })
    shareApiMock.revokeShare.mockResolvedValue({ status: 'ok' })

    const wrapper = mount(SharedTopicView, { attachTo: document.body })
    await flushPromises()
    await nextTick()
    await flushPromises()

    const el = wrapper.element.querySelector('dataagent-conversation')
    expect(el).toBeInstanceOf(HTMLElement)
    expect(el.endpoint).toBe('share:shr_1')
    expect(el.disabled).toBe(true)
    expect(el.classList.contains('is-readonly')).toBe(true)
    const transport = el.transportFactory()
    expect(transport.submitFeedback).toBeUndefined()
    expect(el.shadowRoot?.textContent || '').toContain('查 Q4 营收')
    expect(el.shadowRoot?.textContent || '').toContain('详见')
    expect(el.shadowRoot?.querySelector('[data-testid="feedback-like"], .feedback-btn, [aria-label="重试"]')).toBeNull()

    // Files panel uses deliverableFiles.js (hides unlinked scratch/tmp.py)
    await wrapper.find('[data-testid="share-files-btn"]').trigger('click')
    expect(wrapper.text()).toContain('a.xlsx')
    expect(wrapper.text()).toContain('report.md')
    expect(wrapper.text()).not.toContain('tmp.py')

    // Fork navigates via conversationLocation({ agent_id, topic_id })
    await wrapper.find('[data-testid="share-fork-btn"]').trigger('click')
    await flushPromises()
    expect(shareApiMock.forkShare).toHaveBeenCalledWith('shr_1')
    expect(routerPush).toHaveBeenCalledWith({ path: '/chat', query: { agent_id: 'agent_sales', topic_id: 'topic_fork_1' } })

    // Revoke transitions to not-found empty state
    await wrapper.find('[data-testid="share-revoke-btn"]').trigger('click')
    await flushPromises()
    expect(shareApiMock.revokeShare).toHaveBeenCalledWith('shr_1')
    expect(wrapper.find('[data-testid="share-not-found"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('hides fork button and shows reason when can_fork is false, and shows 404 empty state', async () => {
    shareApiMock.getShareDetail.mockResolvedValue({
      ...baseDetail(),
      can_fork: false,
      cannot_fork_reason: 'no_agent_access',
      can_revoke: false
    })
    const w1 = mount(SharedTopicView, { global: { stubs } })
    await flushPromises()
    expect(w1.find('[data-testid="share-fork-btn"]').exists()).toBe(false)
    expect(w1.find('[data-testid="share-revoke-btn"]').exists()).toBe(false)
    expect(w1.find('[data-testid="share-readonly-notice"]').text()).toContain('暂无该智能体的使用权限')

    shareApiMock.getShareDetail.mockResolvedValue({
      ...baseDetail(),
      can_fork: false,
      cannot_fork_reason: 'agent_deleted',
      can_revoke: false
    })
    const w2 = mount(SharedTopicView, { global: { stubs } })
    await flushPromises()
    expect(w2.find('[data-testid="share-readonly-notice"]').text()).toContain('原智能体已下线')

    const err404 = Object.assign(new Error('Share not found'), { status: 404 })
    shareApiMock.getShareDetail.mockRejectedValue(err404)
    const w3 = mount(SharedTopicView, { global: { stubs } })
    await flushPromises()
    expect(w3.find('[data-testid="share-not-found"]').exists()).toBe(true)
  })
})
