// Topic-list concerns. These stay in the application shell on purpose: the SDK
// package owns a single conversation, not the list of them (see the SDK design,
// "拆分边界"). Only NL2SqlChatV2 and useTopicList — both topic-list code — use
// them.
export const DEFAULT_AGENT_ID = 'agent_default'

export function normalizeTopic(topic) {
  const rawAgent = topic?.agent && typeof topic.agent === 'object' ? topic.agent : null
  const parentId = String(topic?.parent_topic_id || '').trim()
  return {
    topic_id: String(topic?.topic_id || ''),
    title: String(topic?.title || '新话题'),
    source: ['widget', 'remote'].includes(topic?.source) ? topic.source : 'web',
    agent_id: String(topic?.agent_id || rawAgent?.agent_id || ''),
    parent_topic_id: parentId || null,
    agent: rawAgent
      ? {
          agent_id: String(rawAgent.agent_id || topic?.agent_id || ''),
          name: String(rawAgent.name || ''),
          description: String(rawAgent.description || ''),
          is_default: Boolean(rawAgent.is_default),
          is_builtin: Boolean(rawAgent.is_builtin),
        }
      : null,
    message_count: Number(topic?.message_count || 0),
    last_message_preview: String(topic?.last_message_preview || ''),
    current_task_id: String(topic?.current_task_id || ''),
    current_task_status: String(topic?.current_task_status || ''),
    permission_mode: String(topic?.permission_mode || ''),
    created_at: String(topic?.created_at || new Date().toISOString()),
    updated_at: String(topic?.updated_at || new Date().toISOString()),
    // Admin listing only: whether this user may continue the conversation, and
    // whose it is when they may not.
    ...(typeof topic?.can_continue === 'boolean' ? { can_continue: topic.can_continue } : {}),
    ...(topic?.user_id !== undefined && topic?.user_id !== null ? { user_id: Number(topic.user_id) } : {}),
    ...Object.fromEntries(['user_display_name', 'username', 'auth_user_id', 'auth_display_name', 'external_user_id', 'visitor_id']
      .filter((key) => topic?.[key]).map((key) => [key, String(topic[key])])),
  }
}

export const TOPIC_SOURCE_LABELS = Object.freeze({ web: '平台', widget: 'Widget', remote: 'MCP' })

const topicTimeMs = (topic, field = 'updated_at') => (
  Date.parse(field === 'created_at' ? (topic?.created_at || '') : (topic?.updated_at || topic?.created_at || '')) || 0
)

// Descending by recency: updated_at, falling back to created_at, tie-broken by topic_id.
export function compareTopicsByRecency(a, b) {
  const diff = topicTimeMs(b) - topicTimeMs(a)
  if (diff !== 0) return diff
  return String(a?.topic_id || '').localeCompare(String(b?.topic_id || ''))
}

export function topicAgentName(topic, agentNameMap = null) {
  if (topic?.agent?.name) return String(topic.agent.name)
  const id = String(topic?.agent_id || '')
  if (!id) return ''
  if (agentNameMap instanceof Map) return String(agentNameMap.get(id) || '')
  if (agentNameMap && typeof agentNameMap === 'object') return String(agentNameMap[id] || '')
  return ''
}

/**
 * Deduplicate and group a flat topic list into parent + indented child rows.
 * Top-level parents sort by max(own updated_at, children updated_at) DESC;
 * children under each parent sort by updated_at DESC; equal timestamps tie-break
 * stably by topic_id. Small agent tags appear only on sub-conversations and
 * non-default legacy direct conversations.
 */
export function groupTopicsForHistory(rawTopics, options = {}) {
  const {
    sortOrder = 'updated_desc',
    filterStatusKind = null,
    statusKindOf = null,
    defaultAgentId = DEFAULT_AGENT_ID,
    agentNameMap = null,
  } = options

  const byId = new Map()
  for (const item of Array.isArray(rawTopics) ? rawTopics : []) {
    const id = String(item?.topic_id || '').trim()
    if (!id || byId.has(id)) continue
    byId.set(id, item)
  }

  const childrenByParent = new Map()
  const topLevel = []
  for (const topic of byId.values()) {
    const parentId = String(topic?.parent_topic_id || '').trim()
    if (parentId && byId.has(parentId)) {
      if (!childrenByParent.has(parentId)) childrenByParent.set(parentId, [])
      childrenByParent.get(parentId).push(topic)
    } else {
      topLevel.push(topic)
    }
  }

  const matchesStatus = (topic) => (
    filterStatusKind === null || filterStatusKind === undefined || typeof statusKindOf !== 'function'
      ? true
      : statusKindOf(topic) === filterStatusKind
  )

  const groups = []
  for (const parent of topLevel) {
    const children = (childrenByParent.get(parent.topic_id) || []).slice().sort(compareTopicsByRecency)
    const filteredChildren = filterStatusKind !== null && filterStatusKind !== undefined
      ? children.filter(matchesStatus)
      : children
    const parentMatches = matchesStatus(parent)
    if (!parentMatches && !filteredChildren.length) continue
    const effectiveUpdatedMs = Math.max(
      topicTimeMs(parent),
      ...children.map((child) => topicTimeMs(child)),
    )
    groups.push({ parent, children: filteredChildren, effectiveUpdatedMs })
  }

  groups.sort((a, b) => {
    if (sortOrder === 'title_asc') {
      const cmp = String(a.parent.title || '').localeCompare(String(b.parent.title || ''), 'zh-CN')
      return cmp !== 0 ? cmp : String(a.parent.topic_id).localeCompare(String(b.parent.topic_id))
    }
    if (sortOrder === 'created_desc') {
      const diff = topicTimeMs(b.parent, 'created_at') - topicTimeMs(a.parent, 'created_at')
      return diff !== 0 ? diff : String(a.parent.topic_id).localeCompare(String(b.parent.topic_id))
    }
    const diff = b.effectiveUpdatedMs - a.effectiveUpdatedMs
    return diff !== 0 ? diff : String(a.parent.topic_id).localeCompare(String(b.parent.topic_id))
  })

  const rows = []
  for (const { parent, children } of groups) {
    const isOrphanChild = Boolean(parent.parent_topic_id)
    const pName = topicAgentName(parent, agentNameMap)
    const pIsLegacyDirect = !isOrphanChild && Boolean(parent.agent_id) && parent.agent_id !== defaultAgentId
    rows.push({
      topic: parent,
      isChild: isOrphanChild,
      parentTopic: null,
      agentTag: isOrphanChild
        ? (pName ? `${pName} · 子会话` : '子会话')
        : (pIsLegacyDirect ? (pName || parent.agent_id) : ''),
    })
    for (const child of children) {
      const cName = topicAgentName(child, agentNameMap)
      rows.push({
        topic: child,
        isChild: true,
        parentTopic: parent,
        agentTag: cName ? `${cName} · 子会话` : '子会话',
      })
    }
  }
  return rows
}
