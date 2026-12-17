// Real-Chromium proof for Waiting on you in Activity, the shared top-of-Chats
// message slot, Settings > Notifications cleanup, and two-row agents paging.
//
// Run:
//   LOAM_PLAYWRIGHT=.../playwright-core/index.mjs LOAM_CHROME=/usr/bin/chromium-headless-shell \
//     node test/waiting-and-slot-browser.mjs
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

const DEMO_LINE_JS = `
export function activate(loam) {
  const { h, host } = loam.ui
  let hidden = false
  loam.places['thread.list.line'].add({
    id: 'demo-notice',
    render: (ctx) => {
      if (hidden) return null
      return h('div', { class: 'demo-plugin-line', 'data-ctx-height': String(ctx?.slot?.height ?? ''), style: {
        display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '10px',
        padding: '10px 12px', minHeight: '56px', border: '1px solid var(--paper-rule)',
        borderRadius: '10px', background: 'var(--paper-card)', color: 'var(--paper-ink)',
      } },
        h('span', { style: { fontWeight: '600', fontSize: '14px' }, text: 'Plugin notice · 4 new notes today' }),
        h('button', { type: 'button', class: 'demo-plugin-close', 'aria-label': 'Close plugin notice',
          style: { border: '0', background: 'transparent', color: 'var(--paper-ink-3)', cursor: 'pointer', fontSize: '18px', width: '36px', height: '36px' },
          text: '×', onclick: () => { hidden = true; host.schedule() } }))
    },
  })
}
`

async function startHarness() {
  const agents = Array.from({ length: 13 }, (_, i) => ({
    id: `agent-${i + 1}`,
    name: ['Ada', 'Bryn', 'Milo', 'Nora', 'Owen', 'Cleo', 'Ezra', 'Juno', 'Theo', 'Wren', 'Cora', 'Luka', 'Fern'][i],
    description: `Fixture agent ${i + 1}`,
    starter: i === 0,
  }))
  const threadId = 't-wait001'
  const state = {
    dismissedBannerIds: [],
    whatsNewSeen: '0.2.54',
    whatsNewBanner: { version: '0.2.55', at: '2026-12-16T10:00:00Z', from_version: '0.2.54' },
    whatsNewSeenCalls: 0,
    pendingCards: [
      {
        id: 'pc-test00001111',
        source: 'plugin',
        plugin: 'demo-mail',
        thread_id: threadId,
        thread_title: 'Morning check-in',
        persona: 'agent-1',
        title: 'Test approval: let Ada draft a reply?',
        kicker: 'Test card',
        html: '<div class="ask">Test approval: let Ada draft a reply?</div><div class="btns"><button class="btn primary" data-reply="Allow">Allow</button><button class="btn" data-reply="Decline">Decline</button></div>',
        status: 'pending',
        closed: false,
        created_at: '2026-12-17T18:00:00Z',
      },
    ],
    pluginUpdates: {
      market_state: 'listed',
      checked: Math.floor(Date.parse('2026-12-17T17:00:00Z') / 1000),
      entries: {},
      plugins: {
        'demo-reader': { via: 'market', version: '1.4.0', link: 'https://github.com/example/demo-reader/tree/abc', held: true },
        'demo-quiet': { via: 'market', version: '1.1.0', link: 'https://github.com/example/demo-quiet/tree/def', held: false },
      },
    },
    messages: [
      { id: 'm1', author: 'owner', at: '2026-12-17T17:55:00Z', text: 'Check my inbox' },
      { id: 'm2', author: 'agent-1', at: '2026-12-17T17:56:00Z', text: 'Waiting for your yes.' },
    ],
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

  function broadcastThread(event) {
    const line = `data: ${JSON.stringify(event)}\n\n`
    for (const s of state.threadStreams) try { s.write(line) } catch {}
  }

  const broker = http.createServer(async (req, res) => {
    const u = new URL(req.url, 'http://127.0.0.1')
    const p = u.pathname
    if (p === '/up' || p === '/v1/health') return jsonRes(res, 200, { ok: true, configured: true })
    if (p === '/v1/owner' && req.method === 'GET') {
      return jsonRes(res, 200, {
        id: 'owner',
        name: 'Sam',
        accepts: ['owner', 'sam'],
        loam_version: '0.2.55',
        ...(state.dismissedBannerIds.length ? { waiting_banner_dismissed: state.dismissedBannerIds } : {}),
      })
    }
    if (p === '/v1/owner/waiting-banner' && req.method === 'POST') {
      const body = await readJson(req)
      state.dismissedBannerIds = Array.isArray(body.ids) ? body.ids : []
      broadcastGlobal({ type: 'waiting.banner', dismissed_ids: state.dismissedBannerIds })
      return jsonRes(res, 200, { dismissed_ids: state.dismissedBannerIds })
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
    if (p === '/v1/plugins' && req.method === 'GET') {
      return jsonRes(res, 200, {
        plugins: [
          {
            id: 'demo-notice', key: 'yours:demo-notice', name: 'Demo Notice', layer: 'yours',
            effective: true, on: true, switch: 'plugin', api: 0, version: '1.0.0', kind: ['extension'],
            places: ['thread.list.line'], has: { page_main: true },
            files_base: '/api/plugins/demo-notice/files',
            source: { kind: 'link', via: 'market', repo: 'example/demo-notice', ref: 'v1.0.0', commit: 'aaaa1111aaaa1111aaaa1111aaaa1111aaaa1111' },
            installed: { version: '1.0.0' }, auto_update: true,
          },
          {
            id: 'demo-reader', key: 'yours:demo-reader', name: 'Demo Reader (fixture)', layer: 'yours',
            effective: true, on: true, switch: 'plugin', api: 0, version: '1.3.0', kind: ['extension'],
            places: [], has: {}, description: 'Fixture plugin with a held update asking for more access.',
            source: { kind: 'link', via: 'market', repo: 'example/demo-reader', ref: 'v1.3.0', commit: 'bbbb2222bbbb2222bbbb2222bbbb2222bbbb2222' },
            installed: { version: '1.3.0' }, auto_update: true,
          },
          {
            id: 'demo-quiet', key: 'yours:demo-quiet', name: 'Demo Quiet', layer: 'yours',
            effective: true, on: true, switch: 'plugin', api: 0, version: '1.0.0', kind: ['extension'],
            places: [], has: {}, description: 'Fixture plugin with an ordinary unheld update.',
            source: { kind: 'link', via: 'market', repo: 'example/demo-quiet', ref: 'v1.0.0', commit: 'cccc3333cccc3333cccc3333cccc3333cccc3333' },
            installed: { version: '1.0.0' }, auto_update: true,
          },
        ],
      })
    }
    if (p === '/v1/plugins/demo-notice/files/page/main.js') {
      res.writeHead(200, { 'content-type': 'text/javascript; charset=utf-8', 'cache-control': 'no-store' })
      return res.end(DEMO_LINE_JS)
    }
    if (p === '/v1/plugin-updates') return jsonRes(res, 200, state.pluginUpdates)
    const patchPlugin = /^\/v1\/plugins\/([^/]+)$/.exec(p)
    if (patchPlugin && req.method === 'PATCH') {
      const pid = decodeURIComponent(patchPlugin[1])
      const body = await readJson(req)
      if (body.review === 'skip') {
        delete state.pluginUpdates.plugins[pid]
        broadcastGlobal({ type: 'plugin.updates', id: pid })
        return jsonRes(res, 200, { skipped: body.version })
      }
      return jsonRes(res, 200, { plugin: { id: pid } })
    }
    if (p === '/v1/update/releases' && req.method === 'GET') {
      return jsonRes(res, 200, {
        current_version: '0.2.55',
        seen_version: state.whatsNewSeen,
        banner: state.whatsNewBanner,
        releases: [{ version: '0.2.55', latest: true, date: '2026-12-16', major: [{ title: 'Waiting on you', summary: 'Fixture release note.' }], small: [] }],
      })
    }
    if (p === '/v1/update/releases/seen' && req.method === 'POST') {
      state.whatsNewSeenCalls++
      state.whatsNewSeen = '0.2.55'
      state.whatsNewBanner = null
      broadcastGlobal({ type: 'update.whats_new', seen_version: '0.2.55', banner: null })
      return jsonRes(res, 200, { current_version: '0.2.55', seen_version: '0.2.55', banner: null, releases: [] })
    }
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
    if (p === '/v1/threads' && req.method === 'GET') {
      return jsonRes(res, 200, {
        threads: [{
          id: threadId, title: 'Morning check-in', archived: false, pinned: false, unread: 0,
          created: '2026-12-17T17:55:00Z', last: { author: 'agent-1', at: '2026-12-17T17:56:00Z', text: 'Waiting for your yes.' },
          members: [{ persona: 'agent-1', state: 'idle' }],
        }],
        agents,
      })
    }
    if (p === '/v1/threads/events') {
      res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache', connection: 'keep-alive' })
      state.listStreams.add(res)
      req.on('close', () => state.listStreams.delete(res))
      res.write(`data: ${JSON.stringify({
        type: 'threads.snapshot',
        threads: [{
          id: threadId, title: 'Morning check-in', archived: false, pinned: false, unread: 0,
          created: '2026-12-17T17:55:00Z', last: { author: 'agent-1', at: '2026-12-17T17:56:00Z', text: 'Waiting for your yes.' },
          members: [{ persona: 'agent-1', state: 'idle' }],
        }],
        agents,
      })}\n\n`)
      return
    }
    if (p === `/v1/threads/${threadId}` && req.method === 'GET') {
      return jsonRes(res, 200, {
        thread: { id: threadId, title: 'Morning check-in', members: [{ persona: 'agent-1', state: 'idle' }] },
        messages: state.messages,
        has_more: false,
        card_states: {},
        pending_cards: state.pendingCards.filter((c) => c.status === 'pending'),
      })
    }
    if (p === `/v1/threads/${threadId}/events`) {
      res.writeHead(200, { 'content-type': 'text/event-stream', 'cache-control': 'no-cache', connection: 'keep-alive' })
      state.threadStreams.add(res)
      req.on('close', () => state.threadStreams.delete(res))
      res.write(`data: ${JSON.stringify({
        type: 'thread.snapshot', thread: threadId, turn: null, turns: [], marks: [], pending: [],
        card_states: {}, pending_cards: state.pendingCards.filter((c) => c.status === 'pending'),
        members: [{ persona: 'agent-1', state: 'idle' }],
      })}\n\n`)
      return
    }
    if (p === '/v1/cards' && req.method === 'GET') {
      return jsonRes(res, 200, { cards: state.pendingCards.filter((c) => c.status === 'pending') })
    }
    const cardResolve = /^\/v1\/cards\/([^/]+)\/(respond|resolve)$/.exec(p)
    if (cardResolve && req.method === 'POST') {
      const cid = decodeURIComponent(cardResolve[1])
      const body = await readJson(req)
      const card = state.pendingCards.find((c) => c.id === cid)
      if (card) {
        card.status = 'answered'
        card.resolution = { status: 'answered', summary: body.text || body.summary || 'Allow' }
        const evt = { type: 'card.updated', thread: card.thread_id, card, pending_cards: state.pendingCards.filter((c) => c.status === 'pending') }
        broadcastGlobal(evt)
        broadcastThread(evt)
      }
      return jsonRes(res, 200, { ok: true, card, state: { status: 'answered', summary: body.text || 'Allow' } })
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
    broadcastGlobal,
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

async function waitPagerSettled(page, selector, expectedIndex) {
  await waitUntil(async () => {
    return page.evaluate(({ sel, idx }) => {
      const host = document.querySelector(sel)
      if (!host || host.getAttribute('data-pager-index') !== String(idx)) return false
      const track = host.querySelector('.pager-track')
      const target = track?.children?.[idx]
      if (!track || !target) return false
      return Math.abs(track.scrollLeft - target.offsetLeft) <= 2
    }, { sel: selector, idx: expectedIndex })
  }, `${selector} settled at page ${expectedIndex}`)
  await page.waitForTimeout(180)
}

async function setTheme(page, mode) {
  await page.evaluate((m) => { document.documentElement.dataset.theme = m }, mode)
  await page.waitForTimeout(220)
}

async function run() {
  const harness = await startHarness()
  const browser = await chromium.launch({
    executablePath: CHROME,
    args: ['--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage'],
  })
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
    const page = await context.newPage()
    await page.goto(harness.appUrl, { waitUntil: 'domcontentloaded' })

    // 1. Without opening Plugins, Activity rail button already shows count 2 (1 card + 1 held update; unheld update excluded).
    await waitUntil(async () => (await page.locator('.rail-count').textContent().catch(() => '')) === '2', 'rail count == 2 at startup')
    assert.equal(await page.locator('button[aria-label="Activity, 2 waiting on you"]').count(), 1)
    assert.equal(await page.locator('.settings-utility-dot').count(), 0)
    console.log('PASS  1. startup_waiting_count_includes_held_update_without_opening_plugins')

    // 2. Chats top slot has all 3 messages; Waiting on you is in front; hidden update banner is NOT marked seen.
    await page.waitForSelector('.demo-plugin-line', { state: 'attached', timeout: 8000 })
    await waitUntil(async () => (await page.locator('.chat-slot .pager-dot').count()) === 3, '3 pager dots')
    assert.equal(await page.locator('.chat-slot .pager-dot').count(), 3)
    assert.equal(await page.locator('.chat-slot').getAttribute('data-pager-index'), '0')
    assert.match(await page.locator('.waiting-banner-title').textContent(), /Waiting on you · 2/)
    assert.equal(harness.state.whatsNewSeenCalls, 0)

    // Verify plugin line received height 76 and sits centred inside the 76px slot without clipping.
    const ctxHeight = await page.locator('.demo-plugin-line').getAttribute('data-ctx-height')
    assert.equal(ctxHeight, '76')
    const heights = await page.evaluate(() => ({
      waiting: document.querySelector('.waiting-banner').offsetHeight,
      update: document.querySelector('.update-banner').offsetHeight,
      pluginSlot: document.querySelector('.chat-slot-plugin').offsetHeight,
    }))
    assert.ok(heights.waiting >= 74 && heights.update >= 74 && heights.pluginSlot >= 74, `Unexpected slot heights: ${JSON.stringify(heights)}`)
    assert.equal(heights.waiting, heights.update)
    assert.equal(heights.pluginSlot, heights.update)

    // Cycle all three pages via dots on desktop light & dark (for optional screenshots too)
    await waitPagerSettled(page, '.chat-slot', 0)
    await shot(page, 'fixture-chats-3pages-waiting-desktop-1440-light.png')
    await page.locator('.chat-slot .pager-dot').nth(1).click()
    await waitPagerSettled(page, '.chat-slot', 1)
    await shot(page, 'fixture-chats-3pages-second-desktop-1440-light.png')
    await page.locator('.chat-slot .pager-dot').nth(2).click()
    await waitPagerSettled(page, '.chat-slot', 2)
    await shot(page, 'fixture-chats-3pages-third-desktop-1440-light.png')
    assert.equal(harness.state.whatsNewSeenCalls, 0) // viewing behind or paging never marks Update seen
    await page.locator('.chat-slot .pager-dot').nth(0).click()
    await waitPagerSettled(page, '.chat-slot', 0)
    console.log('PASS  2. chat_slot_three_pages_dot_paging_and_hidden_not_marked_seen')

    // 3. Agents grid paginates at 2 rows on desktop 1440 (13 agents -> 2 pages: 10 + 3).
    await page.waitForSelector('.tt-personas-pager .pager-dot', { timeout: 8000 })
    assert.equal(await page.locator('.tt-personas-pager .pager-dot').count(), 2)
    await waitPagerSettled(page, '.tt-personas-pager', 0)
    await shot(page, 'fixture-agents-page1-desktop-1440-light.png')
    await page.locator('.tt-personas-pager .pager-dot').nth(1).click()
    await waitPagerSettled(page, '.tt-personas-pager', 1)
    await shot(page, 'fixture-agents-page2-desktop-1440-light.png')
    // Dark mode captures of desktop agents & 3-page slot
    await setTheme(page, 'dark')
    await shot(page, 'fixture-agents-page2-desktop-1440-dark.png')
    await page.locator('.tt-personas-pager .pager-dot').nth(0).click()
    await waitPagerSettled(page, '.tt-personas-pager', 0)
    await shot(page, 'fixture-agents-page1-desktop-1440-dark.png')
    await setTheme(page, 'light')
    console.log('PASS  3. agents_two_row_pagination_desktop_1440')

    // 4. Closing Waiting banner brings next page forward while Activity rail count stays 2; new item brings Waiting back as newest.
    await page.locator('.waiting-banner-close').click()
    await waitUntil(async () => (await page.locator('.waiting-banner').count()) === 0, 'waiting banner dismissed')
    assert.equal(await page.locator('.chat-slot .pager-dot').count(), 2)
    assert.equal(await page.locator('.rail-count').textContent(), '2')
    assert.equal(harness.state.dismissedBannerIds.length, 2)

    // New waiting card arrives via SSE -> Waiting banner returns as newest in front with count 3!
    const card2 = {
      id: 'pc-test00002222',
      source: 'plugin',
      plugin: 'demo-mail',
      thread_id: 't-wait001',
      thread_title: 'Morning check-in',
      persona: 'agent-1',
      title: 'Test approval #2',
      html: '<div class="ask">Test #2</div><div class="btns"><button class="btn primary" data-reply="OK">OK</button></div>',
      status: 'pending',
      created_at: '2026-12-17T19:00:00Z',
    }
    harness.state.pendingCards.push(card2)
    harness.broadcastGlobal({ type: 'card.updated', card: card2, pending_cards: harness.state.pendingCards.filter((c) => c.status === 'pending') })
    await waitUntil(async () => (await page.locator('.waiting-banner-title').textContent().catch(() => '')) === 'Waiting on you · 3', 'waiting banner returned with 3')
    assert.equal(await page.locator('.chat-slot').getAttribute('data-pager-index'), '0')
    // Remove original card1 so card2 (unseen) + held plugin = 2 waiting items and Waiting banner stays visible!
    harness.state.pendingCards[0].status = 'cancelled'
    harness.broadcastGlobal({ type: 'card.updated', card_id: harness.state.pendingCards[0].id, removed: true })
    await waitUntil(async () => (await page.locator('.rail-count').textContent().catch(() => '')) === '2', 'back to 2')
    await waitUntil(async () => (await page.locator('.waiting-banner-title').textContent().catch(() => '')) === 'Waiting on you · 2', 'waiting banner shows 2')
    console.log('PASS  4. waiting_banner_close_persists_keeps_count_and_returns_on_new_item')

    // 5. Tap Waiting banner -> opens Activity at Waiting on you (1 chat card + 1 held update).
    await page.locator('.waiting-banner-main').click()
    await page.waitForSelector('.activity-waiting', { timeout: 8000 })
    await page.waitForSelector('.activity-waiting-plugin', { timeout: 8000 })
    await page.waitForTimeout(200)
    await shot(page, 'fixture-activity-2waiting-desktop-1440-light.png')
    await setTheme(page, 'dark')
    await shot(page, 'fixture-activity-2waiting-desktop-1440-dark.png')
    await setTheme(page, 'light')

    // Phone 390 screenshots of Activity (2 waiting), Chats (all 3 pages + agents page 1 & 2)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.waitForTimeout(150)
    await shot(page, 'fixture-activity-2waiting-phone-390-light.png')
    await setTheme(page, 'dark')
    await shot(page, 'fixture-activity-2waiting-phone-390-dark.png')
    await setTheme(page, 'light')

    // Close Activity on phone, check Chats at 390px + Settings › Activity count at 390px
    await page.click('button[aria-label="Close Activity"]')
    await waitUntil(async () => (await page.locator('.activity-screen').count()) === 0, 'phone activity closed')
    await waitPagerSettled(page, '.chat-slot', 0)
    await shot(page, 'fixture-chats-3pages-waiting-phone-390-light.png')
    await page.locator('.chat-slot .pager-dot').nth(1).click()
    await waitPagerSettled(page, '.chat-slot', 1)
    await shot(page, 'fixture-chats-3pages-second-phone-390-light.png')
    await page.locator('.chat-slot .pager-dot').nth(2).click()
    await waitPagerSettled(page, '.chat-slot', 2)
    await shot(page, 'fixture-chats-3pages-third-phone-390-light.png')
    await setTheme(page, 'dark')
    await shot(page, 'fixture-chats-3pages-third-phone-390-dark.png')
    await page.locator('.chat-slot .pager-dot').nth(0).click()
    await waitPagerSettled(page, '.chat-slot', 0)
    await shot(page, 'fixture-chats-3pages-waiting-phone-390-dark.png')

    // Phone 390 agents page 1 & page 2 (light + dark)
    await setTheme(page, 'light')
    await waitPagerSettled(page, '.tt-personas-pager', 0)
    await shot(page, 'fixture-agents-page1-phone-390-light.png')
    await page.locator('.tt-personas-pager .pager-dot').nth(1).click()
    await waitPagerSettled(page, '.tt-personas-pager', 1)
    await shot(page, 'fixture-agents-page2-phone-390-light.png')
    await setTheme(page, 'dark')
    await shot(page, 'fixture-agents-page2-phone-390-dark.png')
    await setTheme(page, 'light')

    // Check phone Settings › Activity row count and Settings › Notifications has no waiting cards
    await page.click('button[aria-label="Settings"]')
    await page.waitForSelector('.settings', { timeout: 8000 })
    assert.equal(await page.locator('.settings-place .settings-count').textContent(), '2')
    await page.locator('.settings .setrow', { hasText: 'Notifications' }).click()
    await page.waitForSelector('.notifications-sections', { timeout: 8000 })
    assert.equal(await page.locator('.settings-waiting-cards').count(), 0)
    console.log('PASS  5. phone_390_activity_count_and_notifications_cleanup')

    // Back to desktop 1440: decline the held plugin update from Activity -> clears both Activity & Plugins live!
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.click('button[aria-label="Close settings"]')
    await page.click('button[aria-label="Activity, 2 waiting on you"]')
    await page.waitForSelector('.activity-waiting-plugin', { timeout: 8000 })
    await page.locator('.activity-waiting-plugin button', { hasText: 'Decline' }).click()
    await waitUntil(async () => (await page.locator('.activity-waiting-plugin').count()) === 0, 'held plugin cleared in Activity')
    await waitUntil(async () => (await page.locator('.rail-count').textContent().catch(() => '')) === '1', 'rail count dropped to 1')
    console.log('PASS  6. declining_held_update_clears_activity_and_updates_count_live')

    console.log('\nALL 6 CHROMIUM WAITING-AND-SLOT CHECKS PASSED')
  } finally {
    await browser.close()
    await harness.close()
  }
}

run().catch((err) => { console.error(err); process.exit(1) })
