// App-icon shortcuts (`contributes["web.shortcut"]`):
// - Loam's /manifest.webmanifest merges Loam's own shortcuts and enabled plugin
//   shortcuts in host-configured order (or automatic tiered defaults).
// - Every installable app plugin's /app-manifests/<id>/manifest.webmanifest
//   carries that app's own shortcuts inside /x/<id>/.
// - Each shortcut serves rasterised PNG icons at 96x96 and 192x192 (purpose: any).

import test from 'node:test'
import assert from 'node:assert/strict'

import {
  extractShortcuts,
  extractAppShortcuts,
  mergeShortcuts,
  shortcutsFromHostSettings,
  SHORTCUTS_MAX,
  DESKTOP_SHORTCUTS_MAX,
} from '../src/web-shortcuts.js'
import { isValidPng } from '../src/app-manifest.js'
import { fakeBroker, appAgainst, closing } from './harness.js'

const SAMPLE_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#AE4A24"/><circle cx="32" cy="32" r="14" fill="#FFFBF5"/></svg>'

const INBOX = {
  id: 'quick-inbox', name: 'Quick inbox', effective: true, on: true, broken: null, switch: 'plugin',
  has: { server: true, page: true, page_main: true },
  contributes: { 'web.shortcut': [{ id: 'capture', name: 'فکر سریع', short_name: 'فکر', description: 'A thought, into the Inbox' }] },
}

const READER_APP = {
  id: 'reader-app', name: 'Reader', kind: ['app'], icon: 'assets/app.svg',
  effective: true, on: true, broken: null, switch: 'plugin',
  has: { server: true, page: false, page_main: false },
  contributes: {
    'web.shortcut': [
      { id: 'resume', name: 'Continue reading', short_name: 'Continue', description: 'Pick up where you left off' },
      { id: 'library', name: 'Library', url: '/x/reader-app/library/', icon: 'assets/library.svg' },
    ],
  },
}

test('an enabled plugin’s shortcut opens Loam at /?shortcut=<plugin>.<id> with 96 and 192 PNG icons', () => {
  assert.deepEqual(extractShortcuts([INBOX]), [
    {
      name: 'فکر سریع',
      short_name: 'فکر',
      description: 'A thought, into the Inbox',
      url: '/?shortcut=quick-inbox.capture',
      icons: [
        { src: '/shortcut-icons/plugin/quick-inbox/capture-96.png', sizes: '96x96', type: 'image/png', purpose: 'any' },
        { src: '/shortcut-icons/plugin/quick-inbox/capture-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
      ],
    },
  ])
})

test('a plugin that is off, broken or not effective offers no shortcut; bad entries are dropped', () => {
  assert.deepEqual(extractShortcuts([{ ...INBOX, on: false }]), [])
  assert.deepEqual(extractShortcuts([{ ...INBOX, broken: 'x' }]), [])
  assert.deepEqual(extractShortcuts([{ ...INBOX, effective: false }]), [])
  const bad = { ...INBOX, contributes: { 'web.shortcut': [{ id: 'Bad', name: 'x' }, { id: 'ok', name: '' }, { id: 'two', name: 'a\nb' }, null] } }
  assert.deepEqual(extractShortcuts([bad]), [])
  assert.deepEqual(extractShortcuts(null), [])
})

test('a page shortcut stays under the declaring plugin’s mount', () => {
  const pluginWith = url => ({ ...INBOX, contributes: { 'web.shortcut': [{ id: 'capture', name: 'Quick capture', url }] } })
  const valid = '/x/quick-inbox/capture/'
  assert.equal(extractShortcuts([pluginWith(valid)])[0].url, valid)
  for (const url of ['/x/another/capture', '/x/quick-inbox/../another', '/x/quick-inbox/%2e%2e/another',
    '//example.invalid/x/quick-inbox/', '/x/quick-inbox/capture?step=1']) {
    assert.deepEqual(extractShortcuts([pluginWith(url)]), [])
  }
})

test('no more than the launcher shows by default', () => {
  const many = { ...INBOX, contributes: { 'web.shortcut': Array.from({ length: 6 }, (_, i) => ({ id: `s${i}`, name: `S${i}` })) } }
  assert.equal(extractShortcuts([many]).length, SHORTCUTS_MAX)
})

test('extractAppShortcuts scopes every app shortcut inside /x/<id>/ and uses the plugin’s icon endpoints', () => {
  assert.deepEqual(extractAppShortcuts(READER_APP), [
    {
      name: 'Continue reading',
      short_name: 'Continue',
      description: 'Pick up where you left off',
      url: '/x/reader-app/?shortcut=reader-app.resume',
      icons: [
        { src: '/shortcut-icons/plugin/reader-app/resume-96.png', sizes: '96x96', type: 'image/png', purpose: 'any' },
        { src: '/shortcut-icons/plugin/reader-app/resume-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
      ],
    },
    {
      name: 'Library',
      url: '/x/reader-app/library/',
      icons: [
        { src: '/shortcut-icons/plugin/reader-app/library-96.png', sizes: '96x96', type: 'image/png', purpose: 'any' },
        { src: '/shortcut-icons/plugin/reader-app/library-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
      ],
    },
  ])
  assert.deepEqual(extractAppShortcuts({ ...READER_APP, on: false }), [])
})

test('mergeShortcuts preserves per-shortcut PNG icons and falls back to manifest 192px non-maskable icon when omitted', () => {
  const withOwn = mergeShortcuts({ name: 'Loam', icons: [
    { src: '/icon-maskable-192.png', sizes: '192x192', purpose: 'maskable' },
    { src: '/icon-192.png', sizes: '192x192', purpose: 'any' },
  ] }, extractShortcuts([INBOX]))
  assert.deepEqual(withOwn.shortcuts[0].icons, [
    { src: '/shortcut-icons/plugin/quick-inbox/capture-96.png', sizes: '96x96', type: 'image/png', purpose: 'any' },
    { src: '/shortcut-icons/plugin/quick-inbox/capture-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
  ])

  const withoutOwn = mergeShortcuts({ name: 'Loam', icons: [
    { src: '/icon-maskable-192.png', sizes: '192x192', purpose: 'maskable' },
    { src: '/icon-192.png', sizes: '192x192', purpose: 'any' },
  ] }, [{ name: 'Plain', url: '/?shortcut=demo.plain' }])
  assert.deepEqual(withoutOwn.shortcuts[0].icons, [{ src: '/icon-192.png', sizes: '192x192', purpose: 'any' }])
  assert.equal(mergeShortcuts({ name: 'Loam' }, []).shortcuts, undefined)
})

test('shortcutsFromHostSettings honours host order, up to DESKTOP_SHORTCUTS_MAX, and omits disabled entries', () => {
  const payload = {
    shortcuts: [
      { key: 'dictation.talk', name: 'Talk', short_name: 'Talk', description: 'Dictate', url: '/?shortcut=dictation.talk', icon_base: '/shortcut-icons/plugin/dictation/talk', on: true },
      { key: 'loam.new-thread', name: 'New thread', short_name: 'New thread', description: 'Start a new chat', url: '/?shortcut=loam.new-thread', icon_base: '/shortcut-icons/loam/new-thread', on: true },
      { key: 'reader-app.resume', name: 'Continue', url: '/x/reader-app/?shortcut=reader-app.resume', icon_base: '/shortcut-icons/plugin/reader-app/resume', on: false },
    ],
  }
  const got = shortcutsFromHostSettings(payload)
  assert.equal(got.length, 2)
  assert.equal(got[0].url, '/?shortcut=dictation.talk')
  assert.equal(got[1].url, '/?shortcut=loam.new-thread')
  assert.equal(DESKTOP_SHORTCUTS_MAX, 10)
})

test('GET /manifest.webmanifest includes Loam New thread + plugin shortcut, and /shortcut-icons/* serves valid 96 and 192 PNGs', async (t) => {
  const broker = await fakeBroker({
    'GET /v1/plugins': (req, res) => {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ plugins: [INBOX, READER_APP] }))
    },
    'GET /v1/plugins/reader-app/files/assets/app.svg': (_, res) => {
      res.writeHead(200, { 'content-type': 'image/svg+xml' })
      res.end(SAMPLE_SVG)
    },
    'GET /v1/plugins/reader-app/files/assets/library.svg': (_, res) => {
      res.writeHead(200, { 'content-type': 'image/svg+xml' })
      res.end(SAMPLE_SVG)
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(broker, app))

  // Loam manifest carries core New thread first, then non-app extension, then app plugin in remaining slot.
  const res = await fetch(`${app.url}/manifest.webmanifest`)
  assert.equal(res.status, 200)
  const manifest = await res.json()
  assert.equal(manifest.name, 'Loam')
  assert.equal(manifest.share_target, undefined)
  assert.deepEqual(manifest.shortcuts.map(s => s.url), [
    '/?shortcut=loam.new-thread',
    '/?shortcut=quick-inbox.capture',
    '/x/reader-app/?shortcut=reader-app.resume',
    '/x/reader-app/library/',
  ])

  // Core Loam shortcut PNG icons at 96 and 192.
  for (const size of [96, 192]) {
    const r = await fetch(`${app.url}/shortcut-icons/loam/new-thread-${size}.png`)
    assert.equal(r.status, 200)
    assert.equal(r.headers.get('content-type'), 'image/png')
    const buf = Buffer.from(await r.arrayBuffer())
    assert.equal(isValidPng(buf, size), true, `loam new-thread-${size}.png`)
  }

  // Plugin shortcut PNG icons: custom shortcut icon, plugin fallback icon, and letter-tile fallback.
  for (const [iconPath, size] of [
    ['/shortcut-icons/plugin/reader-app/library-96.png', 96],
    ['/shortcut-icons/plugin/reader-app/library-192.png', 192],
    ['/shortcut-icons/plugin/reader-app/resume-96.png', 96],
    ['/shortcut-icons/plugin/quick-inbox/capture-96.png', 96],
    ['/shortcut-icons/plugin/quick-inbox/capture-192.png', 192],
  ]) {
    const r = await fetch(`${app.url}${iconPath}`)
    assert.equal(r.status, 200, `${iconPath} status`)
    assert.equal(r.headers.get('content-type'), 'image/png')
    const buf = Buffer.from(await r.arrayBuffer())
    assert.equal(isValidPng(buf, size), true, `${iconPath} valid ${size}x${size} PNG`)
  }

  // Unknown plugin or shortcut returns 404.
  assert.equal((await fetch(`${app.url}/shortcut-icons/loam/unknown-96.png`)).status, 404)
  assert.equal((await fetch(`${app.url}/shortcut-icons/plugin/missing/go-96.png`)).status, 404)
  assert.equal((await fetch(`${app.url}/shortcut-icons/plugin/quick-inbox/missing-96.png`)).status, 404)
})

test('GET /manifest.webmanifest prefers /v1/settings/shortcuts order and respects empty customization', async (t) => {
  let hostShortcuts = {
    customized: true,
    enabled: ['quick-inbox.capture'],
    active: ['quick-inbox.capture'],
    limits: { phone: 4, desktop: 10 },
    shortcuts: [
      { key: 'quick-inbox.capture', name: 'فکر سریع', short_name: 'فکر', url: '/?shortcut=quick-inbox.capture', icon_base: '/shortcut-icons/plugin/quick-inbox/capture', on: true },
      { key: 'loam.new-thread', name: 'New thread', url: '/?shortcut=loam.new-thread', icon_base: '/shortcut-icons/loam/new-thread', on: false },
    ],
  }
  const broker = await fakeBroker({
    'GET /v1/plugins': (_, res) => res.end(JSON.stringify({ plugins: [INBOX] })),
    'GET /v1/settings/shortcuts': (_, res) => res.end(JSON.stringify(hostShortcuts)),
  })
  const app = await appAgainst(broker)
  t.after(closing(broker, app))

  const m1 = await (await fetch(`${app.url}/manifest.webmanifest`)).json()
  assert.deepEqual(m1.shortcuts.map(s => s.url), ['/?shortcut=quick-inbox.capture'])

  // Empty customization omits `shortcuts` from manifest.
  hostShortcuts = { ...hostShortcuts, enabled: [], active: [], shortcuts: hostShortcuts.shortcuts.map(s => ({ ...s, on: false })) }
  const m2 = await (await fetch(`${app.url}/manifest.webmanifest`)).json()
  assert.equal(m2.shortcuts, undefined)
})
