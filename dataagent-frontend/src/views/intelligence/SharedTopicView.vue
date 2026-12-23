<template>
  <div class="share-page">
    <header class="share-header">
      <div class="share-header-left">
        <button type="button" class="share-back-btn" @click="goHome">
          ← 智能问数
        </button>
        <div v-if="share" class="share-heading">
          <h1 class="share-title">{{ share.title || '分享会话' }}</h1>
          <p class="share-meta">
            由 {{ share.owner_display_name || '同事' }} 分享于 {{ formatTime(share.created_at) }}
            · {{ share.agent_name || '默认助手' }} · 只读快照
          </p>
        </div>
      </div>

      <div v-if="share" class="share-actions">
        <el-button
          v-if="share.can_fork"
          type="primary"
          :loading="forking"
          data-testid="share-fork-btn"
          @click="handleFork"
        >
          接着问
        </el-button>
        <el-button
          data-testid="share-files-btn"
          @click="filesPanelOpen = !filesPanelOpen"
        >
          文件{{ deliverableFiles.length ? ` (${deliverableFiles.length})` : '' }}
        </el-button>
        <el-button
          v-if="share.can_revoke"
          type="danger"
          plain
          :loading="revoking"
          data-testid="share-revoke-btn"
          @click="handleRevoke"
        >
          取消分享
        </el-button>
      </div>
    </header>

    <div v-if="share && !share.can_fork" class="share-readonly-banner" data-testid="share-readonly-notice">
      {{ readonlyNotice }}
    </div>

    <div v-if="loading" class="share-state">正在加载分享快照…</div>

    <div v-else-if="notFound" class="share-state" data-testid="share-not-found">
      <p class="share-state-title">该分享链接已失效或不存在</p>
      <el-button type="primary" @click="goHome">返回智能问数</el-button>
    </div>

    <div v-else-if="loadError" class="share-state" role="alert">
      <p class="share-state-title">{{ loadError }}</p>
      <el-button @click="loadDetail">重试</el-button>
    </div>

    <div v-else-if="share" class="share-body">
      <main class="share-main">
        <dataagent-conversation
          ref="conversationRef"
          class="share-conversation is-readonly"
          :endpoint="`share:${share.share_id}`"
          :disabled="true"
          :transportFactory.prop="transportFactory"
        >
          <span slot="empty">暂无消息</span>
        </dataagent-conversation>
      </main>

      <aside v-if="filesPanelOpen" class="share-files-panel" aria-label="快照文件">
        <div class="share-files-head">
          <span>快照文件</span>
          <button type="button" class="share-files-close" aria-label="收起" @click="filesPanelOpen = false">×</button>
        </div>
        <div v-if="!deliverableFiles.length" class="share-files-empty">暂无文件</div>
        <ul v-else class="share-files-list">
          <li v-for="file in deliverableFiles" :key="file.rel_path" class="share-file-item">
            <button
              type="button"
              class="share-file-name"
              :title="file.rel_path"
              @click="openFilePreview(file)"
            >
              {{ file.name }}
            </button>
            <span class="share-file-size">{{ formatBytes(file.size) }}</span>
            <button type="button" class="share-file-act" @click="openFilePreview(file)">预览</button>
            <button type="button" class="share-file-act" @click="downloadFile(file)">下载</button>
          </li>
        </ul>
      </aside>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { createNl2SqlApiClient, DATAAGENT_CLIENT_HEADERS } from '@/api/nl2sql'
import { conversationLocation } from '@/router/agentContext'
import { useAuthStore } from '@/stores/auth'
import { extractLinkedWorkspacePaths, filterDeliverableFiles } from './deliverableFiles'
import { createNl2SqlShareTransport } from './nl2sqlTransport'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

const api = createNl2SqlApiClient({
  defaultHeaders: DATAAGENT_CLIENT_HEADERS,
  getSessionToken: () => authStore.sessionToken,
  onUnauthorized: () => {
    authStore.markUnauthenticated()
    if (router.currentRoute.value.name !== 'Login') {
      router.replace({ path: '/login', query: { redirect: router.currentRoute.value.fullPath } })
    }
  }
})

const share = ref(null)
const loading = ref(true)
const notFound = ref(false)
const loadError = ref('')
const forking = ref(false)
const revoking = ref(false)
const filesPanelOpen = ref(false)
const conversationRef = ref(null)

const shareId = computed(() => String(route.params.shareId || '').trim())

const deliverableFiles = computed(() => {
  if (!share.value) return []
  const linked = extractLinkedWorkspacePaths(share.value.messages || [])
  return filterDeliverableFiles(share.value.files || [], linked)
})

const readonlyNotice = computed(() => {
  if (share.value?.cannot_fork_reason === 'agent_deleted') {
    return '原智能体已下线，仅支持查看与下载'
  }
  return '你暂无该智能体的使用权限，当前仅支持查看与下载快照'
})

const transportFactory = computed(() => {
  const detail = share.value
  return () => createNl2SqlShareTransport(api.shareApi, detail)
})

function formatTime(value) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false })
}

function formatBytes(size) {
  const n = Number(size) || 0
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(1)} MB`
}

function goHome() {
  router.push({ path: '/chat' })
}

async function loadDetail() {
  if (!shareId.value) {
    loading.value = false
    notFound.value = true
    return
  }
  loading.value = true
  notFound.value = false
  loadError.value = ''
  try {
    share.value = await api.shareApi.getShareDetail(shareId.value)
  } catch (error) {
    share.value = null
    if (error?.status === 404 || error?.response?.status === 404) {
      notFound.value = true
    } else {
      loadError.value = error?.message || '加载分享失败'
    }
  } finally {
    loading.value = false
  }
}

async function handleFork() {
  if (!share.value?.can_fork || forking.value) return
  forking.value = true
  try {
    const topic = await api.shareApi.forkShare(share.value.share_id)
    await router.push(conversationLocation({
      agent_id: topic?.agent_id || share.value.agent_id,
      topic_id: topic?.topic_id
    }))
  } catch (error) {
    ElMessage.error(error?.message || '继续提问失败')
  } finally {
    forking.value = false
  }
}

async function handleRevoke() {
  if (!share.value?.can_revoke || revoking.value) return
  revoking.value = true
  try {
    await api.shareApi.revokeShare(share.value.share_id)
    share.value = null
    notFound.value = true
    ElMessage.success('已取消分享')
  } catch (error) {
    ElMessage.error(error?.message || '取消分享失败')
  } finally {
    revoking.value = false
  }
}

function openFilePreview(file) {
  if (!file) return
  conversationRef.value?.previewFile?.({
    name: file.name,
    relPath: file.rel_path,
    mediaType: file.content_type,
    size: file.size
  })
}

async function downloadFile(file) {
  if (!share.value?.share_id || !file?.rel_path) return
  try {
    const blob = await api.shareApi.fetchShareFileBlob(share.value.share_id, file.rel_path)
    const objectUrl = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = objectUrl
    anchor.download = file.name || String(file.rel_path).split('/').pop() || 'download'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    URL.revokeObjectURL(objectUrl)
  } catch (error) {
    ElMessage.error('下载失败: ' + (error?.message || error))
  }
}

watch(shareId, () => {
  filesPanelOpen.value = false
  loadDetail()
}, { immediate: true })
</script>

<style scoped>
.share-page {
  display: flex;
  flex-direction: column;
  height: 100vh;
  background: var(--el-bg-color-page, #f6f7f9);
}

.share-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 12px 20px;
  background: var(--el-bg-color, #fff);
  border-bottom: 1px solid var(--el-border-color-light, #e5e7eb);
}

.share-header-left {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}

.share-back-btn {
  border: 1px solid var(--el-border-color, #dcdfe6);
  background: transparent;
  border-radius: 6px;
  padding: 6px 10px;
  font-size: 13px;
  cursor: pointer;
  white-space: nowrap;
}

.share-heading {
  min-width: 0;
}

.share-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.share-meta {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.share-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.share-readonly-banner {
  padding: 8px 20px;
  font-size: 13px;
  color: var(--el-color-warning-dark-2, #b88230);
  background: var(--el-color-warning-light-9, #fdf6ec);
  border-bottom: 1px solid var(--el-color-warning-light-7, #f3d19e);
}

.share-state {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  color: var(--el-text-color-secondary);
}

.share-state-title {
  margin: 0;
  font-size: 15px;
}

.share-body {
  flex: 1;
  min-height: 0;
  display: flex;
}

.share-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.share-conversation {
  flex: 1;
  min-height: 0;
  display: block;
}

.share-conversation.is-readonly::part(composer),
.share-conversation.is-readonly::part(suggestions) {
  display: none;
}

.share-files-panel {
  width: 300px;
  border-left: 1px solid var(--el-border-color-light, #e5e7eb);
  background: var(--el-bg-color, #fff);
  display: flex;
  flex-direction: column;
}

.share-files-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  font-size: 13px;
  font-weight: 600;
  border-bottom: 1px solid var(--el-border-color-light, #e5e7eb);
}

.share-files-close {
  border: none;
  background: transparent;
  font-size: 16px;
  cursor: pointer;
}

.share-files-empty {
  padding: 20px 14px;
  font-size: 13px;
  color: var(--el-text-color-secondary);
}

.share-files-list {
  list-style: none;
  margin: 0;
  padding: 8px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.share-file-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--el-fill-color-light, #f5f7fa);
  font-size: 12px;
}

.share-file-name {
  flex: 1;
  min-width: 0;
  text-align: left;
  border: none;
  background: transparent;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.share-file-size {
  color: var(--el-text-color-secondary);
  white-space: nowrap;
}

.share-file-act {
  border: none;
  background: transparent;
  color: var(--el-color-primary);
  cursor: pointer;
  padding: 0 2px;
  white-space: nowrap;
}
</style>
