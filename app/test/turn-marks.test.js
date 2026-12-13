import test from 'node:test'
import assert from 'node:assert/strict'
import { applyThreadEvent, withMarks } from '../public/thread-record.js'
import { failedTurnInfo, providerLimitNotice } from '../public/thread-experience.js'

// A turn's mark (2026-11-19, batch B step 5): host state drawn on the turn,
// never a message in the record.

const open = () => ({ thread: { id: 't-1', members: [{ persona: 'ada' }] }, messages: [], typing: new Set(), permissions: new Map() })

test('a mark arrives on the stream, sits after what was said before it, and goes when that member next starts', () => {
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
})

test('a snapshot carries the marks; a cleared mark and the thread\'s own mark', () => {
  const o = open()
  applyThreadEvent(o, { type: 'thread.snapshot', members: o.thread.members, turns: [],
    marks: [{ persona: null, text: 'Nobody to reach: bring someone in first', at: '2026-11-19T10:00:00Z' },
            { persona: 'ada', text: 'Ada is archived', at: '2026-11-19T10:00:01Z' }] })
  assert.equal(o.marks.length, 2)
  applyThreadEvent(o, { type: 'turn.mark', persona: 'ada', text: null })
  assert.deepEqual(o.marks.map((m) => m.persona), [null])
  const drawn = withMarks([{ id: 'draft:bo', author: 'bo', streaming: true }], o.marks)
  assert.deepEqual(drawn.map((m) => m.id), ['mark:', 'draft:bo'], 'before a reply still coming in')
  assert.equal(withMarks(o.messages, []), o.messages)
})

test('a new turn keeps the failure visible until the server clears it', () => {
  for (const kind of ['provider_error', 'network_error', 'attachment_error']) {
    const o = open()
    const mark = { type: 'turn.mark', persona: 'ada', kind, text: "Ada's turn failed" }
    applyThreadEvent(o, mark)
    applyThreadEvent(o, { type: 'turn.started', persona: 'ada' })
    assert.equal(o.marks[0].text, mark.text)
    applyThreadEvent(o, { type: 'turn.mark', persona: 'ada', text: null })
    assert.deepEqual(o.marks, [])
  }
})

test('a usage-limit mark preserves structured fields and formats the reset in the owner timezone', () => {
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
    plan: 'plus',
    resets_at: '2026-11-29T10:34:10Z',
    error: raw,
    message_id: 'm1',
    retryable: true,
  })
  const drawn = withMarks(o.messages, o.marks)
  assert.equal(drawn.length, 2)
  assert.equal(drawn[1].kind, 'system')
  assert.equal(drawn[1].failureKind, 'limit')
  assert.equal(drawn[1].engine, 'codex')
  assert.equal(drawn[1].plan, 'plus')
  assert.equal(drawn[1].resets_at, '2026-11-29T10:34:10Z')
  assert.equal(drawn[1].message_id, 'm1')
  assert.equal(drawn[1].retryable, true)

  const now = Date.parse('2026-11-29T06:48:05Z')
  const twoProviders = [
    { id: 'codex', name: 'ChatGPT', connected: true, sign_in: { label: 'Sign in with ChatGPT' } },
    { id: 'claude-code', name: 'Claude', connected: true, sign_in: { label: 'Sign in with Claude' } },
  ]
  const pt = failedTurnInfo(drawn[1], {
    agentName: () => 'Ada',
    providers: twoProviders,
    now,
    timeContext: { locale: 'en-US', timeZone: 'America/Los_Angeles' },
  })
  assert.equal(pt.kind, 'limit')
  assert.equal(pt.summary, 'You’ve reached the usage limit on your ChatGPT Plus plan.')
  assert.equal(pt.note, 'Resets tomorrow at 2:34 AM. Wait until then, or choose another model for this chat to continue now.')
  assert.equal(pt.canSwitchModel, true)
  assert.equal(pt.retryable, true)
  assert.equal(pt.raw, raw)

  const et = failedTurnInfo(drawn[1], {
    agentName: () => 'Ada',
    providers: [{ id: 'codex', name: 'ChatGPT', connected: true }],
    now,
    timeContext: { locale: 'en-US', timeZone: 'America/New_York' },
  })
  assert.equal(et.summary, 'You’ve reached the usage limit on your ChatGPT Plus plan.')
  assert.equal(et.note, 'Resets at 5:34 AM. Your message is saved — try again once it resets.')
  assert.equal(et.canSwitchModel, false)
  assert.equal(et.action, 'providers')

  const afterReset = failedTurnInfo(drawn[1], {
    agentName: () => 'Ada',
    providers: twoProviders,
    now: Date.parse('2026-11-29T10:35:00Z'),
    timeContext: { locale: 'en-US', timeZone: 'America/Los_Angeles' },
  })
  assert.equal(afterReset.note, 'The limit should have reset — you can try again now.')
})

test('provider errors for Claude, Gemini, OpenCode and non-limit failures use Connections names', () => {
  const providers = [
    { id: 'claude-code', name: 'Claude', connected: true, sign_in: { label: 'Sign in with Claude' } },
    { id: 'codex', name: 'ChatGPT', connected: true, sign_in: { label: 'Sign in with ChatGPT' } },
    { id: 'antigravity', name: 'Gemini', connected: true, sign_in: { label: 'Sign in with Google' } },
    { id: 'opencode', name: 'OpenCode', connected: true, login: { plan: 'Fireworks & OpenCode Go' } },
  ]
  const claudeMax = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'limit', engine: 'claude-code', plan: 'claude_max', retryable: true,
    text: "Ada's turn failed: You've hit your usage limit",
    error: "You've hit your usage limit",
  }, { agentName: () => 'Ada', providers })
  assert.equal(claudeMax.summary, 'You’ve reached the usage limit on your Claude Max plan.')

  const agy = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'limit', engine: 'antigravity', retryable: true,
    text: "Ada's turn failed: RESOURCE_EXHAUSTED: exhausted your capacity",
    error: 'RESOURCE_EXHAUSTED: exhausted your capacity',
  }, { agentName: () => 'Ada', providers })
  assert.equal(agy.kind, 'limit')
  assert.equal(agy.summary, 'You’ve reached the usage limit on Gemini.')
  assert.equal(agy.canSwitchModel, true)
  assert.equal(agy.retryable, true)

  const agyPlan = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'limit', engine: 'antigravity', plan: 'ai_pro', retryable: true,
    text: "Ada's turn failed: RESOURCE_EXHAUSTED: exhausted your capacity",
    error: 'RESOURCE_EXHAUSTED: exhausted your capacity',
  }, { agentName: () => 'Ada', providers })
  assert.equal(agyPlan.summary, 'You’ve reached the usage limit on your Gemini AI Pro plan.')

  const oc = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'limit', engine: 'opencode', retryable: true,
    text: "Ada's turn failed: Free usage exceeded, subscribe to Go",
    error: 'Free usage exceeded, subscribe to Go',
  }, { agentName: () => 'Ada', providers })
  assert.equal(oc.kind, 'limit')
  assert.equal(oc.summary, 'You’ve reached the usage limit on OpenCode.')

  const ocGo = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'limit', engine: 'opencode', plan: 'OpenCode Go', retryable: true,
    text: "Ada's turn failed: usage limit reached",
    error: 'usage limit reached',
  }, { agentName: () => 'Ada', providers })
  assert.equal(ocGo.summary, 'You’ve reached the usage limit on your OpenCode Go plan.')

  const overload = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'provider_error', engine: 'claude-code', retryable: true,
    text: "Ada's turn failed: HTTP 529 overloaded",
    error: 'HTTP 529 overloaded',
  }, { agentName: () => 'Ada', providers })
  assert.equal(overload.kind, 'failed')
  assert.equal(overload.summary, 'Claude is temporarily unavailable.')
  assert.equal(overload.raw, 'HTTP 529 overloaded')
  assert.equal(overload.retryable, true)

  const generic = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'provider_error', engine: 'codex', retryable: true,
    text: "Ada's turn failed: upstream protocol error",
    error: 'upstream protocol error',
  }, { agentName: () => 'Ada', providers })
  assert.equal(generic.summary, 'Ada’s turn failed on ChatGPT.')
  assert.match(generic.note, /Your message is saved/)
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
  // Antigravity per-model bucket exhaustion must not trigger a blanket composer warning.
  const agyBucketOnly = {
    id: 'antigravity', name: 'Antigravity', connected: true,
    usage: { buckets: { b1: { utilization: 1.0, resets_at: '2026-11-29T10:34:10Z' } } },
  }
  assert.equal(providerLimitNotice(agyBucketOnly, { now }), null)
})

test('non-owner failure marks (background job receipts and internal wakeups) never claim the owner message failed', () => {
  const providers = [
    { id: 'antigravity', name: 'Gemini', connected: true, sign_in: { label: 'Sign in with Google' } },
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
    error: 'upstream protocol error',
  })
  const drawn = withMarks(o.messages, o.marks)
  assert.equal(drawn[1].failureSource, 'job')

  const jobErr = failedTurnInfo(drawn[1], { agentName: () => 'Ada', providers })
  assert.equal(jobErr.kind, 'failed')
  assert.equal(jobErr.summary, 'Ada couldn’t process a background job update on Gemini.')
  assert.doesNotMatch(jobErr.note, /Your message is saved|Send your message again/i)
  assert.match(jobErr.note, /Your messages aren’t affected/)
  assert.equal(jobErr.retryable, false)

  const bgLimit = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'limit', failureSource: 'background', engine: 'antigravity',
    resets_at: '2026-12-05T10:34:10Z',
    text: "Ada's background update failed: usage limit reached",
    error: 'usage limit reached',
  }, {
    agentName: () => 'Ada',
    providers,
    now: Date.parse('2026-12-05T06:48:05Z'),
    timeContext: { locale: 'en-US', timeZone: 'America/New_York' },
  })
  assert.equal(bgLimit.kind, 'limit')
  assert.doesNotMatch(bgLimit.note, /Your message is saved/i)
  assert.match(bgLimit.note, /Your messages aren’t affected/)
  assert.equal(bgLimit.retryable, false)

  const bgOverload = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'provider_error', failureSource: 'job', engine: 'antigravity',
    text: "Ada's background job update failed: HTTP 529 overloaded",
    error: 'HTTP 529 overloaded',
  }, { agentName: () => 'Ada', providers })
  assert.match(bgOverload.summary, /background job update/)
  assert.doesNotMatch(bgOverload.note, /Your message is saved/i)

  const bgFallback = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    text: "Ada's background job update failed: process crashed",
  }, { agentName: () => 'Ada', providers })
  assert.equal(bgFallback.summary, 'Ada’s background job update didn’t finish.')
  assert.doesNotMatch(bgFallback.note, /Send your message again|Your message is saved/i)
  assert.equal(bgFallback.retryable, false)

  const mentionErr = failedTurnInfo({
    id: 'mark:ada', kind: 'system', mark: true, persona: 'ada',
    failureKind: 'provider_error', failureSource: 'mention', engine: 'antigravity',
    text: "Ada's turn failed: upstream error",
    error: 'upstream error',
  }, { agentName: () => 'Ada', providers })
  assert.doesNotMatch(mentionErr.note, /Your message is saved/i)
})
