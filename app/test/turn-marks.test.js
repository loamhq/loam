import test from 'node:test'
import assert from 'node:assert/strict'
import { applyThreadEvent, withMarks } from '../public/thread-record.js'
import { failedTurnInfo, providerLimitNotice, threadWaiting } from '../public/thread-experience.js'

// Turn marks & failure capsule view model: server-classified short reasons,
// local timezone limit return time, half-reply preservation across turn.started,
// and Reconnecting… awaiting state on both native and Loam retries.

const open = () => ({
  thread: { id: 't-1', members: [{ persona: 'ada', working: false }] },
  messages: [],
  typing: new Set(),
  permissions: new Map(),
})

test('a mark arrives on the stream, sits after what was said before it, and goes when that member next starts (unless replacing partial)', () => {
  const o = open()
  o.messages = [
    { id: 'm1', author: 'owner', kind: 'message', text: 'hi', at: '2026-11-19T10:00:00Z' },
    { id: 'm2', author: 'ada', kind: 'message', text: 'later', at: '2026-11-19T10:05:00Z' },
  ]
  applyThreadEvent(o, { type: 'turn.mark', persona: 'ada', text: "Ada's turn failed: no seat", at: '2026-11-19T10:01:00Z' })
  assert.equal(o.messages.length, 2, 'nothing is added to the record')
  const drawn = withMarks(o.messages, o.marks)
  assert.deepEqual(drawn.map((m) => m.id), ['m1', 'mark:ada', 'm2'])
  assert.equal(drawn[1].kind, 'system')
  assert.equal(drawn[1].mark, true)
  applyThreadEvent(o, { type: 'turn.started', persona: 'ada' })
  assert.deepEqual(o.marks, [])

  // Replacing partial mark survives turn.started and clears on visible delta
  applyThreadEvent(o, {
    type: 'turn.mark', persona: 'ada', text: "Ada's turn is retrying",
    at: '2026-11-19T10:06:00Z', kind: 'network',
    partial: { text: 'Half a thought' }, replacing: true,
  })
  applyThreadEvent(o, { type: 'turn.started', persona: 'ada', engine: 'claude-code' })
  assert.equal(o.marks.length, 1)
  assert.equal(o.marks[0].replacing, true)
  applyThreadEvent(o, { type: 'message.delta', persona: 'ada', draft: 'Fresh reply' })
  assert.deepEqual(o.marks, [])
})

test('a snapshot carries the marks and retrying state; both native and Loam retries show Reconnecting…', () => {
  const o = open()
  applyThreadEvent(o, {
    type: 'thread.snapshot',
    members: o.thread.members,
    turns: [{ persona: 'ada', engine: 'claude-code', retrying: { attempt: 1, max_attempts: 3, delay_ms: 5000, reason: 'network', native: false } }],
    marks: [
      { persona: null, text: 'Nobody to reach: bring someone in first', at: '2026-11-19T10:00:00Z' },
      { persona: 'ada', text: 'Ada is archived', at: '2026-11-19T10:00:01Z' },
    ],
  })
  assert.equal(o.marks.length, 2)
  assert.equal(threadWaiting(o, 'ada', 'Ada', 0).text, 'Ada · Reconnecting…')

  applyThreadEvent(o, { type: 'turn.retrying', persona: 'ada', attempt: 2, reason: 'overloaded_error', native: true })
  assert.equal(threadWaiting(o, 'ada', 'Ada', 0).text, 'Ada · Reconnecting…')

  applyThreadEvent(o, { type: 'turn.mark', persona: 'ada', text: null })
  assert.deepEqual(o.marks.map((m) => m.persona), [null])
  const drawn = withMarks([{ id: 'draft:bo', author: 'bo', streaming: true }], o.marks)
  assert.deepEqual(drawn.map((m) => m.id), ['mark:', 'draft:bo'], 'before a reply still coming in')
  assert.equal(withMarks(o.messages, []), o.messages)
})

test('a usage-limit mark preserves structured fields and formats the short back time in the owner timezone', () => {
  const o = open()
  o.messages = [{ id: 'm1', author: 'owner', kind: 'message', text: 'Hello Ada', at: '2026-11-29T06:48:00Z' }]
  const raw = "You've hit your usage limit. Upgrade to Pro, or try again at Nov 29th, 2026 2:34 AM."
  applyThreadEvent(o, {
    type: 'turn.mark',
    persona: 'ada',
    text: `Ada's turn failed: ${raw}`,
    at: '2026-11-29T06:48:02Z',
    kind: 'limit',
    provider: 'codex',
    model: 'gpt-5-codex',
    plan: 'plus',
    reason: 'Limit reached · back 2:34 AM',
    summary: "You've hit your limit until tomorrow at 2:34am",
    resets_at: '2026-11-29T10:34:10Z',
    error: raw,
    message_id: 'm1',
    retryable: true,
    button: 'switch_model',
    button_label: 'Switch model',
  })
  const drawn = withMarks(o.messages, o.marks)
  assert.equal(drawn.length, 2)
  assert.equal(drawn[1].kind, 'system')
  assert.equal(drawn[1].failureKind, 'limit')
  assert.equal(drawn[1].engine, 'codex')
  assert.equal(drawn[1].model, 'gpt-5-codex')
  assert.equal(drawn[1].reason, 'Limit reached · back 2:34 AM')
  assert.equal(drawn[1].button, 'switch_model')
  assert.equal(drawn[1].resets_at, '2026-11-29T10:34:10Z')
  assert.equal(drawn[1].message_id, 'm1')
  assert.equal(drawn[1].retryable, true)

  const now = Date.parse('2026-11-29T06:48:05Z')
  const twoProviders = [
    { id: 'codex', name: 'ChatGPT', connected: true },
    { id: 'claude-code', name: 'Claude', connected: true },
  ]
  const pt = failedTurnInfo(drawn[1], {
    agentName: () => 'Ada',
    providers: twoProviders,
    now,
    timeContext: { locale: 'en-US', timeZone: 'America/Los_Angeles' },
  })
  assert.equal(pt.kind, 'limit')
  assert.equal(pt.reason, 'Limit reached · back Sun 2:34 AM')
  assert.equal(pt.button, 'switch_model')
  assert.equal(pt.buttonLabel, 'Switch model')
  assert.equal(pt.raw, raw)

  const et = failedTurnInfo(drawn[1], {
    agentName: () => 'Ada',
    providers: [{ id: 'codex', name: 'ChatGPT', connected: true }],
    now,
    timeContext: { locale: 'en-US', timeZone: 'America/New_York' },
  })
  assert.equal(et.reason, 'Limit reached · back 5:34 AM')

  const afterReset = failedTurnInfo(drawn[1], {
    agentName: () => 'Ada',
    providers: twoProviders,
    now: Date.parse('2026-11-29T10:35:00Z'),
    timeContext: { locale: 'en-US', timeZone: 'America/Los_Angeles' },
  })
  assert.equal(afterReset.reason, 'Limit reached', 'stale past reset time drops cleanly')
})

test('server-driven capsule fields preserve exact reason and action for all providers and kinds', () => {
  const providers = [
    { id: 'claude-code', name: 'Claude', connected: true },
    { id: 'codex', name: 'ChatGPT', connected: true },
    { id: 'antigravity', name: 'Gemini', connected: true },
    { id: 'opencode', name: 'OpenCode', connected: true },
  ]

  const limitSingle = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'limit', engine: 'claude-code', retryable: true,
    reason: 'Limit reached', button: 'retry', button_label: 'Try again',
    text: "Ada's turn failed: rate limit", error: 'rate limit',
  }, { agentName: () => 'Ada', providers: [{ id: 'claude-code', name: 'Claude', connected: true }] })
  assert.equal(limitSingle.reason, 'Limit reached')
  assert.equal(limitSingle.button, 'retry')
  assert.equal(limitSingle.buttonLabel, 'Try again')

  const badAtt = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'bad_attachment', engine: 'claude-code',
    reason: 'Couldn’t read the attachment',
    text: "Ada's turn failed: invalid_image", error: 'invalid_image',
  }, { agentName: () => 'Ada', providers })
  assert.equal(badAtt.kind, 'bad_attachment')
  assert.equal(badAtt.reason, 'Couldn’t read the attachment')
  assert.equal(badAtt.button, null)

  const idCheck = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'identity_check', engine: 'opencode', retryable: true,
    text: "Ada's turn failed: identity probe answered 'YES YES'", error: "identity probe answered 'YES YES'",
  }, { agentName: () => 'Ada', providers })
  assert.equal(idCheck.kind, 'identity_check')
  assert.equal(idCheck.reason, 'Stopped by identity check; task didn’t run')
  assert.equal(idCheck.button, null)

  const ocKey = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'signin', engine: 'opencode', backend: 'fireworks',
    reason: 'OpenCode key needed',
    button: 'check_key', button_label: 'Check key',
    button_target: { page: 'api-key', provider: 'fireworks' },
    text: "Ada's turn failed: 401 invalid api key", error: '401 invalid api key',
  }, { agentName: () => 'Ada', providers })
  assert.equal(ocKey.reason, 'OpenCode key needed')
  assert.equal(ocKey.button, 'check_key')
  assert.equal(ocKey.buttonLabel, 'Check key')
  assert.deepEqual(ocKey.buttonTarget, { page: 'api-key', provider: 'fireworks' })

  const oom = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'killed', engine: 'antigravity', retryable: true,
    reason: 'Ran out of memory', button: 'retry', button_label: 'Try again',
    text: "Ada's turn ended", error: 'oom-kill',
  }, { agentName: () => 'Ada', providers })
  assert.equal(oom.reason, 'Ran out of memory')
  assert.equal(oom.button, 'retry')
})

test('providerLimitNotice shows a quiet pre-send line only while an account limit reset is still ahead', () => {
  const now = Date.parse('2026-11-29T06:48:05Z')
  const codex = {
    id: 'codex', name: 'ChatGPT', connected: true, sign_in: { label: 'Sign in with ChatGPT' },
    usage: {
      status: 'rate_limit_reached',
      five_hour: { utilization: 1.0, resets_at: '2026-11-29T10:34:10Z' },
    },
  }
  const active = providerLimitNotice(codex, {
    now,
    hasOtherProvider: true,
    timeContext: { locale: 'en-US', timeZone: 'America/Los_Angeles' },
  })
  assert.deepEqual(active, {
    provider: 'ChatGPT',
    resetsAt: '2026-11-29T10:34:10Z',
    text: 'ChatGPT limit reached · resets tomorrow at 2:34 AM',
    canSwitchModel: true,
  })
  assert.equal(providerLimitNotice(codex, { now: Date.parse('2026-11-29T10:35:00Z') }), null, 'silent once reset passed')
  const agyBucketOnly = {
    id: 'antigravity', name: 'Antigravity', connected: true,
    usage: { buckets: { b1: { utilization: 1.0, resets_at: '2026-11-29T10:34:10Z' } } },
  }
  assert.equal(providerLimitNotice(agyBucketOnly, { now }), null)
})

test('only OpenCode Go models use the timed windows on the OpenCode row', () => {
  const resetsAt = '2026-11-29T10:34:10Z'
  const usage = { status: 'rate_limit_reached', seven_day: { utilization: 1, resets_at: resetsAt } }
  const opencode = { id: 'opencode', name: 'OpenCode', connected: true, usage }
  const options = {
    now: Date.parse('2026-11-29T06:48:05Z'), hasOtherProvider: true,
    timeContext: { locale: 'en-US', timeZone: 'UTC' },
  }
  for (const model of ['opencode/free', 'fireworks-ai/model', null]) {
    assert.equal(providerLimitNotice(opencode, { ...options, model }), null, model)
  }
  assert.deepEqual(providerLimitNotice(opencode, { ...options, model: 'opencode-go/glm' }), {
    provider: 'OpenCode Go', resetsAt, text: 'OpenCode Go limit reached · resets at 10:34 AM', canSwitchModel: true,
  })

  const claude = { id: 'claude-code', name: 'Claude', connected: true, usage }
  assert.deepEqual(providerLimitNotice(claude, { ...options, model: 'sonnet' }), {
    provider: 'Claude', resetsAt, text: 'Claude limit reached · resets at 10:34 AM', canSwitchModel: true,
  })
})

test('OpenCode limit capsules name Go only when the failed model used it', () => {
  const resets_at = '2026-11-29T10:34:10Z'
  const options = { now: Date.parse('2026-11-29T06:48:05Z'), timeContext: { locale: 'en-US', timeZone: 'UTC' } }
  const failure = {
    kind: 'system', engine: 'opencode', failureKind: 'limit', resets_at,
    reason: 'Limit reached · back 10:34 AM', summary: "You've hit your limit until 10:34 AM",
    button: 'switch_model', text: 'Rate limit reached',
  }
  const fireworks = failedTurnInfo({ ...failure, model: 'fireworks-ai/model' }, options)
  assert.notEqual(fireworks.provider, 'OpenCode Go')
  assert.equal(fireworks.reason, 'Limit reached · back 10:34 AM')
  const go = failedTurnInfo({ ...failure, model: 'opencode-go/glm' }, options)
  assert.equal(go.provider, 'OpenCode Go')
  assert.equal(go.reason, 'OpenCode Go limit reached · back 10:34 AM')
  assert.equal(go.resetsAt, resets_at)
})

test('non-owner failure marks (background job receipts and internal wakeups) stay non-retryable', () => {
  const providers = [
    { id: 'antigravity', name: 'Gemini', connected: true },
  ]
  const o = open()
  o.messages = [{ id: 'm1', author: 'owner', kind: 'message', text: 'Earlier message', at: '2026-12-04T19:50:00Z' }]
  applyThreadEvent(o, {
    type: 'turn.mark',
    persona: 'ada',
    text: "Ada's background job update failed: upstream protocol error",
    at: '2026-12-04T19:56:18Z',
    kind: 'provider_error',
    source: 'job',
    provider: 'antigravity',
    reason: 'Gemini didn’t answer',
    error: 'upstream protocol error',
  })
  const drawn = withMarks(o.messages, o.marks)
  assert.equal(drawn[1].failureSource, 'job')

  const jobErr = failedTurnInfo(drawn[1], { agentName: () => 'Ada', providers })
  assert.equal(jobErr.kind, 'provider_error')
  assert.equal(jobErr.reason, 'Gemini didn’t answer')
  assert.equal(jobErr.retryable, false)
  assert.equal(jobErr.button, null)
})

test('legacy unstructured ended-turn marks still map to a failure capsule while non-failure Loam lines stay null', () => {
  const providers = [{ id: 'antigravity', name: 'Gemini', connected: true }]
  const cases = [
    ["Nora's turn ended without a reply", 'empty', 'Ended without a reply'],
    ["Nora's turn ended: its session exited", 'killed', 'Stopped unexpectedly'],
    ["Nora's turn ended: its session closed", 'killed', 'Stopped unexpectedly'],
    ["Nora's turn ended: the broker restarted", 'killed', 'Loam restarted'],
  ]
  for (const [text, kind, reason] of cases) {
    const info = failedTurnInfo(
      { id: 'mark:nora', kind: 'system', mark: true, persona: 'nora', text, at: '2026-12-18T02:33:21Z' },
      { agentName: () => 'Nora', engineOf: () => 'antigravity', providers },
    )
    assert.ok(info, `expected capsule info for ${text}`)
    assert.equal(info.kind, kind)
    assert.equal(info.reason, reason)
    assert.equal(info.button, 'retry')
    assert.equal(info.buttonLabel, 'Try again')
    assert.equal(info.retryable, true)
  }
  for (const bare of [
    { id: 'mark:', kind: 'system', mark: true, persona: null, text: 'Nobody to reach: bring someone in first' },
    { id: 'mark:', kind: 'system', mark: true, persona: null, text: 'Paused after 3 turns between agents; Nora will answer when Sam next writes or tags them.' },
    { id: 'mark:ada', kind: 'system', mark: true, persona: 'ada', text: "Ada is archived, so it won't answer." },
  ]) {
    assert.equal(failedTurnInfo(bare, { agentName: () => 'Ada', providers }), null)
  }
})
