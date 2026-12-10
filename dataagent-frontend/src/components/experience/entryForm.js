export function entryForm(item) {
  return {
    title: item?.title || '',
    when_text: item?.when_text || '',
    body: item?.body || '',
    domain: item?.domain || '',
    canonical_subject: item?.canonical_subject || '',
    target: item?.scope === 'agent' ? item.agent_id : 'global'
  }
}

export function entryPayload(form) {
  const domain = String(form.domain || '').trim()
  const canonicalSubject = String(form.canonical_subject || '').trim()
  return {
    title: form.title.trim(),
    when_text: form.when_text.trim(),
    body: form.body.trim(),
    domain: domain || null,
    canonical_subject: canonicalSubject || null,
    scope: form.target === 'global' ? 'global' : 'agent',
    agent_id: form.target === 'global' ? null : form.target
  }
}
