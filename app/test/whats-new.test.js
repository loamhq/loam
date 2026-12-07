import test from 'node:test'
import assert from 'node:assert/strict'
import { installDom } from './fakedom.js'
import { all, find, text } from './browser.js'
import { fakeBroker, appAgainst, closing } from './harness.js'
import { h } from '../public/ui.js'
import { createWhatsNew, createWhatsNewActions, resolveWhatsNewAgent, DEFAULT_UPDATE_ICON, resolveUpdateIcon, renderInlineMarkdown, formatReleaseDate, releaseImageSrc, updateBannerGlyph } from '../public/whats-new.js'
import { createFiles, folderView } from '../public/files.js'
import { themeUpdateIcon, themeUpdateIconURLs } from '../public/theme-image.js'
import { loadThemes } from '../src/themes.js'
import { createPluginThemes } from '../public/plugin-themes.js'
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

test('updateBannerGlyph builds a rendered 3D icon stage with zero inline style attributes (CSP safe)', () => {
  installDom()
  const stillStage = updateBannerGlyph(DEFAULT_UPDATE_ICON, { phase: 'still' })
  assert.equal(DEFAULT_UPDATE_ICON.arrivalMs, 4000)
  assert.equal(stillStage.className, 'wn-icon-stage')
  assert.equal(stillStage.getAttribute('data-update-icon'), 'default')
  assert.equal(stillStage.getAttribute('data-phase'), 'still')
  const stillImg = find(stillStage, 'wn-icon-still')
  assert.ok(stillImg)
  assert.equal(stillImg.getAttribute('src'), DEFAULT_UPDATE_ICON.still)

  const arrStage = updateBannerGlyph(DEFAULT_UPDATE_ICON, { phase: 'arrival', playSeq: 7 })
  assert.equal(arrStage.getAttribute('data-phase'), 'arrival')
  assert.equal(find(arrStage, 'wn-icon-arrival').getAttribute('src'), `${DEFAULT_UPDATE_ICON.arrival}?play=7`)
  assert.equal(find(arrStage, 'wn-icon-loop').getAttribute('src'), DEFAULT_UPDATE_ICON.loop)

  const walk = node => {
    assert.equal(node.getAttribute?.('style') ?? null, null, 'no inline style attribute')
    for (const child of node.childNodes ?? []) walk(child)
  }
  walk(stillStage)
  walk(arrStage)
})

test('resolveUpdateIcon selects Latte cup only for latte-art, supports plugin themes, and falls back safely to sprout', async () => {
  const { themes } = await loadThemes()
  const latte = themes.find(t => t.id === 'latte')
  assert.ok(latte?.update_icon, 'shipped Latte declares update_icon')
  assert.deepEqual(latte.update_icon.when, { 'agent-shapes': 'latte-art' })

  // Latte with latte-art -> latte cup
  const latteArt = resolveUpdateIcon({
    installed: themes,
    value: { theme: 'latte', options: { latte: { 'agent-shapes': 'latte-art' } } },
  })
  assert.equal(latteArt.id, 'latte')
  assert.equal(latteArt.still, '/themes/latte/update-icon-still.webp')
  assert.equal(latteArt.loop, '/themes/latte/update-icon-loop.webp')
  assert.equal(latteArt.arrival, '/themes/latte/update-icon-arrival.webp')
  assert.equal(latteArt.arrivalMs, 4000)

  // Latte with any other agent shape or unset (defaults to circle) -> default sprout
  for (const shape of ['circle', 'distinct', 'rounded-square']) {
    const got = resolveUpdateIcon({
      installed: themes,
      value: { theme: 'latte', options: { latte: { 'agent-shapes': shape } } },
    })
    assert.deepEqual(got, DEFAULT_UPDATE_ICON, `Latte + ${shape} must use default sprout`)
  }
  assert.deepEqual(
    resolveUpdateIcon({ installed: themes, value: { theme: 'latte', options: {} } }),
    DEFAULT_UPDATE_ICON,
    'Latte default agent-shapes (circle) must use default sprout',
  )

  // Plain and unknown theme -> default sprout
  assert.deepEqual(
    resolveUpdateIcon({ installed: themes, value: { theme: 'plain', options: {} } }),
    DEFAULT_UPDATE_ICON,
  )
  assert.deepEqual(
    resolveUpdateIcon({ installed: themes, value: { theme: 'missing', options: {} } }),
    DEFAULT_UPDATE_ICON,
  )
  assert.deepEqual(resolveUpdateIcon(null), DEFAULT_UPDATE_ICON)

  // Market "Try it" overrides active theme cleanly
  assert.deepEqual(
    resolveUpdateIcon({
      installed: themes,
      trying: 'plain',
      value: { theme: 'latte', options: { latte: { 'agent-shapes': 'latte-art' } } },
    }),
    DEFAULT_UPDATE_ICON,
  )

  // Custom plugin theme (layer: 'yours') with unconditional update_icon -> /api/plugins/<id>/files/...
  const customUncond = {
    id: 'meadow',
    name: 'Meadow',
    layer: 'yours',
    update_icon: {
      still: 'assets/sprout-still.webp',
      loop: 'assets/sprout-loop.webp',
      arrival: 'assets/sprout-in.webp',
      arrival_ms: 1200,
    },
  }
  const gotUncond = resolveUpdateIcon({
    installed: [...themes, customUncond],
    value: { theme: 'meadow', options: {} },
  })
  assert.deepEqual(gotUncond, {
    id: 'meadow',
    still: '/api/plugins/meadow/files/assets/sprout-still.webp',
    loop: '/api/plugins/meadow/files/assets/sprout-loop.webp',
    arrival: '/api/plugins/meadow/files/assets/sprout-in.webp',
    arrivalMs: 1200,
  })

  // Custom plugin theme with still-only & conditional `when`
  const customCond = {
    id: 'harbor',
    name: 'Harbor',
    layer: 'yours',
    options: [{ id: 'badge', default: 'compass', choices: [{ id: 'compass' }, { id: 'anchor' }] }],
    update_icon: { still: 'anchor.png', when: { badge: 'anchor' } },
  }
  assert.deepEqual(
    resolveUpdateIcon({ installed: [customCond], value: { theme: 'harbor', options: {} } }),
    DEFAULT_UPDATE_ICON,
  )
  assert.deepEqual(
    resolveUpdateIcon({ installed: [customCond], value: { theme: 'harbor', options: { harbor: { badge: 'anchor' } } } }),
    {
      id: 'harbor',
      still: '/api/plugins/harbor/files/anchor.png',
      loop: '/api/plugins/harbor/files/anchor.png',
      arrival: null,
      arrivalMs: 1500,
    },
  )

  // Malformed / traversal update_icon manifests are dropped cleanly and fall back to sprout
  for (const bad of [
    null,
    'cup.webp',
    {},
    { still: '../secret.webp' },
    { still: 'https://example.invalid/cup.webp' },
    { still: 'cup.svg' },
    { still: 'ok.webp', loop: '../bad.webp' },
    { still: 'ok.webp', arrival: 'bad.gif' },
    { still: 'ok.webp', arrival_ms: 50 },
    { still: 'ok.webp', arrival_ms: 99999 },
    { still: 'ok.webp', when: {} },
    { still: 'ok.webp', when: { 'BAD KEY': 'val' } },
    { still: 'ok.webp', when: { ok: '../evil' } },
  ]) {
    assert.deepEqual(themeUpdateIcon({ update_icon: bad }), {}, JSON.stringify(bad))
  }
  assert.equal(themeUpdateIconURLs({ id: '../evil', update_icon: { still: 'ok.webp' } }), null)

  // createPluginThemes preserves update_icon for shipped & Yours plugin themes
  installDom()
  globalThis.document.querySelector = () => null
  let installedCatalog = null
  const refresh = createPluginThemes({
    theme: {
      install: cat => { installedCatalog = cat },
      apply() {},
    },
    request: async () => ({
      json: async () => ({
        plugins: [
          { id: 'latte', name: 'Latte & Newspaper', author: 'Loam', version: '1.0.0', kind: ['theme'], update_icon: latte.update_icon, options: latte.options },
          { id: 'plain', name: 'Plain', author: 'Loam', version: '1.0.0', kind: ['theme'] },
        ],
      }),
    }),
  })
  await refresh([
    { id: 'latte', name: 'Latte & Newspaper', author: 'Loam', version: '1.0.0', api: 0, layer: 'shipped', effective: true, broken: null, kind: ['theme'] },
    { id: 'plain', name: 'Plain', author: 'Loam', version: '1.0.0', api: 0, layer: 'shipped', effective: true, broken: null, kind: ['theme'] },
    { id: 'meadow', name: 'Meadow', author: 'Someone', version: '1.0.0', api: 0, layer: 'yours', effective: true, broken: null, kind: ['theme'], update_icon: customUncond.update_icon },
  ])
  assert.ok(installedCatalog.find(t => t.id === 'latte')?.update_icon)
  assert.deepEqual(installedCatalog.find(t => t.id === 'meadow')?.update_icon, customUncond.update_icon)
})

test('createWhatsNew plays arrival -> loop, replays in What’s new, and honours prefers-reduced-motion', async () => {
  installDom()
  const { themes } = await loadThemes()
  const themeState = {
    installed: themes,
    value: { theme: 'latte', options: { latte: { 'agent-shapes': 'latte-art' } } },
  }
  const mqListeners = []
  const mq = {
    matches: false,
    addEventListener(type, fn) { if (type === 'change') mqListeners.push(fn) },
  }
  const ctrl = createWhatsNew({
    api: async (method, p) => method === 'GET' ? structuredClone(SAMPLE_FEED) : { ...structuredClone(SAMPLE_FEED), banner: null },
    theme: themeState,
    reducedMotion: mq,
    changed() {},
    openSettings() {},
  })
  await ctrl.load()

  // Normal motion: banner starts in arrival phase with Latte cup
  const b1 = ctrl.bannerView()
  const stage1 = find(b1, 'wn-icon-stage')
  assert.equal(stage1.getAttribute('data-update-icon'), 'latte')
  assert.equal(stage1.getAttribute('data-phase'), 'arrival')
  const arrSrc1 = find(stage1, 'wn-icon-arrival').getAttribute('src')
  assert.match(arrSrc1, /^\/themes\/latte\/update-icon-arrival\.webp\?play=\d+$/)

  // Switching Latte agent-shapes to circle updates banner icon to default sprout
  themeState.value = { theme: 'latte', options: { latte: { 'agent-shapes': 'circle' } } }
  const b2 = ctrl.bannerView()
  assert.equal(find(b2, 'wn-icon-stage').getAttribute('data-update-icon'), 'default')

  // What's new header carries its own icon slot and replays arrival on each opened()
  await ctrl.opened()
  const viewA = h('div', {}, ...ctrl.view({
    back: false,
    settingsBack: () => null,
    settingsHead: (title, sub) => h('div', { class: 'sheet-head' }, h('h2', { text: title }), h('p', { text: sub })),
  }))
  const heroA = find(viewA, 'wn-icon-hero')
  assert.ok(heroA)
  assert.equal(heroA.getAttribute('data-phase'), 'arrival')
  const heroSrcA = find(heroA, 'wn-icon-arrival').getAttribute('src')

  await ctrl.opened()
  const viewB = h('div', {}, ...ctrl.view({
    back: false,
    settingsBack: () => null,
    settingsHead: (title, sub) => h('div', { class: 'sheet-head' }, h('h2', { text: title }), h('p', { text: sub })),
  }))
  const heroSrcB = find(find(viewB, 'wn-icon-hero'), 'wn-icon-arrival').getAttribute('src')
  assert.notEqual(heroSrcA, heroSrcB, 're-opening What’s new bumps ?play= so arrival replays from frame 0')

  // Reduced motion swaps cleanly to static still frame
  mq.matches = true
  for (const fn of mqListeners) fn()
  const viewReduced = h('div', {}, ...ctrl.view({
    back: false,
    settingsBack: () => null,
    settingsHead: (title, sub) => h('div', { class: 'sheet-head' }, h('h2', { text: title }), h('p', { text: sub })),
  }))
  const heroReduced = find(viewReduced, 'wn-icon-hero')
  assert.equal(heroReduced.getAttribute('data-phase'), 'still')
  assert.equal(find(heroReduced, 'wn-icon-still').getAttribute('src'), DEFAULT_UPDATE_ICON.still)
  assert.equal(find(heroReduced, 'wn-icon-arrival'), null)

  // Arrival transitions cleanly to continuous loop after onload + arrivalMs, and
  // broken custom theme icons fall back to the default sprout on image error.
  const fastTheme = {
    installed: [{
      id: 'breeze',
      name: 'Breeze',
      layer: 'yours',
      update_icon: { still: 's.webp', loop: 'l.webp', arrival: 'a.webp', arrival_ms: 200 },
    }],
    value: { theme: 'breeze', options: {} },
  }
  const fastCtrl = createWhatsNew({
    api: async () => structuredClone(SAMPLE_FEED),
    theme: fastTheme,
    reducedMotion: { matches: false },
    changed() {},
    openSettings() {},
  })
  await fastCtrl.load()
  const fb1 = fastCtrl.bannerView()
  const fstage1 = find(fb1, 'wn-icon-stage')
  assert.equal(fstage1.getAttribute('data-update-icon'), 'breeze')
  assert.equal(fstage1.getAttribute('data-phase'), 'arrival')
  find(fstage1, 'wn-icon-arrival').fire('load')
  find(fstage1, 'wn-icon-loop').fire('load')
  await new Promise(r => setTimeout(r, 240))
  const fb2 = fastCtrl.bannerView()
  assert.equal(find(fb2, 'wn-icon-stage').getAttribute('data-phase'), 'loop')
  find(find(fb2, 'wn-icon-stage'), 'wn-icon-loop').fire('error')
  const fb3 = fastCtrl.bannerView()
  assert.equal(find(fb3, 'wn-icon-stage').getAttribute('data-update-icon'), 'default')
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
  assert.ok(find(banner, 'wn-icon-stage'))
  assert.ok(find(banner, 'wn-icon-img'))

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

test('resolveWhatsNewAgent follows attentionPersona -> starter -> iris -> first active -> null', () => {
  const agents = [
    { id: 'scout', name: 'Scout', archived: false },
    { id: 'iris', name: 'Iris', starter: true, archived: false },
    { id: 'quill', name: 'Quill', archived: false },
    { id: 'retired', name: 'Retired', archived: true },
  ]
  assert.equal(resolveWhatsNewAgent({ agents, attentionPersona: 'quill' }), 'quill')
  assert.equal(resolveWhatsNewAgent({ agents, attentionPersona: 'retired' }), 'iris')
  assert.equal(resolveWhatsNewAgent({ agents, attentionPersona: null }), 'iris')
  assert.equal(resolveWhatsNewAgent({ agents: [{ id: 'scout' }, { id: 'iris' }] }), 'iris')
  assert.equal(resolveWhatsNewAgent({ agents: [{ id: 'scout' }, { id: 'pip' }] }), 'scout')
  assert.equal(resolveWhatsNewAgent({ agents: [], catalog: [{ id: 'quill' }], attentionPersona: 'quill' }), 'quill')
  assert.equal(resolveWhatsNewAgent({ agents: [{ id: 'retired', archived: true }], catalog: [] }), null)
  assert.equal(resolveWhatsNewAgent({ agents: [], catalog: [] }), null)
})

test('createWhatsNewActions routes askAgent and every showMe target cleanly with agent resolution and cold-load safety', async () => {
  const events = []
  let roster = [{ id: 'iris', name: 'Iris', starter: true }, { id: 'quill', name: 'Quill' }]
  let attention = 'quill'
  let ready = true

  const actions = createWhatsNewActions({
    getAgents: () => roster,
    getCatalog: () => [],
    getAttentionPersona: () => attention,
    isAgentsReady: () => ready,
    loadAgents: async () => {
      events.push(['loadAgents'])
      roster = [{ id: 'iris', name: 'Iris', starter: true }]
      ready = true
    },
    closeSheet: () => events.push(['closeSheet']),
    leaveModal: () => events.push(['leaveModal']),
    goSettings: section => events.push(['goSettings', section]),
    openPlace: id => events.push(['openPlace', id]),
    browseFiles: (root, path) => events.push(['browseFiles', root, path]),
    openMarket: () => events.push(['openMarket']),
    createThread: (persona, opts) => events.push(['createThread', persona, opts]),
    schedule: () => events.push(['schedule']),
  })

  // Ask my agent resolves attentionPersona, closes sheet, switches navigator to chats, and prefills draft
  assert.equal(actions.askAgent('  How do Thinking levels work?  '), true)
  assert.deepEqual(events, [
    ['closeSheet'],
    ['leaveModal'],
    ['openPlace', 'chats'],
    ['createThread', 'quill', { draft: 'How do Thinking levels work?' }],
    ['schedule'],
  ])
  assert.equal(actions.askAgent('   '), false)

  // Show me chat:new opens a thread with the resolved default agent (never null when agents exist)
  events.length = 0
  attention = null
  assert.equal(actions.showMe('chat:new'), true)
  assert.deepEqual(events, [
    ['closeSheet'],
    ['leaveModal'],
    ['openPlace', 'chats'],
    ['createThread', 'iris', {}],
    ['schedule'],
  ])

  // Cold start before loadAgents completes waits for agents before creating the thread
  events.length = 0
  roster = []
  ready = false
  actions.askAgent('Cold start question')
  await new Promise(r => setImmediate(r))
  assert.deepEqual(events, [
    ['loadAgents'],
    ['closeSheet'],
    ['leaveModal'],
    ['openPlace', 'chats'],
    ['createThread', 'iris', { draft: 'Cold start question' }],
    ['schedule'],
  ])

  // Zero-agent install falls back cleanly to null
  events.length = 0
  roster = []
  ready = true
  assert.equal(actions.showMe('chat:new'), true)
  assert.deepEqual(events, [
    ['closeSheet'],
    ['leaveModal'],
    ['openPlace', 'chats'],
    ['createThread', null, {}],
    ['schedule'],
  ])

  // Show me files / files:vault navigates directly into Your files (vault root)
  events.length = 0
  assert.equal(actions.showMe('files'), true)
  assert.deepEqual(events, [
    ['closeSheet'],
    ['leaveModal'],
    ['browseFiles', 'vault', ''],
  ])

  events.length = 0
  assert.equal(actions.showMe('files:vault'), true)
  assert.deepEqual(events, [
    ['closeSheet'],
    ['leaveModal'],
    ['browseFiles', 'vault', ''],
  ])

  // Invalid files target is rejected with no side effects
  events.length = 0
  assert.equal(actions.showMe('files:../secret'), false)
  assert.deepEqual(events, [])

  // Show me settings:* switches section cleanly in-place
  for (const section of ['account', 'notifications', 'connections']) {
    events.length = 0
    assert.equal(actions.showMe(`settings:${section}`), true)
    assert.deepEqual(events, [['goSettings', section]])
  }

  // Show me apps and market
  events.length = 0
  assert.equal(actions.showMe('apps'), true)
  assert.deepEqual(events, [['closeSheet'], ['leaveModal'], ['openPlace', 'apps']])

  events.length = 0
  assert.equal(actions.showMe('market'), true)
  assert.deepEqual(events, [['openMarket']])
})

test('cold Files navigation into vault deduplicates loadRoots and renders files plus Upload/This folder controls', async () => {
  installDom()
  const requests = []
  const files = createFiles({
    api: async (method, path) => {
      requests.push(`${method} ${path}`)
      if (path === '/files/roots') {
        return {
          roots: [
            { root: 'vault', name: 'Your files', capabilities: { read: true, create: true, write: true } },
          ],
          shortcuts: [],
          loam_files: [],
        }
      }
      if (path.startsWith('/files/list?')) {
        return {
          folder: { root: 'vault', path: '', kind: 'folder', name: 'Your files', capabilities: { read: true, create: true, write: true } },
          entries: [
            { root: 'vault', path: 'Notes', kind: 'folder', name: 'Notes', capabilities: { read: true, create: true, write: true } },
            { root: 'vault', path: 'Welcome.md', kind: 'file', name: 'Welcome.md', size: 120, capabilities: { read: true, write: true } },
          ],
          cursor: null,
          total: 2,
        }
      }
      return { days: [] }
    },
    schedule() {},
  })

  // Simulate cold openPlace('files') followed immediately by browseFiles('vault', '')
  const p1 = files.show(null, '', { isFile: false, keepFile: true })
  const p2 = files.loadRoots()
  const p3 = files.show('vault', '', { isFile: false, keepFile: true })
  await Promise.all([p1, p2, p3])

  assert.equal(requests.filter(r => r === 'GET /files/roots').length, 1, 'concurrent cold loadRoots calls share one request')
  assert.equal(files.st.root, 'vault')
  assert.equal(files.st.listing.rows.length, 2)

  const go = () => {}
  go.redraw = () => {}
  const view = folderView(files, {
    go,
    wide: true,
    home: { toggleShortcut: () => {}, isShortcut: () => false },
    showParent: false,
  })
  assert.ok(find(view, 'fs-add'), 'Add/Upload button is visible in Your files')
  assert.ok(find(view, 'fs-menu'), 'This folder menu is visible in Your files')
  assert.match(text(view), /Welcome\.md/)
})
