export const PERMISSION_MODE_OPTIONS = [
  { value: 'default', label: 'Default', desc: '每次写操作前都需确认' },
  { value: 'acceptEdits', label: 'Accept edits', name: 'Accept', desc: '草稿写自动执行，发布/上线仍确认' },
  { value: 'plan', label: 'Plan mode', name: 'Plan', desc: '先只读出计划，批准后再执行' },
  { value: 'bypassPermissions', label: 'Bypass permissions', name: 'Bypass', desc: '全部自动执行，不再确认' },
]
