// Failed-turn capsule UI: stays inside the agent's own turn (face, name, model),
// replaces the old centered card and × button, toggles raw error + Ask agent
// inside the capsule, routes fitting actions (Try again / Switch model / Sign in /
// Check key / none on bad_attachment), preserves muted half-replies across retries,
// shows "Reconnecting…" during auto-retry, and announces failures once politely.
import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { h } from '../public/ui.js'
import { createThreads } from '../public/threads.js'
import { applyThreadEvent } from '../public/thread-record.js'
import { configureErrorHandoff } from '../public/error-handoff.js'

installDom()

const tick = () => new Promise((resolve) => setImmediate(resolve))

const realFetch = globalThis.fetch
test.before(() => {
  globalThis.fetch = async (href, { signal } = {}) => new Response(new ReadableStream({
    start(controller) { signal?.addEventListener('abort', () => controller.close()) },
  }), { headers: { 'content-type': 'text/event-stream' } })
})
test.after(() => { globalThis.fetch = realFetch })

const compose = () => ({
  field: () => h('textarea'),
  render: () => h('div', { class: 'composer-fixture' }),
  leave() {},
  files: () => [],
  busy: () => false,
  clear() {},
  restore() {},
  changed() {},
  dragProps: () => ({}),
})

const providers = [
  { id: 'antigravity', name: 'Gemini', connected: true, models: [{ id: 'gemini-3-pro', name: 'Gemini 3 Pro' }] },
  { id: 'claude-code', name: 'Claude', connected: true, models: [{ id: 'claude-sonnet-4-6', name: 'Sonnet 4.6' }] },
  { id: 'opencode', name: 'OpenCode', connected: true, models: [{ id: 'fireworks-ai/glm-5', name: 'GLM-5' }] },
]
const agents = [
  { id: 'iris', name: 'Iris', engine: 'antigravity' },
  { id: 'cleo', name: 'Cleo', engine: 'claude-code' },
]

function threadsFor(t, { api, openSettings = null } = {}) {
  const threads = createThreads({
    api,
    redraw() {},
    agents: () => agents,
    agentsReady: () => true,
    providers: () => providers,
    openSettings,
    rail: () => null,
    nav: () => null,
    enter() {},
    leave() {},
    compose: compose(),
  })
  t.after(() => threads.close({ navigate: false }))
  return threads
}

test('failed-turn mark renders as an in-turn capsule with face/name/model, no ×, opens for raw error + Ask, and retries cleanly', async (t) => {
  const calls = []
  const mark = {
    persona: 'iris',
    text: "Iris's turn failed: ECONNRESET: socket hang up",
    at: '2026-12-07T15:09:10Z',
    kind: 'network',
    provider: 'antigravity',
    model: 'gemini-3-pro',
    reason: 'Lost the connection',
    summary: 'Lost the connection',
    error: 'ECONNRESET: socket hang up',
    button: 'retry',
    button_label: 'Try again',
    attempts: 4,
    partial: { text: 'Here is the first half of the reply' },
    message_id: 'm1',
    retryable: true,
  }
  configureErrorHandoff({
    state: () => ({
      agents,
      providers,
      online: true,
      serverReachable: true,
      agentsCanRun: true,
      defaultAgent: 'iris',
    }),
    send: async () => {},
  })
  t.after(() => configureErrorHandoff(null))
  const threads = threadsFor(t, {
    api: async (method, path, body) => {
      calls.push({ method, path, body })
      if (path.startsWith('/agents/drafts')) return { drafts: [] }
      if (method === 'POST' && path === '/threads/t-1/retry') {
        return { id: 't-1', title: 'Hello', default: 'iris', members: [{ persona: 'iris', engine: 'antigravity' }] }
      }
      return {
        thread: {
          id: 't-1',
          title: 'Hello',
          default: 'iris',
          members: [{ persona: 'iris', engine: 'antigravity', model: 'gemini-3-pro' }],
        },
        messages: [
          { id: 'm1', author: 'you', kind: 'message', text: 'Check this', at: '2026-12-07T15:09:00Z' },
        ],
        marks: [mark],
        has_more: false,
        turn: null,
        turns: [],
      }
    },
  })

  await threads.open('t-1', { routed: true })
  await tick()

  const root = threads.pane()[0]
  const stream = find(root, 'tt-stream')
  assert.equal(find(stream, 'tt-system-failed'), null, 'old centered failure card is gone')
  assert.equal(find(stream, 'tt-failed-dismiss'), null, 'no × dismiss button')

  const run = find(stream, 'tt-author-run')
  assert.ok(run, 'failed turn renders inside agent author run')
  assert.equal(text(find(run, 'tt-author-name')), 'Iris')
  assert.ok(find(run, 'tt-author-model'), 'model chip renders on failed turn')
  assert.equal(text(find(run, 'tt-cut')).trim(), 'Here is the first half of the reply')

  const capsule = find(run, 'tt-end')
  assert.ok(capsule, 'capsule renders inside agent turn')
  assert.equal(capsule.getAttribute('data-open'), 'false')
  assert.equal(capsule.getAttribute('data-failure'), 'network')

  const whyBtn = find(capsule, 'tt-end-why')
  assert.equal(whyBtn.getAttribute('aria-expanded'), 'false')
  assert.equal(text(find(whyBtn, 'tt-end-reason')), 'Lost the connection')
  assert.ok(find(whyBtn, 'tt-end-dot'), 'amber warning dot present')

  const actBtn = find(capsule, 'tt-end-act')
  assert.equal(text(actBtn), 'Try again')

  // Polite announcement fires once on live region
  const live = find(root, 'tt-failure-live')
  assert.ok(live)
  assert.equal(live.getAttribute('aria-live'), 'polite')
  assert.equal(text(live), 'Iris: Lost the connection')

  // Tapping reason opens capsule in place: raw error + Ask Iris about this
  whyBtn.fire('click')
  await tick()
  const openedCap = find(threads.pane()[0], 'tt-end')
  assert.equal(openedCap.getAttribute('data-open'), 'true')
  assert.equal(find(openedCap, 'tt-end-why').getAttribute('aria-expanded'), 'true')
  assert.match(text(find(openedCap, 'tt-end-raw')), /ECONNRESET: socket hang up/)
  assert.match(text(find(openedCap, 'tt-end-raw')), /4 attempts/)
  const askBtn = find(openedCap, 'tt-end-ask')
  assert.ok(askBtn, 'Ask <agent> about this lives inside the opened capsule')
  assert.match(text(askBtn), /Ask Iris about this/)

  // Tapping reason again closes capsule
  find(openedCap, 'tt-end-why').fire('click')
  await tick()
  assert.equal(find(threads.pane()[0], 'tt-end').getAttribute('data-open'), 'false')

  // Tapping Try again posts to /retry
  find(find(threads.pane()[0], 'tt-end'), 'tt-end-act').fire('click')
  await tick()
  const retryCall = calls.find((c) => c.method === 'POST' && c.path === '/threads/t-1/retry')
  assert.ok(retryCall, 'Try again called POST /threads/t-1/retry')
  assert.deepEqual(retryCall.body, { persona: 'iris', message: 'm1' })
})

test('bad_attachment renders reason-only capsule with no action button, and OpenCode key routes Check key to Fireworks', async (t) => {
  const went = []
  const makeThreads = (mark) => threadsFor(t, {
    openSettings: (...args) => went.push(args),
    api: async (method, path) => {
      if (path.startsWith('/agents/drafts')) return { drafts: [] }
      return {
        thread: { id: 't-2', title: 'Test', default: 'iris', members: [{ persona: 'iris', engine: mark.provider }] },
        messages: [{ id: 'm1', author: 'you', kind: 'message', text: 'Look', at: '2026-12-07T15:09:00Z' }],
        marks: [mark],
        has_more: false,
        turn: null,
        turns: [],
      }
    },
  })

  const t1 = makeThreads({
    persona: 'iris',
    text: "Iris's turn failed: invalid_image: corrupt PNG",
    at: '2026-12-07T15:09:10Z',
    kind: 'bad_attachment',
    provider: 'claude-code',
    reason: 'Couldn’t read the attachment',
    error: 'invalid_image: corrupt PNG',
  })
  await t1.open('t-2', { routed: true })
  await tick()
  const badCap = find(t1.pane()[0], 'tt-end')
  assert.ok(badCap)
  assert.equal(text(find(badCap, 'tt-end-reason')), 'Couldn’t read the attachment')
  assert.equal(badCap.getAttribute('data-has-action'), 'false')
  assert.equal(find(badCap, 'tt-end-act'), null, 'bad_attachment invents no action button')

  const t2 = makeThreads({
    persona: 'iris',
    text: "Iris's turn failed: 401 Invalid API key",
    at: '2026-12-07T15:09:10Z',
    kind: 'signin',
    provider: 'opencode',
    backend: 'fireworks',
    reason: 'OpenCode key needed',
    error: '401 Invalid API key',
    button: 'check_key',
    button_label: 'Check key',
    button_target: { page: 'api-key', provider: 'fireworks' },
  })
  await t2.open('t-2', { routed: true })
  await tick()
  const keyCap = find(t2.pane()[0], 'tt-end')
  assert.equal(text(find(keyCap, 'tt-end-reason')), 'OpenCode key needed')
  const keyAct = find(keyCap, 'tt-end-act')
  assert.equal(text(keyAct), 'Check key')
  keyAct.fire('click')
  assert.deepEqual(went, [['api-key', 'fireworks']])
})

test('SSE turn.mark with text:null clears only that persona’s mark and turn.retrying preserves replacing partial', () => {
  const open = {
    thread: { id: 't-3', members: [{ persona: 'iris', working: true }, { persona: 'cleo', working: false }] },
    messages: [],
    typing: new Set(),
    marks: [
      { persona: 'iris', text: "Iris's turn is retrying", at: '2026-12-07T15:09:10Z', kind: 'network', partial: { text: 'Half' }, replacing: true },
      { persona: 'cleo', text: "Cleo's turn failed: timeout", at: '2026-12-07T15:09:12Z', kind: 'network' },
    ],
    turns: [],
    permissions: new Map(),
  }
  applyThreadEvent(open, { type: 'turn.started', persona: 'iris', engine: 'claude-code' })
  assert.equal(open.marks.length, 2, 'turn.started keeps replacing partial mark')
  applyThreadEvent(open, { type: 'turn.retrying', persona: 'iris', attempt: 1, max_attempts: 3, delay_ms: 5000, reason: 'network', native: false })
  assert.equal(open.reconnecting.get('iris').attempt, 1)
  applyThreadEvent(open, { type: 'turn.mark', persona: 'iris', text: null })
  assert.deepEqual(open.marks.map((m) => m.persona), ['cleo'])
  applyThreadEvent(open, { type: 'message.delta', persona: 'iris', draft: 'Fresh start' })
  assert.equal(open.reconnecting.has('iris'), false)
})

test('legacy recorded synthetic failure renders inside the agent turn capsule with no old card', async (t) => {
  const threads = threadsFor(t, {
    api: async (method, path) => {
      if (path.startsWith('/agents/drafts')) return { drafts: [] }
      return {
        thread: { id: 't-4', title: 'Old', default: 'iris', members: [{ persona: 'iris', engine: 'claude-code' }] },
        messages: [
          { id: 'm1', author: 'you', kind: 'message', text: 'Hi', at: '2026-11-16T10:00:00Z' },
          { id: 'm2', author: 'iris', kind: 'message', engine: 'claude-code', model: '<synthetic>', text: 'API Error: 429 rate_limit_error', at: '2026-11-16T10:00:05Z' },
        ],
        marks: [],
        has_more: false,
        turn: null,
        turns: [],
      }
    },
  })

  await threads.open('t-4', { routed: true })
  await tick()
  const stream = find(threads.pane()[0], 'tt-stream')
  assert.equal(find(stream, 'tt-system-failed'), null)
  assert.equal(all(stream, 'tt-author-run').length, 1)
  const cap = find(stream, 'tt-end')
  assert.ok(cap)
  assert.equal(text(find(cap, 'tt-end-reason')), 'Limit reached')
})
