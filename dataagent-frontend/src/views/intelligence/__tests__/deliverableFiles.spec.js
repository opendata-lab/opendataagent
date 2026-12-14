import { describe, expect, it } from 'vitest'
import { extractLinkedWorkspacePaths, filterDeliverableFiles, normalizeWorkspaceRelPath } from '../deliverableFiles'

describe('deliverableFiles', () => {
  it('normalizes relative workspace paths and rejects unsafe or external hrefs', () => {
    expect(normalizeWorkspaceRelPath('./work/my%20report.md#summary')).toBe('work/my report.md')
    expect(normalizeWorkspaceRelPath('work/q1.csv?download=1')).toBe('work/q1.csv')
    expect(normalizeWorkspaceRelPath('https://example.com/a.md')).toBe('')
    expect(normalizeWorkspaceRelPath('/abs/path.md')).toBe('')
    expect(normalizeWorkspaceRelPath('#anchor')).toBe('')
    expect(normalizeWorkspaceRelPath('../secret.txt')).toBe('')
    expect(normalizeWorkspaceRelPath('.claude/config.json')).toBe('')
  })

  it('extracts links from assistant content, blocks, and records while ignoring code and user turns', () => {
    const messages = [
      { role: 'user', content: '参考 [用户输入](scratch/user.md)' },
      {
        role: 'assistant',
        content: [
          '结果见 [月报](./work/my%20report.md#summary) 和 [外链](https://example.com/x)。',
          '行内代码 `[脚本](scratch/tmp.py)` 不算。',
          '```markdown',
          '[代码块链接](scratch/in-fence.md)',
          '```'
        ].join('\n'),
        blocks: [
          { type: 'thinking', text: '思考过程 [草稿](scratch/think.md)' },
          { type: 'main_text', text: '附 [补充表](analysis/detail.csv)' }
        ]
      },
      {
        role: 'assistant',
        content: '',
        records: [
          { record_type: 'stream', data: { type: 'message_start', usage: {} } },
          { record_type: 'stream', data: { type: 'content_block_start', index: 0, content_block: { type: 'text' } } },
          { record_type: 'stream', data: { type: 'content_block_delta', index: 0, delta: { type: 'text_delta', text: '见 [历史回放](reports/summary.xlsx)' } } },
          { record_type: 'stream', data: { type: 'content_block_stop', index: 0 } }
        ]
      }
    ]

    const linked = extractLinkedWorkspacePaths(messages)
    expect([...linked].sort()).toEqual([
      'analysis/detail.csv',
      'reports/summary.xlsx',
      'work/my report.md'
    ])
  })

  it('keeps output/, uploads/, and assistant-linked workspace files only', () => {
    const files = [
      { name: 'a.xlsx', rel_path: 'output/a.xlsx' },
      { name: 'b.csv', rel_path: 'uploads/b.csv' },
      { name: 'tmp.py', rel_path: 'scratch/tmp.py' },
      { name: 'report.md', rel_path: 'work/report.md' }
    ]
    const linked = new Set(['work/report.md', 'work/missing.md'])
    expect(filterDeliverableFiles(files, linked).map((f) => f.rel_path)).toEqual([
      'output/a.xlsx',
      'uploads/b.csv',
      'work/report.md'
    ])
  })
})
