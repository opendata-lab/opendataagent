import { flushPromises, mount } from '@vue/test-utils'
import { pickOption } from '../../../packages/agent-conversation/src/__tests__/pickerHelpers.js'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, reactive } from 'vue'

import WidgetChat from '../WidgetChat.vue'
import { PERMISSION_MODE_OPTIONS } from '@/views/intelligence/permissionModes'
import messageActionsSource from '../../../packages/agent-conversation/src/ui/MessageActions.vue?raw'
import composerSource from '../../../packages/agent-conversation/src/ui/Composer.vue?raw'

const createObjectURLDescriptor = Object.getOwnPropertyDescriptor(URL, 'createObjectURL')
const revokeObjectURLDescriptor = Object.getOwnPropertyDescriptor(URL, 'revokeObjectURL')

const echartsMocks = vi.hoisted(() => {
  const instance = { setOption: vi.fn(), resize: vi.fn(), clear: vi.fn(), dispose: vi.fn() }
  return { instance, init: vi.fn(() => instance) }
})

vi.mock('echarts/core', () => ({
  use: () => {},
  init: echartsMocks.init
}))
vi.mock('echarts/charts', () => ({
  BarChart: {},
  LineChart: {},
  PieChart: {},
  ScatterChart: {},
  RadarChart: {},
  FunnelChart: {},
  GaugeChart: {}
}))
vi.mock('echarts/components', () => ({
  GridComponent: {},
  LegendComponent: {},
  TitleComponent: {},
  TooltipComponent: {},
  RadarComponent: {}
}))
vi.mock('echarts/renderers', () => ({ CanvasRenderer: {} }))

const apiMocks = vi.hoisted(() => ({
  createClient: vi.fn(),
  runtimeApi: {
    getConfig: vi.fn()
  },
  agentApi: {
    getAgent: vi.fn(),
    getAgentSlashCommands: vi.fn()
  },
  topicApi: {
    createTopic: vi.fn(),
    listTopics: vi.fn(),
    searchTopics: vi.fn(),
    getTopic: vi.fn(),
    getTopicMessages: vi.fn(),
    deleteTopic: vi.fn(),
    updateTopic: vi.fn(),
    updateMessageFeedback: vi.fn(),
    uploadFile: vi.fn(),
    fileUrl: vi.fn((topicId, relPath) => `/api/v1/nl2sql/topics/${topicId}/files/${relPath}`),
    fetchFileBlob: vi.fn()
  },
  taskApi: {
    deliverMessage: vi.fn(),
    streamSdkEvents: vi.fn(),
    getTask: vi.fn(),
    cancelTask: vi.fn(),
    submitPermissionDecision: vi.fn(),
    submitQuestionAnswer: vi.fn()
  }
}))

vi.mock('@/api/nl2sql', () => ({
  createNl2SqlApiClient: apiMocks.createClient
}))

const baseConfig = {
  displayMode: 'floating',
  projectColor: '#4A90A4',
  agentId: 'agent_widget',
  headers: {
    'X-DataAgent-Client': 'widget',
    'X-DataAgent-Website-Id': 'demo',
    'X-DataAgent-User-Id': 'u1'
  }
}

const topic = (topicId, title, extra = {}) => ({
  topic_id: topicId,
  title,
  message_count: 2,
  last_message_preview: `${title} preview`,
  updated_at: '2026-04-30T08:00:00',
  ...extra
})

const messagePage = (topicId, text, extraItem = {}) => ({
  topic_id: topicId,
  total: 1,
  items: [
    {
      message_id: `msg-${topicId}`,
      sender_type: 'assistant',
      content: text,
      status: 'success',
      seq_id: 1,
      ...extraItem,
    }
  ]
})

const mountedWrappers = []

const settle = async (waitFrame = true) => {
  await flushPromises()
  if (waitFrame) await new Promise((resolve) => setTimeout(resolve, 25))
  await flushPromises()
  await nextTick()
}

function mountChat(options = {}) {
  const state = reactive({
    historyOpen: false,
    isOpen: true,
    outboundMessage: '',
    requestedDraft: '',
    draftSignal: 0,
    cancelSignal: 0,
    newConversationSignal: 0,
    selectConversationSignal: 0,
    deleteConversationSignal: 0,
    requestedTopicId: '',
    deleteRequestedTopicId: '',
    track: vi.fn(),
    ...(options.state || {})
  })
  const host = document.createElement('div')
  document.body.appendChild(host)
  const wrapper = mount(WidgetChat, {
    attachTo: host,
    props: {
      config: {
        ...baseConfig,
        ...(options.config || {})
      },
      state
    }
  })
  mountedWrappers.push({ wrapper, host })
  return { wrapper, state }
}

const convEl = (wrapper) => wrapper.element.querySelector('dataagent-widget-conversation')
const convShadow = (wrapper) => convEl(wrapper)?.shadowRoot
const convText = (wrapper) => convShadow(wrapper)?.textContent || ''

async function typeAndSend(wrapper, text) {
  const el = convEl(wrapper)
  el.value = text
  await nextTick()
  const btn = convShadow(wrapper).querySelector('[part~="send-button"]')
  btn.click()
  await settle()
}

async function choosePermissionMode(wrapper, value) {
  await pickOption(convShadow(wrapper), 'permission-mode', value)
  await settle()
}

describe('WidgetChat unified conversation', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    apiMocks.createClient.mockReturnValue(apiMocks)
    apiMocks.runtimeApi.getConfig.mockResolvedValue({
      default_provider_id: 'anthropic_compatible',
      default_model: 'claude-opus-4-6',
      providers: [
        {
          provider_id: 'anthropic_compatible',
          display_name: 'Anthropic Compatible',
          models: ['claude-opus-4-6'],
          default_model: 'claude-opus-4-6',
          enabled: true
        }
      ]
    })
    apiMocks.agentApi.getAgent.mockResolvedValue({ name: '智能数据助手', preset_questions: [] })
    apiMocks.agentApi.getAgentSlashCommands.mockResolvedValue({ slash_commands: [] })
    apiMocks.topicApi.listTopics.mockResolvedValue([
      topic('topic-1', '最近 30 天工作流发布趋势'),
      topic('topic-2', 'smoke-ok 测试')
    ])
    apiMocks.topicApi.getTopic.mockImplementation(async (topicId) => ({
      topic_id: topicId,
      current_task_id: '',
      current_task_status: ''
    }))
    apiMocks.topicApi.getTopicMessages.mockImplementation(async (topicId) => messagePage(topicId, `${topicId} 历史回复`))
    apiMocks.topicApi.createTopic.mockResolvedValue(topic('topic-new', 'Widget 会话', { message_count: 0, last_message_preview: '' }))
    apiMocks.topicApi.deleteTopic.mockResolvedValue({ status: 'ok' })
    apiMocks.topicApi.updateTopic.mockImplementation(async (topicId, payload) => topic(topicId, '已更新会话', payload))
    apiMocks.topicApi.updateMessageFeedback.mockImplementation(async (_topicId, messageId, feedback) => ({ message_id: messageId, feedback }))
    apiMocks.topicApi.uploadFile.mockImplementation(async (_topicId, file) => ({ rel_path: `uploads/${file.name}`, name: file.name, size: file.size || 7 }))
    apiMocks.topicApi.fileUrl.mockImplementation((topicId, relPath) => `/api/v1/nl2sql/topics/${topicId}/files/${relPath}`)
    apiMocks.topicApi.fetchFileBlob.mockResolvedValue(new Blob(['file-content']))
    apiMocks.taskApi.deliverMessage.mockResolvedValue({ task_id: 'task-1' })
    apiMocks.taskApi.submitQuestionAnswer.mockResolvedValue({})
    apiMocks.taskApi.submitPermissionDecision.mockResolvedValue({})
    apiMocks.taskApi.getTask.mockResolvedValue({ task_id: 'task-1', task_status: 'finished' })
    apiMocks.taskApi.cancelTask.mockResolvedValue({ task_id: 'task-1', task_status: 'suspended' })
    apiMocks.taskApi.streamSdkEvents.mockResolvedValue()
    vi.spyOn(window, 'confirm').mockReturnValue(true)
  })

  afterEach(() => {
    while (mountedWrappers.length) {
      const { wrapper, host } = mountedWrappers.pop()
      wrapper.unmount()
      host.remove()
    }
    vi.restoreAllMocks()
    if (createObjectURLDescriptor) Object.defineProperty(URL, 'createObjectURL', createObjectURLDescriptor)
    else Reflect.deleteProperty(URL, 'createObjectURL')
    if (revokeObjectURLDescriptor) Object.defineProperty(URL, 'revokeObjectURL', revokeObjectURLDescriptor)
    else Reflect.deleteProperty(URL, 'revokeObjectURL')
  })

  it('shows the login-required state without loading data when the host has no signed-in user', async () => {
    const { wrapper, state } = mountChat({
      config: {
        userId: '',
        loginUrl: '/login',
        headers: {
          'X-DataAgent-Client': 'widget',
          'X-DataAgent-Website-Id': 'demo'
        }
      }
    })

    await flushPromises()

    expect(wrapper.get('[data-testid="widget-login-required"]').text()).toContain('请先登录')
    expect(wrapper.get('.query-login-required-action').attributes('href')).toBe('/login')
    expect(convEl(wrapper)).toBeNull()
    expect(wrapper.find('.query-sidebar').exists()).toBe(false)
    expect(state.loginRequired).toBe(true)
    expect(apiMocks.runtimeApi.getConfig).not.toHaveBeenCalled()
    expect(apiMocks.topicApi.listTopics).not.toHaveBeenCalled()
  })

  it('switches to login-required once even when multiple 401 rejections occur in one round', async () => {
    const { wrapper, state } = mountChat({
      config: {
        userId: 'u1',
        headers: {
          'X-DataAgent-Client': 'widget',
          'X-DataAgent-Website-Id': 'demo',
          'X-DataAgent-User-Id': 'u1'
        }
      }
    })

    await flushPromises()
    const clientOptions = apiMocks.createClient.mock.calls.at(-1)[0]
    clientOptions.onUnauthorized({ code: 'WIDGET_LOGIN_REQUIRED' })
    clientOptions.onUnauthorized({ code: 'WIDGET_LOGIN_REQUIRED' })
    await nextTick()

    expect(wrapper.find('[data-testid="widget-login-required"]').exists()).toBe(true)
    expect(wrapper.get('.query-login-required-action').text()).toBe('刷新页面')
    expect(state.loginRequired).toBe(true)
    expect(state.historyOpen).toBe(false)
    const loginEvents = (wrapper.emitted('event') || []).filter(([e]) => e.name === 'login:required')
    expect(loginEvents).toHaveLength(1)
  })

  it('renders inline with shared conversation element, model picker, suggestions, and no delete actions', async () => {
    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    expect(wrapper.find('.query-workbench').exists()).toBe(true)
    expect(wrapper.find('.query-sidebar').exists()).toBe(true)
    expect(wrapper.find('.query-main').exists()).toBe(true)
    expect(convEl(wrapper)).toBeTruthy()
    expect(convShadow(wrapper).querySelector('[data-control="model"]')?.textContent).toContain('claude-opus-4-6')
    expect(wrapper.text()).toContain('最近 30 天工作流发布趋势')
    expect(wrapper.text()).toContain('smoke-ok 测试')
    expect(convText(wrapper)).not.toContain('topic-1 历史回复')
    expect(wrapper.find('[data-testid^="delete-topic-"]').exists()).toBe(false)
    expect(apiMocks.createClient).toHaveBeenCalledWith(expect.objectContaining({
      defaultHeaders: baseConfig.headers
    }))
    expect(apiMocks.topicApi.listTopics).toHaveBeenCalledWith({ page: 1, page_size: 50, agent_id: 'agent_widget' })
    expect(apiMocks.topicApi.getTopicMessages).not.toHaveBeenCalled()
  })

  it('searches via modal, switches, and creates conversations through the history UI', async () => {
    apiMocks.topicApi.searchTopics.mockResolvedValue({
      items: [
        {
          topic_id: 'topic-2',
          title: 'smoke-ok 测试',
          title_highlights: [],
          updated_at: '2026-04-29T00:00:00Z',
          match_kind: 'content',
          message_id: 'msg-2',
          sender_type: 'assistant',
          snippet: { text: '华东区退货率上升', highlights: [[3, 6]] },
        },
      ],
      next_cursor: null,
      has_more: false,
    })

    const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)
    expect(state.topicId).toBeNull()
    expect(wrapper.find('.query-search-input').exists()).toBe(false)

    await wrapper.get('[data-testid="widget-search-trigger"]').trigger('click')
    await nextTick()
    expect(wrapper.get('[data-testid="topic-search-backdrop"]').classes()).toContain('is-contained')

    await wrapper.get('[data-testid="topic-search-input"]').setValue('退货率')
    await new Promise((r) => setTimeout(r, 260))
    await settle(false)
    expect(apiMocks.topicApi.searchTopics).toHaveBeenCalledWith({
      agent_id: 'agent_widget',
      q: '退货率',
      limit: 20,
    })

    await vi.waitFor(() => expect(convEl(wrapper)?._instance?.exposed).toBeTruthy())
    const focusSpy = vi.spyOn(convEl(wrapper)._instance.exposed, 'focusMessage').mockResolvedValue(true)
    await wrapper.get('[data-testid="topic-search-item-topic-2"]').trigger('click')
    await settle(false)
    expect(wrapper.find('[data-testid="topic-search-modal"]').exists()).toBe(false)
    expect(apiMocks.topicApi.getTopicMessages).toHaveBeenLastCalledWith('topic-2', { page: 1, page_size: 500 })
    expect(convText(wrapper)).toContain('topic-2 历史回复')
    expect(state.topicId).toBe('topic-2')
    expect(focusSpy).toHaveBeenCalledWith('msg-2', { query: '退货率' })

    // F5: clicking a hit in the currently open topic while history is still loading retries on dataagent-ready
    focusSpy.mockReset()
    focusSpy.mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    await wrapper.get('[data-testid="widget-search-trigger"]').trigger('click')
    await nextTick()
    await wrapper.get('[data-testid="topic-search-input"]').setValue('退货率')
    await new Promise((r) => setTimeout(r, 260))
    await settle(false)
    await wrapper.get('[data-testid="topic-search-item-topic-2"]').trigger('click')
    await settle(false)
    expect(focusSpy).toHaveBeenCalledTimes(1)
    convEl(wrapper).dispatchEvent(new CustomEvent('dataagent-ready'))
    await settle(false)
    expect(focusSpy).toHaveBeenCalledTimes(2)
    expect(focusSpy).toHaveBeenLastCalledWith('msg-2', { query: '退货率' })

    await wrapper.get('[data-testid="new-conversation"]').trigger('click')
    await settle(false)
    expect(apiMocks.topicApi.createTopic).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('您可以问我以下问题')
    expect(state.topicId).toBeNull()
    expect(apiMocks.topicApi.deleteTopic).not.toHaveBeenCalled()
  })

  it('shows status dots in the history list driven by current_task_status', async () => {
    apiMocks.topicApi.listTopics.mockResolvedValue([
      topic('topic-err', '失败的会话', { current_task_status: 'error' }),
      topic('topic-sus', '取消的会话', { current_task_status: 'suspended' }),
      topic('topic-ok', '完成的会话', { current_task_status: 'finished' })
    ])

    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    expect(wrapper.find('[data-testid="history-topic-topic-err"] .query-session-dot.is-error').exists()).toBe(true)
    expect(wrapper.find('[data-testid="history-topic-topic-sus"] .query-session-dot.is-suspended').exists()).toBe(true)
    expect(wrapper.find('[data-testid="history-topic-topic-ok"] .query-session-dot').exists()).toBe(false)
  })

  it('refreshes session record statuses while background widget topics are running', async () => {
    vi.useFakeTimers()
    apiMocks.topicApi.listTopics
      .mockResolvedValueOnce([
        topic('topic-bg', '后台运行会话', {
          current_task_id: 'task-bg',
          current_task_status: 'running'
        })
      ])
      .mockResolvedValueOnce([
        topic('topic-bg', '后台运行会话', {
          current_task_id: 'task-bg',
          current_task_status: 'finished'
        })
      ])

    try {
      const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
      await flushPromises()

      expect(wrapper.find('[data-testid="history-topic-topic-bg"] .query-session-loading').exists()).toBe(true)

      await vi.advanceTimersByTimeAsync(3000)
      await flushPromises()

      expect(apiMocks.topicApi.listTopics).toHaveBeenCalledTimes(2)
      expect(wrapper.find('[data-testid="history-topic-topic-bg"] .query-session-loading').exists()).toBe(false)
      expect(wrapper.find('.query-notice-capsule').exists()).toBe(true)
      expect(wrapper.find('.query-notice-capsule').text()).toContain('后台运行会话')
      expect(wrapper.find('.query-notice-capsule').text()).toContain('分析已完成')
      expect(wrapper.find('[data-testid="history-topic-topic-bg"] .query-session-tag.is-completed').exists()).toBe(true)
    } finally {
      vi.useRealTimers()
    }
  })

  it('notifies and switches when clicking the background completion capsule action', async () => {
    vi.useFakeTimers()
    apiMocks.topicApi.listTopics
      .mockResolvedValueOnce([
        topic('topic-bg', '数据趋势分析', {
          current_task_id: 'task-bg',
          current_task_status: 'running'
        })
      ])
      .mockResolvedValueOnce([
        topic('topic-bg', '数据趋势分析', {
          current_task_id: 'task-bg',
          current_task_status: 'finished'
        })
      ])

    try {
      const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
      await flushPromises()
      expect(wrapper.find('.query-notice-capsule').exists()).toBe(false)

      await vi.advanceTimersByTimeAsync(3000)
      await flushPromises()

      const capsule = wrapper.find('.query-notice-capsule')
      expect(capsule.exists()).toBe(true)
      expect(capsule.text()).toContain('数据趋势分析')
      expect(state.unreadNoticeCount).toBe(1)

      await wrapper.get('.query-notice-action').trigger('click')
      await flushPromises()

      expect(state.topicId).toBe('topic-bg')
      expect(wrapper.find('.query-notice-capsule').exists()).toBe(false)
      expect(state.unreadNoticeCount).toBe(0)
    } finally {
      vi.useRealTimers()
    }
  })

  const finishTopicsInBackground = async (ids, finalStatus = 'finished') => {
    const running = ids.map((id) => topic(id, `${id} 会话`, { current_task_id: `task-${id}`, current_task_status: 'running' }))
    apiMocks.topicApi.listTopics
      .mockResolvedValueOnce(running)
      .mockResolvedValue(ids.map((id) => topic(id, `${id} 会话`, { current_task_id: `task-${id}`, current_task_status: finalStatus })))
    apiMocks.topicApi.getTopic.mockImplementation(async (id) => ({
      topic_id: id,
      current_task_id: `task-${id}`,
      current_task_status: 'running',
    }))
    let resolveStream
    apiMocks.taskApi.streamSdkEvents.mockImplementation(() => new Promise((resolve) => { resolveStream = resolve }))
    apiMocks.taskApi.getTask.mockImplementation(async (taskId) => ({
      task_id: taskId,
      task_status: finalStatus,
    }))
    const mounted = mountChat({ config: { displayMode: 'inline' }, state: { isOpen: false } })
    await flushPromises()
    await mounted.wrapper.find(`[data-testid="history-topic-${ids[0]}"]`).trigger('click')
    await flushPromises()
    expect(mounted.state.topicId).toBe(ids[0])
    if (finalStatus === 'waiting_permission') {
      // Simulate parked permission transition on the live run
      mounted.wrapper.element.querySelector('dataagent-widget-conversation').dispatchEvent(
        new CustomEvent('dataagent-run-change', {
          detail: { taskId: `task-${ids[0]}`, status: 'waiting_permission', detail: '' },
          bubbles: true,
          composed: true,
        })
      )
    } else {
      resolveStream?.()
    }
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    return mounted
  }
  const readyTag = (wrapper, id) => wrapper.find(`[data-testid="history-topic-${id}"] .query-session-tag.is-completed`)

  it('clears the notice when clicking the current topic in the history drawer', async () => {
    vi.useFakeTimers()
    try {
      const { wrapper, state } = await finishTopicsInBackground(['topic-x'])
      expect(readyTag(wrapper, 'topic-x').exists()).toBe(true)
      expect(state.unreadNoticeCount).toBe(1)

      await wrapper.find('[data-testid="history-topic-topic-x"]').trigger('click')
      await flushPromises()

      expect(readyTag(wrapper, 'topic-x').exists()).toBe(false)
      expect(state.unreadNoticeCount).toBe(0)
    } finally {
      vi.useRealTimers()
    }
  })

  it('clears the current topic notice when the panel opens on it', async () => {
    vi.useFakeTimers()
    try {
      const { wrapper, state } = await finishTopicsInBackground(['topic-x'])
      expect(state.unreadNoticeCount).toBe(1)

      const listCalls = apiMocks.topicApi.listTopics.mock.calls.length
      state.isOpen = true
      await flushPromises()

      expect(apiMocks.topicApi.listTopics.mock.calls.length).toBe(listCalls + 1)
      expect(readyTag(wrapper, 'topic-x').exists()).toBe(false)
      expect(state.unreadNoticeCount).toBe(0)
    } finally {
      vi.useRealTimers()
    }
  })

  it('keeps the previous topic notice when opening navigates to another topic', async () => {
    vi.useFakeTimers()
    try {
      const { wrapper, state } = await finishTopicsInBackground(['topic-x', 'topic-y'])
      expect(state.unreadNoticeCount).toBe(2)

      state.isOpen = true
      state.requestedTopicId = 'topic-y'
      state.selectConversationSignal += 1
      await flushPromises()

      expect(state.topicId).toBe('topic-y')
      expect(readyTag(wrapper, 'topic-x').exists()).toBe(true)
      expect(readyTag(wrapper, 'topic-y').exists()).toBe(false)
      expect(state.unreadNoticeCount).toBe(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows the awaiting tag rather than ready for an unviewed topic waiting on permission', async () => {
    vi.useFakeTimers()
    try {
      const { wrapper, state } = await finishTopicsInBackground(['topic-x'], 'waiting_permission')
      expect(state.unreadNoticeCount).toBe(1)
      expect(readyTag(wrapper, 'topic-x').exists()).toBe(false)
      expect(wrapper.find('[data-testid="history-topic-topic-x"] .query-session-tag.is-permission').text()).toBe('待授权')
    } finally {
      vi.useRealTimers()
    }
  })

  it('surfaces the error card when opening a failed (status=error) history conversation', async () => {
    apiMocks.topicApi.getTopicMessages.mockImplementation(async (topicId) => ({
      topic_id: topicId,
      total: 1,
      items: [
        {
          message_id: `msg-${topicId}`,
          sender_type: 'assistant',
          content: '',
          status: 'error',
          error: { code: 'model_error', message: '模型会话异常结束' },
          seq_id: 1
        }
      ]
    }))

    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await wrapper.get('[data-testid="history-topic-topic-2"]').trigger('click')
    await settle(false)

    const errorCard = convShadow(wrapper).querySelector('.dac-error')
    expect(errorCard).toBeTruthy()
    expect(errorCard.textContent).toContain('模型会话异常结束')
  })

  it('supports copying and feedback on assistant messages and bridges widget events', async () => {
    const writeText = vi.fn().mockResolvedValue()
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText }
    })
    Object.defineProperty(window, 'isSecureContext', {
      configurable: true,
      value: true
    })
    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await wrapper.get('[data-testid="history-topic-topic-2"]').trigger('click')
    await settle(false)

    convShadow(wrapper).querySelector('.dac-message-assistant [data-action="copy"]').click()
    await settle(false)
    expect(writeText).toHaveBeenCalledWith('topic-2 历史回复')
    expect(wrapper.find('.query-copy-toast').text()).toBe('已复制')
    expect(wrapper.emitted('event')).toContainEqual([{ name: 'message:copied', payload: { id: 'msg-topic-2' } }])

    const likeBtn = convShadow(wrapper).querySelector('[data-action="like"]')
    likeBtn.click()
    await settle(false)
    expect(apiMocks.topicApi.updateMessageFeedback).toHaveBeenCalledWith('topic-2', 'msg-topic-2', 'like')
    expect(likeBtn.classList.contains('is-on')).toBe(true)
    expect(likeBtn.getAttribute('aria-pressed')).toBe('true')
    expect(wrapper.emitted('event')).toContainEqual([{ name: 'message:feedback', payload: { id: 'msg-topic-2', feedback: 'like' } }])

    const dislikeBtn = convShadow(wrapper).querySelector('[data-action="dislike"]')
    dislikeBtn.click()
    await settle(false)
    expect(apiMocks.topicApi.updateMessageFeedback).toHaveBeenCalledWith('topic-2', 'msg-topic-2', 'dislike')
    expect(dislikeBtn.classList.contains('is-on')).toBe(true)
  })

  it('downloads attachments, markdown links, thinking links, and tool exports via header-aware fetchFileBlob', async () => {
    apiMocks.topicApi.getTopicMessages.mockImplementation(async (topicId) => ({
      topic_id: topicId,
      total: 1,
      items: [
        {
          message_id: `msg-${topicId}`,
          sender_type: 'assistant',
          content: '[下载明细](output/detail.csv)',
          blocks: [
            { type: 'thinking', text: '参考 [思考文件](output/think%20报告.csv)' },
            {
              type: 'tool_use',
              tool_id: 'exp-1',
              tool_name: 'export_sql',
              input: { sql: 'SELECT 1' },
              output: JSON.stringify({
                kind: 'sql_export',
                sql: 'SELECT 1',
                file_path: '/workspace/output/导出结果.csv',
                columns: ['a'],
                preview_rows: [{ a: 1 }],
              }),
              is_error: false,
            },
            { type: 'main_text', text: '[下载明细](output/detail.csv) 和 [外链](https://example.com)' },
          ],
          status: 'success',
          seq_id: 1,
          attachments: [
            { name: '销售报表.xlsx', rel_path: 'output/销售报表.xlsx', size: 12, kind: 'output' }
          ]
        }
      ]
    }))
    const createObjectURL = vi.fn().mockReturnValue('blob:widget-download')
    const revokeObjectURL = vi.fn()
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revokeObjectURL })
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)
    await wrapper.get('[data-testid="history-topic-topic-2"]').trigger('click')
    await settle(false)

    const clickLink = (el) => el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }))

    // 1. Attachment card download
    const attachmentLink = convShadow(wrapper).querySelector('.dac-attachments a[data-dac-file-path]')
    expect(attachmentLink).toBeTruthy()
    clickLink(attachmentLink)
    await settle(false)
    expect(apiMocks.topicApi.fetchFileBlob).toHaveBeenCalledWith('topic-2', 'output/销售报表.xlsx')

    // 2. Markdown workspace link download
    const mdLink = convShadow(wrapper).querySelector('.dac-bubble a[data-dac-file-path="output/detail.csv"]')
    expect(mdLink).toBeTruthy()
    clickLink(mdLink)
    await settle(false)
    expect(apiMocks.topicApi.fetchFileBlob).toHaveBeenCalledWith('topic-2', 'output/detail.csv')

    // External link has no data-dac-file-path
    const extLink = convShadow(wrapper).querySelector('.dac-bubble a[href="https://example.com"]')
    expect(extLink).toBeTruthy()
    expect(extLink.hasAttribute('data-dac-file-path')).toBe(false)

    // 3. Thinking block workspace link download (open the folded process first)
    convShadow(wrapper).querySelector('.dac-process-toggle').click()
    await settle(false)
    convShadow(wrapper).querySelector('.dac-thinking-summary').click()
    await settle(false)
    const thinkLink = convShadow(wrapper).querySelector('.dac-thinking-content a[data-dac-file-path]')
    expect(thinkLink).toBeTruthy()
    clickLink(thinkLink)
    await settle(false)
    expect(apiMocks.topicApi.fetchFileBlob).toHaveBeenCalledWith('topic-2', 'output/think 报告.csv')

    // 4. Tool export download
    convShadow(wrapper).querySelector('.tool-output-head')?.click()
    await settle(false)
    const exportLink = convShadow(wrapper).querySelector('.tool-export-download')
    expect(exportLink).toBeTruthy()
    clickLink(exportLink)
    await settle(false)
    expect(apiMocks.topicApi.fetchFileBlob).toHaveBeenCalledWith('topic-2', 'output/导出结果.csv')

    expect(createObjectURL).toHaveBeenCalledTimes(4)
    expect(anchorClick).toHaveBeenCalledTimes(4)
    expect(revokeObjectURL).toHaveBeenCalledTimes(4)
  })

  it('keeps message action footers hidden until hover or keyboard focus and permission selector usable while busy', () => {
    expect(messageActionsSource).toContain('opacity: 0;')
    expect(messageActionsSource).toContain('.dac-message:hover .dac-actions')
    expect(messageActionsSource).toContain('.dac-actions:focus-within { opacity: 1; }')
    // Permission picker is gated only by `disabled`, never by `active` (busy)
    const permSelect = composerSource.match(/control="permission-mode"([\s\S]*?)@update:modelValue/)
    expect(permSelect).not.toBeNull()
    expect(permSelect[1]).toContain(':disabled="disabled"')
    expect(permSelect[1]).not.toContain('active')
  })

  it('renders inline chart specs from assistant text without showing raw spec markup', async () => {
    const chartSpec = JSON.stringify({
      kind: 'chart_spec',
      version: 1,
      chart_type: 'line',
      title: '发布趋势',
      x_field: 'stat_day',
      series: [{ name: '发布次数', field: 'publish_cnt', type: 'line' }],
      dataset: [{ stat_day: '2026-03-10', publish_cnt: 3 }]
    })
    apiMocks.topicApi.getTopicMessages.mockImplementation(async (topicId) => ({
      topic_id: topicId,
      total: 1,
      items: [
        {
          message_id: `msg-${topicId}`,
          sender_type: 'assistant',
          status: 'success',
          content: `趋势如下。\n${chartSpec}\n以上是最近发布情况。`,
          seq_id: 1
        }
      ]
    }))

    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await wrapper.get('[data-testid="history-topic-topic-2"]').trigger('click')
    await settle(false)

    expect(convText(wrapper)).toContain('趋势如下。')
    expect(convText(wrapper)).toContain('以上是最近发布情况。')
    expect(convText(wrapper)).not.toContain('"kind":"chart_spec"')
    expect(convText(wrapper)).not.toContain('"chart_type"')
    expect(convShadow(wrapper).querySelector('.chart-spec-view')).toBeTruthy()
  })

  it('creates the first sent conversation at the top of the history list and tracks typed send', async () => {
    apiMocks.topicApi.createTopic.mockResolvedValue(topic('topic-new', '新话题', {
      message_count: 0,
      last_message_preview: '',
      updated_at: '2026-04-30T09:00:00'
    }))

    const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await wrapper.get('[data-testid="new-conversation"]').trigger('click')
    await settle(false)
    expect(apiMocks.topicApi.createTopic).not.toHaveBeenCalled()

    await typeAndSend(wrapper, '首次输入创建会话')

    expect(apiMocks.topicApi.createTopic).toHaveBeenCalledWith('首次输入创建会话', { agent_id: 'agent_widget', permission_mode: 'default' })
    expect(wrapper.findAll('.query-session-title').map((item) => item.text())).toEqual([
      '首次输入创建会话',
      '最近 30 天工作流发布趋势',
      'smoke-ok 测试'
    ])
    expect(wrapper.get('[data-testid="history-topic-topic-new"]').classes()).toContain('active')
    expect(state.topicId).toBe('topic-new')
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledWith(expect.objectContaining({
      topic_id: 'topic-new',
      content: '首次输入创建会话',
      agent_id: 'agent_widget'
    }))
    expect(state.track).toHaveBeenCalledWith('message_send', expect.objectContaining({
      input_source: 'typed',
      length: '首次输入创建会话'.length,
      provider_id: 'anthropic_compatible',
      model: 'claude-opus-4-6',
    }))
    expect(wrapper.emitted('event')).toContainEqual([{ name: 'message:sent', payload: { taskId: 'task-1', text: '首次输入创建会话' } }])
    expect(wrapper.emitted('event')).toContainEqual([{ name: 'message:done', payload: { taskId: 'task-1' } }])
  })

  it('tracks suggestion and outbound input sources separately', async () => {
    const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    // 1. Suggestion click
    const suggestionBtn = convShadow(wrapper).querySelector('.dac-suggestion')
    expect(suggestionBtn).toBeTruthy()
    const suggestionText = suggestionBtn.textContent
    suggestionBtn.click()
    await settle()

    expect(state.track).toHaveBeenCalledWith('message_send', expect.objectContaining({
      input_source: 'suggestion',
      length: suggestionText.length,
      provider_id: 'anthropic_compatible',
      model: 'claude-opus-4-6',
    }))

    // 2. Outbound API message
    state.outboundMessage = '来自宿主的快捷提问'
    await settle()
    expect(state.track).toHaveBeenCalledWith('message_send', expect.objectContaining({
      input_source: 'outbound',
      length: '来自宿主的快捷提问'.length,
      topic_id: 'topic-new',
    }))
  })

  it('passes the selected permission mode when creating and sending a widget topic', async () => {
    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await choosePermissionMode(wrapper, 'plan')
    await typeAndSend(wrapper, '只做规划')

    expect(apiMocks.topicApi.createTopic).toHaveBeenCalledWith('只做规划', { agent_id: 'agent_widget', permission_mode: 'plan' })
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledWith(expect.objectContaining({
      content: '只做规划',
      permission_mode: 'plan'
    }))
  })

  it('initializes default permission mode from config when provided', async () => {
    const { wrapper } = mountChat({ config: { displayMode: 'inline', permissionMode: 'bypassPermissions' } })
    await settle(false)

    expect(convShadow(wrapper).querySelector('[data-control="permission-mode"] .dac-option-label')?.textContent).toContain('Bypass')
    await typeAndSend(wrapper, '直接执行')

    expect(apiMocks.topicApi.createTopic).toHaveBeenCalledWith('直接执行', { agent_id: 'agent_widget', permission_mode: 'bypassPermissions' })
  })

  it('persists permission mode switches for an existing widget topic', async () => {
    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await wrapper.get('[data-testid="history-topic-topic-1"]').trigger('click')
    await settle(false)
    await choosePermissionMode(wrapper, 'acceptEdits')

    expect(apiMocks.topicApi.updateTopic).toHaveBeenCalledWith('topic-1', { permission_mode: 'acceptEdits' })
  })

  it('keeps the first sent conversation at the top when initial history load resolves late', async () => {
    let resolveTopics
    apiMocks.topicApi.listTopics.mockReturnValue(new Promise((resolve) => {
      resolveTopics = resolve
    }))
    apiMocks.topicApi.createTopic.mockResolvedValue(topic('topic-new', '新话题', {
      message_count: 0,
      last_message_preview: '',
      updated_at: '2026-04-30T09:00:00'
    }))

    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await wrapper.get('[data-testid="new-conversation"]').trigger('click')
    await typeAndSend(wrapper, '首次输入创建会话')

    resolveTopics([
      topic('topic-1', '最近 30 天工作流发布趋势'),
      topic('topic-2', 'smoke-ok 测试')
    ])
    await settle(false)

    expect(wrapper.findAll('.query-session-title').map((item) => item.text())).toEqual([
      '首次输入创建会话',
      '最近 30 天工作流发布趋势',
      'smoke-ok 测试'
    ])
    expect(wrapper.get('[data-testid="history-topic-topic-new"]').classes()).toContain('active')
  })

  it('discards a late createTopic response if the user switched topics while creation was in flight', async () => {
    let resolveCreate
    apiMocks.topicApi.createTopic.mockReturnValue(new Promise((resolve) => { resolveCreate = resolve }))

    const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    const sendPromise = convEl(wrapper).sendMessage('延迟创建的问题')
    await nextTick()
    // User switches to topic-2 while createTopic is still pending
    await wrapper.get('[data-testid="history-topic-topic-2"]').trigger('click')
    await settle(false)
    expect(state.topicId).toBe('topic-2')

    // Now the stale createTopic resolves
    resolveCreate(topic('topic-stale', '延迟创建的问题'))
    await sendPromise
    await settle(false)

    // Must remain on topic-2 and must NOT deliver the abandoned message into topic-2
    expect(state.topicId).toBe('topic-2')
    expect(apiMocks.taskApi.deliverMessage).not.toHaveBeenCalled()
  })

  it('loads topics without agent id filter when agentId is not configured', async () => {
    const { wrapper } = mountChat({ config: { agentId: '', displayMode: 'inline' } })
    await settle(false)

    expect(wrapper.find('.query-workbench').exists()).toBe(true)
    expect(apiMocks.topicApi.listTopics).toHaveBeenCalledWith({ page: 1, page_size: 50, agent_id: undefined })
    expect(apiMocks.topicApi.createTopic).not.toHaveBeenCalled()
  })

  it('renders floating as a compact panel with history drawer and no delete actions', async () => {
    const { wrapper } = mountChat({ config: { displayMode: 'floating' }, state: { historyOpen: true } })
    await settle(false)

    expect(wrapper.find('.query-workbench').classes()).toContain('is-floating')
    expect(wrapper.find('.query-sidebar').exists()).toBe(true)
    expect(wrapper.find('.query-sidebar-backdrop').exists()).toBe(true)
    expect(convShadow(wrapper).querySelector('[data-control="model"]')?.textContent).toContain('claude-opus-4-6')
    expect(wrapper.find('[data-testid^="delete-topic-"]').exists()).toBe(false)
  })

  it('allows switching to an existing topic or starting new mid-run without cancelling backend task', async () => {
    let resolveStream
    apiMocks.taskApi.streamSdkEvents.mockImplementation(() => new Promise((resolve) => {
      resolveStream = resolve
    }))
    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await typeAndSend(wrapper, '你好')
    const topicButton = wrapper.get('[data-testid="history-topic-topic-2"]')
    expect(topicButton.attributes('disabled')).toBeUndefined()

    await topicButton.trigger('click')
    await settle(false)
    expect(apiMocks.taskApi.cancelTask).not.toHaveBeenCalled()
    expect(convText(wrapper)).toContain('topic-2 历史回复')

    await wrapper.get('[data-testid="new-conversation"]').trigger('click')
    await settle(false)
    expect(apiMocks.taskApi.cancelTask).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('您可以问我以下问题')

    resolveStream?.()
  })

  it('reattaches the running task at resume_after_seq when returning to a detached conversation', async () => {
    const streams = []
    let topicAFinished = false
    apiMocks.topicApi.listTopics.mockResolvedValue([
      topic('topic-b', '另一个运行会话', { current_task_id: 'task-b', current_task_status: 'running' })
    ])
    apiMocks.topicApi.createTopic.mockResolvedValue(topic('topic-a', '当前新会话', {
      message_count: 0,
      last_message_preview: '',
      updated_at: '2026-04-30T09:00:00'
    }))
    apiMocks.topicApi.getTopic.mockImplementation(async (id) => {
      if (id === 'topic-a') return { topic_id: id, current_task_id: 'task-a', current_task_status: topicAFinished ? 'finished' : 'running' }
      if (id === 'topic-b') return { topic_id: id, current_task_id: 'task-b', current_task_status: 'running' }
      return { topic_id: id, current_task_id: '', current_task_status: '' }
    })
    apiMocks.topicApi.getTopicMessages.mockImplementation(async (topicId) => {
      if (topicId === 'topic-a') {
        return {
          topic_id: topicId,
          total: 2,
          items: [
            { message_id: 'user-a', sender_type: 'user', content: '新会话问题', seq_id: 1 },
            {
              message_id: 'assistant-a',
              sender_type: 'assistant',
              status: topicAFinished ? 'success' : 'running',
              task_id: 'task-a',
              content: '',
              blocks: topicAFinished ? [{ type: 'main_text', text: '恢复完成' }] : [],
              resume_after_seq: 7,
              seq_id: 2
            }
          ]
        }
      }
      if (topicId === 'topic-b') {
        return {
          topic_id: topicId,
          total: 2,
          items: [
            { message_id: 'user-b', sender_type: 'user', content: '另一个问题', seq_id: 1 },
            {
              message_id: 'assistant-b',
              sender_type: 'assistant',
              status: 'running',
              task_id: 'task-b',
              content: '',
              blocks: [],
              resume_after_seq: 3,
              seq_id: 2
            }
          ]
        }
      }
      return messagePage(topicId, `${topicId} 历史回复`)
    })
    apiMocks.taskApi.deliverMessage.mockResolvedValue({ task_id: 'task-a' })
    apiMocks.taskApi.streamSdkEvents.mockImplementation((taskId, options = {}) => new Promise((resolve, reject) => {
      const stream = { taskId, options, resolve, reject }
      streams.push(stream)
      options.signal?.addEventListener('abort', () => {
        const error = new Error('aborted')
        error.name = 'AbortError'
        reject(error)
      })
    }))
    apiMocks.taskApi.getTask.mockImplementation(async (taskId) => ({
      task_id: taskId,
      topic_id: taskId === 'task-a' ? 'topic-a' : 'topic-b',
      task_status: 'finished'
    }))

    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await typeAndSend(wrapper, '新会话问题')
    expect(streams.map((s) => s.taskId)).toEqual(['task-a'])

    await wrapper.get('[data-testid="history-topic-topic-b"]').trigger('click')
    await settle()
    expect(streams.map((s) => s.taskId)).toEqual(['task-a', 'task-b'])
    expect(apiMocks.taskApi.cancelTask).not.toHaveBeenCalled()
    expect(convShadow(wrapper).querySelector('[part~="stop-button"]')).toBeTruthy()

    await wrapper.get('[data-testid="history-topic-topic-a"]').trigger('click')
    await settle()
    expect(streams.map((s) => s.taskId)).toEqual(['task-a', 'task-b', 'task-a'])
    expect(streams.at(-1).options.afterId).toBe(7)
    expect(convShadow(wrapper).querySelector('[part~="stop-button"]')).toBeTruthy()

    const resumedStream = streams.at(-1)
    resumedStream.options.onRecord({ seq_id: 8, record_type: 'stream', data: { type: 'message_start', usage: {} } })
    resumedStream.options.onRecord({ seq_id: 9, record_type: 'stream', data: { type: 'content_block_start', index: 0, content_block: { type: 'text' } } })
    resumedStream.options.onRecord({ seq_id: 10, record_type: 'stream', data: { type: 'content_block_delta', index: 0, delta: { type: 'text_delta', text: '恢复完成' } } })
    resumedStream.options.onRecord({ seq_id: 11, record_type: 'stream', data: { type: 'content_block_stop', index: 0 } })
    resumedStream.options.onRecord({ seq_id: 12, record_type: 'done', data: {} })
    topicAFinished = true
    resumedStream.resolve()
    await settle()

    expect(convText(wrapper)).toContain('恢复完成')
    expect(convShadow(wrapper).querySelector('[part~="stop-button"]')).toBeNull()
  })

  it('does not emit message:done when loading an already-finished topic or when explicitly cancelled', async () => {
    // 1. Already-finished topic
    apiMocks.topicApi.getTopic.mockResolvedValue({
      topic_id: 'topic-2',
      current_task_id: 'task-old',
      current_task_status: 'finished'
    })
    const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await wrapper.get('[data-testid="history-topic-topic-2"]').trigger('click')
    await settle(false)
    const doneAfterLoad = (wrapper.emitted('event') || []).filter(([e]) => e.name === 'message:done')
    const sentAfterLoad = (wrapper.emitted('event') || []).filter(([e]) => e.name === 'message:sent')
    expect(doneAfterLoad).toHaveLength(0)
    expect(sentAfterLoad).toHaveLength(0)

    // 2. Explicit cancel does NOT emit message:done
    apiMocks.taskApi.streamSdkEvents.mockImplementation((_taskId, opts) => new Promise((_resolve, reject) => {
      opts.signal?.addEventListener('abort', () => {
        const err = new Error('aborted')
        err.name = 'AbortError'
        reject(err)
      })
    }))
    await typeAndSend(wrapper, '可取消的问题')
    state.cancelSignal += 1
    await settle()

    expect(apiMocks.taskApi.cancelTask).toHaveBeenCalledWith('task-1')
    const doneAfterCancel = (wrapper.emitted('event') || []).filter(([e]) => e.name === 'message:done')
    expect(doneAfterCancel).toHaveLength(0)
  })

  it('emits message:done when a run ends with backend error status', async () => {
    apiMocks.taskApi.getTask.mockResolvedValue({
      task_id: 'task-1',
      task_status: 'error',
      detail: '模型执行失败'
    })
    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await typeAndSend(wrapper, '触发后端错误')

    const doneEvents = (wrapper.emitted('event') || []).filter(([e]) => e.name === 'message:done')
    expect(doneEvents).toContainEqual([{ name: 'message:done', payload: { taskId: 'task-1' } }])
  })

  it('deduplicates terminal events for the same run', async () => {
    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await typeAndSend(wrapper, '去重测试')
    const el = convEl(wrapper)
    // Emit a duplicate complete event for the same taskId
    el.dispatchEvent(new CustomEvent('dataagent-complete', {
      detail: { taskId: 'task-1', status: 'finished' },
      bubbles: true,
      composed: true,
    }))
    await settle(false)

    const doneEvents = (wrapper.emitted('event') || []).filter(([e]) => e.name === 'message:done')
    expect(doneEvents).toHaveLength(1)
  })

  it('sends on plain Enter but keeps Shift+Enter and IME Enter as newline', async () => {
    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    const textarea = convShadow(wrapper).querySelector('.dac-input')
    convEl(wrapper).value = '你好'
    await nextTick()

    const shiftEvent = new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, cancelable: true, bubbles: true })
    textarea.dispatchEvent(shiftEvent)
    await settle(false)
    expect(shiftEvent.defaultPrevented).toBe(false)
    expect(apiMocks.taskApi.deliverMessage).not.toHaveBeenCalled()

    const imeEvent = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true })
    Object.defineProperty(imeEvent, 'isComposing', { value: true })
    textarea.dispatchEvent(imeEvent)
    await settle(false)
    expect(apiMocks.taskApi.deliverMessage).not.toHaveBeenCalled()

    const enterEvent = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true })
    textarea.dispatchEvent(enterEvent)
    await settle()
    expect(enterEvent.defaultPrevented).toBe(true)
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledWith(expect.objectContaining({
      content: '你好',
      agent_id: 'agent_widget'
    }))
  })

  it('queues outbound messages until runtime config is ready', async () => {
    let resolveConfig
    apiMocks.runtimeApi.getConfig.mockReturnValue(new Promise((resolve) => {
      resolveConfig = resolve
    }))
    const { state } = mountChat({ config: { displayMode: 'inline' } })

    state.outboundMessage = 'queued outbound question'
    await nextTick()
    await flushPromises()
    expect(apiMocks.taskApi.deliverMessage).not.toHaveBeenCalled()

    resolveConfig({
      default_provider_id: 'anthropic_compatible',
      default_model: 'claude-opus-4-6',
      providers: [
        {
          provider_id: 'anthropic_compatible',
          display_name: 'Anthropic Compatible',
          models: ['claude-opus-4-6'],
          default_model: 'claude-opus-4-6',
          enabled: true
        }
      ]
    })
    await settle()

    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledWith(expect.objectContaining({
      content: 'queued outbound question',
      agent_id: 'agent_widget'
    }))
  })

  it('lets the UI queue flush before delivering a pending host outbound message without concurrent submission', async () => {
    const streamResolvers = new Map()
    let taskSeq = 0
    apiMocks.taskApi.deliverMessage.mockImplementation(async () => ({ task_id: `task-${++taskSeq}` }))
    apiMocks.taskApi.streamSdkEvents.mockImplementation((taskId) => new Promise((resolve) => {
      streamResolvers.set(taskId, resolve)
    }))
    apiMocks.taskApi.getTask.mockImplementation(async (taskId) => ({
      task_id: taskId,
      task_status: 'finished'
    }))

    const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    // 1. Start task-1
    await typeAndSend(wrapper, '第一条')
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledTimes(1)

    // 2. Enqueue UI item while task-1 is running (does not trigger message_send yet)
    await typeAndSend(wrapper, 'UI排队消息')
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledTimes(1)
    expect(convShadow(wrapper).querySelectorAll('[part~="queue-item"]')).toHaveLength(1)

    // 3. Also submit host outboundMessage while task-1 is running
    state.outboundMessage = '宿主待发消息'
    await nextTick()
    await flushPromises()
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledTimes(1)

    // 4. Finish task-1 -> UI queue gets first turn (task-2), host outbound waits!
    streamResolvers.get('task-1')()
    await settle()
    expect(apiMocks.taskApi.deliverMessage.mock.calls.map(([req]) => req.content)).toEqual(['第一条', 'UI排队消息'])

    // 5. Finish task-2 -> now host outbound delivers (task-3)
    streamResolvers.get('task-2')()
    await settle()
    expect(apiMocks.taskApi.deliverMessage.mock.calls.map(([req]) => req.content)).toEqual(['第一条', 'UI排队消息', '宿主待发消息'])

    streamResolvers.get('task-3')?.()
  })

  it('delivers host outbound message after an in-flight composer send completes instead of dropping it', async () => {
    let resolveFirstDeliver
    const streamResolvers = new Map()
    let taskSeq = 0
    apiMocks.taskApi.deliverMessage.mockImplementationOnce(() => new Promise((resolve) => {
      resolveFirstDeliver = () => resolve({ task_id: `task-${++taskSeq}` })
    })).mockImplementation(async () => ({ task_id: `task-${++taskSeq}` }))
    apiMocks.taskApi.streamSdkEvents.mockImplementation((taskId) => new Promise((resolve) => {
      streamResolvers.set(taskId, resolve)
    }))
    apiMocks.taskApi.getTask.mockImplementation(async (taskId) => ({
      task_id: taskId,
      task_status: 'finished'
    }))

    const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    // Start composer send whose deliverMessage is still unresolved (SDK preparing phase, no taskId yet)
    convEl(wrapper).value = '用户输入首条'
    await nextTick()
    convShadow(wrapper).querySelector('[part~="send-button"]').click()
    await flushPromises()
    await nextTick()
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledTimes(1)

    // Host invokes sendMessage while the first send is still preparing
    state.outboundMessage = '宿主跟进消息'
    await flushPromises()
    await nextTick()
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledTimes(1)

    // First send accepts and starts task-1; outbound must wait until task-1 finishes
    resolveFirstDeliver()
    await settle()
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledTimes(1)

    // Finish task-1 -> pending outbound message is delivered now
    streamResolvers.get('task-1')()
    await settle()
    expect(apiMocks.taskApi.deliverMessage.mock.calls.map(([req]) => req.content)).toEqual([
      '用户输入首条',
      '宿主跟进消息',
    ])
    streamResolvers.get('task-2')?.()
  })

  it('delivers host outbound message after an in-flight composer send fails', async () => {
    let rejectFirstDeliver
    apiMocks.taskApi.deliverMessage
      .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectFirstDeliver = reject }))
      .mockResolvedValue({ task_id: 'task-2' })
    apiMocks.taskApi.getTask.mockResolvedValue({ task_id: 'task-2', task_status: 'finished' })

    const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    convEl(wrapper).value = '失败的首条'
    await nextTick()
    convShadow(wrapper).querySelector('[part~="send-button"]').click()
    await flushPromises()
    await nextTick()

    state.outboundMessage = '失败后的宿主消息'
    await flushPromises()
    await nextTick()
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledTimes(1)

    // First send rejects -> send-end clears in-flight state and triggers delivery of pending outbound message
    rejectFirstDeliver(new Error('network error'))
    await settle()
    expect(apiMocks.taskApi.deliverMessage.mock.calls.map(([req]) => req.content)).toEqual([
      '失败的首条',
      '失败后的宿主消息',
    ])
  })

  it('shows answer finish time after streaming and after history reload', async () => {
    const createdAt = '2026-11-27T09:00:00'
    const finishedAt = '2026-11-27T09:05:00'
    let finishStream
    let releaseHistory
    const historyReady = new Promise((resolve) => { releaseHistory = resolve })
    apiMocks.topicApi.getTopicMessages.mockImplementation(async (topicId) => {
      if (topicId === 'topic-new') {
        await historyReady
        return {
          topic_id: topicId,
          total: 2,
          items: [
            { message_id: 'msg-user', sender_type: 'user', content: '你好', created_at: createdAt, seq_id: 1 },
            {
              message_id: 'msg-topic-new',
              sender_type: 'assistant',
              status: 'success',
              blocks: [{ type: 'main_text', text: 'smoke-ok' }],
              created_at: createdAt,
              finished_at: finishedAt,
              seq_id: 2
            }
          ]
        }
      }
      return messagePage(topicId, `${topicId} 历史回复`)
    })
    apiMocks.taskApi.streamSdkEvents.mockImplementation(async (_taskId, options) => {
      options.onRecord({ record_type: 'stream', data: { type: 'message_start', usage: {} } })
      options.onRecord({ record_type: 'stream', data: { type: 'content_block_start', index: 0, content_block: { type: 'text' } } })
      options.onRecord({ record_type: 'stream', data: { type: 'content_block_delta', index: 0, delta: { type: 'text_delta', text: 'smoke-ok' } } })
      options.onRecord({ record_type: 'stream', data: { type: 'content_block_stop', index: 0 } })
      await new Promise((resolve) => { finishStream = resolve })
      options.onRecord({ record_type: 'done', data: {} })
    })
    apiMocks.taskApi.getTask.mockResolvedValue({ task_id: 'task-1', task_status: 'finished', finished_at: finishedAt })

    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)

    await typeAndSend(wrapper, '你好')
    expect(convShadow(wrapper).querySelector('.dac-message-assistant .dac-time')).toBeNull()
    expect(convText(wrapper)).toContain('smoke-ok')

    finishStream()
    await settle()
    expect(convShadow(wrapper).querySelector('.dac-message-assistant .dac-time')?.textContent).toBe('09:05')

    releaseHistory()
    await settle()
    expect(convShadow(wrapper).querySelector('.dac-message-assistant .dac-time')?.textContent).toBe('09:05')
    expect(convShadow(wrapper).querySelector('.dac-message-user .dac-time')?.textContent).toBe('09:00')
  })

  it.each(['inline', 'floating'])('renders and answers AskUserQuestion in %s mode, with retry on failure', async (displayMode) => {
    let controls
    apiMocks.taskApi.streamSdkEvents.mockImplementation((_taskId, options) => new Promise((resolve) => {
      controls = { options, resolve }
    }))
    const { wrapper } = mountChat({ config: { displayMode } })
    await settle(false)
    await typeAndSend(wrapper, '请确认统计口径')

    const record = (record_type, data) => controls.options.onRecord({ record_type, data })
    record('stream', { type: 'message_start', usage: {} })
    record('stream', { type: 'content_block_start', index: 0, content_block: { type: 'tool_use', id: 'ask-1', name: 'AskUserQuestion' } })
    record('stream', { type: 'content_block_stop', index: 0 })
    record('question_request', {
      request_id: 'question-1',
      questions: [{ header: '口径', question: '按什么维度统计？', options: [{ label: '按天', description: '每天汇总' }] }],
    })
    await settle()

    expect(convShadow(wrapper).querySelector('.dac-q-card')?.textContent).toContain('按什么维度统计？')
    expect(convShadow(wrapper).querySelector('.tool-output')).toBeNull()
    expect(convShadow(wrapper).querySelector('.dac-activity')).toBeNull()

    apiMocks.taskApi.submitQuestionAnswer.mockRejectedValueOnce(new Error('network error'))
    convShadow(wrapper).querySelector('.dac-q-opt').click()
    await settle()
    expect(convShadow(wrapper).querySelector('.dac-q-failed')?.textContent).toContain('提交失败')
    expect(convShadow(wrapper).querySelector('.dac-q-opt').disabled).toBe(false)

    convShadow(wrapper).querySelector('.dac-q-opt').click()
    await settle()
    const answers = [{ header: '口径', question: '按什么维度统计？', selected: ['按天'], other: '', skipped: false }]
    expect(apiMocks.taskApi.submitQuestionAnswer).toHaveBeenLastCalledWith('task-1', 'question-1', answers)
    expect(apiMocks.taskApi.submitQuestionAnswer).toHaveBeenCalledTimes(2)

    record('question_answer', { request_id: 'question-1', answers })
    await settle()
    expect(convShadow(wrapper).querySelector('.dac-q-result')?.textContent).toContain('已补充 1 项 · 按天')
    expect(convShadow(wrapper).querySelector('.dac-activity')).toBeTruthy()
    record('done', {})
    controls.resolve()
    await settle()
  })

  it('renders a tool-produced chart below its tool block and forwards permission remember/note', async () => {
    const chartSpec = JSON.stringify({
      kind: 'chart_spec',
      version: 1,
      chart_type: 'line',
      title: '发布趋势',
      x_field: 'stat_day',
      series: [{ name: '发布次数', field: 'publish_cnt', type: 'line' }],
      dataset: [{ stat_day: '2026-03-10', publish_cnt: 3 }],
      error: null
    })
    let resolveStream
    apiMocks.taskApi.streamSdkEvents.mockImplementation(async (_taskId, options) => {
      options.onRecord({ record_type: 'stream', data: { type: 'message_start', usage: {} } })
      options.onRecord({ record_type: 'stream', data: { type: 'content_block_start', index: 0, content_block: { type: 'tool_use', id: 'tool-chart', name: 'Bash' } } })
      options.onRecord({ record_type: 'stream', data: { type: 'content_block_stop', index: 0 } })
      options.onRecord({ record_type: 'tool_result', data: { tool_use_id: 'tool-chart', content: [{ type: 'text', text: `build ok\n${chartSpec}` }] } })
      options.onRecord({
        record_type: 'permission_request',
        data: {
          request_id: 'req-w1',
          tool_call_id: 'c-1',
          tool_name: 'create_table',
          tool_title: '创建表',
          risk_level: 'high',
          title: '创建表 需要你确认',
          summary: '创建表',
          destructive: false
        }
      })
      await new Promise((resolve) => { resolveStream = resolve })
    })

    const { wrapper } = mountChat({ config: { displayMode: 'inline' } })
    await settle(false)
    await typeAndSend(wrapper, '建表并画图')

    expect(convShadow(wrapper).querySelector('.tool-chart-below')).toBeTruthy()
    const allowSession = convShadow(wrapper).querySelector('.v2-perm-btn.allow-session')
    expect(allowSession).toBeTruthy()
    allowSession.click()
    await settle()
    expect(apiMocks.taskApi.submitPermissionDecision).toHaveBeenCalledWith('task-1', 'req-w1', 'allow', '', 'session')
    resolveStream?.()
  })

  it('activates local demo transport only when agentId is demo and config fails without login rejection', async () => {
    apiMocks.runtimeApi.getConfig.mockRejectedValue(new Error('backend unreachable'))
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})

    const { wrapper } = mountChat({ config: { displayMode: 'inline', agentId: 'demo' } })
    await settle(false)
    expect(convShadow(wrapper).querySelector('[data-control="model"]')?.textContent).toContain('mock-gpt-4o')

    await typeAndSend(wrapper, '演示提问')
    expect(wrapper.emitted('event')).toContainEqual([expect.objectContaining({ name: 'message:sent' })])
    expect(convText(wrapper)).toContain('演示提问')
    expect(warn).toHaveBeenCalled()
  })

  describe('inline history sidebar breakpoint behavior', () => {
    const stubContainerWidth = (initialWidth) => {
      let currentWidth = initialWidth
      let callback = null
      vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(() => ({
        width: currentWidth, height: 600, top: 0, left: 0, right: currentWidth, bottom: 600, x: 0, y: 0, toJSON: () => ({})
      }))
      const OrigResizeObserver = globalThis.ResizeObserver
      globalThis.ResizeObserver = class {
        constructor(cb) { callback = cb }
        observe() {}
        disconnect() { callback = null }
      }
      return {
        resize: async (nextWidth) => {
          currentWidth = nextWidth
          callback?.([{ borderBoxSize: [{ inlineSize: nextWidth }], contentRect: { width: nextWidth } }])
          await nextTick()
        },
        restore: () => { globalThis.ResizeObserver = OrigResizeObserver }
      }
    }

    it('starts collapsed in narrow inline (440px and 600px) and collapses after selecting topic, clicking mask, or starting a new conversation', async () => {
      const obs = stubContainerWidth(440)
      try {
        const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
        await settle(false)

        expect(wrapper.find('.query-workbench').classes()).toContain('is-narrow-inline')
        expect(wrapper.find('.query-sidebar').exists()).toBe(false)
        expect(wrapper.find('.query-sidebar-backdrop').exists()).toBe(false)
        expect(convEl(wrapper)).toBeTruthy()
        const toggle = wrapper.get('[data-testid="inline-history-toggle"]')
        expect(toggle.attributes('aria-expanded')).toBe('false')

        await toggle.trigger('click')
        expect(wrapper.find('.query-sidebar').exists()).toBe(true)
        expect(wrapper.find('.query-sidebar-backdrop').exists()).toBe(true)
        expect(toggle.attributes('aria-expanded')).toBe('true')
        expect(state.track).toHaveBeenCalledWith('history_open')
        expect(wrapper.emitted('event')).toContainEqual([{ name: 'history:open' }])

        await wrapper.get('[data-testid="history-topic-topic-2"]').trigger('click')
        await settle(false)
        expect(state.topicId).toBe('topic-2')
        expect(wrapper.find('.query-sidebar').exists()).toBe(false)
        expect(wrapper.find('.query-sidebar-backdrop').exists()).toBe(false)

        await toggle.trigger('click')
        await wrapper.get('.query-sidebar-backdrop').trigger('click')
        expect(state.topicId).toBe('topic-2')
        expect(wrapper.find('.query-sidebar').exists()).toBe(false)

        await toggle.trigger('click')
        await wrapper.get('[data-testid="new-conversation"]').trigger('click')
        await settle(false)
        expect(state.topicId).toBeNull()
        expect(wrapper.find('.query-sidebar').exists()).toBe(false)

        await obs.resize(600)
        const boundary = mountChat({ config: { displayMode: 'inline' } })
        await settle(false)
        expect(boundary.wrapper.find('.query-sidebar').exists()).toBe(false)
        expect(boundary.wrapper.find('[data-testid="inline-history-toggle"]').exists()).toBe(true)
      } finally { obs.restore() }
    })

    it('hides the narrow inline history toggle and sidebar when login is required', async () => {
      const obs = stubContainerWidth(440)
      try {
        const { wrapper } = mountChat({
          config: { displayMode: 'inline', userId: '', headers: { 'X-DataAgent-Client': 'widget', 'X-DataAgent-Website-Id': 'demo' } }
        })
        await flushPromises()
        expect(wrapper.find('[data-testid="widget-login-required"]').exists()).toBe(true)
        expect(wrapper.find('[data-testid="inline-history-toggle"]').exists()).toBe(false)
        expect(wrapper.find('.query-sidebar').exists()).toBe(false)
      } finally { obs.restore() }
    })

    it('keeps wide inline (>600px) sidebar always visible and transitions dynamically across 600px', async () => {
      const obs = stubContainerWidth(800)
      try {
        const { wrapper, state } = mountChat({ config: { displayMode: 'inline' } })
        await settle(false)
        expect(wrapper.find('.query-sidebar').exists()).toBe(true)
        expect(wrapper.find('[data-testid="inline-history-toggle"]').exists()).toBe(false)

        await wrapper.get('[data-testid="history-topic-topic-2"]').trigger('click')
        await settle(false)
        expect(state.topicId).toBe('topic-2')
        expect(wrapper.find('.query-sidebar').exists()).toBe(true)

        await obs.resize(440)
        expect(wrapper.find('.query-sidebar').exists()).toBe(false)
        expect(wrapper.find('[data-testid="inline-history-toggle"]').exists()).toBe(true)

        await obs.resize(800)
        expect(wrapper.find('.query-sidebar').exists()).toBe(true)
        expect(wrapper.find('[data-testid="inline-history-toggle"]').exists()).toBe(false)
      } finally { obs.restore() }
    })

    it('keeps floating panel history drawer unchanged and never renders the inline history toggle', async () => {
      const obs = stubContainerWidth(440)
      try {
        const { wrapper, state } = mountChat({ config: { displayMode: 'floating' } })
        await settle(false)
        expect(wrapper.find('[data-testid="inline-history-toggle"]').exists()).toBe(false)
        expect(wrapper.find('.query-sidebar').exists()).toBe(false)

        state.historyOpen = true
        await nextTick()
        expect(wrapper.find('.query-sidebar').exists()).toBe(true)
        expect(wrapper.find('.query-sidebar-backdrop').exists()).toBe(true)
        expect(wrapper.find('[data-testid="inline-history-toggle"]').exists()).toBe(false)

        await wrapper.get('.query-sidebar-backdrop').trigger('click')
        expect(state.historyOpen).toBe(false)
        expect(wrapper.find('.query-sidebar').exists()).toBe(false)
      } finally { obs.restore() }
    })
  })

  it('renders the shared permission mode options in the same order, labels, and descriptions', async () => {
    const { wrapper } = mountChat()
    await settle(false)
    const trigger = convShadow(wrapper).querySelector('[data-control="permission-mode"]')
    trigger.click()
    await nextTick()
    const rendered = [...trigger.closest('.dac-option-picker').querySelectorAll('[role="option"]')].map((el) => ({
      value: el.getAttribute('data-value'),
      label: el.querySelector('.dac-option-name')?.textContent,
      desc: el.querySelector('.dac-option-desc')?.textContent,
    }))
    expect(rendered).toEqual(PERMISSION_MODE_OPTIONS.map(({ value, label, desc }) => ({ value, label, desc })))
  })

  it('groups default-assistant sub-conversations, opens child with SQL and back-link, and quotes back to Widget parent', async () => {
    apiMocks.topicApi.listTopics.mockResolvedValue([
      topic('w-parent', '华东退货率分析', {
        agent_id: 'agent_default',
        updated_at: '2026-12-28T08:00:00',
      }),
      topic('w-child', '华东退货率', {
        agent_id: 'agent_sales',
        parent_topic_id: 'w-parent',
        agent: { agent_id: 'agent_sales', name: '销售问数' },
        updated_at: '2026-12-28T08:05:00',
      }),
    ])
    apiMocks.topicApi.getTopicMessages.mockImplementation(async (id) => ({
      items: id === 'w-child'
        ? [{ message_id: 'cm1', sender_type: 'assistant', content: '华东退货率 4.8%', blocks: [{ type: 'tool_use', tool_id: 'sql-1', tool_name: 'run_sql', input: { sql: 'SELECT 4.8' }, output: '4.8' }, { type: 'main_text', text: '华东退货率 4.8%' }] }]
        : [{ message_id: 'pm1', sender_type: 'assistant', content: '销售问数结果：4.8%' }],
      total: 1,
    }))

    const { wrapper, state } = mountChat({
      config: { displayMode: 'inline', agentId: 'agent_default' },
    })
    await settle(false)

    expect(apiMocks.topicApi.listTopics).toHaveBeenCalledWith(expect.objectContaining({
      agent_id: 'agent_default',
      include_children: true,
    }))
    const childBtn = wrapper.get('[data-testid="history-topic-w-child"]')
    expect(childBtn.classes()).toContain('is-child')
    expect(childBtn.text()).toContain('销售问数 · 子会话')

    await childBtn.trigger('click')
    await settle(false)
    expect(state.topicId).toBe('w-child')
    expect(wrapper.get('[data-testid="widget-child-bar"]').text()).toContain('销售问数 · 子会话')
    expect(wrapper.get('[data-testid="widget-parent-back"]').text()).toContain('来自「我的助手」：华东退货率分析')

    // Click 「回复」 in child -> returns to Widget parent with removable quote chip
    convShadow(wrapper).querySelector('[part~="child-reply-button"]').click()
    await settle(false)
    expect(state.topicId).toBe('w-parent')
    expect(convShadow(wrapper).querySelector('.dac-quote-bar')?.textContent).toContain('销售问数 · 华东退货率')

    await typeAndSend(wrapper, '按品类拆')
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledWith(expect.objectContaining({
      topic_id: 'w-parent',
      content: '按品类拆',
      quoted_topic_id: 'w-child',
    }))
  })

  it('treats waiting_child as active working state in Widget', async () => {
    const { wrapper, state } = mountChat({
      config: { displayMode: 'inline', agentId: 'agent_default' },
    })
    await settle(false)
    await wrapper.get('[data-testid="history-topic-topic-1"]').trigger('click')
    await settle(false)

    const el = wrapper.element.querySelector('dataagent-widget-conversation')
    el.dispatchEvent(new CustomEvent('dataagent-run-change', {
      detail: { taskId: 'task-parent-1', status: 'waiting_child', detail: '' },
    }))
    await nextTick()
    expect(state.isBusy).toBe(true)
    expect(wrapper.get('[data-testid="history-topic-topic-1"]').find('.query-session-spinner').exists()).toBe(true)
  })
})
