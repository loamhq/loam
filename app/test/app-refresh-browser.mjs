import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'
import { previewPage } from './fixtures/app-previews/pages.mjs'

const baseline = process.env.APP_REFRESH_BASELINE
const out = process.env.APP_REFRESH_EVIDENCE
const originalApps = baseline && execFileSync('git', ['show', `${baseline}:app/public/apps.js`], { encoding: 'utf8' })
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
if (out) await mkdir(out, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, args: ['--no-sandbox'] })

const fieldNotes = '/x/field-notes/'
const wakingPath = '/x/waking/'
const gardenURL = 'https://garden.example.com/'
const json = (res, value) => { res.writeHead(200, { 'content-type': 'application/json' }); res.end(JSON.stringify(value)) }

function appHtml(title, loadNum, route) {
  return previewPage(1)
    .replace('<strong>Atlas-bench</strong>', `<strong>${title}</strong>`)
    .replace(
      /<h1>.*?<\/h1>/,
      `<h1>${title}</h1><div id="load-meta" data-load="${loadNum}" data-route="${route}">Load #${loadNum} · ${route}</div>`,
    )
    .replace(
      '<span class="pill">Take a look around ↗</span>',
      `<button id="subroute-link" class="pill" type="button" onclick="location.replace('${fieldNotes}entries/42?view=detail')">Open entry 42</button>`,
    )
    .replace(
      '</style>',
      `@media(max-width:720px){header{padding:18px 22px}nav{gap:10px}nav span{display:none}main{padding:28px 22px}h1{font-size:44px}.hero,.cards{grid-template-columns:1fr;gap:16px}.art{height:240px}}
       @media(prefers-color-scheme:dark){body{background:#222c26;color:#e9e7d6}header{border-color:#ffffff22}nav,p{color:#c1c6b7}.art,.card{background:#2d3930;color:#e9e7d6;border-color:#ffffff22}button{background:#3a4b3c}}
       #load-meta{font-size:13px;margin:0 0 12px;opacity:.75}a.pill{text-decoration:none}</style>`,
    )
}

try {
  for (const width of [390, 1440]) for (const mode of ['light', 'dark']) {
    const phone = width === 390, look = { theme: 'latte', mode, size: 100 }
    const app = await oneProductFixture({}, { appMedia: { resolve: async item => ({ url: item.url }) } })
    const context = await browser.newContext({
      viewport: { width, height: phone ? 844 : 900 },
      colorScheme: mode,
      isMobile: phone,
      hasTouch: phone,
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
      permissions: ['clipboard-read', 'clipboard-write'],
    })
    try {
      let wakingState = 'starting'
      let sameOriginLoads = 0
      let crossOriginLoads = 0
      let wakingLoads = 0

      app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, { phone: look, desktop: look })
      app.routes['GET /v1/apps'] = (_, res) => json(res, {
        sources: ['yours', 'installed'],
        apps: [
          { name: 'Garden', url: gardenURL, also_at: [], owner: 'sprout', source: 'yours', kind: 'site', access: 'private', frame: true },
          { name: 'Field notes', url: fieldNotes, kind: 'plugin', source: 'installed', access: 'private', on: true, state: 'running' },
          { name: 'Waking HTTP', url: '/x/waking-http/', kind: 'plugin', source: 'installed', access: 'private', on: true, state: 'running' },
          { name: 'Waking', url: wakingPath, kind: 'plugin', source: 'installed', access: 'private', on: true, state: wakingState },
        ],
      })
      app.routes['POST /v1/apps/open'] = (_, res) => json(res, { ok: true })

      await context.route(url => url.pathname.startsWith(fieldNotes), route => {
        sameOriginLoads += 1
        const u = new URL(route.request().url())
        route.fulfill({ contentType: 'text/html', body: appHtml('Field notes', sameOriginLoads, u.pathname + u.search) })
      })
      await context.route(url => url.pathname.startsWith(wakingPath), route => {
        wakingLoads += 1
        const u = new URL(route.request().url())
        route.fulfill({ contentType: 'text/html', body: appHtml('Waking', wakingLoads, u.pathname + u.search) })
      })
      await context.route('https://garden.example.com/**', route => {
        crossOriginLoads += 1
        const u = new URL(route.request().url())
        route.fulfill({ contentType: 'text/html', body: appHtml('Garden', crossOriginLoads, u.pathname + u.search) })
      })
      if (originalApps) {
        await context.route(`${app.url}/apps.js`, route => route.fulfill({ contentType: 'text/javascript', body: originalApps }))
      }

      const page = await context.newPage()
      const pageErrors = [], consoleErrors = []
      page.on('pageerror', error => pageErrors.push(error.message))
      page.on('console', msg => {
        if (msg.type() === 'error' && !msg.text().startsWith('Failed to load resource:')) consoleErrors.push(msg.text())
      })
      page.setDefaultTimeout(8000)

      const button = (name, scope = page) => scope.getByRole('button', { name, exact: true })
      const main = phone ? page.locator('.apps-screen') : page.locator('[data-panel=main]')
      const side = page.locator('[data-panel=side]')
      const actions = page.getByRole('dialog', { name: 'App actions', exact: true })
      const openActions = async scope => { await button('App actions', scope).click(); await actions.waitFor() }
      const shot = async name => {
        if (!out) return
        await page.evaluate(() => document.fonts.ready)
        await page.screenshot({ path: join(out, `${baseline ? 'before' : 'after'}-${name}-${width}-${mode}.png`), animations: 'disabled' })
      }

      await page.goto(app.url)
      const shellMarker = await page.evaluate(() => { window.__shellMarker = 'alive-' + Math.random(); return window.__shellMarker })
      await button('Apps').click()
      await button('Open Field notes').click()
      await main.frameLocator('.apps-embed').locator('#load-meta').waitFor()
      if (phone) await page.locator('.nav').waitFor({ state: 'hidden' })

      // Open App actions menu and capture before/after screenshot.
      await openActions(main)
      assert.equal(await actions.getAttribute('data-menu-layout'), phone ? 'sheet' : 'anchored')
      await shot('menu')

      if (!baseline) {
        const menuLabels = await actions.locator('.setrow').evaluateAll(nodes => nodes.map(n => n.textContent.trim()))
        assert.deepEqual(menuLabels, ['Refresh', 'Open in browser', 'Copy link'])

        // Verify color-scheme stays synced to theme mode.
        assert.equal(await main.locator('.apps-embed').evaluate(n => getComputedStyle(n).colorScheme), mode)

        // Close menu first, navigate inside the same-origin app to a sub-route, mutate local state, then Refresh.
        await page.keyboard.press('Escape'); await actions.waitFor({ state: 'detached' })
        const mainFrame = main.frameLocator('.apps-embed')
        await mainFrame.locator('#subroute-link').evaluate(el => el.click())
        await mainFrame.locator('#load-meta[data-route="/x/field-notes/entries/42?view=detail"]').waitFor()
        const beforeLoad = Number(await mainFrame.locator('#load-meta').getAttribute('data-load'))
        const historyBefore = await page.evaluate(() => history.length)
        await mainFrame.locator('#counter').evaluate(el => el.click())
        assert.equal(await mainFrame.locator('#counter').textContent(), '1')

        await openActions(main)
        await button('Refresh', actions).click()
        await actions.waitFor({ state: 'detached' })

        // Verify same-origin reload happened, preserved the in-app sub-route, reset iframe JS state, and kept parent shell & history intact.
        await mainFrame.locator(`#load-meta[data-load="${beforeLoad + 1}"]`).waitFor()
        assert.equal(await mainFrame.locator('#load-meta').getAttribute('data-route'), '/x/field-notes/entries/42?view=detail')
        assert.equal(await mainFrame.locator('#counter').textContent(), '0 saved')
        assert.equal(await page.evaluate(() => window.__shellMarker), shellMarker)
        assert.equal(await page.evaluate(() => history.length), historyBefore)
        assert.equal(await main.locator('.apps-embed').evaluate(n => getComputedStyle(n).colorScheme), mode)

        // Verify Copy link and Open in browser still work cleanly (no regressions).
        await openActions(main)
        await button('Copy link', actions).click()
        await actions.getByRole('status').getByText('Copied', { exact: true }).waitFor()
        assert.equal(await page.evaluate(() => navigator.clipboard.readText()), app.url + fieldNotes)
        const popupPromise = page.waitForEvent('popup')
        await actions.getByRole('link', { name: 'Open in browser', exact: true }).click()
        const popup = await popupPromise
        assert.equal(popup.url(), app.url + fieldNotes)
        await popup.close()
        await actions.waitFor({ state: 'detached' })

        // Back returns cleanly to Apps list (and restores phone tab bar).
        await button('Back', main.locator('.apps-toolbar')).click()
        await main.locator('.apps-embed').waitFor({ state: 'detached' })
        await button('Open Field notes').waitFor()
        if (phone) await page.locator('.nav').waitFor({ state: 'visible' })

        // Waking server state (HTTP 503 -> 200 on Refresh): works on both phone and desktop.
        let failNextFieldNotes = true
        await context.route(url => url.pathname === '/x/waking-http/', route => {
          if (failNextFieldNotes) {
            failNextFieldNotes = false
            route.fulfill({ status: 503, contentType: 'text/html', body: '<!doctype html><body><p id="waking-msg">Plugin waking…</p></body>' })
          } else {
            wakingLoads += 1
            route.fulfill({ contentType: 'text/html', body: appHtml('Waking HTTP', wakingLoads, '/x/waking-http/') })
          }
        })
        await button('Open Waking HTTP').click()
        await main.frameLocator('.apps-embed').locator('#waking-msg').waitFor()
        await openActions(main)
        await button('Refresh', actions).click()
        await actions.waitFor({ state: 'detached' })
        await main.frameLocator('.apps-embed').locator('#load-meta[data-load="1"]').waitFor()
        await button('Back', main.locator('.apps-toolbar')).click()
        await button('Open Field notes').waitFor()

        if (!phone) {
          // Catalog-level starting/unavailable plugin state on desktop -> Refresh retries catalog and mounts iframe once running.
          await button('Open Waking').click()
          await main.locator('.apps-empty').getByText('Waking · Starting').waitFor()
          wakingState = 'running'
          await openActions(main)
          assert.deepEqual(
            await actions.locator('.setrow').evaluateAll(nodes => nodes.map(n => n.textContent.trim())),
            ['Refresh', 'Copy link'],
          )
          await button('Refresh', actions).click()
          await actions.waitFor({ state: 'detached' })
          await main.frameLocator('.apps-embed').locator('#load-meta').waitFor()
          await button('Back', main.locator('.apps-toolbar')).click()
          await button('Open Field notes').waitFor()
          // Cross-origin embedded app (https://garden.example.com/) reloads cleanly with zero errors.
          await button('Open Garden').click()
          const gardenFrame = main.frameLocator('.apps-embed')
          await gardenFrame.locator('#load-meta[data-load="1"]').waitFor()
          await gardenFrame.locator('#counter').evaluate(el => el.click())
          assert.equal(await gardenFrame.locator('#counter').textContent(), '1')

          await openActions(main)
          await button('Refresh', actions).click()
          await actions.waitFor({ state: 'detached' })
          await gardenFrame.locator('#load-meta[data-load="2"]').waitFor()
          assert.equal(await gardenFrame.locator('#counter').textContent(), '0 saved')

          // Desktop split view: main app (Field notes) + side app (Garden), then refresh side app only.
          await button('Open Field notes').click()
          await main.frameLocator('.apps-embed').locator('#load-meta').waitFor()
          const mainLoadBeforeSideRefresh = Number(await main.frameLocator('.apps-embed').locator('#load-meta').getAttribute('data-load'))
          await main.frameLocator('.apps-embed').locator('#counter').evaluate(el => el.click())
          assert.equal(await main.frameLocator('.apps-embed').locator('#counter').textContent(), '1')

          await page.getByRole('button', { name: 'Open Garden to the side', exact: true }).click()
          await side.frameLocator('.apps-embed').locator('#load-meta').waitFor()
          const sideLoadBefore = Number(await side.frameLocator('.apps-embed').locator('#load-meta').getAttribute('data-load'))

          await openActions(side)
          assert.deepEqual(
            await actions.locator('.setrow').evaluateAll(nodes => nodes.map(n => n.textContent.trim())),
            ['Refresh', 'Open in browser', 'Copy link', 'Open as the main panel', 'Swap the two panels', 'Close side panel'],
          )
          await shot('side-menu')
          await button('Refresh', actions).click()
          await actions.waitFor({ state: 'detached' })

          // Side iframe reloaded; main iframe stayed completely untouched.
          await side.frameLocator('.apps-embed').locator(`#load-meta[data-load="${sideLoadBefore + 1}"]`).waitFor()
          assert.equal(Number(await main.frameLocator('.apps-embed').locator('#load-meta').getAttribute('data-load')), mainLoadBeforeSideRefresh)
          assert.equal(await main.frameLocator('.apps-embed').locator('#counter').textContent(), '1')

          // Also refresh main app while a chat is open in the side panel; side chat stays intact and Back still works.
          await page.goto(`${app.url}/apps?url=${encodeURIComponent(fieldNotes)}&side=${encodeURIComponent(JSON.stringify({ kind: 'thread', id: 'a-quieter-week' }))}`)
          await main.frameLocator('.apps-embed').locator('#load-meta').waitFor()
          await side.locator('.tt-stream').waitFor()
          const mainLoadWithSideChat = Number(await main.frameLocator('.apps-embed').locator('#load-meta').getAttribute('data-load'))
          await openActions(main)
          await button('Refresh', actions).click()
          await actions.waitFor({ state: 'detached' })
          await main.frameLocator('.apps-embed').locator(`#load-meta[data-load="${mainLoadWithSideChat + 1}"]`).waitFor()
          assert.equal(await side.locator('.tt-stream').isVisible(), true)
          await button('Back', main.locator('.apps-toolbar')).click()
          await main.locator('.apps-embed').waitFor({ state: 'detached' })
        }
      } else if (!phone) {
        // Capture baseline side menu screenshot too.
        await page.keyboard.press('Escape'); await actions.waitFor({ state: 'detached' })
        await page.getByRole('button', { name: 'Open Garden to the side', exact: true }).click()
        await side.frameLocator('.apps-embed').locator('#load-meta').waitFor()
        await openActions(side)
        await shot('side-menu')
      }

      assert.deepEqual(pageErrors, [])
      assert.deepEqual(consoleErrors, [])
      console.log(`${width} ${mode} ${baseline ? 'baseline captured' : 'passed'}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
