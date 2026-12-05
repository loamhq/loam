import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { fakeBroker, appAgainst, closing } from './harness.js'
import { h } from '../public/ui.js'
import { createWhatsNew, renderInlineMarkdown, formatReleaseDate, updateBannerGlyph } from '../public/whats-new.js'
import { createThreads } from '../public/threads.js'
import { createCoreRegistry } from '../public/core-registrations.js'

const SAMPLE_FEED = {
  current_version: '0.2.52',
  seen_version: '0.2.51',
  banner: {
    version: '0.2.52',
    from_version: '0.2.51',
    at: '2026-12-05T12:00:00Z',
    automatic: true,
  },
  all_url: 'https://github.com/loamhq/loam/tree/main/docs/releases',
  releases: [
    {
      version: '0.2.52',
      date: '2026-12-05',
      latest: true,
      url: 'https://github.com/loamhq/loam/blob/0.2.52/docs/releases/0.2.52.md',
      major: [
        { audience: null, text: '**What’s new in Settings.** Browse recent releases with a calm banner.' },
      ],
      small: [
        { audience: 'People using Gemini or OpenCode', text: 'Full provider parity across `/x/` and wakes.' },
      ],
    },
    {
      version: '0.2.51',
      date: '2026-12-04',
      latest: false,
      url: 'https://github.com/loamhq/loam/blob/0.2.51/docs/releases/0.2.51.md',
      major: [
        { audience: null, text: '**Interactive cards.** Live cards right inside chat.' },
      ],
      small: [],
    },
  ],
}

test('formatReleaseDate and renderInlineMarkdown handle inline formatting safely', () => {
  installDom()
  assert.equal(formatReleaseDate('2026-12-05'), 'Dec 5, 2026')
  assert.equal(formatReleaseDate('invalid'), '')

  const box = h('p', {}, ...renderInlineMarkdown('**Bold** and `code` and [GitHub](https://github.com/loamhq/loam) and [bad](javascript:alert(1))'))
  assert.equal(text(box), 'Bold and code and GitHub and bad')
  const strongs = box.childNodes.filter(n => n.nodeName === 'STRONG')
  const codes = box.childNodes.filter(n => n.nodeName === 'CODE')
  const links = box.childNodes.filter(n => n.nodeName === 'A')
  assert.equal(strongs.length, 1)
  assert.equal(codes.length, 1)
  assert.equal(links.length, 1)
  assert.equal(links[0].getAttribute('href'), 'https://github.com/loamhq/loam')
})

test('updateBannerGlyph builds a 3D SVG with zero inline style attributes (CSP safe)', () => {
  installDom()
  const svg = updateBannerGlyph()
  assert.equal(svg.getAttribute('class'), 'wn-3d-svg')
  const walk = node => {
    assert.equal(node.getAttribute?.('style') ?? null, null, 'no inline style attribute')
    for (const child of node.childNodes ?? []) walk(child)
  }
  walk(svg)
})

test('banner shows on unseen update, opens What’s new on click, hides on × or open, and syncs via SSE', async () => {
  installDom()
  const calls = []
  let openedPage = null
  const ctrl = createWhatsNew({
    api: async (method, path, body) => {
      calls.push({ method, path, body })
      if (method === 'GET' && path === '/update/releases') return structuredClone(SAMPLE_FEED)
      if (method === 'POST' && path === '/update/releases/seen') {
        return { ...structuredClone(SAMPLE_FEED), seen_version: body.version, banner: null }
      }
      throw new Error(`unexpected ${method} ${path}`)
    },
    changed() {},
    openSettings: page => { openedPage = page },
  })

  await ctrl.load()
  const banner = ctrl.bannerView()
  assert.ok(banner, 'banner renders when unseen update is present')
  assert.match(text(banner), /Loam updated to 0\.2\.52/)
  assert.match(text(banner), /See what’s new/)
  assert.ok(find(banner, 'wn-3d-svg'), 'banner contains the 3D icon')

  // Clicking the banner opens Settings › What's new
  find(banner, 'update-banner-main').fire('click')
  assert.equal(openedPage, 'whats-new')

  // Opening What's new marks seen and hides the banner
  await ctrl.opened()
  assert.equal(ctrl.bannerView(), null)
  assert.deepEqual(calls.at(-1), {
    method: 'POST',
    path: '/update/releases/seen',
    body: { version: '0.2.52', reason: 'opened' },
  })

  // Test × dismissal and SSE sync from another device
  const calls2 = []
  const ctrl2 = createWhatsNew({
    api: async (method, path, body) => {
      calls2.push({ method, path, body })
      if (method === 'GET' && path === '/update/releases') return structuredClone(SAMPLE_FEED)
      if (method === 'POST' && path === '/update/releases/seen') {
        return { ...structuredClone(SAMPLE_FEED), seen_version: body.version, banner: null }
      }
      return {}
    },
    changed() {},
    openSettings() {},
  })
  await ctrl2.load()
  assert.ok(ctrl2.bannerView())
  // Another device marks it seen via SSE -> banner disappears immediately without POST
  ctrl2.applyEvent({ type: 'update.whats_new', seen_version: '0.2.52', banner: null })
  assert.equal(ctrl2.bannerView(), null)
  assert.equal(calls2.filter(c => c.method === 'POST').length, 0)

  // Dismiss via × button
  ctrl2.applyEvent({ type: 'update.whats_new', seen_version: '0.2.51', banner: SAMPLE_FEED.banner })
  const b2 = ctrl2.bannerView()
  assert.ok(b2)
  find(b2, 'update-banner-close').fire('click')
  assert.equal(ctrl2.bannerView(), null)
  await new Promise(r => setImmediate(r))
  assert.deepEqual(calls2.at(-1), {
    method: 'POST',
    path: '/update/releases/seen',
    body: { version: '0.2.52', reason: 'dismissed' },
  })
})

test('Settings › What’s new renders latest release (Major then Small), audience labels, earlier Major-only releases, and GitHub links', async () => {
  installDom()
  const ctrl = createWhatsNew({
    api: async () => structuredClone(SAMPLE_FEED),
    changed() {},
    openSettings() {},
  })
  await ctrl.load()
  const root = h('div', {}, ...ctrl.view({
    back: false,
    settingsBack: () => null,
    settingsHead: (title, sub) => h('div', {}, h('h2', { text: title }), h('p', { text: sub })),
  }))

  const cards = all(root, 'whats-new-release')
  assert.equal(cards.length, 2)
  // Latest release has Major updates before Smaller improvements and keeps audience label quietly
  const latestText = text(cards[0])
  assert.ok(latestText.indexOf('Major updates') < latestText.indexOf('Smaller improvements'))
  assert.match(latestText, /Loam 0\.2\.52/)
  assert.match(latestText, /Dec 5, 2026/)
  assert.match(latestText, /People using Gemini or OpenCode/)
  assert.equal(find(cards[0], 'whats-new-full-link').getAttribute('href'),
    'https://github.com/loamhq/loam/blob/0.2.52/docs/releases/0.2.52.md')

  // Earlier release has Major only and Full notes link
  const earlierText = text(cards[1])
  assert.match(earlierText, /Loam 0\.2\.51/)
  assert.match(earlierText, /Interactive cards/)
  assert.doesNotMatch(earlierText, /Smaller improvements/)
  assert.equal(find(cards[1], 'whats-new-full-link').getAttribute('href'),
    'https://github.com/loamhq/loam/blob/0.2.51/docs/releases/0.2.51.md')
  assert.equal(find(root, 'whats-new-all-link').getAttribute('href'),
    'https://github.com/loamhq/loam/tree/main/docs/releases')
})

test('updated banner and Garden thread.list.line coexist cleanly in the thread list', () => {
  installDom()
  const registry = createCoreRegistry()
  const garden = registry.scope({ id: 'garden', layer: 'yours' })
  garden.places['thread.list.line'].add({
    id: 'growth',
    render: () => h('div', { class: 'garden-line', text: 'Garden line' }),
  })
  const ctrl = createWhatsNew({ api: async () => SAMPLE_FEED, changed() {}, openSettings() {} })
  ctrl.st.data = structuredClone(SAMPLE_FEED)
  ctrl.st.loaded = true

  const threads = createThreads({
    registry,
    api: async () => ({ threads: [], agents: [] }),
    redraw() {},
    agents: () => [],
    updateBanner: () => ctrl.bannerView(),
  })

  const list = threads.list(true)
  assert.ok(find(list, 'update-banner'), 'updated banner renders')
  assert.ok(find(list, 'garden-line'), 'Garden banner still renders right below it')
  assert.equal(all(list, 'update-banner').length, 1)
  assert.equal(all(list, 'garden-line').length, 1)
})

test('server relay passes GET /api/update/releases and POST /api/update/releases/seen', async () => {
  const seen = []
  const broker = await fakeBroker({
    'GET /v1/update/releases': (req, res) => {
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify(SAMPLE_FEED))
    },
    'POST /v1/update/releases/seen': (req, res, url, raw) => {
      seen.push(JSON.parse(raw))
      res.writeHead(200, { 'content-type': 'application/json' })
      res.end(JSON.stringify({ ...SAMPLE_FEED, seen_version: '0.2.52', banner: null }))
    },
  })
  const app = await appAgainst(broker)
  try {
    const r1 = await fetch(`${app.url}/api/update/releases`)
    assert.equal(r1.status, 200)
    const body1 = await r1.json()
    assert.equal(body1.current_version, '0.2.52')

    const r2 = await fetch(`${app.url}/api/update/releases/seen`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ version: '0.2.52', reason: 'dismissed' }),
    })
    assert.equal(r2.status, 200)
    const body2 = await r2.json()
    assert.equal(body2.banner, null)
    assert.deepEqual(seen, [{ version: '0.2.52', reason: 'dismissed' }])

    const bad = await fetch(`${app.url}/api/update/releases/seen`, { method: 'GET' })
    assert.equal(bad.status, 404)
  } finally {
    await closing(app, broker)()
  }
})
