import test from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { appAgainst, closing, fakeBroker } from './harness.js'
import { isValidPng, shortAppName, resolveThemeGround, buildPluginManifest } from '../src/app-manifest.js'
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
