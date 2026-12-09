/**
 * Trigger a browser file save for bytes already fetched through a transport's
 * `readFile`. Appends the temporary anchor for cross-browser compatibility and
 * always revokes the object URL afterwards.
 *
 * @param {Blob} blob
 * @param {string} filename
 */
export function downloadBlob(blob, filename = 'download') {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = String(filename || 'download')
  anchor.style.display = 'none'
  document.body?.appendChild(anchor)
  try {
    anchor.click()
  } finally {
    anchor.remove()
    URL.revokeObjectURL(url)
  }
}
