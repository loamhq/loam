// Real-Chromium proof for "Ask my agent" on held/personal plugin updates across:
//   1. Activity › Waiting on you (first click, repeat click, error state, Keep my version)
//   2. Settings › Plugins › [plugin] (opens chat with draft, Settings close/back clean)
//   3. Settings › Market › personal-edited update sheet (closes sheet, opens chat with draft)
//
// Run:
//   LOAM_PLAYWRIGHT=.../playwright-core/index.mjs LOAM_CHROME=/usr/bin/chromium-headless-shell \
//     node test/plugin-update-ask-browser.mjs
import assert from 'node:assert/strict'
import http from 'node:http'
import fsp from 'node:fs/promises'
import path from 'node:path'
import { createApp } from '../src/server.js'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const CHROME = process.env.LOAM_CHROME || '/usr/bin/chromium-headless-shell'
const SHOT_DIR = process.env.LOAM_SHOT_DIR || ''

function jsonRes(res, status, obj) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
  res.end(JSON.stringify(obj))
}

function readJson(req) {
  return new Promise((resolve, reject) => {
    const chunks = []
    req.on('data', (c) => chunks.push(c))
    req.on('end', () => {
      const raw = Buffer.concat(chunks).toString('utf8')
      if (!raw) return resolve({})
      try { resolve(JSON.parse(raw)) } catch (e) { reject(e) }
    })
    req.on('error', reject)
  })
}

async function waitUntil(fn, label, timeout = 8000) {
  const end = Date.now() + timeout
  while (Date.now() < end) {
    if (await fn()) return
    await new Promise((r) => setTimeout(r, 60))
  }
  throw new Error(`Timed out waiting for: ${label}`)
}

async function startHarness() {
  const agents = [
    { id: 'ada', name: 'Ada', description: 'Lead fixture agent', starter: true },
    { id: 'bryn', name: 'Bryn', description: 'Attention fixture agent', starter: false },
  ]
  const plugin = {
    id: 'field-notes',
    key: 'yours:field-notes',
    name: 'Field Notes',
    layer: 'yours',
    effective: true,
    on: true,
    switch: 'plugin',
    api: 0,
    version: '1.0.5',
    kind: ['extension'],
    places: [],
    has: {},
    edited: true,
    updates_paused: true,
    description: 'Fixture plugin with a personal local edit and a newer Market version.',
    author: 'Maker',
    source: { kind: 'link', via: 'market', repo: 'example/field-notes', ref: 'v1.0.5', commit: '1111111111111111111111111111111111111111' },
    installed: { version: '1.0.5' },
    auto_update: false,
    guide: '# Field Notes\n\nKeep field observations beside your notes.\n',
  }
  const marketEntry = {
    id: 'field-notes',
    name: 'Field Notes',
    author: 'Maker',
    description: 'Keep field observations beside your notes.',
    kind: ['extension'],
    version: '1.0.6',
    repo: 'example/field-notes',
    ref: 'v1.0.6',
    link: 'https://github.com/example/field-notes/tree/v1.0.6',
    pinned_link: 'https://github.com/example/field-notes/tree/2222222222222222222222222222222222222222',
    installed: true,
  }
  const state = {
    attentionPersona: 'bryn',
    patchCalls: [],
    createdPersonas: [],
    failNextPatch: '',
    nextThread: 1,
    threads: [
      {
        id: 't-seed001',
        title: 'Morning check-in',
        archived: false,
        pinned: false,
        unread: 0,
        created: '2026-12-17T17:55:00Z',
        last: { author: 'ada', at: '2026-12-17T17:56:00Z', text: 'Ready whenever you are.' },
        members: [{ persona: 'ada', state: 'idle' }],
        default: 'ada',
      },
    ],
    pluginUpdates: {
      market_state: 'listed',
      checked: Math.floor(Date.parse('2026-12-17T17:00:00Z') / 1000),
      entries: { 'field-notes': marketEntry },
      plugins: {
        'field-notes': {
          via: 'market',
          version: '1.0.6',
          link: marketEntry.pinned_link,
          held: true,
          personal: true,
        },
      },
    },
    listStreams: new Set(),
    threadStreams: new Set(),
    appearance: {
      phone: { mode: 'light', size: 100, theme: 'latte', transition: 'instant', options: {} },
      desktop: { mode: 'light', size: 100, theme: 'latte', transition: 'instant', options: {} },
    },
  }

  function broadcastGlobal(event) {
    const line = `data: ${JSON.stringify(event)}\n\n`
    for (const s of state.listStreams) try { s.write(line) } catch {}
  }

  const broker = http.createServer(async (req, res) => {
    const u = new URL(req.url, 'http://127.0.0.1')
    const p = u.pathname
    if (p === '/up' || p === '/v1/health') return jsonRes(res, 200, { ok: true, configured: true })
    if (p === '/v1/owner' && req.method === 'GET') {
      return jsonRes(res, 200, { id: 'owner', name: 'Sam', accepts: ['owner', 'sam'], loam_version: '0.2.55' })
    }
    if (p === '/v1/system/persona' && req.method === 'GET') {
      return jsonRes(res, 200, { persona: state.attentionPersona })
    }
    if (p === '/v1/agents') return jsonRes(res, 200, { agents })
    if (p === '/v1/providers') return jsonRes(res, 200, { providers: [{ id: 'claude-code', name: 'Claude Code', connected: true }] })
    if (p === '/v1/agent-availability') return jsonRes(res, 200, { agents_can_run: true })
    if (p === '/v1/limits') return jsonRes(res, 200, { attachment_max_bytes: 10 * 1024 * 1024 })
    if (p === '/v1/settings/appearance') return jsonRes(res, 200, state.appearance)
    if (p === '/v1/settings/composer') return jsonRes(res, 200, { send_key: 'enter' })
    if (p === '/v1/settings/notifications') return jsonRes(res, 200, { level: 'everything', devices: [], vapid_public_key: '' })
    if (p === '/v1/notifications/subscriptions') return jsonRes(res, 200, { subscriptions: [] })
    if (p === '/v1/integrations/github') return jsonRes(res, 200, { connected: false, accounts: [] })
    if (p === '/v1/keys') return jsonRes(res, 200, { providers: [] })
    if (p === '/v1/update/releases' && req.method === 'GET') {
      return jsonRes(res, 200, { current_version: '0.2.55', seen_version: '0.2.55', banner: null, releases: [] })
    }
    if (p === '/v1/cards' && req.method === 'GET') return jsonRes(res, 200, { cards: [] })
    if (p === '/v1/activity') {
      return jsonRes(res, 200, { items: [], jobs: { slots: [], queue: [], landing: [] }, total: 0, next_offset: null })
    }
    if (p === '/v1/sessions/live') return jsonRes(res, 200, { sessions: [], box: null })
    if (p === '/v1/sessions/live/events') {
      res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache', connection: 'keep-alive' })
      state.listStreams.add(res)
      req.on('close', () => state.listStreams.delete(res))
      return
    }
    if (p === '/v1/live') return jsonRes(res, 200, { sessions: [], jobs: { slots: [], queue: [], landing: [] } })
    if (p === '/v1/plugins' && req.method === 'GET') {
      return jsonRes(res, 200, { plugins: [plugin] })
    }
    if (p === '/v1/plugins' && req.method === 'POST') {
      return jsonRes(res, 200, {
        installed: false,
        id: 'field-notes',
        name: 'Field Notes',
        version: '1.0.6',
        author: 'Maker',
        kind: ['extension'],
        description: marketEntry.description,
        source: { kind: 'link', via: 'market', repo: 'example/field-notes', url: marketEntry.pinned_link },
        replaces: { version: '1.0.5', edited: true, personal: true },
        declaration: { touches: {} },
        added: {},
        confirm: 'tok123',
      })
    }
    if (p === '/v1/plugins/field-notes' && req.method === 'GET') {
      return jsonRes(res, 200, { plugin })
    }
    if (p === '/v1/plugins/field-notes' && req.method === 'PATCH') {
      const body = await readJson(req)
      state.patchCalls.push(body)
      if (state.failNextPatch) {
        const msg = state.failNextPatch
        state.failNextPatch = ''
        return jsonRes(res, 409, { error: msg })
      }
      if (body.review === 'skip') {
        delete state.pluginUpdates.plugins['field-notes']
        broadcastGlobal({ type: 'plugin.updates', id: 'field-notes' })
        return jsonRes(res, 200, { skipped: body.version })
      }
      return jsonRes(res, 200, { offered: body.version })
    }
    if (p === '/v1/plugin-updates' && req.method === 'GET') {
      return jsonRes(res, 200, state.pluginUpdates)
    }
    if (p === '/v1/marketplace' && req.method === 'GET') {
      return jsonRes(res, 200, { state: 'listed', plugins: [marketEntry] })
    }
    if (p === '/v1/marketplace/field-notes' && req.method === 'GET') {
      return jsonRes(res, 200, {
        id: 'field-notes',
        name: 'Field Notes',
        version: '1.0.6',
        author: 'Maker',
        description: marketEntry.description,
        declaration: { touches: {} },
        readme: 'Keep field observations beside your notes.',
      })
    }
    if (p === '/v1/threads' && req.method === 'GET') {
      return jsonRes(res, 200, { threads: state.threads, agents })
    }
    if (p === '/v1/threads' && req.method === 'POST') {
      const body = await readJson(req)
      state.createdPersonas.push(body.persona ?? null)
      const persona = body.persona || 'bryn'
      const id = `t-ask${String(state.nextThread++).padStart(3, '0')}`
      const created = {
        id,
        title: 'New thread',
        archived: false,
        pinned: false,
        unread: 0,
        created: new Date().toISOString(),
        last: null,
        members: [{ persona, state: 'idle' }],
        default: persona,
        ordered_submissions: true,
      }
      state.threads.unshift(created)
      return jsonRes(res, 200, created)
    }
    if (p === '/v1/threads/events') {
      res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache', connection: 'keep-alive' })
      state.listStreams.add(res)
      req.on('close', () => state.listStreams.delete(res))
      res.write(`data: ${JSON.stringify({ type: 'threads.snapshot', threads: state.threads, agents })}\n\n`)
      return
    }
    const threadMatch = /^\/v1\/threads\/([^/]+)(\/events)?$/.exec(p)
    if (threadMatch) {
      const tid = decodeURIComponent(threadMatch[1])
      const found = state.threads.find((t) => t.id === tid) || state.threads[0]
      if (threadMatch[2] === '/events') {
        res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache', connection: 'keep-alive' })
        state.threadStreams.add(res)
        req.on('close', () => state.threadStreams.delete(res))
        res.write(`data: ${JSON.stringify({
          type: 'thread.snapshot',
          thread: tid,
          turn: null,
          turns: [],
          marks: [],
          pending: [],
          card_states: {},
          pending_cards: [],
          members: found?.members ?? [{ persona: 'bryn', state: 'idle' }],
        })}\n\n`)
        return
      }
      if (req.method === 'GET') {
        return jsonRes(res, 200, {
          thread: found,
          messages: [],
          has_more: false,
          card_states: {},
          pending_cards: [],
        })
      }
      if (req.method === 'DELETE') {
        state.threads = state.threads.filter((t) => t.id !== tid)
        return jsonRes(res, 200, { deleted: tid })
      }
    }
    return jsonRes(res, 200, {})
  })
  await new Promise((r) => broker.listen(0, '127.0.0.1', r))
  const brokerUrl = `http://127.0.0.1:${broker.address().port}`
  const { server } = createApp({
    config: { port: 0, host: '127.0.0.1', logLevel: 'off', brokerUrl, brokerToken: 'tok', appMedia: { dir: '/tmp' } },
  })
  await new Promise((r) => server.listen(0, '127.0.0.1', r))
  const appUrl = `http://127.0.0.1:${server.address().port}`
  return {
    appUrl,
    state,
    async close() {
      for (const s of state.listStreams) try { s.end() } catch {}
      for (const s of state.threadStreams) try { s.end() } catch {}
      await new Promise((r) => server.close(r))
      await new Promise((r) => broker.close(r))
    },
  }
}

async function shot(page, name) {
  if (!SHOT_DIR) return
  await fsp.mkdir(SHOT_DIR, { recursive: true })
  await page.screenshot({ path: path.join(SHOT_DIR, name) })
}

async function setTheme(page, mode) {
  await page.evaluate((m) => {
    document.documentElement.dataset.theme = m
  }, mode)
  await page.waitForTimeout(80)
}

async function run() {
  const harness = await startHarness()
  const browser = await chromium.launch({
    executablePath: CHROME,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
  })
  const expectedDraft = 'Can you review the Field Notes 1.0.6 plugin update against my local changes and show me what’s new before applying it?'
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', (e) => errors.push(e.message))

    await page.goto(harness.appUrl, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('.rail', { timeout: 8000 })
    await waitUntil(async () => (await page.locator('.rail-count').textContent().catch(() => '')) === '1', 'waiting badge = 1')

    // 1. Desktop: Activity › Waiting on you -> Ask my agent (first & repeat click)
    await page.click('button[aria-label="Activity, 1 waiting on you"]')
    await page.waitForSelector('.activity-waiting-plugin', { timeout: 8000 })
    await shot(page, 'activity-held-desktop-1440-light.png')
    await setTheme(page, 'dark')
    await shot(page, 'activity-held-desktop-1440-dark.png')
    await setTheme(page, 'light')

    await page.locator('.activity-waiting-plugin').getByRole('button', { name: 'Ask my agent', exact: true }).click()
    await waitUntil(async () => (await page.locator('.activity-page').count()) === 0, 'Activity closed on desktop')
    await page.waitForSelector('#draft', { timeout: 8000 })
    await waitUntil(async () => (await page.locator('#draft').inputValue()) === expectedDraft, 'composer pre-filled')
    assert.equal(harness.state.patchCalls.at(-1).review, 'ask')
    assert.equal(harness.state.patchCalls.at(-1).notify, false)
    assert.equal(new URL(page.url()).searchParams.get('modal'), null)
    // Attention persona (bryn) was picked over starter (ada)
    await waitUntil(async () => harness.state.createdPersonas.at(-1) === 'bryn', 'POST /v1/threads picked attention agent bryn')
    assert.equal(await page.locator('#draft').getAttribute('placeholder'), 'Message Bryn')
    await shot(page, 'chat-draft-desktop-1440-light.png')
    await setTheme(page, 'dark')
    await shot(page, 'chat-draft-desktop-1440-dark.png')
    await setTheme(page, 'light')

    // Repeat click from Activity works identically
    await page.click('button[aria-label="Activity, 1 waiting on you"]')
    await page.waitForSelector('.activity-waiting-plugin', { timeout: 8000 })
    await page.locator('.activity-waiting-plugin').getByRole('button', { name: 'Ask my agent', exact: true }).click()
    await waitUntil(async () => (await page.locator('.activity-page').count()) === 0, 'Activity closed on repeat click')
    await waitUntil(async () => (await page.locator('#draft').inputValue()) === expectedDraft, 'composer pre-filled on repeat click')
    assert.equal(harness.state.patchCalls.length, 2)
    console.log('PASS  1. activity_ask_my_agent_desktop_first_and_repeat')

    // 2. Desktop: Settings › Plugins › Field Notes -> Ask my agent
    await page.click('button[aria-label="Settings"]')
    await page.waitForSelector('.settings', { timeout: 8000 })
    await page.locator('.settings .setnav').getByRole('button', { name: 'Plugins', exact: true }).click()
    await page.waitForSelector('.plugin-row', { timeout: 8000 })
    await page.locator('.settings').getByRole('button', { name: 'About Field Notes', exact: true }).click()
    await page.waitForSelector('.plugin-updates', { timeout: 8000 })
    await shot(page, 'settings-plugin-desktop-1440-light.png')
    await setTheme(page, 'dark')
    await shot(page, 'settings-plugin-desktop-1440-dark.png')
    await setTheme(page, 'light')

    await page.locator('.plugin-updates').getByRole('button', { name: 'Ask my agent', exact: true }).click()
    await waitUntil(async () => (await page.locator('.settings').count()) === 0, 'Settings closed')
    await waitUntil(async () => (await page.locator('#draft').inputValue()) === expectedDraft, 'composer pre-filled from Settings > Plugins')
    assert.equal(new URL(page.url()).searchParams.get('modal'), null)
    // Verify Settings reopens and closes cleanly afterwards
    await page.click('button[aria-label="Settings"]')
    await page.waitForSelector('.settings', { timeout: 8000 })
    await page.click('button[aria-label="Close settings"]')
    await waitUntil(async () => (await page.locator('.settings').count()) === 0, 'Settings closes cleanly afterwards')
    console.log('PASS  2. settings_plugins_ask_my_agent_desktop')

    // 3. Desktop: Market -> personal-edited plugin update sheet -> Ask my agent
    await page.click('button[aria-label="Market"]')
    await page.waitForSelector('.market', { timeout: 8000 })
    await page.locator('.market-switch').getByRole('button', { name: 'Installed', exact: true }).click()
    await page.waitForSelector('.market-section-updates', { timeout: 8000 })
    await page.locator('.market-section-updates').getByRole('button', { name: 'Update Field Notes', exact: true }).click()
    await page.waitForSelector('.market-install', { timeout: 8000 })
    await waitUntil(async () => (await page.locator('.market-install').getByRole('button', { name: 'Ask my agent', exact: true }).count()) === 1, 'Market personal update sheet ready')
    await shot(page, 'market-sheet-desktop-1440-light.png')
    await setTheme(page, 'dark')
    await shot(page, 'market-sheet-desktop-1440-dark.png')
    await setTheme(page, 'light')

    await page.locator('.market-install').getByRole('button', { name: 'Ask my agent', exact: true }).click()
    await waitUntil(async () => (await page.locator('.market-install').count()) === 0, 'Market install sheet closed')
    await waitUntil(async () => (await page.locator('.market').count()) === 0, 'Market overlay closed')
    await waitUntil(async () => (await page.locator('#draft').inputValue()) === expectedDraft, 'composer pre-filled from Market')
    assert.equal(new URL(page.url()).searchParams.get('modal'), null)
    console.log('PASS  3. market_sheet_ask_my_agent_desktop')

    // 4. Desktop: Activity error state renders visibly on the card
    harness.state.failNextPatch = 'The local copy changed. Check for updates again.'
    await page.click('button[aria-label="Activity, 1 waiting on you"]')
    await page.waitForSelector('.activity-waiting-plugin', { timeout: 8000 })
    await page.locator('.activity-waiting-plugin').getByRole('button', { name: 'Ask my agent', exact: true }).click()
    await page.waitForSelector('.activity-waiting-plugin-error', { timeout: 8000 })
    assert.match(await page.locator('.activity-waiting-plugin-error').textContent(), /local copy changed/i)
    await shot(page, 'activity-error-desktop-1440-light.png')
    await setTheme(page, 'dark')
    await shot(page, 'activity-error-desktop-1440-dark.png')
    await setTheme(page, 'light')
    await page.click('button[aria-label="Close Activity"]')
    await waitUntil(async () => (await page.locator('.activity-page').count()) === 0, 'Activity closed')
    await context.close()
    console.log('PASS  4. activity_error_state_desktop')

    // 5. Phone 390x844: Activity -> Ask my agent (no tab bar inside chat, composer visible, Back returns cleanly)
    const phoneCtx = await browser.newContext({ viewport: { width: 390, height: 844 } })
    const phone = await phoneCtx.newPage()
    phone.on('pageerror', (e) => errors.push(e.message))
    await phone.goto(harness.appUrl, { waitUntil: 'domcontentloaded' })
    await phone.waitForSelector('.waiting-banner-main', { timeout: 8000 })
    await phone.locator('.waiting-banner-main').click()
    await phone.waitForSelector('.activity-waiting-plugin', { timeout: 8000 })
    await shot(phone, 'activity-held-phone-390-light.png')
    await setTheme(phone, 'dark')
    await shot(phone, 'activity-held-phone-390-dark.png')
    await setTheme(phone, 'light')

    await phone.locator('.activity-waiting-plugin').getByRole('button', { name: 'Ask my agent', exact: true }).click()
    await waitUntil(async () => (await phone.locator('.activity-screen').count()) === 0, 'phone Activity closed')
    await phone.waitForSelector('#draft', { timeout: 8000 })
    await waitUntil(async () => (await phone.locator('#draft').inputValue()) === expectedDraft, 'phone composer pre-filled')
    assert.equal(await phone.locator('.nav').count(), 0, 'no phone tab bar inside open chat')
    assert.equal(await phone.locator('#draft').isVisible(), true, 'composer visible on phone')
    await shot(phone, 'chat-draft-phone-390-light.png')
    await setTheme(phone, 'dark')
    await shot(phone, 'chat-draft-phone-390-dark.png')
    await setTheme(phone, 'light')

    // Back returns cleanly to Chats list with phone tab bar restored
    await phone.locator('.thread-head').getByRole('button', { name: /^Back\b/ }).click()
    await phone.waitForSelector('.nav', { timeout: 8000 })
    console.log('PASS  5. activity_ask_my_agent_phone_390')

    // 6. Phone 390x844: Settings › Plugins › Field Notes -> Ask my agent
    await phone.click('button[aria-label="Settings"]')
    await phone.waitForSelector('.settings', { timeout: 8000 })
    // Wait for /api/keys summary ("API keys for your plugins" under Connections) so we
    // also prove the Plugins row selector never collides with Connections' subtitle.
    await waitUntil(async () => (await phone.locator('.settings .setrow', { hasText: /API keys for your plugins/i }).count()) === 1, 'Connections subtitle loaded')
    await phone.locator('.settings .setrow', { has: phone.locator('.setrow-title', { hasText: /^Plugins$/ }) }).click()
    await phone.waitForSelector('.plugin-row', { timeout: 8000 })
    await phone.locator('.settings').getByRole('button', { name: 'About Field Notes', exact: true }).click()
    await phone.waitForSelector('.plugin-updates', { timeout: 8000 })
    await shot(phone, 'settings-plugin-phone-390-light.png')
    await setTheme(phone, 'dark')
    await shot(phone, 'settings-plugin-phone-390-dark.png')
    await setTheme(phone, 'light')

    await phone.locator('.plugin-updates').getByRole('button', { name: 'Ask my agent', exact: true }).click()
    await waitUntil(async () => (await phone.locator('.settings').count()) === 0, 'phone Settings closed')
    await waitUntil(async () => (await phone.locator('#draft').inputValue()) === expectedDraft, 'phone composer pre-filled from Settings > Plugins')
    assert.equal(await phone.locator('.nav').count(), 0, 'no phone tab bar inside chat from Settings')
    await phone.locator('.thread-head').getByRole('button', { name: /^Back\b/ }).click()
    await phone.waitForSelector('.nav', { timeout: 8000 })
    console.log('PASS  6. settings_plugins_ask_my_agent_phone_390')

    // 7. Phone 390x844: Settings › Market -> personal-edited sheet -> Ask my agent
    await phone.click('button[aria-label="Settings"]')
    await phone.waitForSelector('.settings', { timeout: 8000 })
    await phone.locator('.settings .market-door').click()
    await phone.waitForSelector('.market', { timeout: 8000 })
    await phone.locator('.market-switch').getByRole('button', { name: 'Installed', exact: true }).click()
    await phone.waitForSelector('.market-section-updates', { timeout: 8000 })
    await phone.locator('.market-section-updates').getByRole('button', { name: 'Update Field Notes', exact: true }).click()
    await phone.waitForSelector('.market-install', { timeout: 8000 })
    await waitUntil(async () => (await phone.locator('.market-install').getByRole('button', { name: 'Ask my agent', exact: true }).count()) === 1, 'phone Market personal sheet ready')
    await shot(phone, 'market-sheet-phone-390-light.png')
    await setTheme(phone, 'dark')
    await shot(phone, 'market-sheet-phone-390-dark.png')
    await setTheme(phone, 'light')

    await phone.locator('.market-install').getByRole('button', { name: 'Ask my agent', exact: true }).click()
    await waitUntil(async () => (await phone.locator('.market-install').count()) === 0, 'phone Market install closed')
    await waitUntil(async () => (await phone.locator('.market').count()) === 0, 'phone Market closed')
    await waitUntil(async () => (await phone.locator('#draft').inputValue()) === expectedDraft, 'phone composer pre-filled from Market')
    assert.equal(await phone.locator('.nav').count(), 0, 'no phone tab bar inside chat from Market')
    await phone.locator('.thread-head').getByRole('button', { name: /^Back\b/ }).click()
    await phone.waitForSelector('.nav', { timeout: 8000 })
    console.log('PASS  7. market_sheet_ask_my_agent_phone_390')

    // 8. Phone 390x844: Activity error state + Keep my version clears card cleanly
    harness.state.failNextPatch = 'The local copy changed. Check for updates again.'
    await phone.locator('.waiting-banner-main').click()
    await phone.waitForSelector('.activity-waiting-plugin', { timeout: 8000 })
    await phone.locator('.activity-waiting-plugin').getByRole('button', { name: 'Ask my agent', exact: true }).click()
    await phone.waitForSelector('.activity-waiting-plugin-error', { timeout: 8000 })
    await shot(phone, 'activity-error-phone-390-light.png')
    await setTheme(phone, 'dark')
    await shot(phone, 'activity-error-phone-390-dark.png')
    await setTheme(phone, 'light')

    await phone.locator('.activity-waiting-plugin').getByRole('button', { name: 'Keep my version', exact: true }).click()
    await waitUntil(async () => (await phone.locator('.activity-waiting-plugin').count()) === 0, 'Keep my version cleared card')
    await phoneCtx.close()
    console.log('PASS  8. activity_error_and_keep_my_version_phone_390')

    assert.deepEqual(errors, [], `unexpected page errors: ${errors.join('; ')}`)
    console.log('\nALL 8 CHROMIUM PLUGIN-UPDATE-ASK CHECKS PASSED')
  } finally {
    await browser.close()
    await harness.close()
  }
}

run().catch((err) => { console.error(err); process.exit(1) })
