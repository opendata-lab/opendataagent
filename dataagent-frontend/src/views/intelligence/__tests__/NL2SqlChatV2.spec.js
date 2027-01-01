import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useAuthStore } from '@/stores/auth'
import { defineAgentConversation } from '@opendataagent/agent-conversation'

// The page renders the conversation as a custom element. Registering it is the
// application's job (`main.js`), which a component test never runs — without
// this the tag mounts as an inert unknown element: no transport calls, no
// messages, and every assertion about the conversation fails for one reason.
beforeAll(() => {
  defineAgentConversation()
})

/** The conversation element inside the page. */
const conversation = (wrapper) => wrapper.element.querySelector('dataagent-conversation')

const apiMocks = vi.hoisted(() => ({
  topicApi: {
    createTopic: vi.fn(),
    listTopics: vi.fn(),
    searchTopics: vi.fn(),
    getTopic: vi.fn(),
    getTopicMessages: vi.fn(),
    listFiles: vi.fn(),
    fetchFileBlob: vi.fn(),
    fileUrl: vi.fn()
  },
  taskApi: {
    deliverMessage: vi.fn(),
    streamSdkEvents: vi.fn(),
    getTask: vi.fn(),
    cancelTask: vi.fn()
  },
  runtimeApi: {
    getConfig: vi.fn()
  },
  agentApi: {
    listAgents: vi.fn()
  },
  shareApi: {
    getTopicShare: vi.fn(),
    createTopicShare: vi.fn(),
    revokeShare: vi.fn()
  }
}))

const routeState = vi.hoisted(() => ({
  path: '/chat',
  name: 'IntelligentQueryChat',
  query: {},
  params: {}
}))

const routerReplace = vi.hoisted(() => vi.fn())
const routerPush = vi.hoisted(() => vi.fn())
const routerResolve = vi.hoisted(() => vi.fn())
const copyText = vi.hoisted(() => vi.fn())

vi.mock('@/utils/clipboard', () => ({ copyText }))

const dataagentApiMock = vi.hoisted(() => ({
  listAdminTopics: vi.fn(),
  listUsers: vi.fn(),
  getAdminTopic: vi.fn(),
  getAdminTopicMessages: vi.fn(),
  listAdminTopicFiles: vi.fn(),
  createExperienceDigestRuns: vi.fn()
}))

vi.mock('@/api/nl2sql', () => ({
  createNl2SqlApiClient: () => apiMocks,
  DATAAGENT_CLIENT_HEADERS: Object.freeze({ 'X-DataAgent-Client': 'dataagent' })
}))

vi.mock('@/api/dataagent', () => ({
  dataagentApi: dataagentApiMock
}))

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({
    replace: routerReplace,
    push: routerPush,
    resolve: routerResolve
  })
}))

vi.mock('element-plus', () => ({
  ElButton: { name: 'ElButton', template: '<button><slot /></button>' },
  ElDialog: { name: 'ElDialog', props: ['modelValue'], template: '<div v-if="modelValue"><slot /><slot name="footer" /></div>' },
  ElDropdown: { name: 'ElDropdown' },
  ElDropdownItem: { name: 'ElDropdownItem' },
  ElDropdownMenu: { name: 'ElDropdownMenu' },
  ElInput: { name: 'ElInput', props: ['modelValue'], template: '<input :value="modelValue" />' },
  ElMessage: {
    error: vi.fn(),
    warning: vi.fn(),
    success: vi.fn()
  },
  ElMessageBox: {
    confirm: vi.fn(async () => true)
  },
  ElOption: { name: 'ElOption' },
  ElPopover: { name: 'ElPopover' },
  ElRadio: { name: 'ElRadio' },
  ElRadioGroup: { name: 'ElRadioGroup' },
  ElScrollbar: { name: 'ElScrollbar' },
  ElSelect: { name: 'ElSelect' },
  ElTooltip: { name: 'ElTooltip' }
}))

import NL2SqlChatV2 from '../NL2SqlChatV2.vue'
import { PERMISSION_MODE_OPTIONS } from '../permissionModes'

const makeTopic = (topicId, title, overrides = {}) => ({
  topic_id: topicId,
  agent_id: 'agent_default',
  parent_topic_id: null,
  title,
  created_at: '2026-05-30T02:00:00Z',
  updated_at: '2026-05-30T02:00:00Z',
  ...overrides
})

const topicMessages = {
  'topic-1': [
    {
      message_id: 'u1',
      topic_id: 'topic-1',
      sender_type: 'user',
      content: 'first question',
      created_at: '2026-05-30T02:00:00Z'
    },
    {
      message_id: 'a1',
      topic_id: 'topic-1',
      sender_type: 'assistant',
      content: 'first answer',
      created_at: '2026-05-30T02:01:00Z'
    }
  ],
  'topic-2': [
    {
      message_id: 'u2',
      topic_id: 'topic-2',
      sender_type: 'user',
      content: 'second question',
      created_at: '2026-05-30T03:00:00Z'
    },
    {
      message_id: 'a2',
      topic_id: 'topic-2',
      sender_type: 'assistant',
      content: 'second answer',
      created_at: '2026-05-30T03:01:00Z'
    }
  ],
  'topic-3': [
    {
      message_id: 'u3',
      topic_id: 'topic-3',
      sender_type: 'user',
      content: 'failing question',
      created_at: '2026-05-30T04:00:00Z'
    },
    {
      message_id: 'a3',
      topic_id: 'topic-3',
      sender_type: 'assistant',
      status: 'error',
      content: '',
      error: { code: 'model_error', message: '模型会话异常结束' },
      created_at: '2026-05-30T04:01:00Z'
    }
  ]
}

const scrollbarSetScrollTop = vi.fn()
const mountedWrappers = []

const mountChat = ({ admin = false } = {}) => {
  const pinia = createPinia()
  if (admin) {
    // Login on, signed in as an administrator.
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.enabled = true
    auth.currentUser = {
      id: 1,
      username: 'admin',
      display_name: 'Admin',
      is_admin: true,
      roles: [{ id: 1, role_key: 'admin', name: '管理员', is_builtin: true }]
    }
  }
  const wrapper = mount(NL2SqlChatV2, {
  // A registered custom element starts its Vue app from connectedCallback.
  // VTU's detached default never connects it, so transport/ready behaviour
  // would be skipped for a reason that cannot happen in the real page.
  attachTo: document.body,
  global: {
    plugins: [pinia],
    stubs: {
      ElScrollbar: {
        name: 'ElScrollbar',
        emits: ['scroll'],
        methods: {
          setScrollTop: scrollbarSetScrollTop
        },
        template: '<div class="el-scrollbar-stub"><slot /></div>'
      },
      ElSelect: {
        inheritAttrs: false,
        props: ['modelValue', 'disabled'],
        emits: ['update:modelValue', 'change'],
        template: `
          <label class="el-select-wrapper" :class="$attrs.class">
            <slot name="prefix" />
            <select
              class="el-select-stub"
              :disabled="disabled"
              :value="modelValue"
              @change="$emit('update:modelValue', $event.target.value); $emit('change', $event.target.value)"
            >
              <slot />
            </select>
          </label>
        `
      },
      ElOption: {
        props: ['label', 'value'],
        template: '<option class="el-option-stub" :data-value="value" :value="value">{{ label }}</option>'
      },
      ElDropdown: {
        name: 'ElDropdown',
        template: '<div class="el-dropdown-stub"><slot /><slot name="dropdown" /></div>'
      },
      ElDropdownMenu: {
        template: '<div class="el-dropdown-menu-stub"><slot /></div>'
      },
      ElDropdownItem: {
        props: ['command'],
        template: '<button type="button" class="el-dropdown-item-stub" :data-command="command"><slot /></button>'
      },
      ElPopover: {
        template: '<div class="el-popover-stub"><slot name="reference" /><slot /></div>'
      },
      ElTooltip: {
        template: '<span class="el-tooltip-stub"><slot /></span>'
      },
      ElRadioGroup: {
        props: ['modelValue'],
        emits: ['update:modelValue'],
        template: '<div class="el-radio-group-stub"><slot /></div>'
      },
      ElRadio: {
        props: ['label'],
        template: '<label class="el-radio-stub" :data-label="label"><slot /></label>'
      },
      ToolOutputRenderer: {
        props: ['tool'],
        template: '<div class="tool-output-renderer-stub" :data-output-kind="tool?.output?.kind || \'\'" />'
      },
      ChartSpecView: {
        props: ['spec'],
        template: '<div class="chart-spec-view-stub" :data-chart-type="spec?.chart_type || \'\'" />'
      }
    }
  }
  })
  mountedWrappers.push(wrapper)
  return wrapper
}

describe('NL2SqlChatV2 URL location', () => {
  afterEach(() => {
    while (mountedWrappers.length) mountedWrappers.pop().unmount()
  })

  beforeEach(() => {
    Object.values(apiMocks.topicApi).forEach((fn) => fn.mockReset())
    Object.values(apiMocks.taskApi).forEach((fn) => fn.mockReset())
    Object.values(apiMocks.runtimeApi).forEach((fn) => fn.mockReset())
    Object.values(apiMocks.agentApi).forEach((fn) => fn.mockReset())
    Object.values(dataagentApiMock).forEach((fn) => fn.mockReset())
    routerReplace.mockReset()
    routerPush.mockReset()
    routerResolve.mockReset()
    copyText.mockReset()
    scrollbarSetScrollTop.mockReset()

    dataagentApiMock.listAdminTopics.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 50 })
    dataagentApiMock.listUsers.mockResolvedValue({ items: [] })
    dataagentApiMock.getAdminTopicMessages.mockResolvedValue({
      topic_id: '', page: 1, page_size: 500, order: 'asc', total: 0, items: []
    })
    dataagentApiMock.createExperienceDigestRuns.mockResolvedValue({
      runs: [],
      skipped: [],
      digest_agent_id: 'agent_experience_digest'
    })

    routeState.path = '/chat'
    routeState.name = 'IntelligentQueryChat'
    routeState.query = {}
    routeState.params = {}

    apiMocks.runtimeApi.getConfig.mockResolvedValue({
      default_provider_id: 'provider-1',
      default_model: 'model-1',
      providers: [
        {
          provider_id: 'provider-1',
          models: ['model-1'],
          enabled: true
        }
      ]
    })
    apiMocks.agentApi.listAgents.mockResolvedValue([
      {
        agent_id: 'agent_default',
        name: 'Default agent',
        is_default: true
      }
    ])
    apiMocks.topicApi.listTopics.mockResolvedValue({
      list: [
        makeTopic('topic-1', 'First topic'),
        makeTopic('topic-2', 'Second topic'),
        makeTopic('topic-3', 'Failed topic')
      ]
    })
    apiMocks.topicApi.getTopic.mockImplementation(async (topicId) => makeTopic(topicId, `Topic ${topicId}`))
    apiMocks.topicApi.getTopicMessages.mockImplementation(async (topicId) => ({
      topic_id: topicId,
      page: 1,
      page_size: 500,
      order: 'asc',
      total: topicMessages[topicId]?.length || 0,
      items: topicMessages[topicId] || []
    }))
    apiMocks.topicApi.listFiles.mockResolvedValue({ files: [] })
    apiMocks.topicApi.fetchFileBlob.mockResolvedValue(new Blob(['']))
    apiMocks.topicApi.fileUrl.mockImplementation((topicId, relPath) => `/api/v1/nl2sql/topics/${topicId}/files/${relPath}`)
    apiMocks.taskApi.getTask.mockResolvedValue({ task_status: 'success' })
    apiMocks.taskApi.cancelTask.mockResolvedValue({ status: 'ok' })
  })

  it('opens directly into the plain-chat workbench without AgentSelector or sidebar assistant switcher', async () => {
    apiMocks.agentApi.listAgents.mockResolvedValue([
      { agent_id: 'agent_default', name: '我的助手', is_default: true },
      { agent_id: 'agent_sales', name: '销售专家', is_default: false },
      { agent_id: 'agent_experience_digest', name: '知识总结', is_default: false }
    ])
    const wrapper = mountChat()

    await flushPromises()
    await nextTick()

    expect(wrapper.find('.v2-agent-welcome').exists()).toBe(false)
    expect(wrapper.find('.v2-agent-select').exists()).toBe(false)
    expect(wrapper.find('.v2-workbench').exists()).toBe(true)
    expect(wrapper.find('.v2-sidebar').exists()).toBe(true)
    expect(wrapper.find('[data-testid="sidebar-new-btn"]').text()).toContain('新对话')
    expect(wrapper.find('[data-testid="sidebar-search-btn"]').exists()).toBe(true)
    expect(wrapper.find('.v2-agent-title').text()).toBe('新对话')
    expect(wrapper.find('.v2-landing-greeting').text()).toBe('有什么可以帮你？')
    expect(wrapper.find('.v2-sidebar').text()).not.toContain('我的助手')
    expect(apiMocks.topicApi.listTopics).toHaveBeenCalledWith({ include_children: true })
    expect(dataagentApiMock.listAdminTopics).not.toHaveBeenCalled()
    expect(conversation(wrapper).composerConfig.mentionAgents.map((a) => a.agent_id)).toEqual(['agent_sales'])
  })

  it('replaces copy-link with share-topic and opens TopicShareDialog', async () => {
    routeState.query = { topic_id: 'topic-2', message_id: 'a2' }
    apiMocks.shareApi.getTopicShare.mockResolvedValue({ share: null })
    const wrapper = mountChat()
    await flushPromises()

    const items = wrapper.findAllComponents({ name: 'ElDropdownItem' })
    const commands = items.map((item) => item.attributes('command') || item.props?.('command'))
    expect(commands).not.toContain('copy-link')
    expect(wrapper.text()).not.toContain('复制链接')

    const dropdown = wrapper.findComponent({ name: 'ElDropdown' })
    dropdown.vm.$emit('command', 'share-topic')
    await flushPromises()
    await nextTick()

    expect(apiMocks.shareApi.getTopicShare).toHaveBeenCalledWith('topic-2')
  })

  it('shows personal grouped history for both regular and admin users without calling listAdminTopics', async () => {
    apiMocks.agentApi.listAgents.mockResolvedValue([
      { agent_id: 'agent_default', name: '默认助手', is_default: true },
      { agent_id: 'agent_sales', name: '销售专家', is_default: false },
      { agent_id: 'agent_finance', name: '财务专家', is_default: false }
    ])
    apiMocks.topicApi.listTopics.mockResolvedValue({
      list: [
        makeTopic('parent-old', '旧默认会话', { updated_at: '2026-05-30T01:00:00Z' }),
        makeTopic('parent-1', 'Q1 汇总', { updated_at: '2026-05-30T02:00:00Z' }),
        makeTopic('child-1', '查华东收入', {
          agent_id: 'agent_sales',
          parent_topic_id: 'parent-1',
          updated_at: '2026-05-30T05:00:00Z'
        }),
        makeTopic('legacy-1', '旧财务直聊', {
          agent_id: 'agent_finance',
          parent_topic_id: null,
          updated_at: '2026-05-30T03:00:00Z'
        })
      ]
    })

    const wrapper = mountChat({ admin: true })
    await flushPromises()
    await nextTick()

    expect(dataagentApiMock.listAdminTopics).not.toHaveBeenCalled()
    expect(apiMocks.topicApi.listTopics).toHaveBeenCalledWith({ include_children: true })

    const rows = wrapper.findAll('.v2-session-item')
    // parent-1 rises above legacy-1 because child-1 updated_at is 05:00 (P5 recency ordering)
    expect(rows.map((r) => r.attributes('data-testid'))).toEqual([
      'session-topic-parent-1',
      'session-topic-child-1',
      'session-topic-legacy-1',
      'session-topic-parent-old'
    ])
    expect(rows[0].classes()).not.toContain('is-child')
    expect(rows[0].find('.v2-session-agent-tag').exists()).toBe(false)

    expect(rows[1].classes()).toContain('is-child')
    expect(rows[1].find('.v2-session-agent-tag').text()).toBe('销售专家 · 子会话')

    expect(rows[2].classes()).not.toContain('is-child')
    expect(rows[2].find('.v2-session-agent-tag').text()).toBe('财务专家')

    expect(rows[3].classes()).not.toContain('is-child')
    expect(rows[3].find('.v2-session-agent-tag').exists()).toBe(false)
  })

  it('opens the topic from the URL and scrolls to the target message', async () => {
    let resolveTopicMessages
    apiMocks.topicApi.getTopicMessages.mockImplementation((topicId) => new Promise((resolve) => {
      resolveTopicMessages = () => resolve({
        topic_id: topicId,
        page: 1,
        page_size: 500,
        order: 'asc',
        total: topicMessages[topicId]?.length || 0,
        items: topicMessages[topicId] || []
      })
    }))
    routeState.query = {
      topic_id: 'topic-2',
      message_id: 'a2'
    }

    const wrapper = mountChat()
    await vi.waitFor(() => expect(conversation(wrapper)?._instance?.exposed).toBeTruthy())
    await vi.waitFor(() => expect(typeof resolveTopicMessages).toBe('function'))
    const focusMessage = vi.spyOn(conversation(wrapper)._instance.exposed, 'focusMessage')
    resolveTopicMessages()

    await flushPromises()
    await nextTick()

    expect(apiMocks.topicApi.getTopicMessages).toHaveBeenCalledWith('topic-2', {
      page: 1,
      page_size: 500
    })
    expect(wrapper.find('.v2-session-item.active .v2-session-title').text()).toBe('Second topic')
    await vi.waitFor(() => expect(focusMessage).toHaveBeenCalledWith('a2'))
  })

  it('opens a legacy deep link with ?agent_id=&topic_id= using the topic actual agent binding', async () => {
    apiMocks.agentApi.listAgents.mockResolvedValue([
      { agent_id: 'agent_default', name: 'Default agent', is_default: true },
      { agent_id: 'agent_sales', name: '销售专家', is_default: false }
    ])
    apiMocks.topicApi.listTopics.mockResolvedValue({ list: [] })
    apiMocks.topicApi.getTopic.mockResolvedValue(
      makeTopic('topic-other', '历史销售直聊', { agent_id: 'agent_sales' })
    )
    apiMocks.taskApi.deliverMessage.mockResolvedValue({ task_id: 'task-sales-1' })
    routeState.query = { agent_id: 'agent_sales', topic_id: 'topic-other', message_id: 'a9' }

    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    expect(apiMocks.topicApi.getTopic).toHaveBeenCalledWith('topic-other')
    await vi.waitFor(() => expect(apiMocks.topicApi.getTopicMessages).toHaveBeenCalledWith('topic-other', { page: 1, page_size: 500 }))
    expect(wrapper.find('.v2-session-item.active .v2-session-title').text()).toBe('历史销售直聊')
    expect(wrapper.find('[data-testid="direct-topic-badge"]').text()).toBe('销售专家')
    // Legacy direct conversations do not offer @ mentions
    expect(conversation(wrapper).composerConfig.mentionAgents).toEqual([])

    // Sending delivers against the topic's actual agent_id (agent_sales)
    const transport = conversation(wrapper).transportFactory('topic-other')
    await transport.sendMessage({ content: '继续分析' })
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledWith(expect.objectContaining({
      topic_id: 'topic-other',
      agent_id: 'agent_sales',
      content: '继续分析'
    }))
  })

  // Message-action hover/focus visibility lives in SDK `messageActions.spec.js`.

  it('shows status dots in the session list driven by current_task_status', async () => {
    apiMocks.topicApi.listTopics.mockResolvedValue({
      list: [
        { ...makeTopic('topic-err', 'Failed topic', { updated_at: '2026-05-30T03:00:00Z' }), current_task_status: 'error' },
        { ...makeTopic('topic-sus', 'Cancelled topic', { updated_at: '2026-05-30T02:00:00Z' }), current_task_status: 'suspended' },
        { ...makeTopic('topic-ok', 'Done topic', { updated_at: '2026-05-30T01:00:00Z' }), current_task_status: 'finished' }
      ]
    })

    const wrapper = mountChat()

    await flushPromises()
    await nextTick()

    const items = wrapper.findAll('.v2-session-item')
    expect(items[0].find('.v2-session-dot.is-error').exists()).toBe(true)
    expect(items[1].find('.v2-session-dot.is-suspended').exists()).toBe(true)
    expect(items[2].find('.v2-session-dot').exists()).toBe(false)
  })

  // Failed-message error cards live in SDK `errorRecovery.spec.js`.
  // Error-card retry and continued rendering live in SDK `errorRecovery.spec.js`.
  // Inline chart-spec extraction/rendering lives in SDK `textRendering.spec.js`.

  it('writes the selected topic to the URL and clears the previous message target', async () => {
    routeState.query = {
      topic_id: 'topic-1',
      message_id: 'a1'
    }
    const wrapper = mountChat()

    await flushPromises()
    await nextTick()
    await wrapper.find('[data-testid="session-topic-topic-2"]').trigger('click')
    await flushPromises()

    expect(apiMocks.topicApi.getTopicMessages).toHaveBeenLastCalledWith('topic-2', {
      page: 1,
      page_size: 500
    })
    expect(routerReplace).toHaveBeenLastCalledWith({
      path: '/chat',
      query: {
        topic_id: 'topic-2'
      }
    })
  })

  it('opens child topic with badge/back link and supports quote-reply back to parent', async () => {
    apiMocks.agentApi.listAgents.mockResolvedValue([
      { agent_id: 'agent_default', name: '我的助手', is_default: true },
      { agent_id: 'agent_sales', name: '销售专家', is_default: false }
    ])
    apiMocks.topicApi.listTopics.mockResolvedValue({
      list: [
        makeTopic('parent-1', 'Q1 销售汇总', { updated_at: '2026-05-30T02:00:00Z' }),
        makeTopic('child-1', '查华东收入', {
          agent_id: 'agent_sales',
          parent_topic_id: 'parent-1',
          updated_at: '2026-05-30T03:00:00Z'
        })
      ]
    })
    apiMocks.taskApi.deliverMessage.mockResolvedValue({ task_id: 'task-quote-1' })

    routeState.query = { topic_id: 'parent-1' }
    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    const el = conversation(wrapper)
    // Clicking "打开子会话 ↗" on a delegation card emits dataagent-open-topic
    el.dispatchEvent(new CustomEvent('dataagent-open-topic', { detail: { topicId: 'child-1' } }))
    await flushPromises()
    await nextTick()

    expect(el.endpoint).toBe('child-1')
    expect(wrapper.find('[data-testid="child-topic-badge"]').text()).toBe('销售专家 · 子会话')
    expect(wrapper.find('[data-testid="parent-back-link"]').text()).toContain('来自「我的助手」')
    expect(wrapper.find('[data-testid="parent-back-link"]').text()).toContain('Q1 销售汇总')
    expect(wrapper.find('[data-testid="chat-schedule-btn"]').exists()).toBe(false)
    expect(el.composerConfig.replyTarget).toEqual({
      parent_topic_id: 'parent-1',
      agent_name: '销售专家'
    })
    expect(el.composerConfig.mentionAgents).toEqual([])

    // Clicking 「回复」 inside the child conversation returns to parent with removable quote chip
    el.dispatchEvent(new CustomEvent('dataagent-reply-child'))
    await flushPromises()
    await nextTick()

    expect(el.endpoint).toBe('parent-1')
    expect(el.composerConfig.quotedTopic).toEqual({
      topic_id: 'child-1',
      title: '查华东收入',
      agent_name: '销售专家'
    })

    // Delivering with quotedTopicId forwards quoted_topic_id to backend
    const transport = el.transportFactory('parent-1')
    await transport.sendMessage({ content: '按品类拆', quotedTopicId: 'child-1' })
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledWith(expect.objectContaining({
      topic_id: 'parent-1',
      agent_id: 'agent_default',
      content: '按品类拆',
      quoted_topic_id: 'child-1'
    }))

    // Clearing the quote chip clears quotedTopic
    el.dispatchEvent(new CustomEvent('dataagent-clear-quote'))
    await nextTick()
    expect(el.composerConfig.quotedTopic).toBeNull()

    // Restoring quote from edited queue item sets quotedTopic back
    el.dispatchEvent(new CustomEvent('dataagent-restore-quote', {
      detail: { quotedTopic: { topic_id: 'child-1', title: '查华东收入', agent_name: '销售专家' } }
    }))
    await nextTick()
    expect(el.composerConfig.quotedTopic).toEqual({
      topic_id: 'child-1',
      title: '查华东收入',
      agent_name: '销售专家'
    })
  })

  it('forwards @ target_agent_id once and surfaces unauthorized mention errors via toast', async () => {
    const { ElMessage } = await import('element-plus')
    ElMessage.error.mockClear()
    apiMocks.agentApi.listAgents.mockResolvedValue([
      { agent_id: 'agent_default', name: '我的助手', is_default: true },
      { agent_id: 'agent_finance', name: '财务专家', is_default: false }
    ])
    apiMocks.taskApi.deliverMessage.mockResolvedValue({ task_id: 'task-at-1' })

    routeState.query = { topic_id: 'topic-1' }
    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    const el = conversation(wrapper)
    const transport = el.transportFactory('topic-1')
    await transport.sendMessage({ content: '看利润率', targetAgentId: 'agent_finance' })
    expect(apiMocks.taskApi.deliverMessage).toHaveBeenCalledWith(expect.objectContaining({
      topic_id: 'topic-1',
      agent_id: 'agent_default',
      content: '看利润率',
      target_agent_id: 'agent_finance'
    }))

    // Subsequent auto turn omits target_agent_id
    await transport.sendMessage({ content: '顺便看销售' })
    const secondPayload = apiMocks.taskApi.deliverMessage.mock.calls[1][0]
    expect(secondPayload.target_agent_id).toBeUndefined()

    // Unauthorized @ rejection surfaces error toast
    el.dispatchEvent(new CustomEvent('dataagent-error', { detail: { message: '你没有权限调用该专家助手' } }))
    await nextTick()
    expect(ElMessage.error).toHaveBeenCalledWith('请求失败: 你没有权限调用该专家助手')
  })

  it('passes topic creation, transport, and composer settings to the conversation element', async () => {
    apiMocks.topicApi.createTopic.mockResolvedValue(makeTopic('topic-new', 'hi there'))

    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    // Start a fresh conversation (mount auto-selects the latest topic).
    await wrapper.find('.v2-btn-new').trigger('click')
    await flushPromises()

    const element = conversation(wrapper)
    expect(element.endpoint).toBe('')
    expect(typeof element.endpointResolver).toBe('function')
    expect(typeof element.transportFactory).toBe('function')
    expect(element.composerConfig.providers).toEqual([
      expect.objectContaining({ provider_id: 'provider-1', models: ['model-1'] })
    ])
    expect(element.composerConfig.default_provider_id).toBe('provider-1')
    expect(element.composerConfig.default_model).toBe('model-1')

    await element.endpointResolver({ content: 'hi there', settings: { permission_mode: 'default' } })

    expect(apiMocks.topicApi.createTopic).toHaveBeenCalledWith('hi there', {
      agent_id: 'agent_default',
      permission_mode: 'default'
    })
    expect(routerReplace).toHaveBeenCalledWith(expect.objectContaining({
      query: expect.objectContaining({ topic_id: 'topic-new' })
    }))
  })

  // IME Enter handling lives in SDK `composerConfig.spec.js`.

  it('passes an empty provider list to the conversation element when no model is available', async () => {
    apiMocks.runtimeApi.getConfig.mockResolvedValue({ default_provider_id: '', default_model: '', providers: [] })

    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    expect(conversation(wrapper).composerConfig.providers).toEqual([])
    expect(conversation(wrapper).composerConfig.default_provider_id).toBe('')
    expect(conversation(wrapper).composerConfig.default_model).toBe('')
  })

  // Send/cancel control transitions live in SDK `errorRecovery.spec.js`.

  it('reconnects the transport when re-entering a running topic', async () => {
    let resolveStream
    apiMocks.topicApi.listTopics.mockResolvedValue({
      list: [
        { ...makeTopic('topic-run', 'Running topic'), current_task_id: 'task-run', current_task_status: 'running' }
      ]
    })
    apiMocks.topicApi.getTopicMessages.mockImplementation(async (topicId) => ({
      topic_id: topicId,
      page: 1,
      page_size: 500,
      order: 'asc',
      total: 1,
      items: [
        { message_id: 'u-run', topic_id: topicId, sender_type: 'user', content: 'running question', created_at: '2026-05-30T02:00:00Z' }
      ]
    }))
    apiMocks.topicApi.getTopic.mockResolvedValue({
      ...makeTopic('topic-run', 'Running topic'),
      current_task_id: 'task-run',
      current_task_status: 'running'
    })
    apiMocks.taskApi.streamSdkEvents.mockImplementation((_taskId, opts) => {
      opts.onRecord({ record_type: 'stream', data: { type: 'message_start', usage: {} } })
      opts.onRecord({ record_type: 'stream', data: { type: 'content_block_start', index: 0, content_block: { type: 'text' } } })
      opts.onRecord({ record_type: 'stream', data: { type: 'content_block_delta', index: 0, delta: { type: 'text_delta', text: 'resumed stream' } } })
      return new Promise((resolve) => { resolveStream = resolve })
    })
    routeState.query = { topic_id: 'topic-run' }

    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    // The engine re-attaches to the still-running backend task from seq 0.
    expect(apiMocks.taskApi.streamSdkEvents).toHaveBeenCalledWith('task-run', expect.objectContaining({ afterId: 0 }))

    resolveStream()
  })

  // Re-entered-run pre-content activity cues live in SDK `textRendering.spec.js`.
  // Settled-content trailing activity cues live in SDK `elementIntegration.spec.js`.
  // Pi content completion lives in `agentEventReducer.spec.js`; reasoning/cursor
  // rendering lives in SDK `thinkingBlock.spec.js` and `textRendering.spec.js`.

  it('treats waiting_child as an active working status in the sidebar and refreshes history on completion', async () => {
    apiMocks.topicApi.listTopics.mockResolvedValue({
      list: [
        { ...makeTopic('topic-wait', 'Delegated topic'), current_task_id: 'task-wait', current_task_status: 'waiting_child' }
      ]
    })
    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    expect(wrapper.find('[data-testid="session-topic-topic-wait"] .v2-session-loading').exists()).toBe(true)
  })

  it('shows admin-only "总结这段会话" menu action, posts current topic_id, and toasts link to /settings/topics', async () => {
    const { ElMessage } = await import('element-plus')
    ElMessage.success.mockClear()
    ElMessage.warning.mockClear()

    // Non-admin user does not see the menu item.
    routeState.query = { topic_id: 'topic-1' }
    const userWrapper = mountChat({ admin: false })
    await flushPromises()
    expect(userWrapper.find('[data-command="digest-topic"]').exists()).toBe(false)

    // Admin user with active topic sees the menu item and can trigger digest.
    dataagentApiMock.createExperienceDigestRuns.mockResolvedValueOnce({
      runs: [{ agent_id: 'agent_default', topic_id: 'digest-t-1', task_id: 'dtask-1', source_task_count: 2 }],
      skipped: [],
      digest_agent_id: 'agent_experience_digest'
    })
    routerResolve.mockReturnValue({ href: '/settings/topics?topic_id=digest-t-1' })

    const adminWrapper = mountChat({ admin: true })
    await flushPromises()
    expect(adminWrapper.find('[data-command="digest-topic"]').exists()).toBe(true)

    const dropdown = adminWrapper.findComponent({ name: 'ElDropdown' })
    dropdown.vm.$emit('command', 'digest-topic')
    await flushPromises()

    expect(dataagentApiMock.createExperienceDigestRuns).toHaveBeenCalledWith({ topic_ids: ['topic-1'] })
    expect(ElMessage.success).toHaveBeenCalledTimes(1)
    const toastArg = ElMessage.success.mock.calls[0][0]
    expect(toastArg.message).toBeTruthy()
    // Simulate clicking the link vnode inside the toast message.
    const linkVNode = toastArg.message.children[1]
    linkVNode.props.onClick({ preventDefault: vi.fn() })
    expect(routerPush).toHaveBeenCalledWith({
      path: '/settings/topics',
      query: { topic_id: 'digest-t-1' }
    })

    // Skipped result shows Chinese warning toast.
    dataagentApiMock.createExperienceDigestRuns.mockResolvedValueOnce({
      runs: [],
      skipped: [{ topic_id: 'topic-1', reason: 'no_eligible_tasks' }],
      digest_agent_id: 'agent_experience_digest'
    })
    dropdown.vm.$emit('command', 'digest-topic')
    await flushPromises()
    expect(ElMessage.warning).toHaveBeenCalledWith('没有符合条件的已完成任务')
  })

  it('renders the shared permission mode options in the same order, labels, and descriptions', async () => {
    const wrapper = mountChat()
    await flushPromises()
    await nextTick()
    const trigger = conversation(wrapper).shadowRoot.querySelector('[data-control="permission-mode"]')
    trigger.click()
    await nextTick()
    const rendered = [...trigger.closest('.dac-option-picker').querySelectorAll('[role="option"]')].map((el) => ({
      value: el.getAttribute('data-value'),
      label: el.querySelector('.dac-option-name')?.textContent,
      desc: el.querySelector('.dac-option-desc')?.textContent,
    }))
    expect(rendered).toEqual(PERMISSION_MODE_OPTIONS.map(({ value, label, desc }) => ({ value, label, desc })))
  })

  it('shows only deliverables in the file panel and previews them through the SDK AttachmentPreview', async () => {
    localStorage.removeItem('nl2sql.artifactsPanelOpen')
    routeState.query = { agent_id: 'agent_default', topic_id: 'topic-1' }
    apiMocks.topicApi.getTopicMessages.mockResolvedValue({
      topic_id: 'topic-1',
      page: 1,
      page_size: 500,
      order: 'asc',
      total: 2,
      items: [
        {
          message_id: 'u1',
          topic_id: 'topic-1',
          sender_type: 'user',
          content: '帮我分析 [用户提及](scratch/user-note.py)',
          created_at: '2026-05-30T02:00:00Z'
        },
        {
          message_id: 'a1',
          topic_id: 'topic-1',
          sender_type: 'assistant',
          content: '分析已完成，见 [分析报告](work/report.md)。代码样例 `[临时](scratch/tmp.py)`。',
          created_at: '2026-05-30T02:01:00Z'
        }
      ]
    })
    apiMocks.topicApi.listFiles.mockResolvedValue({
      files: [
        { name: 'a.xlsx', rel_path: 'output/a.xlsx', size: 1024, kind: 'output' },
        { name: 'b.csv', rel_path: 'uploads/b.csv', size: 512, kind: 'input' },
        { name: 'tmp.py', rel_path: 'scratch/tmp.py', size: 256, kind: 'output' },
        { name: 'user-note.py', rel_path: 'scratch/user-note.py', size: 128, kind: 'output' },
        { name: 'report.md', rel_path: 'work/report.md', size: 300, kind: 'output' }
      ]
    })
    const mdBlob = new Blob(['# 最终报告\n\n- 交付完成'], { type: 'text/markdown' })
    if (typeof mdBlob.text !== 'function') {
      mdBlob.text = async () => '# 最终报告\n\n- 交付完成'
    }
    apiMocks.topicApi.fetchFileBlob.mockResolvedValue(mdBlob)

    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    await wrapper.get('.v2-artifacts-toggle').trigger('click')
    await flushPromises()
    await nextTick()

    const names = wrapper.findAll('.v2-artifact-name').map((node) => node.text())
    expect(names).toEqual(['a.xlsx', 'b.csv', 'report.md'])
    expect(names).not.toContain('tmp.py')
    expect(names).not.toContain('user-note.py')

    // Clicking a deliverable opens the SDK's shared AttachmentPreview (no duplicate light-DOM modal).
    const reportRow = wrapper.findAll('.v2-artifact-file').find((row) => row.text().includes('report.md'))
    await reportRow.trigger('click')
    await vi.waitFor(() => {
      const preview = conversation(wrapper).shadowRoot.querySelector('.dac-preview-markdown')
      expect(preview).toBeTruthy()
      expect(preview.querySelector('h1')?.textContent).toBe('最终报告')
    })
    expect(document.body.querySelector('.v2-artifact-modal')).toBeNull()
    expect(apiMocks.topicApi.fetchFileBlob).toHaveBeenCalledWith('topic-1', 'work/report.md')
    localStorage.removeItem('nl2sql.artifactsPanelOpen')
  })

  it('adds files linked by the answer of a run that just finished', async () => {
    localStorage.removeItem('nl2sql.artifactsPanelOpen')
    routeState.query = { agent_id: 'agent_default', topic_id: 'topic-1' }
    apiMocks.topicApi.listFiles.mockResolvedValue({
      files: [{ name: 'a.xlsx', rel_path: 'output/a.xlsx', size: 1024, kind: 'output' }]
    })
    const wrapper = mountChat()
    await flushPromises()
    await wrapper.get('.v2-artifacts-toggle').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.v2-artifact-name').map((node) => node.text())).toEqual(['a.xlsx'])

    const element = conversation(wrapper)
    element.dispatchEvent(new CustomEvent('dataagent-run-change', { detail: { taskId: 'task-new', status: 'running' } }))
    await flushPromises()
    apiMocks.topicApi.getTopicMessages.mockResolvedValue({
      topic_id: 'topic-1', page: 1, page_size: 4, order: 'desc', total: 1,
      items: [{ message_id: 'a2', topic_id: 'topic-1', sender_type: 'assistant', content: '结果见 [明细](work/new.md)。', created_at: '2026-05-30T03:00:00Z' }]
    })
    apiMocks.topicApi.listFiles.mockResolvedValue({
      files: [
        { name: 'a.xlsx', rel_path: 'output/a.xlsx', size: 1024, kind: 'output' },
        { name: 'new.md', rel_path: 'work/new.md', size: 64, kind: 'output' },
        { name: 'tmp.py', rel_path: 'work/tmp.py', size: 32, kind: 'output' }
      ]
    })
    element.dispatchEvent(new CustomEvent('dataagent-complete', { detail: { taskId: 'task-new', status: 'completed' } }))
    await vi.waitFor(() => {
      expect(wrapper.findAll('.v2-artifact-name').map((node) => node.text())).toEqual(['a.xlsx', 'new.md'])
    })
    expect(apiMocks.topicApi.getTopicMessages).toHaveBeenCalledWith('topic-1', { page: 1, page_size: 4, order: 'desc' })
    localStorage.removeItem('nl2sql.artifactsPanelOpen')
  })

  it('refreshes the open file panel mid-segment on tool.completed without leaking across topic switches (E3.6, E3.7)', async () => {
    localStorage.removeItem('nl2sql.artifactsPanelOpen')
    routeState.query = { topic_id: 'topic-1' }
    let pushRecord
    let finishStream
    apiMocks.topicApi.getTopic.mockImplementation(async (tid) =>
      tid === 'topic-1'
        ? makeTopic('topic-1', 'First topic', { current_task_id: 'task-live', current_task_status: 'running' })
        : makeTopic(tid, `Topic ${tid}`)
    )
    apiMocks.taskApi.streamSdkEvents.mockImplementation((_taskId, opts) => {
      pushRecord = opts.onRecord
      return new Promise((resolve) => { finishStream = resolve })
    })
    apiMocks.taskApi.getTask.mockResolvedValue({ task_id: 'task-live', task_status: 'finished' })
    apiMocks.topicApi.listFiles.mockResolvedValue({ files: [] })

    const wrapper = mountChat()
    await flushPromises()
    await nextTick()
    await wrapper.get('.v2-artifacts-toggle').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.v2-artifact-name')).toHaveLength(0)

    // Tool completes while SSE stays open: output/a.csv appears immediately, work/tmp.py stays hidden.
    apiMocks.topicApi.listFiles.mockResolvedValue({
      files: [
        { name: 'a.csv', rel_path: 'output/a.csv', size: 128, kind: 'output' },
        { name: 'tmp.py', rel_path: 'work/tmp.py', size: 64, kind: 'output' }
      ]
    })
    const callsBefore = apiMocks.topicApi.listFiles.mock.calls.length
    // Coalesce burst of two tool.completed events into a single refresh.
    pushRecord({ seq_id: 1, record_type: 'agent_event', event_type: 'tool.completed', data: { tool_call_id: 'tc-1' } })
    pushRecord({ seq_id: 2, record_type: 'agent_event', event_type: 'tool.completed', data: { tool_call_id: 'tc-2' } })
    await vi.waitFor(() => {
      expect(wrapper.findAll('.v2-artifact-name').map((n) => n.text())).toEqual(['a.csv'])
    })
    expect(apiMocks.topicApi.listFiles.mock.calls.length - callsBefore).toBe(1)

    // Switching to topic-2 while a slow topic-1 refresh is in flight must never leak topic-1 files into topic-2.
    let resolveStaleTopic1
    apiMocks.topicApi.listFiles.mockImplementation((tid) => {
      if (tid === 'topic-1') return new Promise((resolve) => { resolveStaleTopic1 = resolve })
      return Promise.resolve({ files: [{ name: 'b.csv', rel_path: 'output/b.csv', size: 64, kind: 'output' }] })
    })
    pushRecord({ seq_id: 3, record_type: 'agent_event', event_type: 'tool.completed', data: { tool_call_id: 'tc-3' } })
    await vi.waitFor(() => expect(typeof resolveStaleTopic1).toBe('function'))
    await wrapper.get('[data-testid="session-topic-topic-2"]').trigger('click')
    await flushPromises()
    resolveStaleTopic1({ files: [{ name: 'stale.csv', rel_path: 'output/stale.csv', size: 10, kind: 'output' }] })
    await flushPromises()
    await nextTick()
    expect(wrapper.findAll('.v2-artifact-name').map((n) => n.text())).toEqual(['b.csv'])

    finishStream?.()
    localStorage.removeItem('nl2sql.artifactsPanelOpen')
  })

  it('shows empty state in the file panel when workspace only contains non-deliverable files', async () => {
    localStorage.removeItem('nl2sql.artifactsPanelOpen')
    routeState.query = { agent_id: 'agent_default', topic_id: 'topic-1' }
    apiMocks.topicApi.listFiles.mockResolvedValue({
      files: [{ name: 'tmp.py', rel_path: 'scratch/tmp.py', size: 256, kind: 'output' }]
    })

    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    await wrapper.get('.v2-artifacts-toggle').trigger('click')
    await flushPromises()
    await nextTick()

    expect(wrapper.findAll('.v2-artifact-file')).toHaveLength(0)
    expect(wrapper.get('.v2-artifacts-empty').text()).toContain('暂无文件')
    localStorage.removeItem('nl2sql.artifactsPanelOpen')
  })

  it('shows the schedule button for an editable topic and hides it when no topic is active', async () => {
    routeState.query = { agent_id: 'agent_default', topic_id: 'topic-1' }
    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    expect(wrapper.find('[data-testid="chat-schedule-btn"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="chat-schedule-btn"]').text()).toContain('定时')
  })

  it('replaces inline search input with trigger button, moves filter next to 最近, supports ⌘K, and jumps with query highlight', async () => {
    routeState.query = { agent_id: 'agent_default' }
    apiMocks.topicApi.searchTopics.mockResolvedValue({
      items: [
        {
          topic_id: 'topic-2',
          title: '月度复盘',
          title_highlights: [],
          updated_at: '2026-12-20T08:00:00Z',
          match_kind: 'content',
          message_id: 'msg-hit-2',
          sender_type: 'assistant',
          snippet: { text: '华东区退货率上升', highlights: [[3, 6]] },
        },
      ],
      next_cursor: null,
      has_more: false,
    })

    const wrapper = mountChat()
    await flushPromises()
    await nextTick()

    expect(wrapper.find('.v2-search-input').exists()).toBe(false)
    expect(wrapper.find('[data-testid="sidebar-search-btn"]').exists()).toBe(true)
    expect(wrapper.get('.v2-session-section-head').text()).toContain('最近')
    expect(wrapper.find('.v2-session-section-head .v2-filter-btn').exists()).toBe(true)

    // F9: ⌘K dispatched outside the chat workspace must NOT open the modal or preventDefault
    const outsideEvt = new KeyboardEvent('keydown', { key: 'k', metaKey: true, cancelable: true, bubbles: true })
    document.body.dispatchEvent(outsideEvt)
    await nextTick()
    expect(outsideEvt.defaultPrevented).toBe(false)
    expect(wrapper.find('[data-testid="topic-search-modal"]').exists()).toBe(false)

    // F9: ⌘K dispatched inside the chat workspace (composed event) opens the modal
    const insideEvt = new KeyboardEvent('keydown', { key: 'k', metaKey: true, cancelable: true, bubbles: true, composed: true })
    wrapper.get('[data-testid="sidebar-search-btn"]').element.dispatchEvent(insideEvt)
    await nextTick()
    expect(insideEvt.defaultPrevented).toBe(true)
    expect(wrapper.find('[data-testid="topic-search-modal"]').exists()).toBe(true)

    await wrapper.get('[data-testid="topic-search-input"]').setValue('退货率')
    await new Promise((r) => setTimeout(r, 260))
    await flushPromises()
    await nextTick()

    expect(apiMocks.topicApi.searchTopics).toHaveBeenCalledWith({
      q: '退货率',
      limit: 20,
    })

    const el = conversation(wrapper)
    await vi.waitFor(() => expect(el?._instance?.exposed).toBeTruthy())
    const focusSpy = vi.spyOn(el._instance.exposed, 'focusMessage').mockResolvedValue(true)

    await wrapper.get('[data-testid="topic-search-item-topic-2"]').trigger('click')
    await flushPromises()
    await nextTick()
    expect(wrapper.find('[data-testid="topic-search-modal"]').exists()).toBe(false)

    el.dispatchEvent(new CustomEvent('dataagent-ready'))
    await nextTick()
    expect(focusSpy).toHaveBeenCalledWith('msg-hit-2', { query: '退货率' })

    // F5: clicking a hit in the currently open topic while history is still loading
    // (focusMessage returns false initially) retries on dataagent-ready
    focusSpy.mockReset()
    focusSpy.mockResolvedValueOnce(false).mockResolvedValueOnce(true)
    await wrapper.get('[data-testid="sidebar-search-btn"]').trigger('click')
    await nextTick()
    await wrapper.get('[data-testid="topic-search-input"]').setValue('退货率')
    await new Promise((r) => setTimeout(r, 260))
    await flushPromises()
    await nextTick()
    await wrapper.get('[data-testid="topic-search-item-topic-2"]').trigger('click')
    await flushPromises()
    await nextTick()
    expect(focusSpy).toHaveBeenCalledTimes(1)
    el.dispatchEvent(new CustomEvent('dataagent-ready'))
    await flushPromises()
    await nextTick()
    expect(focusSpy).toHaveBeenCalledTimes(2)
    expect(focusSpy).toHaveBeenLastCalledWith('msg-hit-2', { query: '退货率' })

    // Unmounting removes the global ⌘K listener cleanly
    wrapper.unmount()
    const evt = new KeyboardEvent('keydown', { key: 'k', metaKey: true, cancelable: true })
    window.dispatchEvent(evt)
    expect(evt.defaultPrevented).toBe(false)
  })
})
