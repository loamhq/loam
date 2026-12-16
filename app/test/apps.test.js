import test from 'node:test'
import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { h, morph } from '../public/ui.js'
import { createApps, appURL, pluginAppRoot, findAppByURL, sameAppURL, missingAppMessage, canFrame, readApps, appLetter, appInstallURL, pluginAliasURL, withInstallFlag, appWebInstallParams, canUseWebInstall } from '../public/apps.js'
import { fakeBroker, appAgainst, closing, TOKEN } from './harness.js'

export const catalog = { sources: ['yours'], apps: [
  { name: 'Garden', url: 'https://garden.example.com/', also_at: [], owner: 'sprout', source: 'yours', kind: 'site', access: 'private', frame: true, expires: '2026-11-25', shared_until: null, serves: 'static', created: '2026-11-01' },
  { name: 'Journal', url: 'https://journal.example.org/', also_at: ['https://www.journal.example.org/'], owner: 'owner', source: 'yours', kind: 'project', project: 'journal', access: 'public', frame: false, expires: null, shared_until: null, serves: 'container', created: '2026-11-02' },
] }
function setup({ wide = true, api = async () => catalog, copy = async () => true, isCurrent = () => true } = {}) {
  installDom()
  const opened = [], copied = [], started = []
  const apps = createApps({ api, redraw() {}, wide: () => wide, isCurrent, avatar: id => h('span', { class: 'app-owner', text: id }),
    agentName: id => id === 'owner' ? 'you' : 'Sprout', newThread: () => started.push(true),
    openBrowser: url => opened.push(url), copy: async url => { copied.push(url); return copy(url) } })
  return { apps, opened, copied, started }
}
test('Apps relay preserves the catalog, bearer and host errors; it permits GET only', async t => {
  const routes = { 'GET /v1/apps': (req, res) => res.end(JSON.stringify(catalog)) }
  const broker = await fakeBroker(routes), app = await appAgainst(broker)
  t.after(closing(app, broker))
  const response = await fetch(app.url + '/api/apps?ignored=1')
  assert.deepEqual(await response.json(), catalog)
  assert.match(response.headers.get('cache-control'), /no-store/)
  assert.equal(broker.seen[0].auth, `Bearer ${TOKEN}`)
  assert.equal(broker.seen[0].search, '')
  assert.equal((await fetch(app.url + '/api/apps', { method: 'POST' })).status, 404)
  for (const status of [405, 503]) {
    routes['GET /v1/apps'] = (req, res) => { res.writeHead(status); res.end('{"error":"Apps unavailable."}') }
    const failed = await fetch(app.url + '/api/apps')
    assert.equal(failed.status, status); assert.equal((await failed.json()).error, 'Apps unavailable.')
  }
  const policy = (await fetch(app.url)).headers.get('content-security-policy')
  assert.match(policy, /frame-src 'self' blob: https:\/\/\*\.example\.com http: https:;/)
  assert.doesNotMatch(policy, /unsafe-inline|unsafe-eval/)
})
test('catalog rows use two quiet lines and distinct app tiles; one group needs no heading', async () => {
  const { apps } = setup(); await apps.load()
  const view = apps.view({ list: true })
  assert.deepEqual(all(view, 'apps-group').map(node => node.getAttribute('aria-label')), ['Yours'])
  assert.equal(all(view, 'apps-row').length, 2)
  assert.match(text(all(view, 'apps-secondary')[0]), /Sprout · Private/)
  assert.match(text(all(view, 'apps-secondary')[1]), /you · Public/)
  assert.equal(all(view, 'kicker').length, 0)
  assert.equal(all(view, 'apps-icon').length, 2)
  assert.equal(all(view, 'apps-owner').length, 2)
  assert.deepEqual(all(view, 'apps-monogram').map(text), ['G', 'J'])
  assert.doesNotMatch(text(view), /garden.example.com|journal.example.org/)
  apps.st.apps.push({ ...catalog.apps[0], name: 'Installed app', source: 'installed', url: 'https://installed.example.com/' })
  assert.equal(all(apps.view({ list: true }), 'apps-group').length, 2)
  assert.equal(all(apps.view({ list: true }), 'kicker').length, 2)
})
test('only near expiry is on a row; details retain the full address, access, date and copy', async () => {
  const { apps, copied } = setup({ wide: false })
  await apps.load()
  apps.st.apps[0] = { ...catalog.apps[0], expires: new Date(Date.now() + 3 * 864e5).toISOString() }
  apps.st.apps[1] = { ...catalog.apps[1], expires: new Date(Date.now() + 30 * 864e5).toISOString() }
  let view = apps.view()
  assert.equal(all(view, 'apps-expiry').length, 1)
  assert.equal(text(all(view, 'apps-expiry')[0]), '3d left')
  all(view, 'apps-details-button')[1].fire('click')
  view = apps.view()
  assert.match(text(all(view, 'apps-details')[0]), /youPublicjournal.example.orgEnds.*Open in browserCopy link/)
  all(view, 'pillbtn').find(node => text(node) === 'Copy link').fire('click')
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(copied, [catalog.apps[1].url]); assert.match(text(apps.view()), /Copied/)
})
test('the client loads only verified same-origin media and falls back without probing another path', async () => {
  const src = '/api/apps/media/image?url=garden&kind=preview&v=one', calls = []
  const { apps } = setup({ api: async (method, path) => { calls.push(path); return path === '/apps/media' ? { apps: [{ url: catalog.apps[0].url, preview: src, icon: 'https://remote.example.org/favicon.svg', pending: false }] } : catalog } })
  await apps.load()
  let view = apps.view({ list: true })
  assert.equal(all(view, 'apps-preview-image')[0].getAttribute('src'), src)
  assert.equal(all(view, 'apps-site-icon').length, 0)
  all(view, 'apps-preview-image')[0].fire('error')
  view = apps.view({ list: true })
  assert.equal(all(view, 'apps-preview-image').length, 0)
  assert.equal(text(all(view, 'apps-monogram')[0]), 'G')
  assert.deepEqual(calls, ['/apps', '/apps/media'])
})
test('fallback letters use the distinguishing part of a family name', () => {
  const names = ['Atlas', 'Atlas-bench', 'Atlas demo', 'Atlas_design', 'Atlas.maps'].map((name, i) => ({ name, url: `https://app-${i}.example.org` }))
  assert.deepEqual(names.map(app => appLetter(app, names)), ['A', 'B', 'D', 'S', 'M'])
})
test('the app viewer names its iframe and offers browser and copy actions in the shared menu', async () => {
  const { apps, opened, copied } = setup(); await apps.load()
  apps.open(catalog.apps[0])
  const view = apps.view(), frame = all(view, 'apps-embed')[0]
  assert.ok(frame); assert.equal(frame.getAttribute('title'), 'Garden')
  assert.equal(text(all(view, 'apps-frame-name')[0]), 'Garden')
  assert.equal(frame.getAttribute('src'), catalog.apps[0].url)
  const toolbar = find(view, 'apps-toolbar')
  assert.deepEqual(all(toolbar, 'iconbtn').map(node => node.getAttribute('aria-label')), ['Back', 'App actions'])
  assert.doesNotMatch(text(view), /Open in browser|Copy link/)
  all(toolbar, 'iconbtn')[1].fire('click')
  const menu = find(apps.view(), 'apps-actions-menu')
  assert.equal(menu.getAttribute('data-menu-anchor'), '#app-actions-main')
  assert.deepEqual(all(menu, 'setrow').map(text), ['Refresh', 'Open in browser', 'Copy link'])
  assert.match(text(menu), /RefreshOpen in browserCopy link/)
  all(menu, 'setrow').find(node => text(node) === 'Copy link').fire('click')
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(copied, [catalog.apps[0].url]); assert.match(text(apps.view()), /Copied/)
  menu.fire('menudismiss')
  assert.equal(find(apps.view(), 'apps-actions-menu'), null)
  apps.open(catalog.apps[1]); assert.deepEqual(opened, [catalog.apps[1].url])
})
test('a route uses the path while the catalog resolves and for a missing display name', () => {
  const { apps } = setup({ wide: false }), url = '/x/example/'
  assert.equal(text(find(apps.view({ url }), 'apps-frame-name')), url)
  assert.match(text(apps.view({ url })), /Opening app…/)
  apps.open({ name: '', url, kind: 'plugin', on: true, state: 'running' }, null, { routed: true })
  assert.equal(find(apps.view({ url }), 'apps-embed').getAttribute('title'), url)
})
test('desktop list stays available beside the chosen app; the empty main never repeats the catalog', async () => {
  const { apps } = setup(); await apps.load()
  assert.match(text(apps.view()), /Pick an app/)
  assert.equal(all(apps.view(), 'apps-row').length, 0)
  apps.open(catalog.apps[0])
  const list = apps.view({ list: true }), rows = all(list, 'apps-row')
  assert.equal(rows.length, 2)
  assert.equal(rows[0].getAttribute('aria-current'), 'page')
  assert.equal(rows[1].getAttribute('aria-current'), null)
  assert.equal(all(list, 'apps-embed').length, 0)
  assert.equal(all(apps.view(), 'apps-embed').length, 1)
})
test('all phone rows open in a separate browser and copy failures remain visible', async () => {
  const { apps, opened } = setup({ wide: false }); await apps.load()
  for (const app of catalog.apps) apps.open(app)
  assert.deepEqual(opened, catalog.apps.map(app => app.url)); assert.equal(all(apps.view(), 'apps-embed').length, 0)
  const failed = setup({ copy: async () => { throw new Error('clipboard denied') } })
  failed.apps.open(catalog.apps[0]); all(find(failed.apps.view(), 'apps-toolbar'), 'iconbtn')[1].fire('click')
  await failed.apps.copyLink()
  assert.match(text(failed.apps.view()), /link could not be copied/)
})
test('an app list beside another main document does not mark its earlier app as current', async () => {
  let current = true
  const { apps } = setup({ isCurrent: () => current }); await apps.load()
  apps.open(catalog.apps[0])
  assert.equal(all(apps.view({ list: true }), 'apps-row')[0].getAttribute('aria-current'), 'page')
  current = false
  assert.equal(all(apps.view({ list: true }), 'apps-row')[0].getAttribute('aria-current'), null)
})
test('empty catalog starts a thread; unavailable and malformed catalogs offer retry', async () => {
  const f = setup({ api: async () => ({ apps: [], sources: ['yours'] }) }); await f.apps.load()
  const view = f.apps.view({ list: true }); assert.match(text(view), /No apps yetAn agent can build an app for you/)
  all(view, 'pillbtn').find(node => text(node) === 'Build an app').fire('click'); assert.equal(f.started.length, 1)
  for (const status of [404, 405]) {
    const f = setup({ api: async () => { throw Object.assign(new Error('no route'), { status }) } }); await f.apps.load()
    assert.match(text(f.apps.view({ list: true })), /Apps are not available from this host yet.*Try again/)
    assert.equal(find(f.apps.view({ list: true }), 'apps-empty'), null)
  }
  assert.throws(() => readApps([]), /could not be read/)
})
test('only safe URL protocols open; framing is limited to the CSP’s allowed origins', () => {
  for (const url of ['javascript:alert(1)', 'data:text/html,hi', 'https://user:password@example.org', '/relative', 'broken']) assert.equal(appURL(url), null)
  assert.equal(canFrame(catalog.apps[0]), true)
  for (const url of ['https://example.com.evil.org', 'https://example.com', 'http://garden.example.com', 'https://garden.example.com:8080', 'https://unrelated.example.org']) assert.equal(canFrame({ frame: true, url }), false)
})

test('a plugin supplies its own picture and opens in the phone workspace', async () => {
  installDom()
  const { createCoreRegistry } = await import('../public/core-registrations.js')
  const registry = createCoreRegistry(), calls = [], selected = []
  const paint = id => registry.scope({ id }).places['apps.icon'].add({ id: 'picture', render: () => h('span', { text: id }) })
  paint('other'); paint('journal')
  const app = { name: 'Journal', kind: 'plugin', source: 'yours', plugin: 'journal', on: true, state: 'running', url: '/x/journal/' }
  const list = createApps({ registry, api: async (method, path, body) => {
    calls.push([method, path, body]); return { apps: [app], sources: ['yours'] }
  }, wide: () => false, redraw() {}, avatar() {}, agentName() {}, navigate: item => selected.push(item) })
  await list.load()
  assert.equal(text(all(list.view({ list: true }), 'apps-icon')[0]), 'journal')
  list.open(app)
  assert.deepEqual(selected, [{ kind: 'app', app }])
  assert.deepEqual(calls.at(-1), ['POST', '/apps/open', { url: app.url }])
})

test('Refresh reloads same-origin iframes in place, remounts blank/errored/cross-origin frames cleanly, and isolates panels', async () => {
  const doc = installDom()
  const prevLocation = globalThis.location
  globalThis.location = { origin: 'https://app.example.com' }
  try {
    const plugin = { name: 'Notes', kind: 'plugin', source: 'installed', on: true, state: 'running', url: '/x/notes/' }
    const site = catalog.apps[0]
    const root = h('div'), framesById = new Map()
    doc.getElementById = id => framesById.get(id) ?? null
    const mount = (apps, target) => {
      morph(target, apps.view())
      const frame = find(target, 'apps-embed')
      if (frame?.getAttribute('id')) framesById.set(frame.getAttribute('id'), frame)
      return frame
    }

    // 1. Same-origin app on a sub-route reloads in place without remounting or leaving the menu open.
    const main = createApps({ api: async () => ({ sources: ['installed'], apps: [plugin] }), redraw: () => mount(main, root), wide: () => true,
      avatar: () => h('span'), agentName: id => id, newThread() {}, copy: async () => true, panel: 'main' })
    main.open(plugin, null, { routed: true })
    const firstFrame = mount(main, root)
    let reloads = 0
    firstFrame.contentWindow = { location: { href: 'https://app.example.com/x/notes/page/2?filter=open', reload() { reloads++ } } }
    all(find(root, 'apps-toolbar'), 'iconbtn').find(node => node.getAttribute('aria-label') === 'App actions').fire('click')
    const menu = find(root, 'apps-actions-menu')
    assert.deepEqual(all(menu, 'setrow').map(text), ['Refresh', 'Open in browser', 'Install as app', 'Copy link'])
    all(menu, 'setrow')[0].fire('click')
    assert.equal(find(root, 'apps-actions-menu'), null, 'Refresh closes the menu immediately')
    assert.equal(reloads, 1)
    assert.equal(find(root, 'apps-embed'), firstFrame, 'same-origin reload keeps the iframe node and sub-route')

    // 2. Blank same-origin iframe falls back cleanly to remounting with the app URL.
    firstFrame.contentWindow = { location: { href: 'about:blank', reload() { throw new Error('must not reload about:blank') } } }
    all(find(root, 'apps-toolbar'), 'iconbtn').find(node => node.getAttribute('aria-label') === 'App actions').fire('click')
    all(find(root, 'apps-actions-menu'), 'setrow')[0].fire('click')
    const remountedAfterBlank = find(root, 'apps-embed')
    assert.notEqual(remountedAfterBlank, firstFrame)
    assert.equal(remountedAfterBlank.getAttribute('src'), '/x/notes/')

    // 3. Same-origin iframe whose contentWindow.location throws SecurityError (e.g. browser error page) remounts without throwing.
    remountedAfterBlank.contentWindow = { get location() { throw new DOMException('Blocked', 'SecurityError') } }
    all(find(root, 'apps-toolbar'), 'iconbtn').find(node => node.getAttribute('aria-label') === 'App actions').fire('click')
    all(find(root, 'apps-actions-menu'), 'setrow')[0].fire('click')
    const remountedAfterError = find(root, 'apps-embed')
    assert.notEqual(remountedAfterError, remountedAfterBlank)
    assert.equal(remountedAfterError.getAttribute('src'), '/x/notes/')

    // 4. Cross-origin app remounts cleanly without touching contentWindow.location or throwing.
    main.open(site, null, { routed: true })
    const crossFrame = mount(main, root)
    let touched = false
    crossFrame.contentWindow = { get location() { touched = true; throw new DOMException('Blocked', 'SecurityError') } }
    all(find(root, 'apps-toolbar'), 'iconbtn').find(node => node.getAttribute('aria-label') === 'App actions').fire('click')
    all(find(root, 'apps-actions-menu'), 'setrow')[0].fire('click')
    assert.equal(touched, false)
    const crossRemounted = find(root, 'apps-embed')
    assert.notEqual(crossRemounted, crossFrame)
    assert.equal(crossRemounted.getAttribute('src'), site.url)

    // 5. Side-panel refresh reloads only the side iframe and leaves the main iframe alone.
    const sideRoot = h('div')
    const side = createApps({ api: async () => ({ sources: ['installed'], apps: [plugin] }), redraw: () => mount(side, sideRoot), wide: () => true,
      avatar: () => h('span'), agentName: id => id, newThread() {}, copy: async () => true, panel: 'side' })
    side.open(plugin, null, { routed: true })
    const sideFrame = mount(side, sideRoot)
    let sideReloads = 0
    sideFrame.contentWindow = { location: { href: 'https://app.example.com/x/notes/side', reload() { sideReloads++ } } }
    all(find(sideRoot, 'apps-toolbar'), 'iconbtn').find(node => node.getAttribute('aria-label') === 'App actions').fire('click')
    all(find(sideRoot, 'apps-actions-menu'), 'setrow')[0].fire('click')
    assert.equal(sideReloads, 1)
    assert.equal(find(root, 'apps-embed'), crossRemounted, 'main iframe stays untouched when side refreshes')
  } finally {
    if (prevLocation === undefined) delete globalThis.location
    else globalThis.location = prevLocation
  }
})

test('Refresh retries loading when the app viewer is in an error, loading, or unavailable plugin state', async () => {
  installDom()
  const url = '/x/waking/'
  let phase = 0
  const apps = createApps({
    api: async (method, path) => {
      if (path === '/apps/media') return { apps: [] }
      phase += 1
      if (phase === 1) throw Object.assign(new Error('Host waking'), { status: 503 })
      if (phase === 2) return { sources: ['installed'], apps: [{ name: 'Waking', kind: 'plugin', source: 'installed', on: true, state: 'starting', url }] }
      return { sources: ['installed'], apps: [{ name: 'Waking', kind: 'plugin', source: 'installed', on: true, state: 'running', url }] }
    },
    redraw() {}, wide: () => false, avatar: () => h('span'), agentName: id => id, newThread() {}, copy: async () => true,
  })
  await apps.load()
  // Error state with no resolved app still exposes App actions with Refresh.
  let view = apps.view({ embedded: true, url })
  assert.match(text(view), /Host waking/)
  all(find(view, 'apps-toolbar'), 'iconbtn').find(node => node.getAttribute('aria-label') === 'App actions').fire('click')
  let menu = find(apps.view({ embedded: true, url }), 'apps-actions-menu')
  assert.deepEqual(all(menu, 'setrow').map(text), ['Refresh'])
  all(menu, 'setrow')[0].fire('click')
  // Menu closed synchronously before the async catalog load finishes.
  assert.equal(find(apps.view({ embedded: true, url }), 'apps-actions-menu'), null)
  await new Promise(resolve => setImmediate(resolve))
  // Phase 2 returned state: starting (unavailable).
  view = apps.view({ embedded: true, url })
  assert.match(text(view), /Waking · Starting/)
  assert.equal(find(view, 'apps-embed'), null)
  // Refresh again once plugin finishes starting -> iframe mounts cleanly.
  all(find(view, 'apps-toolbar'), 'iconbtn').find(node => node.getAttribute('aria-label') === 'App actions').fire('click')
  menu = find(apps.view({ embedded: true, url }), 'apps-actions-menu')
  assert.deepEqual(all(menu, 'setrow').map(text), ['Refresh', 'Copy link'])
  all(menu, 'setrow')[0].fire('click')
  await new Promise(resolve => setImmediate(resolve))
  view = apps.view({ embedded: true, url })
  assert.equal(find(view, 'apps-embed')?.getAttribute('src'), url)
})

test('plugin app URLs preserve sub-paths, queries and hashes, normalize bare ids, and explain uninstalled apps plainly', async () => {
  assert.equal(appURL('/x/property-preview'), '/x/property-preview/')
  assert.equal(appURL('/x/property-preview?city=porto#top'), '/x/property-preview/?city=porto#top')
  assert.equal(appURL('/x/property-preview/listings/42?city=lisbon#results'), '/x/property-preview/listings/42?city=lisbon#results')
  assert.equal(appURL('/x/property-preview/../other'), null)
  assert.equal(appURL('/x/property-preview/./a'), null)
  assert.equal(appURL('/x/'), null)
  assert.equal(pluginAppRoot('/x/property-preview/listings/42?city=lisbon#results'), '/x/property-preview/')
  assert.equal(pluginAppRoot('/x/property-preview'), '/x/property-preview/')
  assert.equal(pluginAppRoot('https://garden.example.com/'), null)

  const plugin = { name: 'Property Search', kind: 'plugin', source: 'yours', on: true, state: 'asleep', url: '/x/property-preview/', frame: true }
  assert.equal(findAppByURL([plugin], '/x/property-preview/listings/42?city=lisbon#results'), plugin)
  assert.equal(findAppByURL([plugin], '/x/property-preview'), plugin)
  assert.equal(findAppByURL([plugin], '/x/not-installed/'), null)
  assert.equal(sameAppURL(plugin, '/x/property-preview/listings/42?city=lisbon#results'), true)
  assert.equal(sameAppURL(plugin, '/x/other/'), false)
  assert.equal(missingAppMessage('/x/not-installed/'), 'This app isn’t installed on this Loam.')
  assert.equal(missingAppMessage('https://garden.example.com/'), 'That app is no longer available.')

  installDom()
  const calls = []
  const apps = createApps({
    api: async (method, path, body) => {
      calls.push([method, path, body])
      if (path === '/apps/media') return { apps: [] }
      return { sources: ['yours'], apps: [plugin] }
    },
    redraw() {}, wide: () => true, avatar: () => h('span'), agentName: id => id, newThread() {}, copy: async () => true,
  })
  await apps.load()
  // Routed link open with recordOpen: true sends POST /apps/open with the catalog's canonical root URL.
  apps.open(plugin, null, { routed: true, recordOpen: true })
  assert.deepEqual(calls.at(-1), ['POST', '/apps/open', { url: '/x/property-preview/' }])
  // Viewing a sub-route renders the exact sub-route in the iframe and in App actions.
  const deepUrl = '/x/property-preview/listings/42?city=lisbon#results'
  const view = apps.view({ embedded: true, url: deepUrl })
  assert.equal(find(view, 'apps-embed')?.getAttribute('src'), deepUrl)
  assert.equal(text(find(view, 'apps-frame-name')), 'Property Search')
  // Uninstalled plugin URL shows plain message and plain header in the pane, without polluting the Apps list.
  apps.st.selected = null
  apps.st.frameError = missingAppMessage('/x/missing-app/')
  const missingView = apps.view({ embedded: true, url: '/x/missing-app/' })
  assert.equal(find(missingView, 'apps-embed'), null)
  assert.equal(text(find(missingView, 'apps-frame-name')), 'App not found')
  assert.match(text(missingView), /This app isn’t installed on this Loam\./)
  assert.match(text(missingView), /Settings › Plugins/)
  const listView = apps.view({ list: true })
  assert.equal(find(listView, 'apps-notice'), null)
  assert.doesNotMatch(text(listView), /Try again/)
  assert.match(text(listView), /Property Search/)
})

test('Install as app appears in menus for plugins and subdomain apps with manifests, marks plugin links with loam-install=1, and drops the old Chrome hint', async () => {
  installDom()
  const plugin = { name: 'Notes', kind: 'plugin', source: 'installed', plugin: 'notes', on: true, state: 'running', url: '/x/notes/', access: 'private' }
  const withManifest = { name: 'Board', kind: 'project', source: 'yours', owner: 'owner', url: 'https://board.example.com/', access: 'private', frame: false, serves: 'container' }
  const withoutManifest = { name: 'Landing', kind: 'site', source: 'yours', owner: 'sprout', url: 'https://landing.example.com/', access: 'public', frame: false, serves: 'container' }
  const apps = createApps({
    api: async (method, path) => {
      if (path === '/apps/media') {
        return {
          apps: [
            { url: withManifest.url, preview: null, icon: null, pending: false, manifest: true },
            { url: withoutManifest.url, preview: null, icon: null, pending: false, manifest: false },
          ],
        }
      }
      return { sources: ['yours', 'installed'], apps: [plugin, withManifest, withoutManifest] }
    },
    redraw() {}, wide: () => true, avatar: () => h('span'), agentName: id => id, newThread() {}, copy: async () => true,
  })
  await apps.load()

  // Plugin details popover shows Install as app linking to /x/notes/?loam-install=1 top-level in a new tab.
  let view = apps.view({ list: true })
  all(view, 'apps-details-button').find(btn => btn.getAttribute('data-app-details') === plugin.url).fire('click')
  view = apps.view({ list: true })
  const pluginInstall = all(find(view, 'apps-details'), 'pillbtn').find(node => text(node) === 'Install as app')
  assert.ok(pluginInstall, 'plugin details should offer Install as app')
  assert.equal(pluginInstall.getAttribute('href'), '/x/notes/?loam-install=1')
  assert.equal(pluginInstall.getAttribute('target'), '_blank')
  assert.equal(pluginInstall.getAttribute('rel'), 'noopener noreferrer')
  pluginInstall.fire('click')
  assert.doesNotMatch(text(apps.view({ list: true })), /Use Chrome’s menu › Install app/)

  // Subdomain app WITH manifest shows Install as app; subdomain app WITHOUT manifest omits it.
  all(apps.view({ list: true }), 'apps-details-button').find(btn => btn.getAttribute('data-app-details') === withManifest.url).fire('click')
  const subInstall = all(find(apps.view({ list: true }), 'apps-details'), 'pillbtn').find(node => text(node) === 'Install as app')
  assert.ok(subInstall, 'subdomain app with manifest should offer Install as app')
  assert.equal(subInstall.getAttribute('href'), withManifest.url)

  all(apps.view({ list: true }), 'apps-details-button').find(btn => btn.getAttribute('data-app-details') === withoutManifest.url).fire('click')
  const noSubInstall = all(find(apps.view({ list: true }), 'apps-details'), 'pillbtn').find(node => text(node) === 'Install as app')
  assert.equal(noSubInstall, undefined, 'subdomain app without manifest should omit Install as app')

  // Viewer App actions on a deep plugin sub-route still points Install as app to the root /x/notes/?loam-install=1.
  apps.open(plugin, null, { routed: true })
  const frame = apps.view({ embedded: true, url: '/x/notes/book/42' })
  all(find(frame, 'apps-toolbar'), 'iconbtn')[1].fire('click')
  const actions = find(apps.view({ embedded: true, url: '/x/notes/book/42' }), 'apps-actions-menu')
  const frameInstall = all(actions, 'setrow').find(node => text(node) === 'Install as app')
  assert.ok(frameInstall)
  assert.equal(frameInstall.getAttribute('href'), '/x/notes/?loam-install=1')
  assert.equal(frameInstall.getAttribute('target'), '_blank')
})

test('Install as app uses per-plugin alias origin when wildcard aliases are enabled and hides on Android without aliases', async t => {
  installDom()
  const plugin = { name: 'Notes', kind: 'plugin', source: 'installed', plugin: 'notes', on: true, state: 'running', url: '/x/notes/', access: 'private' }
  const longIdPlugin = { name: 'Long', kind: 'plugin', source: 'installed', plugin: 'a'.repeat(60), on: true, state: 'running', url: `/x/${'a'.repeat(60)}/`, access: 'private' }
  const subApp = { name: 'Board', kind: 'project', source: 'yours', owner: 'owner', url: 'https://board.example.test/', access: 'private', frame: false, serves: 'container' }

  const withAliases = { appsDomain: 'example.test', appAliases: true, appAliasPrefix: 'app-' }
  const withoutAliases = { appsDomain: 'example.test', appAliases: false, appAliasPrefix: 'app-' }

  // Wildcard aliases ON: desktop, plain Android Chrome, and installed Loam on Android all get the cross-origin alias URL.
  assert.equal(pluginAliasURL('notes', withAliases), 'https://app-notes.example.test/x/notes/')
  assert.equal(appInstallURL(plugin, withAliases, { android: false }), 'https://app-notes.example.test/x/notes/')
  assert.equal(appInstallURL(plugin, withAliases, { android: true }), 'https://app-notes.example.test/x/notes/')
  assert.equal(withInstallFlag('https://app-notes.example.test/x/notes/'), 'https://app-notes.example.test/x/notes/?loam-install=1')
  assert.equal(withInstallFlag('https://app-notes.example.test/x/notes/', { overlay: true }), 'https://app-notes.example.test/x/notes/?loam-install=overlay')

  // Wildcard aliases OFF: desktop still installs at /x/<id>/; Android hides the button for plugins while keeping subdomain apps.
  assert.equal(appInstallURL(plugin, withoutAliases, { android: false }), '/x/notes/')
  assert.equal(appInstallURL(plugin, withoutAliases, { android: true }), null)
  assert.equal(appInstallURL(subApp, withoutAliases, { android: true, media: { manifest: true } }), 'https://board.example.test/')

  // Plugin id >59 chars cannot form an RFC 1035 alias label under app-: desktop falls back to /x/<id>/, Android hides.
  assert.equal(pluginAliasURL(longIdPlugin.plugin, withAliases), null)
  assert.equal(appInstallURL(longIdPlugin, withAliases, { android: false }), longIdPlugin.url)
  assert.equal(appInstallURL(longIdPlugin, withAliases, { android: true }), null)

  // Web Install params resolve manifest URL and manifestId on the alias origin.
  assert.deepEqual(appWebInstallParams(plugin, withAliases), {
    manifest: 'https://app-notes.example.test/app-manifests/notes/manifest.webmanifest',
    manifestId: 'https://app-notes.example.test/x/notes/',
  })
  assert.deepEqual(appWebInstallParams(plugin, withoutAliases, { origin: 'https://loam.example.test' }), {
    manifest: 'https://loam.example.test/app-manifests/notes/manifest.webmanifest',
    manifestId: 'https://loam.example.test/x/notes/',
  })

  // Live Apps UI with aliases enabled points Install as app to https://app-notes.example.test/x/notes/?loam-install=1 while Open in browser keeps /x/notes/book/42.
  globalThis.LOAM_INSTALLATION = withAliases
  t.after(() => { delete globalThis.LOAM_INSTALLATION })
  const apps = createApps({
    api: async (_, p) => (p === '/apps/media' ? { apps: [] } : { sources: ['installed'], apps: [plugin] }),
    redraw() {}, wide: () => true, avatar: () => h('span'), agentName: id => id, newThread() {}, copy: async () => true,
  })
  await apps.load()
  apps.open(plugin, null, { routed: true })
  const frame = apps.view({ embedded: true, url: '/x/notes/book/42' })
  all(find(frame, 'apps-toolbar'), 'iconbtn')[1].fire('click')
  const actions = find(apps.view({ embedded: true, url: '/x/notes/book/42' }), 'apps-actions-menu')
  const openInBrowser = all(actions, 'setrow').find(node => text(node) === 'Open in browser')
  const installAsApp = all(actions, 'setrow').find(node => text(node) === 'Install as app')
  assert.equal(openInBrowser.getAttribute('href'), '/x/notes/book/42')
  assert.equal(installAsApp.getAttribute('href'), 'https://app-notes.example.test/x/notes/?loam-install=1')
  assert.equal(installAsApp.getAttribute('target'), '_blank')
  assert.equal(installAsApp.getAttribute('rel'), 'noopener noreferrer')
})

test('Desktop navigator.install installs the alias app in one click and falls back cleanly on rejection; Android standalone marks overlay', async t => {
  installDom()
  const plugin = { name: 'Garden', kind: 'plugin', source: 'installed', plugin: 'garden', on: true, state: 'running', url: '/x/garden/', access: 'private' }
  const withAliases = { appsDomain: 'example.test', appAliases: true, appAliasPrefix: 'app-' }
  globalThis.LOAM_INSTALLATION = withAliases
  const prevNavDesc = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  const prevWinDesc = Object.getOwnPropertyDescriptor(globalThis, 'window')
  const setNavigator = value => Object.defineProperty(globalThis, 'navigator', { value, configurable: true, writable: true })
  t.after(() => {
    delete globalThis.LOAM_INSTALLATION
    if (prevNavDesc) Object.defineProperty(globalThis, 'navigator', prevNavDesc)
    else delete globalThis.navigator
    if (prevWinDesc) Object.defineProperty(globalThis, 'window', prevWinDesc)
    else delete globalThis.window
  })

  // 1. Desktop navigator.install succeeds directly in one click with alias manifest & manifestId.
  const installCalls = []
  const opened = []
  setNavigator({
    userAgent: 'Mozilla/5.0 (X11; Linux x86_64) Chrome/158.0.0.0 Safari/537.36',
    install: async params => { installCalls.push(params); return {} },
  })
  assert.equal(canUseWebInstall(), true)
  const apps = createApps({
    api: async (_, p) => (p === '/apps/media' ? { apps: [] } : { sources: ['installed'], apps: [plugin] }),
    redraw() {}, wide: () => true, avatar: () => h('span'), agentName: id => id, newThread() {},
    openBrowser: url => { opened.push(url); return {} }, copy: async () => true,
  })
  await apps.load()
  all(apps.view({ list: true }), 'apps-details-button')[0].fire('click')
  const btn = all(find(apps.view({ list: true }), 'apps-details'), 'pillbtn').find(node => text(node) === 'Install as app')
  let prevented = false
  btn.fire('click', { button: 0, preventDefault() { prevented = true } })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(prevented, true)
  assert.deepEqual(installCalls, [{
    manifest: 'https://app-garden.example.test/app-manifests/garden/manifest.webmanifest',
    manifestId: 'https://app-garden.example.test/x/garden/',
  }])
  assert.deepEqual(opened, [])
  assert.match(text(apps.view({ list: true })), /Installed/)

  // 2. AbortError (user cancelled dialog) does NOT open the fallback link.
  setNavigator({
    userAgent: 'Mozilla/5.0 (X11; Linux x86_64) Chrome/158.0.0.0 Safari/537.36',
    install: async () => { throw new DOMException('Cancelled', 'AbortError') },
  })
  btn.fire('click', { button: 0, preventDefault() {} })
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(opened, [])

  // 3. DataError (e.g. cookieless manifest fetch redirected by login) falls back to opening the alias install URL.
  setNavigator({
    userAgent: 'Mozilla/5.0 (X11; Linux x86_64) Chrome/158.0.0.0 Safari/537.36',
    install: async () => { throw new DOMException('Redirected', 'DataError') },
  })
  btn.fire('click', { button: 0, preventDefault() {} })
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(opened, ['https://app-garden.example.test/x/garden/?loam-install=1'])

  // 4. Installed Loam on Android marks the link with ?loam-install=overlay and never calls navigator.install.
  setNavigator({
    userAgent: 'Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/158.0.0.0 Mobile Safari/537.36',
    install: async () => { throw new Error('must not call on Android') },
  })
  Object.defineProperty(globalThis, 'window', {
    value: { matchMedia: q => ({ matches: q === '(display-mode: standalone)' }) },
    configurable: true,
    writable: true,
  })
  assert.equal(canUseWebInstall(), false)
  const androidBtn = all(find(apps.view({ list: true }), 'apps-details'), 'pillbtn').find(node => text(node) === 'Install as app')
  assert.equal(androidBtn.getAttribute('href'), 'https://app-garden.example.test/x/garden/?loam-install=overlay')
})

test('App actions Refresh reloads same-origin, cross-origin, waking, and side-panel apps cleanly in Chromium', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 90000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/app-refresh-browser.mjs'], { timeout: 80000 })
  assert.deepEqual(stdout.trim().split('\n'), ['390 light passed', '390 dark passed', '1440 light passed', '1440 dark passed'])
  t.diagnostic(stdout.trim())
})

test('chat links to /x/<plugin-id>/…, uninstalled ids, and in-app settings open cleanly at 390 and 1440 in Chromium', { skip: !process.env.LOAM_PLAYWRIGHT, timeout: 90000 }, async t => {
  const { stdout } = await promisify(execFile)(process.execPath, ['test/chat-app-links-browser.mjs'], { timeout: 80000 })
  assert.deepEqual(stdout.trim().split('\n'), ['390 light passed', '390 dark passed', '1440 light passed', '1440 dark passed'])
  t.diagnostic(stdout.trim())
})
