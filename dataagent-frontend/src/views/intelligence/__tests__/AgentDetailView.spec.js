import { flushPromises, mount as fullMount, shallowMount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineAgentConversation } from '@opendataagent/agent-conversation'
import { pickOption, pickedValue } from '../../../../packages/agent-conversation/src/__tests__/pickerHelpers.js'
import { PERMISSION_MODE_OPTIONS } from '../permissionModes'

beforeAll(() => {
  defineAgentConversation()
})

const routerPush = vi.hoisted(() => vi.fn())
const authState = vi.hoisted(() => ({ isAdmin: true }))
const dataagentApi = vi.hoisted(() =>
  Object.fromEntries(
    [
      'getAgentProfile',
      'getAgentDraft',
      'getAgentBuiltinPrompt',
      'getAgentCapabilities',
      'detectMcpServer',
      'getAgentGrants',
      'setAgentGrants',
      'listUsers',
      'listRoles',
      'updateAgent',
      'publishAgent',
      'setAgentRemoteMcp',
      'createAgentPreviewTopic',
      'submitAgentPreview',
    ].map((key) => [key, vi.fn()]),
  ),
)
const runtimeApi = vi.hoisted(() => ({ getConfig: vi.fn() }))
const topicApi = vi.hoisted(() => ({ getTopic: vi.fn(), getTopicMessages: vi.fn(), updateTopic: vi.fn(), deleteTopic: vi.fn() }))
const taskApi = vi.hoisted(() => ({ streamSdkEvents: vi.fn(), getTask: vi.fn(), cancelTask: vi.fn() }))
const leaveGuard = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { agentId: 'agent_1' }, query: {} }),
  useRouter: () => ({ push: routerPush }),
  onBeforeRouteLeave: leaveGuard,
  onBeforeRouteUpdate: vi.fn(),
}))
vi.mock('@/api/dataagent', () => ({ dataagentApi }))
vi.mock('@/api/nl2sql', () => ({
  DATAAGENT_CLIENT_HEADERS: {},
  createNl2SqlApiClient: () => ({ runtimeApi, topicApi, taskApi }),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => authState }))
vi.mock('element-plus', async (original) => ({
  ...(await original()),
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  ElMessageBox: { confirm: vi.fn().mockRejectedValue('cancel') },
}))
import AgentDetailView from '../AgentDetailView.vue'
import ChatMcpConfigDialog from '../ChatMcpConfigDialog.vue'

const profile = {
  agent_id: 'agent_1',
  name: '营销分析',
  description: '营销场景',
  system_prompt: '只做营销分析',
  sandbox_tools: [],
  mcp_server_ids: ['web'],
  skill_folders: ['marketing-insights'],
  max_turns: 12,
  env_vars: { SAFE_FLAG: '1' },

  visibility: {
    mode: 'selected',
  },
  is_default: false,
  is_builtin: false,
  revision: 3,
  published_version: 1,
  has_changes: true,
  can_publish: true,
  preview_status: 'finished',
}
const commonStubs = {
  Icon: true,
  ElSelect: { template: '<div><slot /></div>' },
  ElOption: true,
  ElButton: { props: ['disabled'], template: '<button :disabled="disabled"><slot /></button>' },
  ElPopover: { name: 'ElPopover', props: ['visible'], template: '<div><slot name="reference" /><slot /></div>' },
}
const mount = () =>
  shallowMount(AgentDetailView, {
    global: {
      stubs: commonStubs,
      config: { compilerOptions: { isCustomElement: (tag) => tag === 'dataagent-conversation' } },
    },
  })
beforeEach(() => {
  HTMLDialogElement.prototype.close = vi.fn()
  HTMLDialogElement.prototype.showModal = vi.fn()
  authState.isAdmin = true
  Object.values(dataagentApi).forEach((fn) => fn.mockReset())
  dataagentApi.detectMcpServer.mockResolvedValue({ status: 'verified', tools: [] })
  dataagentApi.getAgentDraft.mockResolvedValue(structuredClone(profile))
  dataagentApi.getAgentProfile.mockResolvedValue({
    ...profile,
    env_vars: undefined,
    visibility: undefined,
  })
  dataagentApi.getAgentBuiltinPrompt.mockResolvedValue({
    content: '# 真实内置提示词',
  })
  dataagentApi.getAgentCapabilities.mockResolvedValue({
    tools: ['Read'],
    skills: [{ folder: 'marketing-insights', enabled: true }],
    mcp_servers: [{ id: 'web', name: 'Example MCP', tool_names: [] }],
  })
  dataagentApi.getAgentGrants.mockResolvedValue({
    users: [{ id: 2, username: 'alice', display_name: 'Alice' }],
    roles: [{ id: 3, role_key: 'analyst', name: '分析师' }],
  })
  dataagentApi.setAgentGrants.mockResolvedValue({
    users: [{ id: 2, username: 'alice', display_name: 'Alice' }],
    roles: [{ id: 3, role_key: 'analyst', name: '分析师' }],
  })
  dataagentApi.listUsers.mockResolvedValue({ items: [{ id: 2, username: 'alice', display_name: 'Alice' }] })
  dataagentApi.listRoles.mockResolvedValue({ items: [{ id: 3, role_key: 'analyst', name: '分析师' }] })
  dataagentApi.updateAgent.mockResolvedValue({
    ...profile,
    revision: 4,
    can_publish: true,
    preview_status: null,
  })
  runtimeApi.getConfig.mockResolvedValue({
    providers: [{ provider_id: 'model', models: ['test'], enabled: true }],
    default_provider_id: 'model',
    default_model: 'test',
    default_context_window: 64000,
  })
  topicApi.getTopic.mockReset().mockResolvedValue({ topic_id: 'preview_1', permission_mode: 'default' })
  topicApi.getTopicMessages.mockReset().mockResolvedValue({ items: [], total: 0 })
  topicApi.updateTopic.mockReset().mockResolvedValue({ topic_id: 'preview_1', permission_mode: 'plan' })
  topicApi.deleteTopic.mockReset().mockResolvedValue({ status: 'ok' })
  taskApi.streamSdkEvents.mockReset().mockResolvedValue()
  taskApi.getTask.mockReset().mockResolvedValue({ task_id: 'task_1', task_status: 'finished' })
})

describe('per-agent MCP tool selection', () => {
  const tools = [
    { name: 'get.item', title: '查询', description: '按编号查询', annotations: { readOnlyHint: true } },
    { name: 'save' },
    { name: 'drop', annotations: { readOnlyHint: true, destructiveHint: true } },
  ]
  const mountEditor = () => shallowMount(AgentDetailView, {
    global: { stubs: { ...commonStubs, McpToolSelection: false } },
  })

  it('lists tools by server and publishes the saved revision with only the changed selection', async () => {
    const draft = { ...profile, mcp_server_ids: ['web', 'ops'] }
    dataagentApi.getAgentDraft.mockResolvedValueOnce(draft)
    dataagentApi.detectMcpServer.mockImplementation(async id => ({
      status: 'verified', tools: id === 'web' ? tools : [{ name: 'other' }],
    }))
    const wrapper = mountEditor()
    await flushPromises()
    const [web, ops] = wrapper.findAll('.mcp-tools')
    expect(dataagentApi.detectMcpServer.mock.calls).toEqual([['web'], ['ops']])
    expect(web.text()).toContain('全部 3 个工具')
    expect(web.find('.tool-list').exists()).toBe(false)
    await ops.get('.toggle-btn').trigger('click')
    expect(ops.text()).toContain('other')
    expect(ops.text()).not.toContain('get.item')
    expect(wrapper.vm.dirty).toBe(false)
    await web.get('select').setValue('selected')
    expect(web.findAll('.risk').map(label => label.text())).toEqual(['破坏性', '只读', '写入'])
    for (const text of ['查询', 'get.item', '按编号查询']) expect(web.text()).toContain(text)
    await web.findAll('input[type="checkbox"]')[0].setValue(false)
    const selection = { web: ['get.item', 'save'] }
    const saved = { ...draft, mcp_tool_selection: selection, revision: 4 }
    dataagentApi.updateAgent.mockResolvedValueOnce(saved)
    await wrapper.vm.handleSave()
    expect(dataagentApi.updateAgent).toHaveBeenCalledWith('agent_1', expect.objectContaining({
      expected_revision: 3, mcp_tool_selection: selection,
    }))
    expect(web.findAll('input[type="checkbox"]')[0].element.checked).toBe(false)
    dataagentApi.publishAgent.mockResolvedValueOnce({ ...saved, published_version: 2 })
    wrapper.vm.publishAck = true
    await wrapper.vm.handlePublish()
    expect(dataagentApi.publishAgent).toHaveBeenCalledWith('agent_1', 4)
    wrapper.unmount()
  })

  it('keeps explicit all and none distinct from the default, and clears selection on removal', async () => {
    dataagentApi.detectMcpServer.mockResolvedValueOnce({ status: 'verified', tools: [{ name: 'a' }] })
    const wrapper = mountEditor()
    await flushPromises()
    const mode = wrapper.get('.mcp-tools select')
    await mode.setValue('selected')
    expect(wrapper.vm.buildPayload().mcp_tool_selection).toEqual({ web: ['a'] })
    const input = wrapper.get('.mcp-tools input[type="checkbox"]')
    await input.setValue(false)
    expect(wrapper.vm.buildPayload().mcp_tool_selection).toEqual({ web: [] })
    await input.setValue(true)
    expect(wrapper.vm.buildPayload().mcp_tool_selection).toEqual({ web: ['a'] })
    await mode.setValue('all')
    expect(wrapper.vm.buildPayload().mcp_tool_selection).toEqual({})
    await mode.setValue('selected')
    expect(wrapper.vm.buildPayload().mcp_tool_selection).toEqual({ web: ['a'] })
    wrapper.vm.removeResource('mcp', 'web')
    expect(wrapper.vm.buildPayload().mcp_tool_selection).toEqual({})
    wrapper.unmount()
  })

  it('preserves missing tools across failed detection and retry until manually removed', async () => {
    const selection = { web: ['gone'] }
    dataagentApi.getAgentDraft.mockResolvedValueOnce({ ...profile, mcp_tool_selection: selection })
    dataagentApi.detectMcpServer.mockResolvedValueOnce({ status: 'failed', message: '连接超时' })
    const wrapper = mountEditor()
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('连接超时')
    await wrapper.get('.mcp-tools button').trigger('click')
    await flushPromises()
    expect(wrapper.get('.mcp-tools').text()).toContain('未发现工具')
    expect(wrapper.get('.tool').text()).toContain('gone')
    expect(wrapper.vm.dirty).toBe(false)
    expect(wrapper.vm.buildPayload().mcp_tool_selection).toEqual({ web: ['gone'] })
    await wrapper.get('.tool input').setValue(false)
    expect(wrapper.vm.buildPayload().mcp_tool_selection).toEqual({ web: [] })
    wrapper.unmount()
  })

  it('skips detection for non-admins', async () => {
    authState.isAdmin = false
    const wrapper = mountEditor()
    await flushPromises()
    expect(dataagentApi.detectMcpServer).not.toHaveBeenCalled()
    expect(wrapper.find('.mcp-tools').exists()).toBe(false)
    wrapper.unmount()
  })
})

describe('agent draft workbench', () => {
  it('does not label an agent-selected skill as disabled by global fallback settings', async () => {
    dataagentApi.getAgentCapabilities.mockResolvedValue({ tools: ['Read'], skills: [{ folder: profile.skill_folders[0], enabled: false }], mcp_servers: [] })
    const wrapper = mount()
    await flushPromises()
    expect(wrapper.vm.selectedResources('skills')[0].description).toBe('')
    expect(wrapper.text()).not.toContain('未启用')
    wrapper.unmount()
  })
  it('loads the actual builtin prompt and restores saved draft configuration', async () => {
    const wrapper = mount()
    await flushPromises()
    expect(wrapper.find('.builtin-content').text()).toBe('# 真实内置提示词')
    expect(wrapper.find('#custom-prompt').element.value).toBe('只做营销分析')
    expect(wrapper.find('#data-scope').exists()).toBe(false)
    expect(wrapper.vm.canPublish).toBe(true)
    expect(wrapper.findAll('.workbench > .panel')).toHaveLength(3)
    wrapper.unmount()
  })
  it('enables MCP without publishing and opens the shared configuration dialog from the same menu', async () => {
    const path = '/api/v1/remote-agents/agent_1/mcp'
    const live = { ...profile, published_version: 1 }
    dataagentApi.getAgentDraft.mockResolvedValueOnce({ ...live, remote_mcp_enabled: false, remote_mcp_path: '' })
    let finishToggle
    dataagentApi.setAgentRemoteMcp.mockImplementationOnce(() => new Promise(resolve => { finishToggle = resolve }))
    const wrapper = mount()
    await flushPromises()

    expect(wrapper.get('.mcp-popover-trigger').attributes()).toMatchObject({
      'aria-label': '智能体更多操作',
      title: '更多操作',
    })
    const menu = wrapper.getComponent({ name: 'ElPopover' })
    menu.vm.$emit('update:visible', true)
    await wrapper.vm.$nextTick()
    expect(menu.props('visible')).toBe(true)
    expect(wrapper.find('.mcp-config-action').exists()).toBe(false)
    expect(wrapper.findComponent(ChatMcpConfigDialog).exists()).toBe(false)

    const toggle = wrapper.get('#remote-mcp-switch')
    await toggle.trigger('click')
    expect(toggle.attributes('aria-disabled')).toBe('true')
    expect(wrapper.find('.mcp-config-action').exists()).toBe(false)
    finishToggle({ ...live, remote_mcp_enabled: true, remote_mcp_path: path })
    await flushPromises()

    expect(dataagentApi.setAgentRemoteMcp).toHaveBeenCalledWith('agent_1', true)
    expect(dataagentApi.publishAgent).not.toHaveBeenCalled()
    expect(toggle.attributes('aria-checked')).toBe('true')
    expect(menu.props('visible')).toBe(true)
    await wrapper.get('.mcp-config-action').trigger('click')
    expect(menu.props('visible')).toBe(false)
    expect(wrapper.getComponent(ChatMcpConfigDialog).props()).toMatchObject({
      modelValue: true,
      agentId: 'agent_1',
    })
    wrapper.unmount()
  })

  it('lets a reader open the shared configuration dialog for a published MCP assistant', async () => {
    authState.isAdmin = false
    const path = '/api/v1/remote-agents/agent_1/mcp'
    dataagentApi.getAgentProfile.mockResolvedValueOnce({ ...profile, remote_mcp_path: path })
    const wrapper = mount()
    await flushPromises()

    expect(wrapper.find('#remote-mcp-switch').exists()).toBe(false)
    expect(dataagentApi.getAgentDraft).not.toHaveBeenCalled()
    await wrapper.get('.mcp-config-action').trigger('click')
    expect(wrapper.getComponent(ChatMcpConfigDialog).props('agentId')).toBe('agent_1')
    expect(dataagentApi.setAgentRemoteMcp).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('ignores an older detail response after a newer load has completed', async () => {
    const wrapper = mount()
    await flushPromises()
    let resolveOld
    dataagentApi.getAgentDraft.mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
    const oldLoad = wrapper.vm.loadDetail()
    dataagentApi.getAgentDraft.mockResolvedValueOnce({ ...profile, name: '最新草稿' })
    await wrapper.vm.loadDetail()
    resolveOld({ ...profile, name: '旧草稿' })
    await oldLoad
    expect(wrapper.vm.form.name).toBe('最新草稿')
    wrapper.unmount()
  })

  it('shows Save Draft only for unsaved changes and saves with a revision', async () => {
    const wrapper = mount()
    await flushPromises()
    const findSaveButton = () => wrapper.findAll('.head-actions button')
      .find((button) => button.text() === '保存草稿')
    const prompt = wrapper.get('#custom-prompt')

    expect(wrapper.vm.draft.has_changes).toBe(true)
    expect(wrapper.vm.canPublish).toBe(true)
    expect(findSaveButton()).toBeUndefined()
    await prompt.setValue('更新后的草稿')
    expect(wrapper.vm.canPublish).toBe(false)
    expect(findSaveButton()).toBeDefined()
    await prompt.setValue(profile.system_prompt)
    expect(findSaveButton()).toBeUndefined()

    dataagentApi.updateAgent.mockResolvedValueOnce({
      ...profile,
      revision: 4,
      system_prompt: '更新后的草稿',
    })
    await prompt.setValue('更新后的草稿')
    await findSaveButton().trigger('click')
    await flushPromises()
    expect(findSaveButton()).toBeUndefined()
    expect(dataagentApi.updateAgent).toHaveBeenCalledWith(
      'agent_1',
      expect.objectContaining({
        system_prompt: '更新后的草稿',
        expected_revision: 3,
        env_vars: { SAFE_FLAG: '1' },
        visibility: profile.visibility,
      }),
    )
    expect(dataagentApi.publishAgent).not.toHaveBeenCalled()
    expect(wrapper.vm.draft.revision).toBe(4)
    expect(wrapper.vm.canPublish).toBe(true)
    wrapper.unmount()
  })
  it('saves before shared-composer send and rotates an outdated preview without remounting', async () => {
    const wrapper = mount()
    await flushPromises()
    wrapper.vm.previewTopicId = 'preview_old'
    wrapper.vm.previewRevision = 3
    const key = wrapper.vm.conversationKey
    await wrapper.find('#custom-prompt').setValue('新的草稿')
    dataagentApi.updateAgent.mockResolvedValue({ ...profile, revision: 4, system_prompt: '新的草稿', can_publish: false })
    expect(await wrapper.vm.beforePreviewSend()).toBe(true)
    expect(dataagentApi.updateAgent).toHaveBeenCalledWith('agent_1', expect.objectContaining({ expected_revision: 3 }))
    expect(wrapper.vm.previewTopicId).toBe('')
    expect(wrapper.vm.conversationKey).toBe(key)
    expect(wrapper.vm.canPublish).toBe(false)
    wrapper.unmount()
  })
  it('rejects attachments from an earlier draft snapshot and clears the stale endpoint', async () => {
    const wrapper = mount()
    await flushPromises()
    wrapper.vm.previewTopicId = 'preview_old'
    wrapper.vm.previewRevision = 2
    await expect(wrapper.vm.beforePreviewSend({ attachments: [{ relPath: 'uploads/old.csv' }] })).rejects.toThrow('重新添加附件')
    expect(wrapper.vm.previewTopicId).toBe('')
    expect(dataagentApi.submitAgentPreview).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('selects sandbox tools with all checked meaning no restriction', async () => {
    const wrapper = mount()
    await flushPromises()
    const box = (name) => wrapper.get(`input[data-tool="${name}"]`)
    expect(wrapper.findAll('.sandbox-tool input').every((input) => input.element.checked)).toBe(true)

    for (const name of ['bash', 'write', 'edit', 'find']) await box(name).setValue(false)
    expect(wrapper.vm.form.sandbox_tools).toEqual(['read', 'ls', 'grep'])
    for (const name of ['read', 'ls']) await box(name).setValue(false)
    await box('grep').setValue(false)
    expect(wrapper.vm.form.sandbox_tools).toEqual(['grep'])
    expect(box('grep').element.checked).toBe(true)

    dataagentApi.updateAgent.mockResolvedValueOnce({ ...profile, revision: 4, sandbox_tools: ['grep'] })
    await wrapper.findAll('.head-actions button').find((button) => button.text() === '保存草稿').trigger('click')
    await flushPromises()
    expect(dataagentApi.updateAgent).toHaveBeenCalledWith('agent_1', expect.objectContaining({ sandbox_tools: ['grep'] }))

    for (const name of ['bash', 'read', 'write', 'edit', 'ls', 'find']) await box(name).setValue(true)
    expect(wrapper.vm.form.sandbox_tools).toEqual([])
    wrapper.unmount()
  })

  it('rejects invalid environment JSON without sending a save request', async () => {
    const wrapper = mount()
    await flushPromises()
    wrapper.vm.envVarsText = '[]'
    expect(await wrapper.vm.handleSave()).toBe(false)
    expect(dataagentApi.updateAgent).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('requires explicit acknowledgement before publishing the saved revision without a preview', async () => {
    dataagentApi.getAgentDraft.mockResolvedValue({ ...profile, is_builtin: true, preview_task_id: null, preview_status: null })
    const wrapper = mount()
    await flushPromises()
    await wrapper.vm.handlePublish()
    expect(dataagentApi.publishAgent).not.toHaveBeenCalled()
    wrapper.vm.publishAck = true
    wrapper.vm.publishDialog.close = vi.fn()
    dataagentApi.publishAgent.mockResolvedValue({
      ...profile,
      published_version: 2,
      has_changes: false,
      can_publish: false,
    })
    await wrapper.vm.handlePublish()
    expect(dataagentApi.publishAgent).toHaveBeenCalledWith('agent_1', 3)
    expect(wrapper.vm.draft.published_version).toBe(2)
    wrapper.unmount()
  })
  it('does not overwrite edits made during an in-flight save', async () => {
    const wrapper = mount()
    await flushPromises()
    let resolve
    dataagentApi.updateAgent.mockImplementation(
      () =>
        new Promise((done) => {
          resolve = done
        }),
    )
    await wrapper.find('#agent-name').setValue('第一稿')
    const save = wrapper.vm.handleSave()
    await wrapper.find('#agent-name').setValue('第二稿')
    resolve({ ...profile, name: '第一稿', revision: 4, can_publish: false })
    await save
    expect(wrapper.vm.form.name).toBe('第二稿')
    expect(wrapper.vm.dirty).toBe(true)
    wrapper.unmount()
  })
  it('regular users only load published configuration and cannot save or publish', async () => {
    authState.isAdmin = false
    const wrapper = mount()
    await flushPromises()
    expect(dataagentApi.getAgentDraft).not.toHaveBeenCalled()
    expect(dataagentApi.getAgentCapabilities).not.toHaveBeenCalled()
    expect(wrapper.find('#env-vars').exists()).toBe(false)
    expect(wrapper.find('#visibility').exists()).toBe(false)
    expect(wrapper.find('#custom-prompt').attributes('readonly')).toBeDefined()
    await wrapper.vm.handleSave()
    wrapper.vm.publishAck = true
    await wrapper.vm.handlePublish()
    expect(dataagentApi.updateAgent).not.toHaveBeenCalled()
    expect(dataagentApi.publishAgent).not.toHaveBeenCalled()
    wrapper.unmount()
  })
  it('allows publishing saved changes after a stream error', async () => {
    const wrapper = mount()
    await flushPromises()
    wrapper.vm.onConversationError({ detail: { message: 'SSE 中断' } })
    expect(wrapper.vm.canPublish).toBe(true)
    expect(wrapper.vm.verdict).toBe('SSE 中断')
    wrapper.unmount()
  })
})


it('limits knowledge and memory cards to admin agent editors', async () => {
  const wrapper = mount()
  await flushPromises()
  expect(wrapper.findComponent({ name: 'AgentExperienceCards' }).exists()).toBe(true)
  wrapper.unmount()
  authState.isAdmin = false
  const readonly = mount()
  await flushPromises()
  expect(readonly.findComponent({ name: 'AgentExperienceCards' }).exists()).toBe(false)
  readonly.unmount()
})

it('saves draft with mode-only visibility and saves grants independently via setAgentGrants', async () => {
  const wrapper = mount()
  await flushPromises()
  await wrapper.vm.handleSave()
  expect(dataagentApi.updateAgent).toHaveBeenCalled()
  const sentPayload = dataagentApi.updateAgent.mock.calls[0][1]
  expect(sentPayload.visibility).toEqual({ mode: 'selected' })
  await wrapper.vm.saveGrants()
  expect(dataagentApi.setAgentGrants).toHaveBeenCalledWith('agent_1', {
    user_ids: [2],
    role_ids: [3],
  })
  wrapper.unmount()
})

describe('preview permission mode and context ring', () => {
  const shadowOf = (wrapper) => wrapper.element.querySelector('dataagent-conversation')?.shadowRoot
  const mountPreview = () => fullMount(AgentDetailView, {
    attachTo: document.body,
    global: { stubs: { ...commonStubs, AgentExperienceCards: true, ChatMcpConfigDialog: true } },
  })

  it('shows the shared permission mode picker defaulting to Default on a new preview', async () => {
    const wrapper = mountPreview()
    await flushPromises(); await nextTick()
    const shadow = shadowOf(wrapper)
    expect(pickedValue(shadow, 'permission-mode')).toBe('default')
    const trigger = shadow.querySelector('[data-control="permission-mode"]')
    trigger.click(); await nextTick()
    const rendered = [...trigger.closest('.dac-option-picker').querySelectorAll('[role="option"]')].map((el) => [
      el.getAttribute('data-value'),
      el.querySelector('.dac-option-name')?.textContent,
      el.querySelector('.dac-option-desc')?.textContent,
    ])
    expect(rendered).toEqual(PERMISSION_MODE_OPTIONS.map((o) => [o.value, o.label, o.desc]))
    wrapper.unmount()
    await nextTick()
  })

  it('restores saved bypassPermissions on reopen, forwards it on send, and persists switch to plan', async () => {
    dataagentApi.getAgentDraft.mockResolvedValueOnce({ ...profile, preview_topic_id: 'preview_saved' })
    topicApi.getTopic.mockResolvedValue({ topic_id: 'preview_saved', permission_mode: 'bypassPermissions' })
    dataagentApi.submitAgentPreview.mockResolvedValueOnce({ task_id: 'task_1', topic_id: 'preview_saved', task_status: 'waiting' })
    const wrapper = mountPreview()
    await flushPromises(); await nextTick()

    const shadow = shadowOf(wrapper)
    expect(pickedValue(shadow, 'permission-mode')).toBe('bypassPermissions')
    expect(shadow.querySelector('[data-control="permission-mode"]').textContent).toContain('Bypass')

    await wrapper.vm.sendPreview('测试写操作')
    await flushPromises()
    expect(dataagentApi.submitAgentPreview).toHaveBeenCalledWith('agent_1', expect.objectContaining({
      topic_id: 'preview_saved',
      permission_mode: 'bypassPermissions',
    }))

    await pickOption(shadow, 'permission-mode', 'plan')
    await flushPromises()
    expect(topicApi.updateTopic).toHaveBeenCalledWith('preview_saved', { permission_mode: 'plan' })
    wrapper.unmount()
    await nextTick()
  })

  it('renders the context ring at 25% using defaultContextWindow when the model has no configured window', async () => {
    dataagentApi.getAgentDraft.mockResolvedValueOnce({ ...profile, preview_topic_id: 'preview_ctx' })
    topicApi.getTopicMessages.mockResolvedValueOnce({
      total: 1,
      items: [{ message_id: 'm1', sender_type: 'assistant', content: 'ok', status: 'success', usage: { context_tokens: 16000 } }],
    })
    const wrapper = mountPreview()
    await flushPromises(); await nextTick()
    expect(shadowOf(wrapper).querySelector('[part~="context-ring"]')?.getAttribute('aria-label')).toBe('上下文已用 25%')
    wrapper.unmount()
    await nextTick()
  })
})
