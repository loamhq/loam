// Views over thread records for the shared waiting and speech UI.
import { formatTime, formatDate, formatDateTime, calendarDay } from './time.js'
import { awaitingPhrase } from './awaiting.js'
import { threadTurns, messageSegments } from './thread-record.js'
import { modelLabel, providerDisplayName, effortsOf, defaultsOf, listedModelName, parseModelEffort } from './providers.js'

export function replyLabels(message, providers = []) {
  const provider = providers.find((p) => p.id === message.engine)
  return { provider: providerDisplayName(message.engine, providers),
    model: modelLabel(provider, message.model).fullName }
}

// The same short label as the composer; the recorded ID still owns run identity.
export function replyChip(message, providers = []) {
  if (message.preset === true) return { provider: null, model: null, fullModel: null }
  const labels = replyLabels(message, providers)
  // Hide the provider’s synthetic error model from the model chip.
  const named = /^<.*>$/.test(message.model ?? '') ? null : message.model
  const model = modelLabel(providers.find((p) => p.id === message.engine), named)
  return { ...labels, model: model.name, fullModel: model.fullName }
}

// Aliases remain saved choices. The composer reads today's target; history
// belongs to each reply. Only older brokers need the latest-reply fallback.
export function composerModel(member, messages, providers = []) {
  const provider = providers.find((p) => p.id === member.engine)
  const targetModel = member.model ?? member.default_model ?? null
  const label = modelLabel(provider, targetModel).name ?? 'Agent’s default'
  const alias = member.engine === 'claude-code' && /^[a-z]+(?:\[1m\])?$/i.test(targetModel ?? '')
  const entry = provider?.models?.find((model) => model?.id === targetModel)
  let baseName, baseTitle
  if (alias && entry && Object.hasOwn(entry, 'resolves_to')) {
    const resolved = modelLabel(provider, entry.resolves_to).name
    baseName = resolved ?? label
    baseTitle = `Agent's choice: ${label}${resolved ? ` (now ${resolved})` : ''}`
  } else {
    const latest = messages.findLast((m) => m.author === member.persona && !m.streaming && m.kind !== 'system' && replyHasContent(m))
    const used = alias && latest?.engine === member.engine && typeof latest.model === 'string' && latest.model.startsWith(`claude-${targetModel}-`) ? latest.model : null
    baseName = used ? modelLabel(provider, used).name : label
    baseTitle = alias ? `Agent's choice: ${label}${used ? ` (latest reply used ${used})` : ''}` : null
  }
  const effectiveModelId = targetModel ?? defaultsOf(provider).model ?? null
  const offered = effortsOf(provider, effectiveModelId)
  const parsed = provider?.id === 'antigravity'
    ? parseModelEffort(effectiveModelId, listedModelName(provider, effectiveModelId))
    : { encoded: false, level: null }
  const variantLevel = parsed.encoded ? parsed.level : null
  const effectiveEntry = provider?.models?.find((model) => model?.id === effectiveModelId)
  const nonReasoning = provider?.id !== 'antigravity'
    && effectiveEntry && Array.isArray(effectiveEntry.efforts) && effectiveEntry.efforts.length === 0
  const explicitEffort = member.effort ?? null
  const fits = (lvl) => Boolean(lvl) && (offered.some((e) => e.id === lvl) || (variantLevel && lvl === variantLevel))
  const effort = nonReasoning ? null
    : (explicitEffort && (fits(explicitEffort) || offered.length > 0)) ? explicitEffort
    : fits(member.default_effort) ? member.default_effort
    : variantLevel ? variantLevel
    : fits(defaultsOf(provider).effort) ? defaultsOf(provider).effort
    : null
  if (!effort) return { name: baseName, title: baseTitle }
  return {
    name: `${baseName} · ${effort}`,
    title: baseTitle ? `${baseTitle} · Thinking: ${effort}` : null,
    effort,
  }
}

// Calendar days, in the reader's time zone, rather than elapsed 24-hour blocks.
// Inject the clock/zone for boundary tests; the page uses the browser's zone.
export function replyTimestamp(value, { now = Date.now(), timeZone, locale } = {}) {
  if (typeof value !== 'string' || !value.trim()) return null
  const date = new Date(value), current = new Date(now)
  if (!Number.isFinite(+date) || !Number.isFinite(+current)) return null
  const context = { locale, timeZone }
  const sent = calendarDay(date, context), today = calendarDay(current, context), ago = today.number - sent.number
  const time = formatTime(date, context)
  const text = ago === 0 ? time : ago > 0 && ago < 7 ? `${formatDate(date, { weekday: 'short' }, context)} ${time}`
    : `${formatDate(date, { month: 'short', day: 'numeric', ...(sent.year !== today.year ? { year: 'numeric' } : {}) }, context)}, ${time}`
  return { text, title: formatDateTime(date, { dateStyle: 'full', timeStyle: 'long' }, context), dateTime: date.toISOString() }
}

export function mentionChoices(agents, query = '') {
  return [{ id: 'all', name: 'Everyone', sub: 'everyone in this thread', everyone: true }, ...agents]
    .filter((a) => `${a.name} ${a.id}${a.everyone ? ' everyone' : ''}`.toLowerCase().includes(query.toLowerCase()))
}

export function backgroundCount(record) {
  return Number.isInteger(record?.background) && record.background > 0 ? record.background : 0
}
// The member count includes the brief gap before a completion notification.
// Named tasks may be fewer; never invent a task or its launching reply.
export function threadBackground(thread, now = Date.now()) {
  const members = thread.members ?? []
  const jobs = thread.jobs_error ? [] : (thread.jobs ?? []).filter((job) => ['running', 'queued', 'landing'].includes(job.state)
    || (job.state === 'finished' && now - Date.parse(job.finished) < 10 * 60000))
  return { count: members.reduce((n, member) => n + backgroundCount(member), 0) + jobs.filter((job) => job.state !== 'finished').length,
    tasks: [...members.flatMap((member) => (member.background_tasks ?? []).map((task) => ({ ...task, persona: member.persona }))),
      ...jobs.map((job) => ({ ...job, id: job.job, persona: job.briefed_by, kind: 'job' }))] }
}

// Use host activity timestamps to distinguish quiet jobs from active work.
export function jobActivity(job, now = Date.now()) {
  if (job.state !== 'running') return null
  if (job.quiet_since) {
    const quiet = taskElapsed(job.quiet_since, now)
    if (quiet !== null) return { stuck: true, text: `No activity for ${quiet}` }
  }
  const last = taskElapsed(job.last_activity, now)
  return last === null ? null : { stuck: false, text: last === '<1 min' ? 'active just now' : `active ${last} ago` }
}

export function jobStatus(job, now = Date.now()) {
  if (job.state === 'queued') return job.held_by || 'Waiting to start'
  if (job.state === 'running') {
    const activity = jobActivity(job, now)
    return !activity ? 'Running' : activity.stuck ? activity.text : `Running · ${activity.text}`
  }
  if (job.state === 'landing') return ({ ci: 'Checking the changes', deploy: 'Making it live' })[job.phase] || 'Landing the changes'
  return ({ deployed: 'Landed and live', landed: 'Landed', 'not landed': 'Didn’t land', failed: 'Didn’t land',
    'cut off': 'Stopped before finishing', cancelled: 'Cancelled', finished: 'Done', 'deploy failed': 'Landed, not live',
    'pull request': 'Ready for review', interrupted: 'Interrupted' })[job.outcome] || 'Done'
}

export function jobElapsed(job, now = Date.now()) {
  if (job.state === 'queued') return null
  // Completed durations never keep ticking. Prefer the host's duration; the
  // timestamps also let a running row advance between host readings.
  if (job.state === 'finished') return Number.isFinite(job.elapsed_seconds)
    ? taskElapsed(new Date(now - Math.max(0, job.elapsed_seconds) * 1000).toISOString(), now)
    : taskElapsed(job.started, Date.parse(job.finished))
  return taskElapsed(job.started, now)
}
export function backgroundWait(member) {
  const n = backgroundCount(member)
  return n ? `waiting on ${n} background ${n === 1 ? 'task' : 'tasks'}` : null
}

export function memberWaiting(open, persona) {
  const member = open.thread.members.find((m) => m.persona === persona)
  const turn = threadTurns(open).find((t) => t.persona === persona)
  return Boolean(backgroundCount(member) && (member.working === false || (member.working == null && turn?.on_background)))
}

export function memberGenerating(open, persona) {
  if (open.reconnecting?.has(persona) || threadTurns(open).some((t) => t.persona === persona && t.retrying)) return true
  const member = open.thread.members.find((m) => m.persona === persona)
  if (typeof member?.working === 'boolean') return member.working
  return !memberWaiting(open, persona) && (open.typing.has(persona) || threadTurns(open).some((t) => t.persona === persona))
}

export function taskTitle(description) {
  return String(description ?? '').trim().replace(/^↳\s*/, '').replace(/^Brief\s+[^:\n]+:\s*/i, '').trim() || 'background work'
}

// A recorded tool/wait label is not prose. This applies to completed records
// as well as live drafts, so a parked turn cannot leave an empty author chip.
export function replyHasContent(message) {
  return Boolean(message.attachments?.length || messageSegments(message).some((part) => part.text?.trim()))
}

export function showReply(open, message) {
  if (replyHasContent(message)) return true
  if ([...open.permissions.values()].some((p) => p.message_id === message.id)) return true
  if ([...open.permissions.values()].some((p) => p.persona === message.author)) return false
  return Boolean(message.streaming && memberGenerating(open, message.author))
}

export function threadWaiting(open, persona, name, elapsed) {
  const member = open.thread.members.find((m) => m.persona === persona)
  const turn = threadTurns(open).find((t) => t.persona === persona)
  const reconnecting = Boolean(open.reconnecting?.has(persona) || turn?.retrying)
  const retryingManual = open.retrying === persona
  if (reconnecting) return { text: `${name} · Reconnecting…`, out: false, nextMs: null }
  if (retryingManual && !open.typing.has(persona) && !member?.working) return { text: `${name} · Trying again…`, out: false, nextMs: null }
  if ((!open.typing.has(persona) && !member?.working && !backgroundCount(member))
    || (member?.working === false && !backgroundCount(member) && !open.waiting?.has(persona))
    || [...open.permissions.values()].some((p) => p.persona === persona)) return null
  const waiting = open.waiting?.get(persona)
  if ((member?.working === false || (member?.working == null && turn?.on_background)) && backgroundCount(member)) return { text: `${name} is ${backgroundWait(member)}`, out: false, nextMs: null }
  if (waiting || open.steps?.get(persona)?.waiting) return { text: waiting || `${name} is waiting on a background task`, out: false, nextMs: null }
  // Only the current text is streaming. Earlier text preserved before a tool
  // belongs to history; the gap after that tool needs its waiting line again.
  if (open.messages.some((m) => m.streaming && m.author === persona && m.text)) return { text: `${name} is replying…`, out: false, nextMs: null }
  const { phrase, ...clock } = awaitingPhrase(elapsed)
  return { text: `${name} · ${phrase}…`, ...clock }
}

// Unknown task start times stay unknown; the count is always the broker's,
// including the gap between a task leaving the list and its notification.
export function taskElapsed(startedAt, now = Date.now()) {
  const start = typeof startedAt === 'string' ? Date.parse(startedAt) : NaN
  if (!Number.isFinite(start) || !Number.isFinite(now)) return null
  const minutes = Math.floor(Math.max(0, now - start) / 60000)
  return minutes < 1 ? '<1 min' : minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} hr${minutes % 60 ? ` ${minutes % 60} min` : ''}`
}
export function liveThreadMembers(open) {
  return [...new Set([...threadTurns(open).map((t) => t.persona), ...open.typing,
    ...open.thread.members.filter((m) => m.working || backgroundCount(m)).map((m) => m.persona)])]
    .filter((id) => threadWaiting(open, id, id, 0))
}

// "2nd draft", "3rd draft": a draft's revision as a person counts it. The
// first draft is just the draft, so it has no label.
export function ordinalDraft(rev) {
  const n = Number(rev)
  if (!Number.isInteger(n) || n <= 1) return ''
  const mod100 = n % 100
  const suffix = mod100 >= 11 && mod100 <= 13 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] ?? 'th')
  return `${n}${suffix} draft`
}

// Legacy detection for pre-unified recorded synthetic errors in historical threads.
const LEGACY_ERROR_RE = /^(?:Failed to authenticate|OAuth\b|API Error|Invalid API key|Authentication\b|Not logged in|Unauthorized\b|Credit balance|Rate limit|Could not reach|You['’]ve hit your (?:usage |monthly spend )?limit|RESOURCE_EXHAUSTED|Free usage exceeded)/i
const LEGACY_AUTH_RE = /authenticat|oauth|expired|unauthori[sz]ed|\b401\b|\b403\b|api[_ ]?key|not logged in|log ?in again|sign ?in again|please run \/login|credential|account (?:is )?on hold|account_on_hold|forbidden/i
const LEGACY_QUOTA_RE = /rate[_ ]?limit|usage[_ ]?limit|usagelimitexceeded|spend limit|usage credits|out of usage|out of credits|hit your (?:usage |monthly spend )?limit|usage exceeded|insufficient_quota|credit balance|\bquota\b|resource_exhausted|exhausted your capacity|\b429\b|billing_error|\bbilling\b|\bentitlement\b|\bsubscribe\b/i
function providerLabel(engine, providers = []) {
  return providerDisplayName(engine, providers)
}

export function formatResetAt(resetsAt, now = Date.now(), timeContext) {
  if (!resetsAt) return null
  const t = typeof resetsAt === 'number' ? resetsAt : Date.parse(resetsAt)
  if (!Number.isFinite(t)) return null
  if (t <= now) return { passed: true, text: null }
  const clock = formatTime(t, timeContext)
  if (!clock) return null
  const day = calendarDay(t, timeContext), today = calendarDay(now, timeContext)
  if (day && today) {
    const diff = day.number - today.number
    if (diff === 0) return { passed: false, text: `at ${clock}` }
    if (diff === 1) return { passed: false, text: `tomorrow at ${clock}` }
    if (diff > 1 && diff < 7) return { passed: false, text: `${formatDate(t, { weekday: 'short' }, timeContext)} at ${clock}` }
    return { passed: false, text: `${formatDate(t, { month: 'short', day: 'numeric' }, timeContext)} at ${clock}` }
  }
  return { passed: false, text: `at ${clock}` }
}

// Short local return time for the in-thread failure capsule ("9:40 PM",
// "Thu 9:40 PM", "Nov 29"). Uses short weekday for 1..6 days ahead so the
// capsule stays single-line alongside "Switch model" on 390px phones.
export function formatBackAt(resetsAt, now = Date.now(), timeContext) {
  if (!resetsAt) return null
  const t = typeof resetsAt === 'number' ? resetsAt : Date.parse(resetsAt)
  if (!Number.isFinite(t)) return null
  if (t <= now) return { passed: true, text: null }
  const clock = formatTime(t, timeContext)
  if (!clock) return null
  const day = calendarDay(t, timeContext), today = calendarDay(now, timeContext)
  if (day && today) {
    const diff = day.number - today.number
    if (diff === 0) return { passed: false, text: clock }
    if (diff >= 1 && diff < 7) return { passed: false, text: `${formatDate(t, { weekday: 'short' }, timeContext)} ${clock}` }
    return { passed: false, text: formatDate(t, { month: 'short', day: 'numeric' }, timeContext) }
  }
  return { passed: false, text: clock }
}

const USAGE_NON_WINDOWS = new Set(['provider', 'seen_at', 'session_id', 'status', 'is_using_overage', 'credits', 'planType', 'subscription_type', 'source', 'account', 'buckets', 'spend'])
const OPENCODE_GO_NAME = 'OpenCode Go'
const isOpenCodeGoModel = (model) => typeof model === 'string' && model.startsWith('opencode-go/')

function windowResetMs(win) {
  if (!win || typeof win !== 'object' || Array.isArray(win)) return null
  if (typeof win.resets_at_epoch === 'number' && Number.isFinite(win.resets_at_epoch)) return win.resets_at_epoch * 1000
  if (typeof win.resetsAt === 'number' && Number.isFinite(win.resetsAt)) return win.resetsAt * 1000
  const t = Date.parse(win.resets_at ?? '')
  return Number.isFinite(t) ? t : null
}

// Quiet pre-send composer indicator when the stored usage reading already
// reports an exhausted account window whose reset time is still ahead.
export function providerLimitNotice(provider, { model, now = Date.now(), timeContext, hasOtherProvider = false } = {}) {
  if (!provider?.connected || !provider.usage || typeof provider.usage !== 'object') return null
  // The OpenCode row can also carry Fireworks spend, but its timed windows
  // belong to Go alone.
  const openCode = provider.id === 'opencode'
  if (openCode && !isOpenCodeGoModel(model ?? defaultsOf(provider).model)) return null
  const usage = provider.usage
  const status = typeof usage.status === 'string' ? usage.status.trim().toLowerCase() : ''
  const statusLimited = Boolean(status) && !['allowed', 'allowed_warning', 'ok', 'none'].includes(status)
  const exhausted = [], future = []
  for (const [key, win] of Object.entries(usage)) {
    if (USAGE_NON_WINDOWS.has(key) || !win || typeof win !== 'object' || Array.isArray(win)) continue
    const resetMs = windowResetMs(win)
    if (resetMs === null || resetMs <= now) continue
    if (typeof win.utilization === 'number' && Number.isFinite(win.utilization) && win.utilization >= 0.995) {
      exhausted.push(resetMs)
    } else {
      future.push(resetMs)
    }
  }
  let resetMs = null
  if (exhausted.length) resetMs = Math.max(...exhausted)
  else if (statusLimited && future.length) resetMs = Math.min(...future)
  if (resetMs === null) return null
  const reset = formatResetAt(resetMs, now, timeContext)
  if (!reset || reset.passed || !reset.text) return null
  const label = openCode ? OPENCODE_GO_NAME : (providerLabel(provider.id, [provider]) ?? provider.name ?? 'Provider')
  return {
    provider: label,
    resetsAt: new Date(resetMs).toISOString().replace('.000Z', 'Z'),
    text: `${label} limit reached · resets ${reset.text}`,
    canSwitchModel: Boolean(hasOtherProvider),
  }
}

function defaultButton(kind, { engine, backend, retryable, hasOtherProvider }) {
  if (kind === 'bad_attachment') return { button: null, buttonLabel: null, buttonTarget: null }
  if (kind === 'signin') {
    if (engine === 'opencode') {
      const target = backend === 'fireworks'
        ? { page: 'api-key', provider: 'fireworks' }
        : { page: 'provider', provider: 'opencode' }
      return { button: 'check_key', buttonLabel: 'Check key', buttonTarget: target }
    }
    return {
      button: 'signin',
      buttonLabel: 'Sign in',
      buttonTarget: engine ? { page: 'provider', provider: engine } : { page: 'providers' },
    }
  }
  if (kind === 'limit') {
    if (hasOtherProvider) return { button: 'switch_model', buttonLabel: 'Switch model', buttonTarget: null }
    if (retryable) return { button: 'retry', buttonLabel: 'Try again', buttonTarget: null }
    return { button: null, buttonLabel: null, buttonTarget: null }
  }
  if (retryable) return { button: 'retry', buttonLabel: 'Try again', buttonTarget: null }
  return { button: null, buttonLabel: null, buttonTarget: null }
}

// View model for a failed turn capsule. Server-classified marks carry their own
// short `reason`, `summary`, `button*`, `partial`, `replacing`, and `model`;
// the client only refreshes `resets_at` in the reader's local timezone and
// falls back minimally for historical pre-unified records.
export function failedTurnInfo(message, { agentName = (id) => id, engineOf = () => null, providers = [], now = Date.now(), timeContext } = {}) {
  if (!message || message.streaming) return null
  let persona = message.persona ?? null
  let agent = null
  let raw = ''
  let engine = message.engine ?? null
  const model = typeof message.model === 'string' && !/^<.*>$/.test(message.model) ? message.model : null
  const explicitKind = message.failureKind ?? null
  let source = message.failureSource ?? null
  const isSetupText = message.kind === 'system'
    && message.text === 'Connect a provider in Settings › Connections to start a reply.'

  let legacyEndedKind = null
  let legacyEndedReason = null
  let legacyEndedRetryable = false
  if (message.kind === 'system') {
    if (isSetupText) {
      persona ??= null
      agent = persona ? agentName(persona) : null
      raw = message.error || message.text
    } else if (message.replacing && message.partial) {
      agent = persona ? agentName(persona) : 'The agent'
      raw = (typeof message.error === 'string' && message.error.trim()) || String(message.text ?? '').trim()
      engine ??= engineOf(agent)
    } else {
      const text = String(message.text ?? '').trim()
      const m = /^(.+?)['’]s (turn|background job update|background update) failed:\s*([\s\S]+)$/.exec(text)
      const endedM = !m ? /^(.+?)['’]s turn ended(?: (without a reply)|:\s*([\s\S]+))$/i.exec(text) : null
      if (!m && !endedM && !explicitKind && !message.reason) return null
      agent = m ? m[1].trim() : endedM ? endedM[1].trim() : (persona ? agentName(persona) : 'The agent')
      if (!source && m) {
        if (m[2] === 'background job update') source = 'job'
        else if (m[2] === 'background update') source = 'background'
      }
      if (endedM) {
        const why = (endedM[3] || '').trim()
        legacyEndedKind = endedM[2] ? 'empty' : 'killed'
        legacyEndedReason = endedM[2]
          ? 'Ended without a reply'
          : (/out of memory|\boom\b/i.test(why)
            ? 'Ran out of memory'
            : (/broker restarted|loam restarted/i.test(why) ? 'Loam restarted' : 'Stopped unexpectedly'))
        legacyEndedRetryable = message.retryable !== false && Boolean(persona)
      }
      raw = (typeof message.error === 'string' && message.error.trim()) || (m ? m[3].trim() : text)
      engine ??= engineOf(agent)
    }
  } else {
    const text = String(message.text ?? '').trim()
    if (message.model !== '<synthetic>') {
      // A real reply that happens to start like an error is the agent's own,
      // unless the record says the turn ended in an error with nothing done.
      if (!LEGACY_ERROR_RE.test(text) || message.attachments?.length) return null
      const segments = messageSegments(message)
      const did = segments.some((p) => p.steps?.length || p.did?.length || p.plan || (p.item && p.item.kind !== 'result'))
      if (did || !segments.some((p) => p.item?.kind === 'result' && p.item.isError)) return null
    }
    persona = message.author ?? persona
    agent = persona ? agentName(persona) : 'The agent'
    raw = text || 'Ended without a reply'
  }

  const hasOtherProvider = providers.some((p) => p.connected && p.id && p.id !== engine)
  const isBackground = source === 'job' || source === 'background'
  const retryable = Boolean((message.retryable || legacyEndedRetryable) && persona && !isBackground)

  let kind = explicitKind || legacyEndedKind
  if (!kind) {
    if (isSetupText) kind = 'signin'
    else if (LEGACY_AUTH_RE.test(raw)) kind = 'signin'
    else if (LEGACY_QUOTA_RE.test(raw)) kind = 'limit'
    else kind = 'provider_error'
  }

  const houshcodeLimit = kind === 'limit' && engine === 'opencode' && /^hooshcode(?:-gpt)?\//.test(model ?? '')
  const goLimit = kind === 'limit' && engine === 'opencode' && (isOpenCodeGoModel(model) || (!model && message.backend === 'opencode-go'))
  const limitSource = houshcodeLimit ? 'Houshcode' : goLimit ? OPENCODE_GO_NAME : null
  const provider = limitSource ?? providerLabel(engine, providers)
  // A Houshcode failure mark can inherit a reset from the broker's cached Go
  // meter. The mark doesn't say where the timestamp came from.
  const resetsAt = houshcodeLimit ? null : (message.resets_at ?? null)

  let reason = typeof message.reason === 'string' && message.reason.trim() ? message.reason.trim() : ''
  if (!reason) {
    if (isSetupText) reason = 'No provider connected'
    else if (legacyEndedReason) reason = legacyEndedReason
    else if (typeof message.summary === 'string' && message.summary.trim()) reason = message.summary.trim()
    else if (kind === 'signin') reason = engine === 'opencode' ? 'OpenCode key needed' : (provider ? `${provider} signed you out` : 'Signed out')
    else if (kind === 'limit') reason = 'Limit reached'
    else if (kind === 'empty') reason = 'Ended without a reply'
    else if (kind === 'killed') reason = /broker restarted|loam restarted/i.test(raw) ? 'Loam restarted' : (/out of memory|\boom\b/i.test(raw) ? 'Ran out of memory' : 'Stopped unexpectedly')
    else reason = provider ? `${provider} didn’t answer` : 'Didn’t finish'
  }

  if (limitSource) reason = `${limitSource} limit reached`
  // Refresh timed limit phrase in the viewer's own timezone (and drop stale past times).
  if (kind === 'limit' && resetsAt) {
    const base = reason.replace(/\s*·\s*back\s+.+$/i, '').trim() || 'Limit reached'
    const back = formatBackAt(resetsAt, now, timeContext)
    reason = back && !back.passed && back.text ? `${base} · back ${back.text}` : base
  }

  let button = null
  let buttonLabel = null
  let buttonTarget = null
  if (kind !== 'bad_attachment') {
    if (Object.hasOwn(message, 'button') && message.button) {
      button = message.button
      buttonLabel = message.button_label || ({
        retry: 'Try again',
        switch_model: 'Switch model',
        signin: 'Sign in',
        check_key: 'Check key',
      })[button] || null
      buttonTarget = message.button_target ?? null
    } else if (!Object.hasOwn(message, 'button')) {
      const def = defaultButton(kind, {
        engine,
        backend: message.backend ?? null,
        retryable,
        hasOtherProvider,
      })
      button = def.button
      buttonLabel = def.buttonLabel
      buttonTarget = def.buttonTarget
    }
  }

  const summary = limitSource ? reason : (typeof message.summary === 'string' && message.summary.trim() ? message.summary.trim() : reason)

  return {
    kind,
    persona,
    agent,
    engine,
    model,
    backend: message.backend ?? null,
    provider,
    reason,
    summary,
    raw,
    button,
    buttonLabel,
    buttonTarget,
    resetsAt,
    retryable,
    attempts: Number.isInteger(message.attempts) && message.attempts > 1 ? message.attempts : 1,
    partial: message.partial && typeof message.partial === 'object' ? message.partial : null,
    replacing: Boolean(message.replacing),
    source,
  }
}

// Durable owner-ended turn lines written by ThreadEngine.ended_line
// ("<Owner> ended <Agent>'s turn") and session-local fallback stop marks.
const OWNER_ENDED_TURN_RE = /^(.+?)\s+ended\s+(.+?)['’]s\s+turn\.?$/u

export function stoppedTurnInfo(message, { agents = [], members = [] } = {}) {
  if (!message || message.streaming || message.kind !== 'system') return null
  if (message.stopped === true) {
    const persona = typeof message.persona === 'string' && message.persona ? message.persona : null
    const found = persona ? agents.find((a) => a.id === persona) : null
    return { persona, agent: found?.name ?? message.agent ?? persona, by: message.by ?? null, text: message.text || 'Stopped' }
  }
  const text = String(message.text ?? '').trim()
  const match = OWNER_ENDED_TURN_RE.exec(text)
  if (!match) return null
  const by = match[1].trim()
  const label = match[2].trim()
  const lower = label.toLowerCase()
  const explicit = typeof message.persona === 'string' && message.persona ? message.persona : null
  const fromAgents = explicit ? null : agents.find((a) => a.name?.toLowerCase() === lower || a.id?.toLowerCase() === lower)
  const fromMembers = explicit || fromAgents ? null : members.find((m) => m.persona?.toLowerCase() === lower)
  const persona = explicit ?? fromAgents?.id ?? fromMembers?.persona ?? null
  return { persona, agent: fromAgents?.name ?? label, by, text }
}

// Loam's lines include draft, thread and message IDs for the agents reading
// them. In chat, a draft revision is shown once there is more than one.
export function formatSystemLine(text) {
  const clean = String(text ?? '')
    .replace(/\s*\([^()]*settings describe agent\.draft[^()]*\)/gi, '')
    .replace(/\s*\(m[\w-]+ in t-[0-9a-f]+\)/gi, '')
    .replace(/[;,]?\s*this thread is `?t-[0-9a-f]+`?\.?/gi, '')
    .trim()

  const drafted = /^(.+?) drafted a new agent: (.+?) \(draft d-[0-9a-f]+, revision (\d+)\)\.?$/i.exec(clean)
  if (drafted) {
    const [, by, who, rev] = drafted
    const ord = ordinalDraft(rev)
    return [{ text: `${by} drafted a new agent: ${who}${ord ? ` (${ord})` : ''}` }]
  }
  const revised = /^(.+?) revised draft d-[0-9a-f]+: (.*?), revision (\d+)(?: \([^)]*\))?\.?$/i.exec(clean)
  if (revised) {
    const [, by, who, rev] = revised
    return [{ text: `${by} made a ${ordinalDraft(rev) || 'new draft'} of ${who || 'the new agent'}` }]
  }
  const aside = /^(.+?) set draft d-[0-9a-f]+ aside\.?$/i.exec(clean)
  if (aside) return [{ text: `${aside[1]} set the new agent’s draft aside` }]
  return [{ text: clean.replace(/\s*\(draft d-[0-9a-f]+(?:, revision \d+)?\)/gi, '') }]
}
