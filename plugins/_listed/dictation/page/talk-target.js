// Pure helpers for the Dictation "Talk" app shortcut target choice.
// Persisted on the host via loam.data.state ('dictation', key `talk_target`)
// so the owner's choice follows across devices.

export const TALK_TARGET_KINDS = Object.freeze([
  { id: 'default-agent', label: 'New thread (default agent)' },
  { id: 'agent', label: 'New thread with an agent' },
  { id: 'thread', label: 'An existing thread' },
  { id: 'daily-note', label: 'Today’s daily note' },
  { id: 'new-note', label: 'A new note' },
])

export const DEFAULT_TALK_TARGET = Object.freeze({
  kind: 'default-agent',
  agent: null,
  thread: null,
  title: null,
})

const VALID_KINDS = new Set(TALK_TARGET_KINDS.map((k) => k.id))

function cleanString(value) {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  return trimmed || null
}

export function normalizeTalkTarget(raw) {
  if (!raw || typeof raw !== 'object') return { ...DEFAULT_TALK_TARGET }
  const kind = VALID_KINDS.has(raw.kind) ? raw.kind : 'default-agent'
  const agent = kind === 'agent' ? cleanString(raw.agent) : null
  const thread = kind === 'thread' ? cleanString(raw.thread) : null
  const title = kind === 'thread' ? cleanString(raw.title) : null
  return { kind, agent, thread, title }
}

export function readTalkTarget(stateValue) {
  if (!stateValue || typeof stateValue !== 'object') return { ...DEFAULT_TALK_TARGET }
  return normalizeTalkTarget(stateValue.talk_target ?? stateValue.talkTarget)
}

export function withTalkTarget(stateValue, target) {
  const base = stateValue && typeof stateValue === 'object' && !Array.isArray(stateValue) ? { ...stateValue } : {}
  base.talk_target = normalizeTalkTarget(target)
  delete base.talkTarget
  return base
}

export function orderedAgentsForPicker(agents) {
  if (!Array.isArray(agents)) return []
  return agents
    .filter((a) => a && typeof a.id === 'string' && a.id.trim() && !a.archived)
    .map((a) => ({ id: a.id.trim(), name: cleanString(a.name) || a.id.trim() }))
    .sort((a, b) => a.name.localeCompare(b.name))
}

export function orderedThreadsForPicker(threads) {
  if (!Array.isArray(threads)) return []
  return threads
    .filter((t) => t && typeof t.id === 'string' && t.id.trim() && !t.archived)
    .map((t) => ({
      id: t.id.trim(),
      title: cleanString(t.title) || 'Untitled thread',
      pinned: Boolean(t.pinned),
      at: String(t.last?.at || t.updated || t.created || ''),
    }))
    .sort((a, b) => {
      if (a.pinned !== b.pinned) return a.pinned ? -1 : 1
      return b.at.localeCompare(a.at)
    })
}

export function talkTargetSummary(target, { agents = [], threads = [], quickActions = null } = {}) {
  const t = normalizeTalkTarget(target)
  if (t.kind === 'default-agent') {
    return 'Starts a new thread with your default agent and begins listening right away.'
  }
  if (t.kind === 'agent') {
    const found = agents.find((a) => a.id === t.agent)
    if (found) return `Starts a new thread with ${found.name} and begins listening right away.`
    if (t.agent) return 'That agent isn’t available right now — Talk will fall back to your default agent.'
    return 'Choose an agent below. Without one, Talk uses your default agent.'
  }
  if (t.kind === 'thread') {
    const found = threads.find((row) => row.id === t.thread)
    if (found) return `Opens “${found.title}” and begins listening right away.`
    if (t.thread && threads.length) return 'That thread isn’t in your active list — Talk will fall back to a new thread with your default agent.'
    if (t.title) return `Opens “${t.title}” and begins listening right away.`
    return 'Choose a thread below. Without one, Talk starts a new thread with your default agent.'
  }
  if (t.kind === 'daily-note') {
    const folder = cleanString(quickActions?.dailyFolder)
    return folder
      ? `Opens today’s daily note in ${folder} and begins dictating at the end.`
      : 'Opens today’s daily note and begins dictating at the end.'
  }
  if (t.kind === 'new-note') {
    const folder = cleanString(quickActions?.inboxFolder)
    return folder
      ? `Creates a new note in ${folder} and begins dictating right away.`
      : 'Creates a new note and begins dictating right away.'
  }
  return ''
}
