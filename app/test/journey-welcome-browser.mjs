// Core browser journey: first-run Welcome screen with no connected provider,
// expanding OpenCode, connecting with a Fireworks API key, and continuing into
// the hello thread (phone 390 & desktop 1440, light & dark).
import assert from 'node:assert/strict'
import { u4Fixture } from './release-u4-fixture.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const json = (res, value, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' })
  res.end(JSON.stringify(value))
}

function makeOpencodeProvider(connected = false) {
  return {
    id: 'opencode',
    name: 'OpenCode',
    connected,
    reason: connected ? null : 'Add a Fireworks API key or connect OpenCode Go',
    sign_in: null,
    capabilities: { video: false },
    login: connected ? { source: 'fireworks', account: 'Fireworks', plan: 'Fireworks' } : { source: 'none', account: null, plan: null },
    models: connected ? [{ id: 'fireworks-ai/deepseek-v4p1-flash', name: 'DeepSeek V4.1 Flash', default: true }] : [],
    efforts: [],
    backends: [
      {
        id: 'fireworks',
        name: 'Fireworks AI',
        kind: 'shared-key',
        key_provider: 'fireworks',
        key_field: 'FIREWORKS_API_KEY',
        where: 'https://app.fireworks.ai/settings/users/api-keys',
        description: 'Pay-per-token open models, using your own Fireworks AI key.',
        connected,
      },
      {
        id: 'opencode-go',
        name: 'OpenCode Go',
        kind: 'api-key',
        where: 'https://opencode.ai/console',
        description: 'OpenCode’s $10/month plan for open coding models.',
        connected: false,
      },
    ],
  }
}

try {
  for (const [width, mode] of [[1440, 'light'], [390, 'dark']]) {
    const wide = width >= 1100
    const app = await u4Fixture({ fresh: true })
    const providers = [
      { ...app.u4.providers[0], connected: false },
      { ...app.u4.providers[1], connected: false },
      { ...app.u4.providers[2], connected: false },
      makeOpencodeProvider(false),
    ]
    const keyCalls = []
    const look = { mode, theme: 'latte', size: 100 }
    app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, { phone: look, desktop: look })
    app.routes['GET /v1/plugins'] = (_, res) => json(res, { plugins: [] })
    app.routes['GET /v1/plugin-updates'] = (_, res) => json(res, { updates: [], held: [] })
    app.routes['GET /v1/cards'] = (_, res) => json(res, { cards: [] })
    app.routes['GET /v1/update/releases'] = (_, res) => json(res, { releases: [], seen_version: '0.2.52', banner: null })
    app.routes['GET /v1/system/persona'] = (_, res) => json(res, { persona: 'iris', chosen: null, default: 'iris' })
    app.routes['GET /v1/agent-availability'] = (_, res) => json(res, { agents: {} })
    app.routes['GET /v1/settings/composer'] = (_, res) => json(res, {})
    app.routes['GET /v1/providers'] = (_, res) => json(res, { providers })
    app.routes['PUT /v1/keys/fireworks'] = (req, res, url, raw) => {
      const body = JSON.parse(raw || '{}')
      keyCalls.push(body)
      providers[3] = makeOpencodeProvider(true)
      json(res, { id: 'fireworks', set: true, checked: { ok: true, why: 'Fireworks accepted the key.' } })
    }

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
      await page.locator('.welcome .welcome-providers').waitFor()
      await page.waitForFunction((m) => document.documentElement.dataset.theme === m, mode)

      const titles = await page.locator('.welcome .setrow-title').allTextContents()
      assert.deepEqual(titles, ['Claude', 'ChatGPT', 'Gemini', 'OpenCode'])
      const meetBtn = page.getByRole('button', { name: 'Meet your first agent' })
      assert.equal(await meetBtn.isDisabled(), true, 'CTA disabled before any provider connects')

      // Expand OpenCode, enter a synthetic Fireworks key, connect
      const ocCard = page.locator('section.provider-sign-in[aria-label="OpenCode connection"]')
      await ocCard.getByRole('button', { name: 'Connect' }).click()
      await ocCard.locator('#provider-api-key').fill('fw_test_onboarding_key')
      await ocCard.getByRole('button', { name: 'Connect' }).click()
      await ocCard.getByText('✓ Connected').waitFor()
      assert.equal(keyCalls.length, 1)
      assert.deepEqual(keyCalls[0], { values: { FIREWORKS_API_KEY: 'fw_test_onboarding_key' } })
      assert.equal(await meetBtn.isDisabled(), false, 'CTA enables once a provider connects')

      // Click through into the hello thread
      await meetBtn.click()
      await page.locator('#draft').waitFor()
      assert.equal(await page.locator('.welcome').count(), 0, 'Welcome screen closes into hello thread')

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
      assert.equal(overflow, false, `${width} ${mode}: horizontal overflow`)
      assert.deepEqual(errors, [], `${width} ${mode}: uncaught page errors`)
      console.log(`PASS journey-welcome ${width} ${mode}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
process.exit(0)
