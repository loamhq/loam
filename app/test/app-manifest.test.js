import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { once } from 'node:events'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { appAgainst, closing, fakeBroker, unreachableServer } from './harness.js'
import {
  isValidPng,
  shortAppName,
  resolveThemeGround,
  buildPluginManifest,
  mergePluginManifest,
  safeManifestSubpath,
} from '../src/app-manifest.js'
import { renderLoamAppJS } from '../src/app-page.js'
import { parseLoamLaunchURL } from '../public/app-bridge.js'

const PUBLIC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../public')
const SAMPLE_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#AE4A24"/><circle cx="32" cy="32" r="16" fill="#FFFBF5"/></svg>'

test('GET and HEAD /app-manifests/<id>/manifest.webmanifest serve fields, theme colours, 304 and 404s', async (t) => {
  let appearance = { desktop: { mode: 'light', size: 100, theme: 'latte' }, phone: { mode: 'light', size: 100, theme: 'latte' } }
  const broker = await fakeBroker({
    'GET /v1/settings/appearance': (_, res) => res.end(JSON.stringify(appearance)),
    'GET /v1/plugins': (_, res) => res.end(JSON.stringify({
      plugins: [
        {
          id: 'notes-app',
          name: 'Reading Notes',
          description: 'A calm notebook for your reading.',
          kind: ['app'],
          icon: 'assets/icon.svg',
          effective: true,
          on: true,
          broken: null,
        },
        {
          id: 'no-icon-app',
          name: 'Plain Journal',
          kind: ['app', 'extension'],
          icon: null,
          effective: true,
          on: true,
          broken: null,
        },
        {
          id: 'off-app',
          name: 'Paused App',
          kind: ['app'],
          icon: null,
          effective: true,
          on: false,
          broken: null,
        },
        {
          id: 'ext-only',
          name: 'Helper',
          kind: ['extension'],
          icon: null,
          effective: true,
          on: true,
          broken: null,
        },
      ],
    })),
    'GET /v1/plugins/notes-app/files/assets/icon.svg': (_, res) => {
      res.writeHead(200, { 'content-type': 'image/svg+xml' })
      res.end(SAMPLE_SVG)
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(app, broker))

  const res = await fetch(`${app.url}/app-manifests/notes-app/manifest.webmanifest`)
  assert.equal(res.status, 200)
  assert.match(res.headers.get('content-type'), /application\/manifest\+json/)
  const etag = res.headers.get('etag')
  assert.ok(etag)
  const manifest = await res.json()
  assert.equal(manifest.name, 'Reading Notes')
  assert.equal(manifest.short_name, 'Reading Notes')
  assert.equal(manifest.description, 'A calm notebook for your reading.')
  assert.equal(manifest.id, '/x/notes-app/')
  assert.equal(manifest.start_url, '/x/notes-app/')
  assert.equal(manifest.scope, '/x/notes-app/')
  assert.equal(manifest.display, 'standalone')
  assert.equal(manifest.background_color, '#EEEAE3')
  assert.equal(manifest.theme_color, '#EEEAE3')
  assert.deepEqual(manifest.icons, [
    { src: '/app-manifests/notes-app/icon-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
    { src: '/app-manifests/notes-app/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
    { src: '/app-manifests/notes-app/icon-maskable-192.png', sizes: '192x192', type: 'image/png', purpose: 'maskable' },
    { src: '/app-manifests/notes-app/icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
  ])

  // Conditional 304 revalidation works.
  const cached = await fetch(`${app.url}/app-manifests/notes-app/manifest.webmanifest`, {
    headers: { 'if-none-match': etag },
  })
  assert.equal(cached.status, 304)

  // HEAD answers 200 with empty body.
  const head = await fetch(`${app.url}/app-manifests/notes-app/manifest.webmanifest`, { method: 'HEAD' })
  assert.equal(head.status, 200)
  assert.equal(await head.text(), '')

  // Switching owner preference to dark mode updates manifest colours.
  appearance = { desktop: { mode: 'dark', size: 100, theme: 'latte' }, phone: { mode: 'dark', size: 100, theme: 'latte' } }
  const darkManifest = await (await fetch(`${app.url}/app-manifests/notes-app/manifest.webmanifest`)).json()
  assert.equal(darkManifest.background_color, '#1A1917')
  assert.equal(darkManifest.theme_color, '#1A1917')

  // Disabled, non-app, and unknown plugins return 404.
  for (const id of ['off-app', 'ext-only', 'missing-app']) {
    const r = await fetch(`${app.url}/app-manifests/${id}/manifest.webmanifest`)
    assert.equal(r.status, 404, `expected 404 for ${id}`)
  }
})

test('per-plugin PNG icons rasterise SVG icons and fall back cleanly when an icon is missing', async (t) => {
  const broker = await fakeBroker({
    'GET /v1/plugins': (_, res) => res.end(JSON.stringify({
      plugins: [
        {
          id: 'notes-app',
          name: 'Reading Notes',
          kind: ['app'],
          icon: 'assets/icon.svg',
          effective: true,
          on: true,
          broken: null,
        },
        {
          id: 'no-icon-app',
          name: 'Plain Journal',
          kind: ['app'],
          icon: null,
          effective: true,
          on: true,
          broken: null,
        },
        {
          id: 'broken-icon-app',
          name: 'Broken Icon',
          kind: ['app'],
          icon: 'assets/missing.svg',
          effective: true,
          on: true,
          broken: null,
        },
      ],
    })),
    'GET /v1/plugins/notes-app/files/assets/icon.svg': (_, res) => {
      res.writeHead(200, { 'content-type': 'image/svg+xml' })
      res.end(SAMPLE_SVG)
    },
    'GET /v1/plugins/broken-icon-app/files/assets/missing.svg': (_, res) => {
      res.writeHead(404, { 'content-type': 'application/json' })
      res.end('{"error":"not found"}')
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(app, broker))

  for (const id of ['notes-app', 'no-icon-app', 'broken-icon-app']) {
    for (const [file, size] of [
      ['icon-192.png', 192],
      ['icon-512.png', 512],
      ['icon-maskable-192.png', 192],
      ['icon-maskable-512.png', 512],
    ]) {
      const res = await fetch(`${app.url}/app-manifests/${id}/${file}`)
      assert.equal(res.status, 200, `${id}/${file} status`)
      assert.equal(res.headers.get('content-type'), 'image/png')
      const buf = Buffer.from(await res.arrayBuffer())
      assert.equal(isValidPng(buf, size), true, `${id}/${file} should be a valid ${size}x${size} PNG`)
    }
  }

  assert.equal((await fetch(`${app.url}/app-manifests/unknown/icon-192.png`)).status, 404)
})

test('loam-app.js links the per-plugin manifest only when opened top-level, never inside Apps frame', async () => {
  const sunSource = await readFile(path.join(PUBLIC, 'sun.js'), 'utf8')
  const script = renderLoamAppJS({
    boot: {
      values: { phone: { mode: 'light', theme: 'latte' }, desktop: { mode: 'light', theme: 'latte' } },
      themes: [{ id: 'latte' }, { id: 'plain' }],
      timeZone: 'UTC',
    },
    sunSource,
  })

  function runAppScript({ framed = false, pathname = '/x/demo-app/', standaloneDisplay = false, existingManifest = false } = {}) {
    const appended = []
    const written = []
    const openedTabs = []
    const assigned = []
    const rootAttrs = new Map()
    const head = {
      appendChild(el) { appended.push(el); return el },
    }
    const document = {
      readyState: 'complete',
      currentScript: null,
      hidden: false,
      head,
      documentElement: {
        dataset: {},
        style: { setProperty() {}, removeProperty() {} },
        attributes: [],
        getAttribute: (k) => rootAttrs.get(k) ?? null,
        setAttribute: (k, v) => rootAttrs.set(k, String(v)),
        removeAttribute: (k) => rootAttrs.delete(k),
      },
      querySelector(sel) {
        if (sel === 'link[rel="manifest"]') {
          if (existingManifest) return { rel: 'manifest', href: 'manifest.webmanifest' }
          return appended.find((n) => n.tag === 'link' && n.rel === 'manifest') ?? null
        }
        return null
      },
      createElement(tag) {
        const attrs = new Map()
        return {
          tag,
          setAttribute(k, v) { attrs.set(k, String(v)) },
          getAttribute(k) { return attrs.get(k) ?? null },
          remove() {},
        }
      },
      write(markup) { written.push(markup) },
      addEventListener() {},
    }
    const parentWin = framed
      ? {
          location: { origin: 'https://loam.example.test' },
          document: { documentElement: { dataset: { look: 'latte', theme: 'light' }, attributes: [] } },
          postMessage() {},
        }
      : null
    const win = {
      location: {
        origin: 'https://loam.example.test',
        pathname,
        href: `https://loam.example.test${pathname}`,
        assign(u) { assigned.push(u) },
      },
      open(u, target, features) { openedTabs.push({ u, target, features }); return {} },
      frameElement: framed ? { classList: { contains: (c) => c === 'apps-embed' }, closest: () => ({}) } : null,
      addEventListener() {},
    }
    win.parent = framed ? parentWin : win
    const sandboxGlobal = {
      window: win,
      document,
      matchMedia: (q) => ({
        matches: q === '(display-mode: standalone)' ? standaloneDisplay : false,
        addEventListener() {},
      }),
      getComputedStyle: () => ({ getPropertyValue: () => '#EEEAE3' }),
      fetch: () => Promise.resolve({ ok: false }),
      URL,
      Set,
      Object,
      Array,
      JSON,
      Date,
      Number,
      Math,
      setTimeout,
      clearTimeout,
      encodeURIComponent,
      decodeURIComponent,
    }
    const fn = new Function('globalThis', 'window', 'document', 'getComputedStyle', 'fetch', script)
    fn(sandboxGlobal, win, document, sandboxGlobal.getComputedStyle, sandboxGlobal.fetch)
    return { loam: sandboxGlobal.loam, appended, written, openedTabs, assigned }
  }

  // Top-level plugin app gets the manifest link with crossorigin="use-credentials".
  const top = runAppScript({ framed: false, pathname: '/x/reading/' })
  const manifestLink = top.appended.find((el) => el.tag === 'link' && el.rel === 'manifest')
  assert.ok(manifestLink, 'top-level app should append a manifest link')
  assert.equal(manifestLink.href, '/app-manifests/reading/manifest.webmanifest')
  assert.equal(manifestLink.getAttribute('crossorigin'), 'use-credentials')
  assert.equal(manifestLink.getAttribute('data-loam-manifest'), '')

  // Framed plugin app inside Apps gets NO manifest link.
  const framed = runAppScript({ framed: true, pathname: '/x/reading/' })
  assert.equal(framed.appended.find((el) => el.tag === 'link' && el.rel === 'manifest'), undefined)

  // Standalone display mode opens Loam links via window.open(_blank) to hand off cleanly;
  // ordinary browser tabs keep window.location.assign.
  top.loam.open({ thread: 't-abc' })
  assert.deepEqual(top.assigned, ['/threads/t-abc'])
  assert.equal(top.openedTabs.length, 0)

  const standalone = runAppScript({ framed: false, pathname: '/x/reading/', standaloneDisplay: true })
  standalone.loam.open({ thread: 't-abc' })
  assert.equal(standalone.assigned.length, 0)
  assert.deepEqual(standalone.openedTabs, [{ u: '/threads/t-abc', target: '_blank', features: 'noopener,noreferrer' }])
})

test('shortAppName, resolveThemeGround, parseLoamLaunchURL, and core manifest.webmanifest stay valid', async () => {
  assert.equal(shortAppName('Commonplace'), 'Commonplace')
  assert.equal(shortAppName('Very Long Application Name Here'), 'Very Long')
  assert.equal(resolveThemeGround(':root[data-look="custom"]{--paper-page:#123456}', '', { look: 'custom', mode: 'light' }), '#123456')

  const m = buildPluginManifest({ id: 'demo', name: 'Demo' })
  assert.notEqual(m.id, '/')
  assert.equal(m.shortcuts, undefined)

  // Installable app plugin with contributes['web.shortcut'] carries its own
  // shortcuts inside /x/<id>/ on its own manifest.
  const mWithShortcuts = buildPluginManifest({
    id: 'demo',
    name: 'Demo',
    kind: ['app'],
    effective: true,
    on: true,
    broken: null,
    contributes: {
      'web.shortcut': [
        { id: 'open-today', name: 'Open today', short_name: 'Today', description: 'Jump straight to today' },
        { id: 'search', name: 'Search', url: '/x/demo/search/' },
      ],
    },
  })
  assert.deepEqual(mWithShortcuts.shortcuts, [
    {
      name: 'Open today',
      short_name: 'Today',
      description: 'Jump straight to today',
      url: '/x/demo/?shortcut=demo.open-today',
      icons: [
        { src: '/shortcut-icons/plugin/demo/open-today-96.png', sizes: '96x96', type: 'image/png', purpose: 'any' },
        { src: '/shortcut-icons/plugin/demo/open-today-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
      ],
    },
    {
      name: 'Search',
      url: '/x/demo/search/',
      icons: [
        { src: '/shortcut-icons/plugin/demo/search-96.png', sizes: '96x96', type: 'image/png', purpose: 'any' },
        { src: '/shortcut-icons/plugin/demo/search-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
      ],
    },
  ])

  // parseLoamLaunchURL parses Loam targets and rejects foreign origins.
  assert.equal(parseLoamLaunchURL('https://loam.example.test/threads/t-1?message=m2', 'https://loam.example.test')?.href, '/threads/t-1?message=m2')
  assert.equal(parseLoamLaunchURL('https://loam.example.test/files/vault/Notes/a.md#Top', 'https://loam.example.test')?.href, '/files/vault/Notes/a.md#Top')
  assert.equal(parseLoamLaunchURL('https://evil.example.test/threads/t-1', 'https://loam.example.test'), null)

  // Loam's own manifest remains valid and keeps id "/" with launch_handler and existing PNG icons.
  const core = JSON.parse(await readFile(path.join(PUBLIC, 'manifest.webmanifest'), 'utf8'))
  assert.equal(core.id, '/')
  assert.equal(core.start_url, '/')
  assert.equal(core.scope, '/')
  assert.equal(core.display, 'standalone')
  assert.deepEqual(core.launch_handler, { client_mode: ['focus-existing', 'auto'] })
  assert.ok(Array.isArray(core.icons) && core.icons.length >= 4)
  for (const icon of core.icons) {
    const file = path.join(PUBLIC, icon.src.replace(/^\//, ''))
    const buf = await readFile(file)
    assert.equal(isValidPng(buf), true, `core icon ${icon.src} should be a valid PNG`)
  }
})

test('mergePluginManifest keeps plugin fields verbatim and fills only missing installability fields and PNG icons', () => {
  const shareTarget = {
    action: '/x/reader/share',
    method: 'POST',
    enctype: 'multipart/form-data',
    params: {
      title: 'title',
      text: 'text',
      files: [{ name: 'book', accept: ['application/epub+zip', 'application/pdf', '.epub', '.pdf'] }],
    },
  }
  const svgOnlyManifest = {
    name: 'Book Shelf',
    short_name: 'Shelf',
    description: 'Listen to books on walks.',
    id: '/x/reader/custom-id',
    start_url: '/x/reader/',
    scope: '/x/reader/',
    display: 'standalone',
    orientation: 'portrait',
    background_color: '#16140f',
    theme_color: '#16140f',
    categories: ['books', 'productivity'],
    icons: [{ src: '/x/reader/icon.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any maskable' }],
    share_target: shareTarget,
  }
  const merged = mergePluginManifest(svgOnlyManifest, { id: 'reader', name: 'Other Name', description: 'Other desc' })
  assert.equal(merged.name, 'Book Shelf')
  assert.equal(merged.short_name, 'Shelf')
  assert.equal(merged.description, 'Listen to books on walks.')
  assert.equal(merged.id, '/x/reader/custom-id')
  assert.equal(merged.start_url, '/x/reader/')
  assert.equal(merged.scope, '/x/reader/')
  assert.equal(merged.display, 'standalone')
  assert.equal(merged.orientation, 'portrait')
  assert.equal(merged.background_color, '#16140f')
  assert.equal(merged.theme_color, '#16140f')
  assert.deepEqual(merged.categories, ['books', 'productivity'])
  assert.deepEqual(merged.share_target, shareTarget)
  assert.deepEqual(merged.icons, [
    { src: '/app-manifests/reader/icon-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
    { src: '/app-manifests/reader/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
    { src: '/app-manifests/reader/icon-maskable-192.png', sizes: '192x192', type: 'image/png', purpose: 'maskable' },
    { src: '/app-manifests/reader/icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
  ])

  // Missing id, start_url, scope, display are filled; missing id follows plugin's custom start_url.
  const partial = mergePluginManifest(
    { name: 'Minimal', start_url: './inbox', background_color: '#F2EDE4', theme_color: '#2D5C4C', icons: [{ src: 'icon.svg', sizes: 'any', type: 'image/svg+xml' }] },
    { id: 'triage', name: 'Triage' },
  )
  assert.equal(partial.start_url, '/x/triage/inbox')
  assert.equal(partial.id, '/x/triage/inbox')
  assert.equal(partial.scope, '/x/triage/')
  assert.equal(partial.display, 'standalone')
  assert.equal(partial.background_color, '#F2EDE4')
  assert.equal(partial.theme_color, '#2D5C4C')

  const bare = mergePluginManifest({ name: 'Bare' }, { id: 'bare', name: 'Bare' })
  assert.equal(bare.id, '/x/bare/')
  assert.equal(bare.start_url, '/x/bare/')
  assert.equal(bare.scope, '/x/bare/')
  assert.equal(bare.display, 'standalone')
  assert.equal(bare.icons.length, 4)

  // Relative URLs in shortcuts, share_target, and icons resolve against the plugin's manifest URL.
  const withOwnPngs = mergePluginManifest(
    {
      name: 'Complete',
      id: '/x/complete/',
      start_url: './',
      scope: './',
      display: 'minimal-ui',
      icons: [
        { src: 'img/192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
        { src: 'img/512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
        { src: 'img/m192.png', sizes: '192x192', type: 'image/png', purpose: 'maskable' },
        { src: 'img/m512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
      ],
      shortcuts: [{ name: 'New', url: 'new', icons: [{ src: 'img/new.png', sizes: '96x96', type: 'image/png' }] }],
      share_target: { action: 'share', method: 'POST' },
    },
    { id: 'complete', name: 'Complete' },
    { manifestBase: '/x/complete/sub/manifest.webmanifest' },
  )
  assert.equal(withOwnPngs.start_url, '/x/complete/sub/')
  assert.equal(withOwnPngs.scope, '/x/complete/sub/')
  assert.equal(withOwnPngs.display, 'minimal-ui')
  assert.equal(withOwnPngs.share_target.action, '/x/complete/sub/share')
  assert.equal(withOwnPngs.shortcuts[0].url, '/x/complete/sub/new')
  assert.equal(withOwnPngs.shortcuts[0].icons[0].src, '/x/complete/sub/img/new.png')
  assert.deepEqual(withOwnPngs.icons, [
    { src: '/x/complete/sub/img/192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
    { src: '/x/complete/sub/img/512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
    { src: '/x/complete/sub/img/m192.png', sizes: '192x192', type: 'image/png', purpose: 'maskable' },
    { src: '/x/complete/sub/img/m512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
  ])

  // Plugin with any-only PNGs keeps its own any PNGs and gets only missing maskable PNGs.
  const anyOnlyPngs = mergePluginManifest(
    {
      name: 'AnyOnly',
      icons: [
        { src: 'icon-192.png', sizes: '192x192', type: 'image/png' },
        { src: 'icon-512.png', sizes: '512x512', type: 'image/png' },
      ],
    },
    { id: 'any-only', name: 'AnyOnly' },
  )
  assert.deepEqual(anyOnlyPngs.icons, [
    { src: '/x/any-only/icon-192.png', sizes: '192x192', type: 'image/png' },
    { src: '/x/any-only/icon-512.png', sizes: '512x512', type: 'image/png' },
    { src: '/app-manifests/any-only/icon-maskable-192.png', sizes: '192x192', type: 'image/png', purpose: 'maskable' },
    { src: '/app-manifests/any-only/icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
  ])

  assert.equal(safeManifestSubpath('manifest.webmanifest'), true)
  assert.equal(safeManifestSubpath('sub/app.webmanifest'), true)
  assert.equal(safeManifestSubpath('../other/manifest.webmanifest'), false)
  assert.equal(safeManifestSubpath('/manifest.webmanifest'), false)
  assert.equal(safeManifestSubpath('manifest.webmanifest?x=1'), false)
})

test('GET /app-manifests/<id>/manifest.webmanifest merges static and gateway-served plugin manifests', async (t) => {
  const staticManifest = {
    name: 'Book Reader',
    short_name: 'Book Reader',
    description: 'Listen to your books on walks.',
    id: '/x/book-app/',
    start_url: '/x/book-app/',
    scope: '/x/book-app/',
    display: 'standalone',
    orientation: 'portrait',
    background_color: '#16140f',
    theme_color: '#16140f',
    icons: [{ src: '/x/book-app/icon.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any maskable' }],
    share_target: {
      action: '/x/book-app/share',
      method: 'POST',
      enctype: 'multipart/form-data',
      params: {
        title: 'title',
        text: 'text',
        files: [{ name: 'book', accept: ['application/epub+zip', 'application/pdf', '.epub', '.pdf'] }],
      },
    },
  }
  const dynamicManifest = {
    name: 'Dynamic App',
    short_name: 'Dynamic',
    id: '/x/dyn-app/v2',
    start_url: './',
    display: 'minimal-ui',
    background_color: '#202428',
    theme_color: '#202428',
    shortcuts: [{ name: 'Quick add', url: 'new' }],
    icons: [{ src: 'icon.svg', sizes: 'any', type: 'image/svg+xml' }],
  }

  let gatewayHits = 0
  const fakeGw = http.createServer((req, res) => {
    gatewayHits += 1
    if (req.url === '/x/dyn-app/meta/pwa.webmanifest') {
      res.writeHead(200, { 'content-type': 'application/manifest+json; charset=utf-8' })
      return res.end(JSON.stringify(dynamicManifest))
    }
    res.writeHead(404)
    res.end('not found')
  })
  fakeGw.listen(0, '127.0.0.1')
  await once(fakeGw, 'listening')
  const fakeGwUrl = `http://127.0.0.1:${fakeGw.address().port}`

  const broker = await fakeBroker({
    'GET /v1/plugins': (_, res) => res.end(JSON.stringify({
      plugins: [
        { id: 'book-app', name: 'Book Reader', kind: ['app'], icon: 'assets/icon.svg', effective: true, on: true, broken: null },
        { id: 'dyn-app', name: 'Dynamic App', kind: ['app'], icon: null, effective: true, on: true, broken: null },
        { id: 'bad-json-app', name: 'Bad JSON', kind: ['app'], icon: null, effective: true, on: true, broken: null },
      ],
    })),
    'GET /v1/plugins/book-app/files/assets/manifest.webmanifest': (_, res) => {
      res.writeHead(200, { 'content-type': 'application/manifest+json' })
      res.end(JSON.stringify(staticManifest))
    },
    'GET /v1/plugins/book-app/files/assets/icon.svg': (_, res) => {
      res.writeHead(200, { 'content-type': 'image/svg+xml' })
      res.end(SAMPLE_SVG)
    },
    'GET /v1/plugins/bad-json-app/files/assets/manifest.webmanifest': (_, res) => {
      res.writeHead(200, { 'content-type': 'application/manifest+json' })
      res.end('{not-valid-json')
    },
  })
  const app = await appAgainst(broker, { PLUGIN_GATEWAY_URL: fakeGwUrl })
  t.after(closing(app, broker, { server: fakeGw }))

  // Direct fetch (no ?src) reads static assets/manifest.webmanifest without waking the gateway.
  const bookRes = await fetch(`${app.url}/app-manifests/book-app/manifest.webmanifest`)
  assert.equal(bookRes.status, 200)
  assert.equal(gatewayHits, 0)
  const bookDoc = await bookRes.json()
  assert.deepEqual(bookDoc.share_target, staticManifest.share_target)
  assert.equal(bookDoc.orientation, 'portrait')
  assert.equal(bookDoc.background_color, '#16140f')
  assert.equal(bookDoc.theme_color, '#16140f')
  assert.equal(bookDoc.id, '/x/book-app/')
  assert.equal(bookDoc.icons.length, 4)
  assert.ok(bookDoc.icons.every((ic) => ic.type === 'image/png'))

  // Maskable icon still renders a valid PNG when plugin has its own background_color.
  const maskRes = await fetch(`${app.url}/app-manifests/book-app/icon-maskable-192.png`)
  assert.equal(maskRes.status, 200)
  assert.equal(isValidPng(Buffer.from(await maskRes.arrayBuffer()), 192), true)

  // Gateway-served dynamic manifest via ?src= preserves fields and resolves relative URLs.
  const dynRes = await fetch(`${app.url}/app-manifests/dyn-app/manifest.webmanifest?src=meta/pwa.webmanifest`)
  assert.equal(dynRes.status, 200)
  assert.equal(gatewayHits, 1)
  const dynDoc = await dynRes.json()
  assert.equal(dynDoc.id, '/x/dyn-app/v2')
  assert.equal(dynDoc.start_url, '/x/dyn-app/meta/')
  assert.equal(dynDoc.scope, '/x/dyn-app/')
  assert.equal(dynDoc.display, 'minimal-ui')
  assert.equal(dynDoc.background_color, '#202428')
  assert.equal(dynDoc.shortcuts[0].url, '/x/dyn-app/meta/new')
  assert.equal(dynDoc.icons.length, 4)

  // Corrupt plugin manifest falls back cleanly to Loam's generated manifest.
  const badRes = await fetch(`${app.url}/app-manifests/bad-json-app/manifest.webmanifest`)
  assert.equal(badRes.status, 200)
  const badDoc = await badRes.json()
  assert.equal(badDoc.id, '/x/bad-json-app/')
  assert.equal(badDoc.name, 'Bad JSON')
  assert.equal(badDoc.icons.length, 4)

  // Unreachable gateway with ?src= falls back to static assets/manifest.webmanifest via broker.
  const downGw = await unreachableServer()
  const appDown = await appAgainst(broker, { PLUGIN_GATEWAY_URL: downGw.url })
  t.after(closing(appDown, downGw))
  const fallbackRes = await fetch(`${appDown.url}/app-manifests/book-app/manifest.webmanifest?src=manifest.webmanifest`)
  assert.equal(fallbackRes.status, 200)
  const fallbackDoc = await fallbackRes.json()
  assert.deepEqual(fallbackDoc.share_target, staticManifest.share_target)
})
