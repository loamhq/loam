// Failed-turn card dismiss button: renders on persisted marks, clears persistently
// through /dismiss-mark, reacts to SSE turn.mark removals, and keeps all existing
// failed-turn actions intact.
import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { h } from '../public/ui.js'
import { createThreads } from '../public/threads.js'
import { applyThreadEvent } from '../public/thread-record.js'
import { configureErrorHandoff } from '../public/error-handoff.js'

installDom()

const tags = (node, name, out = []) => {
  if (node?.nodeType === 1 && node.nodeName === name.toUpperCase()) out.push(node)
  for (const child of node?.childNodes ?? []) tags(child, name, out)
  return out
}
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
  { id: 'antigravity', label: 'Gemini', connected: true, models: [{ id: 'gemini-3-pro' }] },
  { id: 'claude-code', label: 'Claude', connected: true, models: [{ id: 'claude-sonnet-4-6' }] },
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

test('failed-turn mark shows quiet dismiss button alongside Choose another model, Try again, Ask agent, and Details, and clears on click', async (t) => {
  const calls = []
  const mark = {
    persona: 'iris',
    text: "Iris's turn failed: --effort is not supported for this model",
    at: '2026-12-07T15:09:10Z',
    kind: 'provider_error',
    provider: 'antigravity',
    error: '--effort is not supported for this model',
    message_id: 'm1',
    retryable: true,
  }
  let marks = [mark]
  configureErrorHandoff({
    state: () => ({
      agents,
      providers,
      online: true,
      serverReachable: true,
      agentsCanRun: true,
      defaultAgent: 'iris',
    }),
    onAsk: () => {},
  })
  t.after(() => configureErrorHandoff(null))
  const threads = threadsFor(t, {
    api: async (method, path, body) => {
      calls.push({ method, path, body })
      if (path.startsWith('/agents/drafts')) return { drafts: [] }
      if (method === 'POST' && path === '/threads/t-1/dismiss-mark') {
        marks = marks.filter((m) => m.persona !== body.persona)
        return { ok: true, cleared: true, marks }
      }
      return {
        thread: {
          id: 't-1',
          title: 'Hello',
          default: 'iris',
          members: [{ persona: 'iris', engine: 'antigravity' }],
        },
        messages: [
          { id: 'm1', author: 'you', kind: 'message', text: 'Check this', at: '2026-12-07T15:09:00Z' },
        ],
        marks,
        has_more: false,
        turn: null,
        turns: [],
      }
    },
  })

  await threads.open('t-1', { routed: true })
  await tick()

  const stream = find(threads.pane()[0], 'tt-stream')
  const card = find(stream, 'tt-system-failed')
  assert.ok(card, 'failed-turn card renders')
  assert.ok(card.classList.contains('has-dismiss'), 'card marks itself as dismissible')
  assert.equal(text(find(card, 'tt-failed-summary')), 'Iris’s turn failed on Gemini.')
  assert.ok(find(card, 'tt-failed-model'), 'Choose another model preserved')
  assert.ok(find(card, 'tt-failed-retry'), 'Try again preserved')
  assert.ok(find(card, 'tt-failed-ask'), 'Ask Iris about this preserved')
  const details = tags(card, 'details')[0]
  assert.ok(details, 'Details preserved')
  assert.equal(text(find(details, 'tt-failed-raw')), mark.error)

  const dismissBtn = find(card, 'tt-failed-dismiss')
  assert.ok(dismissBtn, 'dismiss × button renders')
  assert.equal(dismissBtn.getAttribute('type'), 'button')
  assert.match(dismissBtn.getAttribute('aria-label') || '', /dismiss/i)

  dismissBtn.fire('click')
  await tick()
  await tick()

  const dismissCall = calls.find((c) => c.method === 'POST' && c.path === '/threads/t-1/dismiss-mark')
  assert.ok(dismissCall, 'dismiss called POST /threads/t-1/dismiss-mark')
  assert.deepEqual(dismissCall.body, { persona: 'iris' })

  const streamAfter = find(threads.pane()[0], 'tt-stream')
  assert.equal(find(streamAfter, 'tt-system-failed'), null, 'failed-turn card removed after dismiss')
})

test('dismiss failure keeps card visible and shows the error', async (t) => {
  const mark = {
    persona: 'iris',
    text: "Iris's turn failed: temporary failure",
    at: '2026-12-07T15:09:10Z',
    kind: 'provider_error',
    provider: 'antigravity',
    error: 'temporary failure',
    message_id: 'm1',
    retryable: true,
  }
  const threads = threadsFor(t, {
    api: async (method, path) => {
      if (path.startsWith('/agents/drafts')) return { drafts: [] }
      if (method === 'POST' && path === '/threads/t-2/dismiss-mark') {
        throw new Error('Could not reach the broker.')
      }
      return {
        thread: { id: 't-2', title: 'Test', default: 'iris', members: [{ persona: 'iris', engine: 'antigravity' }] },
        messages: [{ id: 'm1', author: 'you', kind: 'message', text: 'Hi', at: '2026-12-07T15:09:00Z' }],
        marks: [mark],
        has_more: false,
        turn: null,
        turns: [],
      }
    },
  })

  await threads.open('t-2', { routed: true })
  await tick()
  const card = find(find(threads.pane()[0], 'tt-stream'), 'tt-system-failed')
  find(card, 'tt-failed-dismiss').fire('click')
  await tick()
  await tick()

  assert.ok(find(find(threads.pane()[0], 'tt-stream'), 'tt-system-failed'), 'card stays visible when dismiss fails')
  assert.equal(threads.st.open.error, 'Could not reach the broker.')
})

test('SSE turn.mark with text:null clears only that persona’s mark', () => {
  const open = {
    thread: { id: 't-3', members: [{ persona: 'iris' }, { persona: 'cleo' }] },
    messages: [],
    marks: [
      { persona: 'iris', text: "Iris's turn failed: boom", at: '2026-12-07T15:09:10Z', kind: 'provider_error' },
      { persona: 'cleo', text: "Cleo's turn failed: timeout", at: '2026-12-07T15:09:12Z', kind: 'provider_error' },
    ],
    turns: [],
    permissions: new Map(),
  }
  applyThreadEvent(open, { type: 'turn.mark', persona: 'iris', text: null })
  assert.deepEqual(open.marks.map((m) => m.persona), ['cleo'])
})

test('legacy non-mark recorded failure does not render a dismiss button', async (t) => {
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
  const card = find(find(threads.pane()[0], 'tt-stream'), 'tt-system-failed')
  assert.ok(card)
  assert.equal(find(card, 'tt-failed-dismiss'), null, 'non-mark legacy message has no dismiss button')
  assert.equal(all(card, 'tt-failed-dismiss').length, 0)
})
