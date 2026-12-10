import { describe, expect, it } from 'vitest'
import { demoAdapter } from '../mockServer'
import { buildChartRenderModel } from '../../views/intelligence/chartSpec'

const request = async (method, url, options = {}) => {
  const response = await demoAdapter({
    method,
    url,
    baseURL: options.baseURL ?? '',
    params: options.params || {},
    data: options.data
  })
  return response.data
}

describe('demoAdapter intelligent query admin endpoints', () => {
  it('keeps the agent list focused on the default demo agent', async () => {
    await expect(request('get', '/api/v1/dataagent/agents')).resolves.toMatchObject({
      code: 200,
      data: [
        expect.objectContaining({
          agent_id: 'agent_default',
          name: '通用数据问答',
          is_default: true
        })
      ]
    })
  })

  it('serves agent detail dependencies without treating capabilities as an agent id', async () => {
    await expect(request('get', '/api/v1/dataagent/agents/agent_default')).resolves.toMatchObject({
      code: 200,
      data: expect.objectContaining({
        agent_id: 'agent_default',
        name: '通用数据问答'
      })
    })

    await expect(request('get', '/api/v1/dataagent/agents/capabilities')).resolves.toMatchObject({
      code: 200,
      data: expect.objectContaining({
        skills: [
          expect.objectContaining({
            folder: 'dataagent-nl2sql'
          })
        ]
      })
    })
  })

  it('isolates saved drafts from the published demo catalog', async () => {
    const created = (await request('post', '/api/v1/dataagent/agents', { data: { name: '草稿演示助手' } })).data
    expect(created.published_version).toBe(0)
    const published = (await request('get', '/api/v1/dataagent/agents')).data
    expect(published.some(agent => agent.agent_id === created.agent_id)).toBe(false)
    const saved = (await request('put', `/api/v1/dataagent/agents/${created.agent_id}`, { data: { expected_revision: 1, name: '更新后的草稿' } })).data
    expect(saved.revision).toBe(2)
    expect(saved.can_publish).toBe(true)
    expect((await request('get', '/api/v1/dataagent/agents/workbench')).data).toContainEqual(expect.objectContaining({ agent_id: created.agent_id, name: '更新后的草稿' }))
    expect((await request('get', '/api/v1/dataagent/agents/builtin-prompt')).data.content).toContain('DataAgent')
    await expect(request('post', `/api/v1/dataagent/agents/${created.agent_id}/publish`, { data: { expected_revision: 1 } })).rejects.toMatchObject({ response: { status: 409 } })
    const released = (await request('post', `/api/v1/dataagent/agents/${created.agent_id}/publish`, { data: { expected_revision: 2 } })).data
    expect(released).toMatchObject({ published_version: 1, can_publish: false, has_changes: false })
    expect((await request('get', '/api/v1/dataagent/agents')).data).toContainEqual(expect.objectContaining({ agent_id: created.agent_id, name: '更新后的草稿' }))
    await expect(request('post', `/api/v1/dataagent/agents/${created.agent_id}/publish`, { data: { expected_revision: 2 } })).rejects.toMatchObject({ response: { status: 409 } })
  })

  it('returns complete Skill document detail data for the detail editor', async () => {
    await expect(request('get', '/api/v1/dataagent/skills/documents/skill-doc-1')).resolves.toMatchObject({
      code: 200,
      data: expect.objectContaining({
        id: 'skill-doc-1',
        content_type: 'markdown',
        current_content: expect.stringContaining('dataagent-nl2sql'),
        versions: [
          expect.objectContaining({
            is_current: true,
            version_no: 1
          })
        ]
      })
    })
  })

  it('returns a visible demo model provider for model management', async () => {
    await expect(request('get', '/api/v1/nl2sql-admin/settings')).resolves.toMatchObject({
      code: 200,
      data: expect.objectContaining({
        provider_id: 'demo-provider',
        model: 'demo-nl2sql',
        providers: [
          expect.objectContaining({
            provider_id: 'demo-provider',
            display_name: 'Demo 模型',
            models: ['demo-nl2sql'],
            supported_models: ['demo-nl2sql']
          })
        ]
      })
    })
  })

  it('seeds demo topics covering running / error / suspended task statuses for the session list', async () => {
    const result = await request('get', '/api/v1/nl2sql/topics')
    const topics = result.data
    const byStatus = Object.fromEntries(topics.map((t) => [t.topic_id, t.current_task_status]))
    expect(byStatus['demo-topic-running']).toBe('running')
    expect(byStatus['demo-topic-error']).toBe('error')
    expect(byStatus['demo-topic-suspended']).toBe('suspended')
  })

  it('exposes the failed demo conversation with an error message for the chat error card', async () => {
    const result = await request('get', '/api/v1/nl2sql/topics/demo-topic-error/messages')
    const assistant = result.data.items.find((m) => m.sender_type === 'assistant')
    expect(assistant.status).toBe('error')
    expect(assistant.error?.message).toContain('SQL 执行失败')
  })

  it('ships a finished demo conversation with a renderable SQL table and chart', async () => {
    const result = await request('get', '/api/v1/nl2sql/topics/demo-topic-chart/messages')
    const assistant = result.data.items.find((m) => m.sender_type === 'assistant')
    expect(assistant.status).toBe('finished')

    const sqlBlock = assistant.blocks.find((b) => b.output?.kind === 'sql_execution')
    expect(sqlBlock.output.columns).toContain('success_rate')
    expect(sqlBlock.output.rows.length).toBeGreaterThan(0)

    const chartBlock = assistant.blocks.find((b) => b.output?.kind === 'chart_spec')
    // The real chart validator must accept the spec (no error) so it renders.
    const model = buildChartRenderModel(chartBlock.output)
    expect(model.errorText).toBeFalsy()
    expect(model.state).toBe('renderable')
    expect(model.spec.chart_type).toBe('line')
  })

  it('lists demo admin conversations and filters by source and keyword', async () => {
    const all = await request('get', '/api/v1/nl2sql-admin/topics', { params: { source: 'widget' } })
    expect(all.code).toBe(200)
    expect(all.data.total).toBe(4)
    expect(all.data.items[0]).toMatchObject({ source: 'widget' })

    const byKeyword = await request('get', '/api/v1/nl2sql-admin/topics', {
      params: { keyword: '转化率' }
    })
    expect(byKeyword.data.total).toBe(1)
    expect(byKeyword.data.items[0].topic_id).toBe('demo-widget-topic-1')
  })

  it('returns demo widget conversation messages and 404 for unknown topics', async () => {
    const messages = await request('get', '/api/v1/nl2sql-admin/topics/demo-widget-topic-1/messages')
    expect(messages.code).toBe(200)
    expect(messages.data.topic_id).toBe('demo-widget-topic-1')
    expect(messages.data.items).toHaveLength(4)
    expect(messages.data.items[0]).toMatchObject({ sender_type: 'user', topic_id: 'demo-widget-topic-1' })

    await expect(
      request('get', '/api/v1/nl2sql-admin/topics/unknown/messages')
    ).rejects.toMatchObject({ response: { status: 404 } })
  })

  it('lets the demo admin open their own conversations from the admin listing', async () => {
    const own = await request('get', '/api/v1/nl2sql-admin/topics', { params: { source: 'web' } })
    expect(own.data.items.map((t) => t.topic_id)).toContain('demo-topic-chart')
    expect(own.data.items[0]).toMatchObject({ source: 'web', can_continue: true })

    const detail = await request('get', '/api/v1/nl2sql-admin/topics/demo-topic-chart')
    expect(detail.data).toMatchObject({ topic_id: 'demo-topic-chart', can_continue: true })
    expect(detail.data.messages).toBeUndefined()

    const messages = await request('get', '/api/v1/nl2sql-admin/topics/demo-topic-chart/messages')
    expect(messages.data.items.map((m) => m.message_id)).toEqual(['demo-chart-user-1', 'demo-chart-assistant-1'])
  })

  it('reports the demo model in runtime config so the chat composer is enabled', async () => {
    const config = await request('get', '/api/v1/nl2sql/runtime-config')
    expect(config.data.providers[0]).toMatchObject({ provider_id: 'demo-provider', models: ['demo-nl2sql'] })
    expect(config.data.default_model).toBe('demo-nl2sql')
  })
})
