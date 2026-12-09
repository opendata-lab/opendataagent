import { beforeEach, describe, expect, it, vi } from 'vitest'

const clients = vi.hoisted(() => [])
const demoAdapter = vi.hoisted(() => vi.fn())
const axiosCreate = vi.hoisted(() => vi.fn((config) => {
  const client = {
    config,
    interceptors: {
      response: {
        use: vi.fn()
      }
    },
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn()
  }
  clients.push(client)
  return client
}))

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

import { createNl2SqlApiClient } from '../nl2sql'

describe('createNl2SqlApiClient', () => {
  beforeEach(() => {
    clients.length = 0
    axiosCreate.mockClear()
  })

  it('applies default headers to runtime and admin clients', () => {
    createNl2SqlApiClient({
      baseURL: 'https://odw.example.com',
      defaultHeaders: {
        'X-DataAgent-Client': 'widget',
        'X-DataAgent-Website-Id': 'demo',
        'X-DataAgent-User-Id': 'user-123'
      }
    })

    expect(axiosCreate).toHaveBeenCalledTimes(3)
    expect(clients[0].config.headers).toMatchObject({
      'X-DataAgent-Client': 'widget',
      'X-DataAgent-Website-Id': 'demo',
      'X-DataAgent-User-Id': 'user-123'
    })
    expect(clients[1].config.headers).toMatchObject({
      'X-DataAgent-Client': 'widget',
      'X-DataAgent-Website-Id': 'demo',
      'X-DataAgent-User-Id': 'user-123'
    })
    expect(clients[2].config.headers).toMatchObject({
      'X-DataAgent-Client': 'widget',
      'X-DataAgent-Website-Id': 'demo',
      'X-DataAgent-User-Id': 'user-123'
    })
  })

  it('uses the demo adapter for every nl2sql axios client in demo mode', () => {
    createNl2SqlApiClient()

    expect(clients).toHaveLength(3)
    expect(clients.map((client) => client.config.adapter)).toEqual([
      demoAdapter,
      demoAdapter,
      demoAdapter
    ])
  })

  it('builds workspace file urls and routes uploads/listing to the runtime client', () => {
    const client = createNl2SqlApiClient({ baseURL: 'https://odw.example.com' })

    expect(client.topicApi.fileUrl('t1', 'uploads/a b.csv', { download: true })).toBe(
      'https://odw.example.com/api/v1/nl2sql/topics/t1/files/uploads/a%20b.csv?download=1'
    )
    expect(client.topicApi.fileUrl('t1', 'report.html')).toBe(
      'https://odw.example.com/api/v1/nl2sql/topics/t1/files/report.html'
    )

    client.topicApi.listFiles('t1')
    expect(clients[0].get).toHaveBeenCalledWith('/topics/t1/files')

    client.topicApi.uploadFile('t1', new Blob(['x']))
    expect(clients[0].post).toHaveBeenCalledWith(
      '/topics/t1/files',
      expect.any(FormData),
      expect.objectContaining({ headers: { 'Content-Type': 'multipart/form-data' } })
    )
  })

  it('fetches file blobs with widget context headers', async () => {
    const headers = {
      'X-DataAgent-Client': 'widget',
      'X-DataAgent-Website-Id': 'demo',
      'X-DataAgent-User-Id': 'user-123'
    }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      blob: vi.fn().mockResolvedValue(new Blob(['file-content']))
    })

    try {
      const client = createNl2SqlApiClient({
        baseURL: 'https://odw.example.com',
        defaultHeaders: headers
      })

      await client.topicApi.fetchFileBlob('topic-widget', 'output/report.csv')

      expect(fetchMock).toHaveBeenCalledWith(
        'https://odw.example.com/api/v1/nl2sql/topics/topic-widget/files/output/report.csv',
        { credentials: 'include', headers }
      )
    } finally {
      fetchMock.mockRestore()
    }
  })

  it('exposes safe runtime config through the unified runtime API', () => {
    const client = createNl2SqlApiClient()

    client.runtimeApi.getConfig()

    expect(clients[0].get).toHaveBeenCalledWith('/runtime-config')
  })

  it('exposes only the sdk-event task stream for chat runtime', () => {
    const client = createNl2SqlApiClient()

    expect(client.taskApi.streamSdkEvents).toEqual(expect.any(Function))
    expect(client.taskApi.getTaskEvents).toBeUndefined()
    expect(client.taskApi.streamTaskEvents).toBeUndefined()
  })

  it('updates assistant message feedback through the topic API', () => {
    const client = createNl2SqlApiClient()

    client.topicApi.updateMessageFeedback('topic-1', 'message-1', 'like')

    expect(clients[0].put).toHaveBeenCalledWith(
      '/topics/topic-1/messages/message-1/feedback',
      { feedback: 'like' }
    )
  })
})

describe('auth wiring', () => {
  beforeEach(() => {
    clients.length = 0
    axiosCreate.mockClear()
  })

  it('never injects the dataagent marker by default (widget/embed regression)', async () => {
    const { createNl2SqlApiClient: create } = await import('../nl2sql')
    create()
    for (const client of clients) {
      expect(client.config.headers['X-DataAgent-Client']).toBeUndefined()
    }
  })

  it('exposes the SPA marker constant separately from the factory default', async () => {
    const { DATAAGENT_CLIENT_HEADERS } = await import('../nl2sql')
    expect(DATAAGENT_CLIENT_HEADERS).toEqual({ 'X-DataAgent-Client': 'dataagent' })
  })

  it('invokes onUnauthorized only for 401 responses', async () => {
    const { createNl2SqlApiClient: create } = await import('../nl2sql')
    const onUnauthorized = vi.fn()
    create({ onUnauthorized })

    // 每个 axios client 的 response 拦截器第二个参数是错误处理器。
    const rejectHandler = clients[0].interceptors.response.use.mock.calls[0][1]

    const loginError = {
      response: {
        status: 401,
        data: {
          detail: {
            code: 'WIDGET_LOGIN_REQUIRED',
            message: '请先登录后使用智能问数'
          }
        }
      },
      message: 'x'
    }
    await expect(rejectHandler(loginError)).rejects.toBe(loginError)
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
    expect(onUnauthorized).toHaveBeenCalledWith(loginError)
    expect(loginError.code).toBe('WIDGET_LOGIN_REQUIRED')
    expect(loginError.message).toBe('请先登录后使用智能问数')

    await expect(rejectHandler({ response: { status: 500 }, message: 'x' })).rejects.toBeTruthy()
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
  })

  it('exposes the auth api on the runtime prefix', async () => {
    const { createNl2SqlApiClient: create } = await import('../nl2sql')
    const client = create({ baseURL: 'https://odw.example.com' })

    client.authApi.getAuthConfig()
    expect(clients[0].get).toHaveBeenCalledWith('/auth/config')

    client.authApi.login('admin', 'pw')
    expect(clients[0].post).toHaveBeenCalledWith('/auth/login', { username: 'admin', password: 'pw' })

    expect(client.authApi.oauthAuthorizeUrl('/chat')).toBe(
      'https://odw.example.com/api/v1/nl2sql/auth/oauth/authorize?redirect=%2Fchat'
    )
  })

  it('forwards admin all-topics listing to the admin client', async () => {
    const { createNl2SqlApiClient: create } = await import('../nl2sql')
    const client = create()

    client.adminApi.listAdminTopics({ source: '' })
    expect(clients[1].get).toHaveBeenCalledWith('/topics', { params: { source: '' } })
  })

  it('skips onUnauthorized for delayed fetch 401 responses after the session changes', async () => {
    const { createNl2SqlApiClient: create } = await import('../nl2sql')
    let sessionToken = '1:alice:1'
    const onUnauthorized = vi.fn(() => {
      sessionToken = '2::0'
    })
    const resolvers = []
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation(
      () => new Promise((resolve) => { resolvers.push(resolve) })
    )

    try {
      const client = create({
        baseURL: '',
        getSessionToken: () => sessionToken,
        onUnauthorized,
      })

      // Two concurrent file downloads start under expired session 1
      const downloadA = client.topicApi.fetchFileBlob('t-1', 'a.csv')
      const downloadB = client.topicApi.fetchFileBlob('t-1', 'b.csv')

      // First 401 arrives -> triggers onUnauthorized and clears session (epoch 2)
      resolvers[0](new Response(JSON.stringify({ detail: '未登录' }), { status: 401 }))
      await expect(downloadA).rejects.toMatchObject({ status: 401 })
      expect(onUnauthorized).toHaveBeenCalledTimes(1)

      // User signs in again locally before second response arrives (epoch 3)
      sessionToken = '3:alice:1'

      // Second delayed 401 arrives -> rejects, but must NOT invoke onUnauthorized
      resolvers[1](new Response(JSON.stringify({ detail: '未登录' }), { status: 401 }))
      await expect(downloadB).rejects.toMatchObject({ status: 401 })
      expect(onUnauthorized).toHaveBeenCalledTimes(1)

      // A new request issued under session 3 still triggers onUnauthorized on 401
      const downloadC = client.topicApi.fetchFileBlob('t-1', 'c.csv')
      resolvers[2](new Response(JSON.stringify({ detail: '未登录' }), { status: 401 }))
      await expect(downloadC).rejects.toMatchObject({ status: 401 })
      expect(onUnauthorized).toHaveBeenCalledTimes(2)
    } finally {
      fetchSpy.mockRestore()
    }
  })
})
