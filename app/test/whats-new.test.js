import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { fakeBroker, appAgainst, closing } from './harness.js'
import { h } from '../public/ui.js'
import { createWhatsNew, renderInlineMarkdown, formatReleaseDate, releaseImageSrc, updateBannerGlyph } from '../public/whats-new.js'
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
      has_app_notes: true,
      url: 'https://github.com/loamhq/loam/blob/0.2.52/docs/releases/0.2.52.md',
      major: [
        {
          title: 'Choose how hard an agent thinks',
          summary: 'Quick question, light thinking. Big decision, deep thinking. You set it per chat.',
          where: 'In any chat, tap the model pill above the message box',
          image: '0.2.51-thinking.png',
          show_me: 'chat:new',
          ask: 'How do the Thinking levels work?',
        },
      ],
      small: [
        { title: 'Easier-to-read replies', summary: 'Larger type and gentler spacing on desktop.' },
      ],
    },
    {
      version: '0.2.44',
      date: '2026-11-28',
      latest: false,
      has_app_notes: false,
      url: 'https://github.com/loamhq/loam/blob/0.2.44/docs/releases/0.2.44.md',
      major: [
        {
          title: 'OpenCode as a fourth AI provider',
          summary: null,
          where: null,
          image: null,
          show_me: null,
          ask: null,
          audience: null,
        },
      ],
      small: [],
    },
  ],
}

test('formatReleaseDate, releaseImageSrc, and renderInlineMarkdown handle inputs safely', () => {
  installDom()
  assert.equal(formatReleaseDate('2026-12-05'), 'Dec 5, 2026')
  assert.equal(formatReleaseDate('invalid'), '')

  assert.equal(releaseImageSrc('0.2.51-cards.png'), '/api/update/releases/image/0.2.51-cards.png')
  assert.equal(releaseImageSrc('../secret.png'), null)
  assert.equal(releaseImageSrc('bad.svg'), null)

  const box = h('p', {}, ...renderInlineMarkdown('**Bold** and `code` and [GitHub](https://github.com/loamhq/loam) and [bad](javascript:alert(1))'))
  assert.equal(text(box), 'Bold and code and GitHub and bad')
  assert.equal(box.childNodes.filter(n => n.nodeName === 'STRONG').length, 1)
  assert.equal(box.childNodes.filter(n => n.nodeName === 'CODE').length, 1)
  const links = box.childNodes.filter(n => n.nodeName === 'A')
  assert.equal(links.length, 1)
  assert.equal(links[0].getAttribute('href'), 'https://github.com/loamhq/loam')
})

test('updateBannerGlyph builds a 3D stage + SVG with zero inline style attributes (CSP safe)', () => {
  installDom()
  const stage = updateBannerGlyph()
  assert.equal(stage.className, 'wn-3d-stage')
  assert.ok(find(stage, 'wn-3d-svg'))
  const walk = node => {
    assert.equal(node.getAttribute?.('style') ?? null, null, 'no inline style attribute')
    for (const child of node.childNodes ?? []) walk(child)
  }
  walk(stage)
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
  assert.ok(banner)
  assert.match(text(banner), /Loam updated to 0\.2\.52/)
  assert.match(text(banner), /See what’s new/)
  assert.ok(find(banner, 'wn-3d-stage'))
  assert.ok(find(banner, 'wn-3d-svg'))

  find(banner, 'update-banner-main').fire('click')
  assert.equal(openedPage, 'whats-new')

  await ctrl.opened()
  assert.equal(ctrl.bannerView(), null)
  assert.deepEqual(calls.at(-1), {
    method: 'POST',
    path: '/update/releases/seen',
    body: { version: '0.2.52', reason: 'opened' },
  })

  // SSE sync and × dismissal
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
  ctrl2.applyEvent({ type: 'update.whats_new', seen_version: '0.2.52', banner: null })
  assert.equal(ctrl2.bannerView(), null)
  assert.equal(calls2.filter(c => c.method === 'POST').length, 0)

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

test('What’s new renders app-friendly Major cards (picture, Where, Show me, Ask my agent), one-line Small items, and title-only fallback', async () => {
  installDom()
  const shown = []
  const asked = []
  const ctrl = createWhatsNew({
    api: async () => structuredClone(SAMPLE_FEED),
    changed() {},
    openSettings() {},
    showMe: target => shown.push(target),
    askAgent: prompt => asked.push(prompt),
  })
  await ctrl.load()
  const root = h('div', {}, ...ctrl.view({
    back: false,
    settingsBack: () => null,
    settingsHead: (title, sub) => h('div', {}, h('h2', { text: title }), h('p', { text: sub })),
  }))

  const cards = all(root, 'whats-new-release')
  assert.equal(cards.length, 2)

  // App-authored latest release
  const latestCard = cards[0]
  assert.match(text(latestCard), /Choose how hard an agent thinks/)
  assert.match(text(latestCard), /Quick question, light thinking/)
  assert.match(text(latestCard), /Where.*tap the model pill/)
  const shot = find(latestCard, 'whats-new-shot-img')
  assert.ok(shot)
  assert.equal(shot.getAttribute('src'), '/api/update/releases/image/0.2.51-thinking.png')

  // Buttons trigger Show me and Ask my agent about it
  find(latestCard, 'whats-new-show-btn').fire('click')
  find(latestCard, 'whats-new-ask-btn').fire('click')
  assert.deepEqual(shown, ['chat:new'])
  assert.deepEqual(asked, ['How do the Thinking levels work?'])

  // Small item is one line with no picture or action buttons
  const smallGroup = find(latestCard, 'whats-new-group-small')
  assert.match(text(smallGroup), /Easier-to-read replies — Larger type/)
  assert.equal(find(smallGroup, 'whats-new-shot'), null)
  assert.equal(find(smallGroup, 'whats-new-actions'), null)

  // Fallback release without ## In the app shows title only + Full notes, no picture/buttons
  const fallbackCard = cards[1]
  assert.match(text(fallbackCard), /OpenCode as a fourth AI provider/)
  assert.equal(find(fallbackCard, 'whats-new-shot'), null)
  assert.equal(find(fallbackCard, 'whats-new-actions'), null)
  assert.equal(find(fallbackCard, 'whats-new-full-link').getAttribute('href'),
    'https://github.com/loamhq/loam/blob/0.2.44/docs/releases/0.2.44.md')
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
  assert.ok(find(list, 'update-banner'))
  assert.ok(find(list, 'garden-line'))
})

test('server relay passes /api/update/releases, /seen, and offline /image/<name>', async () => {
  const seen = []
  const pngBytes = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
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
    'GET /v1/update/releases/image/0.2.51-cards.png': (req, res) => {
      res.writeHead(200, { 'content-type': 'image/png', 'content-length': pngBytes.length })
      res.end(pngBytes)
    },
  })
  const app = await appAgainst(broker)
  try {
    const r1 = await fetch(`${app.url}/api/update/releases`)
    assert.equal(r1.status, 200)
    assert.equal((await r1.json()).current_version, '0.2.52')

    const r2 = await fetch(`${app.url}/api/update/releases/seen`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ version: '0.2.52', reason: 'dismissed' }),
    })
    assert.equal(r2.status, 200)
    assert.deepEqual(seen, [{ version: '0.2.52', reason: 'dismissed' }])

    const img = await fetch(`${app.url}/api/update/releases/image/0.2.51-cards.png`)
    assert.equal(img.status, 200)
    assert.equal(img.headers.get('content-type'), 'image/png')
    assert.equal(img.headers.get('x-content-type-options'), 'nosniff')
    assert.deepEqual(Buffer.from(await img.arrayBuffer()), pngBytes)

    const badMethod = await fetch(`${app.url}/api/update/releases/image/0.2.51-cards.png`, { method: 'POST' })
    assert.equal(badMethod.status, 405)

    const badExt = await fetch(`${app.url}/api/update/releases/image/evil.svg`)
    assert.equal(badExt.status, 404)
  } finally {
    await closing(app, broker)()
  }
})
