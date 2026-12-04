// Browser verification and screenshots for provider parity:
// 1. First-run Welcome screen with OpenCode (Fireworks AI & OpenCode Go key entry)
// 2. Composer video-attachment hint when the sole recipient is on OpenCode
//
// Usage:
//   PARITY_EVIDENCE=<dir> LOAM_PLAYWRIGHT=<playwright/index.mjs> \
//     LOAM_CHROME=<chrome> node test/provider-parity-browser.mjs
import assert from 'node:assert/strict'
import { readFile, mkdir, writeFile } from 'node:fs/promises'
import { u4Fixture } from './release-u4-fixture.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.PARITY_EVIDENCE || `${process.env.TMPDIR}/provider-parity`
await mkdir(out, { recursive: true })

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  headless: true,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const source = await readFile('public/app.js', 'utf8')
const reports = []

function makeOpencodeProvider(connected = false, account = null) {
  return {
    id: 'opencode',
    name: 'OpenCode',
    connected,
    reason: connected ? null : 'Add a Fireworks API key or connect OpenCode Go',
    sign_in: null,
    capabilities: { video: false },
    login: connected
      ? { source: account === 'OpenCode Go' ? 'opencode-go' : 'fireworks', account, plan: account }
      : { source: 'none', account: null, plan: null },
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
        connected: connected && account !== 'OpenCode Go',
      },
      {
        id: 'opencode-go',
        name: 'OpenCode Go',
        kind: 'api-key',
        where: 'https://opencode.ai/console',
        description: 'OpenCode’s $10/month plan for open coding models.',
        connected: connected && account === 'OpenCode Go',
      },
    ],
  }
}

async function setupParityFixture({ fresh = true, opencodeConnected = false } = {}) {
  const app = await u4Fixture({ fresh })
  const json = (res, body, status = 200) => {
    res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' })
    res.end(JSON.stringify(body))
  }
  const providers = [
    { ...app.u4.providers[0], connected: false, capabilities: { video: false } },
    { ...app.u4.providers[1], connected: false, capabilities: { video: false } },
    { ...app.u4.providers[2], connected: false, capabilities: { video: true } },
    makeOpencodeProvider(opencodeConnected, opencodeConnected ? 'Fireworks' : null),
  ]
  const keyCalls = []
  app.routes['GET /v1/plugins/quick-actions'] = (req, res) => json(res, { actions: [] })
  app.routes['GET /v1/agent-availability'] = (req, res) => json(res, { agents: {} })
  app.routes['GET /v1/settings/composer'] = (req, res) => json(res, {})
  app.routes['GET /v1/providers'] = (req, res) => json(res, { providers })
  app.routes['PUT /v1/keys/fireworks'] = (req, res, url, raw) => {
    const body = JSON.parse(raw)
    keyCalls.push({ kind: 'fireworks', body })
    providers[3] = makeOpencodeProvider(true, 'Fireworks')
    json(res, { id: 'fireworks', set: true, checked: { ok: true, why: 'Fireworks accepted the key.' } })
  }
  app.routes['PUT /v1/providers/opencode/backends/opencode-go'] = (req, res, url, raw) => {
    const body = JSON.parse(raw)
    keyCalls.push({ kind: 'opencode-go', body })
    providers[3] = makeOpencodeProvider(true, 'OpenCode Go')
    json(res, { ok: true, backend: 'opencode-go', provider: providers[3] })
  }
  app.routes['GET /v1/limits'] = (req, res) => json(res, {
    attachment_max_bytes: 10 * 1024 * 1024,
    video_attachment_max_bytes: 50 * 1024 * 1024,
    attachment_types: [],
  })
  app.routes['PUT /v1/threads/t-opencode-video/attachments'] = (req, res) => {
    json(res, {
      attachments: [{
        id: 'att-vid-1',
        name: 'demo-clip.mp4',
        type: 'video/mp4',
        size: 2048,
        path: '/var/lib/loam/vault/90_ATTACHMENTS/demo-clip.mp4',
        root: 'vault',
        vault_path: '90_ATTACHMENTS/demo-clip.mp4',
      }],
    }, 201)
  }
  if (!fresh) {
    // Thread whose sole recipient (Iris) runs on OpenCode
    const ocAgent = { id: 'iris', name: 'Iris', emoji: '🌸', engine: 'opencode' }
    const gemAgent = { id: 'sprout', name: 'Sprout', emoji: '🌱', engine: 'antigravity' }
    const ocThread = {
      ...app.hello,
      id: 't-opencode-video',
      hello: false,
      title: 'Demo clip check',
      default: 'iris',
      members: [{ persona: 'iris', engine: 'opencode', model: 'fireworks-ai/deepseek-v4p1-flash', busy: false }],
      last: { author: 'iris', text: 'Send over the clip whenever you are ready.', at: new Date().toISOString() },
    }
    const ocRecord = {
      ...app.record,
      thread: ocThread,
      has_more: false,
      messages: [
        { id: 'm1', author: 'iris', kind: 'message', at: new Date().toISOString(), text: 'Send over the clip whenever you are ready.', steps: [] },
      ],
    }
    app.routes['GET /v1/agents'] = (req, res) => json(res, { agents: [ocAgent, gemAgent] })
    app.routes['GET /v1/threads'] = (req, res) => json(res, { threads: [ocThread], agents: [ocAgent, gemAgent] })
    app.routes['GET /v1/threads/events'] = (req, res) => {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(`: open ping=15000\n\ndata: ${JSON.stringify({ type: 'threads.snapshot', threads: [ocThread], agents: [ocAgent, gemAgent] })}\n\n`)
    }
    app.routes['GET /v1/threads/t-opencode-video'] = (req, res) => json(res, ocRecord)
    app.routes['GET /v1/threads/t-opencode-video/steps'] = (req, res) => json(res, { steps: [] })
    app.routes['GET /v1/threads/t-opencode-video/events'] = (req, res) => {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(`: open ping=15000\n\ndata: ${JSON.stringify({ type: 'thread.snapshot', thread: 't-opencode-video', turn: null })}\n\n`)
    }
  }
  return { app, providers, keyCalls }
}

try {
  for (const width of [390, 1440]) {
    for (const mode of ['light', 'dark']) {
      // 1. Welcome screen (collapsed + expanded OpenCode key entry + connected)
      const { app, keyCalls } = await setupParityFixture({ fresh: true, opencodeConnected: false })
      const errors = []
      const context = await browser.newContext({
        viewport: { width, height: width === 390 ? 844 : 960 },
        colorScheme: mode,
        serviceWorkers: 'block',
        reducedMotion: 'reduce',
      })
      await context.route('**/*', async (route) => {
        const url = new URL(route.request().url())
        if (url.origin !== app.url) return route.abort()
        if (url.pathname === '/app.js') {
          return route.fulfill({ contentType: 'text/javascript', body: source + '\nglobalThis.__parity={state,threads};' })
        }
        return route.continue()
      })
      const page = await context.newPage()
      page.on('pageerror', (e) => errors.push(e.message))
      page.on('response', (r) => { if (r.status() >= 400) errors.push(`${r.status()} ${r.url()}`) })
      page.on('console', (e) => { if (e.type() === 'error') errors.push(e.text()) })
      try {
        await page.goto(app.url)
        await page.locator('.welcome .welcome-providers').waitFor()
        const titles = await page.locator('.welcome .setrow-title').allTextContents()
        assert.deepEqual(titles, ['Claude', 'ChatGPT', 'Gemini', 'OpenCode'])
        const welcomeText = await page.locator('.welcome').innerText()
        assert.match(welcomeText, /Claude, ChatGPT, Gemini or OpenCode/)
        assert.doesNotMatch(welcomeText, /Claude Code|Codex|Antigravity/)
        assert.equal(await page.getByRole('button', { name: 'Meet your first agent' }).isDisabled(), true)
        await page.screenshot({ path: `${out}/welcome-collapsed-${width}-${mode}.png`, fullPage: true })
        console.log(`${width} ${mode}: welcome-collapsed`)

        // Open the OpenCode card
        const ocCard = page.locator('section.provider-sign-in[aria-label="OpenCode connection"]')
        await ocCard.getByRole('button', { name: 'Connect' }).click()
        await ocCard.locator('.welcome-keyflow').waitFor()
        const descText = await ocCard.locator('.welcome-backend-desc').innerText()
        assert.equal(descText, 'Pay-per-token open models, using your own Fireworks AI key.')
        assert.doesNotMatch(descText, /\bshared\b/i)
        await ocCard.scrollIntoViewIfNeeded()
        await page.screenshot({ path: `${out}/welcome-opencode-form-${width}-${mode}.png`, fullPage: true })
        console.log(`${width} ${mode}: welcome-opencode-form`)

        // Switch tabs Fireworks AI -> OpenCode Go -> Fireworks AI and connect
        await ocCard.getByRole('button', { name: 'OpenCode Go' }).click()
        await ocCard.locator('button[aria-pressed="true"]', { hasText: 'OpenCode Go' }).waitFor()
        await ocCard.getByRole('button', { name: 'Fireworks AI' }).click()
        await ocCard.locator('button[aria-pressed="true"]', { hasText: 'Fireworks AI' }).waitFor()
        await ocCard.locator('#provider-api-key').fill('fw_test_onboarding_key')
        await ocCard.getByRole('button', { name: 'Connect' }).click()
        await ocCard.getByText('✓ Connected').waitFor()
        assert.equal(keyCalls.length, 1)
        assert.deepEqual(keyCalls[0], { kind: 'fireworks', body: { values: { FIREWORKS_API_KEY: 'fw_test_onboarding_key' } } })
        assert.equal(await page.getByRole('button', { name: 'Meet your first agent' }).isDisabled(), false)
        if (mode === 'light') {
          await page.screenshot({ path: `${out}/welcome-opencode-connected-${width}-${mode}.png`, fullPage: true })
        }
        assert.deepEqual(errors, [])
        reports.push({ screen: 'welcome', width, mode, titles, keyCalls: keyCalls.length, errors })
      } finally {
        await context.close()
        await app.close()
      }

      // 2. Composer video-attachment hint on OpenCode
      const { app: chatApp } = await setupParityFixture({ fresh: false, opencodeConnected: true })
      const chatErrors = []
      const chatCtx = await browser.newContext({
        viewport: { width, height: width === 390 ? 844 : 960 },
        colorScheme: mode,
        serviceWorkers: 'block',
        reducedMotion: 'reduce',
      })
      await chatCtx.route('**/*', async (route) => {
        const url = new URL(route.request().url())
        if (url.origin !== chatApp.url) return route.abort()
        if (url.pathname === '/app.js') {
          return route.fulfill({ contentType: 'text/javascript', body: source + '\nglobalThis.__parity={state,threads};' })
        }
        return route.continue()
      })
      const chatPage = await chatCtx.newPage()
      chatPage.on('pageerror', (e) => chatErrors.push(e.message))
      chatPage.on('response', (r) => { if (r.status() >= 400) chatErrors.push(`${r.status()} ${r.url()}`) })
      chatPage.on('console', (e) => { if (e.type() === 'error') chatErrors.push(e.text()) })
      try {
        await chatPage.goto(chatApp.url)
        await chatPage.waitForFunction(() => globalThis.__parity?.state.agentsReady)
        await chatPage.getByText('Demo clip check').first().click()
        await chatPage.locator('[data-message-id="m1"]').waitFor()
        // Attach a video file through the real composer file input
        const fileInput = chatPage.locator('input[type="file"]').first()
        await fileInput.setInputFiles({
          name: 'demo-clip.mp4',
          mimeType: 'video/mp4',
          buffer: Buffer.from('00000018667479706d703432', 'hex'),
        })
        const chip = chatPage.locator('.attachment-chip.video-chip')
        await chip.waitFor()
        await chatPage.getByText('Iris cannot watch this video. The file stays in Files.').waitFor()
        const chipText = await chip.innerText()
        assert.match(chipText, /Iris cannot watch this video\. The file stays in Files\./)
        assert.doesNotMatch(chipText, /Gemini can watch/)
        await chatPage.screenshot({ path: `${out}/composer-video-opencode-${width}-${mode}.png` })
        console.log(`${width} ${mode}: composer-video-opencode`)
        assert.deepEqual(chatErrors, [])
        reports.push({ screen: 'composer-video', width, mode, chipText, errors: chatErrors })
      } finally {
        await chatCtx.close()
        await chatApp.close()
      }
    }
  }
  await writeFile(`${out}/parity-results.json`, JSON.stringify(reports, null, 2))
} finally {
  await browser.close()
}
