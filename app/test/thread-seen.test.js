import test from 'node:test'
import assert from 'node:assert/strict'
import { createThreads } from '../public/threads.js'
import { createCoreRegistry } from '../public/core-registrations.js'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { h } from '../public/ui.js'
import { fakeBroker, appAgainst, closing, TOKEN } from './harness.js'

const agents = [{ id: 'sprout', name: 'Sprout' }, { id: 'quill', name: 'Quill' }]
const member = (persona = 'sprout', extra = {}) => ({ persona, engine: 'claude-code', working: false, background: 0, ...extra })
const row = (id, title, at, extra = {}) => ({
  id, title, default: 'sprout', members: [member()], unread: 0, background: 0, pinned: false, archived: false,
  created: at, last: { author: 'sprout', text: `Last in ${title}`, at }, ...extra,
})

function setup(t, options = {}) {
  installDom()
  globalThis.innerWidth = 1440
  globalThis.innerHeight = 900
  const registry = options.registry ?? createCoreRegistry()
  const calls = []
  const records = new Map()
  const api = options.api ?? (async (method, path, body) => {
    calls.push({ method, path, body })
    if (method === 'POST' && path === '/threads/seen') {
      const marked = []
      for (const item of threads.st.threads) {
        if (item.unread > 0) {
          item.unread = 0
          marked.push(item.id)
        }
      }
      return { marked: marked.length, threads: marked }
    }
    if (method === 'PATCH' && path.startsWith('/threads/')) {
      const id = decodeURIComponent(path.slice('/threads/'.length))
      const current = threads.st.threads.find(item => item.id === id)
      return { ...current, ...(body?.seen ? { unread: 0 } : body) }
    }
    if (method === 'GET' && path.startsWith('/threads/')) {
      const clean = path.split('?')[0]
      const id = decodeURIComponent(clean.slice('/threads/'.length))
      const current = threads.st.threads.find(item => item.id === id)
      const msgs = records.get(id) ?? [{ id: 'm1', author: 'sprout', at: '2026-12-05T10:00:00Z', kind: 'message', text: 'Short reply.' }]
      return { thread: { ...current, unread: 0 }, messages: msgs, has_more: false, turn: null, turns: [], marks: [], pending_permissions: [] }
    }
    return {}
  })
  const origFetch = globalThis.fetch
  globalThis.fetch = async () => new Response(': open\n\n', { status: 200, headers: { 'content-type': 'text/event-stream' } })
  t.after(() => { globalThis.fetch = origFetch })
  const side = () => ({
    available: () => true, visible: () => false, st: { side: null }, openSide: () => {}, controls: () => [],
  })
  const threads = createThreads({
    registry, redraw() {}, agents: () => agents, api, rail: () => null, nav: () => null, side,
    enter() {}, leave() {},
    compose: { field: () => ({ value: '', focus() {}, setSelectionRange() {} }), render: () => h('div'), dictating: () => false, files: () => [], restore() {}, leave() {}, dragProps: () => ({}) },
    ...options,
  })
  t.after(() => threads.pause())
  return { threads, registry, calls, records }
}

const findAllByAttr = (node, attr, value) => {
  const out = []
  const walk = (n) => {
    if (!n || n.nodeType !== 1) return
    if (value === undefined ? n.hasAttribute(attr) : n.getAttribute(attr) === value) out.push(n)
    for (const child of n.childNodes ?? []) walk(child)
  }
  walk(node)
  return out
}

const findMenuItem = (tree, label) =>
  findAllByAttr(tree, 'role', 'menuitem').find(node => text(find(node, 'setrow-title')) === label) ?? null

const findListMenuButton = (tree, label) => {
  const menu = find(tree, 'tt-list-menu')
  if (!menu) return null
  return all(menu, 'setrow').find(node => text(find(node, 'setrow-title')) === label) ?? null
}

test('relay routes POST /api/threads/seen to /v1/threads/seen and refuses non-POST', async (t) => {
  let received = null
  const broker = await fakeBroker({
    'POST /v1/threads/seen': (_req, res, _url, raw) => {
      received = raw
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ marked: 2, threads: ['t-1', 't-2'] }))
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(app, broker))

  const bad = await fetch(`${app.url}/api/threads/seen`, { headers: { 'x-auth': TOKEN } })
  assert.equal(bad.status, 405)

  const ok = await fetch(`${app.url}/api/threads/seen`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'x-auth': TOKEN },
    body: '{}',
  })
  assert.equal(ok.status, 200)
  assert.deepEqual(await ok.json(), { marked: 2, threads: ['t-1', 't-2'] })
  assert.equal(received, '{}')
})

test('opening a short unread thread clears unread in list immediately without scrolling or replying', async (t) => {
  const { threads, calls } = setup(t)
  threads.st.listLive = true
  threads.st.threads = [
    row('short', 'Quick note', '2026-12-05T10:00:00Z', { unread: 1 }),
  ]

  let tree = threads.list(false)
  assert.equal(all(tree, 'tt-unread').length, 1)
  assert.match(text(tree), /Sprout replied/)

  // Open thread, do not scroll or reply, then go back.
  await threads.open('short')
  assert.equal(threads.st.threads.find(item => item.id === 'short').unread, 0)
  threads.close({ navigate: false })

  tree = threads.list(false)
  assert.equal(all(tree, 'tt-unread').length, 0)
  assert.doesNotMatch(text(tree), /Sprout replied/)
  assert.ok(calls.some(c => c.method === 'GET' && c.path.startsWith('/threads/short')))
})

test('row context menu shows Mark as seen on unread rows (pinned, recent, standing, search, folder child), omits on seen rows, and never disturbs open pane', async (t) => {
  const { threads, registry, calls } = setup(t)
  const expanded = { f1: true }
  const scope = registry.scope({ id: 'folders', layer: 'yours' })
  scope.places.thread.list.group.add({
    id: 'folders',
    render({ threads: list }) {
      const kids = list.filter(x => x.id === 'fchild')
      if (!kids.length) return []
      return [{
        id: 'f1', title: 'Project Alpha', expanded: expanded.f1, pinChildren: false,
        unread: kids.some(x => Number(x.unread) > 0),
        threadIds: kids.map(x => x.id),
      }]
    },
  })

  threads.st.threads = [
    row('open-chat', 'Currently open chat', '2026-12-05T11:00:00Z', { unread: 0 }),
    row('pinned-unread', 'Pinned note', '2026-12-05T10:30:00Z', { pinned: true, unread: 1 }),
    row('standing-unread', 'General', '2026-12-05T10:25:00Z', { pinned: true, pin_first: true, locked: ['rename', 'archive', 'unpin', 'delete', 'icon'], unread: 1 }),
    row('fchild', 'Inside folder', '2026-12-05T10:20:00Z', { unread: 1 }),
    row('seen-row', 'Already read', '2026-12-05T10:00:00Z', { unread: 0 }),
  ]

  // Open one thread in the main pane.
  await threads.open('open-chat')
  assert.equal(threads.st.open.thread.id, 'open-chat')
  calls.length = 0

  // 1. Already-seen row omits "Mark as seen".
  let tree = threads.list(true)
  find(findAllByAttr(tree, 'data-thread-row', 'seen-row')[0], 'tt-row').fire('contextmenu', { preventDefault() {} })
  tree = threads.list(true)
  assert.equal(findMenuItem(tree, 'Mark as seen'), null)
  assert.ok(findMenuItem(tree, 'Pin thread'))

  // 2. Locked standing unread row still gets row menu with "Mark as seen" (even though it can't be unpinned).
  find(findAllByAttr(tree, 'data-thread-row', 'standing-unread')[0], 'tt-row').fire('keydown', { key: 'F10', shiftKey: true, preventDefault() {}, stopPropagation() {} })
  tree = threads.list(true)
  const standingSeen = findMenuItem(tree, 'Mark as seen')
  assert.ok(standingSeen)
  assert.equal(findMenuItem(tree, 'Unpin thread'), null)
  standingSeen.fire('click')
  await Promise.resolve(); await Promise.resolve()
  assert.deepEqual(calls.at(-1), { method: 'PATCH', path: '/threads/standing-unread', body: { seen: true } })
  assert.equal(threads.st.threads.find(x => x.id === 'standing-unread').unread, 0)
  assert.equal(threads.st.open.thread.id, 'open-chat', 'open pane undisturbed')

  // 3. Folder child unread row: folder dot + child dot both clear when child is marked seen!
  tree = threads.list(true)
  const groupWrap = findAllByAttr(tree, 'data-group-row', 'folders:f1')[0]
  assert.equal(all(find(groupWrap, 'tt-group-row'), 'tt-unread').length, 1, 'folder shows unread dot before')
  const childBtn = find(findAllByAttr(tree, 'data-thread-row', 'fchild')[0], 'tt-row')
  childBtn.fire('contextmenu', { preventDefault() {} })
  tree = threads.list(true)
  const childSeen = findMenuItem(tree, 'Mark as seen')
  assert.ok(childSeen, 'folder child offers Mark as seen even with pinChildren: false')
  childSeen.fire('click')
  await Promise.resolve(); await Promise.resolve()

  tree = threads.list(true)
  assert.equal(threads.st.threads.find(x => x.id === 'fchild').unread, 0)
  const groupWrapAfter = findAllByAttr(tree, 'data-group-row', 'folders:f1')[0]
  assert.equal(all(find(groupWrapAfter, 'tt-group-row'), 'tt-unread').length, 0, 'folder unread dot clears')
  assert.equal(threads.st.open.thread.id, 'open-chat', 'open pane still undisturbed')

  // 4. Search results also offer Mark as seen on unread row.
  threads.st.query = 'Pinned note'
  tree = threads.list(true)
  find(findAllByAttr(tree, 'data-thread-row', 'pinned-unread')[0], 'tt-row').fire('keydown', { key: 'ContextMenu', preventDefault() {}, stopPropagation() {} })
  tree = threads.list(true)
  const pinnedSeen = findMenuItem(tree, 'Mark as seen')
  assert.ok(pinnedSeen)
  pinnedSeen.fire('click')
  await Promise.resolve(); await Promise.resolve()
  assert.equal(threads.st.threads.find(x => x.id === 'pinned-unread').unread, 0)
  assert.equal(threads.st.open.thread.id, 'open-chat')
})

test('Thread list actions Mark all as seen clears pinned, recent, folder, and archived unread threads and disables when empty', async (t) => {
  const { threads, registry, calls } = setup(t)
  const scope = registry.scope({ id: 'folders', layer: 'yours' })
  scope.places.thread.list.group.add({
    id: 'folders',
    render({ threads: list }) {
      const kids = list.filter(x => x.id === 'folder-kid')
      if (!kids.length) return []
      return [{
        id: 'work', title: 'Work', expanded: false, pinChildren: false,
        unread: kids.some(x => Number(x.unread) > 0),
        threadIds: kids.map(x => x.id),
      }]
    },
  })

  threads.st.threads = [
    row('open-chat', 'Open', '2026-12-05T11:00:00Z', { unread: 0 }),
    row('pin-1', 'Pinned', '2026-12-05T10:30:00Z', { pinned: true, unread: 2 }),
    row('rec-1', 'Recent', '2026-12-05T10:20:00Z', { unread: 1 }),
    row('folder-kid', 'Folded', '2026-12-05T10:15:00Z', { unread: 3 }),
    row('arch-1', 'Archived', '2026-12-05T10:00:00Z', { archived: true, unread: 1 }),
  ]
  threads.st.listLive = true
  await threads.open('open-chat')
  calls.length = 0

  // Open Thread list actions menu -> Mark all as seen is enabled.
  threads.st.listMenu = true
  let tree = threads.list(true)
  const markAllBtn = findListMenuButton(tree, 'Mark all as seen')
  assert.ok(markAllBtn)
  assert.equal(Boolean(markAllBtn.getAttribute('disabled') !== null || markAllBtn.disabled), false)

  // Click Mark all as seen -> immediate POST /threads/seen, no modal, clears all unread + folder dot.
  markAllBtn.fire('click')
  await Promise.resolve(); await Promise.resolve()
  assert.deepEqual(calls, [{ method: 'POST', path: '/threads/seen', body: {} }])
  assert.equal(threads.st.listMenu, false)
  assert.equal(threads.st.threads.some(x => x.unread > 0), false)
  assert.equal(threads.st.open.thread.id, 'open-chat', 'open pane undisturbed')

  tree = threads.list(true)
  assert.equal(all(tree, 'tt-unread').length, 0, 'all row and folder unread dots cleared')

  // Reopen Thread list actions -> Mark all as seen is gracefully disabled.
  threads.st.listMenu = true
  tree = threads.list(true)
  const disabledBtn = findListMenuButton(tree, 'Mark all as seen')
  assert.ok(disabledBtn)
  assert.equal(Boolean(disabledBtn.getAttribute('disabled') !== null || disabledBtn.disabled), true)
})

test('stale markRead response arriving after or during a pin PATCH never reverts pinned state', async (t) => {
  let releaseSeen = null
  let seenStarted = null
  const seenInFlight = new Promise(r => { seenStarted = r })
  let emitStream = null
  let releasePin = null
  let pinStarted = null
  const pinInFlight = new Promise(r => { pinStarted = r })

  const base = row('hike', 'Plan our weekend hike', '2026-12-05T11:00:00Z', { unread: 1, pinned: false })
  const serverRow = { ...base }

  const api = async (method, path, body) => {
    if (method === 'GET' && path.startsWith('/threads/hike')) {
      return { thread: { ...serverRow }, messages: [], has_more: false, turn: null, turns: [], marks: [], pending_permissions: [] }
    }
    if (method === 'PATCH' && path === '/threads/hike' && body?.seen) {
      serverRow.unread = 0
      const snapshot = { ...serverRow }
      seenStarted()
      await new Promise(r => { releaseSeen = r })
      return snapshot
    }
    if (method === 'PATCH' && path === '/threads/hike' && Object.hasOwn(body ?? {}, 'pinned')) {
      serverRow.pinned = body.pinned
      const snapshot = { ...serverRow }
      pinStarted()
      await new Promise(r => { releasePin = r })
      return snapshot
    }
    return {}
  }

  const { threads } = setup(t, { api })
  // Capture the SSE stream listener by letting open() run with a controllable response.
  const origFetch = globalThis.fetch
  const encoder = new TextEncoder()
  const controllers = []
  globalThis.fetch = async () => new Response(new ReadableStream({
    start(controller) {
      controllers.push(controller)
      controller.enqueue(encoder.encode(': open\n\n'))
      emitStream = (ev) => controller.enqueue(encoder.encode(`data: ${JSON.stringify(ev)}\n\n`))
    },
  }), { status: 200, headers: { 'content-type': 'text/event-stream' } })
  t.after(() => {
    for (const c of controllers) { try { c.close() } catch {} }
    globalThis.fetch = origFetch
  })

  threads.st.threads = [{ ...base }]
  threads.st.listLive = true
  await threads.open('hike')
  threads.st.open.atEnd = true

  // Trigger markRead via an incoming message.done while at the bottom of the thread.
  emitStream({ type: 'message.done', thread: 'hike', message: { id: 'm-2', author: 'sprout', kind: 'message', at: '2026-12-05T11:01:00Z', text: 'Sunrise.' } })
  await seenInFlight

  // Open the header menu and click Pin thread while markRead is still in flight.
  threads.st.open.headerMenu = true
  let view = threads.view()
  const pinBtn = all(find(view, 'tt-header-menu'), 'setrow').find(node => text(find(node, 'setrow-title')) === 'Pin thread')
  assert.ok(pinBtn, 'Pin thread shown before pinning')
  pinBtn.fire('click')
  await pinInFlight

  // Case 1: stale markRead response (pinned: false) resolves while pin PATCH is in flight.
  releaseSeen()
  await new Promise(r => setTimeout(r, 10))
  releasePin()
  await new Promise(r => setTimeout(r, 10))

  assert.equal(threads.st.open.thread.pinned, true, 'open thread stays pinned after in-flight markRead resolves')
  assert.equal(threads.st.threads.find(x => x.id === 'hike').pinned, true, 'list row stays pinned')
  assert.equal(threads.st.open.thread.unread, 0, 'unread cleared')

  // Reopen menu -> must show Unpin thread.
  threads.st.open.headerMenu = true
  view = threads.view()
  assert.ok(all(find(view, 'tt-header-menu'), 'setrow').find(node => text(find(node, 'setrow-title')) === 'Unpin thread'), 'Unpin thread shown after pinning')

  // Case 2: a stale markRead response arriving AFTER pin PATCH has settled also preserves pinned: true.
  const seenInFlight2 = new Promise(r => { seenStarted = r })
  serverRow.pinned = false // simulate stale snapshot captured before pin
  emitStream({ type: 'message.done', thread: 'hike', message: { id: 'm-3', author: 'sprout', kind: 'message', at: '2026-12-05T11:02:00Z', text: 'Trailhead.' } })
  await seenInFlight2
  releaseSeen()
  await new Promise(r => setTimeout(r, 10))
  assert.equal(threads.st.open.thread.pinned, true, 'late stale markRead does not revert pinned state')
  assert.equal(threads.st.threads.find(x => x.id === 'hike').pinned, true, 'list row stays pinned after late stale markRead')
})
