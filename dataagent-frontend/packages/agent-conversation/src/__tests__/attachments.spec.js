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

const makeTransport = (over = {}) => ({
  loadConversation: vi.fn(async () => ({ messages: [], run: null })),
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

/** Drive the hidden file input the way the browser does after a picker. */
const pickFiles = async (el, files) => {
  const input = el.shadowRoot.querySelector('input[type="file"]')
  Object.defineProperty(input, 'files', { value: files, configurable: true })
  input.dispatchEvent(new Event('change'))
  await settle()
}

const file = (name) => new File(['x'], name, { type: 'text/csv' })

const chips = (el) => [...el.shadowRoot.querySelectorAll('.dac-chip')]

describe('attachments', () => {
  it('offers no attach button when the host cannot store a file', async () => {
    const el = await mount(makeTransport())
    expect(el.shadowRoot.querySelector('[data-action="attach"]')).toBeNull()
    expect(el.shadowRoot.querySelector('input[type="file"]')).toBeNull()
    el.remove()
  })

  it('uploads through the transport and sends the references with the message', async () => {
    const uploadFiles = vi.fn(async (files) =>
      files.map((item) => ({ name: item.name, relPath: `uploads/${item.name}` }))
    )
    const transport = makeTransport({ uploadFiles })
    const el = await mount(transport)

    await pickFiles(el, [file('订单.csv')])
    expect(uploadFiles).toHaveBeenCalledTimes(1)
    expect(chips(el)[0].textContent).toContain('订单.csv')

    await el.sendMessage('看看这份数据')
    await settle()

    expect(transport.sendMessage).toHaveBeenCalledWith(expect.objectContaining({
      content: '看看这份数据',
      attachments: [{ name: '订单.csv', relPath: 'uploads/订单.csv' }]
    }))
    // Staged files belong to the message that carried them.
    expect(chips(el)).toHaveLength(0)
    el.remove()
  })

  it('creates a lazy conversation before the first upload', async () => {
    const uploadFiles = vi.fn(async (files) =>
      files.map((item) => ({ name: item.name, relPath: `uploads/${item.name}` }))
    )
    const transport = makeTransport({ uploadFiles })
    const resolver = vi.fn(async () => 'topic-created-for-upload')
    const factory = vi.fn(() => transport)
    const el = document.createElement(DEFAULT_TAG)
    Object.assign(el, {
      endpointResolver: resolver,
      transportFactory: factory,
      composerConfig: { uploadBeforeConversation: true }
    })
    document.body.appendChild(el)
    await settle()

    expect(el.shadowRoot.querySelector('[data-action="attach"]')).toBeTruthy()
    const picked = file('订单.csv')
    await pickFiles(el, [picked])

    expect(resolver).toHaveBeenCalledWith({ reason: 'upload', files: [picked] })
    expect(factory).toHaveBeenCalledWith('topic-created-for-upload')
    expect(uploadFiles).toHaveBeenCalledWith([picked])
    expect(chips(el)[0].textContent).toContain('订单.csv')
    el.remove()
  })

  it('keeps the files staged when the send fails', async () => {
    // Otherwise a failed send silently discards the upload and the user has to
    // pick every file again.
    const transport = makeTransport({
      uploadFiles: vi.fn(async (files) => files.map((f) => ({ name: f.name, relPath: `uploads/${f.name}` }))),
      sendMessage: vi.fn(async () => { throw new Error('网络中断') })
    })
    const el = await mount(transport)

    await pickFiles(el, [file('订单.csv')])
    await el.sendMessage('看看这份数据')
    await settle()

    expect(chips(el)).toHaveLength(1)
    el.remove()
  })

  it('lets a staged file be removed before sending', async () => {
    const transport = makeTransport({
      uploadFiles: vi.fn(async (files) => files.map((f) => ({ name: f.name, relPath: `uploads/${f.name}` })))
    })
    const el = await mount(transport)

    await pickFiles(el, [file('a.csv'), file('b.csv')])
    expect(chips(el)).toHaveLength(2)

    el.shadowRoot.querySelector('.dac-chip-remove').click()
    await settle()

    expect(chips(el)).toHaveLength(1)
    el.remove()
  })

  it('reports a failed upload without staging anything', async () => {
    const transport = makeTransport({
      uploadFiles: vi.fn(async () => { throw new Error('文件超过大小限制') })
    })
    const el = await mount(transport)

    await pickFiles(el, [file('big.csv')])

    expect(el.shadowRoot.querySelector('.dac-upload-error').textContent).toContain('大小限制')
    expect(chips(el)).toHaveLength(0)
    el.remove()
  })

  it('allows a message that is only attachments', async () => {
    const transport = makeTransport({
      uploadFiles: vi.fn(async (files) => files.map((f) => ({ name: f.name, relPath: `uploads/${f.name}` })))
    })
    const el = await mount(transport)

    await pickFiles(el, [file('订单.csv')])
    const send = el.shadowRoot.querySelector('.dac-send')

    expect(send.disabled).toBe(false)
    el.remove()
  })

  it('blocks Enter from sending or queueing while an upload is still in progress', async () => {
    let resolveUpload
    const uploadFiles = vi.fn(() => new Promise((resolve) => { resolveUpload = resolve }))
    let endStream
    const transport = makeTransport({
      uploadFiles,
      streamEvents: async function* ({ taskId }) {
        const status = await new Promise((resolve) => { endStream = resolve })
        yield { type: 'terminal', run: { taskId, status, detail: '' } }
      },
    })
    const el = await mount(transport)
    const pressEnter = () => {
      const textarea = el.shadowRoot.querySelector('.dac-input')
      const event = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true, bubbles: true })
      textarea.dispatchEvent(event)
      return event
    }

    // 1. Idle state: Enter during upload must NOT send or drop the pending upload
    const input = el.shadowRoot.querySelector('input[type="file"]')
    Object.defineProperty(input, 'files', { value: [file('第一份.csv')], configurable: true })
    input.dispatchEvent(new Event('change'))
    await settle()
    el.value = '先分析第一份'
    await settle()
    expect(el.shadowRoot.querySelector('.dac-send').disabled).toBe(true)

    const enterWhileIdleUpload = pressEnter()
    await settle()
    expect(enterWhileIdleUpload.defaultPrevented).toBe(true)
    expect(transport.sendMessage).not.toHaveBeenCalled()
    expect(el.shadowRoot.querySelector('.dac-chip.is-pending')).toBeTruthy()

    // Upload completes -> Enter now sends with the attachment
    resolveUpload([{ name: '第一份.csv', relPath: 'uploads/第一份.csv' }])
    await settle()
    pressEnter()
    await settle()
    expect(transport.sendMessage).toHaveBeenCalledTimes(1)
    expect(transport.sendMessage).toHaveBeenCalledWith(expect.objectContaining({
      content: '先分析第一份',
      attachments: [{ name: '第一份.csv', relPath: 'uploads/第一份.csv' }],
    }))

    // 2. Active run state: Enter during upload must NOT queue without the file or invalidate the upload
    Object.defineProperty(input, 'files', { value: [file('追问附件.csv')], configurable: true })
    input.dispatchEvent(new Event('change'))
    await settle()
    el.value = '运行中追问'
    await settle()
    expect(el.shadowRoot.querySelector('.dac-send').disabled).toBe(true)

    pressEnter()
    await settle()
    expect(el.shadowRoot.querySelectorAll('[part~="queue-item"]')).toHaveLength(0)
    expect(el.shadowRoot.querySelector('.dac-chip.is-pending')).toBeTruthy()

    // Upload completes -> Enter queues the follow-up WITH the uploaded attachment
    resolveUpload([{ name: '追问附件.csv', relPath: 'uploads/追问附件.csv' }])
    await settle()
    pressEnter()
    await settle()
    expect(el.shadowRoot.querySelectorAll('[part~="queue-item"]')).toHaveLength(1)
    expect(el.shadowRoot.querySelector('.dac-queue-files')?.textContent).toContain('1 个附件')

    endStream?.('finished')
    el.remove()
  })

  it('blocks suggested prompts while an upload is in progress and includes the uploaded file once complete', async () => {
    let resolveUpload
    const uploadFiles = vi.fn(() => new Promise((resolve) => { resolveUpload = resolve }))
    const transport = makeTransport({ uploadFiles })
    const el = document.createElement(DEFAULT_TAG)
    Object.assign(el, {
      endpoint: '/conv/s',
      transportFactory: () => transport,
      composerConfig: { suggestions: ['分析本月订单'] }
    })
    document.body.appendChild(el)
    await settle()

    const suggestion = () => el.shadowRoot.querySelector('.dac-suggestion')
    expect(suggestion().disabled).toBe(false)

    // Start a slow upload
    const input = el.shadowRoot.querySelector('input[type="file"]')
    Object.defineProperty(input, 'files', { value: [file('订单.csv')], configurable: true })
    input.dispatchEvent(new Event('change'))
    await settle()

    expect(suggestion().disabled).toBe(true)
    suggestion().click()
    await settle()
    expect(transport.sendMessage).not.toHaveBeenCalled()
    expect(el.shadowRoot.querySelector('.dac-chip.is-pending')).toBeTruthy()

    // Once upload finishes, suggestion is enabled and sends with the uploaded attachment
    resolveUpload([{ name: '订单.csv', relPath: 'uploads/订单.csv' }])
    await settle()
    expect(suggestion().disabled).toBe(false)

    suggestion().click()
    await settle()
    expect(transport.sendMessage).toHaveBeenCalledTimes(1)
    expect(transport.sendMessage).toHaveBeenCalledWith(expect.objectContaining({
      content: '分析本月订单',
      attachments: [{ name: '订单.csv', relPath: 'uploads/订单.csv' }],
    }))
    el.remove()
  })

  it('displays human-readable attachment size on messages', async () => {
    const transport = makeTransport({
      loadConversation: async () => ({
        messages: [
          {
            id: 'u-1',
            role: 'user',
            content: '看文件',
            attachments: [
              { name: 'small.txt', relPath: 'uploads/small.txt', size: 500 },
              { name: 'data.csv', relPath: 'uploads/data.csv', size: 2048 },
              { name: 'large.zip', relPath: 'uploads/large.zip', size: 3145728 }
            ]
          }
        ],
        run: null
      })
    })
    const el = await mount(transport)

    const sizes = [...el.shadowRoot.querySelectorAll('.dac-attachment-size')].map((s) => s.textContent)
    expect(sizes).toEqual(['500 B', '2.0 KB', '3.0 MB'])
    el.remove()
  })
})

describe('attachments across conversations', () => {
  it('does not carry staged files into the next conversation', async () => {
    // Files were picked for a particular conversation. The shell used to clear
    // them on every switch; once the composer owns staging, the element has to.
    const transport = makeTransport({
      uploadFiles: vi.fn(async (files) => files.map((f) => ({ name: f.name, relPath: `uploads/${f.name}` })))
    })
    const el = document.createElement(DEFAULT_TAG)
    Object.assign(el, { endpoint: '/conv/a', transportFactory: () => transport })
    document.body.appendChild(el)
    await settle()

    await pickFiles(el, [file('订单.csv')])
    expect(chips(el)).toHaveLength(1)

    el.endpoint = '/conv/b'
    await settle()

    expect(chips(el)).toHaveLength(0)
    el.remove()
  })

  it('discards an in-flight upload that finishes after switching conversations', async () => {
    let resolveUpload
    const uploadFilesA = vi.fn(() => new Promise((resolve) => { resolveUpload = resolve }))
    const uploadFilesB = vi.fn(async () => [])
    const el = document.createElement(DEFAULT_TAG)
    Object.assign(el, {
      endpoint: '/conv/a',
      transportFactory: (ep) => makeTransport({ uploadFiles: ep === '/conv/a' ? uploadFilesA : uploadFilesB })
    })
    document.body.appendChild(el)
    await settle()

    const input = el.shadowRoot.querySelector('input[type="file"]')
    Object.defineProperty(input, 'files', { value: [file('旧会话.csv')], configurable: true })
    input.dispatchEvent(new Event('change'))
    await settle()

    // Switch to /conv/b while /conv/a upload is still pending
    el.endpoint = '/conv/b'
    await settle()

    // Old upload resolves late -> must NOT appear in /conv/b
    resolveUpload([{ name: '旧会话.csv', relPath: 'uploads/旧会话.csv' }])
    await settle()

    expect(chips(el)).toHaveLength(0)
    el.remove()
  })

  it('forwards composer permission settings when an upload triggers lazy conversation creation', async () => {
    const uploadFiles = vi.fn(async (files) => files.map((f) => ({ name: f.name, relPath: `uploads/${f.name}` })))
    const resolver = vi.fn(async () => 'topic-upload-with-perm')
    const el = document.createElement(DEFAULT_TAG)
    Object.assign(el, {
      endpointResolver: resolver,
      transportFactory: () => makeTransport({ uploadFiles }),
      composerConfig: {
        uploadBeforeConversation: true,
        permissionModes: [{ value: 'default', label: 'Default' }, { value: 'plan', label: 'Plan' }],
        permissionMode: 'plan',
      }
    })
    document.body.appendChild(el)
    await settle()

    const picked = file('plan.csv')
    await pickFiles(el, [picked])

    expect(resolver).toHaveBeenCalledWith({
      reason: 'upload',
      files: [picked],
      settings: { permission_mode: 'plan' },
    })
    expect(chips(el)).toHaveLength(1)
    el.remove()
  })

  it('ignores a stale permission mode save rejection after switching conversations', async () => {
    let rejectPermA
    const setPermA = vi.fn(() => new Promise((_resolve, reject) => { rejectPermA = reject }))
    const setPermB = vi.fn(async () => {})
    const errors = []
    const el = document.createElement(DEFAULT_TAG)
    el.addEventListener('dataagent-error', (e) => errors.push(e.detail))
    Object.assign(el, {
      endpoint: '/conv/a',
      transportFactory: (ep) => makeTransport({ setPermissionMode: ep === '/conv/a' ? setPermA : setPermB }),
      composerConfig: {
        permissionModes: [{ value: 'default', label: 'Default' }, { value: 'plan', label: 'Plan' }, { value: 'acceptEdits', label: 'Accept edits' }],
        permissionMode: 'default',
      }
    })
    document.body.appendChild(el)
    await settle()

    const select = el.shadowRoot.querySelector('[data-control="permission-mode"]')
    select.value = 'plan'
    select.dispatchEvent(new Event('change'))
    await settle()

    // Switch to /conv/b with acceptEdits while /conv/a save is still in flight
    el.composerConfig = {
      permissionModes: [{ value: 'default', label: 'Default' }, { value: 'plan', label: 'Plan' }, { value: 'acceptEdits', label: 'Accept edits' }],
      permissionMode: 'acceptEdits',
    }
    el.endpoint = '/conv/b'
    await settle()

    // Now /conv/a's save rejects -> must NOT revert /conv/b or emit an error
    rejectPermA(new Error('old permission save failed'))
    await settle()

    expect(el.shadowRoot.querySelector('[data-control="permission-mode"]').value).toBe('acceptEdits')
    expect(errors).toEqual([])
    el.remove()
  })
})
