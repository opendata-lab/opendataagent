<template>
  <el-dialog
    :model-value="modelValue"
    title="分享会话"
    width="480px"
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-if="loading" class="share-dialog-loading">正在加载分享状态…</div>
    <div v-else-if="!share" class="share-dialog-body">
      <p class="share-dialog-desc">
        将生成当前时刻的只读快照（含当前对话与工作区文件），系统内已登录同事均可查看与下载；此后继续聊天不会同步。
      </p>
      <p v-if="hasActiveRun" class="share-dialog-warn">
        当前会话有进行中的任务，请等待完成后再生成分享链接。
      </p>
    </div>
    <div v-else class="share-dialog-body">
      <p class="share-dialog-meta">创建于 {{ formatTime(share.created_at) }}</p>
      <el-input :model-value="shareUrl" readonly class="share-dialog-link" />
      <p class="share-dialog-hint">
        撤销后链接失效，已被他人复制到自己会话中的副本不受影响。
      </p>
    </div>

    <template #footer>
      <div class="share-dialog-footer">
        <template v-if="!loading && !share">
          <el-button @click="emit('update:modelValue', false)">取消</el-button>
          <el-button
            type="primary"
            :loading="submitting"
            :disabled="hasActiveRun"
            data-testid="create-share-btn"
            @click="handleCreate"
          >
            生成并复制链接
          </el-button>
        </template>
        <template v-else-if="!loading && share">
          <el-button
            type="danger"
            plain
            :loading="revoking"
            data-testid="revoke-share-btn"
            @click="handleRevoke"
          >
            取消分享
          </el-button>
          <el-button type="primary" data-testid="copy-share-btn" @click="handleCopy">
            复制链接
          </el-button>
        </template>
      </div>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { copyText } from '@/utils/clipboard'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  topicId: { type: String, default: '' },
  shareApi: { type: Object, required: true },
  hasActiveRun: { type: Boolean, default: false }
})

const emit = defineEmits(['update:modelValue'])
const router = useRouter()

const loading = ref(false)
const submitting = ref(false)
const revoking = ref(false)
const share = ref(null)

const shareUrl = computed(() => {
  if (!share.value?.share_id) return ''
  const { href } = router.resolve({ name: 'SharedTopic', params: { shareId: share.value.share_id } })
  return new URL(href, window.location.origin).href
})

function formatTime(value) {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', { hour12: false })
}

async function loadShare() {
  if (!props.topicId) return
  loading.value = true
  try {
    const res = await props.shareApi.getTopicShare(props.topicId)
    share.value = res?.share || null
  } catch (error) {
    share.value = null
    ElMessage.error(error?.message || '获取分享状态失败')
  } finally {
    loading.value = false
  }
}

async function copyShareUrl() {
  try {
    await copyText(shareUrl.value)
    ElMessage.success('分享链接已复制')
  } catch {
    ElMessage.error('无法访问剪贴板，请手动复制链接')
  }
}

async function handleCreate() {
  if (!props.topicId || submitting.value) return
  submitting.value = true
  try {
    share.value = await props.shareApi.createTopicShare(props.topicId)
    await copyShareUrl()
  } catch (error) {
    ElMessage.error(error?.message || '生成分享链接失败')
  } finally {
    submitting.value = false
  }
}

async function handleCopy() {
  if (!shareUrl.value) return
  await copyShareUrl()
}

async function handleRevoke() {
  if (!share.value?.share_id || revoking.value) return
  revoking.value = true
  try {
    await props.shareApi.revokeShare(share.value.share_id)
    share.value = null
    ElMessage.success('已取消分享')
  } catch (error) {
    ElMessage.error(error?.message || '取消分享失败')
  } finally {
    revoking.value = false
  }
}

watch(
  () => [props.modelValue, props.topicId],
  ([visible, topicId]) => {
    if (visible && topicId) loadShare()
  },
  { immediate: true }
)
</script>

<style scoped>
.share-dialog-loading {
  padding: 16px 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}

.share-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.share-dialog-desc,
.share-dialog-meta,
.share-dialog-hint,
.share-dialog-warn {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
}

.share-dialog-meta,
.share-dialog-hint {
  color: var(--el-text-color-secondary);
}

.share-dialog-warn {
  color: var(--el-color-warning);
}

.share-dialog-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
