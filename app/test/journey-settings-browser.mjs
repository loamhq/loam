// Core browser journey: open Settings (desktop modal & phone sheet), switch
// Appearance theme and mode, open an Agent profile and save a provider change,
// visit Connections and Plugins, and close cleanly returning to the workspace.
import assert from 'node:assert/strict'
import { profileHost } from './agent-profile-host.mjs'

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
    const app = await profileHost()
    const appearance = {
      phone: { mode, theme: 'latte', size: 100 },
      desktop: { mode, theme: 'latte', size: 100 },
    }
    const appearanceWrites = []
    app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, appearance)
    app.routes['PATCH /v1/settings/appearance'] = (req, res, url, raw) => {
      const body = JSON.parse(raw || '{}')
      appearanceWrites.push(body)
      for (const [k, patch] of Object.entries(body)) {
        if (appearance[k]) Object.assign(appearance[k], patch)
      }
      json(res, appearance)
    }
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
      await page.goto(app.url, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction((m) => document.documentElement.dataset.theme === m, mode)

      // 1. Open Settings
      await page.getByRole('button', { name: 'Settings', exact: true }).click()
      const settings = page.locator('.sheet.settings')
      await settings.waitFor()

      const openSection = async (name) => {
        if (wide) {
          await settings.locator('.setnav button', { hasText: name }).first().click()
        } else {
          // On phone, navigate back to Settings root if inside a sub-page
          const back = settings.locator('.backbtn')
          if (await back.count()) {
            await back.first().click()
            await back.waitFor({ state: 'detached' })
          }
          await settings.locator('.setrow', { hasText: name }).first().click()
        }
      }

      // 2. Appearance: switch theme Latte -> Plain -> Latte, and toggle mode
      await openSection('Appearance')
      const waitAppearancePatch = () => page.waitForResponse((r) => r.url().endsWith('/api/settings/appearance') && r.request().method() === 'PATCH' && r.ok())
      await Promise.all([waitAppearancePatch(), page.getByRole('button', { name: 'Plain', exact: true }).click()])
      await page.waitForFunction(() => document.documentElement.dataset.look === 'plain')
      await Promise.all([waitAppearancePatch(), page.getByRole('button', { name: 'Latte & Newspaper', exact: true }).click()])
      await page.waitForFunction(() => document.documentElement.dataset.look === 'latte')
      const oppositeMode = mode === 'light' ? 'Dark' : 'Light'
      await Promise.all([waitAppearancePatch(), page.getByRole('button', { name: oppositeMode, exact: true }).click()])
      await page.waitForFunction((want) => document.documentElement.dataset.theme === want, oppositeMode.toLowerCase())
      assert.ok(appearanceWrites.length >= 3, 'appearance switches persisted via PATCH')

      // 3. Agents: open Sprout profile, switch to its Settings tab, and change provider
      await openSection('Agents')
      await settings.locator('section[aria-label="Agents"] .setrow', { hasText: 'Sprout' }).first().click()
      await settings.getByRole('tab', { name: 'Settings', exact: true }).click()
      const providerSelect = settings.getByLabel('Provider', { exact: true })
      await providerSelect.waitFor()
      const waitProfilePatch = () => page.waitForResponse((r) => r.url().endsWith('/api/agents/sprout') && r.request().method() === 'PATCH' && r.ok())
      await Promise.all([waitProfilePatch(), providerSelect.selectOption('codex')])
      await page.waitForFunction(() => {
        const sel = document.querySelector('.sheet.settings select')
        return Boolean(sel && !sel.disabled && sel.value === 'codex')
      })
      assert.equal(await providerSelect.inputValue(), 'codex')
      await settings.locator('.backbtn').first().click()
      await settings.locator('section[aria-label="Agents"]').waitFor()

      // 4. Connections & Plugins load cleanly
      await openSection('Connections')
      await settings.getByText('Claude', { exact: false }).first().waitFor()
      await openSection('Plugins')
      await settings.getByText('Plugins', { exact: false }).first().waitFor()

      // 5. Close Settings cleanly
      if (wide) {
        await page.keyboard.press('Escape')
      } else {
        const back = settings.locator('.backbtn')
        await back.first().click()
        await back.waitFor({ state: 'detached' })
        await settings.getByRole('button', { name: /Close/ }).first().click()
      }
      await settings.waitFor({ state: 'detached' })

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
      assert.equal(overflow, false, `${width} ${mode}: horizontal overflow`)
      assert.deepEqual(errors, [], `${width} ${mode}: uncaught page errors`)
      console.log(`PASS journey-settings ${width} ${mode}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
process.exit(0)
