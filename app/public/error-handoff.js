import { h, setAlertHandoff } from './ui.js'

// Shared one-tap handoff from any visible app error to the owner's own agent.
//
// Errors live only on screen unless the owner sends them. This module keeps:
//   - a bounded session occurrence map (so repeated taps count once per occurrence,
//     never once per redraw),
//   - a tiny memory-only ring of recent failed requests (method, redacted path, status)
//     and recent safe UI interactions (never form inputs, passwords, note prose, or
//     other threads),
//   - reachability / eligibility checks so the control is left off whenever the server
//     cannot be reached, the session has ended, or no agent can run,
//   - shared button / banner / folded-detail renderers used across core screens and
//     automatically attached to any `role="alert"` node built with `h()`.

const COUNTS_KEY = 'loam.error.counts.v1'
const MAX_COUNTS = 100
const MAX_REQUESTS = 20
const REQUEST_MATCH_WINDOW_MS = 15_000
const INTERACTION_WINDOW_MS = 15_000
const RECENT_EVENT_DEDUPE_MS = 1_500

const SECRET_QUERY_KEY_RE = /(?:^|[_-])(?:token|code|key|secret|password|passwd|state|sig|signature|auth|cookie|session|credential|apikey)(?:$|[_-])/i
const CTRL_INLINE_RE = /[\x00-\x1f\x7f]+/g
const CTRL_BLOCK_RE = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+/g

// Upstream / plugin proxy paths whose 502/503/504 does NOT mean Loam's own
// server or broker is unreachable.
const UPSTREAM_OR_PLUGIN_PATH_RE = /^(?:\/x\/|\/api\/marketplace(?:\/|$)|\/api\/plugins\/[^/]+\/(?:restart|files)(?:\/|$)|\/api\/integrations\/|\/api\/keys\/|\/api\/files\/live(?:\/|$)|\/api\/update\/check(?:\/|$))/i

const UNREACHABLE_TEXT_RE = /^(?:offline\b|can[’']t reach the server|reconnecting\b|live updates paused|the send took too long|sign in again\b|loam is restarting|connection interrupted|the broker is not answering|no broker is configured|failed to fetch|load failed|networkerror\b|the internet connection appears to be offline)/i
const UNREACHABLE_INNER_RE = /\b(?:failed to fetch|networkerror when attempting|econnrefused|enotfound|err_internet_disconnected|err_connection_refused)\b/i

const TRIVIAL_VALIDATION_RE = /^(?:a password needs at least \d+ characters\.?|a name, without slashes\.?|paste (?:a |an )?.+first\.?|enter (?:a |an )?(?:repository|github|link|url|password|name|code).*(?:first)?\.?|give .+ a name\.?|choose a (?:file|folder|plugin|target)\.?|please enter .+\.?)$/i

const NON_ERROR_NOTICE_RE = /^(?:copied\.?$|link copied\b|saved\.?$|restored\b|deleted\b|removed\b|moved\b|opening app…$|loading\b|checking\b|reading\b|starting\b|not sent yet$)/i

const IN_FLIGHT = new Map()
const RECENT_SENT = new Map()
const SEND_FAILURES = new Map()

let activeHost = null
let activeTracker = null
let interactionBound = false

export function cleanInline(value, limit = 240) {
  if (typeof value !== 'string') return ''
  return value.replace(CTRL_INLINE_RE, ' ').replace(/\s+/g, ' ').trim().slice(0, limit)
}

export function cleanBlock(value, limit = 1500) {
  if (typeof value !== 'string') return ''
  return value.replace(/\r\n?/g, '\n').replace(CTRL_BLOCK_RE, '').trim().slice(0, limit)
}

export function toUtcSecondIso(value = new Date()) {
  const date = value instanceof Date ? value : new Date(value)
  if (!Number.isFinite(date.getTime())) return new Date().toISOString().replace(/\.\d+Z$/, 'Z')
  return date.toISOString().replace(/\.\d+Z$/, 'Z')
}

export function redactRequestPath(raw, limit = 400) {
  const text = cleanInline(String(raw ?? ''), limit * 2)
  if (!text) return ''
  try {
    const parsed = new URL(text, 'http://loam.local')
    const params = new URLSearchParams()
    for (const [k, v] of parsed.searchParams.entries()) {
      params.append(k, SECRET_QUERY_KEY_RE.test(k) ? '[redacted]' : v.slice(0, 200))
    }
    const qs = params.toString()
    return `${parsed.pathname || '/'}${qs ? `?${qs}` : ''}`.slice(0, limit)
  } catch {
    return text.split('#')[0].slice(0, limit)
  }
}

export function normalizeFingerprint(message, surface = '') {
  const text = cleanInline(String(message ?? ''), 300).toLowerCase()
  if (!text) return ''
  return `${cleanInline(surface, 60).toLowerCase()}|${text}`
}

export function isPluginOrUpstreamPath(rawPath) {
  const text = String(rawPath ?? '')
  return UPSTREAM_OR_PLUGIN_PATH_RE.test(text)
}

export function isTrivialValidationError(text) {
  const clean = cleanInline(text, 300)
  return Boolean(clean && TRIVIAL_VALIDATION_RE.test(clean))
}

export function isNonErrorNotice(text) {
  const clean = cleanInline(text, 300)
  return !clean || NON_ERROR_NOTICE_RE.test(clean)
}

export function isUnreachableError({
  message = '',
  status = null,
  networkError = false,
  online = typeof globalThis.navigator?.onLine === 'boolean' ? globalThis.navigator.onLine : true,
  authExpired = false,
  serverReachable = true,
  brokerDown = false,
  connectionDown = false,
  isPlugin = false,
  requestPath = '',
} = {}) {
  if (authExpired) return true
  if (online === false) return true
  if (brokerDown) return true
  if (connectionDown) return true
  if (serverReachable === false) return true
  if (networkError) return true
  if (status === 0 || status === 401) return true
  const upstream = isPlugin || isPluginOrUpstreamPath(requestPath)
  const clean = cleanInline(message, 400)
  if (!upstream && (UNREACHABLE_TEXT_RE.test(clean) || UNREACHABLE_INNER_RE.test(clean))) return true
  if (!upstream && /^the sign-in code couldn[’']t be read\. we[’']ll try again/i.test(clean)) return true
  return false
}

export function pickDefaultAgent(agents = [], attentionPersona = null, { avoidEngine = null, providers = [] } = {}) {
  const awake = (Array.isArray(agents) ? agents : []).filter(a => a && !a.archived && typeof a.id === 'string' && a.id)
  if (!awake.length) return null
  const eligible = avoidEngine ? awake.filter(a => agentCanAnswer(a, { avoidEngine, providers })) : awake
  if (!eligible.length) return null
  if (attentionPersona) {
    const chosen = eligible.find(a => a.id === attentionPersona)
    if (chosen) return chosen
  }
  return eligible.find(a => a.starter)
    ?? eligible.find(a => a.id === 'iris')
    ?? eligible[0]
    ?? null
}

function agentCanAnswer(agent, { avoidEngine = null, providers = [] } = {}) {
  if (!avoidEngine) return true
  const engine = agent?.engine ?? null
  if (engine && engine === avoidEngine) return false
  if (engine && Array.isArray(providers) && providers.length) {
    const p = providers.find(row => row.id === engine)
    if (p && p.connected === false) return false
  }
  return true
}

const PLACEHOLDER_THREAD_TITLE_RE = /^(?:new thread|opening…|opening\.\.\.|untitled thread)$/i

function capTitleSegment(value, max = 48) {
  const clean = cleanInline(value, 200)
  if (!clean || clean.length <= max) return clean
  const slice = clean.slice(0, max - 1)
  const lastSpace = slice.lastIndexOf(' ')
  const cut = lastSpace >= Math.floor(max * 0.5) ? slice.slice(0, lastSpace) : slice
  return `${cut.replace(/[,;:—–\-\s]+$/, '')}…`
}

export function formatThreadErrorPage(page = '', threadTitle = '') {
  const cleanPage = cleanInline(page, 300)
  const cleanTitle = cleanInline(threadTitle, 120)
  if (!cleanPage || !cleanTitle || PLACEHOLDER_THREAD_TITLE_RE.test(cleanTitle)) return cleanPage
  if (/^thread\s+[—–-]\s+/i.test(cleanPage)) return cleanPage
  if (/^thread$/i.test(cleanPage)) return cleanInline(`Thread — ${cleanTitle}`, 300)
  const sub = cleanPage.match(/^thread\s*›\s*(.+)$/i)
  if (sub) return cleanInline(`Thread — ${cleanTitle} › ${sub[1]}`, 300)
  return cleanPage
}

export function pickTargetAgent({
  inThread = false,
  thread = null,
  threadUsable = true,
  agents = [],
  attentionPersona = null,
  providers = [],
  avoidEngine = null,
} = {}) {
  const awake = (Array.isArray(agents) ? agents : []).filter(a => a && !a.archived && typeof a.id === 'string' && a.id)
  if (!awake.length) return null
  const byId = new Map(awake.map(a => [a.id, a]))
  const canUse = (agent, member = null) => {
    if (!agent) return false
    if (!avoidEngine) return true
    // New dedicated error threads run on the agent's own configured engine,
    // not a per-thread override from the source thread.
    const engine = agent.engine ?? member?.engine ?? null
    if (engine === avoidEngine) return false
    if (engine && Array.isArray(providers) && providers.length) {
      const p = providers.find(row => row.id === engine)
      if (p && p.connected === false) return false
    }
    return true
  }

  const sourceThreadId = (inThread && thread?.id && thread.id !== 'new-thread') ? thread.id : null

  if (inThread && thread?.id && threadUsable) {
    const members = Array.isArray(thread.members) ? thread.members : []
    if (thread.default && byId.has(thread.default)) {
      const defAgent = byId.get(thread.default)
      const defMember = members.find(m => m.persona === thread.default)
      if (canUse(defAgent, defMember)) {
        return { agent: defAgent, threadId: null, inThread: false, sourceThreadId }
      }
    }
    const awakeMembers = members
      .filter(m => byId.has(m.persona))
      .filter(m => canUse(byId.get(m.persona), m))
    if (awakeMembers.length) {
      const preferred = (attentionPersona && awakeMembers.find(m => m.persona === attentionPersona))
        ?? [...awakeMembers].sort((a, b) => String(b.last_spoke_at ?? '').localeCompare(String(a.last_spoke_at ?? '')))[0]
      return { agent: byId.get(preferred.persona), threadId: null, inThread: false, sourceThreadId }
    }
    const fallback = pickDefaultAgent(awake, attentionPersona, { avoidEngine, providers })
    if (!fallback) return null
    return { agent: fallback, threadId: null, inThread: false, sourceThreadId }
  }

  const chosen = pickDefaultAgent(awake, attentionPersona, { avoidEngine, providers })
  if (!chosen) return null
  return { agent: chosen, threadId: null, inThread: false, sourceThreadId }
}

export function errorThreadTitle(page = '', threadTitle = '') {
  const explicit = cleanInline(typeof threadTitle === 'string' ? threadTitle : (threadTitle?.threadTitle ?? ''), 200)
  if (explicit && !PLACEHOLDER_THREAD_TITLE_RE.test(explicit)) {
    const stripped = explicit.replace(/^error in\s+/i, '').trim()
    if (stripped && !/^loam$/i.test(stripped) && !/^thread$/i.test(stripped)) {
      return `Error in ${capTitleSegment(stripped)}`
    }
  }
  const clean = cleanInline(page, 300)
  if (!clean) return 'Error in Loam'
  const top = clean.split('›')[0].trim()
  const threadMatch = top.match(/^thread\s+[—–-]\s*(.+)$/i)
  if (threadMatch) {
    const inner = threadMatch[1].replace(/\s*\(\/threads\/[^)]+\)\s*$/i, '').replace(/^error in\s+/i, '').trim()
    if (inner && !PLACEHOLDER_THREAD_TITLE_RE.test(inner) && !/^loam$/i.test(inner) && !/^thread$/i.test(inner)) {
      return `Error in ${capTitleSegment(inner)}`
    }
    return 'Error in Loam'
  }
  const place = top.split('(')[0].trim()
  if (!place || /^loam$/i.test(place) || /^thread$/i.test(place)) return 'Error in Loam'
  return `Error in ${capTitleSegment(place)}`
}

export function buttonLabel(agentName, { compact = false, sending = false, sent = false } = {}) {
  const who = cleanInline(agentName || 'your agent', 40) || 'your agent'
  if (sending) return `Asking ${who}…`
  if (sent) return `Asked ${who}`
  if (compact) return `Ask ${who}`
  return `Ask ${who} about this`
}

export function detectPluginGatewayError(doc) {
  if (!doc) return null
  const contentType = String(doc.contentType || '').toLowerCase()
  const raw = cleanBlock(doc.body?.innerText ?? doc.body?.textContent ?? '', 600)
  if (!raw) return null
  if (contentType && contentType !== 'text/plain' && !contentType.startsWith('text/plain;')) return null
  if (/^[a-z0-9][a-z0-9_-]*'s server is not answering:/i.test(raw)) {
    return { message: raw, status: 502 }
  }
  if (/^no plugin ['"][^'"]+['"] has a server here$/i.test(raw)) {
    return { message: raw, status: 404 }
  }
  if (/^a plugin's address is \/x\/<id>\/$/i.test(raw)) {
    return { message: raw, status: 404 }
  }
  if (/^a plugin's server takes changes from its own origin's pages only$/i.test(raw)) {
    return { message: raw, status: 403 }
  }
  return null
}

function loadCounts(storage) {
  const map = new Map()
  if (!storage) return map
  try {
    const raw = storage.getItem(COUNTS_KEY)
    if (!raw) return map
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return map
    for (const row of parsed) {
      if (Array.isArray(row) && typeof row[0] === 'string' && row[1] && typeof row[1].count === 'number') {
        map.set(row[0], {
          count: Math.max(1, Math.min(10000, Math.floor(row[1].count))),
          firstAt: typeof row[1].firstAt === 'string' ? row[1].firstAt : '',
          lastAt: typeof row[1].lastAt === 'string' ? row[1].lastAt : '',
        })
      }
    }
  } catch { /* ignore private-browsing / corrupt storage */ }
  return map
}

function saveCounts(storage, map) {
  if (!storage) return
  try {
    const entries = [...map.entries()].slice(-MAX_COUNTS)
    storage.setItem(COUNTS_KEY, JSON.stringify(entries))
  } catch { /* ignore quota errors */ }
}

function defaultStorage() {
  try { return globalThis.sessionStorage ?? null } catch { return null }
}

export function createErrorTracker({ storage = defaultStorage(), now = () => Date.now() } = {}) {
  const counts = loadCounts(storage)
  const metaByMessage = new Map()
  const recentRequests = []
  let lastInteraction = null
  let serverReachable = true
  let previousVisible = new Set()
  let currentVisible = new Set()
  let inPass = false
  let lastEventSeq = 0

  function bumpCount(key, iso) {
    if (!key) return { count: 1, firstAt: iso, lastAt: iso }
    const existing = counts.get(key)
    const next = existing
      ? { count: Math.min(10000, existing.count + 1), firstAt: existing.firstAt || iso, lastAt: iso }
      : { count: 1, firstAt: iso, lastAt: iso }
    counts.delete(key)
    counts.set(key, next)
    while (counts.size > MAX_COUNTS) counts.delete(counts.keys().next().value)
    saveCounts(storage, counts)
    return next
  }

  function recordServerReachable() {
    serverReachable = true
  }

  function recordInteraction(label, ts = now()) {
    const clean = cleanInline(label, 240)
    if (!clean) return
    lastInteraction = { label: clean, ts }
  }

  function recentAction(ts = now()) {
    if (!lastInteraction) return ''
    if (ts - lastInteraction.ts > INTERACTION_WINDOW_MS) return ''
    return lastInteraction.label
  }

  function recordFailedRequest({ method = 'GET', path = '', status = null, message = '', networkError = false, isPlugin = false, ts = now() } = {}) {
    const redactedPath = redactRequestPath(path)
    const upstream = isPlugin || isPluginOrUpstreamPath(redactedPath)
    if (networkError || status === 0) {
      serverReachable = false
    } else if (typeof status === 'number' && status >= 200 && status < 500) {
      serverReachable = true
    } else if (typeof status === 'number' && status >= 500 && !upstream && [502, 504].includes(status)) {
      serverReachable = false
    }
    const iso = toUtcSecondIso(ts)
    const cleanMsg = cleanBlock(message, 1500)
    const msgKey = normalizeFingerprint(cleanMsg)
    const seq = ++lastEventSeq
    const entry = {
      seq,
      ts,
      iso,
      method: cleanInline(method, 16).toUpperCase() || 'GET',
      path: redactedPath,
      status: typeof status === 'number' && Number.isInteger(status) ? status : null,
      message: cleanMsg,
      msgKey,
      networkError: Boolean(networkError),
      isPlugin: upstream,
      action: recentAction(ts),
    }
    recentRequests.push(entry)
    while (recentRequests.length > MAX_REQUESTS) recentRequests.shift()
    if (msgKey) {
      const prev = metaByMessage.get(msgKey)
      const rec = bumpCount(msgKey, iso)
      metaByMessage.set(msgKey, { ...entry, action: entry.action || prev?.action || '', count: rec.count, firstAt: rec.firstAt, lastAt: rec.lastAt, bumpedAt: ts, rendered: false })
    }
    return entry
  }

  function recordErrorEvent({ message = '', surface = '', status = null, method = '', path = '', action = '', detail = '', ts = now() } = {}) {
    const cleanMsg = cleanBlock(message, 1500)
    const msgKey = normalizeFingerprint(cleanMsg)
    if (!msgKey) return null
    const iso = toUtcSecondIso(ts)
    const prev = metaByMessage.get(msgKey)
    const duplicateOfRecentRequest = prev && (ts - prev.bumpedAt) < 500 && prev.seq === lastEventSeq
    const rec = duplicateOfRecentRequest
      ? (counts.get(msgKey) ?? { count: 1, firstAt: iso, lastAt: iso })
      : bumpCount(msgKey, iso)
    const matchedReq = (method || path || status != null)
      ? {
          method: cleanInline(method, 16).toUpperCase() || undefined,
          path: path ? redactRequestPath(path) : undefined,
          status: typeof status === 'number' && Number.isInteger(status) ? status : undefined,
        }
      : findMatchingRequest(cleanMsg, ts)
    const entry = {
      seq: prev?.seq ?? lastEventSeq,
      ts,
      iso,
      surface: cleanInline(surface, 80),
      message: cleanMsg,
      method: matchedReq?.method ?? prev?.method,
      path: matchedReq?.path ?? prev?.path,
      status: matchedReq?.status ?? prev?.status ?? null,
      networkError: prev?.networkError ?? false,
      isPlugin: prev?.isPlugin ?? isPluginOrUpstreamPath(matchedReq?.path ?? ''),
      action: cleanInline(action, 240) || recentAction(ts) || prev?.action || '',
      detail: cleanBlock(detail, 1500) || prev?.detail || '',
      count: rec.count,
      firstAt: rec.firstAt,
      lastAt: rec.lastAt,
      bumpedAt: ts,
      rendered: false,
    }
    metaByMessage.set(msgKey, entry)
    return entry
  }

  function findMatchingRequest(message, ts = now()) {
    const key = normalizeFingerprint(message)
    for (let i = recentRequests.length - 1; i >= 0; i -= 1) {
      const item = recentRequests[i]
      if (ts - item.ts > REQUEST_MATCH_WINDOW_MS) break
      if (key && item.msgKey && (item.msgKey === key || key.includes(item.msgKey.slice(1)) || item.msgKey.includes(key.slice(1)))) {
        return item
      }
    }
    return null
  }

  function beginRenderPass() {
    inPass = true
    currentVisible = new Set()
  }

  function endRenderPass() {
    if (!inPass) return
    previousVisible = currentVisible
    currentVisible = new Set()
    inPass = false
  }

  function observeVisible(message, surface = '', ts = now()) {
    const cleanMsg = cleanBlock(message, 1500)
    const msgKey = normalizeFingerprint(cleanMsg)
    if (!msgKey) return
    const surfaceKey = normalizeFingerprint(cleanMsg, surface)
    if (inPass) currentVisible.add(surfaceKey)
    if (previousVisible.has(surfaceKey)) return
    const prev = metaByMessage.get(msgKey)
    if (prev && (!prev.rendered || (ts - prev.bumpedAt) < RECENT_EVENT_DEDUPE_MS)) {
      prev.rendered = true
      return
    }
    const iso = toUtcSecondIso(ts)
    const rec = bumpCount(msgKey, iso)
    const matched = findMatchingRequest(cleanMsg, ts)
    metaByMessage.set(msgKey, {
      seq: matched?.seq ?? lastEventSeq,
      ts,
      iso,
      surface: cleanInline(surface, 80),
      message: cleanMsg,
      method: matched?.method ?? prev?.method,
      path: matched?.path ?? prev?.path,
      status: matched?.status ?? prev?.status ?? null,
      networkError: matched?.networkError ?? false,
      isPlugin: matched?.isPlugin ?? isPluginOrUpstreamPath(matched?.path ?? ''),
      action: matched?.action || recentAction(ts) || prev?.action || '',
      detail: prev?.detail || '',
      count: rec.count,
      firstAt: rec.firstAt,
      lastAt: rec.lastAt,
      bumpedAt: ts,
      rendered: true,
    })
  }

  function lookup(message, ts = now()) {
    const msgKey = normalizeFingerprint(message)
    const stored = msgKey ? counts.get(msgKey) : null
    const meta = msgKey ? metaByMessage.get(msgKey) : null
    const matched = findMatchingRequest(message, ts)
    return {
      count: Math.max(1, stored?.count ?? meta?.count ?? 1),
      firstAt: stored?.firstAt || meta?.firstAt || matched?.iso || toUtcSecondIso(ts),
      lastAt: stored?.lastAt || meta?.lastAt || matched?.iso || toUtcSecondIso(ts),
      action: meta?.action || matched?.action || recentAction(ts) || '',
      request: (meta?.path || meta?.status != null || matched?.path || matched?.status != null)
        ? {
            ...(meta?.method || matched?.method ? { method: meta?.method || matched?.method } : {}),
            ...(meta?.path || matched?.path ? { path: meta?.path || matched?.path } : {}),
            ...(typeof (meta?.status ?? matched?.status) === 'number' ? { status: meta?.status ?? matched?.status } : {}),
          }
        : null,
      networkError: Boolean(matched?.networkError ?? meta?.networkError),
      isPlugin: Boolean(matched?.isPlugin ?? meta?.isPlugin),
      detail: meta?.detail || '',
    }
  }

  function resetReachability(value = true) {
    serverReachable = Boolean(value)
  }

  return {
    get serverReachable() { return serverReachable },
    recordServerReachable,
    resetReachability,
    recordInteraction,
    recordFailedRequest,
    recordErrorEvent,
    beginRenderPass,
    endRenderPass,
    observeVisible,
    lookup,
  }
}

export function describeInteractionTarget(target) {
  if (!target || typeof target.closest !== 'function') return ''
  if (target.closest('.ask-agent-btn')) return ''
  const link = target.closest('a[href], [data-file-ref], [data-ref], .filelink, .wikilink')
  if (link) {
    const rawHref = link.getAttribute?.('href') || ''
    const ref = link.getAttribute?.('data-file-ref') || link.getAttribute?.('data-ref') || (rawHref === '#' ? '' : rawHref)
    const label = cleanInline(link.textContent || link.getAttribute?.('aria-label') || '', 120)
    const safeRef = ref && !/^javascript:/i.test(ref) ? redactRequestPath(ref, 160) : ''
    const meaningfulRef = safeRef && safeRef !== '/' ? safeRef : ''
    if (meaningfulRef && (!label || label.length > 80)) return `Tapped link "${meaningfulRef}"`
    if (label && meaningfulRef && label !== meaningfulRef) return `Tapped link "${label}" (${meaningfulRef})`
    if (label) return `Tapped link "${label}"`
    if (meaningfulRef) return `Tapped link "${meaningfulRef}"`
  }
  const btn = target.closest('button, [role="button"], [role="menuitem"], [role="switch"], summary')
  if (btn) {
    const label = cleanInline(btn.getAttribute?.('aria-label') || btn.getAttribute?.('title') || btn.textContent || '', 120)
    if (label) return `Tapped "${label}"`
  }
  return ''
}

function bindDocumentInteractions() {
  if (interactionBound || typeof document === 'undefined' || typeof document.addEventListener !== 'function') return
  interactionBound = true
  document.addEventListener('click', (event) => {
    const label = describeInteractionTarget(event.target)
    if (label) activeTracker?.recordInteraction(label)
  }, { capture: true, passive: true })
  document.addEventListener('submit', (event) => {
    const form = event.target
    const label = cleanInline(form?.getAttribute?.('aria-label') || '', 100)
    activeTracker?.recordInteraction(label ? `Submitted "${label}"` : 'Submitted form')
  }, { capture: true, passive: true })
}

export function buildErrorHandoff(spec = {}, ctx = {}) {
  const nowTs = typeof ctx.now === 'function' ? ctx.now() : Date.now()
  const message = cleanBlock(spec.message ?? '', 1500)
  const trackerInfo = ctx.tracker ? ctx.tracker.lookup(message, nowTs) : null
  const surface = cleanInline(spec.surface || '', 80)
  const rawPage = cleanInline(spec.page || ctx.page || '', 300)
  const threadTitle = cleanInline(spec.threadTitle || ctx.threadTitle || '', 120)
  const page = formatThreadErrorPage(rawPage, threadTitle)
  const route = redactRequestPath(spec.route ?? ctx.route ?? globalThis.location?.pathname ?? '/', 300).split('?')[0]
  const action = cleanInline(spec.action || trackerInfo?.action || '', 240)
  const rawReq = spec.request ?? trackerInfo?.request ?? null
  let request = null
  if (rawReq && typeof rawReq === 'object') {
    const method = cleanInline(rawReq.method || '', 16).toUpperCase()
    const path = rawReq.path ? redactRequestPath(rawReq.path, 400) : ''
    const status = typeof rawReq.status === 'number' && Number.isInteger(rawReq.status) ? rawReq.status : null
    if (method || path || status !== null) {
      request = {
        ...(method ? { method } : {}),
        ...(path ? { path } : {}),
        ...(status !== null ? { status } : {}),
      }
    }
  } else if (typeof spec.status === 'number' && Number.isInteger(spec.status)) {
    request = { status: spec.status }
  }
  const occurredAt = toUtcSecondIso(spec.occurred_at || trackerInfo?.lastAt || nowTs)
  const firstSeenAt = toUtcSecondIso(spec.first_seen_at || trackerInfo?.firstAt || occurredAt)
  const sessionCount = Math.max(1, Math.min(10000, Math.floor(spec.session_count ?? trackerInfo?.count ?? 1)))
  const version = cleanInline(spec.version || ctx.version || '', 64)
  const detail = cleanBlock(spec.detail || trackerInfo?.detail || '', 1500)
  const agentId = cleanInline(ctx.agent?.id || spec.agent || '', 64).toLowerCase()
  const agentName = cleanInline(ctx.agent?.name || spec.agentName || agentId || 'your agent', 64)

  const handoff = {
    message,
    ...(page ? { page } : {}),
    ...(route ? { route } : {}),
    ...(surface ? { surface } : {}),
    ...(action ? { action } : {}),
    ...(request ? { request } : {}),
    occurred_at: occurredAt,
    ...(firstSeenAt && sessionCount > 1 ? { first_seen_at: firstSeenAt } : {}),
    ...(version ? { version } : {}),
    session_count: sessionCount,
    ...(agentId ? { agent: agentId } : {}),
    ...(detail ? { detail } : {}),
  }

  return {
    text: `You asked ${agentName} about an error`,
    error_handoff: handoff,
  }
}

export function newSubmissionId() {
  const random = globalThis.crypto?.randomUUID?.()?.replaceAll('-', '')
    ?? `${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 12)}`
  return `err_${random}`.slice(0, 64)
}

export function canOfferErrorHandoff(spec = {}, host = activeHost) {
  if (!host) return null
  const message = cleanBlock(spec.message ?? '', 1500)
  if (!message || isNonErrorNotice(message) || isTrivialValidationError(message)) return null
  const env = host.state(spec)
  if (!env || env.onboarding || env.agentsCanRun === false || env.fixture) return null
  const tracker = host.tracker ?? activeTracker
  const looked = tracker ? tracker.lookup(message) : null
  const status = spec.status ?? spec.request?.status ?? looked?.request?.status ?? null
  const requestPath = spec.request?.path ?? looked?.request?.path ?? ''
  const unreachable = isUnreachableError({
    message,
    status,
    networkError: Boolean(spec.networkError || looked?.networkError),
    online: env.online,
    authExpired: env.authExpired,
    serverReachable: env.serverReachable ?? tracker?.serverReachable ?? true,
    brokerDown: env.brokerDown,
    connectionDown: spec.inThread ? env.connectionDown : false,
    isPlugin: Boolean(spec.isPlugin || looked?.isPlugin),
    requestPath,
  })
  if (unreachable) return null
  const target = pickTargetAgent({
    inThread: Boolean(spec.inThread ?? env.inThread),
    thread: spec.thread ?? env.thread ?? null,
    threadUsable: spec.threadUsable ?? env.threadUsable ?? true,
    agents: env.agents ?? [],
    attentionPersona: env.attentionPersona ?? null,
    providers: env.providers ?? [],
    avoidEngine: spec.avoidEngine ?? null,
  })
  if (!target) return null
  return { message, env, target, tracker }
}

export function configureErrorHandoff(host) {
  activeHost = host ?? null
  activeTracker = host?.tracker ?? (host ? createErrorTracker() : null)
  IN_FLIGHT.clear()
  RECENT_SENT.clear()
  SEND_FAILURES.clear()
  if (host) {
    bindDocumentInteractions()
    setAlertHandoff(attachAlertHandoff)
  } else {
    setAlertHandoff(null)
  }
  return activeTracker
}

export function getErrorTracker() {
  return activeTracker
}

export function recordFailedRequest(info) {
  return activeTracker?.recordFailedRequest(info) ?? null
}

export function recordServerReachable() {
  activeTracker?.recordServerReachable()
}

export function recordErrorEvent(info) {
  return activeTracker?.recordErrorEvent(info) ?? null
}

export function beginErrorRenderPass() {
  activeTracker?.beginRenderPass()
}

export function endErrorRenderPass() {
  activeTracker?.endRenderPass()
}

export function askAgentButton(spec = {}, { host = activeHost, make = h } = {}) {
  const ready = canOfferErrorHandoff(spec, host)
  if (!ready) return null
  const { message, env, target, tracker } = ready
  const surface = cleanInline(spec.surface || env.surface || 'app', 80)
  if (!spec.skipObserve) tracker?.observeVisible(message, surface)
  const key = `${target.sourceThreadId ?? 'new'}|${normalizeFingerprint(message, surface)}`
  const sending = IN_FLIGHT.has(key)
  const sentAt = RECENT_SENT.get(key)
  const sent = Boolean(sentAt && Date.now() - sentAt < 6000)
  const failedNote = SEND_FAILURES.get(key) || ''
  const variant = spec.variant || 'quiet'
  const compact = Boolean(spec.compact)
  const cls = [
    variant === 'capsule' ? 'tt-end-ask ask-agent-btn'
      : variant === 'banner' ? 'pillbtn ask-agent-btn ask-agent-banner'
      : variant === 'pill' ? 'pillbtn content-mark ask-agent-btn ask-agent-pill'
      : variant === 'inline' ? 'quietlink ask-agent-btn ask-agent-inline'
      : variant === 'toast' ? 'listnotice-act ask-agent-btn ask-agent-toast'
      : 'quietlink ask-agent-btn ask-agent-quiet',
    spec.className || '',
  ].filter(Boolean).join(' ')
  const label = buttonLabel(target.agent.name, { compact, sending, sent })
  const aria = `Ask ${target.agent.name} about this error`

  const trigger = async (event) => {
    event?.preventDefault?.()
    event?.stopPropagation?.()
    if (IN_FLIGHT.has(key)) return
    const clickedPanel = event?.currentTarget?.closest?.('[data-panel]')?.getAttribute?.('data-panel') || spec.panel || null
    const freshSpec = { ...spec, panel: clickedPanel, surface }
    const fresh = canOfferErrorHandoff(freshSpec, host)
    if (!fresh) {
      host.redraw?.()
      return
    }
    SEND_FAILURES.delete(key)
    const sourceThreadTitle = freshSpec.threadTitle || fresh.env.threadTitle || ''
    const payload = buildErrorHandoff(freshSpec, {
      tracker: fresh.tracker,
      page: freshSpec.page || fresh.env.page,
      route: freshSpec.route || fresh.env.route,
      threadTitle: sourceThreadTitle,
      version: fresh.env.version,
      agent: fresh.target.agent,
    })
    const promise = (async () => {
      try {
        await host.send({
          ...payload,
          submission_id: newSubmissionId(),
          target: fresh.target,
          sourceThreadTitle,
          panel: clickedPanel,
          spec: freshSpec,
        })
        RECENT_SENT.set(key, Date.now())
        freshSpec.onSent?.({ target: fresh.target, payload })
      } catch (err) {
        if (!err?.status || err.status === 0) {
          fresh.tracker?.resetReachability(false)
        } else {
          SEND_FAILURES.set(key, cleanInline(err.message || 'Couldn’t reach your agent.', 140))
        }
      } finally {
        IN_FLIGHT.delete(key)
        host.redraw?.()
      }
    })()
    IN_FLIGHT.set(key, promise)
    host.redraw?.()
    return promise
  }

  if (variant === 'capsule') {
    return make('button', {
      type: 'button',
      class: cls,
      disabled: sending,
      title: failedNote || null,
      'aria-label': aria,
      'data-ask-agent': target.agent.id,
      'data-error-surface': surface,
      onclick: trigger,
    }, make('span', { text: label }), make('span', { class: 'tt-end-ask-chev', 'aria-hidden': 'true', text: '›' }))
  }

  return make('button', {
    type: 'button',
    class: cls,
    disabled: sending,
    title: failedNote || (compact ? aria : null),
    'aria-label': aria,
    'data-ask-agent': target.agent.id,
    'data-error-surface': surface,
    onclick: trigger,
    text: label,
  })
}

export function errorActions(existingActions = [], spec = {}, { className = 'error-actions', make = h } = {}) {
  const items = (Array.isArray(existingActions) ? existingActions : [existingActions]).filter(Boolean)
  const ask = askAgentButton(spec, { make })
  if (ask) items.push(ask)
  if (!items.length) return null
  return make('div', { class: className }, ...items)
}

export function errorBanner({
  message,
  lead = null,
  extra = null,
  actions = [],
  className = 'banner',
  surface = 'banner',
  props = {},
  ...rest
} = {}) {
  const body = lead || extra
    ? [
        lead ? h('div', { class: 'fs-errlead', text: lead }) : null,
        h('div', { class: 'banner-text', text: message }),
        extra,
      ]
    : h('div', { class: 'banner-text', text: message })
  const actionRow = errorActions(actions, {
    message,
    surface,
    variant: 'banner',
    ...rest,
  }, { className: 'banner-actions' })
  return h('div', {
    class: `${className}${actionRow ? ' has-actions' : ''}`,
    role: 'alert',
    'data-error-handoff': 'own',
    ...props,
  }, body, actionRow)
}

function hasAskButton(node) {
  if (!node) return false
  if (typeof node.querySelector === 'function') return Boolean(node.querySelector('.ask-agent-btn'))
  for (const child of node.childNodes ?? []) {
    if (child.nodeType === 1) {
      if (String(child.className || '').includes('ask-agent-btn')) return true
      if (hasAskButton(child)) return true
    }
  }
  return false
}

function extractAlertParts(node) {
  const parts = []
  const details = []
  function walk(el, inDetails) {
    for (const child of el.childNodes ?? []) {
      if (child.nodeType === 3) {
        const text = child.nodeValue ?? ''
        if (text.trim()) (inDetails ? details : parts).push(text.trim())
        continue
      }
      if (child.nodeType !== 1) continue
      const tag = child.tagName?.toUpperCase?.() ?? ''
      if (tag === 'BUTTON' || tag === 'SCRIPT' || tag === 'STYLE' || child.getAttribute?.('aria-hidden') === 'true') continue
      if (tag === 'DETAILS') {
        walk(child, true)
        continue
      }
      if (inDetails && tag === 'SUMMARY') continue
      walk(child, inDetails)
    }
  }
  walk(node, false)
  return {
    message: cleanBlock(parts.join(' '), 1500),
    detail: cleanBlock(details.join('\n'), 1500),
  }
}

function attachAlertHandoff(node, props, make) {
  if (!activeHost) return
  const mode = props['data-error-handoff']
  if (mode === 'own' || mode === 'skip') return
  if (hasAskButton(node)) return
  const { message, detail } = extractAlertParts(node)
  if (!message) return
  const cls = String(props.class || '')
  const tag = node.tagName?.toUpperCase?.() ?? ''
  const isBanner = /\bbanner\b/.test(cls)
  const isPlugin = /\b(?:gb-|sh-|dc-|plugin-)/.test(cls)
  const scope = props['data-error-scope']
  const inThread = scope === 'thread'
    ? true
    : scope === 'outside'
      ? false
      : /\bqrefused\b/.test(cls)
  const surface = props['data-error-surface']
    || (isBanner ? 'banner' : isPlugin ? 'plugin-alert' : 'alert')
  const variant = isBanner ? 'banner' : (tag === 'P' || tag === 'SPAN' ? 'inline' : 'quiet')
  const btn = askAgentButton({
    message,
    detail: detail || undefined,
    surface,
    variant,
    isPlugin,
    inThread,
  }, { make })
  if (!btn) return
  if (isBanner) {
    node.append(make('div', { class: 'banner-actions' }, btn))
  } else if (tag === 'P' || tag === 'SPAN') {
    node.append(document.createTextNode(' '), btn)
  } else {
    node.append(btn)
  }
}

export function formatErrorHandoffRows(handoff, formatWhen = value => value) {
  if (!handoff || typeof handoff !== 'object') return []
  const rows = []
  if (handoff.message) rows.push({ label: 'Shown', value: handoff.message })
  const page = handoff.page && handoff.route && !handoff.page.includes(handoff.route)
    ? `${handoff.page} (${handoff.route})`
    : (handoff.page || handoff.route || '')
  if (page) rows.push({ label: 'Where', value: page })
  if (handoff.action) rows.push({ label: 'Action', value: handoff.action })
  if (handoff.request && typeof handoff.request === 'object') {
    const bits = [handoff.request.method, handoff.request.path].filter(Boolean).join(' ')
    const status = typeof handoff.request.status === 'number' ? `status ${handoff.request.status}` : ''
    const reqValue = [bits, status ? `(${status})` : ''].filter(Boolean).join(' ')
    if (reqValue) rows.push({ label: 'Request', value: reqValue })
  }
  if (handoff.occurred_at) rows.push({ label: 'When', value: formatWhen(handoff.occurred_at) || handoff.occurred_at })
  if (handoff.version) rows.push({ label: 'Loam', value: handoff.version })
  const count = Number(handoff.session_count)
  if (Number.isFinite(count) && count > 1) {
    const first = handoff.first_seen_at && handoff.first_seen_at !== handoff.occurred_at
      ? ` (first ${formatWhen(handoff.first_seen_at) || handoff.first_seen_at})`
      : ''
    rows.push({ label: 'This session', value: `Seen ${count} times${first}` })
  } else {
    rows.push({ label: 'This session', value: 'First time' })
  }
  if (handoff.detail) rows.push({ label: 'Detail', value: handoff.detail, mono: true })
  return rows
}
