/**
 * Context size for the composer's ring: how many tokens the latest model call
 * sent (fresh input plus cached prompt), against the window the runtime
 * compacts at.
 */

const numberOr = (value) => (typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null)

/** Tokens one model call sent as context; null when the usage says nothing. */
export function contextTokensOf(usage) {
  if (!usage || typeof usage !== 'object') return null
  const stored = numberOr(usage.context_tokens)
  if (stored !== null) return stored
  const parts = [usage.input_tokens, usage.cache_read_input_tokens, usage.cache_creation_input_tokens].map(numberOr)
  if (parts.every((part) => part === null)) return null
  return parts.reduce((sum, part) => sum + (part || 0), 0)
}

/**
 * The latest assistant turn's context size. A live turn reports each model
 * call (`_v2state.usage`); a stored turn carries `usage.context_tokens`.
 * Stored totals without it are sums over every call and say nothing about
 * size, so they are ignored.
 */
export function latestContextTokens(messages) {
  const list = Array.isArray(messages) ? messages : []
  for (let index = list.length - 1; index >= 0; index -= 1) {
    const message = list[index]
    if (message?.role !== 'assistant') continue
    const stored = numberOr(message.usage?.context_tokens)
    if (stored !== null) return stored
    const live = contextTokensOf(message._v2state?.usage)
    if (live !== null) return live
  }
  return null
}

/** The window for the chosen model, or the runtime's fallback for unset ones. */
export function contextWindowFor(config, providerId, model) {
  const provider = (config?.providers || []).find((item) => item?.provider_id === providerId)
  const configured = numberOr(provider?.context_windows?.[model])
  if (configured) return configured
  const fallback = numberOr(config?.defaultContextWindow)
  return fallback || null
}

/** 45231 → 45.2k, 1000000 → 1M. */
export function formatTokenCount(value) {
  const number = numberOr(value)
  if (number === null) return '-'
  if (number >= 1_000_000) return `${+(number / 1_000_000).toFixed(1)}M`
  if (number >= 1000) return `${+(number / 1000).toFixed(1)}k`
  return String(Math.round(number))
}

// Pi compacts once a call's context exceeds the window minus this reserve
// (pi-coding-agent compaction.js shouldCompact, default reserveTokens 16384;
// DataAgent sets no override in sdk-session.ts).
const COMPACTION_RESERVE_TOKENS = 16384

/** Where the runtime starts compacting for a window. */
export function compactionPoint(window) {
  const number = numberOr(window)
  if (!number) return null
  return Math.max(0, number - COMPACTION_RESERVE_TOKENS)
}
