import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest'
import { nextTick } from 'vue'
import { zipSync, strToU8 } from 'fflate'
import { defineAgentConversation, DEFAULT_TAG } from '../element.js'

beforeAll(() => {
  defineAgentConversation()
})

const settle = async (ticks = 16) => {
  for (let i = 0; i < ticks; i += 1) await Promise.resolve()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
}

/**
 * Wait for a node rather than for a fixed number of ticks.
 *
 * Reading blob text resolves on a microtask when `Blob.text()` exists and on a
 * macrotask through the FileReader fallback, and which one runs depends on the
 * jsdom build. Polling keeps the assertion about the rendered result instead of
 * about which route the environment happened to take.
 */
const waitFor = async (el, selector, attempts = 25) => {
  for (let i = 0; i < attempts; i += 1) {
    const found = el.shadowRoot.querySelector(selector)
    if (found) return found
    await settle(4)
  }
  return null
}

let created
let revoked

// jsdom's Blob predates Blob.text() and Blob.arrayBuffer(). Every browser that
// can run a custom element has them, so these belong here rather than as a
// branch in the SDK.
if (typeof Blob.prototype.text !== 'function') {
  Blob.prototype.text = function text() {
    return new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result ?? ''))
      reader.onerror = () => reject(reader.error)
      reader.readAsText(this)
    })
  }
}

if (typeof Blob.prototype.arrayBuffer !== 'function') {
  Blob.prototype.arrayBuffer = function arrayBuffer() {
    return new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(reader.result)
      reader.onerror = () => reject(reader.error)
      reader.readAsArrayBuffer(this)
    })
  }
}

const xmlEscape = (value) => String(value ?? '')
  .replace(/&/g, '&amp;')
  .replace(/</g, '&lt;')
  .replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;')

const colLetter = (idx) => {
  let n = idx + 1
  let out = ''
  while (n > 0) {
    const rem = (n - 1) % 26
    out = String.fromCharCode(65 + rem) + out
    n = Math.floor((n - 1) / 26)
  }
  return out
}

/** Build a valid multi-sheet OOXML .xlsx Blob in memory for tests. */
function buildXlsxBlob(sheets) {
  const files = {
    '[Content_Types].xml': strToU8(
      '<?xml version="1.0" encoding="UTF-8"?>' +
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
      '<Default Extension="xml" ContentType="application/xml"/>' +
      '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>' +
      sheets.map((_, i) =>
        `<Override PartName="/xl/worksheets/sheet${i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>`
      ).join('') +
      '</Types>'
    ),
    '_rels/.rels': strToU8(
      '<?xml version="1.0" encoding="UTF-8"?>' +
      '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
      '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>' +
      '</Relationships>'
    ),
    'xl/workbook.xml': strToU8(
      '<?xml version="1.0" encoding="UTF-8"?>' +
      '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">' +
      '<sheets>' +
      sheets.map((s, i) =>
        `<sheet name="${xmlEscape(s.name)}" sheetId="${i + 1}" r:id="rId${i + 1}"/>`
      ).join('') +
      '</sheets></workbook>'
    ),
    'xl/_rels/workbook.xml.rels': strToU8(
      '<?xml version="1.0" encoding="UTF-8"?>' +
      '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
      sheets.map((_, i) =>
        `<Relationship Id="rId${i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet${i + 1}.xml"/>`
      ).join('') +
      '</Relationships>'
    ),
  }

  sheets.forEach((sheet, idx) => {
    const rowsXml = sheet.rows.map((cells, rIdx) => {
      const cellsXml = cells.map((val, cIdx) => {
        const ref = `${colLetter(cIdx)}${rIdx + 1}`
        if (typeof val === 'number') return `<c r="${ref}"><v>${val}</v></c>`
        return `<c r="${ref}" t="inlineStr"><is><t>${xmlEscape(val)}</t></is></c>`
      }).join('')
      return `<row r="${rIdx + 1}">${cellsXml}</row>`
    }).join('')
    files[`xl/worksheets/sheet${idx + 1}.xml`] = strToU8(
      '<?xml version="1.0" encoding="UTF-8"?>' +
      '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">' +
      `<sheetData>${rowsXml}</sheetData></worksheet>`
    )
  })

  return new Blob([zipSync(files)], {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  })
}

beforeEach(() => {
  created = []
  revoked = []
  vi.stubGlobal('URL', {
    ...URL,
    createObjectURL: vi.fn((blob) => {
      const url = `blob:mock/${created.length}`
      created.push(blob)
      return url
    }),
    revokeObjectURL: vi.fn((url) => revoked.push(url)),
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
})

const DEFAULT_ATTACHMENTS = [
  { name: '图表.png', rel_path: 'output/chart.png' },
  { name: '报告.html', rel_path: 'output/report.html' },
  { name: '说明.txt', rel_path: 'output/notes.txt' },
  { name: '明细.csv', rel_path: 'output/rows.csv' },
  { name: '汇总.xlsx', rel_path: 'output/summary.xlsx' },
  { name: '分析.md', rel_path: 'output/report.md' },
]

const makeTransport = (over = {}, attachments = DEFAULT_ATTACHMENTS) => ({
  loadConversation: vi.fn(async () => ({
    messages: [{
      id: 'a-1',
      role: 'assistant',
      content: '生成完毕。',
      attachments,
    }],
    run: null,
  })),
  sendMessage: vi.fn(async () => ({ taskId: 't-1', status: 'running', detail: '' })),
  cancelRun: vi.fn(async () => ({ taskId: 't-1', status: 'cancelled', detail: '' })),
  submitInteraction: vi.fn(async () => {}),
  fileUrl: (p) => `/files/${p}`,
  streamEvents: async function* () {},
  ...over
})

const mount = async (transport) => {
  const el = document.createElement(DEFAULT_TAG)
  Object.assign(el, { endpoint: '/conv/a', transportFactory: () => transport })
  document.body.appendChild(el)
  await settle()
  return el
}

const previewButtons = (el) => [...el.shadowRoot.querySelectorAll('[data-action="preview"]')]

describe('attachment preview', () => {
  it('offers no preview when the host cannot read a file', async () => {
    const el = await mount(makeTransport())
    expect(previewButtons(el)).toHaveLength(0)
    el.remove()
  })

  it('offers preview for every kind it can actually show', async () => {
    // Images, HTML, plain text, CSV, Excel (.xlsx) and Markdown. Unsupported
    // formats such as .pdf stay download-only.
    const el = await mount(makeTransport(
      { readFile: vi.fn(async () => new Blob(['x'])) },
      [...DEFAULT_ATTACHMENTS, { name: '合同.pdf', rel_path: 'output/contract.pdf' }]
    ))
    expect(previewButtons(el)).toHaveLength(DEFAULT_ATTACHMENTS.length)
    el.remove()
  })

  it('shows a plain text file as text, never in a frame', async () => {
    const readFile = vi.fn(async () => new Blob(['line 1\nline 2'], { type: 'text/plain' }))
    const el = await mount(makeTransport({ readFile }))

    previewButtons(el)[2].click()
    const pre = await waitFor(el, '.dac-preview-text')

    expect(pre.textContent).toContain('line 1')
    expect(el.shadowRoot.querySelector('.dac-preview-frame')).toBeNull()
    el.remove()
  })

  it('renders csv files as a table with quoted fields and caps shown rows', async () => {
    const lines = ['\uFEFFid,city,note']
    lines.push('1,"上海, 浦东","含""引号""与\n换行"')
    for (let i = 2; i <= 205; i += 1) {
      lines.push(`${i},北京,第${i}行`)
    }
    const readFile = vi.fn(async () => new Blob([lines.join('\r\n')], { type: 'text/csv' }))
    const el = await mount(makeTransport({ readFile }))

    previewButtons(el)[3].click()
    const table = await waitFor(el, '.dac-preview-table')

    expect(el.shadowRoot.querySelector('.dac-preview-frame')).toBeNull()
    const headers = [...table.querySelectorAll('thead th')].map((th) => th.textContent)
    expect(headers).toEqual(['#', 'id', 'city', 'note'])

    const rows = [...table.querySelectorAll('tbody tr')]
    expect(rows).toHaveLength(200)
    const firstCells = [...rows[0].querySelectorAll('td')].map((td) => td.textContent)
    expect(firstCells).toEqual(['1', '1', '上海, 浦东', '含"引号"与\n换行'])

    const notice = el.shadowRoot.querySelector('.dac-preview-notice')
    expect(notice?.textContent).toContain('前 200 行')
    expect(notice?.textContent).toContain('205')
    el.remove()
  })

  it('renders multi-sheet xlsx workbooks with sheet tabs and row cap notice', async () => {
    const detailRows = [['编号', '金额']]
    for (let i = 1; i <= 205; i += 1) {
      detailRows.push([`ORD-${i}`, i * 10])
    }
    const workbookBlob = buildXlsxBlob([
      { name: '汇总', rows: [['区域', '营收'], ['华东', 1200], ['华南', 980]] },
      { name: '明细', rows: detailRows },
    ])
    const readFile = vi.fn(async () => workbookBlob)
    const el = await mount(makeTransport({ readFile }))

    previewButtons(el)[4].click()
    const tabs = await waitFor(el, '.dac-preview-tabs')
    const tabButtons = [...tabs.querySelectorAll('[role="tab"]')]
    expect(tabButtons.map((b) => b.textContent)).toEqual(['汇总', '明细'])
    expect(tabButtons[0].getAttribute('aria-selected')).toBe('true')

    const firstSheetText = el.shadowRoot.querySelector('.dac-preview-table').textContent
    expect(firstSheetText).toContain('华东')
    expect(firstSheetText).toContain('1200')
    expect(el.shadowRoot.querySelector('.dac-preview-notice')).toBeNull()

    // Switch to the second sheet
    tabButtons[1].click()
    await settle()

    expect(tabButtons[1].getAttribute('aria-selected')).toBe('true')
    const secondRows = el.shadowRoot.querySelectorAll('.dac-preview-table tbody tr')
    expect(secondRows).toHaveLength(200)
    expect(secondRows[0].textContent).toContain('ORD-1')
    const notice = el.shadowRoot.querySelector('.dac-preview-notice')
    expect(notice?.textContent).toContain('前 200 行')
    expect(notice?.textContent).toContain('205')
    el.remove()
  })

  it('reports an error when an xlsx file is corrupted', async () => {
    const readFile = vi.fn(async () => new Blob(['not a zip archive'], { type: 'application/octet-stream' }))
    const el = await mount(makeTransport({ readFile }))

    previewButtons(el)[4].click()
    const alert = await waitFor(el, '.dac-preview-error')

    expect(alert.getAttribute('role')).toBe('alert')
    expect(alert.textContent.trim().length).toBeGreaterThan(0)
    expect(el.shadowRoot.querySelector('.dac-preview-table')).toBeNull()
    el.remove()
  })

  it('renders markdown safely and toggles between rendered and source views', async () => {
    const md = '# 销售结论\n\n- 华东增长 **20%**\n- [恶意](javascript:alert(1))\n\n<script>window.__xss=1</script>'
    const readFile = vi.fn(async () => new Blob([md], { type: 'text/markdown' }))
    const el = await mount(makeTransport({ readFile }))

    previewButtons(el)[5].click()
    const rendered = await waitFor(el, '.dac-preview-markdown')

    expect(rendered.querySelector('h1')?.textContent).toBe('销售结论')
    expect(rendered.querySelector('strong')?.textContent).toBe('20%')
    expect(rendered.querySelector('script')).toBeNull()
    expect(rendered.querySelector('a[href^="javascript:"]')).toBeNull()

    const toggle = el.shadowRoot.querySelector('[data-action="toggle-markdown-source"]')
    expect(toggle?.textContent).toBe('源码')

    toggle.click()
    await settle()
    const source = el.shadowRoot.querySelector('.dac-preview-text')
    expect(source?.textContent).toBe(md)
    expect(el.shadowRoot.querySelector('.dac-preview-markdown')).toBeNull()
    expect(toggle.textContent).toBe('渲染')

    toggle.click()
    await settle()
    expect(el.shadowRoot.querySelector('.dac-preview-markdown h1')?.textContent).toBe('销售结论')
    el.remove()
  })

  it('allows hosts to open and close the shared preview via previewFile()', async () => {
    const readFile = vi.fn(async () => new Blob(['# 外部面板文件'], { type: 'text/markdown' }))
    const el = await mount(makeTransport({ readFile }, []))

    expect(el.previewFile({ name: 'report.md', relPath: 'work/report.md' })).toBe(true)
    const rendered = await waitFor(el, '.dac-preview-markdown')
    expect(readFile).toHaveBeenCalledWith('work/report.md')
    expect(rendered.querySelector('h1')?.textContent).toBe('外部面板文件')

    expect(el.previewFile(null)).toBe(true)
    await settle()
    expect(el.shadowRoot.querySelector('.dac-preview')).toBeNull()
    el.remove()
  })

  it('shows an image through an object URL and revokes it on close', async () => {
    // The blob stays alive until revoked; closing enough previews without this
    // leaks a session's worth of images.
    const readFile = vi.fn(async () => new Blob([new Uint8Array([1, 2, 3])], { type: 'image/png' }))
    const el = await mount(makeTransport({ readFile }))

    previewButtons(el)[0].click()
    const img = await waitFor(el, '.dac-preview-image')

    expect(readFile).toHaveBeenCalledWith('output/chart.png')
    expect(img.getAttribute('src')).toBe('blob:mock/0')

    el.shadowRoot.querySelector('.dac-preview-close').click()
    await settle()

    expect(revoked).toContain('blob:mock/0')
    expect(el.shadowRoot.querySelector('.dac-preview')).toBeNull()
    el.remove()
  })

  it('renders html in a frame with no privileges at all', async () => {
    // Generated HTML is content, not code. `sandbox=""` gives the document an
    // opaque origin and no scripting; allow-scripts plus allow-same-origin
    // together would be the same as not sandboxing it.
    const readFile = vi.fn(async () => new Blob(['<h1>报告</h1>'], { type: 'text/html' }))
    const el = await mount(makeTransport({ readFile }))

    previewButtons(el)[1].click()
    const frame = await waitFor(el, '.dac-preview-frame')
    expect(frame.getAttribute('sandbox')).toBe('')
    expect(frame.getAttribute('srcdoc')).toContain('<h1>报告</h1>')
    el.remove()
  })

  it('saves the file through the transport, not a bare link', async () => {
    // A browser navigation cannot carry the headers a runtime requires, so an
    // <a href> downloads an error page on any authenticated host. The shells
    // already fetch to a Blob for exactly this reason.
    const readFile = vi.fn(async () => new Blob(['x']))
    const el = await mount(makeTransport({ readFile }))
    previewButtons(el)[0].click()
    await waitFor(el, '.dac-preview-download')

    readFile.mockClear()
    el.shadowRoot.querySelector('.dac-preview-download').click()
    await settle()

    expect(readFile).toHaveBeenCalledWith('output/chart.png')
    el.remove()
  })

  it('reports a read failure instead of showing a blank frame', async () => {
    const el = await mount(makeTransport({
      readFile: vi.fn(async () => { throw new Error('文件已过期') })
    }))

    previewButtons(el)[0].click()
    await waitFor(el, '.dac-preview-error')

    expect(el.shadowRoot.querySelector('.dac-preview-error').textContent).toContain('文件已过期')
    el.remove()
  })

  it('discards a stale readFile response when switching conversations while preview is loading', async () => {
    let resolveRead
    const readFile = vi.fn(() => new Promise((resolve) => { resolveRead = resolve }))
    const el = await mount(makeTransport({ readFile }))

    previewButtons(el)[0].click()
    await settle()
    expect(el.shadowRoot.querySelector('.dac-preview-loading')).toBeTruthy()

    // Switch conversation -> preview closes and unmounts
    el.endpoint = '/conv/b'
    await settle()
    expect(el.shadowRoot.querySelector('.dac-preview')).toBeNull()

    // Late readFile resolves after unmount -> must NOT allocate an unrevoked object URL
    resolveRead(new Blob([new Uint8Array([1, 2, 3])], { type: 'image/png' }))
    await settle()
    expect(created).toHaveLength(0)
    el.remove()
  })
})
