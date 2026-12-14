import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { KNOWLEDGE_ROOT, describeToolAction, iconKindFromName } from '../core/toolPresentation.js'
import { createBlockPresentation } from '../core/blockPresentation.js'
import { normalizeConversationMessage } from '../core/message.js'
import ToolOutput from '../ui/ToolOutput.vue'
import PermissionCard from '../ui/PermissionCard.vue'
import MessageItem from '../ui/MessageItem.vue'

const act = (name, input = {}) => describeToolAction({ name, input })

describe('describeToolAction', () => {
  it('gives the runtime built-in tools fixed labels by exact name', () => {
    expect(act('bash', { command: 'ls' })).toMatchObject({ kind: 'shell', iconKind: 'shell', label: '执行命令', detail: 'ls' })
    expect(act('read', { path: 'a.md' })).toMatchObject({ kind: 'read', iconKind: 'read', label: '读取文件' })
    expect(act('write', { path: 'a.md' }).kind).toBe('edit')
    expect(act('edit', { path: 'a.md' }).kind).toBe('edit')
    expect(act('ls', { path: '.' }).kind).toBe('list')
    expect(act('grep', { pattern: 'x' }).kind).toBe('search')
    expect(act('find', { pattern: '*.md' })).toMatchObject({ kind: 'search', label: '搜索文件' })
    expect(act('Glob', { pattern: '*.md' }).kind).toBe('search')
    expect(act('Bash', { command: 'pwd' }).kind).toBe('shell')
  })

  it('classifies knowledge read/search by strict KNOWLEDGE_ROOT path boundary without leaking hash paths', () => {
    const hashPath = `${KNOWLEDGE_ROOT}/8f4e2a1b9c0d.md`
    expect(act('read', { path: hashPath })).toMatchObject({
      kind: 'knowledge_read',
      iconKind: 'knowledge',
      label: '查阅知识',
      detail: '',
      isTrace: true
    })

    // With and without trailing slash
    expect(act('grep', { path: KNOWLEDGE_ROOT, pattern: '退款 口径' })).toMatchObject({
      kind: 'knowledge_search',
      iconKind: 'knowledge',
      label: '搜索知识',
      detail: '退款 口径',
      isTrace: true
    })
    expect(act('grep', { path: `${KNOWLEDGE_ROOT}/`, pattern: 'GMV' })).toMatchObject({
      kind: 'knowledge_search',
      iconKind: 'knowledge',
      label: '搜索知识',
      detail: 'GMV'
    })
    expect(act('find', { directory: `${KNOWLEDGE_ROOT}/`, pattern: '*.md' })).toMatchObject({
      kind: 'knowledge_search',
      iconKind: 'knowledge',
      label: '搜索知识',
      detail: '*.md'
    })
    // Never leaks hash path into detail
    expect(act('grep', { path: hashPath }).detail).toBe('')

    // Similar prefix directories and path traversal must NOT match
    expect(act('read', { path: `${KNOWLEDGE_ROOT}_other/a.md` })).toMatchObject({ kind: 'read', iconKind: 'read', label: '读取文件' })
    expect(act('grep', { path: `${KNOWLEDGE_ROOT}2`, pattern: 'x' })).toMatchObject({ kind: 'search', iconKind: 'search', label: '搜索文件' })
    expect(act('read', { path: `${KNOWLEDGE_ROOT}/../other/a.md` })).toMatchObject({ kind: 'read', iconKind: 'read', label: '读取文件' })

    // Normal file reads and bash commands are unaffected
    expect(act('read', { path: '/workspace/report.md' })).toMatchObject({ kind: 'read', iconKind: 'read', detail: '/workspace/report.md' })
    expect(act('bash', { command: `rg 退款 ${KNOWLEDGE_ROOT}` })).toMatchObject({ kind: 'shell', iconKind: 'shell', label: '执行命令' })
  })

  // Real MCP tool names from local sessions; Pi registers them without an mcp__ prefix.
  it('labels other tools by their own name and picks the icon from action words', () => {
    const cases = [
      ['odw_search_tables', 'search'],
      ['search_ontology', 'search'],
      ['odw_query_readonly', 'sql'],
      ['get_ontology', 'read'],
      ['odw_get_table_ddl', 'read'],
      ['odw_export_metadata', 'download'],
      ['odw_resolve_datasource', 'tool'],
      ['smoke_read_large', 'read'],
      ['smoke_write_record', 'edit'],
      ['generate_image', 'chart']
    ]
    for (const [name, icon] of cases) {
      const action = act(name)
      expect(action.kind, name).toBe('tool')
      expect(action.iconKind, name).toBe(icon)
      expect(action.label, name).toBe(`执行工具：${name}`)
    }
  })

  it('shows mcp__server__tool names as MCP · server / tool', () => {
    expect(act('mcp__github__search_code')).toMatchObject({ kind: 'tool', iconKind: 'search', label: 'MCP · github / search_code' })
  })

  it('gives AskUserQuestion and ExitPlanMode their own label and icon', () => {
    expect(act('AskUserQuestion', { questions: [] })).toMatchObject({ kind: 'tool', iconKind: 'question', label: '向用户提问' })
    expect(act('ExitPlanMode', { plan: 'x' })).toMatchObject({ kind: 'tool', iconKind: 'plan', label: '提交计划' })
  })

  it('does not infer a file trace from input shape', () => {
    expect(act('custom_tool', { command: 'rm -rf /' }).kind).toBe('tool')
    expect(act('custom_tool', { path: 'a', pattern: 'b' }).kind).toBe('tool')
  })

  it('reads legacy generic Tool records from their input', () => {
    expect(act('Tool', { skill: 'business-domain-assistant' })).toMatchObject({ kind: 'skill', iconKind: 'skill' })
    expect(act('Tool', { command: 'python run.py' }).kind).toBe('shell')
    expect(act('odw_skill_like', { skill: 'x' }).kind).toBe('tool')
  })
})

describe('ToolOutput knowledge presentation', () => {
  it('renders book icon, Chinese summary/status without hash filename, and expands after output arrives', async () => {
    const hashFile = `${KNOWLEDGE_ROOT}/deadbeef1234.md`

    // Running knowledge_read without output: static (not expandable)
    const pendingRead = mount(ToolOutput, {
      props: {
        tool: {
          id: 't1',
          name: 'read',
          input: { path: hashFile },
          status: 'streaming',
          _callComplete: true,
          _runtimeStarted: true
        }
      }
    })
    expect(pendingRead.find('.shell-trace-summary-text').text()).toBe('查阅知识')
    expect(pendingRead.find('.shell-trace-summary-status').text()).toBe('正在查阅')
    expect(pendingRead.text()).not.toContain('deadbeef1234')
    expect(pendingRead.find('button.shell-trace-summary').exists()).toBe(false)
    // Book icon uses 2 paths starting with M2 3h6... and M22 3h-6...
    const paths = pendingRead.findAll('.shell-trace-icon path').map(p => p.attributes('d'))
    expect(paths).toHaveLength(2)
    expect(paths[0]).toContain('M2 3h6')
    pendingRead.unmount()

    // Completed knowledge_read with output: expandable, shows markdown content inside panel
    const doneRead = mount(ToolOutput, {
      props: {
        tool: {
          id: 't2',
          name: 'read',
          input: { path: hashFile },
          output: '# 销售额口径\n适用场景：统计销售额\n\n不含退款订单。',
          status: 'success',
          _callComplete: true,
          _runtimeStarted: true
        }
      }
    })
    expect(doneRead.find('.shell-trace-summary-text').text()).toBe('查阅知识')
    expect(doneRead.find('.shell-trace-summary-status').text()).toBe('已查阅')
    expect(doneRead.text()).not.toContain('deadbeef1234')
    const toggleBtn = doneRead.find('button.shell-trace-summary')
    expect(toggleBtn.exists()).toBe(true)
    await toggleBtn.trigger('click')
    expect(doneRead.text()).toContain('销售额口径')
    expect(doneRead.text()).toContain('不含退款订单')
    expect(doneRead.text()).not.toContain('deadbeef1234')
    doneRead.unmount()

    // Completed knowledge_search: shows search keyword in summary and status 已搜索
    const doneSearch = mount(ToolOutput, {
      props: {
        tool: {
          id: 't3',
          name: 'grep',
          input: { path: `${KNOWLEDGE_ROOT}/`, pattern: '退款' },
          output: 'match line',
          status: 'success',
          _callComplete: true,
          _runtimeStarted: true
        }
      }
    })
    expect(doneSearch.find('.shell-trace-summary-text').text()).toBe('搜索知识：退款')
    expect(doneSearch.find('.shell-trace-summary-status').text()).toBe('已搜索')
    expect(doneSearch.text()).not.toContain('_knowledge_memory')
    doneSearch.unmount()
  })
})

describe('iconKindFromName', () => {
  it('splits snake_case, kebab-case and camelCase into words', () => {
    expect(iconKindFromName('listTables')).toBe('list')
    expect(iconKindFromName('run-sql')).toBe('sql')
    expect(iconKindFromName('readonly')).toBe('tool')
  })
})

describe('MCP tool display, arguments panel, permission card, and card tool hiding', () => {
  const mountTool = (tool) => mount(ToolOutput, {
    props: { tool: { id: 't', status: 'success', _callComplete: true, _runtimeStarted: true, output: 'ok', ...tool } }
  })

  it('shows MCP · server / title or tool in ToolOutput even with description or structured output', () => {
    const cases = [
      [{ name: 'mcp__odw_portal__query_table', tool_title: '查询表数据', input: { sql: 'select 1' } }, '.shell-trace-summary-text', 'MCP · odw_portal / 查询表数据'],
      [{ name: 'mcp__odw_portal__query_table', input: { sql: 'select 1' } }, '.shell-trace-summary-text', 'MCP · odw_portal / query_table'],
      [{ name: 'mcp__odw_portal__query_table', input: { description: '拉取昨日订单', sql: 'select 1' } }, '.shell-trace-summary-text', 'MCP · odw_portal / query_table：拉取昨日订单'],
      [{ name: 'mcp__odw_portal__query_table', input: { sql: 'select 1' }, output: { kind: 'sql_execution', tool_label: '自定义查询', sql: 'select 1', columns: ['c'], rows: [{ c: 1 }] } }, '.tool-output-label', 'MCP · odw_portal / query_table'],
      [{ name: 'bash', input: { command: 'ls -la' }, output: 'a.txt' }, '.shell-trace-summary-text', '执行命令：ls -la'],
      [{ name: 'read', input: { path: '/workspace/a.md' }, output: 'hello' }, '.shell-trace-summary-text', '读取文件：/workspace/a.md'],
    ]
    for (const [tool, selector, expected] of cases) {
      const w = mountTool(tool)
      expect(w.find(selector).text()).toBe(expected)
      expect(w.text()).not.toContain('srv_odw_portal')
      w.unmount()
    }
  })

  it('shows formatted JSON arguments before output for generic/MCP tools, collapses past 12 lines, copies full JSON, and skips empty/bash', async () => {
    const writeText = vi.fn(async () => {})
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })

    // 1. Standard MCP call: args rendered before output
    const mcpCall = mountTool({ name: 'mcp__odw_portal__query_table', input: { sql: 'select 1', database: 'dw' }, output: 'result-row-1' })
    await mcpCall.find('button.shell-trace-summary').trigger('click')
    const argsEl = mcpCall.find('.tool-args-block')
    const outEl = mcpCall.find('.shell-trace-output')
    expect(argsEl.text()).toContain('"sql": "select 1"')
    expect(argsEl.text()).toContain('"database": "dw"')
    expect(argsEl.element.compareDocumentPosition(outEl.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    mcpCall.unmount()

    // 2. 40-line JSON args: previews first 12 lines, expands all, copy copies full 40 lines
    const bigInput = Object.fromEntries(Array.from({ length: 38 }, (_, i) => [`field_${i + 1}`, `val_${i + 1}`]))
    const fullJson = JSON.stringify(bigInput, null, 2)
    expect(fullJson.split('\n')).toHaveLength(40)
    const longCall = mountTool({ name: 'mcp__odw_portal__query_table', input: bigInput })
    await longCall.find('button.shell-trace-summary').trigger('click')
    expect(longCall.find('.tool-args-code code').text().split('\n')).toHaveLength(12)
    const expandBtn = longCall.find('.tool-args-block .tool-markdown-toggle')
    expect(expandBtn.text()).toBe('展开全部')
    await longCall.find('.tool-args-copy').trigger('click')
    expect(writeText).toHaveBeenCalledWith(fullJson)
    await expandBtn.trigger('click')
    expect(longCall.find('.tool-args-code code').text().split('\n')).toHaveLength(40)
    longCall.unmount()

    // 3. Empty {} input: no args block
    const emptyCall = mountTool({ name: 'mcp__odw_portal__list_tables', input: {}, output: 't1, t2' })
    await emptyCall.find('button.shell-trace-summary').trigger('click')
    expect(emptyCall.find('.tool-args-block').exists()).toBe(false)
    expect(emptyCall.find('.shell-trace-output').text()).toContain('t1, t2')
    emptyCall.unmount()

    // 4. Built-in bash: only $ command and output, no args block
    const bashCall = mountTool({ name: 'bash', input: { command: 'echo hello' }, output: 'hello' })
    await bashCall.find('button.shell-trace-summary').trigger('click')
    expect(bashCall.find('.tool-args-block').exists()).toBe(false)
    expect(bashCall.find('.shell-trace-command').text()).toBe('$ echo hello')
    expect(bashCall.find('.shell-trace-output').text()).toBe('hello')
    bashCall.unmount()
  })

  it('shows MCP service name and tool/title in PermissionCard', () => {
    const plain = mount(PermissionCard, {
      props: { block: { requestId: 'r1', tool_name: 'mcp__odw_portal__create_task', summary: 'mcp__odw_portal__create_task', payload_preview: { arguments: { name: 't1' } } } }
    })
    expect(plain.text()).toContain('odw_portal')
    expect(plain.text()).toContain('create_task')
    expect(plain.text()).not.toContain('srv_odw_portal')
    expect(plain.find('.v2-perm-summary').exists()).toBe(false)
    plain.unmount()

    const titled = mount(PermissionCard, {
      props: { block: { requestId: 'r2', tool_name: 'mcp__odw_portal__create_task', tool_title: '创建任务', summary: '创建任务', payload_preview: { arguments: { name: 't1' } } } }
    })
    expect(titled.text()).toContain('odw_portal')
    expect(titled.text()).toContain('创建任务')
    expect(titled.text()).toContain('create_task')
    titled.unmount()
  })

  it('only hides exact AskUserQuestion and ExitPlanMode in MessageItem, keeping mcp__s__AskUserQuestion visible', () => {
    const message = normalizeConversationMessage({
      id: 'msg-1',
      role: 'assistant',
      status: 'streaming',
      blocks: [
        { type: 'tool_use', tool_id: 'c1', tool_name: 'AskUserQuestion', input: { questions: [] }, output: null },
        { type: 'tool_use', tool_id: 'c2', tool_name: 'ExitPlanMode', input: { plan: 'p' }, output: null },
        { type: 'tool_use', tool_id: 'c3', tool_name: 'mcp__s__AskUserQuestion', input: { q: 'hi' }, output: 'ok' }
      ]
    })
    const wrapper = mount(MessageItem, { props: { message, presentation: createBlockPresentation() } })
    const outputs = wrapper.findAllComponents(ToolOutput)
    expect(outputs).toHaveLength(1)
    expect(outputs[0].find('.shell-trace-summary-text').text()).toBe('MCP · s / AskUserQuestion')
    wrapper.unmount()
  })

  it('auto-expands failed tool steps while keeping successful ones closed, and lets the user collapse failed steps', async () => {
    const message = normalizeConversationMessage({
      id: 'msg-err',
      role: 'assistant',
      status: 'failed',
      blocks: [
        { type: 'tool_use', tool_id: 'ok-1', tool_name: 'bash', input: { command: 'ls' }, output: 'a.csv', is_error: false },
        { type: 'tool_use', tool_id: 'err-1', tool_name: 'bash', input: { command: 'cat missing.csv' }, output: 'No such file', is_error: true },
      ],
    })
    const wrapper = mount(MessageItem, { props: { message, presentation: createBlockPresentation() } })
    const outputs = wrapper.findAllComponents(ToolOutput)
    expect(outputs).toHaveLength(2)

    // Successful step stays collapsed
    expect(outputs[0].find('button.shell-trace-summary').attributes('aria-expanded')).toBe('false')
    expect(outputs[0].find('.shell-trace-panel').exists()).toBe(false)

    // Failed step starts expanded with error output visible
    expect(outputs[1].find('button.shell-trace-summary').attributes('aria-expanded')).toBe('true')
    expect(outputs[1].find('.shell-trace-panel').exists()).toBe(true)
    expect(outputs[1].find('.shell-trace-panel').text()).toContain('No such file')

    // User can still collapse the failed step
    await outputs[1].find('button.shell-trace-summary').trigger('click')
    expect(outputs[1].find('button.shell-trace-summary').attributes('aria-expanded')).toBe('false')
    expect(outputs[1].find('.shell-trace-panel').exists()).toBe(false)
    wrapper.unmount()

    // Live tool call that transitions from streaming -> failed auto-expands
    const live = mount(ToolOutput, {
      props: {
        tool: { id: 'live-1', name: 'bash', input: { command: 'run.sh' }, status: 'streaming', _callComplete: true, _runtimeStarted: false },
      },
    })
    expect(live.find('.shell-trace-panel').exists()).toBe(false)
    await live.setProps({
      tool: { id: 'live-1', name: 'bash', input: { command: 'run.sh' }, output: 'exit code 1', status: 'failed', _callComplete: true, _runtimeStarted: true },
    })
    expect(live.find('.shell-trace-panel').exists()).toBe(true)
    expect(live.find('.shell-trace-panel').text()).toContain('exit code 1')
    await live.find('button.shell-trace-summary').trigger('click')
    expect(live.find('.shell-trace-panel').exists()).toBe(false)
    live.unmount()
  })
})
