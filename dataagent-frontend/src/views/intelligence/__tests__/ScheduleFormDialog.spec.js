import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { buildCronFromPreset, describeCron, parseCronToPreset } from '@/utils/scheduleCron'

vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn() },
  ElDialog: {
    name: 'ElDialog',
    props: ['modelValue', 'title'],
    template: '<div v-if="modelValue" class="el-dialog-stub"><h3>{{ title }}</h3><slot /><slot name="footer" /></div>'
  },
  ElForm: { name: 'ElForm', template: '<form @submit.prevent><slot /></form>' },
  ElFormItem: { name: 'ElFormItem', props: ['label'], template: '<div class="form-item"><label>{{ label }}</label><slot /></div>' },
  ElInput: {
    name: 'ElInput',
    props: ['modelValue', 'type'],
    emits: ['update:modelValue'],
    template: '<textarea v-if="type === \'textarea\'" :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" /><input v-else :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />'
  },
  ElRadioGroup: {
    name: 'ElRadioGroup',
    props: ['modelValue'],
    emits: ['update:modelValue'],
    template: '<div class="radio-group"><slot /></div>'
  },
  ElRadioButton: {
    name: 'ElRadioButton',
    props: ['label'],
    template: '<button type="button" :data-value="label" @click="$parent.$emit(\'update:modelValue\', label)"><slot /></button>'
  },
  ElRadio: {
    name: 'ElRadio',
    props: ['label'],
    template: '<button type="button" :data-value="label" @click="$parent.$emit(\'update:modelValue\', label)"><slot /></button>'
  },
  ElSelect: {
    name: 'ElSelect',
    props: ['modelValue'],
    emits: ['update:modelValue'],
    template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><slot /></select>'
  },
  ElOption: {
    name: 'ElOption',
    props: ['label', 'value'],
    template: '<option :value="value">{{ label }}</option>'
  },
  ElSwitch: {
    name: 'ElSwitch',
    props: ['modelValue'],
    emits: ['update:modelValue'],
    template: '<input type="checkbox" :checked="modelValue" @change="$emit(\'update:modelValue\', $event.target.checked)" />'
  },
  ElButton: {
    name: 'ElButton',
    props: ['loading'],
    emits: ['click'],
    template: '<button type="button" @click="$emit(\'click\')"><slot /></button>'
  }
}))

import ScheduleFormDialog from '../ScheduleFormDialog.vue'

describe('scheduleCron helpers & ScheduleFormDialog (U1)', () => {
  it('converts presets to cron expressions and parses them back', () => {
    expect(buildCronFromPreset({ kind: 'daily', time: '08:30' })).toBe('30 8 * * *')
    expect(buildCronFromPreset({ kind: 'weekly', weekday: 1, time: '09:15' })).toBe('15 9 * * 1')
    expect(buildCronFromPreset({ kind: 'monthly', monthDay: 15, time: '10:00' })).toBe('0 10 15 * *')
    expect(buildCronFromPreset({ kind: 'cron', customCron: '*/5 * * * *' })).toBe('*/5 * * * *')

    expect(parseCronToPreset('30 8 * * *')).toMatchObject({ kind: 'daily', time: '08:30' })
    expect(parseCronToPreset('15 9 * * 1')).toMatchObject({ kind: 'weekly', weekday: 1, time: '09:15' })
    expect(parseCronToPreset('0 10 15 * *')).toMatchObject({ kind: 'monthly', monthDay: 15, time: '10:00' })
    expect(parseCronToPreset('*/5 * * * *')).toMatchObject({ kind: 'cron', customCron: '*/5 * * * *' })
    expect(describeCron('15 9 * * 1')).toBe('每周一 09:15')
  })

  it('prefills current topic, converts weekly preset to cron, and submits new_topic mode', async () => {
    const create = vi.fn().mockResolvedValue({ schedule_id: 'sch_1' })
    const wrapper = mount(ScheduleFormDialog, {
      props: {
        modelValue: true,
        topic: { topic_id: 'topic-42', title: '销售日报会话', agent_name: '销售助手' },
        defaultTimezone: 'America/Los_Angeles',
        scheduleApi: { create, update: vi.fn() }
      }
    })

    expect(wrapper.find('[data-testid="schedule-topic-banner"]').text()).toContain('销售日报会话')
    expect(wrapper.find('[data-testid="schedule-topic-banner"]').text()).toContain('销售助手')

    await wrapper.find('[data-testid="schedule-name-input"]').setValue('每周一销售汇总')
    await wrapper.find('[data-testid="schedule-message-input"]').setValue('统计上周各区域 GMV')
    await wrapper.find('[data-testid="schedule-preset-kind"] button[data-value="weekly"]').trigger('click')
    await wrapper.find('[data-testid="schedule-time-input"]').setValue('09:30')
    expect(wrapper.find('[data-testid="schedule-cron-preview"]').text()).toContain('30 9 * * 1')

    await wrapper.find('[data-testid="schedule-run-mode"] button[data-value="new_topic"]').trigger('click')
    await wrapper.find('[data-testid="schedule-submit-btn"]').trigger('click')
    await flushPromises()

    expect(create).toHaveBeenCalledWith({
      topic_id: 'topic-42',
      name: '每周一销售汇总',
      message_type: 'text',
      message_content: '统计上周各区域 GMV',
      cron_expr: '30 9 * * 1',
      timezone: 'America/Los_Angeles',
      run_mode: 'new_topic',
      enabled: true
    })
    expect(wrapper.emitted('saved')).toHaveLength(1)
  })

  it('supports advanced cron mode when editing an existing schedule', async () => {
    const update = vi.fn().mockResolvedValue({ schedule_id: 'sch_9' })
    const wrapper = mount(ScheduleFormDialog, {
      props: {
        modelValue: true,
        schedule: {
          schedule_id: 'sch_9',
          topic_id: 'topic-1',
          topic_title: '监控会话',
          name: '高频巡检',
          message_content: '检查队列积压',
          cron_expr: '*/15 * * * *',
          timezone: 'Asia/Shanghai',
          run_mode: 'current_topic',
          enabled: true
        },
        scheduleApi: { create: vi.fn(), update }
      }
    })

    const cronInput = wrapper.find('[data-testid="schedule-custom-cron-input"]')
    expect(cronInput.exists()).toBe(true)
    await cronInput.setValue('*/30 * * * *')
    await wrapper.find('[data-testid="schedule-submit-btn"]').trigger('click')
    await flushPromises()

    expect(update).toHaveBeenCalledWith('sch_9', expect.objectContaining({
      topic_id: 'topic-1',
      cron_expr: '*/30 * * * *',
      run_mode: 'current_topic'
    }))
  })
})
