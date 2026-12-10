import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import ElementPlus, { ElMessageBox } from 'element-plus'

const api = vi.hoisted(() => ({
  listExperienceVersions: vi.fn(),
  restoreExperienceVersion: vi.fn()
}))
vi.mock('@/api/dataagent', () => ({ dataagentApi: api }))

import ExperienceHistory from '../ExperienceHistory.vue'

const versions = [
  { version_no: 3, source: 'restored', source_ref: '1', updated_by: 'admin', created_at: '2026-12-10T01:00:00Z', title: '口径', when_text: '算订单时', body: 'v1 正文', status: 'active' },
  { version_no: 2, source: 'proposal_applied', source_ref: 'exp_p', updated_by: 'admin', created_at: '2026-12-10T00:30:00Z', title: '口径', when_text: '算订单时', body: 'v2 正文', status: 'active', scope: 'global', agent_id: null, meta: { verified_by: 'tool', applicability: { condition: '按支付时间统计' } } },
  { version_no: 1, source: 'baseline', source_ref: null, updated_by: '', created_at: '2026-12-10T00:00:00Z', title: '口径', when_text: '算订单时', body: 'v1 正文', status: 'active' }
]

beforeEach(() => {
  vi.clearAllMocks()
  api.listExperienceVersions.mockResolvedValue(versions)
})

function mountHistory(props = {}) {
  return mount(ExperienceHistory, { props: { experienceId: 'exp_1', ...props }, global: { plugins: [ElementPlus] } })
}

it('lists versions newest first with where each change came from', async () => {
  const wrapper = mountHistory()
  await flushPromises()
  expect(api.listExperienceVersions).toHaveBeenCalledWith('exp_1')
  const heads = wrapper.findAll('.history-head').map(h => h.text())
  expect(heads[0]).toContain('v3')
  expect(heads[0]).toContain('恢复到历史版本 v1')
  expect(heads[0]).toContain('当前')
  expect(heads[1]).toContain('通过更新提案（exp_p）')
  expect(heads[2]).toContain('升级前的内容')
})

it('shows a version on click and restores an older one after confirming', async () => {
  vi.spyOn(ElMessageBox, 'confirm').mockResolvedValueOnce('confirm')
  api.restoreExperienceVersion.mockResolvedValue({ experience_id: 'exp_1', body: 'v2 正文' })
  const wrapper = mountHistory()
  await flushPromises()

  await wrapper.findAll('.history-head')[0].trigger('click')
  expect(wrapper.text()).not.toContain('恢复此版本') // the current version can't be restored onto itself

  await wrapper.findAll('.history-head')[1].trigger('click')
  const body = wrapper.find('.history-body').text()
  expect(body).toContain('v2 正文')
  expect(body).toContain('全局（所有助手）')
  expect(body).toContain('按支付时间统计')
  await wrapper.find('.history-body button').trigger('click')
  await flushPromises()
  expect(api.restoreExperienceVersion).toHaveBeenCalledWith('exp_1', 2)
  expect(wrapper.emitted('restored')?.[0]?.[0]).toEqual({ experience_id: 'exp_1', body: 'v2 正文' })
})

it('offers no restore when read-only', async () => {
  const wrapper = mountHistory({ readonly: true })
  await flushPromises()
  await wrapper.findAll('.history-head')[1].trigger('click')
  expect(wrapper.text()).not.toContain('恢复此版本')
})
