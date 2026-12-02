// Desktop main navigation Market entry and unchanged phone layout in Chromium.
// Run with LOAM_PLAYWRIGHT and LOAM_CHROME; set MARKET_RAIL_EVIDENCE to write screenshots.
// Pass --before (against a checkout before this change) to capture baseline screenshots.
import assert from 'node:assert/strict'
import { mkdir, readFile } from 'node:fs/promises'
import path from 'node:path'
import { marketFixture } from './market-fixture.mjs'
import { installListedTheme, LISTED_THEMES } from './listed-themes.mjs'
import { inspectColourFamilies } from '../tools/colour-families.mjs'
import { auditControls, assertControls } from './control-style-guard.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const out = process.env.MARKET_RAIL_EVIDENCE
const before = process.argv.includes('--before') || process.env.MARKET_RAIL_BEFORE === '1'
if (out) await mkdir(out, { recursive: true })
const prefix = before ? 'before-' : 'after-'
const source = await readFile(new URL('../public/app.js', import.meta.url), 'utf8')

async function openApp({ width, mode, look }) {
  const app = await marketFixture({ mode, look })
  if (LISTED_THEMES.includes(look)) await installListedTheme(app, look)
  const phone = width < 1100
  const context = await browser.newContext({
    viewport: { width, height: phone ? 844 : 900 },
    colorScheme: mode,
    reducedMotion: 'reduce',
    hasTouch: phone,
    isMobile: phone,
  })
  await context.route('**/app.js', route =>
    route.fulfill({ contentType: 'text/javascript', body: source + '\nglobalThis.__mr={page,state,schedule};' }))
  const page = await context.newPage()
  page.setDefaultTimeout(12000)
  const errors = []
  page.on('pageerror', err => errors.push(err.message))
  await page.goto(app.url)
  await page.locator('.tt-row').first().waitFor()
  await page.waitForFunction(expected => document.documentElement.dataset.theme === expected, mode)
  await page.waitForFunction(expected => document.documentElement.dataset.look === expected, look)
  const shot = async name => {
    if (!out) return
    await page.evaluate(() => document.fonts.ready)
    await page.waitForTimeout(80)
    await page.screenshot({ path: path.join(out, `${prefix}${name}.png`), animations: 'disabled' })
  }
  return {
    app,
    page,
    errors,
    shot,
    close: async () => {
      await context.close()
      await app.close()
    },
  }
}

const sideways = page => page.evaluate(() => document.documentElement.scrollWidth > innerWidth)

try {
  // 1. Desktop 1440: default theme (Latte) + second theme (Foundry) + Plain, light & dark.
  for (const look of ['latte', 'foundry', 'plain']) {
    for (const mode of ['light', 'dark']) {
      const { page, errors, shot, close } = await openApp({ width: 1440, mode, look })
      const label = `${look} 1440 ${mode}`
      try {
        // Open a thread so the desktop workspace has real content and an unsaved draft.
        await page.locator('.listcol .tt-row').first().click()
        await page.locator('[data-panel="main"] .tt-stream').waitFor()
        await page.locator('[data-panel="main"] #draft').fill('Keep this draft across Market visits')
        await page.evaluate(() => { document.querySelector('[data-panel="main"] .tt-stream').__kept = 'yes' })

        const rail = page.locator('.rail')
        assert.deepEqual(await rail.locator('.rail-tabs .railtab').allTextContents(), ['Chats', 'Files', 'Apps'], `${label}: three places stay in .rail-tabs`)
        assert.deepEqual(await rail.locator('.rail-foot button').evaluateAll(ns => ns.map(n => n.title)), ['Activity', 'Settings'], `${label}: .rail-foot keeps Activity and Settings`)

        if (look === 'latte') await shot(`desktop-1440-${mode}-open`)
        if (look === 'foundry') await shot(`foundry-1440-${mode}-open`)

        if (!before) {
          const marketBtn = rail.locator('.rail-actions [data-rail-action="market"]')
          await marketBtn.waitFor()
          assert.equal(await marketBtn.textContent(), 'Market', `${label}: Market button label`)
          assert.equal(await marketBtn.getAttribute('aria-label'), 'Market', `${label}: aria-label`)
          assert.equal(await marketBtn.getAttribute('aria-expanded'), 'false', `${label}: initially collapsed`)

          // Verify position below the three places & separator, above the rail foot, and visually quieter.
          const metrics = await page.evaluate(() => {
            const tabsBox = document.querySelector('.rail .rail-tabs').getBoundingClientRect()
            const sep = document.querySelector('.rail .rail-sep')
            const sepBox = sep.getBoundingClientRect()
            const btn = document.querySelector('.rail .rail-actions [data-rail-action="market"]')
            const btnBox = btn.getBoundingClientRect()
            const footBox = document.querySelector('.rail .rail-foot').getBoundingClientRect()
            const filesTab = [...document.querySelectorAll('.rail .rail-tabs .railtab')].find(n => n.title === 'Files')
            const btnStyle = getComputedStyle(btn)
            const filesStyle = getComputedStyle(filesTab)
            const btnSpanStyle = getComputedStyle(btn.querySelector('span'))
            const filesSpanStyle = getComputedStyle(filesTab.querySelector('span'))
            const btnSvg = btn.querySelector('svg').getBoundingClientRect()
            const filesSvg = filesTab.querySelector('svg').getBoundingClientRect()
            return {
              orderOk: tabsBox.bottom <= sepBox.top + 1 && sepBox.bottom <= btnBox.top + 1 && btnBox.bottom <= footBox.top + 1,
              width: btnBox.width,
              height: btnBox.height,
              marketColor: btnStyle.color,
              tabColor: filesStyle.color,
              marketWeight: Number(btnSpanStyle.fontWeight),
              tabWeight: Number(filesSpanStyle.fontWeight),
              marketIcon: Math.round(btnSvg.width),
              tabIcon: Math.round(filesSvg.width),
              borderRadius: btnStyle.borderRadius,
              tabRadius: filesStyle.borderRadius,
            }
          })
          assert.equal(metrics.orderOk, true, `${label}: Market sits below tabs+sep and above foot: ${JSON.stringify(metrics)}`)
          assert.ok(metrics.width >= 44 && metrics.height >= 44, `${label}: comfortable hit target: ${JSON.stringify(metrics)}`)
          assert.notEqual(metrics.marketColor, metrics.tabColor, `${label}: Market ink is a step quieter than primary tabs`)
          assert.ok(metrics.marketWeight < metrics.tabWeight, `${label}: Market label weight (${metrics.marketWeight}) lighter than tabs (${metrics.tabWeight})`)
          assert.ok(metrics.marketIcon < metrics.tabIcon, `${label}: Market icon (${metrics.marketIcon}) smaller than tabs (${metrics.tabIcon})`)
          assert.equal(metrics.borderRadius, metrics.tabRadius, `${label}: Market follows theme border-radius`)
          assertControls(await auditControls(page, '.rail .railtab, .rail .railround'))
          if (look === 'latte') assert.deepEqual(await page.evaluate(inspectColourFamilies), [], `${label}: colour families`)
          assert.equal(await sideways(page), false, `${label}: no sideways scroll`)

          // Click Market directly from the rail -> lands on Market front page with no "< Settings" back button.
          await marketBtn.click()
          await page.locator('.market-title').waitFor()
          assert.equal(await page.locator('.market-title').textContent(), 'Market', `${label}: landed on Market`)
          assert.equal(await page.locator('.market-back').count(), 0, `${label}: no Settings back button when opened from rail`)
          assert.equal(await page.evaluate(() => new URL(location.href).searchParams.get('modal')), 'market', `${label}: URL carries modal=market`)
          assert.equal(await marketBtn.getAttribute('aria-expanded'), 'true', `${label}: rail Market marked expanded`)
          if (look === 'latte') {
            await page.waitForFunction(() => [...document.querySelectorAll('.market-swatch')].every(n => n.querySelector('.theme-preview[data-look]') || n.querySelector('img')?.complete))
            await shot(`desktop-1440-${mode}-market`)
          }

          // Navigate into a listing and test Back button + Escape back to workspace.
          await page.locator('.market-theme-open').first().click()
          await page.locator('.market-listing-title').waitFor()
          assert.equal(await page.locator('.market-back').textContent(), 'Market', `${label}: inner listing Back returns to Market`)
          await page.locator('.market-back').click()
          await page.locator('.market-title').waitFor()
          assert.equal(await page.locator('.market-back').count(), 0, `${label}: back on front page has no Settings back button`)

          // Escape on front page closes Market, restores focus to Market rail button, and keeps thread + draft intact.
          await page.keyboard.press('Escape')
          await page.locator('.market').waitFor({ state: 'detached' })
          assert.equal(await page.evaluate(() => new URL(location.href).searchParams.get('modal')), null, `${label}: modal param cleared`)
          assert.equal(await page.evaluate(() => document.querySelector('[data-panel="main"] .tt-stream')?.__kept), 'yes', `${label}: thread stayed mounted`)
          assert.equal(await page.locator('[data-panel="main"] #draft').textContent(), 'Keep this draft across Market visits', `${label}: unsaved draft preserved`)
          assert.equal(await page.evaluate(() => document.activeElement?.getAttribute('data-rail-action')), 'market', `${label}: focus restored to Market button`)

          // Settings › Market still exists at the bottom of Settings and keeps "< Settings" back button.
          await rail.locator('.rail-foot .settings-utility').click()
          await page.locator('.settings .market-door').waitFor()
          const navRows = await page.locator('.setnav .navrow').allTextContents()
          assert.equal(navRows.at(-1).trim(), 'Market', `${label}: Settings › Market stays last in Settings`)
          await page.locator('.settings .market-door').click()
          await page.locator('.market-title').waitFor()
          assert.equal(await page.locator('.market-back').textContent(), 'Settings', `${label}: opened from Settings keeps Back to Settings`)
          await page.locator('.market-back').click()
          await page.locator('.sheet.settings').waitFor()
          await page.keyboard.press('Escape')
          await page.locator('.sheet.settings').waitFor({ state: 'detached' })
        }

        // Collapse sidebar and verify Market stays cleanly placed above Show sidebar and the foot.
        await page.locator('.listcol').getByTitle('Hide sidebar for a focused view').click()
        await page.locator('.desk.collapsed').waitFor()
        await rail.locator('.showbar').waitFor()
        if (look === 'latte') await shot(`desktop-1440-${mode}-collapsed`)
        if (look === 'foundry') await shot(`foundry-1440-${mode}-collapsed`)

        if (!before) {
          const collapsedOk = await page.evaluate(() => {
            const marketBox = document.querySelector('.rail .rail-actions [data-rail-action="market"]').getBoundingClientRect()
            const showBox = document.querySelector('.rail .showbar').getBoundingClientRect()
            const footBox = document.querySelector('.rail .rail-foot').getBoundingClientRect()
            return marketBox.bottom <= showBox.top + 1 && showBox.bottom <= footBox.top + 1
          })
          assert.equal(collapsedOk, true, `${label}: Market sits above Show sidebar and foot when collapsed`)
          // Clicking Market works with sidebar collapsed too.
          await rail.locator('.rail-actions [data-rail-action="market"]').click()
          await page.locator('.market-title').waitFor()
          await page.locator('.market-close').click()
          await page.locator('.market').waitFor({ state: 'detached' })
          assert.equal(await page.locator('.desk.collapsed').count(), 1, `${label}: sidebar stays collapsed after closing Market`)
        }

        assert.equal(errors.length, 0, `${label}: page errors: ${errors.join('\n')}`)
        console.log(`${before ? 'BEFORE' : 'PASS'} ${label}`)
      } finally {
        await close()
      }
    }
  }

  // 2. Phone 390: nothing moved; Market stays inside Settings only.
  for (const mode of ['light', 'dark']) {
    const { page, errors, shot, close } = await openApp({ width: 390, mode, look: 'latte' })
    const label = `phone 390 ${mode}`
    try {
      assert.equal(await page.locator('.rail').count(), 0, `${label}: phone has no rail`)
      assert.equal(await page.locator('.rail-actions').count(), 0, `${label}: phone has no rail-actions`)
      assert.equal(await page.locator('[data-rail-action="market"]').count(), 0, `${label}: phone has no Market rail action`)
      assert.deepEqual(await page.locator('.navpill .navbtn').allTextContents(), ['Chats', 'Files', 'Apps'], `${label}: phone navpill unchanged`)
      assert.equal(await sideways(page), false, `${label}: no sideways scroll`)
      await shot(`phone-390-${mode}`)

      // Market is still reached inside Settings on phone.
      await page.locator('.nav .settings-utility').click()
      await page.locator('.settings .market-door').waitFor()
      const rows = await page.locator('.settings .setrow-title').allTextContents()
      assert.equal(rows.at(-1).trim(), 'Market', `${label}: Market stays last row in Settings`)
      await page.locator('.settings .market-door').click()
      await page.locator('.market-title').waitFor()
      assert.equal(await page.locator('.market-back').textContent(), 'Settings', `${label}: phone Market returns to Settings`)
      assert.equal(errors.length, 0, `${label}: page errors: ${errors.join('\n')}`)
      console.log(`${before ? 'BEFORE' : 'PASS'} ${label}`)
    } finally {
      await close()
    }
  }
} finally {
  await browser.close()
}
