// Plugin-contributed app shortcuts (`contributes["web.shortcut"]`, 2026-12-13):
// merged into /manifest.webmanifest's `shortcuts`, each opening Loam's page at
// /?shortcut=<plugin>.<id>.

import test from 'node:test'
import assert from 'node:assert/strict'

import { extractShortcuts, mergeShortcuts, SHORTCUTS_MAX } from '../src/web-shortcuts.js'
import { fakeBroker, appAgainst, closing } from './harness.js'

const INBOX = {
  id: 'quick-inbox', name: 'Quick inbox', effective: true, on: true, broken: null, switch: 'plugin',
  has: { server: true, page: true },
  contributes: { 'web.shortcut': [{ id: 'capture', name: 'فکر سریع', short_name: 'فکر', description: 'A thought, into the Inbox' }] },
}

test('an enabled plugin\'s shortcut opens Loam at /?shortcut=<plugin>.<id>', () => {
  assert.deepEqual(extractShortcuts([INBOX]), [
    { name: 'فکر سریع', short_name: 'فکر', description: 'A thought, into the Inbox', url: '/?shortcut=quick-inbox.capture' },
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

test('no more than the launcher shows', () => {
  const many = { ...INBOX, contributes: { 'web.shortcut': Array.from({ length: 6 }, (_, i) => ({ id: `s${i}`, name: `S${i}` })) } }
  assert.equal(extractShortcuts([many]).length, SHORTCUTS_MAX)
})

test('a shortcut carries Loam\'s own 192px icon, not a maskable one', () => {
  const merged = mergeShortcuts({ name: 'Loam', icons: [
    { src: '/pwa-icon/maskable-192', sizes: '192x192', purpose: 'maskable' },
    { src: '/pwa-icon/192', sizes: '192x192', purpose: 'any' },
  ] }, extractShortcuts([INBOX]))
  assert.deepEqual(merged.shortcuts[0].icons, [{ src: '/pwa-icon/192', sizes: '192x192', purpose: 'any' }])
  assert.equal(mergeShortcuts({ name: 'Loam' }, []).shortcuts, undefined)
})

test('the served manifest gives the Capture shortcut and every PWA icon a dot-free icon URL', async (t) => {
  const captureUrl = '/x/quick-inbox/capture/'
  const inbox = { ...INBOX, contributes: { 'web.shortcut': [{ id: 'capture', name: 'Capture', url: captureUrl }] } }
  const broker = await fakeBroker({
    'GET /v1/plugins': (req, res) => {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ plugins: [inbox] }))
    },
  })
  const app = await appAgainst(broker)
  t.after(closing(broker, app))
  const res = await fetch(`${app.url}/manifest.webmanifest`)
  assert.equal(res.status, 200)
  assert.equal(res.headers.get('cache-control'), 'no-cache')
  const manifest = await res.json()
  assert.equal(manifest.name, 'Loam')
  assert.equal(manifest.share_target, undefined)
  assert.deepEqual(manifest.shortcuts, [{ name: 'Capture', url: captureUrl, icons: [manifest.icons[0]] }])
  assert.deepEqual(manifest.icons.map(icon => icon.src), [
    '/pwa-icon/192', '/pwa-icon/512', '/pwa-icon/1024',
    '/pwa-icon/maskable-192', '/pwa-icon/maskable-512', '/pwa-icon/maskable-1024',
  ])

  const icons = new Set([...manifest.icons, ...manifest.shortcuts.flatMap(shortcut => shortcut.icons)].map(icon => icon.src))
  for (const src of icons) {
    assert.match(src, /^\/pwa-icon\/(?:maskable-)?(?:192|512|1024)$/)
    const url = app.url + src
    const [icon, legacy, head] = await Promise.all([
      fetch(url, { redirect: 'error' }),
      fetch(`${app.url}/icon-${src.split('/').pop()}.png`),
      fetch(url, { method: 'HEAD' }),
    ])
    assert.equal(icon.status, 200, src)
    assert.equal(legacy.status, 200, src)
    assert.equal(icon.headers.get('content-type'), 'image/png', src)
    assert.equal(icon.headers.get('cache-control'), 'private, max-age=604800', src)
    assert.deepEqual(await icon.arrayBuffer(), await legacy.arrayBuffer(), src)
    assert.equal(head.status, 200, src)
    assert.equal(head.headers.get('content-length'), icon.headers.get('content-length'), src)
    assert.equal(await head.text(), '', src)
    const etag = icon.headers.get('etag')
    assert.ok(etag, src)
    const cached = await fetch(url, { headers: { 'if-none-match': etag } })
    assert.equal(cached.status, 304, src)
  }
  assert.equal((await fetch(`${app.url}/pwa-icon/32`)).status, 404)
  assert.equal((await fetch(`${app.url}/pwa-icon/192`, { method: 'POST' })).status, 404)
})
