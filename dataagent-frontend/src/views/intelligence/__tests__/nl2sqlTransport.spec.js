import { describe, it, expect, vi } from 'vitest'
import { createNl2SqlTransport } from '../nl2sqlTransport'
import { createNl2SqlApiClient } from '@/api/nl2sql'
import { ConversationError, StreamInterrupted } from '../../../../packages/agent-conversation/src/transport/errors.js'

const TOPIC = 'topic-1'

const makeApi = (over = {}) => ({
  topicApi: {
    getTopicMessages: vi.fn(async () => ({ items: [], total: 0 })),
    getTopic: vi.fn(async () => ({ current_task_id: '', current_task_status: '' })),
    fileUrl: vi.fn((topicId, relPath) => `/api/v1/nl2sql/topics/${topicId}/files/${relPath}`),
    updateTopic: vi.fn(async () => ({})),
    updateMessageFeedback: vi.fn(async () => ({})),
    uploadFile: vi.fn(async (_topicId, file) => ({ rel_path: `uploads/${file.name}`, name: file.name, size: 7 })),
    fetchFileBlob: vi.fn(async () => new Blob(['x'])),
    ...over.topicApi
  },
  taskApi: {
    deliverMessage: vi.fn(async () => ({ task_id: 't-1' })),
    // The real client is callback-style and lives on taskApi, not eventApi.
    // Mocking the shape I wished for is how the previous version of this file
    // passed while calling a method that does not exist.
    streamSdkEvents: vi.fn(async () => {}),
    getTask: vi.fn(async () => ({ task_id: 't-1', task_status: 'finished' })),
    cancelTask: vi.fn(async () => ({ task_id: 't-1', task_status: 'suspended' })),
    submitPermissionDecision: vi.fn(async () => ({})),
    submitQuestionAnswer: vi.fn(async () => ({})),
    ...over.taskApi
  },
  eventApi: { recordEvents: vi.fn(async () => {}), ...over.eventApi },
  queryApi: { executeSql: vi.fn(async () => ({ columns: [], rows: [] })), ...over.queryApi }
})

const drain = async (stream) => {
  const out = []
  for await (const item of stream) out.push(item)
  return out
}

describe('history', () => {
  it('pages to exhaustion rather than truncating a long conversation', async () => {
    // Upstream defaults to 200 per page and caps at 500; a single request drops
    // everything past the first page without saying so.
    const pages = [
      { items: Array.from({ length: 500 }, (_, i) => ({ id: `a${i}` })), total: 1200 },
      { items: Array.from({ length: 500 }, (_, i) => ({ id: `b${i}` })), total: 1200 },
      { items: Array.from({ length: 200 }, (_, i) => ({ id: `c${i}` })), total: 1200 }
    ]
    const api = makeApi({
      topicApi: { getTopicMessages: vi.fn(async (_id, { page }) => pages[page - 1]) }
    })

    const { messages } = await createNl2SqlTransport(api, TOPIC).loadConversation()

    expect(messages).toHaveLength(1200)
    expect(api.topicApi.getTopicMessages).toHaveBeenCalledTimes(3)
  })

  it('stops when a page comes back empty', async () => {
    const api = makeApi({
      topicApi: { getTopicMessages: vi.fn(async () => ({ items: [], total: 99 })) }
    })

    const { messages } = await createNl2SqlTransport(api, TOPIC).loadConversation()

    expect(messages).toEqual([])
    expect(api.topicApi.getTopicMessages).toHaveBeenCalledTimes(1)
  })

  it('reports an in-flight task as the active run', async () => {
    const api = makeApi({
      topicApi: {
        getTopic: vi.fn(async () => ({ current_task_id: 't-9', current_task_status: 'running' }))
      }
    })

    const { run } = await createNl2SqlTransport(api, TOPIC).loadConversation()

    expect(run).toMatchObject({ taskId: 't-9', status: 'running' })
  })
})

describe('status translation', () => {
  it('turns a cancelled task into the SDK vocabulary', async () => {
    // DataAgent says `suspended`; the SDK says `cancelled`. Leaving the raw
    // value through would make the client wait forever on a status it has no
    // terminal rule for.
    const run = await createNl2SqlTransport(makeApi(), TOPIC).cancelRun({ taskId: 't-1' })

    expect(run.status).toBe('cancelled')
  })

  it('treats a freshly delivered task as queued', async () => {
    const run = await createNl2SqlTransport(makeApi(), TOPIC).sendMessage({ content: 'hi' })

    expect(run).toMatchObject({ taskId: 't-1', status: 'queued' })
  })

  it('carries the metadata the host attached', async () => {
    const run = await createNl2SqlTransport(makeApi(), TOPIC)
      .sendMessage({ content: 'hi', metadata: { mode: 'model' } })

    expect(run.metadata).toEqual({ mode: 'model' })
  })

  it('delivers the SDK settings and attachment references in the real client shape', async () => {
    const api = makeApi()
    const transport = createNl2SqlTransport(api, TOPIC, {
      getAgentId: () => 'agent_example'
    })

    await transport.sendMessage({
      content: '分析订单',
      attachments: [
        { name: '订单.csv', relPath: 'uploads/orders.csv', size: 2048 }
      ],
      settings: {
        provider_id: 'openai',
        model: 'gpt-4o',
        permission_mode: 'acceptEdits'
      }
    })

    expect(api.taskApi.deliverMessage).toHaveBeenCalledWith({
      topic_id: TOPIC,
      content: '分析订单\n\n[附件] 用户上传了以下文件（位于当前工作区，可直接读取）：\n- uploads/orders.csv',
      provider_id: 'openai',
      model: 'gpt-4o',
      agent_id: 'agent_example',
      permission_mode: 'acceptEdits',
      debug: false
    })
  })

  it('uses the established attachment-only prompt when no text was entered', async () => {
    const api = makeApi()

    await createNl2SqlTransport(api, TOPIC).sendMessage({
      content: '',
      attachments: [{ name: '订单.csv', relPath: 'uploads/orders.csv' }],
      settings: {}
    })

    expect(api.taskApi.deliverMessage.mock.calls[0][0].content).toBe(
      '请分析我上传的文件。\n\n[附件] 用户上传了以下文件（位于当前工作区，可直接读取）：\n- uploads/orders.csv'
    )
  })
})

describe('the event stream', () => {
  it('synthesises a terminal item once the task is genuinely done', async () => {
    const finishedAt = '2026-11-27T09:05:00Z'
    const api = makeApi({
      taskApi: {
        getTask: async () => ({ task_id: 't-1', task_status: 'finished', finished_at: finishedAt }),
        streamSdkEvents: async (_taskId, { onRecord }) => {
          onRecord({ seq_id: 1, kind: 'text' })
          onRecord({ seq_id: 2, kind: 'text' })
        },
      },
    })

    const items = await drain(
      createNl2SqlTransport(api, TOPIC).streamEvents({ taskId: 't-1', afterId: 0 })
    )

    expect(items.map((i) => i.type)).toEqual(['event', 'event', 'terminal'])
    expect(items[2].run).toMatchObject({ status: 'finished', finishedAt })
  })

  it('treats an early upstream EOF as an interruption, not a completion', async () => {
    // This is the whole reason the adapter checks status after EOF. The byte
    // stream looks identical whether the run finished or the connection died;
    // calling the second case "finished" would have the host refresh its data
    // while the agent is still working.
    const api = makeApi({
      taskApi: {
        streamSdkEvents: async (_taskId, { onRecord }) => onRecord({ seq_id: 1 }),
        getTask: vi.fn(async () => ({ task_id: 't-1', task_status: 'running' })),
      },
    })

    await expect(
      drain(createNl2SqlTransport(api, TOPIC).streamEvents({ taskId: 't-1', afterId: 0 }))
    ).rejects.toBeInstanceOf(StreamInterrupted)
  })

  it('maps an errored task to a failed terminal item', async () => {
    const api = makeApi({
      taskApi: { getTask: vi.fn(async () => ({ task_id: 't-1', task_status: 'error' })) }
    })

    const items = await drain(
      createNl2SqlTransport(api, TOPIC).streamEvents({ taskId: 't-1', afterId: 0 })
    )

    expect(items.at(-1)).toMatchObject({ type: 'terminal', run: { status: 'failed' } })
  })

  it('stays quiet when the caller aborts', async () => {
    const controller = new AbortController()
    controller.abort()
    const api = makeApi()

    const items = await drain(
      createNl2SqlTransport(api, TOPIC).streamEvents({
        taskId: 't-1', afterId: 0, signal: controller.signal
      })
    )

    expect(items).toEqual([])
    expect(api.taskApi.getTask).not.toHaveBeenCalled()
  })
})


describe('interactions', () => {
  it('routes a permission reply to the permission endpoint', async () => {
    const api = makeApi()

    await createNl2SqlTransport(api, TOPIC).submitInteraction({
      taskId: 't-1', kind: 'permission', requestId: 'r-1', payload: { decision: 'allow' }
    })

    expect(api.taskApi.submitPermissionDecision).toHaveBeenCalledWith('t-1', 'r-1', 'allow', '')
    expect(api.taskApi.submitQuestionAnswer).not.toHaveBeenCalled()
  })

  it('forwards remember and note on a permission reply', async () => {
    const api = makeApi()

    await createNl2SqlTransport(api, TOPIC).submitInteraction({
      taskId: 't-1', kind: 'permission', requestId: 'r-1', payload: { decision: 'allow', remember: 'session' }
    })
    expect(api.taskApi.submitPermissionDecision).toHaveBeenCalledWith('t-1', 'r-1', 'allow', '', 'session')

    await createNl2SqlTransport(api, TOPIC).submitInteraction({
      taskId: 't-1', kind: 'permission', requestId: 'r-2', payload: { decision: 'deny', note: '不要改表' }
    })
    expect(api.taskApi.submitPermissionDecision).toHaveBeenCalledWith('t-1', 'r-2', 'deny', '不要改表')
  })

  it('routes a question reply to the question endpoint', async () => {
    const api = makeApi()

    await createNl2SqlTransport(api, TOPIC).submitInteraction({
      taskId: 't-1', kind: 'question', requestId: 'r-2', payload: { answers: ['a'] }
    })

    expect(api.taskApi.submitQuestionAnswer).toHaveBeenCalledWith('t-1', 'r-2', ['a'])
  })
})

describe('it talks to the client that actually exists', () => {


  it('carries the fields a reloaded conversation needs', async () => {
    // Each of these was dropped on the way through, and each loss is only
    // visible after a reload: no error card on a failed run, no rating
    // highlight, and a running turn that replays from the beginning.
    const api = makeApi({
      topicApi: {
        getTopicMessages: vi.fn(async () => ({
          items: [{
            message_id: 'a1',
            sender_type: 'assistant',
            content: '',
            status: 'failed',
            error: { message: '模型调用超时' },
            feedback: 'like',
            created_at: '2026-11-27T09:00:00Z',
            finished_at: '2026-11-27T09:05:00Z',
            resume_after_seq: 12,
            task_id: 'task-1',
            attachments: [{ name: '明细.csv', rel_path: 'output/rows.csv', size: 2048 }],
          }],
          total: 1,
        })),
      },
    })

    const { messages } = await createNl2SqlTransport(api, TOPIC).loadConversation()

    expect(messages[0]).toMatchObject({
      status: 'failed',
      feedback: 'like',
      createdAt: '2026-11-27T09:00:00Z',
      finishedAt: '2026-11-27T09:05:00Z',
      resumeAfterSeq: 12,
    })
    expect(messages[0].error).toEqual({ message: '模型调用超时' })
    expect(messages[0].attachments[0]).toMatchObject({ relPath: 'output/rows.csv', size: 2048 })
  })

  it('uploads through the topic files endpoint and returns workspace references', async () => {
    const api = makeApi()
    const transport = createNl2SqlTransport(api, TOPIC)

    const uploaded = await transport.uploadFiles([new File(['x'], '订单.csv', { type: 'text/csv' })])

    expect(api.topicApi.uploadFile).toHaveBeenCalledWith(TOPIC, expect.any(File))
    expect(uploaded).toEqual([
      { name: '订单.csv', relPath: 'uploads/订单.csv', mediaType: 'text/csv', size: 7 },
    ])
  })

  it('reads a file through fetch so the runtime headers apply', async () => {
    // A bare URL cannot carry the Widget headers, which is why
    // the chat surfaces already download via Blob rather than an <a href>.
    const api = makeApi()
    const transport = createNl2SqlTransport(api, TOPIC)

    const blob = await transport.readFile('output/report.html')

    expect(api.topicApi.fetchFileBlob).toHaveBeenCalledWith(TOPIC, 'output/report.html')
    expect(blob).toBeInstanceOf(Blob)
  })
})

describe('mixed snapshot reconciliation and HTTP error mapping', () => {
  it('resumes an active assistant message even when topic current_task_status lagged behind', async () => {
    const api = makeApi({
      topicApi: {
        getTopicMessages: vi.fn(async () => ({
          items: [
            { message_id: 'u1', sender_type: 'user', content: '问题' },
            { message_id: 'a1', sender_type: 'assistant', task_id: 'task-live', status: 'running', resume_after_seq: 9 },
          ],
          total: 2,
        })),
        getTopic: vi.fn(async () => ({ current_task_id: '', current_task_status: '' })),
      }
    })

    const { run } = await createNl2SqlTransport(api, TOPIC).loadConversation()
    expect(run).toMatchObject({ taskId: 'task-live', status: 'running' })
  })

  it('does not treat a stale running topic as active when the matched assistant message is already terminal', async () => {
    const api = makeApi({
      topicApi: {
        getTopicMessages: vi.fn(async () => ({
          items: [
            { message_id: 'u1', sender_type: 'user', content: '问题' },
            { message_id: 'a1', sender_type: 'assistant', task_id: 'task-done', status: 'success', finished_at: '2026-12-08T10:00:00Z' },
          ],
          total: 2,
        })),
        getTopic: vi.fn(async () => ({ current_task_id: 'task-done', current_task_status: 'running' })),
      }
    })

    const { run } = await createNl2SqlTransport(api, TOPIC).loadConversation()
    expect(run).toMatchObject({ taskId: 'task-done', status: 'finished' })
  })

  it('keeps a newer active topic header run instead of overriding it with an older active assistant message', async () => {
    const api = makeApi({
      topicApi: {
        getTopicMessages: vi.fn(async () => ({
          items: [
            { message_id: 'u1', sender_type: 'user', content: '问题 A' },
            { message_id: 'a1', sender_type: 'assistant', task_id: 'task-a', status: 'running', resume_after_seq: 4 },
          ],
          total: 2,
        })),
        getTopic: vi.fn(async () => ({ current_task_id: 'task-b', current_task_status: 'running' })),
      }
    })

    const { run } = await createNl2SqlTransport(api, TOPIC).loadConversation()
    expect(run).toMatchObject({ taskId: 'task-b', status: 'running' })
  })

  it('keeps a newer terminal topic header when its task is not in loaded messages instead of resuming an older active row', async () => {
    const api = makeApi({
      topicApi: {
        getTopicMessages: vi.fn(async () => ({
          items: [
            { message_id: 'u1', sender_type: 'user', content: '问题 A' },
            { message_id: 'a1', sender_type: 'assistant', task_id: 'task-a', status: 'waiting_permission', resume_after_seq: 4 },
          ],
          total: 2,
        })),
        getTopic: vi.fn(async () => ({ current_task_id: 'task-b', current_task_status: 'finished' })),
      }
    })

    const { run } = await createNl2SqlTransport(api, TOPIC).loadConversation()
    expect(run).toMatchObject({ taskId: 'task-b', status: 'finished' })
  })

  it('does not revive a task when the topic header is already cancelled for the same task id', async () => {
    const api = makeApi({
      topicApi: {
        getTopicMessages: vi.fn(async () => ({
          items: [
            { message_id: 'u1', sender_type: 'user', content: '问题 A' },
            { message_id: 'a1', sender_type: 'assistant', task_id: 'task-a', status: 'waiting' },
          ],
          total: 2,
        })),
        getTopic: vi.fn(async () => ({ current_task_id: 'task-a', current_task_status: 'suspended' })),
      }
    })

    const { run } = await createNl2SqlTransport(api, TOPIC).loadConversation()
    expect(run).toMatchObject({ taskId: 'task-a', status: 'cancelled' })
  })

  it('resumes a newer active assistant row when the topic header still points to an older task present in loaded messages', async () => {
    const api = makeApi({
      topicApi: {
        getTopicMessages: vi.fn(async () => ({
          items: [
            { message_id: 'u1', sender_type: 'user', content: '问题 A' },
            { message_id: 'a1', sender_type: 'assistant', task_id: 'task-a', status: 'success' },
            { message_id: 'u2', sender_type: 'user', content: '问题 B' },
            { message_id: 'a2', sender_type: 'assistant', task_id: 'task-b', status: 'running', resume_after_seq: 2 },
          ],
          total: 4,
        })),
        getTopic: vi.fn(async () => ({ current_task_id: 'task-a', current_task_status: 'finished' })),
      }
    })

    const { run } = await createNl2SqlTransport(api, TOPIC).loadConversation()
    expect(run).toMatchObject({ taskId: 'task-b', status: 'running' })
  })

  it('preserves HTTP 409 status from axios-shaped deliverMessage errors for SDK queue retries', async () => {
    const axios409 = Object.assign(new Error('busy'), { response: { status: 409 } })
    const api = makeApi({
      taskApi: { deliverMessage: vi.fn(async () => { throw axios409 }) }
    })

    await expect(createNl2SqlTransport(api, TOPIC).sendMessage({ content: 'queued' }))
      .rejects.toMatchObject({ status: 409 })
  })

  it('maps SSE 401 failures to ConversationError instead of StreamInterrupted', async () => {
    const err401 = Object.assign(new Error('Unauthorized'), { status: 401 })
    const api = makeApi({
      taskApi: { streamSdkEvents: vi.fn(async () => { throw err401 }) }
    })

    const stream = createNl2SqlTransport(api, TOPIC).streamEvents({ taskId: 't-1', afterId: 0 })
    await expect(drain(stream)).rejects.toBeInstanceOf(ConversationError)
    await expect(drain(createNl2SqlTransport(api, TOPIC).streamEvents({ taskId: 't-1', afterId: 0 })))
      .rejects.not.toBeInstanceOf(StreamInterrupted)
  })

  it('forwards fetch 401 responses from SSE and file blob endpoints to onUnauthorized', async () => {
    const onUnauthorized = vi.fn()
    const origFetch = globalThis.fetch
    globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ detail: '请先登录' }), { status: 401 }))
    try {
      const client = createNl2SqlApiClient({ baseURL: '', onUnauthorized })
      await expect(client.topicApi.fetchFileBlob('t-1', 'a.csv')).rejects.toMatchObject({ status: 401 })
      await expect(client.topicApi.fetchFileText('t-1', 'a.csv')).rejects.toMatchObject({ status: 401 })
      await expect(client.taskApi.streamSdkEvents('task-1')).rejects.toMatchObject({ status: 401 })
      expect(onUnauthorized).toHaveBeenCalledTimes(3)
    } finally {
      globalThis.fetch = origFetch
    }
  })

  it('forwards target_agent_id and quoted_topic_id, hydrates quotedTopicId, and keeps waiting_child active', async () => {
    const api = makeApi({
      topicApi: {
        getTopicMessages: vi.fn(async () => ({
          items: [
            { message_id: 'u1', sender_type: 'user', content: '按品类拆', quoted_topic_id: 'child-1' },
            { message_id: 'a1', sender_type: 'assistant', task_id: 't-parent', status: 'waiting_child', resume_after_seq: 3 },
          ],
          total: 2,
        })),
        getTopic: vi.fn(async () => ({ current_task_id: 't-parent', current_task_status: 'waiting_child' })),
      },
      taskApi: {
        deliverMessage: vi.fn(async () => ({ task_id: 't-new', task_status: 'waiting' })),
        streamSdkEvents: vi.fn(async () => {}),
        getTask: vi.fn(async () => ({ task_id: 't-parent', task_status: 'waiting_child' })),
      },
    })
    const transport = createNl2SqlTransport(api, TOPIC, { getAgentId: () => 'agent_default' })
    const loaded = await transport.loadConversation()
    expect(loaded.messages[0].quotedTopicId).toBe('child-1')
    expect(loaded.run).toMatchObject({ taskId: 't-parent', status: 'waiting_child' })

    // Stream ending while task is still waiting_child must interrupt & reconnect, not finish
    await expect(drain(transport.streamEvents({ taskId: 't-parent', afterId: 3 }))).rejects.toBeInstanceOf(StreamInterrupted)

    await transport.sendMessage({ content: '11 月成本', targetAgentId: 'agent_finance' })
    expect(api.taskApi.deliverMessage).toHaveBeenCalledWith(expect.objectContaining({
      topic_id: TOPIC,
      content: '11 月成本',
      target_agent_id: 'agent_finance',
    }))

    await transport.sendMessage({ content: '按品类拆', quotedTopicId: 'child-1' })
    expect(api.taskApi.deliverMessage).toHaveBeenLastCalledWith(expect.objectContaining({
      topic_id: TOPIC,
      content: '按品类拆',
      quoted_topic_id: 'child-1',
    }))
  })
})
