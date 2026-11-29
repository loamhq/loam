import test from 'node:test'
import assert from 'node:assert/strict'
import { promisify } from 'node:util'
import { execFile } from 'node:child_process'
import { createPanels, itemKey, readPanels } from '../public/panels.js'
import { createThreads } from '../public/threads.js'
import { installDom } from './fakedom.js'
import { createCoreRegistry } from '../public/core-registrations.js'
import { registerPage } from '../public/page/registrations.js'
import { mount as mountLayout } from '../public/page/layout.js'
import { h, morph } from '../public/ui.js'

const thread = id => ({ kind: 'thread', id })
const file = path => ({ kind: 'file', root: 'vault', path })
function fixture() {
  const held = new Map(), storage = { getItem: key => held.get(key), setItem: (key, value) => held.set(key, value) }
  const endpoint = initial => {
    let item = initial
    return { item: () => item, open: value => { item = value }, clear: () => { item = null }, guard: () => true }
  }
  let width = 1440
  const main = endpoint(thread('main')), side = endpoint(null)
  const panels = createPanels({ main, side, width: () => width, changed() {}, storage })
  return { panels, main, side, storage, width: value => { width = value } }
}
test('plain list navigation changes main while the explicitly chosen side stays put', () => {
  const { panels, main, side } = fixture()
  panels.openSide(file('Notes/plan.md'))
  panels.openMain(thread('another'))
  assert.deepEqual(main.item(), thread('another'))
  assert.deepEqual(side.item(), file('Notes/plan.md'))
})
test('opening the same item in main keeps the side mounted', () => {
  const { panels, main, side } = fixture(), chosen = file('Notes/plan.md')
  panels.openSide(chosen)
  assert.deepEqual(side.item(), chosen); assert.deepEqual(main.item(), thread('main'))
  panels.openMain(chosen)
  assert.deepEqual(main.item(), chosen); assert.deepEqual(side.item(), chosen); assert.equal(panels.visible(), true)
})
test('opening the main item in an occupied or empty side changes only side', () => {
  const { panels, main, side } = fixture()
  panels.openSide(file('Notes/plan.md')); panels.openSide(thread('main'))
  assert.deepEqual(main.item(), thread('main')); assert.deepEqual(side.item(), thread('main'))
  panels.close(); panels.openSide(main.item())
  assert.deepEqual(main.item(), thread('main')); assert.deepEqual(side.item(), thread('main'))
})
test('promote and swap preserve at most two different items', () => {
  const { panels, main, side } = fixture()
  panels.openSide(thread('other')); panels.swap()
  assert.deepEqual(main.item(), thread('other')); assert.deepEqual(side.item(), thread('main'))
  assert.notEqual(itemKey(main.item()), itemKey(side.item()))
  panels.promote(); assert.deepEqual(main.item(), thread('main')); assert.equal(side.item(), null)
})
test('a thread still being created cannot be swapped into a nonexistent side record', () => {
  const { panels, main, side } = fixture()
  panels.openSide(thread('other')); main.pending = () => true
  assert.equal(panels.swap(), false); assert.equal(panels.openSide(main.item()), false)
  assert.deepEqual(main.item(), thread('main')); assert.deepEqual(side.item(), thread('other'))
})
test('below 1180 there is no side operation; a held side goes and comes back without changing main', () => {
  const { panels, main, side, width } = fixture()
  panels.openSide(thread('other')); width(1179)
  assert.equal(panels.available(), false); assert.equal(panels.visible(), false)
  assert.equal(panels.openSide(thread('unwanted')), false)
  assert.deepEqual(main.item(), thread('main')); assert.deepEqual(side.item(), thread('other'))
  width(1180); assert.equal(panels.visible(), true); assert.deepEqual(side.item(), thread('other'))
})
test('the sidebar tucks below 1700, explicit Show wins, and automatic tuck ends on close', () => {
  const { panels, width } = fixture()
  panels.openSide(thread('other')); assert.equal(panels.tucked(), true)
  width(1700); assert.equal(panels.tucked(), false)
  width(1699); assert.equal(panels.tucked(), true)
  panels.showSidebar(); assert.equal(panels.tucked(), false)
  panels.close(); assert.equal(panels.tucked(), false)
  panels.openSide(thread('other')); assert.equal(panels.tucked(), true)
  panels.close(); assert.equal(panels.tucked(), false)
})
test('reload restores side and split using an address descriptor without file capabilities', () => {
  const f = fixture()
  f.panels.openSide({ ...file('Notes/plan.md'), row: { revision: 'stale', capabilities: { write: true } } }); f.panels.split(61)
  const saved = readPanels(f.storage)
  assert.deepEqual(saved.side, file('Notes/plan.md'))
  assert.equal(saved.split, 61)
  const restored = createPanels({ ...f, width: () => 1440, changed() {} })
  f.side.clear(); restored.restore()
  assert.deepEqual(f.side.item(), file('Notes/plan.md')); assert.equal(restored.st.split, 61)
  restored.split(1); assert.equal(restored.st.split, 32)
  restored.split(99); assert.equal(restored.st.split, 68)
})
test('core rail and tab commands use the same place selection', () => {
  for (const wide of [false, true]) {
    const registry = createCoreRegistry(), opened = []
    const scope = registry.scope({ id: '@core' })
    registerPage({ ...scope, ui: { host: { registry, state: { wide }, openPlace: id => opened.push(id) } } })
    for (const id of ['chats', 'files', 'apps']) {
      scope.commands.run(`core.${id}`)
      scope.commands.run('section.open', { id })
    }
    assert.deepEqual(opened, ['chats', 'chats', 'files', 'files', 'apps', 'apps'])
    scope.dispose()
  }
})
test('chat.draft opens an unsent new thread with an optional agent', () => {
  const registry = createCoreRegistry(), created = []
  const scope = registry.scope({ id: '@core' })
  registerPage({ ...scope, ui: { host: { registry, state: { wide: true }, threads: { create: (persona, opts) => created.push([persona, opts]) } } } })
  scope.commands.run('chat.draft', { text: '> Card context\n\n' })
  scope.commands.run('chat.draft', { agent: null, text: 'Another draft' })
  scope.commands.run('chat.draft', { agent: '  ', text: 'Blank agent falls back to none' })
  scope.commands.run('chat.draft', { agent: 'scout', text: 'Ask Scout' })
  assert.deepEqual(created, [
    [null, { draft: '> Card context\n\n' }],
    [null, { draft: 'Another draft' }],
    [null, { draft: 'Blank agent falls back to none' }],
    ['scout', { draft: 'Ask Scout' }],
  ])
  assert.throws(() => scope.commands.run('chat.draft', { text: '   ' }), /4,000/)
  assert.throws(() => scope.commands.run('chat.draft', { agent: 42, text: 'Hi' }), /4,000/)
  assert.throws(() => scope.commands.run('chat.draft', { text: 'x'.repeat(4001) }), /4,000/)
  scope.dispose()
})
test('a browser refusing device storage still opens a usable panel', () => {
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('Storage is blocked') } })
  try {
    assert.equal(readPanels().side, null)
    const f = fixture(), panels = createPanels({ main: f.main, side: f.side, changed() {}, width: () => 1440 })
    assert.equal(panels.openSide(thread('other')), true)
    assert.deepEqual(f.side.item(), thread('other'))
  } finally { if (previous) Object.defineProperty(globalThis, 'localStorage', previous); else delete globalThis.localStorage }
})
test('an unsaved edit holds the navigation and its original panel until its guard proceeds', () => {
  const { panels, main, side } = fixture()
  panels.openSide(file('Notes/plan.md'))
  let retry
  main.guard = go => { retry = go; return false }
  assert.equal(panels.openMain(file('Notes/plan.md')), false)
  assert.deepEqual(main.item(), thread('main')); assert.deepEqual(side.item(), file('Notes/plan.md'))
  main.guard = () => true; retry()
  assert.deepEqual(main.item(), file('Notes/plan.md')); assert.deepEqual(side.item(), file('Notes/plan.md'))
})
test('moving a thread carries unsaved text, attachments and its reading anchor without old prose callbacks', t => {
  installDom()
  const field = { value: 'A draft to keep' }, attachment = { path: 'attachments/note.md', name: 'note.md' }
  const source = createThreads({ api: async () => ({}), redraw() {}, agents: () => [], dom: { querySelector: () => null },
    compose: { field: () => field, files: () => [attachment], leave() {} } })
  t.after(() => source.pause())
  source.st.wide = true
  source.st.open = { thread: { id: 'moving', members: [] }, messages: [{ id: 'reply', author: 'agent', text: 'Kept prose', steps: { local: 'old view' } }],
    readingPosition: { id: 'reply', offset: 73 }, atEnd: false, has_more: true, openingUnread: 0, replyTo: 'reply' }
  let reading
  const destination = { st: { drafts: new Map() }, receiveVisit: (id, visit) => { assert.equal(id, 'moving'); reading = visit } }
  source.transferTo(destination, 'moving'); source.close({ navigate: false })
  assert.deepEqual(destination.st.drafts.get('moving'), { text: 'A draft to keep', attachments: [attachment], replyTo: 'reply' })
  assert.deepEqual(reading.anchor, { id: 'reply', offset: 73 }); assert.equal(reading.atEnd, false)
  assert.deepEqual(reading.messages, [{ id: 'reply', author: 'agent', text: 'Kept prose' }])
  assert.equal(Object.hasOwn(reading, 'proseCache'), false)
  assert.equal(source.dirty(), false, 'the vacated view must not retain an unsaved copy')
})
test('desktop Show sidebar lives in the rail with its own key and keeps pane/rail DOM identity across toggles', () => {
  installDom()
  const registry = createCoreRegistry(), core = registry.scope({ id: '@core' })
  core.places.rail.section.add({ id: 'chats', title: 'Chats', icon: 'chat', list: ({ collapse }) => h('div', { class: 'list-head' }, collapse) })
  core.places.panel.item.add({ id: 'note', render: ({ item }) => h('div', { class: 'pane-body', key: `note:${item.id}` }, item.id) })
  const f = fixture()
  f.panels.openSide(thread('side-thread'))
  assert.equal(f.panels.tucked(), true)
  const store = { sidebarHidden: false }
  const host = {
    registry,
    panelId: 'main',
    panels: f.panels,
    store,
    state: { navigator: 'chats', sheet: null, collapsed: true, mainItem: { kind: 'note', id: 'one' } },
    commands: { run() {} },
    openSheet() {},
    goActivity() {},
    schedule() {},
    backButton: () => null,
    workspaceHistory: { state: { front: 'list' } },
    files: { st: {} },
    threads: { st: {} },
  }
  const layout = mountLayout(host)
  const root = document.createElement('div')
  const walk = (node, fn) => { if (!node) return; fn(node); for (const child of node.childNodes ?? []) walk(child, fn) }
  const byClass = (node, cls) => { const out = []; walk(node, n => { if ((n.className ?? '').split(' ').includes(cls)) out.push(n) }); return out }

  const draw = () => morph(root, layout.desk(h('section', { class: 'pane side-pane', key: 'side-pane' }, 'Side')))
  draw()
  const rail = byClass(root, 'rail')[0]
  const foot = byClass(root, 'rail-foot')[0]
  const main = byClass(root, 'pane')[0]
  const side = byClass(root, 'side-pane')[0]
  const body = byClass(main, 'pane-body')[0]
  assert.equal(byClass(main, 'showbar').length, 0, 'main pane header must not hold Show sidebar')
  const show = byClass(rail, 'showbar')[0]
  assert.ok(show, 'rail holds Show sidebar when collapsed')
  assert.equal(show.__key, 'show-sidebar')
  assert.equal(show.getAttribute('title'), 'Show sidebar')
  assert.equal(show.getAttribute('aria-label'), 'Show sidebar')
  assert.equal(byClass(foot, 'showbar').length, 0, 'Show sidebar stays outside .rail-foot')

  // Clicking Show sidebar overrides automatic tuck and keeps all sibling DOM nodes in place.
  show.fire('click')
  assert.equal(host.state.collapsed, false)
  assert.equal(store.sidebarHidden, false)
  assert.equal(f.panels.tucked(), false)
  draw()
  assert.equal(byClass(rail, 'showbar').length, 0)
  assert.equal(byClass(root, 'rail')[0], rail)
  assert.equal(byClass(root, 'rail-foot')[0], foot)
  assert.equal(byClass(root, 'pane')[0], main)
  assert.equal(byClass(root, 'side-pane')[0], side)
  assert.equal(byClass(main, 'pane-body')[0], body)

  // Hiding again from the list column restores the rail button without disturbing panes or rail-foot.
  layout.setCollapsed(true)
  draw()
  assert.equal(byClass(rail, 'showbar').length, 1)
  assert.equal(byClass(main, 'showbar').length, 0)
  assert.equal(byClass(root, 'rail-foot')[0], foot)
  assert.equal(byClass(root, 'pane')[0], main)
  assert.equal(byClass(root, 'side-pane')[0], side)
  assert.equal(byClass(main, 'pane-body')[0], body)
  core.dispose()
})
test('two live threads keep their streams, composers, width rules and reload state in Chromium', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 240000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/panels-browser.mjs'], { timeout: 230000, maxBuffer: 1024 * 1024 })
  assert.equal(JSON.parse(stdout).result, 'passed'); t.diagnostic('Chromium panel interaction and theme matrix passed')
})
test('Latte paint follows panel interaction across threads, files and embedded apps', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 120000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/panel-focus-browser.mjs'], { timeout: 110000, maxBuffer: 1024 * 1024 })
  assert.match(stdout, /PASS 1440 light/); assert.match(stdout, /PASS 1440 dark/)
  t.diagnostic(stdout.trim())
})

test('chat file links and HTML preview actions work on phone and desktop in Chromium', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 90000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/chat-file-links-browser.mjs'], { timeout: 80000 })
  assert.deepEqual(stdout.trim().split('\n'), ['390 light passed', '390 dark passed', '1440 light passed', '1440 dark passed'])
  t.diagnostic(stdout.trim())
})

test('file links and file headers behave consistently across Files main, side panel, chat and editor in Chromium', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 120000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/files-links-headers-browser.mjs'], { timeout: 110000 })
  assert.deepEqual(stdout.trim().split('\n'), ['390 light passed', '390 dark passed', '1440 light passed', '1440 dark passed'])
  t.diagnostic(stdout.trim())
})

test('browser Back stops at the tab boundary and preserves reading positions and the save guard', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 120000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/panel-history-browser.mjs'], { timeout: 110000 })
  assert.match(stdout, /390 dark passed/)
  t.diagnostic(stdout.trim())
})

test('one navigation model covers Places, links, overlays, deep links and reloads in Chromium', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 120000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/navigation-model-browser.mjs'], { timeout: 110000 })
  assert.deepEqual(stdout.trim().split('\n'), ['1440 light passed', '1440 dark passed', '390 light passed', '390 dark passed'])
  t.diagnostic(stdout.trim())
})

test('open apps keep one header row, share menu dismissal and return to the opening panel in Chromium', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 90000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/app-viewer-browser.mjs'], { timeout: 80000 })
  assert.deepEqual(stdout.trim().split('\n'), ['390 light passed', '390 dark passed', '1440 light passed', '1440 dark passed'])
  t.diagnostic(stdout.trim())
})

test('desktop Show sidebar lives in the left rail across 1180/1440/1920 without remounting main panes in Chromium', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 120000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/sidebar-rail-browser.mjs'], { timeout: 110000 })
  assert.match(stdout, /PASS 1180 light/)
  assert.match(stdout, /PASS 1440 dark/)
  assert.match(stdout, /PASS 1920 dark/)
  assert.match(stdout, /PASS 390 dark/)
  t.diagnostic(stdout.trim())
})
