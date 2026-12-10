<template>
  <section class="history">
    <h3>修改历史</h3>
    <p v-if="loading" class="muted">加载中…</p>
    <p v-else-if="!versions.length" class="muted">还没有修改记录，下次修改后开始记录。</p>
    <ol v-else class="history-list">
      <li v-for="(v, index) in versions" :key="v.version_no" class="history-item">
        <button type="button" class="history-head" :aria-expanded="openNo === v.version_no" @click="toggle(v.version_no)">
          <span class="history-no">v{{ v.version_no }}</span>
          <span>{{ sourceText(v) }}</span>
          <span class="muted">{{ v.updated_by || '系统' }} · {{ formatTime(v.created_at) }}</span>
          <el-tag v-if="index === 0" size="small" type="success">当前</el-tag>
        </button>
        <div v-if="openNo === v.version_no" class="history-body">
          <p><strong>{{ v.title }}</strong></p>
          <p class="muted">{{ v.when_text }}</p>
          <p class="muted">{{ detailLine(v) }}</p>
          <p class="read-text">{{ v.body }}</p>
          <dl v-if="metaRows(v).length" class="history-meta">
            <template v-for="row in metaRows(v)" :key="row.label">
              <dt>{{ row.label }}</dt><dd>{{ row.value }}</dd>
            </template>
          </dl>
          <el-button
            v-if="!readonly && index > 0"
            size="small"
            :loading="restoringNo === v.version_no"
            @click="restore(v)"
          >
            恢复此版本
          </el-button>
        </div>
      </li>
    </ol>
  </section>
</template>
<script setup>
import { ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { dataagentApi } from '@/api/dataagent'
import { formatDateTime } from '@/utils/time'

const props = defineProps({
  experienceId: { type: String, required: true },
  readonly: Boolean
})
const emit = defineEmits(['restored'])

const versions = ref([])
const loading = ref(false)
const openNo = ref(null)
const restoringNo = ref(null)
const formatTime = value => formatDateTime(value, '')

const SOURCE_TEXT = {
  baseline: '升级前的内容',
  created: '新建',
  approved: '审核通过',
  edited: '编辑',
  proposal_applied: '通过更新提案',
  disabled: '停用',
  enabled: '恢复启用',
  restored: '恢复到历史版本'
}

function sourceText(v) {
  const text = SOURCE_TEXT[v.source] || v.source
  if (v.source === 'restored' && v.source_ref) return `${text} v${v.source_ref}`
  if (v.source_ref) return `${text}（${v.source_ref}）`
  return text
}

const STATUS_TEXT = { active: '生效', disabled: '已停用' }

function detailLine(v) {
  const scope = v.scope === 'global' ? '全局（所有助手）' : (v.agent_id || '助手')
  return [STATUS_TEXT[v.status] || v.status, scope, v.domain, v.canonical_subject, v.entry_type]
    .filter(Boolean)
    .join(' · ')
}

const META_LABELS = { verified_by: '验证来源', checked_scope: '核对范围', evidence: '证据', source_ref: '出处' }

function metaRows(v) {
  const meta = v.meta || {}
  const rows = Object.entries(META_LABELS)
    .filter(([key]) => meta[key])
    .map(([key, label]) => ({ label, value: String(meta[key]) }))
  const condition = meta.applicability?.condition
  if (condition) rows.push({ label: '适用条件', value: String(condition) })
  return rows
}

function toggle(no) {
  openNo.value = openNo.value === no ? null : no
}

async function load() {
  loading.value = true
  try {
    versions.value = await dataagentApi.listExperienceVersions(props.experienceId) || []
  } catch (error) {
    versions.value = []
    if (!error?.__odwNotified) ElMessage.error(error?.message || '加载修改历史失败')
  } finally {
    loading.value = false
  }
}

async function restore(v) {
  try {
    await ElMessageBox.confirm(`把内容恢复为 v${v.version_no}？当前内容会保留在历史里。`, '恢复历史版本', {
      confirmButtonText: '恢复',
      cancelButtonText: '取消'
    })
  } catch {
    return
  }
  restoringNo.value = v.version_no
  try {
    const restored = await dataagentApi.restoreExperienceVersion(props.experienceId, v.version_no)
    ElMessage.success(`已恢复为 v${v.version_no}，下一次任务开始使用`)
    emit('restored', restored)
  } catch (error) {
    if (!error?.__odwNotified) ElMessage.error(error?.message || '恢复失败，请重试')
  } finally {
    restoringNo.value = null
  }
}

watch(() => props.experienceId, load, { immediate: true })
defineExpose({ load })
</script>
<style scoped>
h3 { margin: 24px 0 8px; font-size: 14px; }
.muted { color: #64748b; }
.history-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 6px; }
.history-item { border: 1px solid #e2e8f0; border-radius: 8px; }
.history-head {
  width: 100%; display: flex; align-items: center; gap: 10px; padding: 8px 12px;
  border: 0; background: none; text-align: left; font-size: 13px; cursor: pointer;
}
.history-no { font-weight: 600; min-width: 28px; }
.history-body { padding: 0 12px 12px; font-size: 13px; }
.history-body p { margin: 4px 0; }
.read-text { line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; }
.history-meta { display: grid; grid-template-columns: 72px minmax(0, 1fr); gap: 4px 12px; margin: 8px 0; color: #475569; }
.history-meta dt { color: #64748b; }
.history-meta dd { margin: 0; overflow-wrap: anywhere; }
</style>
