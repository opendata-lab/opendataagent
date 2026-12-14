import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia } from 'pinia'

const routerPush = vi.hoisted(() => vi.fn())
const routeState = vi.hoisted(() => ({
  path: '/chat',
  name: 'IntelligentQueryChat',
  query: {},
  params: {},
  meta: { tab: 'chat-v2' }
}))

vi.mock('vue-router', async (importOriginal) => ({
  ...(await importOriginal()),
  useRoute: () => routeState,
  useRouter: () => ({
    push: routerPush
  })
}))

const listExperiences = vi.hoisted(() => vi.fn().mockResolvedValue({ total: 3 }))
const recentLogs = vi.hoisted(() => vi.fn().mockResolvedValue({ unread_count: 2, list: [] }))
vi.mock('@/api/dataagent', () => ({ dataagentApi: { listExperiences } }))
vi.mock('@/api/nl2sql', () => ({
  createNl2SqlApiClient: () => ({
    scheduleApi: { recentLogs },
    authApi: { getAuthConfig: vi.fn(), me: vi.fn(), login: vi.fn(), logout: vi.fn() }
  }),
  DATAAGENT_CLIENT_HEADERS: Object.freeze({ 'X-DataAgent-Client': 'dataagent' })
}))

import IntelligentQueryView from '../IntelligentQueryView.vue'
import { useAuthStore } from '@/stores/auth'

const stubs = {
  'router-view': { template: '<div data-test="router-view">routed content</div>' },
  'el-menu': {
    props: ['defaultActive'],
    emits: ['select'],
    template: '<nav class="el-menu-stub" :data-active="defaultActive"><slot /></nav>'
  },
  'el-menu-item': {
    props: ['index'],
    template: '<button class="el-menu-item-stub" :data-index="index"><slot /></button>'
  },
  'el-icon': { template: '<span><slot /></span>' },
  'el-dropdown': { template: '<div><slot /><slot name="dropdown" /></div>' },
  'el-dropdown-menu': { template: '<div><slot /></div>' },
  'el-dropdown-item': { template: '<div><slot /></div>' }
}


const mountView = (route = {}, currentUser = null) => {
  routeState.path = route.path || '/chat'
  routeState.name = route.name || 'IntelligentQueryChat'
  routeState.query = route.query || {}
  routeState.params = route.params || {}
  routeState.meta = route.meta || { tab: 'chat-v2' }
  const pinia = createPinia()
  const authStore = useAuthStore(pinia)
  authStore.enabled = true
  authStore.currentUser = currentUser || { display_name: 'Admin', is_admin: true }
  return mount(IntelligentQueryView, {
    global: { stubs, plugins: [pinia] }
  })
}

describe('IntelligentQueryView', () => {
  beforeEach(() => {
    routerPush.mockReset()
  })

  it('renders the routed child via router-view and highlights chat by default', () => {
    const wrapper = mountView()

    expect(wrapper.find('[data-test="router-view"]').exists()).toBe(true)
    expect(wrapper.find('.el-menu-stub').attributes('data-active')).toBe('chat-v2')
    expect(wrapper.text()).toContain('Chat')
    expect(wrapper.text()).not.toContain('智能问数')
  })

  it('renders the dataagent brand logo referencing dataagent-icon.svg', () => {
    const wrapper = mountView()
    const logo = wrapper.find('.intelligent-query-brand__logo')
    expect(logo.exists()).toBe(true)
    expect(logo.attributes('src')).toBe('/dataagent-icon.svg')
    expect(logo.attributes('alt')).toBe('DataAgent')
  })

  it('preserves the shared sidebar on the workbench route', () => {
    const workbench = mountView({ path: '/agents/agent_1', meta: { tab: 'agents', agentWorkbench: true } })
    expect(workbench.find('.intelligent-query-sidebar').exists()).toBe(true)
    expect(workbench.find('.intelligent-query-content').classes()).toContain('is-workbench')
    workbench.unmount()
    const chat = mountView()
    expect(chat.find('.intelligent-query-sidebar').exists()).toBe(true)
    expect(chat.find('.intelligent-query-content').classes()).not.toContain('is-workbench')
    chat.unmount()
  })

  it('highlights the menu entry from the matched route meta', () => {
    const wrapper = mountView({
      path: '/knowledge',
      name: 'KnowledgeLibrary',
      meta: { tab: 'knowledge' }
    })

    expect(wrapper.find('.el-menu-stub').attributes('data-active')).toBe('knowledge')
  })

  it('falls back to chat when the route meta has no tab', () => {
    const wrapper = mountView({
      path: '/chat',
      name: 'IntelligentQueryChat',
      meta: {}
    })

    expect(wrapper.find('.el-menu-stub').attributes('data-active')).toBe('chat-v2')
  })

  it('navigates to the real route when a menu entry is selected', async () => {
    const wrapper = mountView()

    await wrapper.vm.handleMenuSelect('feedback')
    expect(routerPush).toHaveBeenCalledWith({ path: '/feedback', query: {} })

    await wrapper.vm.handleMenuSelect('knowledge')
    expect(routerPush).toHaveBeenCalledWith({ path: '/knowledge', query: {} })
  })

  it('preserves only agent_id when switching page menus', async () => {
    const wrapper = mountView({
      path: '/chat',
      query: { agent_id: 'agent_sales', topic_id: 'topic-1', message_id: 'a1' },
      meta: { tab: 'chat-v2' }
    })

    await wrapper.vm.handleMenuSelect('knowledge')

    expect(routerPush).toHaveBeenCalledWith({
      path: '/knowledge',
      query: { agent_id: 'agent_sales' }
    })
  })

  it('does not navigate when selecting the already active route', async () => {
    const wrapper = mountView({
      path: '/feedback',
      name: 'IntelligentQueryModels',
      meta: { tab: 'models' }
    })

    await wrapper.vm.handleMenuSelect('feedback')
    expect(routerPush).not.toHaveBeenCalled()
  })

  it('keeps 智能体 highlighted on the agent detail route', () => {
    const wrapper = mountView({
      path: '/agents/agent_1',
      name: 'IntelligentQueryAgentDetail',
      params: { agentId: 'agent_1' },
      meta: { tab: 'agents' }
    })

    expect(wrapper.find('.el-menu-stub').attributes('data-active')).toBe('agents')
  })

  it('shows admin work menus with a pending knowledge count', async () => {
    const wrapper = mountView({}, { display_name: 'Admin', is_admin: true })
    await flushPromises()
    for (const label of ['定时任务', '用户反馈', '知识']) expect(wrapper.text()).toContain(label)
    expect(wrapper.text()).not.toContain('记忆')
    expect(wrapper.find('[aria-label="待审核知识"]').text()).toBe('3')
    expect(wrapper.find('[aria-label="未读定时执行"]').text()).toBe('2')
    expect(listExperiences).toHaveBeenCalledWith({ status: 'pending', page_size: 1 })
  })

  it('shows readable menus without a role label for regular users', () => {
    const wrapper = mountView({}, { display_name: 'Alice', is_admin: false })

    // The work is Chat, 智能体 and 定时任务; configuration moved behind the gear into
    // /settings, where SettingsLayout decides what a non-admin may see.
    expect(wrapper.text()).toContain('Chat')
    expect(wrapper.text()).toContain('智能体')
    expect(wrapper.text()).toContain('定时任务')
    expect(wrapper.text()).not.toContain('Skills')
    expect(wrapper.text()).not.toContain('模型管理')
    expect(wrapper.text()).not.toContain('Widget 接入')
    expect(wrapper.text()).not.toContain('评测集')
    for (const label of ['用户反馈', '知识', '记忆']) expect(wrapper.text()).not.toContain(label)
    expect(wrapper.text()).toContain('Alice')
    expect(wrapper.text()).not.toContain('普通用户')
    expect(wrapper.text()).not.toContain('管理员')
  })
})
