// Browser test for the plugin screenshots filmstrip on Market listing pages
// and Settings › Plugins: mixed wide + phone aspect ratios at one fixed height,
// sideways scroll with aligned snap and zero page overflow, quiet desktop-only
// prev/next buttons, captions, keyboard focus reveal, light/dark src_dark,
// failed-shot dropout, single-shot & all-fit states, viewer open, and icon
// failure fallback to letter tiles.
import assert from 'node:assert/strict'
import { marketFixture, LISTINGS } from './market-fixture.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const svgShot = (w, h, bg, label) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><rect width="${w}" height="${h}" rx="36" fill="${bg}"/><text x="50%" y="50%" dominant-baseline="middle" text-anchor="middle" font-family="sans-serif" font-size="64" fill="#ffffff">${label}</text></svg>`

const MIXED_SHOTS = [
  { w: 2320, h: 1480, bg: '#5a6e7f', darkBg: '#25313c', caption: 'One board for quick thoughts, open from anywhere in Chats' },
  { w: 2320, h: 1480, bg: '#70604c', darkBg: '#32291f', caption: 'Every card has a menu: start a thread, move it, set an expiry' },
  { w: 2320, h: 1480, bg: '#556d5a', darkBg: '#1f2e23', caption: 'Start a thread from a card and it arrives quoted in your draft' },
  { w: 2320, h: 1480, bg: '#73586d', darkBg: '#31212e', caption: 'Turn on Thread boards to keep a board beside each conversation' },
  { w: 860, h: 1768, bg: '#6b6456', darkBg: '#2e2a23', caption: 'The same board on your phone' },
]

async function buildFixture({ mode = 'light' } = {}) {
  const mixed = {
    id: 'board-demo',
    name: 'Board Demo',
    author: 'Loam contributors',
    kind: ['extension'],
    version: '1.0.0',
    description: 'Shared note and task cards across desktop and phone.',
    link: 'https://github.com/example/board-demo/tree/v1.0.0',
    repo: 'example/board-demo',
    ref: 'v1.0.0',
    path: '',
    declaration: { touches: { network: [], record: 'write', memory: 'none', server: true }, overrides: [], page_code: true },
    readme: '# Board Demo\n\nKeep thoughts and tasks beside every conversation.\n\n## Highlights\n\n- Works on desktop and phone.\n- Plain Markdown in your vault.\n',
    guide: 'Keep thoughts and tasks beside every conversation.\n\n## How to use it\n\n1. Open the board.\n2. Add a card.\n',
    icon: true,
    shots: MIXED_SHOTS.map((s, i) => ({ caption: s.caption, file: `shot-${i}.svg`, dark: `shot-${i}-dark.svg` })),
  }
  const solo = {
    id: 'solo-shot',
    name: 'Solo Shot',
    author: 'Sam Rivera',
    kind: ['extension'],
    version: '1.0.0',
    description: 'Single deliberate screenshot.',
    link: 'https://github.com/example/solo-shot/tree/v1.0.0',
    repo: 'example/solo-shot',
    ref: 'v1.0.0',
    path: '',
    readme: '# Solo Shot\n\nOne clear picture.\n',
    shots: [{ caption: 'One deliberate screenshot', file: 'solo.svg' }],
  }
  const fits = {
    id: 'fits-row',
    name: 'Fits Row',
    author: 'Sam Rivera',
    kind: ['extension'],
    version: '1.0.0',
    description: 'Two narrow shots that fit without scrolling.',
    link: 'https://github.com/example/fits-row/tree/v1.0.0',
    repo: 'example/fits-row',
    ref: 'v1.0.0',
    path: '',
    readme: '# Fits Row\n\nEverything fits at once.\n',
    shots: [
      { caption: 'Phone view one', file: 'p1.svg' },
      { caption: 'Phone view two', file: 'p2.svg' },
    ],
  }
  const brokenShot = {
    id: 'broken-shot',
    name: 'Broken Shot',
    author: 'Sam Rivera',
    kind: ['extension'],
    version: '1.0.0',
    description: 'One valid shot and one missing shot.',
    link: 'https://github.com/example/broken-shot/tree/v1.0.0',
    repo: 'example/broken-shot',
    ref: 'v1.0.0',
    path: '',
    icon: true,
    readme: '# Broken Shot\n\nDrops broken images cleanly.\n',
    shots: [
      { caption: 'Working shot', file: 'ok.svg' },
      { caption: 'Missing shot', file: 'missing.svg' },
    ],
  }

  const app = await marketFixture({ mode, look: 'latte', listings: [mixed, solo, fits, brokenShot, ...LISTINGS] })

  const sendSvg = body => (req, res) => {
    res.writeHead(200, { 'content-type': 'image/svg+xml' })
    res.end(body)
  }
  for (const [i, s] of MIXED_SHOTS.entries()) {
    app.routes[`GET /v1/marketplace/board-demo/shot/${i}`] = sendSvg(svgShot(s.w, s.h, s.bg, `Light ${i + 1}`))
    app.routes[`GET /v1/marketplace/board-demo/shot/${i}-dark`] = sendSvg(svgShot(s.w, s.h, s.darkBg, `Dark ${i + 1}`))
  }
  app.routes['GET /v1/marketplace/solo-shot/shot/0'] = sendSvg(svgShot(2320, 1480, '#5a6e7f', 'Solo'))
  app.routes['GET /v1/marketplace/fits-row/shot/0'] = sendSvg(svgShot(860, 1768, '#5a6e7f', 'P1'))
  app.routes['GET /v1/marketplace/fits-row/shot/1'] = sendSvg(svgShot(860, 1768, '#6b6456', 'P2'))
  app.routes['GET /v1/marketplace/broken-shot/shot/0'] = sendSvg(svgShot(2320, 1480, '#556d5a', 'OK'))
  app.routes['GET /v1/marketplace/broken-shot/shot/1'] = (req, res) => { res.writeHead(404); res.end('missing') }
  // Broken icon on broken-shot to verify letter-tile fallback on front page + listing header
  app.routes['GET /v1/marketplace/broken-shot/icon'] = (req, res) => { res.writeHead(404); res.end('missing') }

  // Expose board-demo in Settings › Plugins as well
  const origPlugins = app.routes['GET /v1/plugins']
  const boardRow = {
    id: 'board-demo', key: 'yours:board-demo', name: 'Board Demo', version: '1.0.0', author: 'Loam contributors',
    description: mixed.description, api: 0, kind: ['extension'], places: [], overrides: [],
    layer: 'yours', folder: 'board-demo', effective: true, on: false, switch: 'plugin',
    broken: null, warnings: [], has: { page_main: true, theme: false },
    touches: mixed.declaration.touches, declaration: mixed.declaration,
    screenshots: MIXED_SHOTS.map((s, i) => ({ src: `shots/${i}.svg`, src_dark: `shots/${i}-dark.svg`, caption: s.caption })),
    source: { kind: 'link', via: 'market', repo: 'example/board-demo', ref: 'v1.0.0', commit: 'c'.repeat(40), url: mixed.link },
  }
  app.routes['GET /v1/plugins'] = (req, res, url, raw) => {
    const end = res.end.bind(res)
    res.end = body => {
      try { const d = JSON.parse(body); d.plugins = [boardRow, ...(d.plugins ?? [])]; return end(JSON.stringify(d)) }
      catch { return end(body) }
    }
    return origPlugins(req, res, url, raw)
  }
  app.routes['GET /v1/plugins/board-demo'] = (req, res) => {
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify({ plugin: { ...boardRow, guide: mixed.guide } }))
  }
  for (const [i, s] of MIXED_SHOTS.entries()) {
    app.routes[`GET /v1/plugins/board-demo/files/shots/${i}.svg`] = sendSvg(svgShot(s.w, s.h, s.bg, `Light ${i + 1}`))
    app.routes[`GET /v1/plugins/board-demo/files/shots/${i}-dark.svg`] = sendSvg(svgShot(s.w, s.h, s.darkBg, `Dark ${i + 1}`))
  }
  app.routes['GET /v1/plugin-updates'] = (req, res) => {
    res.writeHead(200, { 'content-type': 'application/json' })
    res.end(JSON.stringify({ plugins: {}, entries: {}, market_state: 'listed' }))
  }
  return app
}

try {
  // 1. Desktop 1440x1000 light & dark: filmstrip height, aspect ratios, prev/next buttons, keyboard focus, viewer, Settings › Plugins
  for (const mode of ['light', 'dark']) {
    const app = await buildFixture({ mode })
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, colorScheme: mode, reducedMotion: 'reduce' })
    const page = await context.newPage()
    page.setDefaultTimeout(15000)
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    try {
      await page.goto(`${app.url}/?modal=market&listing=board-demo`, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction(m => document.documentElement.dataset.theme === m, mode)
      await page.waitForFunction(() => {
        const imgs = [...document.querySelectorAll('.plugin-gallery .plugin-shot-img')]
        return imgs.length === 5 && imgs.every(i => i.complete && i.naturalWidth > 0)
      })
      await page.waitForTimeout(150)

      const m = await page.evaluate(() => {
        const gal = document.querySelector('.plugin-gallery')
        const row = document.querySelector('.plugin-gallery-row')
        const maker = document.querySelector('.market-maker')
        const firstShot = document.querySelector('.plugin-shot')
        const prev = document.querySelector('.plugin-gallery-step.prev')
        const next = document.querySelector('.plugin-gallery-step.next')
        const imgs = [...document.querySelectorAll('.plugin-shot-img')].map(img => {
          const b = img.getBoundingClientRect()
          return {
            src: img.getAttribute('src'),
            w: b.width, h: b.height,
            nw: img.naturalWidth, nh: img.naturalHeight,
            ratioDiff: Math.abs((b.width / b.height) - (img.naturalWidth / img.naturalHeight)),
          }
        })
        return {
          docOverflow: document.documentElement.scrollWidth > window.innerWidth,
          galleryHeight: gal.offsetHeight,
          rowScrollWidth: row.scrollWidth,
          rowClientWidth: row.clientWidth,
          alignedLeftDiff: Math.abs(firstShot.getBoundingClientRect().left - maker.getBoundingClientRect().left),
          prevHidden: prev.hidden,
          nextHidden: next.hidden,
          nextVisible: getComputedStyle(next).display !== 'none',
          imgs,
        }
      })

      assert.equal(m.docOverflow, false, `desktop ${mode}: no page sideways scroll`)
      assert.ok(m.galleryHeight <= 370 && m.galleryHeight >= 280, `desktop ${mode}: gallery height ~320-350 CSS px, got ${m.galleryHeight}`)
      assert.ok(m.rowScrollWidth > m.rowClientWidth + 100, `desktop ${mode}: filmstrip overflows horizontally`)
      assert.ok(m.alignedLeftDiff <= 2, `desktop ${mode}: first shot aligns to text column (diff ${m.alignedLeftDiff})`)
      assert.equal(m.prevHidden, true, `desktop ${mode}: prev hidden at start`)
      assert.equal(m.nextHidden, false, `desktop ${mode}: next shown at start`)
      assert.equal(m.nextVisible, true, `desktop ${mode}: next button displayed on mouse desktop`)

      // All 5 shots share the same height and keep exact natural aspect ratio
      const baseH = m.imgs[0].h
      for (const [i, img] of m.imgs.entries()) {
        assert.ok(Math.abs(img.h - baseH) <= 1.5, `desktop ${mode}: shot ${i} same height (${img.h} vs ${baseH})`)
        assert.ok(img.ratioDiff < 0.02, `desktop ${mode}: shot ${i} keeps aspect ratio (diff ${img.ratioDiff})`)
        if (mode === 'dark') assert.match(img.src, /-dark$/, `desktop dark: shot ${i} uses src_dark`)
        else assert.doesNotMatch(img.src, /-dark$/, `desktop light: shot ${i} uses light src`)
      }
      assert.ok(m.imgs[0].w > m.imgs[4].w * 2.5, `desktop ${mode}: wide shot much wider than phone shot`)

      // Click Next button to scroll to end; Prev appears and Next hides
      await page.locator('.plugin-gallery-step.next').click()
      await page.waitForFunction(() => {
        const row = document.querySelector('.plugin-gallery-row')
        return row.scrollLeft > 100
      })
      // If not yet at the very end, click once more
      if (!(await page.locator('.plugin-gallery-step.next').isHidden())) {
        await page.locator('.plugin-gallery-step.next').click()
      }
      await page.waitForFunction(() => document.querySelector('.plugin-gallery-step.next').hidden === true)
      assert.equal(await page.locator('.plugin-gallery-step.prev').isHidden(), false, `desktop ${mode}: prev shown at end`)

      // Click Prev back to start
      await page.locator('.plugin-gallery-step.prev').click()
      if (!(await page.locator('.plugin-gallery-step.prev').isHidden())) {
        await page.locator('.plugin-gallery-step.prev').click()
      }
      await page.waitForFunction(() => document.querySelector('.plugin-gallery-step.prev').hidden === true)
      assert.equal(await page.locator('.plugin-gallery-step.next').isHidden(), false, `desktop ${mode}: next restored at start`)

      // Keyboard focus on last off-screen shot reveals it horizontally
      await page.locator('.plugin-shot-open').last().focus()
      await page.waitForFunction(() => document.querySelector('.plugin-gallery-row').scrollLeft > 100)

      // Click opens image viewer at that shot, ArrowLeft moves to previous, Escape closes
      await page.locator('.plugin-shot-open').last().click()
      await page.locator('.image-view').waitFor()
      assert.equal(await page.locator('.image-view-count').textContent(), '5 of 5')
      assert.equal(await page.locator('.image-view-name').textContent(), 'The same board on your phone')
      await page.keyboard.press('ArrowLeft')
      assert.equal(await page.locator('.image-view-count').textContent(), '4 of 5')
      await page.keyboard.press('Escape')
      await page.locator('.image-view').waitFor({ state: 'detached' })

      if (mode === 'light') {
        // Single picture looks deliberate (larger than 260px strip, no buttons, no scroll)
        await page.goto(`${app.url}/?modal=market&listing=solo-shot`, { waitUntil: 'domcontentloaded' })
        await page.waitForFunction(() => document.querySelector('.plugin-gallery-one .plugin-shot-img')?.complete && document.querySelector('.plugin-gallery-one .plugin-shot-img')?.naturalWidth > 0)
        const soloM = await page.evaluate(() => {
          const img = document.querySelector('.plugin-gallery-one .plugin-shot-img')
          const b = img.getBoundingClientRect()
          return {
            h: b.height, w: b.width,
            steps: document.querySelectorAll('.plugin-gallery-step').length,
            ratioDiff: Math.abs((b.width / b.height) - (img.naturalWidth / img.naturalHeight)),
          }
        })
        assert.equal(soloM.steps, 0, 'single shot renders no step buttons')
        assert.ok(soloM.h > 300, `single shot renders larger than filmstrip thumbnail (h=${soloM.h})`)
        assert.ok(soloM.ratioDiff < 0.02, 'single shot preserves aspect ratio')

        // Multiple narrow pictures that all fit: no scroll and both buttons hidden
        await page.goto(`${app.url}/?modal=market&listing=fits-row`, { waitUntil: 'domcontentloaded' })
        await page.waitForFunction(() => {
          const imgs = [...document.querySelectorAll('.plugin-gallery .plugin-shot-img')]
          return imgs.length === 2 && imgs.every(i => i.complete && i.naturalWidth > 0)
        })
        await page.waitForTimeout(100)
        const fitsM = await page.evaluate(() => {
          const row = document.querySelector('.plugin-gallery-row')
          const prev = document.querySelector('.plugin-gallery-step.prev')
          const next = document.querySelector('.plugin-gallery-step.next')
          return { scrollW: row.scrollWidth, clientW: row.clientWidth, prevHidden: prev.hidden, nextHidden: next.hidden }
        })
        assert.ok(fitsM.scrollW <= fitsM.clientW + 1, 'all-fit row does not scroll')
        assert.equal(fitsM.prevHidden, true, 'all-fit hides prev')
        assert.equal(fitsM.nextHidden, true, 'all-fit hides next')

        // Failed screenshot drops out and failed icon falls back to letter tile on front page & listing header
        await page.goto(`${app.url}/?modal=market`, { waitUntil: 'domcontentloaded' })
        await page.locator('.market-row', { hasText: 'Broken Shot' }).waitFor()
        await page.waitForFunction(() => {
          const row = [...document.querySelectorAll('.market-row')].find(r => r.textContent.includes('Broken Shot'))
          return row?.querySelector('.market-row-ico-letter')?.textContent === 'B'
        })
        await page.locator('.market-row-open', { hasText: 'Broken Shot' }).click()
        await page.locator('.market-listing-head').waitFor()
        await page.waitForFunction(() => document.querySelectorAll('.plugin-shot').length === 1)
        await page.waitForFunction(() => document.querySelector('.market-blob-letter')?.textContent === 'B')
        assert.equal(await page.locator('.plugin-gallery-one').count(), 1, 'dropping to 1 surviving shot switches to single-shot presentation')

        // Settings › Plugins › Board Demo uses the same filmstrip scaled to the Settings column
        await page.goto(`${app.url}/settings/plugins/board-demo`, { waitUntil: 'domcontentloaded' })
        await page.waitForFunction(() => {
          const imgs = [...document.querySelectorAll('.plugin-how .plugin-shot-img')]
          return imgs.length === 5 && imgs.every(i => i.complete && i.naturalWidth > 0)
        })
        await page.waitForTimeout(150)
        const setM = await page.evaluate(() => {
          const gal = document.querySelector('.plugin-how .plugin-gallery')
          const row = document.querySelector('.plugin-how .plugin-gallery-row')
          const next = document.querySelector('.plugin-how .plugin-gallery-step.next')
          return {
            docOverflow: document.documentElement.scrollWidth > window.innerWidth,
            height: gal.offsetHeight,
            overflows: row.scrollWidth > row.clientWidth + 20,
            nextHidden: next.hidden,
          }
        })
        assert.equal(setM.docOverflow, false, 'Settings Plugins desktop: no sideways overflow')
        assert.ok(setM.height <= 320, `Settings Plugins desktop: compact filmstrip height (${setM.height})`)
        assert.equal(setM.overflows, true, 'Settings Plugins desktop: filmstrip scrolls horizontally')
        assert.equal(setM.nextHidden, false, 'Settings Plugins desktop: next button visible when overflowing')
      }

      assert.deepEqual(errors, [], `desktop ${mode}: no page errors`)
    } finally {
      await context.close()
      await app.close()
    }
  }

  // 2. Phone 390x844 (touch): lower height, peeking edge, no step buttons, zero page sideways scroll
  for (const mode of ['light', 'dark']) {
    const app = await buildFixture({ mode })
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      colorScheme: mode,
      reducedMotion: 'reduce',
      isMobile: true,
      hasTouch: true,
    })
    const page = await context.newPage()
    page.setDefaultTimeout(15000)
    const errors = []
    page.on('pageerror', e => errors.push(e.message))
    try {
      await page.goto(`${app.url}/?modal=market&listing=board-demo`, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction(m => document.documentElement.dataset.theme === m, mode)
      await page.waitForFunction(() => {
        const imgs = [...document.querySelectorAll('.plugin-gallery .plugin-shot-img')]
        return imgs.length === 5 && imgs.every(i => i.complete && i.naturalWidth > 0)
      })
      await page.waitForTimeout(150)

      const pm = await page.evaluate(() => {
        const gal = document.querySelector('.plugin-gallery')
        const row = document.querySelector('.plugin-gallery-row')
        const imgs = [...document.querySelectorAll('.plugin-shot-img')]
        const steps = [...document.querySelectorAll('.plugin-gallery-step')]
        const r0 = imgs[0].getBoundingClientRect()
        const r1 = imgs[1].getBoundingClientRect()
        return {
          docOverflow: document.documentElement.scrollWidth > window.innerWidth,
          galleryHeight: gal.offsetHeight,
          rowScrollWidth: row.scrollWidth,
          rowClientWidth: row.clientWidth,
          firstHeight: r0.height,
          secondPeeks: r1.left < window.innerWidth - 10,
          anyStepDisplayed: steps.some(b => getComputedStyle(b).display !== 'none'),
        }
      })
      assert.equal(pm.docOverflow, false, `phone ${mode}: no page sideways scroll`)
      assert.ok(pm.galleryHeight <= 310, `phone ${mode}: compact filmstrip height (${pm.galleryHeight})`)
      assert.ok(pm.rowScrollWidth > pm.rowClientWidth + 100, `phone ${mode}: row scrolls horizontally`)
      assert.equal(pm.secondPeeks, true, `phone ${mode}: second screenshot edge peeks in`)
      assert.equal(pm.anyStepDisplayed, false, `phone ${mode}: step buttons hidden on touch phone`)
      assert.deepEqual(errors, [], `phone ${mode}: no page errors`)
    } finally {
      await context.close()
      await app.close()
    }
  }

  console.log('plugin-gallery-browser: ok')
} finally {
  await browser.close()
}
