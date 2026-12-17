import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { appAgainst, closing, fakeBroker } from './harness.js'
import { h } from '../public/ui.js'
import { createCoreRegistry } from '../public/core-registrations.js'
import { createThreads } from '../public/threads.js'
import { createActivity } from '../public/activity.js'
import { createPendingCards } from '../public/reply-cards.js'
import { createPluginSettings } from '../public/plugin-settings.js'
import { createWhatsNew } from '../public/whats-new.js'
import { createChatSlot, waitingBannerView, CHAT_SLOT_HEIGHT, CHAT_SLOT_RADIUS } from '../public/chat-slot.js'
import { personaColumns, chunkPersonas } from '../public/chat-ui.js'
import { mount as mountLayout } from '../public/page/layout.js'
import { mount as mountSettings } from '../public/page/settings.js'

function walk(node, visit) {
  if (!node || typeof node !== 'object') return
  visit(node)
  for (const child of node.children ?? node.childNodes ?? []) walk(child, visit)
}

function all(root, pred) {
  const out = []
  walk(root, (node) => {
    const ok = typeof pred === 'function'
      ? pred(node)
      : (node.className || '').split(/\s+/).includes(pred)
    if (ok) out.push(node)
  })
  return out
}

function find(root, pred) {
  return all(root, pred)[0] ?? null
}

function isTag(node, name) {
  return String(node?.tagName || node?.tag || '').toLowerCase() === name
}

function click(node) {
  return node.click()
}

function textOf(node) {
  if (!node) return ''
  if (typeof node === 'string') return node
  if (node.nodeType === 3) return node.data ?? node.textContent ?? ''
  return (node.childNodes ?? node.children ?? []).map(textOf).join('')
}

function pluginRow(id, extra = {}) {
  return {
    id,
    key: `yours:${id}`,
    name: extra.name || id,
    layer: 'yours',
    effective: true,
    on: true,
    version: '1.0.0',
    auto_update: true,
    source: { kind: 'link', via: 'market', repo: `example/${id}`, ref: 'v1.0.0', commit: '1111111111111111111111111111111111111111' },
    installed: { version: '1.0.0' },
    ...extra,
  }
}

test('waiting count combines pending cards and held plugin updates only, excluding unheld updates', async () => {
  installDom()
  const rows = [
    pluginRow('dictation', { name: 'Dictation' }),
    pluginRow('reader', { name: 'Reader' }),
    pluginRow('notes', { name: 'Notes' }),
  ]
  const loader = {
    st: { loaded: true, rows, failures: new Map(), writing: new Set() },
    refresh: async () => {},
  }
  const updates = {
    market_state: 'listed',
    checked: 1734400000,
    entries: {},
    plugins: {
      dictation: { via: 'market', version: '1.1.0', link: 'https://github.com/example/dictation/tree/a', held: false },
      reader: { via: 'market', version: '1.2.0', link: 'https://github.com/example/reader/tree/b', held: true },
      notes: { via: 'market', version: '2.0.0', link: 'https://github.com/example/notes/tree/c', held: true, personal: true },
    },
  }
  const pluginUI = createPluginSettings({
    loader,
    theme: { value: { theme: 'latte' }, current: 'light' },
    host: {
      marketState: { list: { state: 'listed', plugins: [] } },
      settingsHead: (t) => h('h2', { text: t }),
      settingsBack: () => null,
      openMarketInstall() {},
      openLinkInstall() {},
      api: async (_m, p) => (p === '/plugin-updates' ? updates : { plugin: rows[0] }),
    },
  })
  await pluginUI.checkUpdates({ quiet: true })
  const held = pluginUI.heldUpdates()
  assert.deepEqual(held.map((x) => x.id), ['reader', 'notes'])

  const pendingCards = createPendingCards({
    api: async () => ({
      cards: [
        { id: 'pc-1', status: 'pending', title: 'Approve test', html: '<div class="ask">Approve?</div>', thread_id: 't-1', thread_title: 'Planning' },
      ],
    }),
  })
  await pendingCards.load({ quiet: true })

  const totalWaiting = () => pendingCards.count() + pluginUI.heldUpdates().length
  assert.equal(totalWaiting(), 3)

  // Desktop rail Activity button carries the exact count and accessible label; Settings has no pending-cards dot.
  const registry = createCoreRegistry()
  const layout = mountLayout({
    state: { navigator: 'chats', sheet: null, collapsed: false, mainItem: null, wide: true },
    workspaceHistory: { state: { front: 'list' } },
    files: { st: { root: null } },
    threads: { st: { archived: false } },
    registry,
    commands: { run() {} },
    pendingCards,
    waitingCount: totalWaiting,
    openSheet() {},
    goActivity() {},
    backButton: () => null,
    store: { sidebarHidden: false },
    schedule() {},
    panels: { visible: () => false, tucked: () => false, st: {} },
  })
  const rail = layout.rail()
  const activityBtn = find(rail, (n) => isTag(n, 'button') && (n.getAttribute?.('aria-label') || '').startsWith('Activity'))
  assert.equal(activityBtn.getAttribute('aria-label'), 'Activity, 3 waiting on you')
  assert.equal(textOf(find(activityBtn, 'rail-count')), '3')
  assert.equal(find(rail, 'settings-utility-dot'), null)

  // Phone nav Settings button also has no pending-cards dot.
  const nav = layout.nav()
  assert.equal(find(nav, 'settings-utility-dot'), null)
})

test('declining a held plugin update clears both Activity held list and Settings > Plugins live', async () => {
  installDom()
  const rows = [pluginRow('reader', { name: 'Reader' })]
  const loader = {
    st: { loaded: true, rows, failures: new Map(), writing: new Set() },
    refresh: async () => {},
  }
  const updates = {
    market_state: 'listed',
    checked: 1734400000,
    entries: {},
    plugins: {
      reader: { via: 'market', version: '1.3.0', link: 'https://github.com/example/reader/tree/def', held: true },
    },
  }
  const patches = []
  let redraws = 0
  const pluginUI = createPluginSettings({
    loader,
    theme: { value: { theme: 'latte' }, current: 'light' },
    changed: () => { redraws++ },
    host: {
      marketState: { list: { state: 'listed', plugins: [] } },
      settingsHead: (t) => h('h2', { text: t }),
      settingsBack: () => null,
      openMarketInstall() {},
      openLinkInstall() {},
      api: async (method, path, body) => {
        if (method === 'PATCH' && path === '/plugins/reader') {
          patches.push(body)
          delete updates.plugins.reader
          return { skipped: body.version }
        }
        if (method === 'GET' && path === '/plugin-updates') return structuredClone(updates)
        return { plugin: rows[0] }
      },
    },
  })
  await pluginUI.checkUpdates({ quiet: true })
  assert.equal(pluginUI.heldUpdates().length, 1)
  assert.match(textOf(h('div', {}, pluginUI.view())), /Update needs your yes/)

  const card = pluginUI.heldUpdateCard(pluginUI.heldUpdates()[0])
  const declineBtn = find(card, (n) => isTag(n, 'button') && textOf(n) === 'Decline')
  assert.ok(declineBtn)
  await click(declineBtn)
  await new Promise((r) => setTimeout(r, 10))

  assert.deepEqual(patches, [{ review: 'skip', version: '1.3.0' }])
  assert.equal(pluginUI.heldUpdates().length, 0)
  assert.doesNotMatch(textOf(h('div', {}, pluginUI.view())), /Update needs your yes/)
  assert.ok(redraws > 0)
})

test('answering a pending card clears both thread and Activity via card.updated', async () => {
  installDom()
  const card = {
    id: 'pc-sync-1',
    source: 'plugin',
    plugin: 'demo',
    thread_id: 't-1',
    thread_title: 'Morning check-in',
    persona: 'ada',
    title: 'Approve test action',
    html: '<div class="ask">Approve?</div>',
    status: 'pending',
    created_at: '2026-12-17T20:00:00Z',
  }
  let cards = [card]
  const pendingCards = createPendingCards({
    api: async () => ({ cards }),
  })
  await pendingCards.load({ quiet: true })
  assert.equal(pendingCards.count(), 1)

  const activity = createActivity({
    api: async () => ({ items: [], jobs: { slots: [], queue: [], landing: [] }, total: 0, next_offset: null }),
    redraw() {},
    agents: () => [{ id: 'ada', name: 'Ada' }],
    avatar: () => h('span'),
    openRef() {},
    waiting: () => {
      const nodes = pendingCards.cardsView({ scope: 'activity' })
      if (!nodes.length) return null
      return h('section', { class: 'activity-waiting' },
        h('h2', { id: 'activity-waiting-title', text: 'Waiting on you' }),
        h('div', { class: 'activity-waiting-list' }, ...nodes))
    },
  })
  const before = activity.view()
  assert.ok(find(before, 'activity-waiting'))
  // Unaffected by Activity filters
  activity.st.kind = 'job'
  activity.st.agent = 'other'
  const filtered = activity.view()
  assert.ok(find(filtered, 'activity-waiting'))
  const sections = all(filtered, (n) => isTag(n, 'section'))
  assert.ok(sections.indexOf(find(filtered, 'activity-waiting')) < sections.indexOf(find(filtered, 'activity-feed')))

  // Simulate answering from the thread: card.updated clears Activity live with no reload.
  cards = []
  pendingCards.applyEvent({ type: 'card.updated', card: { ...card, status: 'answered' } })
  assert.equal(pendingCards.count(), 0)
  const after = activity.view()
  assert.equal(find(after, 'activity-waiting'), null)
  assert.doesNotMatch(textOf(after), /Waiting on you/)
})

test('Settings > Notifications removes waiting cards, keeps Connections dot, and phone Settings shows Activity waiting count', () => {
  installDom()
  const registry = createCoreRegistry()
  const pendingCards = {
    count: () => 2,
    warn: () => true,
    summary: () => '2 waiting on you',
    view: () => h('section', { class: 'settings-waiting-cards', text: 'SHOULD NOT APPEAR' }),
    load() {},
  }
  const host = {
    registry,
    state: {
      wide: false,
      sheet: { kind: 'settings', page: 'root' },
      providers: [{ id: 'claude-code', connected: false, reason: 'Sign in again' }],
      github: { data: null, accounts: null },
      agents: { list: [{ id: 'ada', name: 'Ada' }] },
    },
    theme: { value: { mode: 'light', size: 100, theme: 'latte' }, installed: [], status: {}, current: 'light' },
    activity: { st: { now: null } },
    running: { rows: () => [] },
    notifications: {
      summary: () => 'Everything · 1 device',
      view: ({ settingsHead }) => [settingsHead('Notifications'), h('div', { class: 'notifications-sections', text: 'Devices and level' })],
      load() {},
    },
    shortcuts: { summary: () => 'Long-press menu', load() {} },
    whatsNew: { summary: () => 'Loam 0.2.55', load() {} },
    pendingCards,
    waitingCount: () => 2,
    openPhoneActivity() {},
    marketDoor: () => null,
    schedule() {},
    api: async () => ({}),
    files: { st: { roots: { loaded: true } } },
    providerSignIn: { cancel() {} },
    sendKeys: { refresh() {} },
    settingsProfiles: { directory() {} },
    pluginSettingsUI: { checkUpdates() {} },
  }
  const scope = registry.scope({ id: '@core' })
  scope.places['settings.section'].add({ id: 'connections', title: 'Connections', icon: 'link', render: () => [] })
  scope.places['settings.section'].add({ id: 'notifications', title: 'Notifications', icon: 'bell', render: () => [] })

  const settings = mountSettings(host)
  const items = settings.settingsItems()
  assert.equal(items.find((i) => i.id === 'notifications').dot, false)

  const notifView = h('div', {}, ...settings.settingsNotifications())
  assert.equal(find(notifView, 'settings-waiting-cards'), null)
  assert.match(textOf(notifView), /Devices and level/)

  const rootView = h('div', {}, ...settings.settingsRoot())
  const rows = all(rootView, 'setrow')
  const activityRow = rows.find((r) => textOf(r).includes('Activity'))
  const notifRow = rows.find((r) => textOf(r).includes('Notifications'))
  assert.ok(activityRow)
  assert.equal(textOf(find(activityRow, 'settings-count')), '2')
  assert.match(textOf(activityRow), /2 waiting on you/)
  assert.ok(notifRow)
  assert.doesNotMatch(textOf(notifRow), /waiting/i)
  assert.equal(find(notifRow, 'navdot'), null)
})

test('chat message slot orders newest in front, brings next forward on close, never marks hidden page seen, and takes no height when empty', async () => {
  installDom()
  let seenCalls = 0
  const whatsNew = createWhatsNew({
    api: async (method, path) => {
      if (path === '/update/releases/seen') seenCalls++
      return { current_version: '0.2.55', seen_version: '0.2.54', banner: { version: '0.2.55', at: '2026-12-16T10:00:00Z' }, releases: [] }
    },
    changed() {},
    openSettings() {},
  })
  whatsNew.st.data = {
    current_version: '0.2.55',
    seen_version: '0.2.54',
    banner: { version: '0.2.55', at: '2026-12-16T10:00:00Z' },
    releases: [],
  }
  whatsNew.st.loaded = true

  let redraws = 0
  const slot = createChatSlot({ changed: () => { redraws++ } })

  // Empty -> null (takes zero height)
  assert.equal(slot.view([]), null)

  // Single message -> no dots
  const one = slot.view([{
    id: 'update',
    key: 'update-banner:0.2.55',
    signature: '0.2.55',
    ts: Date.parse('2026-12-16T10:00:00Z'),
    dotLabel: 'Loam updated to 0.2.55',
    node: whatsNew.bannerView(),
  }])
  assert.ok(one)
  assert.equal(find(one, 'pager-dots'), null)
  assert.equal(slot.activeId(), 'update')

  // Waiting arrives newer -> jumps to front; hidden update banner is NOT marked seen!
  let waitingIds = ['card:pc-1']
  let dismissedIds = new Set()
  const buildWaiting = (ts) => {
    if (!waitingIds.length || waitingIds.every((id) => dismissedIds.has(id))) return null
    return {
      id: 'waiting',
      key: 'waiting-banner',
      signature: waitingIds.join(','),
      itemIds: [...waitingIds],
      ts,
      dotLabel: `Waiting on you · ${waitingIds.length}`,
      node: waitingBannerView({
        count: waitingIds.length,
        onClose: () => { dismissedIds = new Set(waitingIds) },
      }),
    }
  }
  let pluginVisible = true
  const buildPlugin = () => pluginVisible ? {
    id: 'plugin',
    key: 'thread-list-line',
    signature: 'present',
    ts: Date.parse('2026-12-17T12:00:00Z'),
    dotLabel: 'Plugin notice',
    node: h('div', { class: 'demo-notice-line', text: 'Notice' }),
  } : null
  const buildUpdate = () => {
    const b = whatsNew.activeBanner()
    const n = whatsNew.bannerView()
    return b && n ? {
      id: 'update',
      key: `update-banner:${b.version}`,
      signature: b.version,
      ts: Date.parse('2026-12-16T10:00:00Z'),
      dotLabel: `Loam updated to ${b.version}`,
      node: n,
    } : null
  }

  // All three present: Waiting (15:00) newest, Plugin (12:00) second, Update (yesterday) third.
  const three = slot.view([
    buildUpdate(),
    buildPlugin(),
    buildWaiting(Date.parse('2026-12-17T15:00:00Z')),
  ].filter(Boolean))
  assert.deepEqual(slot.order(), ['waiting', 'plugin', 'update'])
  assert.equal(slot.activeId(), 'waiting')
  assert.equal(all(three, 'pager-dot').length, 3)
  // Hidden update page is inert & aria-hidden and NEVER marked seen.
  assert.equal(seenCalls, 0)
  assert.ok(whatsNew.activeBanner())
  const pages = all(three, 'pager-page')
  assert.equal(pages[0].getAttribute('aria-hidden'), null)
  assert.equal(pages[1].getAttribute('aria-hidden'), 'true')
  assert.equal(pages[2].getAttribute('aria-hidden'), 'true')

  // Clicking dot 2 brings Update forward (still not marked seen until tapped/closed).
  click(all(three, 'pager-dot')[2])
  assert.equal(slot.activeId(), 'update')
  assert.equal(seenCalls, 0)
  assert.ok(redraws > 0)

  // Return to Waiting, then close Waiting -> Plugin comes forward!
  click(all(three, 'pager-dot')[0])
  assert.equal(slot.activeId(), 'waiting')
  click(find(three, 'waiting-banner-close'))
  const afterWaitingClosed = slot.view([
    buildUpdate(),
    buildPlugin(),
    buildWaiting(Date.parse('2026-12-17T15:00:00Z')),
  ].filter(Boolean))
  assert.deepEqual(slot.order(), ['plugin', 'update'])
  assert.equal(slot.activeId(), 'plugin')
  assert.equal(all(afterWaitingClosed, 'pager-dot').length, 2)

  // While closed, Waiting stays away even if no new item arrives.
  const stillClosed = slot.view([
    buildUpdate(),
    buildPlugin(),
    buildWaiting(Date.parse('2026-12-17T15:00:00Z')),
  ].filter(Boolean))
  assert.equal(find(stillClosed, 'waiting-banner'), null)

  // A new waiting item starts waiting -> Waiting returns as the newest in front!
  waitingIds = ['card:pc-1', 'card:pc-2']
  const returned = slot.view([
    buildUpdate(),
    buildPlugin(),
    buildWaiting(Date.parse('2026-12-17T16:00:00Z')),
  ].filter(Boolean))
  assert.equal(slot.activeId(), 'waiting')
  assert.equal(slot.order()[0], 'waiting')
  assert.match(textOf(find(returned, 'waiting-banner-title')), /Waiting on you · 2/)

  // Close all three -> slot returns null (zero height)
  dismissedIds = new Set(waitingIds)
  pluginVisible = false
  await whatsNew.markSeen('dismissed', '0.2.55')
  const emptyAgain = slot.view([
    buildUpdate(),
    buildPlugin(),
    buildWaiting(Date.parse('2026-12-17T16:00:00Z')),
  ].filter(Boolean))
  assert.equal(emptyAgain, null)
})

test('thread.list.line receives slot dimensions and sits in the shared slot, omitted in Archived', () => {
  installDom()
  const registry = createCoreRegistry()
  let receivedCtx = null
  registry.scope({ id: 'demo-notice', layer: 'yours' }).places['thread.list.line'].add({
    id: 'growth',
    render: (ctx) => {
      receivedCtx = ctx
      return h('div', { class: 'demo-notice-line', text: 'Notice' })
    },
  })
  const threads = createThreads({
    registry,
    api: async () => ({ threads: [], agents: [] }),
    redraw() {},
    agents: () => [],
  })
  const active = threads.list(true)
  assert.deepEqual(receivedCtx, { wide: true, slot: { height: CHAT_SLOT_HEIGHT, radius: CHAT_SLOT_RADIUS } })
  const pluginWrap = find(active, 'chat-slot-plugin')
  assert.ok(pluginWrap)
  assert.equal(pluginWrap.getAttribute('data-slot-height'), String(CHAT_SLOT_HEIGHT))

  // Archived list omits the message slot completely.
  threads.st.archived = true
  const archived = threads.list(true)
  assert.equal(find(archived, 'chat-slot'), null)
  assert.equal(find(archived, 'demo-notice-line'), null)
})

test('agents grid stays plain at <= 2 rows and paginates at > 2 rows without jumping on redraw', () => {
  installDom()
  assert.equal(personaColumns(390, false), 4) // 4 cols * 2 rows = 8 per page at 390px phone
  assert.equal(personaColumns(372, true), 5)  // 5 cols * 2 rows = 10 per page at 372px desktop
  assert.equal(personaColumns(260, true), 4)  // narrow high-zoom desktop

  const makeAgents = (n) => Array.from({ length: n }, (_, i) => ({ id: `agent-${i + 1}`, name: `Agent ${i + 1}` }))
  assert.equal(chunkPersonas(makeAgents(8), 4, 2).length, 1)
  assert.equal(chunkPersonas(makeAgents(9), 4, 2).length, 2)
  assert.deepEqual(chunkPersonas(makeAgents(12), 5, 2).map((p) => p.length), [10, 2])

  let roster = makeAgents(6)
  let redraws = 0
  const threads = createThreads({
    api: async () => ({ threads: [], agents: roster }),
    redraw: () => { redraws++ },
    agents: () => roster,
    agentsReady: () => true,
  })

  // 6 agents at desktop 372px (5 cols * 2 rows = 10) -> plain strip, no pager, no dots
  const smallList = threads.list(true)
  assert.ok(find(smallList, 'tt-personas'))
  assert.equal(find(smallList, 'tt-personas-pager'), null)
  assert.equal(find(smallList, 'pager-dots'), null)

  // 13 agents at desktop 372px -> 2 pages (10 + 3) with pager dots
  roster = makeAgents(13)
  const paged1 = threads.list(true)
  const pager1 = find(paged1, 'tt-personas-pager')
  assert.ok(pager1)
  assert.equal(pager1.getAttribute('data-pager-index'), '0')
  assert.equal(pager1.getAttribute('data-pager-count'), '2')
  const dots1 = all(pager1, 'pager-dot')
  assert.equal(dots1.length, 2)
  assert.equal(all(all(pager1, 'pager-page')[0], 'persona').length, 10)
  assert.equal(all(all(pager1, 'pager-page')[1], 'persona').length, 3)

  // Click dot 2 -> moves to page 2; redrawing the list does NOT jump back to page 1
  click(dots1[1])
  const paged2 = threads.list(true)
  assert.equal(find(paged2, 'tt-personas-pager').getAttribute('data-pager-index'), '1')
  const paged2Again = threads.list(true)
  assert.equal(find(paged2Again, 'tt-personas-pager').getAttribute('data-pager-index'), '1')

  // Opening an agent menu on page 2 works and stays on page 2
  const agent11 = find(paged2Again, (n) => n.getAttribute?.('data-agent-menu') === 'agent-11')
  assert.ok(agent11)
  click(agent11)
  assert.equal(threads.st.personaMenu, 'agent-11')
  assert.equal(find(threads.list(true), 'tt-personas-pager').getAttribute('data-pager-index'), '1')

  // A new agent appearing keeps page 2 showing
  roster = makeAgents(14)
  const pagedWithNew = threads.list(true)
  assert.equal(find(pagedWithNew, 'tt-personas-pager').getAttribute('data-pager-index'), '1')
  assert.equal(all(all(find(pagedWithNew, 'tt-personas-pager'), 'pager-page')[1], 'persona').length, 4)

  // Hide agents hides the whole paged strip
  threads.st.personasHidden = true
  assert.equal(find(threads.list(true), 'tt-personas-pager'), null)
  assert.equal(find(threads.list(true), 'tt-personas'), null)
  assert.ok(redraws > 0)
})

test('server relays POST /api/owner/waiting-banner to /v1/owner/waiting-banner', async (t) => {
  const received = []
  const broker = await fakeBroker({
    'POST /v1/owner/waiting-banner': (req, res, _url, raw) => {
      const body = JSON.parse(raw)
      received.push(body)
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ dismissed_ids: body.ids }))
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(app, broker))
  const res = await fetch(`${app.url}/api/owner/waiting-banner`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', origin: app.url, 'sec-fetch-site': 'same-origin' },
    body: JSON.stringify({ ids: ['card:pc-1', 'plugin:reader:1.3.0'] }),
  })
  assert.equal(res.status, 200)
  assert.deepEqual(await res.json(), { dismissed_ids: ['card:pc-1', 'plugin:reader:1.3.0'] })
  assert.deepEqual(received, [{ ids: ['card:pc-1', 'plugin:reader:1.3.0'] }])
})
