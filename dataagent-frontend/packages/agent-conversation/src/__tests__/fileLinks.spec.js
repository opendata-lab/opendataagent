import { describe, it, expect, vi, beforeAll } from 'vitest'
import { nextTick } from 'vue'
import { defineAgentConversation, DEFAULT_TAG } from '../element.js'

beforeAll(() => {
  defineAgentConversation()
})

const settle = async (ticks = 12) => {
  for (let i = 0; i < ticks; i += 1) await Promise.resolve()
  await nextTick()
}

const mountWith = async (content, attachments = []) => {
  const el = document.createElement(DEFAULT_TAG)
  Object.assign(el, {
    endpoint: '/conv/a',
    transportFactory: () => ({
      loadConversation: vi.fn(async () => ({
        messages: [{ id: 'a-1', role: 'assistant', content, attachments }],
        run: null
      })),
      sendMessage: vi.fn(async () => ({ taskId: 't-1', status: 'running', detail: '' })),
      cancelRun: vi.fn(async () => ({ taskId: 't-1', status: 'cancelled', detail: '' })),
      submitInteraction: vi.fn(async () => {}),
      fileUrl: (relPath) => `/api/topics/t-1/files/${relPath}`,
      streamEvents: async function* () {}
    })
  })
  document.body.appendChild(el)
  await settle()
  return el
}

const hrefs = (el) => [...el.shadowRoot.querySelectorAll('a')].map((a) => a.getAttribute('href'))

describe('workspace file links', () => {
  it('rewrites a relative link the agent wrote into a download url', async () => {
    // The agent hands back deliverables as ordinary markdown links. Rendered
    // as-is they resolve against the host page and 404.
    const el = await mountWith('分析完成，见 [销售报告](output/report.xlsx)。')
    expect(hrefs(el)).toContain('/api/topics/t-1/files/output/report.xlsx')
    el.remove()
  })

  it('decodes a percent-encoded path before resolving it', async () => {
    const el = await mountWith('见 [月报](output/%E6%9C%88%E6%8A%A5.csv)。')
    expect(hrefs(el)).toContain('/api/topics/t-1/files/output/月报.csv')
    el.remove()
  })

  it('drops a leading ./ so the path matches what the workspace stores', async () => {
    const el = await mountWith('见 [图](./output/chart.png)。')
    expect(hrefs(el)).toContain('/api/topics/t-1/files/output/chart.png')
    el.remove()
  })

  it('leaves links that are not workspace files alone', async () => {
    // Absolute, host-rooted, fragment and non-http scheme links all have a
    // meaning of their own; rewriting them would break navigation and mail.
    const el = await mountWith([
      '[站外](https://example.com/a)',
      '[根路径](/dashboard)',
      '[锚点](#section)',
      '[邮件](mailto:ops@example.com)'
    ].join(' '))

    expect(hrefs(el)).toEqual([
      'https://example.com/a',
      '/dashboard',
      '#section',
      'mailto:ops@example.com'
    ])
    el.remove()
  })

  it('resolves history attachments through the same transport', async () => {
    const el = await mountWith('见附件。', [{ name: '明细.csv', rel_path: 'output/明细.csv' }])
    expect(el.shadowRoot.querySelector('.dac-attachment')).not.toBeNull()
    expect(hrefs(el)).toContain('/api/topics/t-1/files/output/明细.csv')
    el.remove()
  })

  // A host that lists generated files in its own panel would otherwise show
  // every deliverable twice.
  it('drops the attachment cards when the host opts out', async () => {
    const el = await mountWith('见附件。', [{ name: '明细.csv', rel_path: 'output/明细.csv' }])
    el.showAttachments = false
    await settle()

    expect(el.shadowRoot.querySelector('.dac-attachment')).toBeNull()
    // The prose is untouched; only the cards go.
    expect(el.shadowRoot.textContent).toContain('见附件。')
    el.remove()
  })

  it('downloads markdown, thinking, attachment, and tool export files via readFile when provided', async () => {
    const readFile = vi.fn(async (relPath) => new Blob([`bytes:${relPath}`]))
    const createObjectURL = vi.fn(() => 'blob:sdk-file')
    const revokeObjectURL = vi.fn()
    const origCreate = Object.getOwnPropertyDescriptor(URL, 'createObjectURL')
    const origRevoke = Object.getOwnPropertyDescriptor(URL, 'revokeObjectURL')
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: createObjectURL })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: revokeObjectURL })
    const anchorClick = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

    const el = document.createElement(DEFAULT_TAG)
    Object.assign(el, {
      endpoint: '/conv/auth',
      transportFactory: () => ({
        loadConversation: vi.fn(async () => ({
          messages: [{
            id: 'a-auth',
            role: 'assistant',
            content: '[报告](output/md%20报告.csv)',
            blocks: [
              { type: 'thinking', text: '思考中见 [草稿](output/think.txt)' },
              {
                type: 'tool_use',
                tool_id: 't-exp',
                tool_name: 'export_sql',
                input: { sql: 'SELECT 1' },
                output: JSON.stringify({
                  kind: 'sql_export',
                  sql: 'SELECT 1',
                  file_path: '/ws/output/export 1.csv',
                  columns: ['a'],
                  preview_rows: [{ a: 1 }],
                }),
                is_error: false,
              },
              { type: 'main_text', text: '[报告](output/md%20报告.csv) 与 [外链](https://example.com)' },
            ],
            attachments: [{ name: '明细.csv', relPath: 'output/明细.csv' }],
          }],
          run: null,
        })),
        sendMessage: vi.fn(async () => ({ taskId: 't-1', status: 'running', detail: '' })),
        cancelRun: vi.fn(async () => ({ taskId: 't-1', status: 'cancelled', detail: '' })),
        submitInteraction: vi.fn(async () => {}),
        fileUrl: (relPath) => `/api/topics/t-1/files/${relPath}`,
        readFile,
        streamEvents: async function* () {},
      })
    })
    document.body.appendChild(el)
    await settle()

    const clickLink = (node) => node.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }))

    // 1. Markdown workspace link
    const mdLink = el.shadowRoot.querySelector('.dac-bubble a[data-dac-file-path]')
    expect(mdLink.getAttribute('data-dac-file-path')).toBe('output/md 报告.csv')
    clickLink(mdLink)
    await settle()
    expect(readFile).toHaveBeenCalledWith('output/md 报告.csv')

    // External link is NOT marked as a workspace file
    const extLink = el.shadowRoot.querySelector('.dac-bubble a[href="https://example.com"]')
    expect(extLink.hasAttribute('data-dac-file-path')).toBe(false)

    // 2. Thinking block workspace link (the finished answer folds its process first)
    el.shadowRoot.querySelector('.dac-process-toggle').click()
    await settle()
    el.shadowRoot.querySelector('.dac-thinking-summary').click()
    await settle()
    const thinkLink = el.shadowRoot.querySelector('.dac-thinking-content a[data-dac-file-path]')
    clickLink(thinkLink)
    await settle()
    expect(readFile).toHaveBeenCalledWith('output/think.txt')

    // 3. Attachment card download
    const attLink = el.shadowRoot.querySelector('.dac-attachments a[data-dac-file-path]')
    clickLink(attLink)
    await settle()
    expect(readFile).toHaveBeenCalledWith('output/明细.csv')

    // 4. Tool export download
    el.shadowRoot.querySelector('.tool-output-head')?.click()
    await settle()
    const expLink = el.shadowRoot.querySelector('.tool-export-download')
    clickLink(expLink)
    await settle()
    expect(readFile).toHaveBeenCalledWith('output/export 1.csv')

    expect(createObjectURL).toHaveBeenCalledTimes(4)
    expect(anchorClick).toHaveBeenCalledTimes(4)
    expect(revokeObjectURL).toHaveBeenCalledTimes(4)

    el.remove()
    anchorClick.mockRestore()
    if (origCreate) Object.defineProperty(URL, 'createObjectURL', origCreate)
    else Reflect.deleteProperty(URL, 'createObjectURL')
    if (origRevoke) Object.defineProperty(URL, 'revokeObjectURL', origRevoke)
    else Reflect.deleteProperty(URL, 'revokeObjectURL')
  })
})
