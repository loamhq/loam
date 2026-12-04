import test from 'node:test'
import assert from 'node:assert/strict'
import { createThreads } from '../public/threads.js'
import { createCoreRegistry } from '../public/core-registrations.js'
import { pluginData } from '../public/plugin-loader.js'
import { threadSelection } from '../public/thread-selection.js'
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
  globalThis.innerHeight = 1000
  const failures = []
  const registry = options.registry ?? createCoreRegistry({ failed: (owner, err) => failures.push({ owner, message: err.message }) })
  const calls = []
  const api = options.api ?? (async (method, path, body) => {
    calls.push({ method, path, body })
    if (method === 'PATCH' && path.startsWith('/threads/')) {
      const id = decodeURIComponent(path.slice('/threads/'.length))
      const current = threads.st.threads.find(item => item.id === id)
      return { ...current, ...body }
    }
    return {}
  })
  const sideState = { available: true, visible: false, opened: [] }
  const side = () => ({
    available: () => sideState.available,
    visible: () => sideState.visible,
    st: { side: null },
    openSide: (item) => sideState.opened.push(item),
    controls: () => [],
  })
  const threads = createThreads({
    registry, redraw() {}, agents: () => agents, api, rail: () => null, nav: () => null, side,
    compose: { field: () => ({ value: '' }), render: () => h('div'), dictating: () => false, files: () => [], dragProps: () => ({}) },
    ...options,
  })
  t.after(() => threads.pause())
  return { threads, registry, calls, failures, sideState }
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

test('thread rows render no pin button, keep side-panel action, and allow pinning via right-click, keyboard, and touch long-press', async (t) => {
  const { threads, calls } = setup(t)
  threads.st.threads = [
    row('t1', 'First', '2026-12-04T10:00:00Z'),
    row('standing', 'General', '2026-12-04T09:00:00Z', { pinned: true, pin_first: true, locked: ['rename', 'archive', 'unpin', 'delete', 'icon'] }),
  ]
  let tree = threads.list(true)
  assert.equal(all(tree, 'tt-row-pin').length, 0)
  assert.equal(all(tree, 'row-side-action').length, 2)
  assert.equal(findAllByAttr(tree, 'data-pin-row', 'standing').length, 0)

  // Right-click opens menu on pinnable row and pins it.
  const firstWrap = findAllByAttr(tree, 'data-thread-row', 't1')[0]
  const firstBtn = find(firstWrap, 'tt-row')
  let prevented = false
  firstBtn.fire('contextmenu', { preventDefault() { prevented = true } })
  assert.equal(prevented, true)
  tree = threads.list(true)
  const pinItem = findMenuItem(tree, 'Pin thread')
  assert.ok(pinItem)
  pinItem.fire('click')
  await Promise.resolve(); await Promise.resolve()
  assert.equal(calls.length, 1)
  assert.deepEqual(calls[0], { method: 'PATCH', path: '/threads/t1', body: { pinned: true } })
  assert.equal(threads.st.threads.find(item => item.id === 't1').pinned, true)

  // Shift+F10 opens menu on focused row and unpins it.
  tree = threads.list(true)
  const movedBtn = find(findAllByAttr(tree, 'data-thread-row', 't1')[0], 'tt-row')
  let keyPrevented = false, keyStopped = false
  movedBtn.fire('keydown', { key: 'F10', shiftKey: true, preventDefault() { keyPrevented = true }, stopPropagation() { keyStopped = true } })
  assert.equal(keyPrevented, true)
  assert.equal(keyStopped, true)
  tree = threads.list(true)
  const unpinItem = findMenuItem(tree, 'Unpin thread')
  assert.ok(unpinItem)
  unpinItem.fire('click')
  await Promise.resolve(); await Promise.resolve()
  assert.equal(threads.st.threads.find(item => item.id === 't1').pinned, false)

  // ContextMenu key also opens row menu.
  tree = threads.list(true)
  find(findAllByAttr(tree, 'data-thread-row', 't1')[0], 'tt-row').fire('keydown', { key: 'ContextMenu', preventDefault() {}, stopPropagation() {} })
  assert.equal(threads.st.rowMenu, 't1')

  // Locked standing thread without plugin items does not open a row menu.
  threads.st.rowMenu = null
  tree = threads.list(true)
  const standingBtn = all(tree, 'tt-row').find(n => text(find(n, 'srow-title')) === 'General')
  let standingPrevented = false
  standingBtn.fire('contextmenu', { preventDefault() { standingPrevented = true } })
  assert.equal(standingPrevented, false)
  assert.equal(threads.st.rowMenu, null)

  // Touch long-press opens row menu after 500ms and clears on move > 8px.
  const origSetTimeout = globalThis.setTimeout
  const origClearTimeout = globalThis.clearTimeout
  let scheduled = null
  globalThis.setTimeout = (fn) => { scheduled = fn; return 42 }
  globalThis.clearTimeout = () => { scheduled = null }
  t.after(() => { globalThis.setTimeout = origSetTimeout; globalThis.clearTimeout = origClearTimeout })

  const btn = find(findAllByAttr(tree, 'data-thread-row', 't1')[0], 'tt-row')
  btn.fire('pointerdown', { pointerType: 'touch', clientX: 10, clientY: 10 })
  btn.fire('pointermove', { pointerType: 'touch', clientX: 30, clientY: 10 })
  assert.equal(scheduled, null, 'moving finger cancels long-press')
  btn.fire('pointerdown', { pointerType: 'touch', clientX: 10, clientY: 10 })
  assert.equal(typeof scheduled, 'function')
  scheduled()
  assert.equal(threads.st.rowMenu, 't1')
})

test('thread.menu.item contributes to row menu, open header menu, and details, with chained follow-on menuSurface', (t) => {
  const { threads, registry } = setup(t)
  const sample = row('t1', 'Alpha', '2026-12-04T10:00:00Z')
  threads.st.threads = [sample]
  const seenSources = []
  const scope = registry.scope({ id: 'demo', layer: 'yours' })
  scope.places.thread.menu.item.add({
    id: 'organize',
    render({ source, thread }) {
      seenSources.push(source)
      return {
        id: 'pick',
        label: 'Move to group…',
        icon: 'folder',
        chevron: true,
        run({ openSurface }) {
          openSurface({
            key: `step1:${thread.id}`,
            title: 'Pick group',
            render: ({ openSurface: next, close }) => h('div', { class: 'popover step1', role: 'menu' },
              h('button', { type: 'button', class: 'go-step2', onclick: () => next({
                key: `step2:${thread.id}`,
                title: 'New group',
                render: ({ back }) => h('div', { class: 'popover step2', role: 'dialog' },
                  h('button', { type: 'button', class: 'go-back', onclick: back }, 'Back')),
              }) }, 'New group'),
              h('button', { type: 'button', class: 'go-close', onclick: close }, 'Cancel')),
          })
        },
      }
    },
  })

  // Row menu -> step1 -> step2 -> back -> close.
  threads.st.rowMenu = 't1'
  let tree = threads.list(true)
  const rowItem = findMenuItem(tree, 'Move to group…')
  assert.ok(rowItem)
  assert.ok(rowItem.className.includes('tt-menu-drill'))
  rowItem.fire('click')
  assert.equal(threads.st.rowMenu, null)
  tree = threads.list(true)
  const step1 = find(tree, 'step1')
  assert.ok(step1)
  assert.equal(step1.getAttribute('data-menu-title'), 'Pick group')
  assert.equal(step1.getAttribute('data-menu-anchor'), '[data-thread-row="t1"] .tt-row')
  find(step1, 'go-step2').fire('click')
  tree = threads.list(true)
  const step2 = find(tree, 'step2')
  assert.ok(step2)
  assert.equal(step2.getAttribute('data-menu-title'), 'New group')
  find(step2, 'go-back').fire('click')
  tree = threads.list(true)
  assert.ok(find(tree, 'step1'))
  find(tree, 'go-close').fire('click')
  assert.equal(threads.st.pluginSurface, null)

  // Open thread header menu -> anchored to main panel action button.
  threads.st.open = { thread: sample, messages: [], permissions: new Map(), typing: new Set(), turns: [], listeners: new Set(), headerMenu: true }
  tree = threads.view(true)
  const headerItem = findMenuItem(find(tree, 'tt-header-menu'), 'Move to group…')
  assert.ok(headerItem)
  headerItem.fire('click')
  tree = threads.view(true)
  assert.equal(find(tree, 'step1').getAttribute('data-menu-anchor'), '[data-panel="main"] [aria-label="Thread actions"]')

  // Details › Manage includes item with icon-tile.
  threads.st.pluginSurface = null
  threads.st.manage = true
  tree = threads.view(true)
  const manage = find(tree, 'tt-details-actions')
  const detailBtn = all(manage, 'setrow').find(n => text(find(n, 'setrow-title')) === 'Move to group…')
  assert.ok(detailBtn)
  assert.ok(find(detailBtn, 'icon-tile'))
  assert.ok(seenSources.includes('row') && seenSources.includes('header') && seenSources.includes('details'))

  // Disabling the plugin immediately clears its open surface.
  detailBtn.fire('click')
  assert.ok(threads.st.pluginSurface)
  scope.dispose()
  tree = threads.view(true)
  assert.equal(find(tree, 'step1'), null)
  assert.equal(threads.st.pluginSurface, null)
})

test('thread.list.group groups rows with core threadRow, respects pin_first/sortAt/pinChildren, expands/collapses, and flattens for search/archive/disable', (t) => {
  const { threads, registry } = setup(t)
  threads.st.threads = [
    row('general', 'General', '2026-12-04T06:00:00Z', { pinned: true, pin_first: true, locked: ['rename', 'archive', 'unpin', 'delete', 'icon'] }),
    row('p1', 'Pinned newer', '2026-12-04T11:00:00Z', { pinned: true }),
    row('g1', 'Reading notes', '2026-12-04T10:30:00Z', { unread: 2 }),
    row('g2', 'People app', '2026-12-04T08:00:00Z', { members: [member('quill', { working: true })] }),
    row('loose-new', 'Loose newest', '2026-12-04T10:45:00Z'),
    row('loose-old', 'Loose older', '2026-12-04T07:00:00Z'),
    row('arch', 'Archived note', '2026-12-04T12:00:00Z', { archived: true }),
  ]

  let expanded = false
  let groupPinned = false
  let renamed = false
  const scope = registry.scope({ id: 'folders', layer: 'yours' })
  scope.places.thread.list.group.add({
    id: 'main',
    render: () => [
      {
        id: 'plugins',
        title: 'Plugins',
        menuTitle: 'Folder · Plugins',
        // Includes a duplicate, an unknown id, and an archived id; core must sanitize safely.
        threadIds: ['g2', 'g1', 'g1', 'missing', 'arch'],
        pinned: groupPinned,
        pinChildren: false,
        expanded,
        subtitle: expanded ? null : 'Reading notes',
        time: '2026-12-04T10:30:00Z',
        unread: true,
        toggle: () => { expanded = !expanded },
        menu: () => [
          { id: 'pin', label: groupPinned ? 'Unpin folder' : 'Pin folder', icon: 'pin', run: () => { groupPinned = !groupPinned } },
          { id: 'rename', label: 'Rename', icon: 'pencil', run: () => { renamed = true } },
        ],
      },
      { id: 'empty', title: 'Ghost', threadIds: ['missing', 'arch'], expanded: false },
    ],
  })
  scope.places.thread.menu.item.add({
    id: 'move',
    when: ({ thread }) => !thread.archived && thread.id !== 'general',
    render: ({ group }) => ({ id: 'm', label: group ? `Take out of ${group.title}` : 'Move to folder…', icon: 'folder', run() {} }),
  })

  // Unpinned, collapsed: empty group omitted, sort order matches newest thread, kids are inert.
  let tree = threads.list(true)
  const sections = all(tree, 'tt-section')
  assert.equal(sections.length, 2)
  assert.deepEqual(sections[0].childNodes.map(n => text(find(n, 'srow-title'))), ['General', 'Pinned newer'])
  assert.deepEqual(sections[1].childNodes.map(n => text(find(n, 'srow-title'))), ['Loose newest', 'Plugins', 'Loose older'])
  const groupNode = find(tree, 'tt-group')
  const groupBtn = find(groupNode, 'tt-group-row')
  assert.equal(groupBtn.getAttribute('aria-expanded'), 'false')
  assert.equal(all(groupBtn, 'tt-unread').length, 1)
  const kidsWrap = find(groupNode, 'tt-group-kids')
  assert.equal(kidsWrap.hasAttribute('inert'), true)
  assert.equal(kidsWrap.getAttribute('aria-hidden'), 'true')

  // Child threads inside group are rendered by core threadRow in newest-first order with unread/activity/side-action.
  const kidRows = all(kidsWrap, 'tt-row')
  assert.deepEqual(kidRows.map(r => text(find(r, 'srow-title'))), ['Reading notes', 'People app'])
  assert.equal(all(kidRows[0], 'tt-unread').length, 1)
  assert.equal(kidRows[1].getAttribute('data-activity'), 'working')
  assert.equal(all(kidRows[0], 'row-side-action').length, 1)

  // Keyboard ArrowRight expands, ArrowLeft collapses, click toggles.
  groupBtn.fire('keydown', { key: 'ArrowRight', preventDefault() {} })
  assert.equal(expanded, true)
  tree = threads.list(true)
  assert.equal(find(tree, 'tt-group-kids').hasAttribute('inert'), false)
  find(tree, 'tt-group-row').fire('keydown', { key: 'ArrowLeft', preventDefault() {} })
  assert.equal(expanded, false)
  find(tree, 'tt-group-row').fire('click')
  assert.equal(expanded, true)

  // Grouped thread omits Pin across row menu, header menu, and Details › Manage because pinChildren is false.
  threads.st.rowMenu = 'g1'
  tree = threads.list(true)
  assert.equal(findMenuItem(tree, 'Pin thread'), null)
  assert.ok(findMenuItem(tree, 'Take out of Plugins'))

  threads.st.open = { thread: threads.st.threads.find(x => x.id === 'g1'), messages: [], permissions: new Map(), typing: new Set(), turns: [], listeners: new Set(), headerMenu: true }
  tree = threads.view(true)
  assert.equal(findMenuItem(find(tree, 'tt-header-menu'), 'Pin thread'), null)
  assert.ok(findMenuItem(find(tree, 'tt-header-menu'), 'Take out of Plugins'))

  threads.st.manage = true
  tree = threads.view(true)
  const manageTitles = all(find(tree, 'tt-details-actions'), 'setrow-title').map(text)
  assert.equal(manageTitles.includes('Pin thread'), false)
  assert.equal(manageTitles.includes('Take out of Plugins'), true)
  threads.st.manage = false
  threads.st.open = null

  // Group menu pins folder into Pinned (after standing pin_first General, sorted by sortAt against Pinned newer).
  tree = threads.list(true)
  find(tree, 'tt-group-row').fire('contextmenu', { preventDefault() {} })
  tree = threads.list(true)
  assert.equal(find(tree, 'tt-group-menu').getAttribute('data-menu-title'), 'Folder · Plugins')
  findMenuItem(tree, 'Pin folder').fire('click')
  assert.equal(groupPinned, true)
  tree = threads.list(true)
  const pinnedAfter = all(tree, 'tt-section')[0]
  assert.deepEqual(pinnedAfter.childNodes.map(n => text(find(n, 'srow-title'))), ['General', 'Pinned newer', 'Plugins'])

  // Group menu keyboard Shift+F10 opens Rename.
  find(tree, 'tt-group-row').fire('keydown', { key: 'F10', shiftKey: true, preventDefault() {}, stopPropagation() {} })
  tree = threads.list(true)
  findMenuItem(tree, 'Rename').fire('click')
  assert.equal(renamed, true)

  // Active search flattens list so matching grouped threads stay directly visible, still respecting pinChildren: false.
  threads.st.query = 'People'
  tree = threads.list(true)
  assert.equal(all(tree, 'tt-group').length, 0)
  assert.deepEqual(all(tree, 'tt-row').map(r => text(find(r, 'srow-title'))), ['People app'])
  threads.st.rowMenu = 'g2'
  tree = threads.list(true)
  assert.equal(findMenuItem(tree, 'Pin thread'), null)
  threads.st.query = ''
  threads.st.rowMenu = null

  // Archived view ignores groups completely.
  threads.st.archived = true
  tree = threads.list(true)
  assert.equal(all(tree, 'tt-group').length, 0)
  assert.deepEqual(all(tree, 'tt-row').map(r => text(find(r, 'srow-title'))), ['Archived note'])
  threads.st.archived = false

  // Turning off plugin restores the full flat list with nothing hidden.
  scope.dispose()
  tree = threads.list(true)
  assert.equal(all(tree, 'tt-group').length, 0)
  const allTitles = all(tree, 'tt-row').map(r => text(find(r, 'srow-title')))
  assert.deepEqual(allTitles.sort(), ['General', 'Loose newest', 'Loose older', 'People app', 'Pinned newer', 'Reading notes'])
})

test('a throwing group plugin is isolated and immediately restores every thread ungrouped', (t) => {
  const { threads, registry, failures } = setup(t)
  threads.st.threads = [
    row('a', 'Alpha', '2026-12-04T10:00:00Z'),
    row('b', 'Beta', '2026-12-04T09:00:00Z'),
  ]
  const broken = registry.scope({ id: 'bad-groups', layer: 'yours' })
  broken.places.thread.list.group.add({
    id: 'first',
    render: () => [{ id: 'g', title: 'Half', threadIds: ['a'], expanded: false }],
  })
  broken.places.thread.list.group.add({
    id: 'boom',
    render: () => { throw new Error('group exploded') },
  })

  const tree = threads.list(true)
  assert.equal(failures.length, 1)
  assert.equal(failures[0].owner, 'bad-groups')
  assert.equal(all(tree, 'tt-group').length, 0)
  assert.deepEqual(all(tree, 'tt-row').map(r => text(find(r, 'srow-title'))), ['Alpha', 'Beta'])
})

test('threadSelection ignores active rows inside a collapsed inert group', () => {
  installDom()
  const hiddenRow = h('button', { class: 'tt-row on' }, h('div', { class: 'srow-who' }, 'Inside'))
  const kids = h('div', { class: 'tt-group-kids', inert: true }, hiddenRow)
  const rows = h('div', { class: 'tt-rows' }, kids)
  rows.getBoundingClientRect = () => ({ left: 0, top: 0, width: 300, height: 400 })
  hiddenRow.getBoundingClientRect = () => ({ left: 0, top: 80, width: 260, height: 68 })
  find(hiddenRow, 'srow-who').getBoundingClientRect = () => ({ left: 60, top: 90, bottom: 110, width: 180 })
  const dom = { querySelector: (sel) => sel === '.tt-rows' ? rows : null }
  const sel = threadSelection({ dom })
  sel.paint()
  assert.equal(sel.view().__keep.style.opacity, '0')

  kids.removeAttribute('inert')
  sel.paint()
  assert.equal(sel.view().__keep.style.opacity, '1')
  sel.disconnect()
})

test('plugin data state route relays GET/PUT, base_revision and 409 conflicts, and refuses other methods', async (t) => {
  let stored = {}
  let revision = null
  const json = (res, status, body) => { res.writeHead(status, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)) }
  const broker = await fakeBroker({
    'GET /v1/plugins/thread-folders/data': (req, res) => json(res, 200, { plugin: 'thread-folders', value: stored, revision }),
    'PUT /v1/plugins/thread-folders/data': (req, res, url, raw) => {
      const body = JSON.parse(raw)
      if (Object.hasOwn(body, 'base_revision') && body.base_revision !== revision) {
        return json(res, 409, { error: 'Plugin data changed on another device.', plugin: 'thread-folders', value: stored, revision })
      }
      stored = body.value
      revision = 'rev-1'
      json(res, 200, { plugin: 'thread-folders', value: stored, revision })
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(app, broker))

  const request = async (method, path, body) => {
    const res = await fetch(app.url + '/api' + path, { method, ...(body !== undefined ? { body: JSON.stringify(body) } : {}) })
    assert.equal(res.headers.get('cache-control'), 'no-store')
    const data = await res.json()
    if (!res.ok) { const err = new Error(data.error); err.status = res.status; err.body = data; throw err }
    return data
  }
  const data = pluginData(request)
  assert.deepEqual(await data.state.get('thread-folders'), { plugin: 'thread-folders', value: {}, revision: null })
  const saved = await data.state.put('thread-folders', { folders: { f1: { name: 'Plugins' } } }, { base_revision: null })
  assert.equal(saved.revision, 'rev-1')
  await assert.rejects(
    () => data.state.put('thread-folders', { folders: {} }, { base_revision: 'stale' }),
    (err) => err.status === 409 && err.body.revision === 'rev-1',
  )
  const postRes = await fetch(app.url + '/api/plugins/thread-folders/data', { method: 'POST', body: '{}' })
  assert.equal(postRes.status, 405)
  assert.ok(broker.seen.every(item => item.auth === `Bearer ${TOKEN}`))
})
