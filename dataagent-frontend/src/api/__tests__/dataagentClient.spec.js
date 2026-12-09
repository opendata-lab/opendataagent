import { describe, expect, it, vi } from 'vitest'

const demoAdapter = vi.hoisted(() => vi.fn())
const axiosCreate = vi.hoisted(() => vi.fn((config) => ({
  config,
  interceptors: {
    response: {
      use: vi.fn()
    }
  },
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  delete: vi.fn()
})))

vi.mock('axios', () => ({
  default: {
    create: axiosCreate
  }
}))

vi.mock('@/demo/runtime', () => ({
  isDemoMode: true
}))

vi.mock('@/demo/mockServer', () => ({
  demoAdapter
}))

vi.mock('element-plus', () => ({
  ElMessage: {
    error: vi.fn()
  }
}))

describe('dataagentApi', () => {
  it('uses the demo adapter in demo mode', async () => {
    await import('../dataagent')

    expect(axiosCreate).toHaveBeenCalledWith(expect.objectContaining({
      baseURL: '/api',
      timeout: 120000,
      adapter: demoAdapter
    }))
  })

  it('disables client timeout only for fetchAdminTopicFile blob downloads', async () => {
    const { dataagentApi } = await import('../dataagent')
    const client = axiosCreate.mock.results[0].value
    client.get.mockClear()

    dataagentApi.fetchAdminTopicFile('topic-1', 'output/中文 报表.csv')
    expect(client.get).toHaveBeenCalledWith(
      '/v1/nl2sql-admin/topics/topic-1/files/output/%E4%B8%AD%E6%96%87%20%E6%8A%A5%E8%A1%A8.csv',
      { responseType: 'blob', timeout: 0 }
    )

    client.get.mockClear()
    dataagentApi.getAdminTopic('topic-1')
    expect(client.get).toHaveBeenCalledWith('/v1/nl2sql-admin/topics/topic-1')
  })
})
