import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const routerPush = vi.hoisted(() => vi.fn())
const scheduleApiMock = vi.hoisted(() => ({
  query: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
  recentLogs: vi.fn(),
  markLogRead: vi.fn()
}))
const runtimeApiMock = vi.hoisted(() => ({
  getConfig: vi.fn()
}))
const confirmMock = vi.hoisted(() => vi.fn())
const setUnreadMock = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerPush })
}))

vi.mock('@/api/nl2sql', () => ({
  createNl2SqlApiClient: () => ({
    scheduleApi: scheduleApiMock,
    runtimeApi: runtimeApiMock
  }),
  DATAAGENT_CLIENT_HEADERS: Object.freeze({ 'X-DataAgent-Client': 'dataagent' })
}))

vi.mock('@/composables/scheduleCounts', () => ({
  setUnreadScheduleCount: setUnreadMock
}))

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn() },
  ElMessageBox: { confirm: confirmMock },
  ElButton: {
    name: 'ElButton',
    emits: ['click'],
    template: '<button type="button" @click="$emit(\'click\')"><slot /></button>'
  },
  ElTag: { name: 'ElTag', template: '<span class="el-tag-stub"><slot /></span>' },
  ElSwitch: {
    name: 'ElSwitch',
    props: ['modelValue'],
    emits: ['change'],
    template: '<input type="checkbox" :checked="modelValue" @change="$emit(\'change\', $event.target.checked)" />'
  },
  ElDialog: { name: 'ElDialog', template: '<div />' },
  ElForm: { name: 'ElForm', template: '<form><slot /></form>' },
  ElFormItem: { name: 'ElFormItem', template: '<div><slot /></div>' },
  ElInput: { name: 'ElInput', template: '<input />' },
  ElRadioGroup: { name: 'ElRadioGroup', template: '<div><slot /></div>' },
  ElRadioButton: { name: 'ElRadioButton', template: '<button />' },
  ElRadio: { name: 'ElRadio', template: '<button />' },
  ElSelect: { name: 'ElSelect', template: '<select />' },
  ElOption: { name: 'ElOption', template: '<option />' }
}))

import ScheduledTasksView from '../ScheduledTasksView.vue'

const sampleSchedules = [
  {
    schedule_id: 'sch_1',
    topic_id: 'topic-src-1',
    topic_title: '日报原会话',
    agent_id: 'agent_sales',
    agent: { agent_id: 'agent_sales', name: '销售助手' },
    name: '每日晨报',
    message_type: 'text',
    message_content: '汇报昨日数据',
    cron_expr: '0 9 * * *',
    timezone: 'Asia/Shanghai',
    run_mode: 'new_topic',
    enabled: true,
    next_run_at: '2026-12-14T01:00:00Z',
    last_run_status: 'completed'
  }
]

const sampleLogs = [
  {
    schedule_log_id: 'log_1',
    schedule_id: 'sch_1',
    schedule_name: '每日晨报',
    run_mode: 'new_topic',
    topic_id: 'topic-run-101',
    topic_title: '每日晨报 · 12-13 09:00',
    agent_id: 'agent_sales',
    agent: { agent_id: 'agent_sales', name: '销售助手' },
    task_id: 'task_101',
    status: 'waiting_permission',
    is_read: false,
    read_at: null,
    started_at: '2026-12-13T01:00:00Z'
  },
  {
    schedule_log_id: 'log_2',
    schedule_id: 'sch_1',
    schedule_name: '每日晨报',
    run_mode: 'new_topic',
    topic_id: 'topic-run-100',
    topic_title: '每日晨报 · 12-12 09:00',
    agent_id: 'agent_sales',
    agent: { agent_id: 'agent_sales', name: '销售助手' },
    task_id: 'task_100',
    status: 'completed',
    is_read: true,
    read_at: '2026-12-12T02:00:00Z',
    started_at: '2026-12-12T01:00:00Z'
  }
]

describe('ScheduledTasksView (U2)', () => {
  beforeEach(() => {
    routerPush.mockReset()
    setUnreadMock.mockReset()
    confirmMock.mockReset().mockResolvedValue(true)
    runtimeApiMock.getConfig.mockResolvedValue({ timezone: 'Asia/Shanghai' })
    scheduleApiMock.query.mockResolvedValue({ total: 1, list: sampleSchedules.map((s) => ({ ...s })) })
    scheduleApiMock.recentLogs.mockResolvedValue({ total: 2, unread_count: 1, list: sampleLogs.map((l) => ({ ...l })) })
    scheduleApiMock.update.mockImplementation(async (id, payload) => ({ ...sampleSchedules[0], ...payload, schedule_id: id }))
    scheduleApiMock.remove.mockResolvedValue({ status: 'ok' })
    scheduleApiMock.markLogRead.mockResolvedValue({ ...sampleLogs[0], is_read: true, read_at: '2026-12-13T02:00:00Z' })
  })

  it('lists schedules, toggles enable/disable, deletes, and marks unread run read on open', async () => {
    const wrapper = mount(ScheduledTasksView, {
      global: {
        stubs: { ScheduleFormDialog: { template: '<div data-testid="edit-dialog-stub" />' } }
      }
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="schedule-item-sch_1"]').text()).toContain('每日晨报')
    expect(wrapper.find('[data-testid="schedule-item-sch_1"]').text()).toContain('每次新开会话')
    expect(wrapper.find('[data-testid="runs-unread-count"]').text()).toContain('1')
    expect(wrapper.find('[data-testid="run-item-log_1"]').attributes('data-unread')).toBe('true')
    expect(wrapper.find('[data-testid="run-item-log_1"]').text()).toContain('等待处理')
    expect(setUnreadMock).toHaveBeenCalledWith(1)

    // Toggle schedule off
    await wrapper.find('[data-testid="schedule-toggle-sch_1"]').setValue(false)
    await flushPromises()
    expect(scheduleApiMock.update).toHaveBeenCalledWith('sch_1', expect.objectContaining({ enabled: false }))

    // Click unread run -> marks read, clears unread state, navigates to run's own topic
    await wrapper.find('[data-testid="run-item-log_1"]').trigger('click')
    await flushPromises()
    expect(scheduleApiMock.markLogRead).toHaveBeenCalledWith('log_1')
    expect(wrapper.find('[data-testid="run-item-log_1"]').attributes('data-unread')).toBe('false')
    expect(setUnreadMock).toHaveBeenLastCalledWith(0)
    expect(routerPush).toHaveBeenCalledWith({
      path: '/chat',
      query: { agent_id: 'agent_sales', topic_id: 'topic-run-101' }
    })

    // Delete schedule
    await wrapper.find('[data-testid="schedule-delete-sch_1"]').trigger('click')
    await flushPromises()
    expect(confirmMock).toHaveBeenCalled()
    expect(scheduleApiMock.remove).toHaveBeenCalledWith('sch_1')
  })
})
