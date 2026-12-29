// Browser test for the before-install screen showing an inbound open-web
// declaration (`web_inbound`) and its one-line reason at phone (390) and
// desktop (1440), light and dark. When LOAM_SHOT_DIR is set, saves the four
// screenshots there.
import assert from 'node:assert/strict'
import { mkdirSync } from 'node:fs'
import path from 'node:path'
import { marketFixture, LISTINGS } from './market-fixture.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const json = (res, value, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' })
  res.end(JSON.stringify(value))
}

const REASON = 'Receives forwarded notes pushed from your phone.'
const PHONE_RELAY = {
  id: 'phone-relay',
  name: 'Phone Relay',
  author: 'Sam Rivera',
  kind: ['extension'],
  version: '1.0.0',
  description: 'Receives forwarded notes and links pushed from your phone.',
  link: 'https://github.com/sam-rivera/phone-relay/tree/v1.0.0/phone-relay',
  repo: 'sam-rivera/phone-relay',
  ref: 'v1.0.0',
  path: 'phone-relay',
  declaration: {
    touches: {
      network: [],
      record: 'none',
      memory: 'none',
      server: true,
      web_inbound: REASON,
    },
    overrides: [],
    page_code: false,
  },
}

const shotDir = process.env.LOAM_SHOT_DIR || ''
if (shotDir) mkdirSync(shotDir, { recursive: true })

try {
  for (const [width, mode] of [[390, 'light'], [390, 'dark'], [1440, 'light'], [1440, 'dark']]) {
    const wide = width >= 1100
    const app = await marketFixture({ mode, look: 'latte', listings: [PHONE_RELAY, ...LISTINGS] })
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
      await page.goto(`${app.url}/?modal=market&listing=phone-relay`, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction((m) => document.documentElement.dataset.theme === m, mode)
      await page.locator('.market-listing-head').getByText('Phone Relay').waitFor()
      await page.locator('.market-touches').getByText('Reachable from the open web without signing in').waitFor()
      await page.locator('.market-touches').getByText(REASON).waitFor()

      // Open the before-install confirmation sheet.
      await page.locator('.market-listing-head .market-listing-acts button.market-act').first().click()
      const sheet = page.locator('.market-install')
      await sheet.waitFor()
      await sheet.getByText('Before you say yes').waitFor()
      await sheet.getByText('Reachable from the open web without signing in').waitFor()
      await sheet.getByText(REASON).waitFor()
      assert.equal(await sheet.getByText('Sends nothing off your Loam').count(), 0)

      // No horizontal overflow
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
      assert.equal(overflow, false, `${width} ${mode}: no horizontal overflow`)

      if (shotDir) {
        const out = path.join(shotDir, `before-install-${width}-${mode}.png`)
        await page.screenshot({ path: out })
      }
      assert.deepEqual(errors, [], `${width} ${mode}: no page errors`)
    } finally {
      await context.close()
      await app.close()
    }
  }
  console.log('ok: web-inbound before-install screen verified at 390/1440 light/dark')
} finally {
  await browser.close()
}
