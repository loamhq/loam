// Core browser journey: open the Market from the desktop rail (preserving an
// unsaved thread draft) and Settings › Market on phone, search the catalog,
// inspect a listing, install it through the confirmation sheet, and install a
// listing offered on a Market card inside a chat reply.
import assert from 'node:assert/strict'
import { marketFixture, CARD_MESSAGES } from './market-fixture.mjs'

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
  for (const [width, mode] of [[1440, 'light'], [390, 'dark']]) {
    const wide = width >= 1100
    const app = await marketFixture({ mode, look: 'latte', cards: CARD_MESSAGES })
    app.routes['GET /v1/plugin-updates'] = (_, res) => json(res, { updates: [], held: [] })
    app.routes['GET /v1/cards'] = (_, res) => json(res, { cards: [] })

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

    try {
      await page.goto(`${app.url}/threads/a-quieter-week`, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction((m) => document.documentElement.dataset.theme === m, mode)
      const draft = page.locator('#draft')
      await draft.waitFor()

      if (wide) {
        // 1. Desktop rail Market entry opens directly (no Back to Settings) and preserves draft
        await draft.fill('Keep this draft across Market visits')
        await page.locator('.rail [data-rail-action="market"]').click()
        await page.locator('.market').waitFor()
        assert.equal(await page.locator('.market .backbtn', { hasText: 'Settings' }).count(), 0)
        await page.keyboard.press('Escape')
        await page.locator('.market').waitFor({ state: 'detached' })
        assert.equal(await draft.inputValue(), 'Keep this draft across Market visits')

        // Re-open Market from the rail to browse, search and install
        await page.locator('.rail [data-rail-action="market"]').click()
        await page.locator('.market').waitFor()
      } else {
        // Phone: return to Chats list -> Settings -> Market
        await page.locator('.tt-head button[aria-label^="Back"]').first().click()
        await page.getByRole('button', { name: 'Settings', exact: true }).click()
        await page.locator('.sheet.settings .setrow', { hasText: 'Market' }).first().click()
        await page.locator('.market').waitFor()
      }

      // 1b. Dense front page: Browse/Installed switch, no kind tabs, Extensions -> Apps -> ... -> Themes strip, no maker/downloads on front page
      await page.locator('.market-lead').waitFor()
      assert.equal(await page.locator('.market-kinds').count(), 0, `${width} ${mode}: kind tabs absent on front page`)
      assert.equal(await page.locator('.market-lead-by').count(), 0, `${width} ${mode}: maker absent on featured banner`)
      assert.equal(await page.locator('.market-dl').count(), 0, `${width} ${mode}: download counts absent on front page`)
      assert.deepEqual(
        await page.locator('.market-section-head h2').allTextContents(),
        ['Extensions', 'Apps', 'Agents', 'Skills', 'Themes'],
        `${width} ${mode}: section order`,
      )
      assert.ok(await page.locator('.market-section-theme .market-theme-strip .market-theme-card').count() >= 3)
      assert.equal(await page.locator('.market-switch button', { hasText: 'Browse' }).getAttribute('aria-pressed'), 'true')

      // 2. Search for "Habit" (dense rows) and open Habit wall listing
      const search = page.locator('.market-search input').first()
      await search.waitFor()
      await search.fill('Habit')
      await search.press('Enter')
      await page.locator('.market-rows .market-row-open', { hasText: 'Habit wall' }).first().click()
      await page.locator('.market-listing-head').getByText('Habit wall').waitFor()

      // 3. Install from the listing page through the confirmation sheet
      await page.locator('.market-listing-head .market-listing-acts button.market-act').first().click()
      const installSheet = page.locator('.market-install')
      await installSheet.waitFor()
      await installSheet.getByRole('button', { name: 'Install', exact: true }).click()
      await installSheet.locator('.market-install-done').waitFor()
      assert.equal(app.installed.has('habit-wall'), true, 'habit-wall installed on host')
      await installSheet.getByRole('button', { name: 'Done', exact: true }).click()
      await installSheet.waitFor({ state: 'detached' })

      // 3b. Switch to Installed view and verify the newly installed app appears
      await page.locator('.market .backbtn').first().click()
      await page.locator('.market-switch button', { hasText: 'Installed' }).click()
      await page.locator('.market-switch button[aria-pressed="true"]', { hasText: 'Installed' }).waitFor()
      assert.equal(await page.locator('.market-switch button', { hasText: 'Browse' }).getAttribute('aria-pressed'), 'false')
      await page.locator('.market-section-app .market-row-open', { hasText: 'Habit wall' }).waitFor()

      // Close Market and return to the thread with agent Market cards
      await page.locator('.market button.market-close').click()
      await page.locator('.market').waitFor({ state: 'detached' })
      if (!wide) {
        await page.goto(`${app.url}/threads/a-quieter-week`, { waitUntil: 'domcontentloaded' })
      }

      // 4. Click Install on the Pocket Sync card inside the agent's reply
      const pocketCard = page.locator('.market-card:not(.is-loading)', { hasText: 'Pocket Sync' }).first()
      await pocketCard.waitFor()
      await pocketCard.scrollIntoViewIfNeeded()
      await pocketCard.locator('button').filter({ hasText: 'Install' }).first().click()
      await installSheet.waitFor()
      await installSheet.getByRole('button', { name: 'Install', exact: true }).click()
      await installSheet.locator('.market-install-done').waitFor()
      assert.equal(app.installed.has('pocket-sync'), true, 'pocket-sync installed from reply card')
      await installSheet.getByRole('button', { name: 'Done', exact: true }).click()
      await installSheet.waitFor({ state: 'detached' })
      await pocketCard.getByText('Installed', { exact: true }).waitFor()

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
      assert.equal(overflow, false, `${width} ${mode}: horizontal overflow`)
      assert.deepEqual(errors, [], `${width} ${mode}: uncaught page errors`)
      console.log(`PASS journey-market ${width} ${mode}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
process.exit(0)
