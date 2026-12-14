import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import MessageItem from '../ui/MessageItem.vue'
import { normalizeConversationMessage } from '../core/message.js'
import { createBlockPresentation } from '../core/blockPresentation.js'
import {
  conclusionStart,
  countProcessSteps,
  formatProcessSummary,
  formatWorkedDuration,
  isCompletedAnswer,
} from '../core/processCollapse.js'

// ECharts' canvas renderer schedules zrender animation frames that fail in jsdom
// (no canvas 2D context) and can fire after a test finishes. These tests only
// check whether chart containers are folded or shown.
vi.mock('../ui/echartsRuntime.js', () => ({
  loadECharts: vi.fn(async () => ({
    init: () => ({
      on: vi.fn(),
      setOption: vi.fn(),
      resize: vi.fn(),
      dispose: vi.fn(),
    }),
  })),
}))

const BLOCKS = [
  { type: 'thinking', text: '先看表结构。' },
  { type: 'tool_use', tool_id: 't1', tool_name: 'bash', input: { command: 'ls' }, output: [{ type: 'text', text: 'a.csv' }] },
  { type: 'main_text', text: '最近 30 天共发布 42 次。' },
]

const answer = (overrides = {}) => normalizeConversationMessage({
  id: 'a1',
  role: 'assistant',
  content: '最近 30 天共发布 42 次。',
  blocks: BLOCKS,
  status: 'finished',
  createdAt: '2026-12-08T10:00:00Z',
  finishedAt: '2026-12-08T10:02:05Z',
  ...overrides,
})

const wrappers = []
const mountItem = (message) => {
  const wrapper = mount(MessageItem, {
    props: { message, presentation: createBlockPresentation() },
  })
  wrappers.push(wrapper)
  return wrapper
}

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) {
    wrapper.unmount()
  }
})

describe('process collapse helpers', () => {
  it('formats the working time', () => {
    expect(formatWorkedDuration('2026-12-08T10:00:00Z', '2026-12-08T10:00:09Z')).toBe('已工作 9 秒')
    expect(formatWorkedDuration('2026-12-08T10:00:00Z', '2026-12-08T10:02:05Z')).toBe('已工作 2 分 5 秒')
    expect(formatWorkedDuration('2026-12-08T10:00:00Z', '2026-12-08T11:05:00Z')).toBe('已工作 1 小时 5 分')
    expect(formatWorkedDuration('2026-12-08T10:00:00Z', '2026-12-08T10:00:00.200Z')).toBe('已工作 1 秒')
    expect(formatWorkedDuration('', '2026-12-08T10:00:00Z')).toBe('')
    expect(formatWorkedDuration('2026-12-08T10:00:05Z', '2026-12-08T10:00:00Z')).toBe('')
  })

  it('splits at the trailing text run only when there is a process before it', () => {
    const e = (type) => ({ block: { type } })
    expect(conclusionStart([e('thinking'), e('tool_use'), e('text'), e('text')])).toBe(2)
    expect(conclusionStart([e('text'), e('tool_use'), e('text')])).toBe(2)
    expect(conclusionStart([e('text')])).toBe(-1)
    expect(conclusionStart([e('thinking'), e('tool_use')])).toBe(-1)
    expect(conclusionStart([])).toBe(-1)
  })

  it('counts tool calls as steps and formats the summary with and without duration', () => {
    const e = (type, name) => ({ block: { type, name } })
    expect(countProcessSteps([e('thinking'), e('text')])).toBe(0)
    expect(countProcessSteps([e('thinking'), e('tool_use', 'bash'), e('text')])).toBe(1)
    expect(countProcessSteps([
      e('thinking'),
      e('tool_use', 'bash'),
      e('tool_use', 'read'),
      e('tool_use', 'AskUserQuestion'),
      e('tool_use', 'ExitPlanMode'),
      e('tool_use', 'grep'),
      e('text'),
    ])).toBe(3)

    expect(formatProcessSummary('2026-12-08T10:00:00Z', '2026-12-08T10:02:10Z', 0)).toBe('已工作 2 分 10 秒')
    expect(formatProcessSummary('2026-12-08T10:00:00Z', '2026-12-08T10:02:10Z', 1)).toBe('已工作 2 分 10 秒 · 1 步')
    expect(formatProcessSummary('2026-12-08T10:00:00Z', '2026-12-08T10:02:10Z', 6)).toBe('已工作 2 分 10 秒 · 6 步')
    expect(formatProcessSummary('', '', 0)).toBe('查看工作过程')
    expect(formatProcessSummary('', '', 1)).toBe('查看工作过程 · 1 步')
    expect(formatProcessSummary('', '', 6)).toBe('查看工作过程 · 6 步')
  })

  it('folds only answers that ended normally', () => {
    expect(isCompletedAnswer(answer())).toBe(true)
    expect(isCompletedAnswer(answer({ status: 'failed' }))).toBe(false)
    expect(isCompletedAnswer(answer({ status: 'cancelled' }))).toBe(false)
    expect(isCompletedAnswer({ role: 'user', status: 'finished' })).toBe(false)
  })
})

describe('MessageItem process collapse', () => {
  it('shows only the conclusion and the working time once the answer finished', async () => {
    const wrapper = mountItem(answer())
    await nextTick()
    const toggle = wrapper.find('.dac-process-toggle')
    expect(toggle.text()).toBe('已工作 2 分 5 秒 · 1 步')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('.dac-thinking').exists()).toBe(false)
    expect(wrapper.text()).toContain('最近 30 天共发布 42 次。')

    await toggle.trigger('click')
    expect(toggle.attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('.dac-thinking').exists()).toBe(true)
    expect(wrapper.text()).toContain('最近 30 天共发布 42 次。')

    await toggle.trigger('click')
    expect(wrapper.find('.dac-thinking').exists()).toBe(false)
  })

  it('keeps a running, failed or stopped answer fully open', async () => {
    for (const status of ['running', 'failed', 'cancelled']) {
      const message = answer({ status })
      if (status === 'running') message._v2state.status = 'streaming'
      const wrapper = mountItem(message)
      await nextTick()
      expect(wrapper.find('.dac-process-toggle').exists()).toBe(false)
      expect(wrapper.find('.dac-thinking').exists()).toBe(true)
    }
  })

  it('does not fold an answer without a process or without a final text', async () => {
    const plain = mountItem(answer({ blocks: [{ type: 'main_text', text: '你好' }], content: '你好' }))
    await nextTick()
    expect(plain.find('.dac-process-toggle').exists()).toBe(false)

    const toolOnly = mountItem(answer({ blocks: BLOCKS.slice(0, 2), content: '' }))
    await nextTick()
    expect(toolOnly.find('.dac-process-toggle').exists()).toBe(false)
  })

  it('falls back to a plain label when the timing is unknown', async () => {
    const oneStep = mountItem(answer({ createdAt: '', finishedAt: '' }))
    await nextTick()
    expect(oneStep.find('.dac-process-toggle').text()).toBe('查看工作过程 · 1 步')

    const zeroSteps = mountItem(answer({
      createdAt: '',
      finishedAt: '',
      blocks: [BLOCKS[0], BLOCKS[2]],
    }))
    await nextTick()
    expect(zeroSteps.find('.dac-process-toggle').text()).toBe('查看工作过程')
  })

  it('shows step counts for 0, 1, and N tool calls with and without duration', async () => {
    const makeTool = (idx) => ({
      type: 'tool_use',
      tool_id: `t-${idx}`,
      tool_name: 'bash',
      input: { command: `echo ${idx}` },
      output: [{ type: 'text', text: String(idx) }],
    })

    const zero = mountItem(answer({
      createdAt: '2026-12-08T10:00:00Z',
      finishedAt: '2026-12-08T10:02:10Z',
      blocks: [BLOCKS[0], BLOCKS[2]],
    }))
    await nextTick()
    expect(zero.find('.dac-process-toggle').text()).toBe('已工作 2 分 10 秒')

    const sixBlocks = [BLOCKS[0], ...Array.from({ length: 6 }, (_, i) => makeTool(i + 1)), BLOCKS[2]]
    const sixTimed = mountItem(answer({
      createdAt: '2026-12-08T10:00:00Z',
      finishedAt: '2026-12-08T10:02:10Z',
      blocks: sixBlocks,
    }))
    await nextTick()
    expect(sixTimed.find('.dac-process-toggle').text()).toBe('已工作 2 分 10 秒 · 6 步')

    const sixUntimed = mountItem(answer({
      createdAt: '',
      finishedAt: '',
      blocks: sixBlocks,
    }))
    await nextTick()
    expect(sixUntimed.find('.dac-process-toggle').text()).toBe('查看工作过程 · 6 步')
  })

  it('keeps a tool chart visible with the folded conclusion, once', async () => {
    const spec = { kind: 'chart_spec', version: 1, chart_type: 'bar', title: '发布次数', x_field: 'd',
      series: [{ name: 'n', field: 'n', type: 'bar' }], dataset: [{ d: '12-01', n: 3 }, { d: '12-02', n: 5 }], error: null }
    const chartTool = { type: 'tool_use', tool_id: 'c1', tool_name: 'bash', input: { command: 'build_chart_spec.py' },
      output: [{ type: 'text', text: JSON.stringify(spec) }] }
    const folded = mountItem(answer({ blocks: [BLOCKS[0], chartTool, BLOCKS[2]] }))
    await nextTick()
    expect(folded.findAll('.dac-folded-chart')).toHaveLength(1)
    await folded.find('.dac-process-toggle').trigger('click')
    expect(folded.findAll('.dac-folded-chart')).toHaveLength(0)

    const inConclusion = '结论如下。\n\n```chart_spec\n' + JSON.stringify(spec) + '\n```'
    const both = mountItem(answer({ blocks: [BLOCKS[0], chartTool, { type: 'main_text', text: inConclusion }], content: inConclusion }))
    await nextTick()
    expect(both.findAll('.dac-folded-chart')).toHaveLength(0)
  })

  it('promotes only successful tool charts when folded and keeps failed chart errors inside expanded process', async () => {
    const failedSpec = { kind: 'chart_spec', version: 1, chart_type: '', dataset: [], series: [], error: '输入中缺少 rows' }
    const okSpec = { kind: 'chart_spec', version: 1, chart_type: 'bar', title: '发布次数', x_field: 'd',
      series: [{ name: 'n', field: 'n', type: 'bar' }], dataset: [{ d: '12-01', n: 3 }, { d: '12-02', n: 5 }], error: null }
    const failedTool = { type: 'tool_use', tool_id: 'c-fail', tool_name: 'bash', input: { command: 'build_chart_spec.py' },
      output: [{ type: 'text', text: JSON.stringify(failedSpec) }] }
    const okTool = { type: 'tool_use', tool_id: 'c-ok', tool_name: 'bash', input: { command: 'build_chart_spec.py' },
      output: [{ type: 'text', text: JSON.stringify(okSpec) }] }

    const wrapper = mountItem(answer({ blocks: [BLOCKS[0], failedTool, okTool, BLOCKS[2]] }))
    await nextTick()
    const folded = wrapper.findAll('.dac-folded-chart')
    expect(folded).toHaveLength(1)
    expect(folded[0].find('.chart-spec-canvas').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('输入中缺少 rows')

    await wrapper.find('.dac-process-toggle').trigger('click')
    expect(wrapper.findAll('.dac-folded-chart')).toHaveLength(0)
    expect(wrapper.text()).toContain('输入中缺少 rows')
  })
})
