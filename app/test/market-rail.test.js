import test from 'node:test'
import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { createCoreRegistry } from '../public/core-registrations.js'
import { registerPage } from '../public/page/registrations.js'
import { mount as mountLayout } from '../public/page/layout.js'
import { h, icon } from '../public/ui.js'

function makeRailHarness() {
  installDom()
  const registry = createCoreRegistry()
  const core = registry.scope({ id: '@core' })
  const calls = []
  const host = {
    registry,
    state: { navigator: 'chats', sheet: null, collapsed: false, mainItem: null },
    commands: { run(id, ctx) { calls.push(['command', id, ctx]) } },
    openPlace(id) { calls.push(['place', id]) },
    openSheet(sheet) { host.state.sheet = sheet; calls.push(['openSheet', sheet]) },
    closeSheet(opts) { host.state.sheet = null; calls.push(['closeSheet', opts]) },
    openMarket(opts) { host.state.sheet = { kind: 'market', view: 'front', back: opts?.back ?? null }; calls.push(['openMarket', opts]) },
    openMarketInstall(id) { calls.push(['openMarketInstall', id]) },
    openLinkInstall(opts) { calls.push(['openLinkInstall', opts]) },
    goActivity() { calls.push(['goActivity']) },
    goSettings(page) { calls.push(['goSettings', page]) },
    schedule() {},
    store: {},
    workspaceHistory: { state: { front: 'list' }, front() {} },
    files: { st: { roots: { loaded: true }, root: null } },
    threads: { st: { archived: false }, view: () => null, list: () => null, load() {}, create() {} },
    apps: { st: { loading: false }, view: () => null, load() {} },
    panels: { visible: () => false, st: {}, focused: () => 'main', openMain() {}, openSide() {} },
    running: { toastNodes: () => [] },
    activity: { dialogNodes: () => [] },
    profileActivity: { dialogNodes: () => [] },
    engineerActivity: { dialogNodes: () => [] },
    marketSync() {},
    marketInstallNodes: () => [],
    sheetNodes: () => [],
    editorNodes: () => [],
    profileScreen: () => null,
    profilePane: () => null,
    filesScreen: () => null,
    filesList: () => null,
    filesPane: () => null,
    appsScreen: () => null,
    filePanelView: () => null,
    directoryView: () => null,
  }
  registerPage({ ...core, ui: { host } })
  const layout = mountLayout(host)
  return { registry, core, host, layout, calls }
}

test('Market registers as a desktop rail action below the three places and never enters the phone nav', () => {
  const { registry, core, host, layout, calls } = makeRailHarness()
  try {
    assert.deepEqual(
      registry.entries('rail.section').filter(e => !e.component && !e.hidden).map(e => e.id),
      ['chats', 'files', 'apps'],
      'Market is not a fourth primary rail.section',
    )
    const actionEntries = registry.entries('rail.action')
    assert.equal(actionEntries.length, 1)
    assert.equal(actionEntries[0].id, 'market')
    assert.equal(actionEntries[0].title, 'Market')
    assert.equal(actionEntries[0].icon, 'spark')

    // Desktop rail: tabs, separator, Market action, and foot (Activity + Settings).
    let rail = layout.rail()
    assert.deepEqual(all(find(rail, 'rail-tabs'), 'railtab').map(text), ['Chats', 'Files', 'Apps'])
    assert.equal(all(rail, 'rail-sep').length, 1)
    const actions = all(find(rail, 'rail-actions'), 'railaction')
    assert.equal(actions.length, 1)
    assert.equal(text(actions[0]), 'Market')
    assert.equal(actions[0].getAttribute('data-rail-action'), 'market')
    assert.equal(actions[0].getAttribute('aria-label'), 'Market')
    assert.equal(actions[0].getAttribute('aria-expanded'), 'false')
    assert.deepEqual(all(find(rail, 'rail-foot'), 'railround').map(n => n.getAttribute('title')), ['Activity', 'Settings'])

    // Clicking Market opens it directly (back: null, not via Settings) and marks it expanded.
    actions[0].fire('click')
    assert.deepEqual(calls.at(-1), ['openMarket', { back: null }])
    rail = layout.rail()
    const activeMarket = all(find(rail, 'rail-actions'), 'railaction')[0]
    assert.equal(activeMarket.getAttribute('aria-expanded'), 'true')
    assert.ok(activeMarket.className.split(' ').includes('on'))

    // Clicking Market again closes it cleanly.
    activeMarket.fire('click')
    assert.deepEqual(calls.at(-1), ['closeSheet', { animate: true }])

    // Collapsed sidebar keeps Market above Show sidebar and the rail foot.
    host.state.collapsed = true
    rail = layout.rail()
    const childClasses = [...rail.childNodes].map(n => n.className)
    assert.ok(childClasses.indexOf('rail-tabs') < childClasses.indexOf('rail-sep'))
    assert.ok(childClasses.indexOf('rail-sep') < childClasses.indexOf('rail-actions'))
    assert.ok(childClasses.indexOf('rail-actions') < childClasses.findIndex(c => c.includes('showbar')))
    assert.ok(childClasses.findIndex(c => c.includes('showbar')) < childClasses.indexOf('rail-foot'))

    // Phone bottom nav stays untouched: only Chats, Files, Apps and Settings.
    const nav = layout.nav()
    assert.deepEqual(all(find(nav, 'navpill'), 'navbtn').map(text), ['Chats', 'Files', 'Apps'])
    assert.equal(all(nav, 'railaction').length, 0)
    assert.equal(all(nav, 'settings-utility').length, 1)
  } finally {
    core.dispose()
  }
})

test('a top-bar core.rail theme override receives the Market rail.action entry automatically', () => {
  const { registry, core, host, layout, calls } = makeRailHarness()
  const theme = registry.scope({ id: 'top-bar-theme' })
  try {
    theme.places.rail.section.add({
      id: 'topbar',
      component: 'core.rail',
      render: () => {
        const tabs = registry.entries('rail.section').filter(e => !e.component && !e.hidden)
        const actions = registry.entries('rail.action', { wide: true, host }).filter(e => !e.component && !e.hidden)
        return h(
          'header',
          { class: 'topbar-rail' },
          h('nav', { class: 'topbar-tabs' }, ...tabs.map(t => h('button', { type: 'button', text: t.title }))),
          h('div', { class: 'topbar-actions' }, ...actions.map(a => h(
            'button',
            {
              type: 'button',
              class: 'topbar-action',
              'data-rail-action': a.id,
              'aria-expanded': String(Boolean(a.active?.())),
              onclick: () => a.onclick?.(),
            },
            (icon[a.icon] ?? icon.apps)(18),
            h('span', { text: a.title }),
          ))),
        )
      },
    })
    const topbar = layout.rail()
    assert.equal(topbar.className, 'topbar-rail')
    assert.deepEqual(all(find(topbar, 'topbar-tabs'), 'button').map(text), [])
    assert.deepEqual([...find(topbar, 'topbar-tabs').childNodes].map(text), ['Chats', 'Files', 'Apps'])
    const market = find(topbar, 'topbar-action')
    assert.ok(market, 'top-bar theme receives Market from rail.action')
    assert.equal(market.getAttribute('data-rail-action'), 'market')
    assert.equal(text(market), 'Market')
    market.fire('click')
    assert.deepEqual(calls.at(-1), ['openMarket', { back: null }])
  } finally {
    theme.dispose()
    core.dispose()
  }
})

test('desktop Market rail entry and phone Market flow hold in Chromium', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 120000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/journey-market-browser.mjs'], { timeout: 110000, maxBuffer: 1024 * 1024 })
  assert.match(stdout, /PASS journey-market/)
  t.diagnostic(stdout.trim())
})
