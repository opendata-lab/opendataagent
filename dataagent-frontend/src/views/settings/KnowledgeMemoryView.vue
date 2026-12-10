<template>
  <section class="library-view">
    <header class="library-head">
      <div>
        <h1>知识</h1>
        <p class="muted">管理员添加的知识立即生效；每日总结提炼的候选需审核后生效。</p>
      </div>
      <div class="head-actions">
        <el-button :disabled="exporting" @click="openExportDialog">导出评估</el-button>
        <el-button @click="openManualDigestDialog">手动总结</el-button>
        <el-button type="primary" @click="openDrawer(null, true)">新增知识</el-button>
      </div>
    </header>
    <p v-if="flagsLoaded" class="deployment-note">
      注入{{ injectionEnabled ? '已开启' : '未开启' }} · 每日总结{{ digestEnabled ? '已开启' : '未开启' }}
    </p>
    <el-tabs v-model="status">
      <el-tab-pane label="生效" name="active" />
      <el-tab-pane :label="`待审核${pendingKnowledgeCount ? ` ${pendingKnowledgeCount}` : ''}`" name="pending" />
      <el-tab-pane label="已停用" name="disabled" />
    </el-tabs>
    <div class="filters">
      <el-select v-model="target" aria-label="范围" placeholder="全部范围" clearable filterable>
        <el-option label="全局" value="global" />
        <el-option v-for="agent in agents" :key="agent.agent_id" :label="agent.name" :value="agent.agent_id" />
      </el-select>
      <el-input v-model="keyword" clearable placeholder="搜索标题、适用场景或正文" aria-label="搜索标题、适用场景或正文" />
      <span class="muted count">共 {{ total }} 条</span>
    </div>
    <el-alert v-if="loadError" type="error" :closable="false" show-icon>
      <template #title>{{ loadError }} <el-button link @click="load">重新加载</el-button></template>
    </el-alert>
    <div v-loading="loading" class="library-content">
      <div v-if="status === 'pending' && items.length" class="review-layout">
        <aside class="review-queue" aria-label="待审核队列">
          <div class="queue-head">待审核 {{ total }} 条</div>
          <button
            v-for="item in items"
            :key="item.experience_id"
            :aria-current="selectedId === item.experience_id ? 'true' : undefined"
            @click="selectCandidate(item)"
          >
            <div class="queue-item-head">
              <el-tag size="small" :type="operationMeta(item.operation).tagType">
                {{ operationMeta(item.operation).label }}
              </el-tag>
              <strong>{{ item.title }}</strong>
            </div>
            <span>{{ scopeName(item) }} · {{ formatDate(item.created_at) }}</span>
          </button>
        </aside>
        <div v-if="selected" class="review-editor" :class="{ 'is-compare': selectedOperation === 'update' }" :key="selectedId">
          <div class="proposal-head">
            <el-tag :type="selectedOpMeta.tagType">{{ selectedOpMeta.label }}</el-tag>
            <el-tag v-if="selectedVerifiedBy" type="info" effect="plain">
              验证来源：{{ formatVerifiedBy(selectedVerifiedBy) }}
            </el-tag>
          </div>
          <div v-if="selectedOperation === 'update'" class="proposal-compare">
            <section class="target-entry-card" aria-label="目标条目">
              <h3>当前生效条目（将被更新）</h3>
              <template v-if="selected.target_item">
                <div class="target-title">{{ selected.target_item.title }}</div>
                <p v-if="selected.target_item.domain || selected.target_item.canonical_subject" class="target-taxonomy muted">
                  {{ [selected.target_item.domain, selected.target_item.canonical_subject].filter(Boolean).join(' / ') }}
                </p>
                <div class="target-label">适用场景</div>
                <p class="target-text">{{ selected.target_item.when_text || '尚未填写' }}</p>
                <div class="target-label">内容</div>
                <p class="target-text">{{ selected.target_item.body }}</p>
              </template>
              <el-alert v-else type="warning" :closable="false" title="未找到目标条目，可能已被删除" />
            </section>
            <section class="proposal-form-pane" aria-label="提案新内容">
              <h3>提案新内容</h3>
              <ExperienceFields
                ref="reviewFields"
                v-model="reviewForm"
                :agents="agents"
                :source="selected.source || 'digest'"
              />
            </section>
          </div>
          <div v-else-if="selectedOperation === 'deprecate'" class="proposal-deprecate">
            <section class="target-entry-card is-deprecate" aria-label="目标条目">
              <h3>目标条目（将被停用）</h3>
              <template v-if="selected.target_item">
                <div class="target-title">{{ selected.target_item.title }}</div>
                <p v-if="selected.target_item.domain || selected.target_item.canonical_subject" class="target-taxonomy muted">
                  {{ [selected.target_item.domain, selected.target_item.canonical_subject].filter(Boolean).join(' / ') }}
                </p>
                <div class="target-label">适用场景</div>
                <p class="target-text">{{ selected.target_item.when_text || '尚未填写' }}</p>
                <div class="target-label">内容</div>
                <p class="target-text">{{ selected.target_item.body }}</p>
              </template>
              <el-alert v-else type="warning" :closable="false" title="未找到目标条目，可能已被删除" />
            </section>
            <section class="deprecate-reason-card" aria-label="停用原因">
              <h3>停用原因</h3>
              <div class="target-title">{{ selected.title }}</div>
              <p v-if="selected.when_text" class="target-taxonomy muted">{{ selected.when_text }}</p>
              <p class="target-text">{{ selected.body }}</p>
            </section>
          </div>
          <ExperienceFields
            v-else
            ref="reviewFields"
            v-model="reviewForm"
            :agents="agents"
            :source="selected.source || 'digest'"
          />
          <section v-if="selectedEvidence || selectedVerifiedBy" class="proposal-evidence" aria-label="验证证据">
            <h3>验证依据</h3>
            <p v-if="selectedVerifiedBy" class="muted">验证来源：{{ formatVerifiedBy(selectedVerifiedBy) }}</p>
            <p v-if="selectedEvidence" class="target-text">{{ selectedEvidence }}</p>
          </section>
          <ExperienceSources :item="selected" :digest-agent-id="digestAgentId" />
          <div class="review-actions">
            <div>
              <el-button :disabled="acting" @click="changeStatus(selected, 'disabled')">忽略</el-button>
              <el-button link type="danger" :disabled="acting" @click="remove(selected)">删除</el-button>
            </div>
            <div class="review-actions-right">
              <el-button v-if="selectedOperation !== 'deprecate'" :disabled="acting" @click="savePending">保存修改</el-button>
              <el-button
                :type="selectedOperation === 'deprecate' ? 'danger' : 'primary'"
                :loading="acting"
                @click="approve"
              >
                {{ selectedOpMeta.approveLabel }}
              </el-button>
            </div>
          </div>
        </div>
      </div>
      <el-table
        v-else-if="status !== 'pending'"
        :data="items"
        @row-click="row => openDrawer(row, false)"
        class="entry-table"
        :empty-text="status === 'active' ? '还没有生效的知识' : '没有已停用的知识'"
      >
        <el-table-column label="标题 / 适用场景" min-width="280">
          <template #default="{ row }">
            <div class="entry-title">{{ row.title }}</div>
            <div class="entry-condition">{{ row.when_text }}</div>
          </template>
        </el-table-column>
        <el-table-column label="来源" width="110">
          <template #default="{ row }">
            <span class="muted">{{ row.source === 'digest' ? '每日总结' : '管理员添加' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="作用于" min-width="140">
          <template #default="{ row }">
            <span class="muted">{{ scopeName(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="修改时间" width="110">
          <template #default="{ row }">
            <span class="muted">{{ formatDate(row.updated_at) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="{ row }">
            <div class="row-actions" @click.stop>
              <el-button link type="primary" @click="openDrawer(row, true)">编辑</el-button>
              <el-dropdown trigger="click" @command="command => handleCommand(command, row)">
                <el-button text :icon="MoreFilled" aria-label="更多操作" :disabled="acting" />
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="toggle">{{ row.status === 'active' ? '停用' : '恢复' }}</el-dropdown-item>
                    <el-dropdown-item v-if="row.scope !== 'global'" command="promote">提升为全局</el-dropdown-item>
                    <el-dropdown-item command="delete" divided>删除</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <el-empty
        v-else-if="!loading && !loadError"
        :description="target || keyword ? '没有符合筛选条件的待审核知识' : '全部审核完了，每日总结会带来新的候选。'"
      />
    </div>
    <el-pagination
      v-if="total > pageSize"
      v-model:current-page="page"
      :page-size="pageSize"
      :total="total"
      layout="prev, pager, next, total"
    />
    <ExperienceDrawer
      v-model="drawerOpen"
      :item="drawerItem"
      :editing="drawerEditing"
      :agents="agents"
      :digest-agent-id="digestAgentId"
      @saved="reloadAfterAction"
      @edit="drawerEditing = true"
      @delete="remove"
      @change="({ item, changes }) => changeStatus(item, changes.status, changes)"
    />
    <el-dialog
      v-model="digestDialogOpen"
      title="手动总结"
      width="540px"
      destroy-on-close
    >
      <el-form label-position="top" @submit.prevent>
        <el-form-item label="总结方式">
          <el-radio-group v-model="digestMode">
            <el-radio-button label="day">按日期</el-radio-button>
            <el-radio-button label="topics">按会话 ID</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <template v-if="digestMode === 'day'">
          <el-form-item label="业务日期">
            <el-date-picker
              v-model="digestDay"
              type="date"
              value-format="YYYY-MM-DD"
              :clearable="false"
              :disabled-date="isFutureCalendarDate"
              placeholder="选择日期"
            />
          </el-form-item>
          <el-form-item label="目标助手">
            <el-select v-model="digestAgentTarget" filterable placeholder="选择助手" style="width: 100%">
              <el-option
                v-for="agent in digestSelectableAgents"
                :key="agent.agent_id"
                :label="agent.name"
                :value="agent.agent_id"
              />
              <el-option label="全部助手" :value="ALL_ASSISTANTS_VALUE" />
            </el-select>
          </el-form-item>
        </template>
        <template v-else>
          <el-form-item label="会话 ID 列表">
            <el-input
              v-model="digestTopicsInput"
              type="textarea"
              :rows="4"
              placeholder="粘贴会话 ID，支持换行、空格或逗号分隔"
            />
            <div class="digest-hint">
              已识别 {{ parsedDigestTopicIds.length }} 条（自动去重）
            </div>
          </el-form-item>
        </template>
      </el-form>
      <div v-if="digestResult" class="digest-result">
        <div v-if="digestResult.runs.length" class="digest-result-group">
          <h4>已发起总结（{{ digestResult.runs.length }}）</h4>
          <ul>
            <li v-for="run in digestResult.runs" :key="run.topic_id">
              <span>{{ agentName(run.agent_id) }} · 共 {{ run.source_task_count }} 个任务</span>
              <el-link type="primary" @click="openDigestRun(run)">查看总结会话</el-link>
            </li>
          </ul>
        </div>
        <div v-if="digestResult.skipped.length" class="digest-result-group">
          <h4>已跳过（{{ digestResult.skipped.length }}）</h4>
          <ul>
            <li v-for="(skip, idx) in digestResult.skipped" :key="`${skip.topic_id || skip.agent_id || idx}-${skip.reason}`">
              <span>{{ skip.topic_id || agentName(skip.agent_id) }}</span>
              <span class="muted">{{ formatSkipReason(skip.reason) }}</span>
            </li>
          </ul>
        </div>
        <p v-if="!digestResult.runs.length && !digestResult.skipped.length" class="muted">
          没有符合条件的已完成任务。
        </p>
      </div>
      <template #footer>
        <el-button @click="digestDialogOpen = false">关闭</el-button>
        <el-button
          type="primary"
          :loading="digestSubmitting"
          :disabled="digestSubmitting || !canSubmitManualDigest"
          @click="submitManualDigest"
        >
          开始总结
        </el-button>
      </template>
    </el-dialog>
    <el-dialog
      v-model="exportDialogOpen"
      title="导出评估"
      width="420px"
      destroy-on-close
    >
      <el-form label-position="top" @submit.prevent>
        <el-form-item label="日期范围">
          <el-date-picker
            v-model="exportDateRange"
            type="daterange"
            value-format="YYYY-MM-DD"
            range-separator="至"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            :clearable="false"
            style="width: 100%"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="exportDialogOpen = false">取消</el-button>
        <el-button
          type="primary"
          :loading="exporting"
          :disabled="exporting || !canSubmitExport"
          @click="exportDigestRuns"
        >
          导出 JSON
        </el-button>
      </template>
    </el-dialog>
  </section>
</template>
<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { MoreFilled } from '@element-plus/icons-vue'
import { dataagentApi } from '@/api/dataagent'
import ExperienceFields from '@/components/experience/ExperienceFields.vue'
import ExperienceSources from '@/components/experience/ExperienceSources.vue'
import { formatDate as formatCalendarDate } from '@/utils/time'
import ExperienceDrawer from '@/components/experience/ExperienceDrawer.vue'
import { entryForm, entryPayload } from '@/components/experience/entryForm'
import {
  DIGEST_AGENT_ID,
  defaultExportDateRange,
  defaultYesterdayDate,
  digestConversationLocation,
  formatSkipReason,
  parseTopicIdsInput
} from '@/components/experience/digestRuns'
import { pendingKnowledgeCount, refreshPendingKnowledgeCount } from '@/composables/experienceCounts'

const ALL_ASSISTANTS_VALUE = '__all__'
const OPERATION_META = Object.freeze({
  add: { label: '新增', tagType: 'success', approveLabel: '通过并生效' },
  update: { label: '更新', tagType: 'warning', approveLabel: '通过并更新' },
  deprecate: { label: '停用', tagType: 'danger', approveLabel: '通过并停用目标' }
})
const VERIFIED_BY_LABELS = Object.freeze({
  tool: '工具实测',
  user: '用户确认',
  authoritative_doc: '权威文档',
  both: '工具与用户确认'
})

function operationMeta(op) {
  return OPERATION_META[op] || OPERATION_META.add
}

function formatVerifiedBy(value) {
  return VERIFIED_BY_LABELS[value] || value || ''
}

const route = useRoute()
const router = useRouter()
const initialStatus = ['active', 'pending', 'disabled'].includes(String(route.query.status || ''))
  ? String(route.query.status)
  : 'active'

const status = ref(initialStatus)
const target = ref(String(route.query.agent_id || ''))
const keyword = ref('')
const search = ref('')
const page = ref(1)
const pageSize = 20
const items = ref([])
const total = ref(0)
const agents = ref([])
const selectedId = ref('')
const reviewForm = ref(entryForm(null))
const reviewFields = ref()
const loading = ref(false)
const loadError = ref('')
const acting = ref(false)
const injectionEnabled = ref(false)
const digestEnabled = ref(false)
const flagsLoaded = ref(false)
const digestAgentId = ref('')
const drawerOpen = ref(false)
const drawerItem = ref(null)
const drawerEditing = ref(false)

const digestDialogOpen = ref(false)
const digestMode = ref('day')
const digestDay = ref(defaultYesterdayDate())
const digestAgentTarget = ref('')
const digestTopicsInput = ref('')
const digestSubmitting = ref(false)
const digestResult = ref(null)
const exportDialogOpen = ref(false)
const exportDateRange = ref([])
const exporting = ref(false)

const selected = computed(() => items.value.find(item => item.experience_id === selectedId.value))
const selectedOperation = computed(() => {
  const op = selected.value?.operation
  return op && OPERATION_META[op] ? op : 'add'
})
const selectedOpMeta = computed(() => operationMeta(selectedOperation.value))
const selectedVerifiedBy = computed(() => selected.value?.verified_by || selected.value?.meta?.verified_by || '')
const selectedEvidence = computed(() => String(selected.value?.meta?.evidence || '').trim())
const canSubmitExport = computed(() => (
  Array.isArray(exportDateRange.value)
  && exportDateRange.value.length === 2
  && Boolean(exportDateRange.value[0])
  && Boolean(exportDateRange.value[1])
  && exportDateRange.value[0] <= exportDateRange.value[1]
))
const digestSelectableAgents = computed(() => {
  const excluded = digestAgentId.value || DIGEST_AGENT_ID
  return agents.value.filter(a => a.agent_id && a.agent_id !== excluded)
})
const parsedDigestTopicIds = computed(() => parseTopicIdsInput(digestTopicsInput.value))
const canSubmitManualDigest = computed(() => {
  if (digestMode.value === 'day') {
    return Boolean(digestDay.value && digestAgentTarget.value)
  }
  return parsedDigestTopicIds.value.length > 0
})
let sequence = 0
let timer

const agentName = id => agents.value.find(a => a.agent_id === id)?.name || id || '未知助手'
const scopeName = item => item.scope === 'global'
  ? '全局'
  : agentName(item.agent_id)
const formatDate = value => formatCalendarDate(value, { format: 'MM-DD', fallback: '' })

function isFutureCalendarDate(dateObj) {
  const today = new Date()
  const endOfToday = new Date(today.getFullYear(), today.getMonth(), today.getDate(), 23, 59, 59, 999)
  return dateObj.getTime() > endOfToday.getTime()
}

function defaultDigestAgentSelection() {
  const list = digestSelectableAgents.value
  if (target.value && target.value !== 'global' && list.some(a => a.agent_id === target.value)) {
    return target.value
  }
  return list[0]?.agent_id || ALL_ASSISTANTS_VALUE
}

function openManualDigestDialog() {
  digestMode.value = 'day'
  digestDay.value = defaultYesterdayDate()
  digestAgentTarget.value = defaultDigestAgentSelection()
  digestTopicsInput.value = ''
  digestResult.value = null
  digestDialogOpen.value = true
}

function openDigestRun(run) {
  const targetAgent = digestResult.value?.digest_agent_id || digestAgentId.value || DIGEST_AGENT_ID
  digestDialogOpen.value = false
  router.push(digestConversationLocation(run.topic_id, targetAgent))
}

async function submitManualDigest() {
  if (digestSubmitting.value || !canSubmitManualDigest.value) return
  digestSubmitting.value = true
  try {
    const payload = digestMode.value === 'day'
      ? (digestAgentTarget.value === ALL_ASSISTANTS_VALUE
        ? { day: digestDay.value }
        : { day: digestDay.value, agent_id: digestAgentTarget.value })
      : { topic_ids: parsedDigestTopicIds.value }
    const res = await dataagentApi.createExperienceDigestRuns(payload)
    digestResult.value = {
      runs: Array.isArray(res?.runs) ? res.runs : [],
      skipped: Array.isArray(res?.skipped) ? res.skipped : [],
      digest_agent_id: res?.digest_agent_id || digestAgentId.value || DIGEST_AGENT_ID
    }
    if (digestResult.value.runs.length) {
      ElMessage.success(`已发起 ${digestResult.value.runs.length} 个总结任务`)
    } else if (digestResult.value.skipped.length) {
      ElMessage.warning(formatSkipReason(digestResult.value.skipped[0].reason))
    } else {
      ElMessage.warning('没有符合条件的已完成任务')
    }
  } catch (error) {
    if (!error?.__odwNotified) ElMessage.error(error?.message || '发起总结失败，请重试')
  } finally {
    digestSubmitting.value = false
  }
}

function openExportDialog() {
  const { from, to } = defaultExportDateRange()
  exportDateRange.value = [from, to]
  exportDialogOpen.value = true
}

async function exportDigestRuns() {
  if (exporting.value) return
  const fallback = defaultExportDateRange()
  const [from, to] = Array.isArray(exportDateRange.value) && exportDateRange.value.length === 2
    ? exportDateRange.value
    : [fallback.from, fallback.to]
  if (!from || !to || from > to) return
  exporting.value = true
  try {
    const params = { from, to }
    if (target.value && target.value !== 'global') {
      params.agent_id = target.value
    }
    const payload = await dataagentApi.exportExperienceDigestRuns(params)
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `digest-runs-eval-${from}_${to}.json`
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
    exportDialogOpen.value = false
    ElMessage.success('已导出评估数据')
  } catch (error) {
    if (!error?.__odwNotified) ElMessage.error(error?.message || '导出失败，请重试')
  } finally {
    exporting.value = false
  }
}

function selectCandidate(item) {
  selectedId.value = item.experience_id
  reviewForm.value = entryForm(item)
}

function openDrawer(item, editing) {
  drawerItem.value = item
  drawerEditing.value = editing
  drawerOpen.value = true
}

async function load() {
  const current = ++sequence
  loading.value = true
  loadError.value = ''
  try {
    const params = { status: status.value, page: page.value, page_size: pageSize, keyword: search.value }
    if (target.value === 'global') params.scope = 'global'
    else if (target.value) {
      params.scope = 'agent'
      params.agent_id = target.value
    }
    const data = await dataagentApi.listExperiences(params)
    if (sequence !== current) return
    items.value = data.items
    total.value = data.total
    injectionEnabled.value = data.injection_enabled
    digestEnabled.value = data.digest_enabled
    digestAgentId.value = data.digest_agent_id
    flagsLoaded.value = true
    if (page.value > 1 && !items.value.length) {
      page.value--
      return
    }
    const candidate = items.value.find(item => item.experience_id === selectedId.value) || items.value[0]
    if (candidate) selectCandidate(candidate)
    else selectedId.value = ''
  } catch (error) {
    if (sequence === current) {
      items.value = []
      total.value = 0
      loadError.value = error?.message || '加载失败，请重试'
    }
  } finally {
    if (sequence === current) loading.value = false
  }
}

async function reloadAfterAction() {
  await Promise.all([load(), refreshPendingKnowledgeCount()])
}

function handleCommand(command, item) {
  if (command === 'delete') return remove(item)
  if (command === 'promote') return changeStatus(item, item.status, { scope: 'global', agent_id: null })
  return changeStatus(item, item.status === 'active' ? 'disabled' : 'active')
}

async function changeStatus(item, nextStatus, fields = {}) {
  if (acting.value) return
  acting.value = true
  try {
    await dataagentApi.updateExperience(item.experience_id, { ...fields, status: nextStatus })
    drawerOpen.value = false
    const successMessage = fields.review_decision === 'retired'
      ? '已停用目标知识'
      : nextStatus === 'active'
        ? item.operation === 'update' && item.status === 'pending'
          ? '已更新目标知识，下一次任务开始使用'
          : '已生效，下一次任务开始使用'
        : item.status === 'pending'
          ? '已忽略'
          : '已停用'
    ElMessage.success(successMessage)
    await reloadAfterAction()
  } catch (error) {
    if (!error?.__odwNotified) ElMessage.error(error?.message || '操作失败，请重试')
  } finally {
    acting.value = false
  }
}

async function savePending() {
  if (acting.value || !selected.value || selectedOperation.value === 'deprecate' || !await reviewFields.value?.validate()) return
  acting.value = true
  try {
    await dataagentApi.updateExperience(selected.value.experience_id, entryPayload(reviewForm.value))
    ElMessage.success('已保存修改')
    await reloadAfterAction()
  } catch (error) {
    if (!error?.__odwNotified) ElMessage.error(error?.message || '保存失败，请重试')
  } finally {
    acting.value = false
  }
}

async function approve() {
  if (!selected.value) return
  if (selectedOperation.value === 'deprecate') {
    await changeStatus(selected.value, 'disabled', { review_decision: 'retired' })
    return
  }
  if (!await reviewFields.value?.validate()) return
  await changeStatus(selected.value, 'active', entryPayload(reviewForm.value))
}

async function remove(item) {
  if (acting.value) return
  try {
    await ElMessageBox.confirm(`删除「${item.title}」后无法恢复。`, '删除条目', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning'
    })
  } catch {
    return
  }
  acting.value = true
  try {
    await dataagentApi.deleteExperience(item.experience_id)
    drawerOpen.value = false
    await reloadAfterAction()
    ElMessage.success('已删除')
  } catch (error) {
    if (!error?.__odwNotified) ElMessage.error(error?.message || '删除失败，请重试')
  } finally {
    acting.value = false
  }
}

watch(keyword, value => {
  clearTimeout(timer)
  timer = setTimeout(() => { search.value = value.trim() }, 250)
})
watch([status, target, search], () => {
  if (page.value !== 1) page.value = 1
  else load()
})
watch(page, load)

onMounted(async () => {
  load()
  refreshPendingKnowledgeCount()
  try {
    const data = await dataagentApi.listAgentProfiles()
    agents.value = data
  } catch (error) {
    ElMessage.error(error?.message || '助手列表加载失败，请刷新页面')
  }
})
onBeforeUnmount(() => {
  sequence++
  clearTimeout(timer)
})
</script>
<style scoped>
.library-view { color: #1f2d3d; }
.library-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; padding: 0 0 12px; }
.head-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.digest-hint { margin-top: 6px; font-size: 12px; color: #64748b; }
.digest-result { margin-top: 16px; padding-top: 12px; border-top: 1px solid #eef2f8; }
.digest-result-group + .digest-result-group { margin-top: 12px; }
.digest-result h4 { margin: 0 0 8px; font-size: 13px; font-weight: 600; color: #1f2d3d; }
.digest-result ul { list-style: none; padding: 0; margin: 0; }
.digest-result li { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 6px 0; border-bottom: 1px solid #f1f5f9; font-size: 13px; }
h1 { font-size: 18px; line-height: 1.4; margin: 0 0 4px; font-weight: 600; }
.library-head p { margin: 0; font-size: 13px; color: #6b7280; }
.muted, .deployment-note { color: #64748b; }
.deployment-note { margin: 0 0 12px; font-size: 12px; }
.filters { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin: 16px 0; }
.filters .el-select { width: 180px; }
.filters .el-input { width: 280px; }
.count { margin-left: auto; font-size: 12px; }
.library-content { min-height: 240px; }
.entry-title, .entry-condition { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.entry-title { color: #1f2d3d; font-weight: 500; }
.entry-condition { color: #64748b; font-size: 12px; margin-top: 3px; }
.entry-table :deep(.el-table__row) { cursor: pointer; }
.entry-table :deep(.el-table__cell) { padding: 14px 0; }
.row-actions { display: flex; align-items: center; gap: 8px; }
.review-layout { display: grid; grid-template-columns: 260px minmax(0, 1fr); background: #fff; border: 1px solid #dbe3ef; border-radius: 8px; }
.review-queue { border-right: 1px solid #dbe3ef; }
.queue-head { padding: 16px; font-size: 13px; color: #64748b; border-bottom: 1px solid #eef2f8; }
.review-queue button { display: block; text-align: left; border: 0; border-bottom: 1px solid #eef2f8; background: #fff; padding: 16px; width: 100%; cursor: pointer; color: #1f2d3d; }
.review-queue button:hover { background: #f4f7fb; }
.review-queue button[aria-current] { background: #eff6ff; }
.review-queue strong { display: block; font-size: 13px; line-height: 1.6; font-weight: 500; overflow-wrap: anywhere; }
.review-queue button > span { display: block; color: #64748b; font-size: 12px; margin-top: 5px; }
.queue-item-head { display: flex; align-items: flex-start; gap: 6px; }
.queue-item-head .el-tag { flex-shrink: 0; margin-top: 2px; }
.review-editor { padding: 24px; max-width: 820px; min-width: 0; }
.review-editor.is-compare { max-width: 1120px; }
.proposal-head { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; }
.proposal-compare { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr); gap: 20px; align-items: start; }
.proposal-deprecate { display: grid; gap: 16px; }
.target-entry-card, .deprecate-reason-card, .proposal-evidence { border: 1px solid #e2e8f0; border-radius: 6px; background: #f8fafc; padding: 14px 16px; }
.target-entry-card.is-deprecate { border-color: #fecaca; background: #fef2f2; }
.proposal-evidence { margin-top: 16px; }
.target-entry-card h3, .deprecate-reason-card h3, .proposal-form-pane h3, .proposal-evidence h3 { margin: 0 0 10px; font-size: 13px; font-weight: 600; color: #334155; }
.target-title { font-size: 14px; font-weight: 600; color: #0f172a; margin-bottom: 6px; overflow-wrap: anywhere; }
.target-taxonomy { margin: 0 0 8px; font-size: 12px; }
.target-label { font-size: 12px; font-weight: 500; color: #64748b; margin-top: 10px; }
.target-text { margin: 4px 0 0; font-size: 13px; line-height: 1.65; color: #1f2d3d; white-space: pre-wrap; overflow-wrap: anywhere; }
.review-actions { display: flex; gap: 12px; flex-wrap: wrap; justify-content: space-between; border-top: 1px solid #eef2f8; padding-top: 16px; margin-top: 24px; }
.review-actions-right { display: flex; gap: 8px; }
.el-pagination { margin-top: 16px; justify-content: flex-end; }
button:focus-visible { outline: 2px solid #2563eb; outline-offset: -2px; }
@media (max-width: 1100px) { .proposal-compare { grid-template-columns: 1fr; } }
@media (max-width: 850px) { .review-layout { grid-template-columns: 1fr; } .review-queue { border-right: 0; max-height: 240px; overflow: auto; border-bottom: 1px solid #dbe3ef; } .review-editor { padding: 16px; } .filters .el-input { width: 100%; } }
</style>
