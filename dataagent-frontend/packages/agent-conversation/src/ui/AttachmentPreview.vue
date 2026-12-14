<template>
  <div class="dac-preview" part="preview" role="dialog" aria-modal="true" :aria-label="file.name">
    <div class="dac-preview-bar">
      <span class="dac-preview-name">{{ file.name }}</span>
      <button
        v-if="kind === 'markdown' && !loading && !error && text !== null"
        type="button"
        class="dac-preview-toggle"
        data-action="toggle-markdown-source"
        @click="markdownSource = !markdownSource"
      >{{ markdownSource ? '渲染' : '源码' }}</button>
      <!-- Saved through the transport, not a bare link: a browser navigation
           cannot carry the headers a runtime may require, so a plain href
           downloads an error page on any authenticated host. -->
      <button type="button" class="dac-preview-download" @click="download">下载</button>
      <button type="button" class="dac-preview-close" aria-label="关闭预览" @click="$emit('close')">×</button>
    </div>

    <div class="dac-preview-body">
      <p v-if="error" class="dac-preview-error" role="alert">{{ error }}</p>
      <p v-else-if="loading" class="dac-preview-loading">加载中…</p>
      <img v-else-if="kind === 'image' && objectUrl" class="dac-preview-image" :src="objectUrl" :alt="file.name" />
      <pre v-else-if="kind === 'text' && text !== null" class="dac-preview-text">{{ text }}</pre>
      <template v-else-if="kind === 'markdown' && text !== null">
        <pre v-if="markdownSource" class="dac-preview-text">{{ text }}</pre>
        <div v-else class="dac-preview-markdown" v-html="renderedMarkdown" />
      </template>
      <template v-else-if="(kind === 'csv' || kind === 'xlsx') && activeSheet">
        <div v-if="kind === 'xlsx' && sheets.length" class="dac-preview-tabs" role="tablist" aria-label="工作表">
          <button
            v-for="(sheet, idx) in sheets"
            :key="`${sheet.name}-${idx}`"
            type="button"
            role="tab"
            class="dac-preview-tab"
            :class="{ 'is-active': idx === activeSheetIndex }"
            :aria-selected="idx === activeSheetIndex"
            @click="activeSheetIndex = idx"
          >{{ sheet.name }}</button>
        </div>
        <p v-if="activeSheet.truncated" class="dac-preview-notice">
          仅展示前 {{ PREVIEW_MAX_ROWS }} 行（共 {{ activeSheet.totalRows }} 行），完整数据请下载查看。
        </p>
        <p v-if="!activeSheet.columns.length" class="dac-preview-empty">暂无表格数据</p>
        <div v-else class="dac-preview-table-wrap">
          <table class="dac-preview-table">
            <thead>
              <tr>
                <th class="dac-preview-row-num">#</th>
                <th v-for="(col, colIdx) in activeSheet.columns" :key="colIdx">{{ col }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, rowIdx) in activeSheet.rows" :key="rowIdx">
                <td class="dac-preview-row-num">{{ rowIdx + 1 }}</td>
                <td v-for="(cell, cellIdx) in row" :key="cellIdx">{{ cell }}</td>
              </tr>
              <tr v-if="!activeSheet.rows.length">
                <td :colspan="activeSheet.columns.length + 1" class="dac-preview-empty-cell">暂无数据行</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
      <p v-else-if="(kind === 'csv' || kind === 'xlsx') && !loading" class="dac-preview-empty">工作簿为空</p>
      <!-- `sandbox` with no tokens is the whole point: the document gets an
           opaque origin and no script execution. Generated HTML is content, not
           code — granting allow-scripts and allow-same-origin together would be
           the same as not sandboxing it, since the frame could then reach back
           into this page. -->
      <iframe
        v-else-if="kind === 'html' && text !== null"
        class="dac-preview-frame"
        sandbox=""
        :srcdoc="text"
        :title="file.name"
      />
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { previewKindFor } from '../core/previewKind.js'
import { parseMarkdown } from '../core/message.js'
import { PREVIEW_MAX_ROWS, parseCsvTable, parseXlsxWorkbook } from '../core/tabularPreview.js'
import { downloadBlob } from '../utils/fileDownload.js'

const UNSAFE_HREF_RE = /^\s*(?:javascript|vbscript|data):/i
const sanitizeMarkdownHtml = (html) =>
  String(html || '').replace(/<a\s+href="([^"]*)"/gi, (match, href) => (UNSAFE_HREF_RE.test(href) ? '<a' : match))

const props = defineProps({
  file: { type: Object, required: true },
  readFile: { type: Function, required: true },
})

defineEmits(['close'])

const loading = ref(false)
const error = ref('')
const objectUrl = ref('')
const text = ref(null)
const markdownSource = ref(false)
const sheets = ref([])
const activeSheetIndex = ref(0)
let loadSeq = 0
let unmounted = false

const path = computed(() => String(props.file?.relPath || props.file?.name || ''))
const kind = computed(() => previewKindFor(path.value))
const activeSheet = computed(() => sheets.value[activeSheetIndex.value] || null)
const renderedMarkdown = computed(() => (
  kind.value === 'markdown' && text.value !== null
    ? sanitizeMarkdownHtml(parseMarkdown(text.value))
    : ''
))

const release = () => {
  if (objectUrl.value) {
    URL.revokeObjectURL(objectUrl.value)
    objectUrl.value = ''
  }
  text.value = null
  markdownSource.value = false
  sheets.value = []
  activeSheetIndex.value = 0
}

const load = async () => {
  const seq = ++loadSeq
  release()
  error.value = ''
  if (!kind.value) {
    error.value = '这种文件暂不支持预览，请下载后查看'
    return
  }

  loading.value = true
  const reader = props.readFile
  const targetPath = path.value
  const targetKind = kind.value
  try {
    const blob = await reader(targetPath)
    if (unmounted || seq !== loadSeq) return
    if (targetKind === 'image') {
      objectUrl.value = URL.createObjectURL(blob)
    } else if (targetKind === 'xlsx') {
      const parsedSheets = await parseXlsxWorkbook(blob, PREVIEW_MAX_ROWS)
      if (unmounted || seq !== loadSeq) return
      sheets.value = parsedSheets
      activeSheetIndex.value = 0
    } else if (targetKind === 'csv') {
      const content = await blob.text()
      if (unmounted || seq !== loadSeq) return
      sheets.value = [{ name: 'CSV', ...parseCsvTable(content, PREVIEW_MAX_ROWS) }]
      activeSheetIndex.value = 0
    } else {
      const content = await blob.text()
      if (unmounted || seq !== loadSeq) return
      text.value = content
    }
  } catch (cause) {
    if (unmounted || seq !== loadSeq) return
    error.value = cause?.message || '预览加载失败'
  } finally {
    if (!unmounted && seq === loadSeq) loading.value = false
  }
}

/** Save the file, fetching it through the transport so auth headers apply. */
const download = async () => {
  const reader = props.readFile
  const targetPath = path.value
  const filename = String(props.file?.name || targetPath.split('/').pop() || 'download')
  try {
    const blob = await reader(targetPath)
    downloadBlob(blob, filename)
  } catch (cause) {
    if (!unmounted) error.value = cause?.message || '下载失败'
  }
}

watch(path, load, { immediate: true })

// An object URL holds its blob alive until revoked; closing enough previews
// without this is a straightforward way to leak a session's worth of images.
onBeforeUnmount(() => {
  unmounted = true
  loadSeq += 1
  release()
})
</script>

<style>
.dac-preview {
  position: absolute;
  inset: 12px;
  z-index: 2;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--dac-border-color, #e2e8f0);
  border-radius: var(--dac-input-radius, 10px);
  background: var(--dac-preview-bg, #ffffff);
  box-shadow: 0 16px 48px rgb(15 23 42 / 22%);
  overflow: hidden;
}
.dac-preview-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--dac-border-color, #e2e8f0);
  font-size: 13px;
}
.dac-preview-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dac-preview-toggle {
  padding: 2px 8px;
  border: 1px solid var(--dac-border-color, #cbd5e1);
  border-radius: 6px;
  background: transparent;
  color: var(--dac-text-color, #334155);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.dac-preview-toggle:hover { background: #f1f5f9; }
.dac-preview-download {
  border: none;
  background: transparent;
  color: var(--dac-primary, #10b981);
  font: inherit;
  cursor: pointer;
}
.dac-preview-text {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}
.dac-preview-close {
  border: none;
  background: transparent;
  color: inherit;
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}
.dac-preview-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 12px;
}
.dac-preview-image { max-width: 100%; }
.dac-preview-frame {
  width: 100%;
  height: 100%;
  min-height: 320px;
  border: none;
  background: #ffffff;
}
.dac-preview-error { color: var(--dac-error-color, #b91c1c); }
.dac-preview-loading,
.dac-preview-empty { color: var(--dac-text-muted, #64748b); font-size: 13px; }
.dac-preview-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
  border-bottom: 1px solid var(--dac-border-color, #e2e8f0);
  padding-bottom: 8px;
}
.dac-preview-tab {
  padding: 4px 10px;
  border: 1px solid var(--dac-border-color, #e2e8f0);
  border-radius: 6px;
  background: #f8fafc;
  color: var(--dac-text-muted, #475569);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.dac-preview-tab.is-active {
  border-color: var(--dac-primary, #10b981);
  background: color-mix(in srgb, var(--dac-primary, #10b981) 12%, #ffffff);
  color: var(--dac-primary, #047857);
  font-weight: 600;
}
.dac-preview-notice {
  margin: 0 0 10px;
  padding: 6px 10px;
  border-radius: 6px;
  background: #fffbeb;
  color: #92400e;
  font-size: 12px;
}
.dac-preview-table-wrap {
  overflow: auto;
  border: 1px solid var(--dac-border-color, #e2e8f0);
  border-radius: 8px;
}
.dac-preview-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.dac-preview-table th,
.dac-preview-table td {
  padding: 6px 10px;
  border-bottom: 1px solid #edf2f7;
  border-right: 1px solid #edf2f7;
  text-align: left;
  vertical-align: top;
  white-space: pre-wrap;
  word-break: break-word;
}
.dac-preview-table th {
  position: sticky;
  top: 0;
  background: #f8fafc;
  color: #475569;
  font-weight: 600;
  white-space: nowrap;
}
.dac-preview-row-num {
  width: 36px;
  color: #94a3b8;
  text-align: right;
  user-select: none;
}
.dac-preview-empty-cell {
  text-align: center;
  color: #94a3b8;
}
.dac-preview-markdown {
  font-size: 14px;
  line-height: 1.7;
  color: var(--dac-text-color, #0f172a);
  word-break: break-word;
}
.dac-preview-markdown h1,
.dac-preview-markdown h2,
.dac-preview-markdown h3 { margin: 14px 0 8px; line-height: 1.35; }
.dac-preview-markdown h1 { font-size: 20px; }
.dac-preview-markdown h2 { font-size: 17px; }
.dac-preview-markdown h3 { font-size: 15px; }
.dac-preview-markdown p { margin: 0 0 10px; }
.dac-preview-markdown ul,
.dac-preview-markdown ol { margin: 0 0 10px; padding-left: 22px; }
.dac-preview-markdown pre {
  margin: 0 0 10px;
  padding: 10px 14px;
  border-radius: 8px;
  background: #f3f7fb;
  overflow-x: auto;
  font-size: 12px;
}
.dac-preview-markdown code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  padding: 1px 5px;
  border-radius: 4px;
  background: #f1f5f9;
}
.dac-preview-markdown pre code { padding: 0; background: transparent; }
.dac-preview-markdown table { border-collapse: collapse; width: 100%; margin: 10px 0; }
.dac-preview-markdown th,
.dac-preview-markdown td { border: 1px solid #dbe3ef; padding: 6px 10px; font-size: 13px; }
.dac-preview-markdown th { background: #f8fafc; font-weight: 600; }
.dac-preview-markdown blockquote {
  margin: 0 0 10px;
  padding: 4px 12px;
  border-left: 3px solid #cbd5e1;
  color: #475569;
}
</style>
