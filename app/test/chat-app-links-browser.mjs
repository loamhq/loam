// Real Chromium check for chat links to plugin apps (/x/<id>/…), sub-routes
// with query/hash, uninstalled plugin ids, and in-app Settings links at 390
// and 1440 in light and dark modes.
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'
import { filesHost } from './files-host.js'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.CHAT_APP_LINKS_EVIDENCE
const baseline = process.env.CHAT_APP_LINKS_BASELINE === '1'
if (out) await mkdir(out, { recursive: true })

const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}

const threadPath = '/threads/a-quieter-week'
const pluginRoot = '/x/property-preview/'
const pluginDeep = '/x/property-preview/listings/42?city=lisbon#results'
const missingPlugin = '/x/not-installed-app/'

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const reports = []
try {
  for (const width of [390, 1440]) {
    for (const mode of ['light', 'dark']) {
      const wide = width === 1440
      const app = await oneProductFixture()
      const context = await browser.newContext({
        viewport: { width, height: wide ? 900 : 844 },
        colorScheme: mode,
        hasTouch: !wide,
        isMobile: !wide,
        reducedMotion: 'reduce',
        serviceWorkers: 'block',
      })
      const errors = []
      const openCalls = []
      const resolveCalls = []
      const xRequests = []
      try {
        const host = filesHost()
        for (const [k, handler] of Object.entries(host.routes)) {
          if (k.includes('/v1/files/')) app.routes[k] = handler
        }
        app.routes['GET /v1/files/resolve'] = (req, res, url) => {
          const ref = url.searchParams.get('ref') || ''
          resolveCalls.push(ref)
          if (ref.startsWith('/x/') || ref.startsWith('/settings') || ref.startsWith('/?modal=')) {
            return json(res, { status: 'outside', ref, reason: 'outside Files’ roots.' })
          }
          return host.routes['GET /v1/files/resolve'](req, res, url)
        }
        const pluginRow = {
          name: 'Property Search',
          url: pluginRoot,
          also_at: [],
          source: 'yours',
          kind: 'plugin',
          owner: 'sprout',
          project: null,
          access: 'private',
          expires: null,
          shared_until: null,
          serves: 'plugin',
          frame: true,
          created: '2026-12-03T18:00:00Z',
          icon: null,
          plugin: 'property-preview',
          on: true,
          state: 'asleep',
        }
        app.routes['GET /v1/apps'] = (_, res) => json(res, { apps: [pluginRow], sources: ['yours'] })
        app.routes['POST /v1/apps/open'] = (req, res, url, body) => {
          const parsed = JSON.parse(body || '{}')
          openCalls.push(parsed)
          pluginRow.state = 'running'
          json(res, { recorded: true })
        }
        const appearance = { theme: 'latte', mode, size: 100, options: {} }
        app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, { phone: appearance, desktop: appearance })

        const fullSameOrigin = `${app.url}${pluginRoot}?view=map`
        const record = await app.f.api('GET', threadPath)
        const last = record.messages.find(m => m.id === 'm4')
        last.text = [
          `Your app is ready: [Property Search](${pluginRoot}) — or jump straight to [Lisbon listing 42](${pluginDeep}) or the [map view](${fullSameOrigin}).`,
          `If you try an old link like [Archived Prototype](${missingPlugin}), it should explain clearly that it isn’t installed.`,
          `You can also open [Settings › Plugins](/settings/plugins) or [Connections](/?modal=settings&section=connections).`,
        ].join('\n\n')
        app.routes[`GET /v1${threadPath}`] = (_, res) => json(res, record)

        await context.route('**/x/**', route => {
          const reqUrl = new URL(route.request().url())
          xRequests.push(reqUrl.pathname + reqUrl.search)
          const dark = mode === 'dark'
          const body = `<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  body { margin: 0; padding: 28px 24px; font: 16px/1.55 system-ui, sans-serif; background: ${dark ? '#1f231e' : '#faf8f4'}; color: ${dark ? '#e6eadc' : '#2c3128'}; }
  .pill { display: inline-block; padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; background: ${dark ? '#31382f' : '#e8ede4'}; color: ${dark ? '#c7d8be' : '#2e4a34'}; margin-bottom: 10px; }
  h1 { margin: 0 0 8px; font: 600 24px/1.2 Georgia, serif; }
  p { margin: 0 0 12px; max-width: 48ch; }
  code { font: 13px/1.4 ui-monospace, monospace; padding: 2px 6px; border-radius: 6px; background: ${dark ? '#2b3029' : '#efece6'}; }
</style>
<span class="pill">Plugin app</span>
<h1>Property Search</h1>
<p>Loaded inside Loam’s shell from <code id="route">${reqUrl.pathname}${reqUrl.search}</code><code id="hash"></code>.</p>
<script>document.getElementById('hash').textContent = location.hash</script>`
          return route.fulfill({ contentType: 'text/html; charset=utf-8', body })
        })

        const page = await context.newPage()
        page.setDefaultTimeout(10000)
        page.on('pageerror', err => errors.push(err.message))
        const settle = async () => {
          await page.evaluate(async () => {
            await document.fonts.ready
            await new Promise(requestAnimationFrame)
            await new Promise(requestAnimationFrame)
          })
          await page.waitForTimeout(80)
        }
        const shot = async (name) => {
          if (!out) return
          await settle()
          await page.screenshot({ path: path.join(out, `${baseline ? 'before' : 'after'}-${name}-${width}-${mode}.png`), animations: 'disabled' })
        }

        await page.goto(app.url + threadPath)
        const chat = page.locator('.tt-stream')
        const appLink = chat.getByRole('link', { name: 'Property Search', exact: true })
        await appLink.waitFor()
        await appLink.scrollIntoViewIfNeeded()
        await shot('thread')

        // 1. Tap/click the plugin app link.
        const firstOpen = baseline ? null : page.waitForResponse(r => r.url().includes('/api/apps/open') && r.request().method() === 'POST')
        if (wide) await appLink.click()
        else await appLink.tap()

        if (baseline) {
          // Baseline reproduces the bug: hits /api/files/resolve and shows the "outside Files’ roots" banner.
          await page.getByText(/outside Files/i).waitFor()
          assert.ok(resolveCalls.includes(pluginRoot), 'baseline fell through to /api/files/resolve')
          await shot('app-tap')
          reports.push({ width, mode, baseline: true, resolveCalls })
          console.log(`baseline ${width} ${mode}: reproduced outside Files' roots banner`)
          continue
        }

        const appPane = wide ? page.locator('[data-panel=side]') : page.locator('.apps-screen')
        const frame = appPane.frameLocator('iframe.apps-embed')
        await Promise.all([frame.getByRole('heading', { name: 'Property Search' }).waitFor(), firstOpen])
        assert.equal(await appPane.locator('iframe.apps-embed').getAttribute('src'), pluginRoot)
        assert.equal(await frame.locator('#route').innerText(), pluginRoot)
        assert.equal(resolveCalls.length, 0, 'plugin app link must not hit /api/files/resolve')
        assert.deepEqual(openCalls, [{ url: pluginRoot }], 'POST /api/apps/open wakes and records the app')
        if (wide) {
          assert.equal(new URL(page.url()).pathname, threadPath, 'desktop keeps the thread in main beside the side panel')
        } else {
          assert.equal(new URL(page.url()).pathname, '/apps', 'phone routes through /apps?url=...')
          assert.equal(new URL(page.url()).searchParams.get('url'), pluginRoot)
        }
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, `${width} ${mode} overflow on app`)
        await shot('app-open')

        // 2. Return to chat on phone so we can tap the sub-path link; on desktop chat stays visible beside side panel.
        if (!wide) {
          await appPane.getByRole('button', { name: /Back/ }).click()
          await appLink.waitFor()
        }

        const deepLink = chat.getByRole('link', { name: 'Lisbon listing 42', exact: true })
        const deepOpen = page.waitForResponse(r => r.url().includes('/api/apps/open') && r.request().method() === 'POST')
        if (wide) await deepLink.click()
        else await deepLink.tap()
        await Promise.all([frame.locator('#route').filter({ hasText: '/x/property-preview/listings/42?city=lisbon' }).waitFor(), deepOpen])
        assert.equal(await frame.locator('#hash').innerText(), '#results')
        assert.equal(await appPane.locator('iframe.apps-embed').getAttribute('src'), pluginDeep)
        assert.deepEqual(openCalls.at(-1), { url: pluginRoot }, 'sub-path link records canonical catalog url')

        if (!wide) {
          await appPane.getByRole('button', { name: /Back/ }).click()
          await appLink.waitFor()
        }

        // 3. Same-origin full URL plugin link also opens inside Loam's shell (no popup).
        const mapLink = chat.getByRole('link', { name: 'map view', exact: true })
        if (wide) await mapLink.click()
        else await mapLink.tap()
        await frame.locator('#route').filter({ hasText: '/x/property-preview/?view=map' }).waitFor()

        if (!wide) {
          await appPane.getByRole('button', { name: /Back/ }).click()
          await appLink.waitFor()
        }

        // 4. Tap link to an uninstalled plugin id -> plain message, not "outside Files' roots".
        const missingLink = chat.getByRole('link', { name: 'Archived Prototype', exact: true })
        if (wide) await missingLink.click()
        else await missingLink.tap()
        await appPane.getByText('This app isn’t installed on this Loam.', { exact: true }).waitFor()
        assert.equal(await appPane.locator('.apps-frame-name').innerText(), 'App not found')
        assert.equal(await appPane.locator('iframe.apps-embed').count(), 0)
        assert.equal(await page.getByText(/outside Files/i).count(), 0)
        assert.equal(resolveCalls.length, 0, 'uninstalled plugin link must never hit /api/files/resolve')
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, `${width} ${mode} overflow on missing app`)
        await shot('app-missing')

        if (!wide) {
          await appPane.getByRole('button', { name: /Back/ }).click()
          await appLink.waitFor()
        }

        // 5. In-app Settings links (/settings/plugins and /?modal=settings&section=connections) open Settings cleanly.
        const pluginsLink = chat.getByRole('link', { name: 'Settings › Plugins', exact: true })
        if (wide) await pluginsLink.click()
        else await pluginsLink.tap()
        await page.locator('.sheet.settings').waitFor()
        await page.waitForFunction(() => new URL(location.href).searchParams.get('section') === 'plugins')
        await page.keyboard.press('Escape')
        await page.locator('.sheet.settings').waitFor({ state: 'hidden' })

        const connLink = chat.getByRole('link', { name: 'Connections', exact: true })
        if (wide) await connLink.click()
        else await connLink.tap()
        await page.locator('.sheet.settings').waitFor()
        await page.waitForFunction(() => new URL(location.href).searchParams.get('section') === 'connections')
        await page.keyboard.press('Escape')
        await page.locator('.sheet.settings').waitFor({ state: 'hidden' })

        // 6. Direct navigation to /apps?url=%2Fx%2Fnot-installed-app%2F shows "App not found" in the pane header and keeps the sidebar Apps list clean.
        await page.goto(`${app.url}/apps?url=${encodeURIComponent(missingPlugin)}`)
        await page.locator('.apps-empty').getByText('This app isn’t installed on this Loam.', { exact: true }).waitFor()
        assert.equal(await page.locator('.apps-frame-name').innerText(), 'App not found')
        if (wide) {
          assert.equal(await page.locator('.apps-list .apps-notice').count(), 0, 'Apps list must not show a false error banner')
          await page.locator('.apps-list').getByText('Property Search', { exact: true }).waitFor()
        }
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, `${width} ${mode} overflow on direct missing app`)
        await shot('missing-app')

        assert.equal(resolveCalls.length, 0)
        assert.deepEqual(errors, [])
        reports.push({ width, mode, openCalls: openCalls.length, xRequests, errors })
        console.log(`${width} ${mode} passed`)
      } finally {
        await context.close()
        await app.close()
      }
    }
  }
  if (out) await writeFile(path.join(out, `${baseline ? 'before' : 'after'}.json`), JSON.stringify(reports, null, 2) + '\n')
} finally {
  await browser.close()
}
