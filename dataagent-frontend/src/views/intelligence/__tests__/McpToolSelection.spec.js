import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const dataagentApi = vi.hoisted(() => ({
  detectMcpServer: vi.fn(),
}))

vi.mock('@/api/dataagent', () => ({ dataagentApi }))

import McpToolSelection from '../McpToolSelection.vue'

function makeTools(count) {
  return Array.from({ length: count }, (_, idx) => {
    const n = idx + 1
    if (n % 3 === 1) {
      return {
        name: `read_${n}`,
        title: `读取 ${n}`,
        description: `查询数据项 ${n} 的详细说明`,
        annotations: { readOnlyHint: true },
      }
    }
    if (n % 3 === 2) {
      return {
        name: `write_${n}`,
        title: `写入 ${n}`,
        description: `更新数据项 ${n} 的记录`,
      }
    }
    return {
      name: `drop_${n}`,
      title: `删除 ${n}`,
      description: `危险删除操作 ${n}`,
      annotations: { readOnlyHint: true, destructiveHint: true },
    }
  })
}

const mountPicker = (props = {}) =>
  mount(McpToolSelection, {
    props: {
      serverId: 'srv_1',
      serverName: 'Grafana',
      ...props,
    },
  })

beforeEach(() => {
  dataagentApi.detectMcpServer.mockReset()
})

describe('McpToolSelection', () => {
  it('collapses by default in all-mode and expands read-only-for-info on toggle', async () => {
    dataagentApi.detectMcpServer.mockResolvedValueOnce({
      status: 'verified',
      tools: makeTools(10),
    })
    const wrapper = mountPicker({ selection: undefined })
    await flushPromises()

    expect(wrapper.text()).toContain('全部 10 个工具')
    expect(wrapper.find('.tool-list').exists()).toBe(false)
    expect(wrapper.find('.bulk-actions').exists()).toBe(false)

    await wrapper.get('.toggle-btn').trigger('click')
    expect(wrapper.find('.tool-list').exists()).toBe(true)
    expect(wrapper.find('.bulk-actions').exists()).toBe(false)
    expect(wrapper.findAll('input[type="checkbox"]')).toHaveLength(0)
    expect(wrapper.find('.tool-search').exists()).toBe(true)
    expect(wrapper.emitted('change')).toBeUndefined()

    await wrapper.get('.toggle-btn').trigger('click')
    expect(wrapper.find('.tool-list').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows search only when tools > 8 and filters case-insensitively without changing selection', async () => {
    dataagentApi.detectMcpServer.mockResolvedValueOnce({
      status: 'verified',
      tools: makeTools(8),
    })
    const small = mountPicker({ selection: ['read_1'] })
    await flushPromises()
    expect(small.find('.tool-list').exists()).toBe(true)
    expect(small.find('.tool-search').exists()).toBe(false)
    small.unmount()

    const ten = makeTools(10)
    ten[0] = {
      name: 'query_User',
      title: '用户查询',
      description: 'Fetch Customer Profile from CRM',
      annotations: { readOnlyHint: true },
    }
    dataagentApi.detectMcpServer.mockResolvedValueOnce({
      status: 'verified',
      tools: ten,
    })
    const wrapper = mountPicker({ selection: ['query_User', 'write_2'] })
    await flushPromises()

    const search = wrapper.get('.tool-search')
    await search.setValue('USER')
    expect(wrapper.findAll('.tool').map(el => el.text())).toHaveLength(1)
    expect(wrapper.get('.tool').text()).toContain('query_User')

    await search.setValue('crm')
    expect(wrapper.findAll('.tool')).toHaveLength(1)

    await search.setValue('用户查询')
    expect(wrapper.findAll('.tool')).toHaveLength(1)

    await search.setValue('not-found-xyz')
    expect(wrapper.findAll('.tool')).toHaveLength(0)
    expect(wrapper.text()).toContain('无匹配工具')
    expect(wrapper.emitted('change')).toBeUndefined()
    wrapper.unmount()
  })

  it('groups tools in destructive, read, write order with counts and supports collapsing groups', async () => {
    const tools = [
      { name: 'r1', title: '读1', annotations: { readOnlyHint: true } },
      { name: 'w1', title: '写1' },
      { name: 'd1', title: '删1', annotations: { readOnlyHint: true, destructiveHint: true } },
      { name: 'r2', title: '读2', annotations: { readOnlyHint: true } },
    ]
    dataagentApi.detectMcpServer.mockResolvedValueOnce({ status: 'verified', tools })
    const wrapper = mountPicker({ selection: ['r1', 'w1'] })
    await flushPromises()

    const headers = wrapper.findAll('.group-header')
    expect(headers.map(h => h.get('.group-label').text())).toEqual(['破坏性', '只读', '写入'])
    expect(headers.map(h => h.get('.group-count').text())).toEqual(['0/1', '1/2', '1/1'])
    expect(wrapper.findAll('.risk').map(r => r.text())).toEqual(['破坏性', '只读', '只读', '写入'])

    await headers[1].trigger('click')
    expect(headers[1].attributes('aria-expanded')).toBe('false')
    expect(wrapper.findAll('.tool')).toHaveLength(2)

    await headers[1].trigger('click')
    expect(headers[1].attributes('aria-expanded')).toBe('true')
    expect(wrapper.findAll('.tool')).toHaveLength(4)
    wrapper.unmount()
  })

  it('applies bulk actions on filtered rows while keeping missing saved names selected', async () => {
    const tools = [
      ...makeTools(9),
      { name: 'billing_read', title: '账单读取', description: 'Billing query', annotations: { readOnlyHint: true } },
      { name: 'billing_write', title: '账单修改', description: 'Billing update' },
      { name: 'billing_drop', title: '账单清空', description: 'Billing purge', annotations: { destructiveHint: true } },
    ]
    dataagentApi.detectMcpServer.mockResolvedValueOnce({ status: 'verified', tools })
    const wrapper = mountPicker({ selection: ['billing_drop', 'billing_write', 'write_2', 'legacy_gone'] })
    await flushPromises()

    await wrapper.get('.tool-search').setValue('billing')
    expect(wrapper.findAll('.tool:not(.missing)')).toHaveLength(3)

    const [selectAllBtn, clearBtn, readOnlyBtn] = wrapper.findAll('.bulk-actions button')

    await readOnlyBtn.trigger('click')
    expect(wrapper.emitted('change')[0]).toEqual([['billing_read', 'legacy_gone', 'write_2']])

    await selectAllBtn.trigger('click')
    expect(wrapper.emitted('change')[1]).toEqual([
      ['billing_drop', 'billing_read', 'billing_write', 'legacy_gone', 'write_2'],
    ])

    await clearBtn.trigger('click')
    expect(wrapper.emitted('change')[2]).toEqual([['legacy_gone', 'write_2']])

    await wrapper.get('.tool-search').setValue('')
    await clearBtn.trigger('click')
    expect(wrapper.emitted('change')[3]).toEqual([['legacy_gone']])

    await wrapper.get('.tool.missing input[type="checkbox"]').setValue(false)
    expect(wrapper.emitted('change')[4]).toEqual([['billing_drop', 'billing_write', 'write_2']])
    wrapper.unmount()
  })

  it('clamps description to one line with title attribute and toggles expansion on click without toggling checkbox', async () => {
    const longDesc = '这是一段很长的工具描述，用来测试单行截断、悬停提示以及点击展开查看全文。'
    dataagentApi.detectMcpServer.mockResolvedValueOnce({
      status: 'verified',
      tools: [{ name: 't1', title: '工具一', description: longDesc, annotations: { readOnlyHint: true } }],
    })
    const wrapper = mountPicker({ selection: ['t1'] })
    await flushPromises()

    const desc = wrapper.get('.description')
    expect(desc.attributes('title')).toBe(longDesc)
    expect(desc.classes()).not.toContain('expanded')

    await desc.trigger('click')
    expect(desc.classes()).toContain('expanded')
    expect(wrapper.emitted('change')).toBeUndefined()

    await desc.trigger('click')
    expect(desc.classes()).not.toContain('expanded')
    wrapper.unmount()
  })

  it('allows collapsing and re-expanding in selected mode and switching modes', async () => {
    dataagentApi.detectMcpServer.mockResolvedValueOnce({
      status: 'verified',
      tools: [{ name: 'b' }, { name: 'a' }],
    })
    const wrapper = mountPicker({ selection: ['a'] })
    await flushPromises()

    expect(wrapper.find('.tool-list').exists()).toBe(true)
    await wrapper.get('.toggle-btn').trigger('click')
    expect(wrapper.find('.tool-list').exists()).toBe(false)
    await wrapper.get('.toggle-btn').trigger('click')
    expect(wrapper.find('.tool-list').exists()).toBe(true)

    await wrapper.get('select').setValue('all')
    expect(wrapper.emitted('change')[0]).toEqual([undefined])
    expect(wrapper.find('.tool-list').exists()).toBe(false)

    await wrapper.setProps({ selection: undefined })
    await wrapper.get('select').setValue('selected')
    expect(wrapper.emitted('change')[1]).toEqual([['a', 'b']])
    expect(wrapper.find('.tool-list').exists()).toBe(true)
    wrapper.unmount()
  })

  it('uses distinct checkbox ids per server so clicking the second server label only toggles the second server', async () => {
    dataagentApi.detectMcpServer.mockResolvedValue({
      status: 'verified',
      tools: [{ name: 'query', title: '查询', annotations: { readOnlyHint: true } }],
    })
    const first = mount(McpToolSelection, {
      attachTo: document.body,
      props: { serverId: 'srv_a', serverName: 'Server A', selection: ['query'] },
    })
    const second = mount(McpToolSelection, {
      attachTo: document.body,
      props: { serverId: 'srv_b', serverName: 'Server B', selection: ['query'] },
    })
    await flushPromises()

    expect(first.get('input[type="checkbox"]').attributes('id')).not.toBe(
      second.get('input[type="checkbox"]').attributes('id'),
    )

    await second.get('label.tool-head').trigger('click')
    expect(first.emitted('change')).toBeUndefined()
    expect(second.emitted('change')).toEqual([[[]]])

    first.unmount()
    second.unmount()
  })
})
