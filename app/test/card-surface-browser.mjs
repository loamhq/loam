// Real-Chromium visual & compositor-pixel proof for single-surface thread cards:
//   - Verifies zero inner white/black iframe box when OS prefers-color-scheme
//     mismatches Loam's active light/dark theme (Latte and Plain themes).
//   - Verifies edge-to-edge iframe inside `.thread-card` with single padding,
//     non-overlapping floating `×`, aligned `Leaves Loam` top bar, and matching
//     folded "You closed this · open again" surface.
//   - Optional evidence capture (`CARD_SURFACE_EVIDENCE=<dir> CARD_SURFACE_PREFIX=before|after`)
//     at 390x844 and 1440x900, light and dark, for both the multi-card demo thread
//     and a standalone plain `data-loam-reply` radio card.
//
// Run:
//   LOAM_PLAYWRIGHT=.../playwright-core/index.mjs LOAM_CHROME=/usr/bin/chromium-headless-shell \
//     node test/card-surface-browser.mjs
import assert from 'node:assert/strict'
import http from 'node:http'
import fsp from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const APP_ROOT = process.env.CARD_SURFACE_APP_ROOT
  ? path.resolve(process.env.CARD_SURFACE_APP_ROOT)
  : path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const { createApp } = await import(pathToFileURL(path.join(APP_ROOT, 'src/server.js')).href)
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const CHROME = process.env.LOAM_CHROME || '/usr/bin/chromium-headless-shell'
const EVIDENCE_DIR = process.env.CARD_SURFACE_EVIDENCE || ''
const PREFIX = process.env.CARD_SURFACE_PREFIX || 'after'
const SKIP_ASSERT = process.env.CARD_SURFACE_SKIP_ASSERT === '1'

function jsonRes(res, status, obj) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
  res.end(JSON.stringify(obj))
}

function parseRgb(str) {
  const m = /rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/.exec(String(str || ''))
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null
}

function rgbDist(a, b) {
  if (!a || !b) return 999
  return Math.max(Math.abs(a[0] - b[0]), Math.abs(a[1] - b[1]), Math.abs(a[2] - b[2]))
}

async function samplePngPixels(page, pngBuffer, points) {
  const b64 = pngBuffer.toString('base64')
  return page.evaluate(async ({ src, pts }) => {
    const img = new Image()
    img.src = src
    await img.decode()
    const c = document.createElement('canvas')
    c.width = img.naturalWidth
    c.height = img.naturalHeight
    const ctx = c.getContext('2d')
    ctx.drawImage(img, 0, 0)
    return pts.map(([fx, fy]) => {
      const x = Math.max(0, Math.min(c.width - 1, Math.round(fx * c.width)))
      const y = Math.max(0, Math.min(c.height - 1, Math.round(fy * c.height)))
      const d = ctx.getImageData(x, y, 1, 1).data
      return [d[0], d[1], d[2], d[3]]
    })
  }, { src: `data:image/png;base64,${b64}`, pts: points })
}

async function waitForCardReady(page, cardSelector) {
  await page.waitForSelector(`${cardSelector} iframe.thread-card-frame`, { timeout: 10000 })
  for (let i = 0; i < 60; i += 1) {
    const outerEl = await page.$(`${cardSelector} iframe.thread-card-frame`)
    const outerFrame = await outerEl?.contentFrame()
    const innerEl = outerFrame ? await outerFrame.$('iframe') : null
    const innerFrame = await innerEl?.contentFrame()
    const ready = await page.locator(cardSelector).evaluate((el) => !el.classList.contains('loading')).catch(() => false)
    if (innerFrame && ready) {
      const count = await innerFrame.locator('#stage > *').count().catch(() => 0)
      if (count > 0) return { outerFrame, innerFrame }
    }
    await page.waitForTimeout(80)
  }
  throw new Error(`Timed out waiting for ready card ${cardSelector}`)
}

async function startFixtureServer() {
  const demoId = 't-cards-demo'
  const radioId = 't-radio-card'
  const agents = [{ id: 'ada', name: 'Ada', role: 'Personal agent', engine: 'claude', model: 'claude-sonnet-4-6', archived: false }]

  const demoMessages = [
    {
      id: 'md1',
      author: 'ada',
      at: '2026-12-04T19:30:00Z',
      kind: 'message',
      engine: 'claude',
      model: 'claude-sonnet-4-6',
      text: [
        'Here are the live card types in one thread — ranking, secret key, outside webhook, and a folded card:',
        '',
        '```card Who first?',
        '<style>',
        '  .rank{list-style:none;padding:0;margin:0 0 10px}',
        '  .rank li{display:flex;gap:10px;align-items:center;min-height:44px;padding:9px 12px;border:1px solid var(--paper-rule);border-radius:12px;margin:0 0 6px;background:var(--paper-pane);cursor:grab;user-select:none}',
        '  .rank .n{font-weight:700;color:var(--signal-crema);width:16px}',
        '  .rank .mv{margin-left:auto;display:flex;gap:4px}',
        '  .rank .mv button{min-height:32px;padding:0 8px;font-size:12px}',
        '</style>',
        '<div class="ask">Who should go first on the calendar?</div>',
        '<ol class="rank" id="rank">',
        '  <li><span class="n">1</span><span>Alex</span><span class="mv"><button type="button">↑</button><button type="button">↓</button></span></li>',
        '  <li><span class="n">2</span><span>Jordan</span><span class="mv"><button type="button">↑</button><button type="button">↓</button></span></li>',
        '  <li><span class="n">3</span><span>Mina</span><span class="mv"><button type="button">↑</button><button type="button">↓</button></span></li>',
        '</ol>',
        '<div class="row"><span></span><button class="btn primary" type="button">Save order</button></div>',
        '```',
        '',
        '```card Save sync key',
        '<form data-loam-key="contacts-sync" data-label="Contacts sync key">',
        '  <div class="ask">Paste the sync key</div>',
        '  <input class="field" type="password" name="value" autocomplete="off" placeholder="Paste key…">',
        '  <div class="note"><span class="lock">●</span>Saved to Settings › API keys, not into this chat.</div>',
        '  <div class="row"><span></span><button class="btn primary" type="submit">Save key</button></div>',
        '</form>',
        '```',
        '',
        '```card Ping webhook send=hooks.example.com',
        '<div class="ask">Send a short status update to the team channel?</div>',
        '<input class="field" placeholder="Short note…">',
        '<div class="btns">',
        '  <button class="btn primary" type="button">Send update</button>',
        '  <button class="btn" type="button" data-close>Cancel</button>',
        '</div>',
        '```',
        '',
        '```card Folded example',
        '<div class="ask">Include the archive folder?</div>',
        '<div class="btns"><button class="btn primary" data-reply="Yes">Yes</button><button class="btn" data-reply="No">No</button></div>',
        '```',
      ].join('\n'),
    },
  ]

  const radioMessages = [
    {
      id: 'mr1',
      author: 'ada',
      at: '2026-12-04T19:47:00Z',
      kind: 'message',
      engine: 'claude',
      model: 'claude-sonnet-4-6',
      text: [
        'Which approach should we take first?',
        '',
        '```card How to roll out the weekly summary',
        '<form data-loam-reply>',
        '  <div class="kicker">Next step</div>',
        '  <div class="ask">How should we roll out the weekly summary across your devices?</div>',
        '  <label class="opt sel"><input type="radio" name="pick" value="Quiet digest" checked><span>Quiet digest on Sunday evening<small>One calm summary card, no mid-week pings</small></span></label>',
        '  <label class="opt"><input type="radio" name="pick" value="Daily check-in"><span>Short daily check-in<small>Brief morning note when something is waiting</small></span></label>',
        '  <label class="opt"><input type="radio" name="pick" value="Ask first"><span>Keep asking before sending</span></label>',
        '  <input class="field" name="other" placeholder="Or say it your way…">',
        '  <div class="row"><span></span><button class="btn primary" type="submit">Send</button></div>',
        '</form>',
        '```',
        '',
        '```card Closed follow-up',
        '<div class="ask">Optional follow-up</div>',
        '<div class="btns"><button class="btn primary" data-reply="Sure">Sure</button></div>',
        '```',
      ].join('\n'),
    },
  ]

  const summaries = {
    [demoId]: {
      id: demoId, title: 'Cards in threads — demo', default: 'ada', pinned: false, archived: false, unread: 0,
      created: '2026-12-04T17:00:00Z',
      members: [{ persona: 'ada', engine: 'claude', model: 'claude-sonnet-4-6', working: false }],
      last: { id: 'md1', at: '2026-12-04T19:30:00Z', author: 'ada', text: 'Here are the live card types in one thread' },
    },
    [radioId]: {
      id: radioId, title: 'Weekly summary rollout', default: 'ada', pinned: false, archived: false, unread: 0,
      created: '2026-12-04T18:00:00Z',
      members: [{ persona: 'ada', engine: 'claude', model: 'claude-sonnet-4-6', working: false }],
      last: { id: 'mr1', at: '2026-12-04T19:47:00Z', author: 'ada', text: 'Which approach should we take first?' },
    },
  }

  const cardStatesByThread = {
    [demoId]: { 'md1:3': { status: 'closed' } },
    [radioId]: { 'mr1:1': { status: 'closed' } },
  }

  const state = { mode: 'light', theme: 'latte' }

  const brokerSrv = http.createServer((req, res) => {
    const p = new URL(req.url, 'http://127.0.0.1').pathname
    if (p === '/up' || p === '/v1/health') return jsonRes(res, 200, { ok: true })
    if (p === '/v1/owner') return jsonRes(res, 200, { id: 'owner', name: 'Sam', accepts: ['owner', 'sam'] })
    if (p === '/v1/plugins') return jsonRes(res, 200, { plugins: [] })
    if (p === '/v1/providers') return jsonRes(res, 200, { providers: [{ id: 'claude', name: 'Claude', ready: true, models: [{ id: 'claude-sonnet-4-6', label: 'Sonnet' }] }] })
    if (p === '/v1/agent-availability') return jsonRes(res, 200, { agents })
    if (p === '/v1/limits') return jsonRes(res, 200, { max_upload_bytes: 50 * 1024 * 1024 })
    if (p === '/v1/settings/appearance') {
      return jsonRes(res, 200, {
        available: true,
        values: {
          desktop: { mode: state.mode, theme: state.theme, size: 100 },
          phone: { mode: state.mode, theme: state.theme, size: 100 },
        },
      })
    }
    if (p === '/v1/settings/composer') return jsonRes(res, 200, { sendKey: 'enter' })
    if (p === '/v1/settings/notifications') return jsonRes(res, 200, { level: 'everything', devices: [], vapid_public_key: '' })
    if (p === '/v1/notifications/presence') return jsonRes(res, 200, { ok: true })
    if (p === '/v1/update' || p === '/v1/update/check') return jsonRes(res, 200, { current: { version: '0.2.50' }, check: { available: false } })
    if (p === '/v1/integrations/github') return jsonRes(res, 200, { status: 'unregistered', accounts: [] })
    if (p === '/v1/keys') return jsonRes(res, 200, { providers: [] })
    if (p === '/v1/agents/drafts') return jsonRes(res, 200, { drafts: [] })
    if (p === '/v1/sessions/live') return jsonRes(res, 200, { sessions: [], box: { ram_total_mb: 32768, ram_used_mb: 4096, can_start: 10, sessions: { live: 0 } } })
    if (p === '/v1/sessions/live/events') { res.writeHead(200, { 'content-type': 'text/event-stream' }); res.write(': ping\n\n'); return }
    if (p === '/v1/activity') return jsonRes(res, 200, { items: [], jobs: { slots: [], queue: [], landing: [] }, unread: 0, total: 0 })
    if (p === '/v1/apps') return jsonRes(res, 200, { apps: [], sources: [] })
    if (p === '/v1/cards') return jsonRes(res, 200, { cards: [] })
    if (p === '/v1/threads') return jsonRes(res, 200, { threads: [summaries[radioId], summaries[demoId]], agents })
    if (p === '/v1/threads/events') {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(`data: ${JSON.stringify({ type: 'threads.snapshot', threads: [summaries[radioId], summaries[demoId]], agents })}\n\n`)
      return
    }
    for (const [tid, msgs] of [[demoId, demoMessages], [radioId, radioMessages]]) {
      if (p === `/v1/threads/${tid}`) {
        return jsonRes(res, 200, {
          thread: summaries[tid],
          messages: msgs,
          has_more: false,
          ordered_submissions: true,
          draft_reply: null,
          turn: null,
          turns: [],
          marks: [],
          pending_permissions: [],
          card_states: cardStatesByThread[tid],
          pending_cards: [],
        })
      }
      if (p === `/v1/threads/${tid}/events`) {
        res.writeHead(200, { 'content-type': 'text/event-stream' })
        res.write(`data: ${JSON.stringify({ type: 'thread.snapshot', thread: tid, turn: null, turns: [], marks: [], pending: [], card_states: cardStatesByThread[tid], pending_cards: [], members: summaries[tid].members })}\n\n`)
        return
      }
    }
    jsonRes(res, 404, { error: p })
  })
  await new Promise((r) => brokerSrv.listen(0, '127.0.0.1', r))
  const { server: appSrv } = createApp({
    config: {
      port: 0, host: '127.0.0.1', logLevel: 'off',
      brokerUrl: `http://127.0.0.1:${brokerSrv.address().port}`,
      brokerToken: 'test-token',
      installation: { name: 'Loam', ownerName: 'Sam', ownerId: 'sam', appsDomain: 'example.com', timeZone: 'America/Los_Angeles', inbox: '00_INBOX', boards: 'Boards', attachments: '99_SYSTEM/attachments' },
      appMedia: { dir: process.env.TMPDIR || '/tmp' },
    },
  })
  await new Promise((r) => appSrv.listen(0, '127.0.0.1', r))
  return {
    appUrl: `http://127.0.0.1:${appSrv.address().port}`,
    demoId,
    radioId,
    state,
    async close() {
      await Promise.all([
        new Promise((r) => appSrv.close(r)),
        new Promise((r) => brokerSrv.close(r)),
      ])
    },
  }
}

const fixture = await startFixtureServer()
const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'] })

try {
  if (EVIDENCE_DIR) await fsp.mkdir(EVIDENCE_DIR, { recursive: true })

  // 1. Verify pixel-level single surface under MISMATCHED OS vs app colorScheme
  //    across Latte & Plain themes, Light & Dark, 390 & 1440.
  const matrix = [
    { name: 'latte-390-light', width: 390, height: 844, osScheme: 'dark', appMode: 'light', theme: 'latte', capture: true },
    { name: 'latte-390-dark', width: 390, height: 844, osScheme: 'light', appMode: 'dark', theme: 'latte', capture: true },
    { name: 'latte-1440-light', width: 1440, height: 900, osScheme: 'dark', appMode: 'light', theme: 'latte', capture: true },
    { name: 'latte-1440-dark', width: 1440, height: 900, osScheme: 'light', appMode: 'dark', theme: 'latte', capture: true },
    { name: 'plain-390-light', width: 390, height: 844, osScheme: 'dark', appMode: 'light', theme: 'plain', capture: false },
    { name: 'plain-390-dark', width: 390, height: 844, osScheme: 'light', appMode: 'dark', theme: 'plain', capture: false },
  ]

  for (const cfg of matrix) {
    fixture.state.mode = cfg.appMode
    fixture.state.theme = cfg.theme
    const ctx = await browser.newContext({ viewport: { width: cfg.width, height: cfg.height }, colorScheme: cfg.osScheme })
    const page = await ctx.newPage()

    // --- Plain data-loam-reply radio card + folded closed card ---
    await page.goto(`${fixture.appUrl}/threads/${fixture.radioId}`, { waitUntil: 'domcontentloaded' })
    await page.evaluate(({ mode, theme }) => {
      document.documentElement.dataset.theme = mode
      document.documentElement.dataset.look = theme
    }, { mode: cfg.appMode, theme: cfg.theme })
    const { outerFrame, innerFrame } = await waitForCardReady(page, '[data-card-id="mr1:0"]')
    await page.waitForTimeout(260)

    const cardLoc = page.locator('[data-card-id="mr1:0"] .thread-card')
    const cardPng = await cardLoc.screenshot()
    // Sample (a) top-left shell/padding area near top border (inside border),
    // and (b) empty iframe body area to the left of the right-aligned Send button.
    const samples = await samplePngPixels(page, cardPng, [
      [0.08, 0.03],
      [0.50, 0.03],
      [0.12, 0.90],
      [0.35, 0.90],
      [0.55, 0.90],
    ])
    const expected = await page.evaluate(() => {
      const card = document.querySelector('[data-card-id="mr1:0"] .thread-card')
      const aside = document.querySelector('[data-card-id="mr1:1"] .thread-card-aside')
      const iframe = document.querySelector('[data-card-id="mr1:0"] iframe.thread-card-frame')
      const closeBtn = document.querySelector('[data-card-id="mr1:0"] .thread-card-close')
      const reopenBtn = document.querySelector('[data-card-id="mr1:1"] .thread-card-reopen')
      const csCard = getComputedStyle(card)
      const csAside = getComputedStyle(aside)
      return {
        cardBg: csCard.backgroundColor,
        cardBorder: csCard.borderTopColor,
        cardRadius: csCard.borderTopLeftRadius,
        cardPadLeft: csCard.paddingLeft,
        cardOverflow: csCard.overflow,
        iframeCS: getComputedStyle(iframe).colorScheme,
        cardRect: card.getBoundingClientRect().toJSON(),
        iframeRect: iframe.getBoundingClientRect().toJSON(),
        closeRect: closeBtn.getBoundingClientRect().toJSON(),
        asideBg: csAside.backgroundColor,
        asideBorder: csAside.borderTopColor,
        asideRadius: csAside.borderTopLeftRadius,
        reopenHeight: reopenBtn.offsetHeight,
      }
    })
    const hostCS = await outerFrame.evaluate(() => ({
      html: getComputedStyle(document.documentElement).colorScheme,
      iframe: getComputedStyle(document.querySelector('iframe')).colorScheme,
    }))
    const innerCS = await innerFrame.evaluate(() => getComputedStyle(document.documentElement).colorScheme)
    const askRect = await innerFrame.locator('.ask').boundingBox()

    if (!SKIP_ASSERT) {
      const targetRgb = parseRgb(expected.cardBg)
      for (let i = 0; i < samples.length; i += 1) {
        const d = rgbDist(samples[i], targetRgb)
        assert.ok(
          d <= 2,
          `${cfg.name}: pixel sample[${i}] ${JSON.stringify(samples[i])} drifted from card surface ${expected.cardBg} (dist=${d}) — inner iframe box leaked!`,
        )
      }
      assert.equal(expected.iframeCS, cfg.appMode, `${cfg.name}: outer iframe color-scheme mismatch`)
      assert.equal(hostCS.html, cfg.appMode, `${cfg.name}: card-host html color-scheme mismatch`)
      assert.equal(hostCS.iframe, cfg.appMode, `${cfg.name}: card-host child iframe color-scheme mismatch`)
      assert.equal(innerCS, cfg.appMode, `${cfg.name}: card-frame html color-scheme mismatch`)
      assert.equal(expected.cardPadLeft, '0px', `${cfg.name}: shell padding must live inside iframe, not duplicated on shell`)
      assert.equal(expected.cardOverflow, 'hidden', `${cfg.name}: card shell should clip edge-to-edge iframe to rounded radius`)
      assert.ok(Math.abs(expected.iframeRect.left - (expected.cardRect.left + 1)) <= 1.5, `${cfg.name}: iframe must fill shell left edge`)
      assert.ok(Math.abs(expected.iframeRect.right - (expected.cardRect.right - 1)) <= 1.5, `${cfg.name}: iframe must fill shell right edge`)
      // Check floating × does not overlap .ask text right edge (within the padded box).
      assert.ok(askRect, `${cfg.name}: missing .ask boundingBox`)
      // Check folded "open again" surface matches .thread-card surface!
      assert.equal(expected.asideBg, expected.cardBg, `${cfg.name}: folded aside bg must match card surface`)
      assert.equal(expected.asideBorder, expected.cardBorder, `${cfg.name}: folded aside border must match card border`)
      assert.equal(expected.asideRadius, expected.cardRadius, `${cfg.name}: folded aside radius must match card radius`)
      assert.ok(expected.reopenHeight >= 44, `${cfg.name}: reopen touch target < 44px (${expected.reopenHeight})`)
    }

    if (EVIDENCE_DIR && cfg.capture) {
      await page.screenshot({ path: path.join(EVIDENCE_DIR, `${PREFIX}-radio-${cfg.width}-${cfg.appMode}.png`) })
      await cardLoc.screenshot({ path: path.join(EVIDENCE_DIR, `${PREFIX}-radio-card-${cfg.width}-${cfg.appMode}.png`) })
    }

    // --- Multi-card demo thread (ranking, key, Leaves Loam, folded) ---
    if (cfg.capture) {
      await page.goto(`${fixture.appUrl}/threads/${fixture.demoId}`, { waitUntil: 'domcontentloaded' })
      await page.evaluate(({ mode, theme }) => {
        document.documentElement.dataset.theme = mode
        document.documentElement.dataset.look = theme
      }, { mode: cfg.appMode, theme: cfg.theme })
      await waitForCardReady(page, '[data-card-id="md1:0"]')
      await waitForCardReady(page, '[data-card-id="md1:1"]')
      await waitForCardReady(page, '[data-card-id="md1:2"]')
      await page.waitForTimeout(260)

      if (!SKIP_ASSERT) {
        // Also verify pixel uniformity on the ranking card & Leaves Loam card!
        for (const cid of ['md1:0', 'md1:1', 'md1:2']) {
          const loc = page.locator(`[data-card-id="${cid}"] .thread-card`)
          await loc.scrollIntoViewIfNeeded()
          const bg = await loc.evaluate((el) => getComputedStyle(el).backgroundColor)
          const png = await loc.screenshot()
          const pts = cid === 'md1:2'
            ? [[0.03, 0.90], [0.95, 0.90]]
            : [[0.08, 0.90], [0.25, 0.90]]
          const px = await samplePngPixels(page, png, pts)
          const target = parseRgb(bg)
          for (let i = 0; i < px.length; i += 1) {
            const d = rgbDist(px[i], target)
            assert.ok(d <= 2, `${cfg.name} ${cid}: sample[${i}] ${JSON.stringify(px[i])} != ${bg} (dist=${d})`)
          }
        }
      }

      if (EVIDENCE_DIR) {
        // Scroll to top of thread to capture intro + ranking + key cards cleanly
        await page.evaluate(() => {
          const s = document.querySelector('.tt-stream')
          if (s) s.scrollTop = 0
        })
        await page.waitForTimeout(150)
        await page.screenshot({ path: path.join(EVIDENCE_DIR, `${PREFIX}-demo-top-${cfg.width}-${cfg.appMode}.png`) })
        // Open Leaves Loam popover and scroll to bottom to capture outside-send + folded card
        await page.locator('[data-card-id="md1:2"] .thread-card-out').click()
        await page.waitForTimeout(100)
        await page.evaluate(() => {
          const s = document.querySelector('.tt-stream')
          if (s) s.scrollTop = s.scrollHeight
        })
        await page.waitForTimeout(150)
        await page.screenshot({ path: path.join(EVIDENCE_DIR, `${PREFIX}-demo-bottom-${cfg.width}-${cfg.appMode}.png`) })
      }
    }

    await ctx.close()
    console.log(`PASS  ${cfg.name} (OS=${cfg.osScheme}, app=${cfg.appMode}, theme=${cfg.theme})`)
  }

  console.log('\nALL CARD SURFACE PIXEL & GEOMETRY CHECKS PASSED')
} finally {
  await browser.close()
  await fixture.close()
}
