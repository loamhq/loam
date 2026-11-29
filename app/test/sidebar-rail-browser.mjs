// Local app, fixture broker and local embeddable app server; no host services.
import assert from 'node:assert/strict'
import http from 'node:http'
import { once } from 'node:events'
import { mkdir, readFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'
import { filesHost } from './files-host.js'
import { row, readAnswer } from './fixtures/files-contract.js'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const out = process.env.SIDEBAR_RAIL_EVIDENCE
const before = process.argv.includes('--before') || process.env.SIDEBAR_RAIL_BEFORE === '1'
if (out) await mkdir(out, { recursive: true })
const prefix = before ? 'before-' : 'after-'

// Serve a tiny interactive app for verifying iframe survival across sidebar toggles.
let appHits = 0
const embedUrl = 'https://garden.example.com/'
const embedHtml = `<!doctype html><html><head><style>
  :root{color-scheme:light dark}
  body{font:18px system-ui;padding:32px;background:#faf8f4;color:#35352b}
  button{padding:12px 18px}
  @media(prefers-color-scheme:dark){body{background:#242722;color:#e4e7dc}}
</style></head><body>
  <h1>Garden</h1>
  <button id="bump" type="button">Bump</button>
  <span id="count">0</span>
  <script>
    let n = 0
    document.body.dataset.clicks = '0'
    document.querySelector('#bump').onclick = () => {
      n++
      document.body.dataset.clicks = String(n)
      document.querySelector('#count').textContent = String(n)
    }
  </script>
</body></html>`

let app
const content = http.createServer((req, res) => {
  const upstream = http.request(`${app.url}${req.url}`, { method: req.method, headers: req.headers }, answer => {
    res.writeHead(answer.statusCode, answer.headers)
    answer.pipe(res)
  })
  upstream.on('error', () => res.destroy())
  req.pipe(upstream)
})
content.listen(0, '127.0.0.1')
await once(content, 'listening')

const json = (res, body) => { res.writeHead(200, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)) }
const htmlFile = '<!doctype html><html><body><h1>Live HTML</h1></body></html>'
const appearance = { phone: { theme: 'latte', mode: 'light', size: 100 }, desktop: { theme: 'latte', mode: 'light', size: 100 } }
const catalog = [
  { name: 'Garden', url: embedUrl, owner: 'sprout', frame: true, source: 'yours', access: 'private', also_at: [] },
]
const source = await readFile(new URL('../public/app.js', import.meta.url), 'utf8')
const results = []

async function resetApp() {
  await app?.close()
  app = await oneProductFixture({ FILES_CONTENT_ORIGIN: `http://localhost:${content.address().port}` })
  const files = filesHost({ texts: { 'vault:Notes/plan.md': '# Plan\n\nKeep the header clean.' } })
  for (const [key, handler] of Object.entries(files.routes)) if (key.includes('/v1/files/')) app.routes[key] = handler
  const read = app.routes['GET /v1/files/read'], download = app.routes['GET /v1/files/download']
  app.routes['GET /v1/files/read'] = (req, res, url) =>
    url.searchParams.get('path') === 'Notes/page.html' ? json(res, readAnswer(row('vault', 'Notes/page.html'), htmlFile, 'sha256:html')) : read(req, res, url)
  app.routes['GET /v1/files/download'] = (req, res, url) => {
    if (url.searchParams.get('path') !== 'Notes/page.html') return download(req, res, url)
    res.writeHead(200, { 'content-type': 'application/octet-stream' }); res.end(htmlFile)
  }
  app.routes['GET /v1/settings/appearance'] = (req, res) => json(res, appearance)
  app.routes['GET /v1/apps'] = (req, res) => json(res, { apps: catalog, sources: ['yours'] })
}

const showButton = page => before
  ? page.getByRole('button', { name: 'Show sidebar', exact: true })
  : page.locator('.rail').getByRole('button', { name: 'Show sidebar', exact: true })

try {
  for (const width of [1180, 1440, 1920, 390]) {
    for (const mode of ['light', 'dark']) {
      await resetApp()
      appearance.phone = appearance.desktop = { theme: 'latte', mode, size: 100 }
      const phone = width < 1100
      const context = await browser.newContext({
        viewport: { width, height: phone ? 844 : 900 },
        colorScheme: mode,
        reducedMotion: 'reduce',
        hasTouch: phone,
        isMobile: phone,
      })
      await context.route('**/app.js', route =>
        route.fulfill({ contentType: 'text/javascript', body: source + '\nglobalThis.__rail = { state, panels, threads, page, registry, schedule };' }))
      await context.route('https://garden.example.com/**', route => {
        appHits++
        return route.fulfill({ contentType: 'text/html; charset=utf-8', body: embedHtml })
      })
      const page = await context.newPage()
      page.setDefaultTimeout(10000)
      const errors = []
      page.on('pageerror', err => errors.push(err.message))

      const shot = async name => {
        if (!out) return
        await page.evaluate(() => document.fonts.ready)
        await page.screenshot({ path: path.join(out, `${prefix}${name}-${width}-${mode}.png`), animations: 'disabled' })
      }

      try {
        await page.goto(app.url)
        await page.locator('.tt-row').first().waitFor()
        assert.equal(await page.locator('html').getAttribute('data-theme'), mode)

        if (phone) {
          assert.equal(await page.locator('.rail').count(), 0, 'phone has no rail')
          assert.equal(await page.locator('.showbar').count(), 0, 'phone has no showbar')
          await page.locator('.tt-row').nth(1).click()
          await page.locator('.tt-stream .tt-message').first().waitFor()
          await shot('phone-thread')
          assert.equal(errors.length, 0, errors.join('\n'))
          results.push({ width, mode, phone: true })
          console.log(`${before ? 'BEFORE' : 'PASS'} ${width} ${mode}`)
          continue
        }

        const main = page.locator('[data-panel="main"]')
        const side = page.locator('[data-panel="side"]')
        const rail = page.locator('.rail')

        // Open two threads in sequence so main's header carries a Back arrow.
        await page.locator('.listcol .tt-row').nth(1).click()
        await main.locator('.tt-stream').waitFor()
        await page.locator('.listcol .tt-row').first().click()
        await main.locator('.panel-history-back').waitFor()
        await main.locator('#draft').fill('Keep this draft across sidebar toggles')

        // Tag the live thread stream and measure header layout with sidebar open.
        const openMetrics = await page.evaluate(() => {
          const stream = document.querySelector('[data-panel="main"] .tt-stream')
          stream.__keptThread = 'yes'
          const pane = document.querySelector('[data-panel="main"]').getBoundingClientRect()
          const head = document.querySelector('[data-panel="main"] .chat-head')
          const back = document.querySelector('[data-panel="main"] .panel-history-back').getBoundingClientRect()
          const title = document.querySelector('[data-panel="main"] .chattitle, [data-panel="main"] .tt-title')?.getBoundingClientRect()
          return {
            paddingLeft: parseFloat(getComputedStyle(head).paddingLeft),
            backOffset: Math.round(back.left - pane.left),
            titleOffset: title ? Math.round(title.left - pane.left) : null,
          }
        })

        // Hide sidebar from the list column header.
        await page.locator('.listcol').getByTitle('Hide sidebar for a focused view').click()
        await page.locator('.desk.collapsed').waitFor()
        await showButton(page).waitFor()

        if (!before) {
          assert.equal(await main.locator('.showbar').count(), 0, 'main pane must not contain .showbar')
          assert.equal(await main.getByRole('button', { name: 'Show sidebar' }).count(), 0, 'main header must not contain Show sidebar')
          assert.equal(await rail.locator('.showbar').count(), 1, 'rail must contain Show sidebar')
          assert.equal(await rail.locator('.rail-foot button').count(), 2, '.rail-foot retains only Activity and Settings')
          assert.deepEqual(
            await rail.locator('.rail-foot button').evaluateAll(nodes => nodes.map(n => n.title)),
            ['Activity', 'Settings'],
          )

          const hiddenMetrics = await page.evaluate(() => {
            const pane = document.querySelector('[data-panel="main"]').getBoundingClientRect()
            const head = document.querySelector('[data-panel="main"] .chat-head')
            const back = document.querySelector('[data-panel="main"] .panel-history-back').getBoundingClientRect()
            const title = document.querySelector('[data-panel="main"] .chattitle, [data-panel="main"] .tt-title')?.getBoundingClientRect()
            const railBox = document.querySelector('.rail').getBoundingClientRect()
            const btn = document.querySelector('.rail .showbar')
            const btnBox = btn.getBoundingClientRect()
            const footBox = document.querySelector('.rail .rail-foot').getBoundingClientRect()
            const activityBox = document.querySelector('.rail .rail-foot .railround').getBoundingClientRect()
            const tabsBox = document.querySelector('.rail .rail-tabs').getBoundingClientRect()
            const cs = getComputedStyle(btn)
            return {
              keptThread: document.querySelector('[data-panel="main"] .tt-stream')?.__keptThread === 'yes',
              draft: document.querySelector('[data-panel="main"] #draft')?.textContent,
              paddingLeft: parseFloat(getComputedStyle(head).paddingLeft),
              backOffset: Math.round(back.left - pane.left),
              titleOffset: title ? Math.round(title.left - pane.left) : null,
              position: cs.position,
              titleAttr: btn.getAttribute('title'),
              ariaLabel: btn.getAttribute('aria-label'),
              insideRail: btnBox.left >= railBox.left && btnBox.right <= railBox.right && btnBox.top >= tabsBox.bottom && btnBox.bottom <= footBox.top + 1,
              width: btnBox.width,
              height: btnBox.height,
              matchesRailround: Math.abs(btnBox.width - activityBox.width) < 0.5 && Math.abs(btnBox.height - activityBox.height) < 0.5,
            }
          })

          assert.equal(hiddenMetrics.keptThread, true, 'hiding sidebar must not remount main thread')
          assert.equal(hiddenMetrics.draft, 'Keep this draft across sidebar toggles')
          assert.equal(hiddenMetrics.paddingLeft, openMetrics.paddingLeft, 'header padding-left unchanged when sidebar hidden')
          assert.equal(hiddenMetrics.backOffset, openMetrics.backOffset, 'Back arrow stays at its normal leading offset')
          assert.equal(hiddenMetrics.titleOffset, openMetrics.titleOffset, 'title stays at its normal offset')
          assert.notEqual(hiddenMetrics.position, 'absolute', 'rail control must not be absolutely positioned')
          assert.equal(hiddenMetrics.titleAttr, 'Show sidebar')
          assert.equal(hiddenMetrics.ariaLabel, 'Show sidebar')
          assert.equal(hiddenMetrics.insideRail, true, `Show sidebar geometry out of bounds: ${JSON.stringify(hiddenMetrics)}`)
          assert.equal(hiddenMetrics.matchesRailround, true, `Show sidebar size must match railround: ${JSON.stringify(hiddenMetrics)}`)
          assert.ok(hiddenMetrics.width >= 40 && hiddenMetrics.height >= 40, `target too small: ${JSON.stringify(hiddenMetrics)}`)
        }

        await shot('hidden')

        // Reopen sidebar from the rail control.
        await showButton(page).click()
        await page.waitForFunction(() => !document.querySelector('.desk').classList.contains('collapsed'))
        assert.equal(await page.locator('.showbar').count(), 0)
        assert.ok((await page.locator('.listcol').boundingBox()).width > 250)
        assert.equal(await page.evaluate(() => document.querySelector('[data-panel="main"] .tt-stream')?.__keptThread), 'yes', 'showing sidebar must not remount main thread')
        assert.equal(await main.locator('#draft').textContent(), 'Keep this draft across sidebar toggles')

        // Open a side panel: below 1700 it auto-tucks the sidebar; at 1920 hide manually.
        await page.evaluate(() => __rail.panels.openSide({ kind: 'thread', id: 'small-details' }))
        await side.locator('.tt-stream .tt-message').first().waitFor()
        if (width < 1700) {
          await page.locator('.desk.collapsed').waitFor()
          await showButton(page).waitFor()
          if (!before) {
            assert.equal(await main.locator('.showbar').count(), 0)
            assert.equal(await rail.locator('.showbar').count(), 1)
          }
          await shot('autotuck')
          await showButton(page).click()
          await page.waitForFunction(() => !document.querySelector('.desk').classList.contains('collapsed'))
          assert.equal(await page.locator('.showbar').count(), 0)
          assert.ok((await page.locator('.listcol').boundingBox()).width > 250)
          assert.equal(await side.count(), 1, 'side panel stays open after overriding auto-tuck')
          assert.equal(await page.evaluate(() => document.querySelector('[data-panel="main"] .tt-stream')?.__keptThread), 'yes')
          await shot('autotuck-revealed')
        } else {
          assert.equal(await page.locator('.desk').evaluate(n => n.classList.contains('collapsed')), false)
          await page.locator('.listcol').getByTitle('Hide sidebar for a focused view').click()
          await page.locator('.desk.collapsed').waitFor()
          await showButton(page).waitFor()
          if (!before) {
            assert.equal(await main.locator('.showbar').count(), 0)
            assert.equal(await rail.locator('.showbar').count(), 1)
          }
          await shot('side-hidden')
          await showButton(page).click()
          await page.waitForFunction(() => !document.querySelector('.desk').classList.contains('collapsed'))
          assert.equal(await page.locator('.showbar').count(), 0)
          assert.equal(await side.count(), 1)
          assert.equal(await page.evaluate(() => document.querySelector('[data-panel="main"] .tt-stream')?.__keptThread), 'yes')
        }
        await page.evaluate(() => __rail.panels.close())
        await side.waitFor({ state: 'detached' })

        // Verify an embedded app iframe in main is NOT remounted or reloaded across sidebar toggles.
        await page.locator('.rail-tabs [title="Apps"]').click()
        await page.locator('.listcol .apps-row').filter({ hasText: 'Garden' }).click()
        const iframe = main.locator('iframe[title="Garden"]')
        await iframe.waitFor()
        await iframe.contentFrame().locator('body[data-clicks="0"]').waitFor()
        await iframe.contentFrame().locator('#bump').evaluate(el => el.click())
        await iframe.contentFrame().locator('body[data-clicks="1"]').waitFor()
        const hitsBefore = appHits
        const appToolbarPaddingOpen = await page.evaluate(() => {
          const frame = document.querySelector('[data-panel="main"] iframe')
          frame.__keptApp = 'yes'
          const bar = document.querySelector('[data-panel="main"] .apps-toolbar')
          return parseFloat(getComputedStyle(bar).paddingInlineStart)
        })

        await page.locator('.listcol').getByTitle('Hide sidebar for a focused view').click()
        await page.locator('.desk.collapsed').waitFor()
        await showButton(page).waitFor()
        if (!before) {
          const appHidden = await page.evaluate(() => ({
            kept: document.querySelector('[data-panel="main"] iframe')?.__keptApp === 'yes',
            padding: parseFloat(getComputedStyle(document.querySelector('[data-panel="main"] .apps-toolbar')).paddingInlineStart),
            mainShowbar: document.querySelectorAll('[data-panel="main"] .showbar').length,
          }))
          assert.equal(appHidden.kept, true, 'hiding sidebar must not remount app iframe')
          assert.equal(appHidden.padding, appToolbarPaddingOpen, 'apps toolbar keeps normal leading padding')
          assert.equal(appHidden.mainShowbar, 0)
          assert.equal(appHits, hitsBefore, 'hiding sidebar must not reload app iframe')
          await iframe.contentFrame().locator('body[data-clicks="1"]').waitFor()
        }

        await showButton(page).click()
        await page.waitForFunction(() => !document.querySelector('.desk').classList.contains('collapsed'))
        assert.equal(await page.evaluate(() => document.querySelector('[data-panel="main"] iframe')?.__keptApp), 'yes', 'showing sidebar must not remount app iframe')
        assert.equal(appHits, hitsBefore, 'showing sidebar must not reload app iframe')
        await iframe.contentFrame().locator('body[data-clicks="1"]').waitFor()

        // Also check auto-tuck + rail reveal while an app is mounted in main.
        await page.evaluate(() => __rail.panels.openSide({ kind: 'thread', id: 'small-details' }))
        await side.locator('.tt-stream .tt-message').first().waitFor()
        if (width < 1700) {
          await page.locator('.desk.collapsed').waitFor()
          await showButton(page).click()
          await page.waitForFunction(() => !document.querySelector('.desk').classList.contains('collapsed'))
        }
        assert.equal(await page.evaluate(() => document.querySelector('[data-panel="main"] iframe')?.__keptApp), 'yes', 'auto-tuck reveal must not remount app iframe')
        assert.equal(appHits, hitsBefore, 'auto-tuck reveal must not reload app iframe')
        await iframe.contentFrame().locator('body[data-clicks="1"]').waitFor()
        await page.evaluate(() => __rail.panels.close())
        await side.waitFor({ state: 'detached' })

        // Verify live HTML file header has no stale collapsed indent.
        if (!before) {
          await page.evaluate(() => __rail.page.goFiles('vault', 'Notes/page.html', { isFile: true }))
          await main.locator('.fs-livehead').waitFor()
          const liveOpenPad = await main.locator('.fs-livehead').evaluate(n => parseFloat(getComputedStyle(n).paddingLeft))
          await page.locator('.listcol').getByTitle('Hide sidebar for a focused view').click()
          await page.locator('.desk.collapsed').waitFor()
          const liveHiddenPad = await main.locator('.fs-livehead').evaluate(n => parseFloat(getComputedStyle(n).paddingLeft))
          assert.equal(liveHiddenPad, liveOpenPad, 'live HTML header keeps normal padding when sidebar hidden')
          await showButton(page).click()
          await page.waitForFunction(() => !document.querySelector('.desk').classList.contains('collapsed'))
        }

        assert.equal(errors.length, 0, errors.join('\n'))
        results.push({ width, mode, passed: true })
        console.log(`${before ? 'BEFORE' : 'PASS'} ${width} ${mode}`)
      } finally {
        await context.close()
      }
    }
  }
} finally {
  await browser.close()
  await app?.close()
  content.close()
}
