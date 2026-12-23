import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const routerResolve = vi.hoisted(() => vi.fn())
const copyText = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRouter: () => ({ resolve: routerResolve })
}))
vi.mock('@/utils/clipboard', () => ({ copyText }))
vi.mock('element-plus', () => ({
  ElDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /><slot name="footer" /></div>' },
  ElButton: { props: ['disabled', 'loading'], template: '<button :disabled="disabled"><slot /></button>' },
  ElInput: { props: ['modelValue'], template: '<input :value="modelValue" readonly />' },
  ElMessage: { success: vi.fn(), error: vi.fn() }
}))

import TopicShareDialog from '../TopicShareDialog.vue'

describe('TopicShareDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    copyText.mockResolvedValue(undefined)
    routerResolve.mockReturnValue({ href: '/dataagent/share/shr_abc' })
  })

  it('creates a share, resolves URL under BASE_URL, copies it, and supports revoke', async () => {
    const shareApi = {
      getTopicShare: vi.fn().mockResolvedValue({ share: null }),
      createTopicShare: vi.fn().mockResolvedValue({ share_id: 'shr_abc', created_at: '2026-12-20T10:00:00Z' }),
      revokeShare: vi.fn().mockResolvedValue({ status: 'ok' })
    }
    const wrapper = mount(TopicShareDialog, {
      props: { modelValue: true, topicId: 'topic-1', shareApi }
    })
    await flushPromises()

    await wrapper.find('[data-testid="create-share-btn"]').trigger('click')
    await flushPromises()

    expect(shareApi.createTopicShare).toHaveBeenCalledWith('topic-1')
    expect(routerResolve).toHaveBeenCalledWith({ name: 'SharedTopic', params: { shareId: 'shr_abc' } })
    expect(copyText).toHaveBeenCalledWith(`${window.location.origin}/dataagent/share/shr_abc`)

    await wrapper.find('[data-testid="revoke-share-btn"]').trigger('click')
    await flushPromises()

    expect(shareApi.revokeShare).toHaveBeenCalledWith('shr_abc')
    expect(wrapper.find('[data-testid="create-share-btn"]').exists()).toBe(true)
  })
})
