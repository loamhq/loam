// Core browser journey: failed reply stays inside the agent's own turn with one
// calm capsule (amber dot, short reason, chevron | one fitting action), quiet
// "Reconnecting…" during retries, muted half-reply replaced cleanly on Try again,
// raw details + "Ask <agent> about this" inside the opened capsule, and zero
// old centered failure card or × dismiss button.
//
// Default CI run drives [390, 'dark'] and [1440, 'light'].
// Set FAILED_REPLY_EVIDENCE=/path/to/dir to run all four viewport/mode pairs
// (390/1440 × light/dark) and capture all 7 real-app state screenshots per pair.
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.FAILED_REPLY_EVIDENCE
if (out) await mkdir(out, { recursive: true })

const combos = out
  ? [[390, 'light'], [390, 'dark'], [1440, 'light'], [1440, 'dark']]
  : [[390, 'dark'], [1440, 'light']]

const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' })
  res.end(JSON.stringify(body))
}

async function settle(page) {
  await page.evaluate(async () => {
    await document.fonts.ready
    await new Promise(requestAnimationFrame)
    await new Promise(requestAnimationFrame)
  })
}

async function measureCapsule(page) {
  return await page.evaluate(() => {
    const doc = document.documentElement
    const cap = document.querySelector('.tt-end')
    const top = cap?.querySelector('.tt-end-top')
    const why = cap?.querySelector('.tt-end-why')
    const reason = cap?.querySelector('.tt-end-reason')
    const act = cap?.querySelector('.tt-end-act')
    const dot = cap?.querySelector('.tt-end-dot')
    const run = cap?.closest('.tt-author-run')
    const cut = document.querySelector('.say.agent.tt-cut')
    const normalSay = document.querySelector('.say.agent:not(.tt-cut)')
    const rect = (el) => {
      if (!el) return null
      const r = el.getBoundingClientRect()
      return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height }
    }
    const lineCount = (el) => {
      if (!el) return 0
      const range = document.createRange()
      range.selectNodeContents(el)
      return range.getClientRects().length
    }
    const dangerColor = getComputedStyle(document.documentElement).getPropertyValue('--danger').trim()
    const navVisible = Array.from(document.querySelectorAll('.nav')).some((n) => {
      const s = getComputedStyle(n)
      const r = n.getBoundingClientRect()
      return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0
    })
    return {
      overflow: doc.scrollWidth - window.innerWidth,
      navVisible,
      inAuthorRun: Boolean(run),
      authorId: run?.getAttribute('data-author') || null,
      authorName: run?.querySelector('.tt-author-name')?.textContent?.trim() || null,
      authorModel: run?.querySelector('.tt-author-model')?.textContent?.trim() || null,
      oldCardCount: document.querySelectorAll('.tt-system-failed, .tt-failed-dismiss').length,
      capsuleCount: document.querySelectorAll('.tt-end').length,
      hasAction: cap?.getAttribute('data-has-action'),
      openState: cap?.getAttribute('data-open'),
      reasonText: reason?.textContent?.trim() || '',
      actionText: act?.textContent?.trim() || '',
      topRect: rect(top),
      whyRect: rect(why),
      reasonRect: rect(reason),
      actRect: rect(act),
      reasonLines: lineCount(reason),
      actLines: act ? lineCount(act.querySelector('span') || act) : 0,
      reasonClipped: reason ? reason.scrollWidth > reason.clientWidth + 1 : false,
      actClipped: act ? act.scrollWidth > act.clientWidth + 1 : false,
      reasonColor: reason ? getComputedStyle(reason).color : null,
      actColor: act ? getComputedStyle(act).color : null,
      dotBg: dot ? getComputedStyle(dot).backgroundColor : null,
      cutColor: cut ? getComputedStyle(cut).color : null,
      normalSayColor: normalSay ? getComputedStyle(normalSay).color : null,
      dangerColor,
      cutFooterCount: cut ? cut.querySelectorAll('.tt-reply-footer').length : 0,
      whyAriaExpanded: why?.getAttribute('aria-expanded'),
      whyAriaControls: why?.getAttribute('aria-controls'),
      moreInert: cap?.querySelector('.tt-end-more')?.hasAttribute('inert') ?? null,
    }
  })
}

// Compute a future reset timestamp guaranteed to stay on today's local date
// when possible so "Limit reached · back <time>" renders cleanly on every run.
function sameDayFutureIso() {
  const now = new Date()
  const addMin = now.getHours() < 23 ? 55 : Math.max(5, 58 - now.getMinutes())
  const target = new Date(now.getTime() + addMin * 60 * 1000)
  target.setSeconds(0, 0)
  return target.toISOString().replace('.000Z', 'Z')
}

const HALF_REPLY = 'Let’s pull Thursday’s draft forward and leave Friday open for edits. Before I touch the schedule, I checked the two notes you starred—'
const REPLACED_REPLY = 'Let’s pull Thursday’s draft forward and leave Friday open for edits. Both starred notes line up with Tuesday’s plan, so I kept Wednesday clear and left one short review block on Thursday afternoon.'

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const summary = []

try {
  for (const [width, mode] of combos) {
    const wide = width >= 1100
    const app = await oneProductFixture()
    const context = await browser.newContext({
      viewport: { width, height: wide ? 900 : 844 },
      colorScheme: mode,
      hasTouch: !wide,
      isMobile: !wide,
      reducedMotion: 'reduce',
      serviceWorkers: 'block',
    })

    const errors = []
    const retryCalls = []
    const createdThreads = []
    const handoffPuts = []
    const extraThreads = new Map()
    let nextErrThread = 1

    try {
      const sourceId = 'a-quieter-week'
      for (const p of app.f.providers) {
        p.connected = true
      }
      for (const a of app.f.agents) {
        a.engine = a.id === 'quill' ? 'codex' : 'claude-code'
      }
      const appearance = { theme: 'latte', mode, size: 100, options: {} }
      app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, { phone: appearance, desktop: appearance })
      app.routes['GET /v1/owner'] = (_, res) => json(res, { id: 'you', name: 'Sam', accepts: ['you', 'owner', 'person'], loam_version: '0.2.55' })
      app.routes['GET /v1/system/persona'] = (_, res) => json(res, { persona: 'quill', chosen: 'quill', default: 'sprout' })
      app.routes['GET /v1/plugins'] = (_, res) => json(res, { plugins: [] })
      app.routes['GET /v1/plugin-updates'] = (_, res) => json(res, { updates: [], held: [] })
      app.routes['GET /v1/cards'] = (_, res) => json(res, { cards: [] })
      app.routes['GET /v1/keys'] = (_, res) => json(res, {
        providers: [{
          id: 'fireworks',
          name: 'Fireworks AI',
          set: true,
          fields: [{ name: 'api_key', label: 'API key' }],
          plugins: [],
          projects: [],
        }],
      })

      let marks = []
      let activeTurns = []
      let extraMessages = [{
        id: 'm80',
        author: 'quill',
        kind: 'message',
        at: new Date(Date.now() - 30000).toISOString(),
        text: 'Posting an out-of-band update via bin/thread (no provider turn, no steps record).',
        did: [],
      }]
      let sseCount = 0
      const stepReads = []
      app.routes[`GET /v1/threads/${sourceId}/steps`] = (req, res, url) => {
        stepReads.push(url.searchParams.get('message'))
        return json(res, { error: 'no full record' }, 404)
      }

      const origGet = app.routes[`GET /v1/threads/${sourceId}`]
      app.routes[`GET /v1/threads/${sourceId}`] = async (req, res, url, raw) => {
        const origEnd = res.end.bind(res)
        res.end = (chunk) => {
          try {
            const data = JSON.parse(String(chunk))
            data.marks = structuredClone(marks)
            data.turns = structuredClone(activeTurns)
            data.turn = activeTurns[0] ?? null
            if (extraMessages.length) {
              data.messages = [...data.messages, ...structuredClone(extraMessages)]
            }
            if (Array.isArray(data.thread?.members)) {
              for (const m of data.thread.members) {
                if (m.persona === 'sprout') {
                  m.engine = 'claude-code'
                  m.model = 'claude-sonnet-4-6'
                }
              }
            }
            return origEnd(JSON.stringify(data))
          } catch {
            return origEnd(chunk)
          }
        }
        return await origGet(req, res, url, raw)
      }

      const origEvents = app.routes[`GET /v1/threads/${sourceId}/events`]
      app.routes[`GET /v1/threads/${sourceId}/events`] = (req, res, url, raw) => {
        sseCount += 1
        return origEvents(req, res, url, raw)
      }

      let resolveRetryGate = null
      app.routes[`POST /v1/threads/${sourceId}/retry`] = async (req, res, url, raw) => {
        const body = raw ? JSON.parse(raw) : {}
        retryCalls.push(body)
        const prior = marks.find((m) => m.persona === body.persona)
        if (prior?.partial) {
          const replacingMark = { ...prior, replacing: true }
          marks = [replacingMark]
          app.emit(sourceId, { type: 'turn.mark', ...replacingMark })
        }
        activeTurns = [{ persona: body.persona, engine: 'claude-code', model: 'claude-sonnet-4-6', started_at: new Date().toISOString() }]
        app.emit(sourceId, { type: 'turn.started', persona: body.persona, engine: 'claude-code', model: 'claude-sonnet-4-6' })
        json(res, { ok: true })
        if (resolveRetryGate) {
          const fn = resolveRetryGate
          resolveRetryGate = null
          fn()
        }
      }

      app.routes[`PUT /v1/threads/${sourceId}/messages`] = (req, res, url, raw) => {
        handoffPuts.push({ threadId: sourceId, body: JSON.parse(raw || '{}') })
        return json(res, { error: 'Must not post error_handoff into source thread' }, 500)
      }
      app.routes['GET /v1/threads'] = async (req, res, url) => {
        const base = await app.f.api('GET', '/threads' + url.search)
        json(res, { ...base, threads: [...[...extraThreads.values()].map((r) => structuredClone(r.thread)), ...base.threads] })
      }
      app.routes['POST /v1/threads'] = (req, res, url, raw) => {
        const body = JSON.parse(raw || '{}')
        createdThreads.push(body)
        const id = `err-thread-${nextErrThread++}`
        const persona = body.persona || 'quill'
        const now = new Date().toISOString()
        const thread = {
          id, title: body.title || 'New thread', default: persona, pinned: false, archived: false, unread: 0,
          created: now, members: [{ persona, engine: 'codex', working: false }],
        }
        const rec = { thread, messages: [], has_more: false, ordered_submissions: true, turn: null, turns: [], marks: [], pending_permissions: [] }
        extraThreads.set(id, rec)
        app.routes[`GET /v1/threads/${id}`] = (_, r) => json(r, structuredClone(rec))
        app.routes[`PUT /v1/threads/${id}/messages`] = (rq, r, u, mRaw) => {
          const mBody = JSON.parse(mRaw || '{}')
          handoffPuts.push({ threadId: id, body: mBody })
          const msg = {
            id: `m-${rec.messages.length + 1}`, author: 'you', kind: 'message', at: new Date().toISOString(),
            text: mBody.text || '', did: [], ...(mBody.error_handoff ? { error_handoff: mBody.error_handoff } : {}),
          }
          rec.messages.push(msg)
          rec.thread.last = { author: 'you', text: msg.text, at: msg.at }
          json(r, { accepted: true, message: structuredClone(msg) })
        }
        app.routes[`GET /v1/threads/${id}/events`] = (_, r) => {
          r.writeHead(200, { 'content-type': 'text/event-stream' })
          r.write(`: open ping=15000\n\ndata: ${JSON.stringify({ type: 'thread.snapshot', thread: id, turn: null })}\n\n`)
        }
        json(res, structuredClone(thread), 201)
      }

      const page = await context.newPage()
      page.setDefaultTimeout(15000)
      page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`))
      page.on('console', (m) => {
        if (m.type() === 'error' && !/status of 404/.test(m.text())) errors.push(`console.error: ${m.text()}`)
      })

      await page.goto(`${app.url}/threads/${sourceId}`, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction((m) => document.documentElement.dataset.theme === m, mode)
      await page.locator('.tt-title').waitFor()
      for (let i = 0; i < 60 && sseCount < 1; i += 1) await new Promise((r) => setTimeout(r, 25))
      await settle(page)

      const scrollBottom = () => page.evaluate(() => {
        const s = document.querySelector('.tt-stream')
        if (s) s.scrollTop = s.scrollHeight
      })
      const snap = async (slug) => {
        if (!out) return
        await page.mouse.move(0, 0)
        await page.evaluate(() => { if (document.activeElement instanceof HTMLElement) document.activeElement.blur() })
        await scrollBottom()
        await settle(page)
        await page.screenshot({ path: path.join(out, `${slug}-${width}-${mode}.png`) })
      }
      const baseMs = Date.now()
      const atIso = (sec) => new Date(baseMs + sec * 1000).toISOString().replace(/\.\d{3}Z$/, 'Z')

      // ── 1. Retrying state: native=true first, then Loam network retry (native=false) with muted half-reply ──
      activeTurns = [{ persona: 'sprout', engine: 'claude-code', model: 'claude-sonnet-4-6', started_at: new Date().toISOString() }]
      app.emit(sourceId, { type: 'turn.started', persona: 'sprout', engine: 'claude-code', model: 'claude-sonnet-4-6' })
      app.emit(sourceId, { type: 'message.delta', persona: 'sprout', draft: HALF_REPLY })
      await page.locator('.say.agent.streaming', { hasText: 'Thursday’s draft' }).waitFor()

      // Native provider retry: keeps streamed text, shows single "Sprout · Reconnecting…", no capsule.
      app.emit(sourceId, { type: 'turn.retrying', persona: 'sprout', attempt: 1, max_attempts: 3, reason: 'overloaded_error', native: true })
      await page.locator('.awaiting', { hasText: 'Sprout · Reconnecting…' }).waitFor()
      assert.equal(await page.locator('.awaiting').count(), 1, 'native retry renders exactly one awaiting line')
      assert.equal(await page.locator('.tt-end').count(), 0, 'native retry shows no failure capsule yet')

      // Loam quiet network retry (native=false): holds partial as muted .tt-cut + single "Sprout · Reconnecting…", no capsule.
      const replacingMark = {
        persona: 'sprout',
        text: "Sprout's turn is retrying",
        at: atIso(10),
        provider: 'claude-code',
        model: 'claude-sonnet-4-6',
        partial: { text: HALF_REPLY },
        replacing: true,
      }
      marks = [replacingMark]
      activeTurns = [{
        persona: 'sprout', engine: 'claude-code', model: 'claude-sonnet-4-6',
        started_at: new Date().toISOString(),
        retrying: { attempt: 1, max_attempts: 2, delay_ms: 2000, reason: 'network', native: false },
      }]
      app.emit(sourceId, { type: 'turn.mark', ...replacingMark })
      app.emit(sourceId, { type: 'turn.retrying', persona: 'sprout', attempt: 1, max_attempts: 2, delay_ms: 2000, reason: 'network', native: false })
      await page.locator('.say.agent.tt-cut', { hasText: 'Thursday’s draft' }).waitFor()
      await page.locator('.awaiting', { hasText: 'Sprout · Reconnecting…' }).waitFor()
      await scrollBottom()
      await settle(page)

      const retryingCounts = await page.evaluate(() => ({
        waiting: document.querySelectorAll('.awaiting').length,
        waitingText: document.querySelector('.awaiting')?.textContent?.trim() || '',
        cut: document.querySelectorAll('.say.agent.tt-cut').length,
        capsules: document.querySelectorAll('.tt-end').length,
        oldCards: document.querySelectorAll('.tt-system-failed, .tt-failed-dismiss').length,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
      }))
      assert.equal(retryingCounts.waiting, 1, `retrying shows single waiting line: ${JSON.stringify(retryingCounts)}`)
      assert.equal(retryingCounts.waitingText, 'Sprout · Reconnecting…')
      assert.equal(retryingCounts.cut, 1, 'retrying holds single muted half-reply')
      assert.equal(retryingCounts.capsules, 0, 'no capsule while retrying')
      assert.equal(retryingCounts.oldCards, 0, 'zero legacy failure cards')
      assert.ok(retryingCounts.overflow <= 0, `no horizontal overflow while retrying (${width} ${mode})`)
      await snap('retrying')

      // ── 2. Gave up: network loss with muted half-reply + "Lost the connection | Try again" capsule ──
      const networkMark = {
        persona: 'sprout',
        text: 'Sprout’s turn failed: Lost the connection to Claude. Try again.',
        at: atIso(20),
        kind: 'network',
        provider: 'claude-code',
        model: 'claude-sonnet-4-6',
        reason: 'Lost the connection',
        summary: 'Lost the connection to Claude. Try again.',
        button: 'retry',
        button_label: 'Try again',
        error: 'ECONNRESET: stream disconnected before message_stop (attempt 3/3)',
        message_id: 'm1',
        retryable: true,
        attempts: 3,
        partial: { text: HALF_REPLY },
        replacing: false,
      }
      marks = [networkMark]
      activeTurns = []
      app.emit(sourceId, { type: 'turn.mark', ...networkMark })
      app.emit(sourceId, { type: 'turn.finished', persona: 'sprout' })
      await page.locator('.tt-end').waitFor()
      await scrollBottom()
      await settle(page)

      const gaveUp = await measureCapsule(page)
      assert.equal(gaveUp.oldCardCount, 0, 'zero old .tt-system-failed / dismiss buttons')
      assert.equal(gaveUp.inAuthorRun, true, 'capsule stays inside agent .tt-author-run')
      assert.equal(gaveUp.authorId, 'sprout')
      assert.equal(gaveUp.authorName, 'Sprout')
      assert.equal(gaveUp.reasonText, 'Lost the connection')
      assert.equal(gaveUp.actionText, 'Try again')
      assert.equal(gaveUp.openState, 'false')
      assert.equal(gaveUp.whyAriaExpanded, 'false')
      assert.ok(gaveUp.whyAriaControls, 'reason button has aria-controls')
      assert.equal(gaveUp.moreInert, true, 'closed disclosure is inert')
      assert.equal(gaveUp.cutFooterCount, 0, 'muted half-reply has no footer')
      assert.notEqual(gaveUp.cutColor, gaveUp.normalSayColor, 'muted half-reply is dimmer than normal reply')
      assert.equal(gaveUp.reasonLines, 1, `reason must be single-line at ${width} ${mode}`)
      assert.equal(gaveUp.actLines, 1, `action must be single-line at ${width} ${mode}`)
      assert.equal(gaveUp.reasonClipped, false, `reason must not clip at ${width} ${mode}`)
      assert.equal(gaveUp.actClipped, false, `action must not clip at ${width} ${mode}`)
      assert.ok(gaveUp.topRect.height <= 50, `single-line capsule height at ${width} ${mode}: ${gaveUp.topRect.height}`)
      assert.ok(gaveUp.overflow <= 0, `no horizontal overflow at ${width} ${mode}: ${gaveUp.overflow}`)
      if (!wide) assert.equal(gaveUp.navVisible, false, 'no phone tab bar inside chat')

      // Screen-reader polite announcement fired once for this failure.
      const liveText = await page.locator('.tt-failure-live[role="status"][aria-live="polite"]').textContent()
      assert.equal(liveText?.trim(), 'Sprout: Lost the connection')

      await snap('gave-up')

      // ── 3. Open capsule: raw error + "Ask <agent> about this ›" + keyboard toggle ──
      const whyBtn = page.locator('.tt-end-why')
      await whyBtn.click()
      await page.waitForFunction(() => document.querySelector('.tt-end')?.getAttribute('data-open') === 'true')
      await scrollBottom()
      await settle(page)

      const opened = await measureCapsule(page)
      assert.equal(opened.openState, 'true')
      assert.equal(opened.whyAriaExpanded, 'true')
      assert.equal(opened.moreInert, false)
      const rawContent = await page.locator('.tt-end-raw').textContent()
      assert.match(rawContent || '', /ECONNRESET: stream disconnected/)
      assert.match(rawContent || '', /Claude · 3 attempts/)
      const askLabel = await page.locator('.tt-end-ask').textContent()
      assert.match(askLabel || '', /Ask Sprout about this/)
      assert.ok(opened.overflow <= 0, `no overflow with opened capsule (${width} ${mode})`)
      await snap('opened')

      // Keyboard Space/Enter closes and re-opens cleanly.
      await whyBtn.focus()
      await page.keyboard.press('Space')
      await page.waitForFunction(() => document.querySelector('.tt-end')?.getAttribute('data-open') === 'false')
      await page.keyboard.press('Enter')
      await page.waitForFunction(() => document.querySelector('.tt-end')?.getAttribute('data-open') === 'true')
      await page.keyboard.press('Enter')
      await page.waitForFunction(() => document.querySelector('.tt-end')?.getAttribute('data-open') === 'false')

      // ── 4. Reload persistence: half-reply + capsule survive full page reload ──
      const beforeReloadSse = sseCount
      await page.reload({ waitUntil: 'domcontentloaded' })
      await page.locator('.tt-end').waitFor()
      for (let i = 0; i < 60 && sseCount <= beforeReloadSse; i += 1) await new Promise((r) => setTimeout(r, 25))
      await settle(page)
      assert.equal(await page.locator('.say.agent.tt-cut').count(), 1, 'muted half-reply survives reload')
      assert.equal(await page.locator('.tt-end-reason').textContent(), 'Lost the connection')

      // ── 5. Try again -> muted half-reply stays until first visible text, then cleanly replaced ──
      const retryDone = new Promise((r) => { resolveRetryGate = r })
      await page.locator('.tt-end-act', { hasText: 'Try again' }).click()
      await retryDone
      await page.locator('.tt-end').waitFor({ state: 'detached' })
      await page.locator('.say.agent.tt-cut').waitFor()
      await page.locator('.awaiting').waitFor()
      assert.equal(retryCalls.length, 1)
      assert.deepEqual(retryCalls[0], { persona: 'sprout', message: 'm1' })

      // Broker emits clear mark + first visible delta + completion.
      marks = []
      activeTurns = []
      const doneMsg = {
        id: 'm90',
        author: 'sprout',
        kind: 'message',
        engine: 'claude-code',
        model: 'claude-sonnet-4-6',
        at: atIso(30),
        text: REPLACED_REPLY,
        did: [],
      }
      extraMessages = [doneMsg]
      app.emit(sourceId, { type: 'turn.mark', persona: 'sprout', text: null })
      app.emit(sourceId, { type: 'message.delta', persona: 'sprout', draft: REPLACED_REPLY })
      await page.locator('.say.agent.tt-cut').waitFor({ state: 'detached' })
      app.emit(sourceId, { type: 'message.done', message: doneMsg })
      app.emit(sourceId, { type: 'turn.finished', persona: 'sprout' })
      await page.locator('.tt-message[data-message-id="m90"] .tt-reply-footer').waitFor()
      await scrollBottom()
      await settle(page)

      const replacedState = await page.evaluate(() => ({
        cuts: document.querySelectorAll('.say.agent.tt-cut').length,
        capsules: document.querySelectorAll('.tt-end').length,
        waiting: document.querySelectorAll('.awaiting').length,
        replyText: document.querySelector('.tt-message[data-message-id="m90"] .say.agent')?.textContent || '',
        hasFooter: Boolean(document.querySelector('.tt-message[data-message-id="m90"] .tt-reply-footer')),
        overflow: document.documentElement.scrollWidth - window.innerWidth,
      }))
      assert.equal(replacedState.cuts, 0, 'half-reply gone after replacement')
      assert.equal(replacedState.capsules, 0, 'capsule gone after replacement')
      assert.equal(replacedState.waiting, 0, 'waiting line gone after completion')
      assert.match(replacedState.replyText, /Thursday afternoon/)
      assert.equal(replacedState.hasFooter, true, 'completed reply has normal footer')
      assert.ok(replacedState.overflow <= 0)
      await snap('replaced')

      // ── 6. Limit with return time -> "Limit reached · back <time> | Switch model" ──
      const limitMark = {
        persona: 'sprout',
        text: 'Sprout’s turn failed: Claude hit its usage limit.',
        at: atIso(40),
        kind: 'limit',
        provider: 'claude-code',
        model: 'claude-sonnet-4-6',
        reason: 'Limit reached',
        summary: 'Claude hit its usage limit.',
        resets_at: sameDayFutureIso(),
        button: 'switch_model',
        button_label: 'Switch model',
        error: 'Rate limit exceeded (HTTP 429): five_hour utilization 100%',
        retryable: true,
      }
      marks = [limitMark]
      app.emit(sourceId, { type: 'turn.mark', ...limitMark })
      await page.locator('.tt-end[data-failure="limit"]').waitFor()
      await scrollBottom()
      await settle(page)

      const limitCap = await measureCapsule(page)
      assert.match(limitCap.reasonText, /^Limit reached · back \d{1,2}:\d{2}\s?[AP]M$/i, `timed limit reason: ${limitCap.reasonText}`)
      assert.equal(limitCap.actionText, 'Switch model')
      assert.equal(limitCap.reasonLines, 1, `limit reason single-line at ${width} ${mode}`)
      assert.equal(limitCap.actLines, 1, `limit action single-line at ${width} ${mode}`)
      assert.equal(limitCap.reasonClipped, false, `limit reason unclipped at ${width} ${mode}: ${limitCap.reasonText}`)
      assert.equal(limitCap.actClipped, false, `limit action unclipped at ${width} ${mode}`)
      assert.ok(limitCap.topRect.height <= 50, `limit capsule single-line height at ${width} ${mode}: ${limitCap.topRect.height}`)
      assert.ok(limitCap.overflow <= 0)
      await snap('limit')

      // Tapping "Switch model" opens the Providers & models configuration dialog.
      await page.locator('.tt-end-act', { hasText: 'Switch model' }).click()
      await page.locator('.tt-sheet-head, .tt-model-sheet, [role="dialog"]').first().waitFor()
      await page.keyboard.press('Escape')
      await settle(page)

      // Limit with nothing else to switch to -> shows "Try again", never "Switch model".
      const soloLimitMark = {
        ...limitMark,
        at: atIso(45),
        resets_at: null,
        reason: 'Limit reached',
        button: 'retry',
        button_label: 'Try again',
      }
      app.emit(sourceId, { type: 'turn.mark', ...soloLimitMark })
      await page.locator('.tt-end-act', { hasText: 'Try again' }).waitFor()
      assert.equal(await page.locator('.tt-end-reason').textContent(), 'Limit reached')

      // ── 7. Signed out -> "Claude signed you out | Sign in" ──
      const signinMark = {
        persona: 'sprout',
        text: 'Sprout’s turn failed: Claude signed you out. Sign in again in Settings › Connections.',
        at: atIso(50),
        kind: 'signin',
        provider: 'claude-code',
        model: 'claude-sonnet-4-6',
        reason: 'Claude signed you out',
        summary: 'Claude signed you out. Sign in again in Settings › Connections.',
        button: 'signin',
        button_label: 'Sign in',
        button_target: { page: 'provider', provider: 'claude-code' },
        error: 'OAuth token has expired (401 Unauthorized)',
        retryable: true,
      }
      marks = [signinMark]
      app.emit(sourceId, { type: 'turn.mark', ...signinMark })
      await page.locator('.tt-end[data-failure="signin"]').waitFor()
      await scrollBottom()
      await settle(page)

      const signinCap = await measureCapsule(page)
      assert.equal(signinCap.reasonText, 'Claude signed you out')
      assert.equal(signinCap.actionText, 'Sign in')
      assert.equal(signinCap.reasonLines, 1)
      assert.equal(signinCap.actLines, 1)
      assert.equal(signinCap.reasonClipped, false)
      assert.ok(signinCap.overflow <= 0)
      await snap('signin')

      // Opening a sign-in failure offers an agent on another provider (Quill on Codex) via error-handoff avoidEngine.
      await page.locator('.tt-end-why').click()
      await page.waitForFunction(() => document.querySelector('.tt-end')?.getAttribute('data-open') === 'true')
      assert.match((await page.locator('.tt-end-ask').textContent()) || '', /Ask Quill about this/)
      await page.locator('.tt-end-why').click()

      // Clicking "Sign in" opens Settings › Connections › Claude.
      await page.locator('.tt-end-act', { hasText: 'Sign in' }).click()
      await page.locator('.sheet.settings').waitFor()
      const settingsText = await page.locator('.sheet.settings').textContent()
      assert.match(settingsText || '', /Claude/)
      await page.keyboard.press('Escape')
      await page.locator('.sheet.settings').waitFor({ state: 'detached' })

      // OpenCode key needed -> "Check key" opens Settings › API keys › Fireworks AI.
      const keyMark = {
        persona: 'sprout',
        text: 'Sprout’s turn failed: OpenCode’s Fireworks AI key was rejected.',
        at: atIso(55),
        kind: 'signin',
        provider: 'opencode',
        backend: 'fireworks',
        model: 'fireworks-ai/accounts/fireworks/models/kimi-k2p5',
        reason: 'OpenCode key needed',
        summary: 'OpenCode’s Fireworks AI key was rejected.',
        button: 'check_key',
        button_label: 'Check key',
        button_target: { page: 'api-key', provider: 'fireworks' },
        error: '401 Unauthorized: invalid Fireworks API key',
        retryable: true,
      }
      app.emit(sourceId, { type: 'turn.mark', ...keyMark })
      await page.locator('.tt-end-act', { hasText: 'Check key' }).waitFor()
      await page.locator('.tt-end-act', { hasText: 'Check key' }).click()
      await page.locator('.sheet.settings', { hasText: 'Fireworks AI' }).waitFor()
      await page.keyboard.press('Escape')
      await page.locator('.sheet.settings').waitFor({ state: 'detached' })

      // ── 8. Unreadable attachment -> reason alone, NO action button, still tappable for raw + Ask ──
      const attachMark = {
        persona: 'sprout',
        text: 'Sprout’s turn failed: Claude couldn’t read the attachment.',
        at: atIso(60),
        kind: 'bad_attachment',
        provider: 'claude-code',
        model: 'claude-sonnet-4-6',
        reason: 'Couldn’t read the attachment',
        summary: 'Claude couldn’t read the attachment.',
        button: null,
        button_label: null,
        error: '400 invalid_request_error: image exceeds 5 MB maximum',
        retryable: false,
      }
      app.emit(sourceId, { type: 'turn.mark', ...attachMark })
      await page.locator('.tt-end[data-failure="bad_attachment"]').waitFor()
      await settle(page)
      const attachCap = await measureCapsule(page)
      assert.equal(attachCap.hasAction, 'false', 'bad_attachment must have no action button')
      assert.equal(attachCap.actionText, '')
      assert.equal(attachCap.reasonText, 'Couldn’t read the attachment')
      assert.equal(attachCap.reasonLines, 1)
      await page.locator('.tt-end-why').click()
      await page.waitForFunction(() => document.querySelector('.tt-end')?.getAttribute('data-open') === 'true')
      assert.match((await page.locator('.tt-end-raw').textContent()) || '', /exceeds 5 MB/)
      await page.locator('.tt-end-why').click()

      // ── 9. No-words failure -> "Claude didn’t answer | Try again" with NO .tt-cut prose ──
      const noWordsMark = {
        persona: 'sprout',
        text: 'Sprout’s turn failed: Claude returned an internal error.',
        at: atIso(70),
        kind: 'provider_error',
        provider: 'claude-code',
        model: 'claude-sonnet-4-6',
        reason: 'Claude didn’t answer',
        summary: 'Claude didn’t answer. Try again.',
        button: 'retry',
        button_label: 'Try again',
        error: 'API Error: 500 Internal Server Error (request_id=req_01JZ9K)',
        retryable: true,
        attempts: 3,
      }
      marks = [noWordsMark]
      app.emit(sourceId, { type: 'turn.mark', ...noWordsMark })
      await page.locator('.tt-end[data-failure="provider_error"]').waitFor()
      await scrollBottom()
      await settle(page)

      const noWordsCap = await measureCapsule(page)
      assert.equal(noWordsCap.reasonText, 'Claude didn’t answer')
      assert.equal(noWordsCap.actionText, 'Try again')
      assert.equal(await page.locator('.say.agent.tt-cut').count(), 0, 'no-words failure renders no muted partial')
      assert.equal(noWordsCap.inAuthorRun, true)
      assert.equal(noWordsCap.reasonLines, 1)
      assert.equal(noWordsCap.actLines, 1)
      assert.ok(noWordsCap.overflow <= 0)
      await snap('no-words')

      // ── 9b. Part 3: empty result ("Ended without a reply") — including legacy unstructured mark — shows capsule & retries ──
      const legacyEmptyMark = {
        persona: 'sprout',
        text: "Sprout's turn ended without a reply",
        at: atIso(72),
      }
      marks = [legacyEmptyMark]
      app.emit(sourceId, { type: 'turn.mark', ...legacyEmptyMark })
      await page.locator('.tt-end[data-failure="empty"]').waitFor()
      await scrollBottom()
      await settle(page)
      const emptyCap = await measureCapsule(page)
      assert.equal(emptyCap.inAuthorRun, true, 'legacy ended-without-reply stays in agent turn')
      assert.equal(emptyCap.reasonText, 'Ended without a reply')
      assert.equal(emptyCap.actionText, 'Try again')
      assert.equal(await page.locator('.exitline.tt-system', { hasText: 'ended without a reply' }).count(), 0, 'no centered Loam line for ended-without-reply')

      const retryEmptyDone = new Promise((r) => { resolveRetryGate = r })
      await page.locator('.tt-end-act', { hasText: 'Try again' }).click()
      await retryEmptyDone
      await page.locator('.tt-end').waitFor({ state: 'detached' })
      marks = []
      activeTurns = []
      const emptyRetryMsg = {
        id: 'm91', author: 'sprout', kind: 'message', engine: 'claude-code', model: 'claude-sonnet-4-6',
        at: atIso(74), text: 'Got it — retrying after the empty result worked.', did: [],
      }
      extraMessages.push(emptyRetryMsg)
      app.emit(sourceId, { type: 'turn.mark', persona: 'sprout', text: null })
      app.emit(sourceId, { type: 'message.done', message: emptyRetryMsg })
      app.emit(sourceId, { type: 'turn.finished', persona: 'sprout' })
      await page.locator('.tt-message[data-message-id="m91"] .tt-reply-footer').waitFor()

      // ── 9c. Part 3: session exited (kind: 'killed') shows capsule & retries cleanly ──
      const exitedMark = {
        persona: 'sprout',
        text: "Sprout's turn ended: its session exited",
        at: atIso(76),
        kind: 'killed',
        provider: 'claude-code',
        model: 'claude-sonnet-4-6',
        reason: 'Stopped unexpectedly',
        summary: "Sprout couldn't finish",
        button: 'retry',
        button_label: 'Try again',
        error: "Sprout's turn ended: its session exited",
        retryable: true,
      }
      marks = [exitedMark]
      app.emit(sourceId, { type: 'turn.mark', ...exitedMark })
      await page.locator('.tt-end[data-failure="killed"]').waitFor()
      await scrollBottom()
      await settle(page)
      const exitedCap = await measureCapsule(page)
      assert.equal(exitedCap.inAuthorRun, true, 'session-exited failure stays in agent turn')
      assert.equal(exitedCap.reasonText, 'Stopped unexpectedly')
      assert.equal(exitedCap.actionText, 'Try again')
      assert.equal(await page.locator('.exitline.tt-system', { hasText: 'session exited' }).count(), 0, 'no centered Loam line for session exited')

      const retryExitDone = new Promise((r) => { resolveRetryGate = r })
      await page.locator('.tt-end-act', { hasText: 'Try again' }).click()
      await retryExitDone
      await page.locator('.tt-end').waitFor({ state: 'detached' })
      marks = []
      activeTurns = []
      const exitRetryMsg = {
        id: 'm92', author: 'sprout', kind: 'message', engine: 'claude-code', model: 'claude-sonnet-4-6',
        at: atIso(78), text: 'Back online after the session exited.', did: [],
      }
      extraMessages.push(exitRetryMsg)
      app.emit(sourceId, { type: 'turn.mark', persona: 'sprout', text: null })
      app.emit(sourceId, { type: 'message.done', message: exitRetryMsg })
      app.emit(sourceId, { type: 'turn.finished', persona: 'sprout' })
      await page.locator('.tt-message[data-message-id="m92"] .tt-reply-footer').waitFor()

      // Restore noWordsMark before width audit / Ask handoff.
      marks = [noWordsMark]
      app.emit(sourceId, { type: 'turn.mark', ...noWordsMark })
      await page.locator('.tt-end[data-failure="provider_error"]').waitFor()

      // ── 10. Single-line phone width audit across EVERY shipped reason + action pair ──
      const shippedAudit = []
      if (!wide) {
        const shippedCases = [
          { kind: 'network', reason: 'Lost the connection', button: 'retry', button_label: 'Try again' },
          { kind: 'provider_error', reason: 'Antigravity didn’t answer', button: 'retry', button_label: 'Try again' },
          { kind: 'limit', reason: 'Limit reached · back 9:40 PM', button: 'switch_model', button_label: 'Switch model' },
          { kind: 'limit', reason: 'Limit reached · back Thu 9:40 PM', button: 'switch_model', button_label: 'Switch model' },
          { kind: 'limit', reason: 'Limit reached · back Wed 11:45 PM', button: 'switch_model', button_label: 'Switch model' },
          { kind: 'limit', reason: 'Limit reached · back Nov 29', button: 'switch_model', button_label: 'Switch model' },
          { kind: 'limit', reason: 'Limit reached', button: 'retry', button_label: 'Try again' },
          { kind: 'limit', reason: 'Out of Fireworks credit', button: 'check_key', button_label: 'Check key' },
          { kind: 'signin', reason: 'Claude signed you out', button: 'signin', button_label: 'Sign in' },
          { kind: 'signin', reason: 'ChatGPT signed you out', button: 'signin', button_label: 'Sign in' },
          { kind: 'signin', reason: 'Antigravity signed you out', button: 'signin', button_label: 'Sign in' },
          { kind: 'signin', reason: 'OpenCode key needed', button: 'check_key', button_label: 'Check key' },
          { kind: 'bad_attachment', reason: 'Couldn’t read the attachment', button: null, button_label: null },
          { kind: 'empty', reason: 'Ended without a reply', button: 'retry', button_label: 'Try again' },
          { kind: 'no_room', reason: 'Loam ran out of room', button: 'retry', button_label: 'Try again' },
          { kind: 'killed', reason: 'Ran out of memory', button: 'retry', button_label: 'Try again' },
          { kind: 'killed', reason: 'Stopped unexpectedly', button: 'retry', button_label: 'Try again' },
          { kind: 'killed', reason: 'Loam restarted', button: 'retry', button_label: 'Try again' },
        ]
        for (let idx = 0; idx < shippedCases.length; idx += 1) {
          const c = shippedCases[idx]
          app.emit(sourceId, {
            type: 'turn.mark',
            persona: 'sprout',
            text: `Sprout’s turn failed: ${c.reason}`,
            at: atIso(80 + idx),
            kind: c.kind,
            provider: 'claude-code',
            model: 'claude-sonnet-4-6',
            reason: c.reason,
            summary: c.reason,
            button: c.button,
            button_label: c.button_label,
            error: c.reason,
            retryable: c.button !== null,
          })
          await page.waitForFunction((expected) => document.querySelector('.tt-end-reason')?.textContent?.trim() === expected, c.reason)
          await settle(page)
          const m = await measureCapsule(page)
          shippedAudit.push({
            reason: c.reason,
            action: c.button_label,
            topH: Math.round(m.topRect.height * 10) / 10,
            reasonLines: m.reasonLines,
            actLines: m.actLines,
            reasonClipped: m.reasonClipped,
            actClipped: m.actClipped,
            overflow: m.overflow,
          })
          assert.ok(m.overflow <= 0, `390px overflow for "${c.reason}": ${m.overflow}`)
          assert.ok(m.topRect.height <= 50, `390px wrapped capsule for "${c.reason}": height=${m.topRect.height}`)
          assert.equal(m.reasonLines, 1, `390px reason wrapped for "${c.reason}"`)
          if (c.button) {
            assert.equal(m.actLines, 1, `390px action wrapped for "${c.reason}" | "${c.button_label}"`)
            assert.equal(m.actClipped, false, `390px action clipped for "${c.reason}" | "${c.button_label}"`)
          }
        }
        // Restore noWordsMark before testing Ask handoff.
        app.emit(sourceId, { type: 'turn.mark', ...noWordsMark })
        await page.waitForFunction(() => document.querySelector('.tt-end-reason')?.textContent?.trim() === 'Claude didn’t answer')
      }

      // ── 11. "Ask <agent> about this" inside opened capsule creates a dedicated thread ──
      await page.locator('.tt-end-why').click()
      await page.waitForFunction(() => document.querySelector('.tt-end')?.getAttribute('data-open') === 'true')
      await Promise.all([
        page.waitForResponse((r) => r.url().includes('/api/threads/err-thread-1/messages') && r.request().method() === 'PUT' && r.ok()),
        page.locator('.tt-end-ask').click(),
      ])
      await page.waitForFunction(() => location.pathname === '/threads/err-thread-1')
      await page.locator('[data-error-handoff-card]').waitFor()
      assert.equal(createdThreads.length, 1)
      assert.equal(handoffPuts.length, 1)
      assert.equal(handoffPuts[0].threadId, 'err-thread-1')
      assert.equal(handoffPuts[0].body.error_handoff.route, `/threads/${sourceId}`)

      assert.equal(stepReads.includes('m80'), false, `out-of-band post must not fetch /steps (got ${JSON.stringify(stepReads)})`)
      assert.deepEqual(errors, [], `zero console/page errors at ${width} ${mode}: ${errors.join('; ')}`)
      summary.push({ width, mode, gaveUp, limitCap, signinCap, noWordsCap, shippedAudit })
      console.log(`PASS journey-failed-reply ${width} ${mode}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
  if (out) {
    await writeFile(path.join(out, 'results.json'), JSON.stringify(summary, null, 2))
  }
} finally {
  await browser.close()
}
process.exit(0)
