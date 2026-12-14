import { buildV2StateFromStoredRecords, parseMarkdown } from '../../../packages/agent-conversation/src/core/message.js'

const SCHEME_RE = /^[a-z][a-z0-9+.-]*:/i
const ANCHOR_HREF_RE = /<a\s+href="([^"]+)"/g

const decodeHtmlEntities = (value) => String(value || '')
  .replace(/&amp;/g, '&')
  .replace(/&quot;/g, '"')
  .replace(/&#39;/g, "'")
  .replace(/&lt;/g, '<')
  .replace(/&gt;/g, '>')

export function normalizeWorkspaceRelPath(rawPath) {
  const raw = String(rawPath || '').trim()
  if (!raw || SCHEME_RE.test(raw) || raw.startsWith('/') || raw.startsWith('#')) return ''
  const withoutFragment = raw.split(/[?#]/, 1)[0].replace(/\\/g, '/')
  if (!withoutFragment) return ''
  const segments = []
  for (const part of withoutFragment.split('/')) {
    if (!part || part === '.') continue
    let decoded = part
    try {
      decoded = decodeURIComponent(part)
    } catch {
      /* keep raw segment */
    }
    if (!decoded || decoded === '.' || decoded === '..' || decoded.startsWith('.')) return ''
    segments.push(decoded)
  }
  return segments.join('/')
}

function collectMarkdownLinks(text, target) {
  if (!text) return
  const html = parseMarkdown(text)
  ANCHOR_HREF_RE.lastIndex = 0
  let match
  while ((match = ANCHOR_HREF_RE.exec(html)) !== null) {
    const href = decodeHtmlEntities(match[1])
    const relPath = normalizeWorkspaceRelPath(href)
    if (relPath) target.add(relPath)
  }
}

function collectAssistantTexts(message) {
  const texts = []
  if (typeof message?.content === 'string' && message.content.trim()) {
    texts.push(message.content)
  }
  const blockLists = [message?.blocks, message?._v2state?.blocks]
  for (const list of blockLists) {
    if (!Array.isArray(list)) continue
    for (const block of list) {
      if (block?.type !== 'text' && block?.type !== 'main_text') continue
      const body = String(block?.content ?? block?.text ?? '')
      if (body.trim()) texts.push(body)
    }
  }
  if (!texts.length && Array.isArray(message?.records) && message.records.length) {
    const replayed = buildV2StateFromStoredRecords(message)
    for (const block of replayed.blocks) {
      if (block?.type === 'text' && block.content) texts.push(block.content)
    }
  }
  return texts
}

/**
 * Extract all workspace-relative file paths linked by assistant answers in a
 * conversation's message list. Code blocks and non-relative URLs are ignored
 * because extraction parses rendered markdown links.
 */
export function extractLinkedWorkspacePaths(messages) {
  const paths = new Set()
  if (!Array.isArray(messages)) return paths
  for (const message of messages) {
    const role = String(message?.role || message?.sender_type || '')
    if (role !== 'assistant') continue
    for (const text of collectAssistantTexts(message)) {
      collectMarkdownLinks(text, paths)
    }
  }
  return paths
}

export function isDeliverableFile(file, linkedPaths) {
  const relPath = normalizeWorkspaceRelPath(file?.rel_path ?? file?.relPath)
  if (!relPath) return false
  if (relPath.startsWith('output/') || relPath.startsWith('uploads/')) return true
  return linkedPaths instanceof Set ? linkedPaths.has(relPath) : false
}

export function filterDeliverableFiles(files, linkedPaths) {
  if (!Array.isArray(files)) return []
  return files.filter((file) => isDeliverableFile(file, linkedPaths))
}
