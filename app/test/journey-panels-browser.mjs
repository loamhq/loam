// Core browser journey: desktop split panels, rail section switching without
// disturbing the open main thread/draft, left-rail Show/Hide sidebar toggle
// without remounting panes, reload restoring split state, and closing the side
// panel (1440 light and dark).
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

try {
  for (const mode of ['light', 'dark']) {
    const app = await oneProductFixture()
    const files = filesHost()
    for (const [k, handler] of Object.entries(files.routes)) {
      if (k.includes('/v1/files/')) app.routes[k] = handler
    }
    const look = { mode, theme: 'latte', size: 100 }
    app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, { phone: look, desktop: look })
    app.routes['GET /v1/plugins'] = (_, res) => json(res, { plugins: [] })
    app.routes['GET /v1/plugin-updates'] = (_, res) => json(res, { updates: [], held: [] })
    app.routes['GET /v1/cards'] = (_, res) => json(res, { cards: [] })
    app.routes['GET /v1/apps'] = (_, res) => json(res, { apps: [], sources: [] })

    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      colorScheme: mode,
      reducedMotion: 'reduce',
    })
    const page = await context.newPage()
    page.setDefaultTimeout(15000)
    const errors = []
    page.on('pageerror', (err) => errors.push(err.message))

    try {
      // 1. Open main thread and leave an unsaved draft
      await page.goto(`${app.url}/threads/a-quieter-week`, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction((m) => document.documentElement.dataset.theme === m, mode)
      const main = page.locator('[data-panel="main"]')
      const draft = main.locator('#draft')
      await draft.waitFor()
      await draft.fill('Keep this draft across rail and sidebar switches')

      // Mark the live textarea DOM node to prove it is never remounted
      await draft.evaluate((el) => { el.__panelIdentity = 'main-draft' })

      // 2. Switch rail to Files -> browse into Notes -> main thread & draft stay mounted
      await page.locator('.rail .railtab', { hasText: 'Files' }).click()
      await page.locator('.listcol').getByText('Your files', { exact: true }).click()
      await page.locator('.listcol .fs-name').getByText('Notes', { exact: true }).click()
      await page.locator('.listcol .fs-name').getByText('plan.md', { exact: true }).waitFor()
      assert.equal(await draft.inputValue(), 'Keep this draft across rail and sidebar switches')
      assert.equal(await draft.evaluate((el) => el.__panelIdentity), 'main-draft')

      // 3. Alt-click plan.md to open it in the side panel beside the live thread
      await page.locator('.listcol .fs-name').getByText('plan.md', { exact: true }).click({ modifiers: ['Alt'] })
      const side = page.locator('[data-panel="side"]')
      await side.locator('.side-heading strong', { hasText: 'plan.md' }).waitFor()
      await side.locator('.fs-preview').getByText('The plan').waitFor()
      assert.equal(await draft.inputValue(), 'Keep this draft across rail and sidebar switches')
      assert.equal(await draft.evaluate((el) => el.__panelIdentity), 'main-draft')

      // 4. Below 1700px the sidebar auto-tucks and Show sidebar lives in the left rail;
      //    toggling it open and closed never remounts main or side panes.
      const showSidebar = page.locator('.rail .showbar')
      await showSidebar.waitFor()
      await showSidebar.click()
      await page.locator('.listcol:not(.away)').waitFor()
      assert.equal(await draft.evaluate((el) => el.__panelIdentity), 'main-draft')
      await page.locator('.listcol button[title*="Hide sidebar"], .listcol button[aria-label*="Hide sidebar"]').first().click()
      await showSidebar.waitFor()
      assert.equal(await draft.evaluate((el) => el.__panelIdentity), 'main-draft')

      // 5. Reload restores both main thread and side file from the URL
      assert.ok(new URL(page.url()).searchParams.has('side'), 'URL carries side panel state')
      await page.reload({ waitUntil: 'domcontentloaded' })
      await main.locator('#draft').waitFor()
      await side.locator('.side-heading strong', { hasText: 'plan.md' }).waitFor()

      // 6. Close side panel returns to single pane
      await side.getByRole('button', { name: 'Close side panel', exact: true }).click()
      await side.waitFor({ state: 'detached' })
      assert.equal(new URL(page.url()).searchParams.has('side'), false, 'closing side clears ?side=')

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
      assert.equal(overflow, false, `1440 ${mode}: horizontal overflow`)
      assert.deepEqual(errors, [], `1440 ${mode}: uncaught page errors`)
      console.log(`PASS journey-panels 1440 ${mode}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
process.exit(0)
