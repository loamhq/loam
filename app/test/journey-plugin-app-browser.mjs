// Core browser journey: open a plugin app page (/x/field-notes/) from Apps,
// verify /loam-app.css tokens and /loam-app.js live theme sync inside the
// iframe, exercise window.loam.open() and window.loam.draft() host verbs, and
// reload the embedded app via App actions › Refresh (desktop 1440 & phone 390).
import assert from 'node:assert/strict'
import { oneProductFixture } from './one-product-fixture.mjs'
import { filesHost } from './files-host.js'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const json = (res, value, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' })
  res.end(JSON.stringify(value))
}

const APP_ROOT = '/x/field-notes/'
const STRICT_CSP = "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self' data:; img-src 'self' data:; connect-src 'self'; frame-ancestors 'self'"

const APP_HTML = `<!doctype html>
<html lang="en"><head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Field Notes</title>
  <link rel="stylesheet" href="/loam-app.css" />
  <script src="/loam-app.js"></script>
  <link rel="stylesheet" href="app.css" />
</head><body>
  <main>
    <h1 id="title">Field Notes</h1>
    <p id="theme-label"></p>
    <p id="mount-id"></p>
    <button type="button" id="open-file">Open plan note</button>
    <button type="button" id="start-draft">Ask Sprout</button>
  </main>
  <script src="app.js"></script>
</body></html>`

const APP_CSS = `body { margin: 0; padding: 24px; background: var(--paper-page); color: var(--paper-ink); font-family: var(--font-body); }
button { min-height: 44px; padding: 0 14px; font: inherit; }`

const APP_JS = `window.__mountId = Math.random().toString(36).slice(2)
document.getElementById('mount-id').textContent = window.__mountId
function paint(t) { document.getElementById('theme-label').textContent = t.look + ':' + t.mode + ':' + t.framed }
paint(loam.theme)
loam.onTheme(paint)
document.getElementById('open-file').addEventListener('click', (e) => loam.open({ file: 'Notes/plan.md' }, e))
document.getElementById('start-draft').addEventListener('click', () => loam.draft({ agent: 'sprout', text: 'Review the trail notes.' }))`

try {
  for (const [width, mode] of [[1440, 'light'], [390, 'dark']]) {
    const wide = width >= 1100
    const app = await oneProductFixture()
    const files = filesHost()
    for (const [k, handler] of Object.entries(files.routes)) {
      if (k.includes('/v1/files/')) app.routes[k] = handler
    }
    const appearance = {
      phone: { mode, theme: 'latte', size: 100 },
      desktop: { mode, theme: 'latte', size: 100 },
    }
    app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, appearance)
    app.routes['PATCH /v1/settings/appearance'] = (req, res, url, raw) => {
      const patch = JSON.parse(raw || '{}')
      for (const k of ['phone', 'desktop']) if (patch[k]) Object.assign(appearance[k], patch[k])
      json(res, appearance)
    }
    app.routes['GET /v1/plugins'] = (_, res) => json(res, { plugins: [] })
    app.routes['GET /v1/plugin-updates'] = (_, res) => json(res, { updates: [], held: [] })
    app.routes['GET /v1/cards'] = (_, res) => json(res, { cards: [] })
    const pluginRow = {
      name: 'Field Notes',
      url: APP_ROOT,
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
      created: '2026-12-12T16:00:00Z',
      icon: null,
      plugin: 'field-notes',
      on: true,
      state: 'running',
      description: 'Trail log plugin page.',
    }
    app.routes['GET /v1/apps'] = (_, res) => json(res, { apps: [pluginRow], sources: ['yours'] })
    app.routes['POST /v1/apps/open'] = (_, res) => json(res, { recorded: true })

    const context = await browser.newContext({
      viewport: { width, height: wide ? 900 : 844 },
      colorScheme: mode,
      reducedMotion: 'reduce',
      isMobile: !wide,
      hasTouch: !wide,
    })
    const page = await context.newPage()
    page.setDefaultTimeout(15000)
    const errors = []
    page.on('pageerror', (err) => errors.push(err.message))

    // Serve the throwaway plugin app at same-origin /x/field-notes/ under strict CSP
    await page.route('**/x/field-notes/**', (route) => {
      const p = new URL(route.request().url()).pathname
      if (p === APP_ROOT || p === `${APP_ROOT}index.html`) {
        return route.fulfill({ status: 200, contentType: 'text/html; charset=utf-8', headers: { 'content-security-policy': STRICT_CSP }, body: APP_HTML })
      }
      if (p === `${APP_ROOT}app.css`) {
        return route.fulfill({ status: 200, contentType: 'text/css; charset=utf-8', headers: { 'content-security-policy': STRICT_CSP }, body: APP_CSS })
      }
      if (p === `${APP_ROOT}app.js`) {
        return route.fulfill({ status: 200, contentType: 'text/javascript; charset=utf-8', headers: { 'content-security-policy': STRICT_CSP }, body: APP_JS })
      }
      return route.fulfill({ status: 404, body: 'not found' })
    })

    try {
      // 1. Open Apps and launch Field Notes
      await page.goto(`${app.url}/apps`, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction((m) => document.documentElement.dataset.theme === m, mode)
      await page.getByText('Field Notes', { exact: true }).first().click()

      const iframe = page.locator('iframe.apps-embed').first()
      await iframe.waitFor()
      const frame = page.frameLocator('iframe.apps-embed').first()
      await frame.locator('#theme-label').waitFor()
      await frame.locator('#theme-label').filter({ hasText: `latte:${mode}:true` }).waitFor()

      // Verify /loam-app.css provided real tokens inside the framed plugin page
      const tokens = await frame.locator('body').evaluate(() => {
        const s = getComputedStyle(document.documentElement)
        return {
          page: s.getPropertyValue('--paper-page').trim(),
          ink: s.getPropertyValue('--paper-ink').trim(),
          font: s.getPropertyValue('--font-body').trim(),
          theme: document.documentElement.dataset.theme,
        }
      })
      assert.ok(tokens.page.length > 0 && tokens.ink.length > 0 && tokens.font.length > 0, `expected Loam tokens: ${JSON.stringify(tokens)}`)
      assert.equal(tokens.theme, mode)

      // 2. Live theme sync: switching Loam's data-theme propagates into the framed app
      const nextMode = mode === 'light' ? 'dark' : 'light'
      await page.evaluate((m) => { document.documentElement.dataset.theme = m }, nextMode)
      await frame.locator('#theme-label').filter({ hasText: `latte:${nextMode}:true` }).waitFor()
      await page.evaluate((m) => { document.documentElement.dataset.theme = m }, mode)
      await frame.locator('#theme-label').filter({ hasText: `latte:${mode}:true` }).waitFor()

      // 3. App actions › Refresh reloads the same-origin plugin iframe
      const beforeMountId = (await frame.locator('#mount-id').textContent()).trim()
      await page.getByRole('button', { name: 'App actions', exact: true }).first().click()
      await page.getByRole('button', { name: 'Refresh', exact: true }).or(page.getByRole('menuitem', { name: 'Refresh', exact: true })).first().click()
      await page.waitForFunction((prev) => {
        const el = document.querySelector('iframe.apps-embed')
        const id = el?.contentDocument?.getElementById('mount-id')?.textContent?.trim()
        return Boolean(id && id !== prev)
      }, beforeMountId)

      // 4. Host verb loam.open({ file }) opens Notes/plan.md in Loam
      await frame.locator('#open-file').evaluate((btn) => btn.click())
      if (wide) {
        await page.locator('[data-panel="side"] .fs-preview').getByText('The plan').waitFor()
      } else {
        await page.waitForURL('**/files/vault/Notes/plan.md')
        await page.locator('.fs-preview').getByText('The plan').waitFor()
        await page.goBack({ waitUntil: 'domcontentloaded' })
        await frame.locator('#start-draft').waitFor()
      }

      // 5. Host verb loam.draft({ agent, text }) opens a thread draft with prefilled textarea
      await frame.locator('#start-draft').evaluate((btn) => btn.click())
      const draft = page.locator('#draft').first()
      await draft.waitFor()
      await page.waitForFunction(() => document.querySelector('#draft')?.value === 'Review the trail notes.')

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
      assert.equal(overflow, false, `${width} ${mode}: horizontal overflow`)
      assert.deepEqual(errors, [], `${width} ${mode}: uncaught page errors`)
      console.log(`PASS journey-plugin-app ${width} ${mode}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
process.exit(0)
