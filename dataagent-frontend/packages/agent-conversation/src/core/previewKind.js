const IMAGE_EXTENSIONS = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg'])
const HTML_EXTENSIONS = new Set(['html', 'htm'])
const MARKDOWN_EXTENSIONS = new Set(['md', 'markdown'])
const CSV_EXTENSIONS = new Set(['csv'])
const XLSX_EXTENSIONS = new Set(['xlsx'])
// Shown as plain text, never in a frame: these are readable as-is, and giving
// them a document context would only invite markup in them to be interpreted.
const TEXT_EXTENSIONS = new Set(['txt', 'json', 'log', 'yaml', 'yml'])

/**
 * How the SDK can show a file in place, or '' when it can only be downloaded.
 *
 * Extension rather than media type: the attachment list a transport returns is
 * a list of workspace paths, and a run that produced `report.html` should offer
 * a preview without the host having to describe every file it wrote.
 *
 * SVG counts as an image because it is rendered through `<img>`, which does not
 * execute script in it. The same bytes in an `<iframe>` would.
 */
export function previewKindFor(name) {
  const base = String(name || '').split('/').pop() || ''
  const dot = base.lastIndexOf('.')
  const extension = dot > 0 ? base.slice(dot + 1).toLowerCase() : ''
  if (IMAGE_EXTENSIONS.has(extension)) return 'image'
  if (HTML_EXTENSIONS.has(extension)) return 'html'
  if (MARKDOWN_EXTENSIONS.has(extension)) return 'markdown'
  if (CSV_EXTENSIONS.has(extension)) return 'csv'
  if (XLSX_EXTENSIONS.has(extension)) return 'xlsx'
  if (TEXT_EXTENSIONS.has(extension)) return 'text'
  return ''
}
