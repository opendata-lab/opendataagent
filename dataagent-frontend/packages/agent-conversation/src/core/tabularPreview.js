export const PREVIEW_MAX_ROWS = 200

const pad2 = (n) => String(n).padStart(2, '0')

function formatCell(value) {
  if (value === null || value === undefined) return ''
  if (value instanceof Date && !Number.isNaN(value.getTime())) {
    const y = value.getUTCFullYear()
    const m = pad2(value.getUTCMonth() + 1)
    const d = pad2(value.getUTCDate())
    const hh = value.getUTCHours()
    const mm = value.getUTCMinutes()
    const ss = value.getUTCSeconds()
    if (hh === 0 && mm === 0 && ss === 0) return `${y}-${m}-${d}`
    return `${y}-${m}-${d} ${pad2(hh)}:${pad2(mm)}:${pad2(ss)}`
  }
  return String(value)
}

function normalizeTable(rawRows, maxRows = PREVIEW_MAX_ROWS) {
  if (!Array.isArray(rawRows) || !rawRows.length) {
    return { columns: [], rows: [], totalRows: 0, truncated: false }
  }
  const headerRaw = Array.isArray(rawRows[0]) ? rawRows[0] : []
  const bodyRaw = rawRows.slice(1)
  const totalRows = bodyRaw.length
  const truncated = totalRows > maxRows
  const shownRaw = truncated ? bodyRaw.slice(0, maxRows) : bodyRaw

  let colCount = headerRaw.length
  for (const row of shownRaw) {
    if (Array.isArray(row) && row.length > colCount) colCount = row.length
  }
  const columns = Array.from({ length: colCount }, (_, idx) => {
    const label = formatCell(headerRaw[idx]).trim()
    return label || `列 ${idx + 1}`
  })
  const rows = shownRaw.map((row) =>
    Array.from({ length: colCount }, (_, idx) => formatCell(Array.isArray(row) ? row[idx] : ''))
  )
  return { columns, rows, totalRows, truncated }
}

/**
 * RFC 4180 CSV parser handling UTF-8 BOM, quoted fields, embedded commas and
 * newlines, and escaped double quotes ("").
 */
export function parseCsvTable(text, maxRows = PREVIEW_MAX_ROWS) {
  const input = String(text ?? '').replace(/^\uFEFF/, '')
  if (!input.trim()) {
    return { columns: [], rows: [], totalRows: 0, truncated: false }
  }

  const parsedRows = []
  let row = []
  let field = ''
  let inQuotes = false

  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i]
    if (inQuotes) {
      if (ch === '"') {
        if (input[i + 1] === '"') {
          field += '"'
          i += 1
        } else {
          inQuotes = false
        }
      } else {
        field += ch
      }
      continue
    }

    if (ch === '"' && field === '') {
      inQuotes = true
    } else if (ch === ',') {
      row.push(field)
      field = ''
    } else if (ch === '\r' || ch === '\n') {
      if (ch === '\r' && input[i + 1] === '\n') i += 1
      row.push(field)
      parsedRows.push(row)
      row = []
      field = ''
    } else {
      field += ch
    }
  }

  if (field !== '' || row.length > 0) {
    row.push(field)
    parsedRows.push(row)
  }

  // Drop trailing empty lines produced by a trailing newline.
  while (parsedRows.length && parsedRows[parsedRows.length - 1].every((cell) => cell === '')) {
    parsedRows.pop()
  }

  return normalizeTable(parsedRows, maxRows)
}

/**
 * Lazily load the single-threaded browser XLSX parser so Excel parsing code
 * stays out of the initial bundle until an .xlsx preview is opened.
 */
export async function parseXlsxWorkbook(blob, maxRows = PREVIEW_MAX_ROWS) {
  const { default: readXlsxFile } = await import('read-excel-file/universal-single-thread')
  const sheets = await readXlsxFile(blob)
  return (Array.isArray(sheets) ? sheets : []).map((entry, idx) => ({
    name: String(entry?.sheet || `Sheet${idx + 1}`),
    ...normalizeTable(entry?.data, maxRows),
  }))
}
