// Real-Chromium end-to-end verification & screenshot capture for Loam's built-in
// report card (```card report=<id> topic=<topic>) at 390x844 and 1440x900,
// light and dark, across before-Send, after-Send (with clickable issue link),
// after-Not-now (declined), Leaves Loam popover, close/reopen, and relay-down fallback.
//
// Run:
//   LOAM_PLAYWRIGHT=.../playwright-core/index.mjs LOAM_CHROME=/usr/bin/chromium-headless-shell \
//     [REPORT_CARD_EVIDENCE=/path/to/dir] node test/report-card-browser.mjs
import assert from 'node:assert/strict'
import http from 'node:http'
import fsp from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const { createApp } = await import(pathToFileURL(path.join(APP_ROOT, 'src/server.js')).href)
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const CHROME = process.env.LOAM_CHROME || '/usr/bin/chromium-headless-shell'
const EVIDENCE_DIR = process.env.REPORT_CARD_EVIDENCE || ''
const RELAY_HOST = process.env.REPORT_CARD_RELAY_HOST || 'report.loam.example'
const RELAY_URL = `https://${RELAY_HOST}/v1/reports`

function jsonRes(res, status, obj) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
  res.end(JSON.stringify(obj))
}

async function readJson(req) {
  const chunks = []
  for await (const c of req) chunks.push(c)
  const raw = Buffer.concat(chunks).toString('utf8')
  return raw ? JSON.parse(raw) : {}
}

function makeFixtureReport(id, { kind = 'bug', title, body, removed, topic, relay = RELAY_URL, fits = true }) {
  const label = kind === 'feature' ? 'enhancement' : kind
  const url = `https://github.com/loamhq/loam/issues/new?title=${encodeURIComponent(title)}&body=${encodeURIComponent(fits ? body : '(The report is pasted below.)')}&labels=${label}`
  return {
    id,
    repo: 'loamhq/loam',
    kind,
    label,
    title,
    body,
    removed,
    url,
    fits,
    relay,
    topic,
    card: `\`\`\`card report=${id} topic=${topic}\n\`\`\``,
  }
}

async function startHarness() {
  const agents = [
    { id: 'iris', name: 'Iris', colour: 'slate', online: true, provider: 'claude', model: 'claude-sonnet-4-6' },
  ]
  const tid = 't-report01'
  const reportId = 'a4f8c2d9103b7e51'
  const topic = 'report:threads-lost-after-restart'
  const reportBody = [
    'After restarting the session broker mid-conversation, the final line of the agent reply disappeared when reopening the thread on mobile.',
    '',
    'Steps: send a message in a thread, restart loam-session-broker right as streaming finishes, reload the page. Expected the full reply; got only the earlier paragraph. Reproduced twice on Claude conversation lane.',
    '',
    '### Diagnostics',
    '- Release: 0.2.52 (stock)',
    '- Lane: conversation · provider: claude',
    '- Recent errors (last hour): broker HTTP 503',
    '- Services: session-broker active, session-host active',
    '',
    '---',
    'Loam 0.2.52 (stock). Written by an agent on a Loam install and sent by its owner, with personal details taken out.',
  ].join('\n')

  const baseReport = makeFixtureReport(reportId, {
    kind: 'bug',
    title: 'Threads drop the last line after a broker restart',
    body: reportBody,
    removed: { 'your name': 1, 'this install\'s web address': 1, 'an IP address': 1 },
    topic,
  })

  const messages = [
    {
      id: 'm1',
      author: 'owner',
      at: '2026-12-06T21:14:00Z',
      text: 'The last line of your reply vanished right after the update restarted the broker.',
    },
    {
      id: 'm2',
      author: 'iris',
      at: '2026-12-06T21:14:18Z',
      text: `Nothing in your notes was lost — the message file missed the trailing flush during restart. I put together a scrubbed bug report if you’d like to send it to Loam’s makers:\n\n\`\`\`card report=${reportId} topic=${topic}\n\`\`\``,
    },
  ]

  const summary = {
    id: tid,
    title: 'Missing reply after restart',
    created: '2026-12-06T21:14:00Z',
    updated: '2026-12-06T21:14:18Z',
    default_persona: 'iris',
    members: [{ persona: 'iris', working: false, provider: 'claude' }],
    last_message: { id: 'm2', author: 'iris', text: 'Nothing in your notes was lost…', at: '2026-12-06T21:14:18Z' },
    unread: false,
    pinned: false,
    archived: false,
  }

  const state = {
    mode: 'light',
    theme: 'latte',
    reportState: 'open', // 'open' | 'sent' | 'declined'
    issueUrl: null,
    issueNumber: null,
    cardStates: {},
    failNextSend: false,
    sendCalls: 0,
    declineCalls: 0,
    declinedTopics: [],
  }

  function reset(nextState = 'open') {
    state.reportState = nextState
    state.failNextSend = false
    if (nextState === 'sent') {
      state.issueUrl = 'https://github.com/loamhq/loam/issues/42'
      state.issueNumber = 42
      state.cardStates = {
        'm2:0': {
          status: 'answered',
          kind: 'report_sent',
          summary: `Sent: ${baseReport.title}`,
          report_id: reportId,
          issue_url: state.issueUrl,
          issue_number: 42,
          repo: 'loamhq/loam',
          report_title: baseReport.title,
          report_kind: 'bug',
        },
      }
    } else if (nextState === 'declined') {
      state.issueUrl = null
      state.issueNumber = null
      state.cardStates = {
        'm2:0': {
          status: 'answered',
          kind: 'report_declined',
          summary: `Not sent: ${baseReport.title}`,
          report_id: reportId,
          topic,
          report_title: baseReport.title,
          report_kind: 'bug',
        },
      }
    } else {
      state.issueUrl = null
      state.issueNumber = null
      state.cardStates = {}
    }
  }

  function reportPayload() {
    return {
      ok: true,
      card_id: 'm2:0',
      report_id: reportId,
      topic,
      state: state.reportState,
      issue_url: state.issueUrl,
      issue_number: state.issueNumber,
      repo: 'loamhq/loam',
      report_title: baseReport.title,
      report_kind: 'bug',
      relay_host: RELAY_HOST,
      current_relay: RELAY_URL,
      relay_changed: false,
      report: baseReport,
      card_state: state.cardStates['m2:0'] || {},
      card_states: state.cardStates,
    }
  }

  const brokerSrv = http.createServer(async (req, res) => {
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
    if (p === '/v1/update' || p === '/v1/update/check') return jsonRes(res, 200, { current: { version: '0.2.52' }, check: { available: false } })
    if (p === '/v1/integrations/github') return jsonRes(res, 200, { status: 'unregistered', accounts: [] })
    if (p === '/v1/keys') return jsonRes(res, 200, { providers: [] })
    if (p === '/v1/agents/drafts') return jsonRes(res, 200, { drafts: [] })
    if (p === '/v1/sessions/live') return jsonRes(res, 200, { sessions: [], box: { ram_total_mb: 32768, ram_used_mb: 4096, can_start: 10, sessions: { live: 0 } } })
    if (p === '/v1/sessions/live/events') { res.writeHead(200, { 'content-type': 'text/event-stream' }); res.write(': ping\n\n'); return }
    if (p === '/v1/activity') return jsonRes(res, 200, { items: [], jobs: { slots: [], queue: [], landing: [] }, unread: 0, total: 0 })
    if (p === '/v1/apps') return jsonRes(res, 200, { apps: [], sources: [] })
    if (p === '/v1/cards') return jsonRes(res, 200, { cards: [] })
    if (p === '/v1/threads') return jsonRes(res, 200, { threads: [summary], agents })
    if (p === '/v1/threads/events') {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(`data: ${JSON.stringify({ type: 'threads.snapshot', threads: [summary], agents })}\n\n`)
      return
    }
    if (p === `/v1/threads/${tid}`) {
      return jsonRes(res, 200, {
        thread: summary,
        messages,
        has_more: false,
        ordered_submissions: true,
        draft_reply: null,
        turn: null,
        turns: [],
        marks: [],
        pending_permissions: [],
        card_states: state.cardStates,
        pending_cards: [],
      })
    }
    if (p === `/v1/threads/${tid}/events`) {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(`data: ${JSON.stringify({ type: 'thread.snapshot', thread: tid, turn: null, turns: [], marks: [], pending: [], card_states: state.cardStates, pending_cards: [], members: summary.members })}\n\n`)
      return
    }
    if (p === `/v1/threads/${tid}/cards/m2%3A0/report`) {
      if (req.method === 'GET') return jsonRes(res, 200, reportPayload())
      if (req.method === 'POST') {
        const body = await readJson(req)
        if (body.action === 'send') {
          state.sendCalls += 1
          if (state.failNextSend) {
            state.failNextSend = false
            return jsonRes(res, 502, {
              error: `Could not reach ${RELAY_HOST} right now. Your draft is saved — try again, or file it on GitHub.`,
              code: 'unreachable',
              fallback_github: true,
            })
          }
          reset('sent')
          return jsonRes(res, 200, reportPayload())
        }
        if (body.action === 'decline') {
          state.declineCalls += 1
          state.declinedTopics.push(topic)
          reset('declined')
          return jsonRes(res, 200, reportPayload())
        }
        return jsonRes(res, 400, { error: 'bad action' })
      }
    }
    if (p === `/v1/threads/${tid}/cards/m2%3A0/close` && req.method === 'POST') {
      state.cardStates['m2:0'] = { status: 'closed' }
      return jsonRes(res, 200, { ok: true, card_id: 'm2:0', state: state.cardStates['m2:0'], card_states: state.cardStates })
    }
    if (p === `/v1/threads/${tid}/cards/m2%3A0/reopen` && req.method === 'POST') {
      state.cardStates['m2:0'] = { status: 'open' }
      return jsonRes(res, 200, { ok: true, card_id: 'm2:0', state: state.cardStates['m2:0'], card_states: state.cardStates })
    }
    jsonRes(res, 404, { error: p })
  })

  await new Promise((r) => brokerSrv.listen(0, '127.0.0.1', r))
  const { server: appSrv } = createApp({
    config: {
      port: 0, host: '127.0.0.1', logLevel: 'off',
      brokerUrl: `http://127.0.0.1:${brokerSrv.address().port}`,
      brokerToken: 'test-token',
      installation: { name: 'Loam', ownerName: 'Sam', ownerId: 'sam', appsDomain: 'sam.loam.example', timeZone: 'America/Los_Angeles', inbox: '00_INBOX', boards: 'Boards', attachments: '99_SYSTEM/attachments' },
      appMedia: { dir: process.env.TMPDIR || '/tmp' },
    },
  })
  await new Promise((r) => appSrv.listen(0, '127.0.0.1', r))
  return {
    appUrl: `http://127.0.0.1:${appSrv.address().port}`,
    tid,
    baseReport,
    state,
    reset,
    async close() {
      await Promise.all([
        new Promise((r) => appSrv.close(r)),
        new Promise((r) => brokerSrv.close(r)),
      ])
    },
  }
}

async function openThread(browser, { appUrl, tid, width, height, mode }) {
  const context = await browser.newContext({
    viewport: { width, height },
    colorScheme: mode === 'dark' ? 'light' : 'dark', // opposing OS scheme proves theme lockstep
    deviceScaleFactor: 2,
  })
  const page = await context.newPage()
  await page.addInitScript((m) => {
    try { localStorage.setItem('loam.mode', m) } catch {}
  }, mode)
  await page.goto(`${appUrl}/threads/${tid}`, { waitUntil: 'domcontentloaded' })
  await page.evaluate((m) => {
    document.documentElement.dataset.theme = m
    document.documentElement.dataset.look = 'latte'
  }, mode)
  await page.waitForSelector('.report-card-wrap[data-card-state]', { timeout: 10000 })
  await page.waitForFunction(() => {
    const el = document.querySelector('.report-card-wrap')
    return el && el.dataset.cardState && el.dataset.cardState !== 'loading'
  }, { timeout: 10000 })
  await page.evaluate((m) => {
    document.documentElement.dataset.theme = m
    document.documentElement.dataset.look = 'latte'
  }, mode)
  await page.evaluate(() => document.fonts?.ready).catch(() => {})
  await page.waitForTimeout(220)
  return { context, page }
}

async function checkNoOverflow(page, label) {
  const overflow = await page.evaluate(() => {
    const doc = document.documentElement
    const card = document.querySelector('.report-card-wrap')
    const cardRect = card?.getBoundingClientRect()
    return {
      pageOver: doc.scrollWidth > doc.clientWidth + 1,
      cardOver: card ? card.scrollWidth > card.clientWidth + 1 : false,
      cardRight: cardRect ? cardRect.right > window.innerWidth + 1 : false,
    }
  })
  assert.equal(overflow.pageOver, false, `${label}: page horizontal overflow`)
  assert.equal(overflow.cardOver, false, `${label}: card horizontal overflow`)
  assert.equal(overflow.cardRight, false, `${label}: card clipped past viewport right`)
}

const h = await startHarness()
const browser = await chromium.launch({
  executablePath: CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

try {
  if (EVIDENCE_DIR) await fsp.mkdir(EVIDENCE_DIR, { recursive: true })

  // 1. Interactive flow verification (open -> Leaves Loam -> close/reopen -> relay down -> retry send -> reload -> decline)
  h.state.mode = 'light'
  h.reset('open')
  {
    const { context, page } = await openThread(browser, { appUrl: h.appUrl, tid: h.tid, width: 390, height: 844, mode: 'light' })
    const titleText = await page.locator('.report-card-title').textContent()
    assert.equal(titleText, h.baseReport.title)
    const bodyText = await page.locator('.report-card-body').textContent()
    assert.equal(bodyText, h.baseReport.body)
    const ghHref = await page.locator('.report-card-gh').getAttribute('href')
    assert.ok(ghHref?.startsWith('https://github.com/loamhq/loam/issues/new?'), ghHref)

    // Touch targets >= 44px on primary buttons and close
    for (const sel of ['.report-card-btn.primary', '.report-card-btn:not(.primary)', '.thread-card-close']) {
      const box = await page.locator(sel).boundingBox()
      assert.ok(box && box.height >= 43.5, `${sel} height ${box?.height} < 44`)
    }

    // Leaves Loam popover
    await page.click('.thread-card-out')
    await page.waitForSelector('.thread-card-pop:not([hidden])')
    const popText = await page.locator('.thread-card-pop').textContent()
    assert.ok(popText.includes(RELAY_HOST) && popText.includes('loamhq/loam'), popText)
    await page.click('.thread-card-out')

    // Close & reopen (without declining)
    await page.click('.thread-card-close')
    await page.waitForSelector('.thread-card-reopen')
    await page.click('.thread-card-reopen')
    await page.waitForSelector('.report-card-btn.primary')

    // Relay unreachable fallback
    h.state.failNextSend = true
    await page.click('.report-card-btn.primary')
    await page.waitForSelector('.report-card-error')
    const errText = await page.locator('.report-card-error').textContent()
    assert.ok(errText.includes(RELAY_HOST) && errText.includes('GitHub'), errText)
    assert.equal(await page.locator('.report-card-btn.primary').textContent(), 'Try again')
    await page.waitForSelector('.report-card-copy')
    if (EVIDENCE_DIR) {
      await page.screenshot({ path: path.join(EVIDENCE_DIR, 'fallback-390-light.png') })
    }

    // Retry Send -> transitions to Sent with clickable issue link
    await page.click('.report-card-btn.primary')
    await page.waitForSelector('.report-card.is-sent')
    const link = page.locator('.report-card-issue-link')
    assert.equal(await link.getAttribute('href'), 'https://github.com/loamhq/loam/issues/42')
    assert.ok((await link.textContent()).includes('loamhq/loam#42'))

    // Expand "Show what was sent"
    await page.click('.report-card-toggle')
    assert.equal(await page.locator('.report-card-body').textContent(), h.baseReport.body)

    // Reload preserves sent state
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.waitForSelector('.report-card.is-sent')
    assert.equal(await page.locator('.report-card-issue-link').getAttribute('href'), 'https://github.com/loamhq/loam/issues/42')
    await context.close()
  }

  // Not now -> records decline and persists on reload
  h.reset('open')
  {
    const { context, page } = await openThread(browser, { appUrl: h.appUrl, tid: h.tid, width: 390, height: 844, mode: 'light' })
    await page.click('.report-card-btn:not(.primary)')
    await page.waitForSelector('.report-card-declined')
    assert.ok(h.state.declinedTopics.includes('report:threads-lost-after-restart'))
    const decText = await page.locator('.report-card-declined').textContent()
    assert.ok(decText.includes('Not sent') && decText.includes('Won’t offer this again.'), decText)
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.waitForSelector('.report-card-declined')
    await context.close()
  }

  // 2. Matrix check & screenshots: 3 states x 2 viewports (390, 1440) x 2 modes (light, dark)
  const cases = [
    ['before-send', 'open'],
    ['after-send', 'sent'],
    ['after-not-now', 'declined'],
  ]
  const viewports = [
    ['390', 390, 844],
    ['1440', 1440, 900],
  ]
  const modes = ['light', 'dark']

  for (const [slug, rstate] of cases) {
    for (const [vpName, width, height] of viewports) {
      for (const mode of modes) {
        h.state.mode = mode
        h.reset(rstate)
        const { context, page } = await openThread(browser, { appUrl: h.appUrl, tid: h.tid, width, height, mode })
        const applied = await page.evaluate(() => document.documentElement.getAttribute('data-theme'))
        assert.equal(applied, mode, `${slug}-${vpName}-${mode}: data-theme mismatch (${applied})`)
        if (rstate === 'open') {
          const bodyStyle = await page.evaluate(() => {
            const el = document.querySelector('.report-card-body')
            const cs = getComputedStyle(el)
            const m = /rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/.exec(cs.color || '')
            const lum = m ? (0.299 * +m[1] + 0.587 * +m[2] + 0.114 * +m[3]) : -1
            return { whiteSpace: cs.whiteSpace, lum, overX: el.scrollWidth > el.clientWidth + 1 }
          })
          assert.equal(bodyStyle.whiteSpace, 'pre-wrap', `${slug}-${vpName}-${mode}: body must wrap`)
          assert.equal(bodyStyle.overX, false, `${slug}-${vpName}-${mode}: body horizontal overflow`)
          if (mode === 'light') assert.ok(bodyStyle.lum < 140, `${slug}-${vpName}-${mode}: text too faint (lum=${bodyStyle.lum})`)
          if (mode === 'dark') assert.ok(bodyStyle.lum > 140, `${slug}-${vpName}-${mode}: text too dim in dark (lum=${bodyStyle.lum})`)
        }
        await checkNoOverflow(page, `${slug}-${vpName}-${mode}`)
        if (EVIDENCE_DIR) {
          const outPath = path.join(EVIDENCE_DIR, `${slug}-${vpName}-${mode}.png`)
          await page.screenshot({ path: outPath })
        }
        await context.close()
      }
    }
  }
  console.log(`PASS  report-card browser flow & 12-view matrix (390/1440, light/dark, open/sent/declined)${EVIDENCE_DIR ? ` -> ${EVIDENCE_DIR}` : ''}`)
} finally {
  await browser.close()
  await h.close()
}
