import test from 'node:test'
import assert from 'node:assert/strict'
import { openingContext, readingAnchor, restoreAnchor, mergeHistory, progressiveProse, threadFromPath, threadHref } from '../public/thread-opening.js'
import { latestMessageId } from '../public/thread-record.js'
import { createThreads } from '../public/threads.js'
import { installDom } from './fakedom.js'
import { fakeBroker, appAgainst, closing } from './harness.js'

const agents = [{ id: 'sprout' }, { id: 'quill' }]
const messages = [
  { id: 'm17', kind: 'message', author: 'sprout' },
  { id: 'm18', kind: 'message', author: 'you' },
  { id: 'm19', kind: 'system' },
  { id: 'm20', kind: 'message', author: 'quill' },
  { id: 'm21', kind: 'message', author: 'sprout' },
]
test('seen landing uses the frozen pre-read count, keeps the person’s context, and distinguishes incomplete windows', () => {
  assert.deepEqual(openingContext(messages, agents, 2), { unseen: 'm20', person: 'm18', needsEarlier: false })
  assert.equal(openingContext(messages, agents, 0).unseen, null)
  assert.equal(openingContext(messages.slice(-2), agents, 2).needsEarlier, true)
  assert.equal(openingContext(messages, agents, 10).unseen, null)
  assert.equal(openingContext(messages, agents, 10).needsEarlier, true)
  assert.equal(openingContext(messages, agents, 1, 'm20').unseen, 'm20', 'an exact host boundary wins over the fallback')
  assert.equal(openingContext(messages, agents, 1, 'm1').needsEarlier, true)
  assert.equal(openingContext([], agents).needsEarlier, true)
})
test('history and restoration anchor a message’s actual offset, independent of content added below it', () => {
  let addedAbove = 0
  const pane = { scrollTop: 400, getBoundingClientRect: () => ({ top: 50 }), querySelectorAll: () => [
    { getAttribute: () => 'm17', getBoundingClientRect: () => ({ top: -500 + addedAbove - pane.scrollTop, bottom: -100 + addedAbove - pane.scrollTop }) },
    { getAttribute: () => 'm18', getBoundingClientRect: () => ({ top: 430 + addedAbove - pane.scrollTop, bottom: 800 + addedAbove - pane.scrollTop }) },
  ] }
  const anchor = readingAnchor(pane)
  assert.deepEqual(anchor, { id: 'm18', offset: -20 })
  addedAbove = 1250
  assert.equal(restoreAnchor(pane, anchor), true)
  assert.equal(pane.scrollTop, 1650)
  assert.equal(readingAnchor(pane).offset, -20)
  pane.scrollTop = 0
  assert.equal(restoreAnchor(pane, anchor), true, 'returning to the pane uses the same anchor')
  assert.equal(pane.scrollTop, 1650)
  assert.equal(restoreAnchor(pane, { id: 'deleted', offset: 0 }), false)
})
test('prose paints without markdown work; visible newer blocks get separate tasks, reuse their nodes, and stop on departure', () => {
  const tasks = [], built = [], callbacks = [], nodes = []
  class Observer {
    constructor(callback) { callbacks.push(callback) }
    observe(node) { nodes.push(node) }
    unobserve() {}
    disconnect() {}
  }
  const options = { build: (text) => { built.push(text); return { formatted: text } }, plain: (text, key) => ({ plain: text, getAttribute: () => key }),
    changed: (format) => format(), Observer, defer: (fn) => tasks.push(fn) }
  const prose = progressiveProse(options)
  const old = prose.node('A very long old reply', 'old'), latest = prose.node('The newest message', 'new')
  assert.deepEqual(built, [])
  prose.watch({ querySelectorAll: () => [old, latest] })
  callbacks[0](nodes.map((target) => ({ target, isIntersecting: true })))
  tasks.shift()()
  assert.deepEqual(built, ['The newest message'])
  assert.equal(tasks.length, 1, 'the long reply has to yield for another paint')
  tasks.shift()()
  const formatted = prose.node('The newest message', 'new')
  assert.equal(prose.node('The newest message', 'new'), formatted)
  const pending = prose.node('Another reply', 'pending')
  callbacks[0]([{ target: pending, isIntersecting: true }])
  prose.stop(); tasks.shift()()
  assert.equal(built.length, 2)
  const returned = progressiveProse({ ...options, cache: prose.cache })
  assert.equal(returned.node('The newest message', 'new'), formatted, 'session revisits retain formatted nodes')
  returned.stop()
})
test('the page attaches after the newest loaded ID; history and snapshots cannot advance that cursor', async () => {
  installDom()
  const originalFetch = globalThis.fetch, streams = [], reads = []
  globalThis.fetch = async (href, { signal }) => {
    streams.push(href)
    return new Response(new ReadableStream({ start(controller) { signal.addEventListener('abort', () => controller.close()) } }), { headers: { 'content-type': 'text/event-stream' } })
  }
  const field = { value: '' }
  const row = { id: 'one', members: [{ persona: 'sprout' }, { persona: 'quill' }], unread: 2 }
  let opening = messages
  const threads = createThreads({ api: async (method, route) => { reads.push(route); return { thread: { ...row, unread: 0 }, messages: opening, has_more: false, turn: null } },
    redraw() {}, enter() {}, agents: () => agents,
    compose: { field: () => field, restore() {}, files: () => [], leave() {} } })
  threads.st.checked = true; threads.st.threads = [row]
  try {
    await threads.open('one')
    assert.deepEqual(reads, ['/agents/drafts?thread=one', '/threads/one?limit=12'])
    assert.deepEqual(streams, ['/api/threads/one/events?after=m21'])
    assert.equal(threads.st.open.firstUnseen, 'm20', 'the GET’s zero count does not erase the landing')
    assert.equal(threads.st.open.landAt, 'm20')
    assert.equal(threads.st.open.atEnd, false)
    assert.equal(threads.st.open.after, 'm21')
    opening = []
    await threads.open('one')
    assert.equal(streams.at(-1), '/api/threads/one/events?after=m0', 'an empty page can recover the first message')
  } finally { threads.close(); globalThis.fetch = originalFetch }
})

test('out-of-order branch IDs and off-page latest_id advance the SSE cursor past the highest numeric ID', async () => {
  assert.equal(latestMessageId([{ id: 'm18' }, { id: 'm21', after: 'm18' }, { id: 'm19' }, { id: 'm20' }]), 'm21')
  assert.equal(latestMessageId([{ id: 'm59' }, { id: 'm60' }], 'm61'), 'm61')
  assert.equal(latestMessageId([{ id: 'alpha' }, { id: 'beta' }]), 'beta')
  assert.equal(latestMessageId([]), null)

  installDom()
  const originalFetch = globalThis.fetch, streams = []
  globalThis.fetch = async (href, { signal }) => {
    streams.push(href)
    return new Response(new ReadableStream({ start(controller) { signal.addEventListener('abort', () => controller.close()) } }), { headers: { 'content-type': 'text/event-stream' } })
  }
  const field = { value: '' }
  const row = { id: 'branched', members: [{ persona: 'sprout' }], unread: 1 }
  let payload = {
    thread: { ...row, unread: 0 },
    messages: [
      { id: 'm18', kind: 'message', author: 'you' },
      { id: 'm21', kind: 'system', author: 'system', after: 'm18' },
      { id: 'm19', kind: 'message', author: 'sprout' },
      { id: 'm20', kind: 'message', author: 'sprout' },
    ],
    has_more: false,
    first_unseen_message_id: 'm20',
    turn: null,
  }
  const threads = createThreads({
    api: async () => payload,
    redraw() {}, enter() {}, agents: () => agents,
    compose: { field: () => field, restore() {}, files: () => [], leave() {} },
  })
  threads.st.checked = true; threads.st.threads = [row]
  try {
    await threads.open('branched')
    assert.equal(threads.st.open.after, 'm21', 'uses highest numeric ID even when m21 precedes m19 and m20')
    assert.equal(streams.at(-1), '/api/threads/branched/events?after=m21')
    assert.equal(threads.st.open.firstUnseen, 'm20')

    payload = {
      thread: { ...row, unread: 0 },
      messages: [
        { id: 'm59', kind: 'message', author: 'you' },
        { id: 'm60', kind: 'message', author: 'sprout' },
      ],
      has_more: true,
      latest_id: 'm61',
      first_unseen_message_id: 'm60',
      turn: null,
    }
    await threads.open('branched')
    assert.equal(threads.st.open.after, 'm61', 'uses host latest_id when higher ID sits before the loaded page')
    assert.equal(streams.at(-1), '/api/threads/branched/events?after=m61')
  } finally { threads.close(); globalThis.fetch = originalFetch }
})
test('thread addresses survive reload without making the root address reopen a remembered chat', () => {
  assert.equal(threadHref('a b'), '/threads/a%20b')
  assert.equal(threadFromPath('/threads/a%20b'), 'a b')
  for (const pathname of ['/', '/files/vault/note.md', '/threads/one/other', '/threads/%ZZ']) assert.equal(threadFromPath(pathname), null)
})

test('gap pages merge through overlaps, including a page extending above the saved history', () => {
  const range = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => ({ id: `opaque-${from + i}` }))
  const saved = [...range(27, 38), ...range(50, 61)]
  saved[0].steps = ['already loaded']
  const joined = mergeHistory(saved, range(20, 49), 'opaque-50')
  assert.deepEqual(joined.messages.map((m) => m.id), range(20, 61).map((m) => m.id))
  assert.equal(joined.connected, true); assert.equal(joined.extendsStart, true)
  assert.equal(joined.messages.find((m) => m.id === 'opaque-27'), saved[0])
  const separate = mergeHistory([...range(1, 5), ...range(50, 61)], range(20, 49), 'opaque-50')
  assert.equal(separate.connected, false)
  assert.deepEqual(separate.messages.map((m) => m.id), [...range(1, 5), ...range(20, 61)].map((m) => m.id))
})

test('a lazy full record that finishes during a revisit’s tail read survives that response', async () => {
  installDom(); document.querySelector = () => null
  const originalFetch = globalThis.fetch
  globalThis.fetch = async (href, { signal }) => new Response(new ReadableStream({ start(controller) { signal.addEventListener('abort', () => controller.close()) } }))
  const row = { id: 'one', members: [{ persona: 'sprout' }], unread: 0 }
  const record = () => ({ thread: row, messages: [{ id: 'm1', author: 'you', text: 'A thought' }, { id: 'm2', author: 'sprout', text: 'The reply' }], has_more: false, turn: null })
  let finishTail, held = false
  const steps = [{ type: 'text', text: 'The whole reply' }], field = { value: '' }
  const threads = createThreads({ api: async (method, route) => {
    if (route.includes('/steps?')) return { steps: [{ message: 'm2', steps }] }
    if (held) return new Promise((resolve) => { finishTail = () => resolve(record()) })
    return record()
  }, redraw() {}, enter() {}, agents: () => agents,
  compose: { field: () => field, restore() {}, files: () => [], leave() {} } })
  threads.st.checked = true; threads.st.threads = [row]
  try {
    await threads.open('one'); threads.close()
    held = true
    const returned = threads.open('one')
    threads.st.open.replySteps.ensure('m2')
    await new Promise((resolve) => setTimeout(resolve, 0))
    assert.equal(threads.st.open.messages[1].steps, steps)
    finishTail(); await returned
    assert.equal(threads.st.open.messages[1].steps, steps)
  } finally { threads.close(); globalThis.fetch = originalFetch }
})

test('a thread address serves the app shell on a cold HTTP load without reading the broker', async (t) => {
  const broker = await fakeBroker(), app = await appAgainst(broker)
  t.after(closing(app, broker))
  const response = await fetch(app.url + '/threads/opaque-thread')
  assert.equal(response.status, 200)
  assert.match(response.headers.get('content-type'), /text\/html/)
  assert.match(await response.text(), /app\.js/)
  assert.deepEqual(broker.seen, [])
  assert.equal((await fetch(app.url + '/threads/one/extra')).status, 404)
})

test('a redraw or resize never restores a remembered anchor over a scroll made before the scroll event arrives', async (t) => {
  installDom()
  const originalFetch = globalThis.fetch
  const originalRO = globalThis.ResizeObserver
  const originalCS = globalThis.getComputedStyle
  const observers = []
  class FakeRO {
    constructor(fn) { this.fn = fn; observers.push(this) }
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  globalThis.ResizeObserver = FakeRO
  globalThis.getComputedStyle = () => ({ paddingBottom: '120px' })
  globalThis.fetch = async (_href, { signal } = {}) => new Response(
    new ReadableStream({ start(controller) { signal?.addEventListener('abort', () => controller.close()) } }),
    { headers: { 'content-type': 'text/event-stream' } },
  )
  t.after(() => {
    globalThis.fetch = originalFetch
    globalThis.ResizeObserver = originalRO
    globalThis.getComputedStyle = originalCS
  })

  // A live scrollable pane whose message rects track `scrollTop` and `addedAbove`,
  // with a tall trailing card below `m3` so `threadPinTarget` caps well above raw bottom.
  let scrollTop = 0
  let addedAbove = 0
  const clientHeight = 700
  const trailingHeight = 2400
  const makeMsg = (id, baseTop, height) => ({
    getAttribute: (name) => (name === 'data-message-id' ? id : null),
    getBoundingClientRect: () => ({
      top: baseTop + addedAbove - scrollTop,
      bottom: baseTop + height + addedAbove - scrollTop,
      left: 0,
      height,
    }),
  })
  const msgNodes = [
    makeMsg('m1', 0, 500),
    makeMsg('m2', 520, 500),
    makeMsg('m3', 1040, 500),
  ]
  const trailingNode = {
    previousElementSibling: msgNodes[2],
    getBoundingClientRect: () => ({
      top: 1560 + addedAbove - scrollTop,
      bottom: 1560 + trailingHeight + addedAbove - scrollTop,
      height: trailingHeight,
    }),
  }
  const column = { nodeType: 1 }
  const threadEl = { __key: 'thread:race' }
  const paneEl = {
    clientHeight,
    children: [column],
    get scrollHeight() { return 1560 + trailingHeight + addedAbove + 120 },
    get scrollTop() { return scrollTop },
    set scrollTop(v) {
      const max = Math.max(0, paneEl.scrollHeight - clientHeight)
      scrollTop = Math.max(0, Math.min(v, max))
    },
    getBoundingClientRect: () => ({ top: 0, bottom: clientHeight, left: 0, height: clientHeight }),
    closest: (sel) => (sel === '.tt-thread' ? threadEl : null),
    querySelector: (sel) => {
      if (sel === '.msgcol > [data-thread-trailing]') return trailingNode
      if (sel === '.msgcol') return column
      return null
    },
    querySelectorAll: (sel) => (sel === '[data-message-id]' ? msgNodes : []),
  }
  const dom = {
    querySelector: (sel) => (sel === '.tt-stream' ? paneEl : null),
    querySelectorAll: () => [],
  }

  const seenCalls = []
  const row = { id: 'race', title: 'Race check', default: 'sprout', members: [{ persona: 'sprout', engine: 'claude-code' }], unread: 2 }
  const threadMessages = [
    { id: 'm1', kind: 'message', author: 'you', text: 'First' },
    { id: 'm2', kind: 'message', author: 'sprout', text: 'Second' },
    { id: 'm3', kind: 'message', author: 'sprout', text: 'Third' },
  ]
  const field = { value: '', focus() {}, setSelectionRange() {} }
  const threads = createThreads({
    dom,
    api: async (method, route, body) => {
      if (route.startsWith('/agents/drafts')) return { drafts: [] }
      if (method === 'PATCH' && route === '/threads/race' && body?.seen) {
        seenCalls.push(body)
        return { ...row, unread: 0 }
      }
      return { thread: { ...row }, messages: threadMessages, has_more: false, turn: null, turns: [] }
    },
    redraw() {},
    enter() {},
    leave() {},
    agents: () => agents,
    compose: { field: () => field, render: () => ({}), restore() {}, files: () => [], leave() {}, dragProps: () => ({}) },
  })
  t.after(() => threads.close({ navigate: false }))
  threads.st.checked = true
  threads.st.threads = [row]

  await threads.open('race')
  const o = threads.st.open
  // Start settled at scrollTop = 0, not following, unread.
  o.atEnd = false
  o.atBottom = false
  o.landing = false
  o.landAt = null
  o.openingBoundary = null
  paneEl.scrollTop = 0
  threads.afterRender()
  assert.equal(paneEl.scrollTop, 0)
  assert.equal(o.readingPosition?.id, 'm1')

  // 1. Force exact order: remember (at 0) -> scroll to raw bottom (no scroll event) -> redraw.
  threads.pane() // calls rememberReading(o), capturing m1 at scrollTop = 0
  assert.equal(o.replyAnchor?.id, 'm1')
  const rawBottom = paneEl.scrollHeight - paneEl.clientHeight
  paneEl.scrollTop = rawBottom // NO scroll event dispatched!
  threads.afterRender() // redraw completes before scroll event arrives
  await new Promise((r) => setTimeout(r, 0))
  assert.equal(paneEl.scrollTop, rawBottom, 'redraw before scroll event must not revert scrollTop back to 0')
  assert.equal(seenCalls.length, 1, 'reaching raw bottom before scroll event still marks the thread read')

  // 2. Also test remember -> scroll to raw bottom -> full view()+afterRender() before scroll event.
  paneEl.scrollTop = 0
  threads.pane()
  threads.afterRender()
  assert.equal(paneEl.scrollTop, 0)
  seenCalls.length = 0
  threads.pane() // remembers m1 at 0
  assert.equal(o.replyAnchor?.id, 'm1')
  paneEl.scrollTop = rawBottom // NO scroll event dispatched!
  threads.pane()
  threads.afterRender()
  await new Promise((r) => setTimeout(r, 0))
  assert.equal(paneEl.scrollTop, rawBottom, 'pane()+afterRender() before scroll event must keep raw bottom')
  assert.equal(seenCalls.length, 1, 'pane()+afterRender() at raw bottom still marks the thread read')

  // 3. Contrast case: with NO scroll in between, content growing above the viewport holds the anchor.
  paneEl.scrollTop = 550
  threads.pane()
  threads.afterRender()
  assert.equal(paneEl.scrollTop, 550)
  assert.equal(o.readingPosition?.id, 'm2')
  threads.pane() // remembers m2 at 550
  assert.equal(o.replyAnchor?.id, 'm2')
  addedAbove += 240 // simulate prose formatting / earlier messages prepended above m2
  threads.afterRender()
  assert.equal(paneEl.scrollTop, 790, 'without an intervening scroll, redraw restores the anchor by +240px')

  // 4. ResizeObserver (late image): holds place with no scroll, and yields to a scroll before scroll event.
  const readingRO = observers.at(-1)
  addedAbove += 120
  readingRO.fn([])
  assert.equal(paneEl.scrollTop, 910, 'late resize without scroll holds the reading anchor (+120px)')
  const newBottom = paneEl.scrollHeight - paneEl.clientHeight
  paneEl.scrollTop = newBottom // scroll before scroll event!
  addedAbove += 40
  readingRO.fn([])
  assert.equal(paneEl.scrollTop, newBottom, 'late resize after a scroll before the scroll event must not revert scrollTop')
})
