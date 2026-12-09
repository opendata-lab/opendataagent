import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ContextRing from '../ui/ContextRing.vue'
import {
  compactionPoint, contextTokensOf, contextWindowFor, formatTokenCount, latestContextTokens,
} from '../core/contextUsage.js'

describe('context usage helpers', () => {
  it('reads one call\'s context size, preferring the stored value', () => {
    expect(contextTokensOf({ input_tokens: 4733, cache_read_input_tokens: 35456, output_tokens: 900 })).toBe(40189)
    expect(contextTokensOf({ context_tokens: 1200, input_tokens: 99999 })).toBe(1200)
    expect(contextTokensOf({ output_tokens: 10 })).toBeNull()
    expect(contextTokensOf(null)).toBeNull()
  })

  it('takes the latest assistant turn and ignores stored sums without a context size', () => {
    const messages = [
      { role: 'assistant', usage: { context_tokens: 30000 } },
      { role: 'user' },
      // A stored total over many calls says nothing about the context size.
      { role: 'assistant', usage: { input_tokens: 900000 } },
      { role: 'assistant', _v2state: { usage: { input_tokens: 500, cache_read_input_tokens: 41000 } } },
    ]
    expect(latestContextTokens(messages)).toBe(41500)
    expect(latestContextTokens(messages.slice(0, 3))).toBe(30000)
    expect(latestContextTokens([{ role: 'user' }])).toBeNull()
  })

  it('uses the configured window, then the runtime fallback', () => {
    const config = {
      providers: [{ provider_id: 'p', models: ['a', 'b'], context_windows: { a: 256000 } }],
      defaultContextWindow: 64000,
    }
    expect(contextWindowFor(config, 'p', 'a')).toBe(256000)
    expect(contextWindowFor(config, 'p', 'b')).toBe(64000)
    expect(contextWindowFor({ providers: [] }, 'p', 'a')).toBeNull()
  })

  it('formats counts and the compaction point', () => {
    expect(formatTokenCount(950)).toBe('950')
    expect(formatTokenCount(45231)).toBe('45.2k')
    expect(formatTokenCount(1000000)).toBe('1M')
    expect(compactionPoint(256000)).toBe(256000 - 16384)
    expect(compactionPoint(null)).toBeNull()
  })
})

describe('ContextRing', () => {
  it('stays hidden until a size and a window are known', () => {
    expect(mount(ContextRing, { props: { used: null, window: 256000 } }).find('.dac-context-ring').exists()).toBe(false)
    expect(mount(ContextRing, { props: { used: 1000, window: null } }).find('.dac-context-ring').exists()).toBe(false)
  })

  it('opens a card with usage, remaining and the compaction point', async () => {
    const wrapper = mount(ContextRing, { props: { used: 64000, window: 256000 } })
    expect(wrapper.find('.dac-context-card').exists()).toBe(false)
    await wrapper.find('.dac-context-ring').trigger('click')
    const card = wrapper.find('.dac-context-card')
    expect(card.text()).toContain('25%')
    expect(card.text()).toContain('64k / 256k tokens')
    expect(card.text()).toContain('192k')
    expect(card.text()).toContain('约 239.6k 时自动压缩')
    await wrapper.find('.dac-context-ring').trigger('keydown', { key: 'Escape' })
    expect(wrapper.find('.dac-context-card').exists()).toBe(false)
  })

  it('turns amber from 80%', () => {
    const wrapper = mount(ContextRing, { props: { used: 210000, window: 256000 } })
    expect(wrapper.find('.dac-context-ring').classes()).toContain('is-high')
  })
})
