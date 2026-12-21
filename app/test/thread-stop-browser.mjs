// Verify per-agent Stop on the live Thinking/replying line, settled grey Stopped
// mark (surviving reload), icon centering, 390px long-name layout, cross-thread/agent
// isolation, re-messaging a stopped agent, and untouched Activity/member-sheet End
// in real Chromium at 390 and 1440, light and dark.
import assert from 'node:assert/strict'
import { readFile, mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'

const out = process.env.THREAD_STOP_EVIDENCE || ''
if (out) await mkdir(out, { recursive: true })
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, headless: true, args: ['--no-sandbox', '--disable-gpu'] })
const appSource = await readFile(new URL('../public/app.js', import.meta.url), 'utf8')
const id = 'a-quieter-week'
const at = '2026-12-21T16:00:00Z'
const measurements = []

try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) {
    const app = await oneProductFixture()
    const errors = []
    const threadClients = new Set()
    const listClients = new Set()
    const liveClients = new Set()
    const deletes = []
    let holdDelete = null
    let nextId = 50

    const agents = [
      ...app.f.agents,
      { id: 'barnabas', name: 'Barnabas Montgomery-Featherstone', archived: false },
    ]
    const original = await app.f.api('GET', `/threads/${id}`)
    const box = {
      ram_total_mb: 16384,
      ram_used_mb: 5120,
      can_start: 12,
      sessions: { live: 3 },
      units: { engineer_jobs: { count: 0, mb: 0 }, wakes: { count: 0, mb: 0 } },
    }
    const makeLiveRow = (sid, agent, threadId, state = 'working') => ({
      id: sid,
      agent,
      engine: agent === 'quill' ? 'codex' : 'claude-code',
      model: null,
      kind: 'thread',
      thread_id: threadId,
      thread_title: threadId === id ? 'Two agents in parallel' : 'Another thread',
      title: null,
      state,
      started_at: at,
      last_active: at,
      rss_mb: 240,
      ending: { loses_work: state === 'working', text: state === 'working' ? 'ends a turn in progress' : 'resumes later' },
    })

    let liveSessions = [
      makeLiveRow('sess-sprout-main', 'sprout', id, 'working'),
      makeLiveRow('sess-quill-main', 'quill', id, 'working'),
      makeLiveRow('sess-sprout-other', 'sprout', 'other-thread', 'working'),
    ]
    let members = [
      { persona: 'sprout', engine: 'claude-code', model: 'claude-sonnet-4-6', running: true, busy: true, working: true, background: 0, background_tasks: [] },
      { persona: 'quill', engine: 'codex', model: 'gpt-5.4', running: true, busy: true, working: true, background: 0, background_tasks: [] },
    ]
    let turns = [
      { persona: 'sprout', engine: 'claude-code', model: 'claude-sonnet-4-6', started_at: at },
      { persona: 'quill', engine: 'codex', model: 'gpt-5.4', started_at: '2026-12-21T16:00:01Z' },
    ]
    const messages = [
      { id: 'm40', author: 'you', kind: 'message', at, text: '@sprout @quill Compare both deployment options and list the trade-offs.' },
    ]
    const drafts = new Map([['sprout', 'Option A keeps the worker stateless and avoids extra disk locks, though it adds one network hop on cold starts.']])

    const summary = () => ({
      ...original.thread,
      title: 'Two agents in parallel',
      default: 'sprout',
      members,
      unread: 0,
      last: { author: messages.at(-1).author, text: messages.at(-1).text, at },
      background: 0,
      working: members.filter((m) => m.working).length,
    })
    const snapshot = () => ({
      type: 'thread.snapshot',
      thread: id,
      turn: turns[0] ?? null,
      turns: turns.map((t) => drafts.has(t.persona) ? { ...t, draft: drafts.get(t.persona) } : t),
      members,
      marks: [],
      pending: [],
    })
    const livePayload = () => ({
      type: 'sessions.live',
      sessions: liveSessions,
      box: { ...box, sessions: { live: liveSessions.length } },
    })
    const json = (res, body, status = 200) => { res.writeHead(status, { 'content-type': 'application/json' }); res.end(JSON.stringify(body)) }
    const write = (res, e) => res.write(`data: ${JSON.stringify(e)}\n\n`)
    const emit = (e) => { for (const res of threadClients) write(res, e) }
    const emitLive = () => { const p = livePayload(); for (const res of liveClients) write(res, p) }
    const publish = () => {
      emit({ type: 'members', thread: id, members, background: 0, working: summary().working })
      for (const res of listClients) write(res, { type: 'thread.changed', thread: id, summary: summary() })
    }

    app.routes['GET /v1/agents'] = (req, res) => json(res, { agents })
    app.routes['GET /v1/threads'] = (req, res) => json(res, { threads: [summary()], agents })
    app.routes['GET /v1/threads/events'] = (req, res) => {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      write(res, { type: 'threads.snapshot', threads: [summary()], agents })
      listClients.add(res); res.on('close', () => listClients.delete(res))
    }
    app.routes[`GET /v1/threads/${id}`] = (req, res) => json(res, {
      ...original, thread: summary(), messages, has_more: false,
      turns: snapshot().turns, turn: snapshot().turns[0] ?? null, marks: [], pending: [],
    })
    app.routes[`GET /v1/threads/${id}/events`] = (req, res) => {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(': open ping=15000\n\n')
      write(res, snapshot())
      threadClients.add(res); res.on('close', () => threadClients.delete(res))
    }
    app.routes[`GET /v1/threads/${id}/steps`] = (req, res) => json(res, { error: 'No full record for this reply' }, 404)
    app.routes['GET /v1/sessions/live'] = (req, res) => json(res, { sessions: liveSessions, box: { ...box, sessions: { live: liveSessions.length } } })
    app.routes['GET /v1/sessions/live/events'] = (req, res) => {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(': open ping=15000\n\n')
      write(res, livePayload())
      liveClients.add(res); res.on('close', () => liveClients.delete(res))
    }
    app.routes['DELETE /v1/sessions/sess-sprout-main'] = async (req, res) => {
      deletes.push('sess-sprout-main')
      if (holdDelete) {
        const wait = holdDelete
        holdDelete = null
        await wait
      }
      liveSessions = liveSessions.filter((s) => s.id !== 'sess-sprout-main')
      const partialText = drafts.get('sprout')
      drafts.delete('sprout')
      if (partialText) {
        const partial = { id: `m${nextId++}`, author: 'sprout', kind: 'message', engine: 'claude-code', model: 'claude-sonnet-4-6', at: '2026-12-21T16:00:12Z', text: partialText }
        messages.push(partial)
        emit({ type: 'message.done', message: partial })
      }
      const ended = { id: `m${nextId++}`, author: 'system', kind: 'system', at: '2026-12-21T16:00:13Z', text: "Sam ended Sprout's turn" }
      messages.push(ended)
      emit({ type: 'message.done', message: ended })
      turns = turns.filter((t) => t.persona !== 'sprout')
      members = members.map((m) => m.persona === 'sprout' ? { ...m, working: false, busy: false, running: false } : m)
      emit({ type: 'turn.finished', persona: 'sprout' })
      publish()
      emitLive()
      json(res, { session_id: 'sess-sprout-main', ended_turn_in: id })
    }
    app.routes['DELETE /v1/sessions/sess-quill-main'] = (req, res) => {
      deletes.push('sess-quill-main')
      json(res, { session_id: 'sess-quill-main', ended_turn_in: id })
    }
    app.routes['DELETE /v1/sessions/sess-sprout-other'] = (req, res) => {
      deletes.push('sess-sprout-other')
      json(res, { session_id: 'sess-sprout-other', ended_turn_in: 'other-thread' })
    }
    app.routes[`POST /v1/threads/${id}/messages`] = (req, res, url, raw) => {
      const body = JSON.parse(raw)
      const userMsg = { id: `m${nextId++}`, author: 'you', kind: 'message', at: '2026-12-21T16:01:00Z', text: body.text }
      messages.push(userMsg)
      emit({ type: 'message.done', message: userMsg })
      json(res, { accepted: true, message: userMsg })
      // Stopped agent answers the follow-up right away.
      setTimeout(() => {
        members = members.map((m) => m.persona === 'sprout' ? { ...m, working: true, busy: true, running: true } : m)
        turns.push({ persona: 'sprout', engine: 'claude-code', model: 'claude-sonnet-4-6', started_at: '2026-12-21T16:01:01Z' })
        liveSessions = [...liveSessions, makeLiveRow('sess-sprout-main-2', 'sprout', id, 'working')]
        emit({ type: 'turn.started', persona: 'sprout', engine: 'claude-code', model: 'claude-sonnet-4-6', started_at: '2026-12-21T16:01:01Z' })
        publish(); emitLive()
        setTimeout(() => {
          const reply = { id: `m${nextId++}`, author: 'sprout', kind: 'message', engine: 'claude-code', model: 'claude-sonnet-4-6', at: '2026-12-21T16:01:03Z', text: 'Got it — checking the second option instead.' }
          messages.push(reply)
          turns = turns.filter((t) => t.persona !== 'sprout')
          members = members.map((m) => m.persona === 'sprout' ? { ...m, working: false, busy: false, running: false } : m)
          liveSessions = liveSessions.map((s) => s.id === 'sess-sprout-main-2' ? { ...s, state: 'idle' } : s)
          emit({ type: 'message.done', message: reply })
          emit({ type: 'turn.finished', persona: 'sprout' })
          publish(); emitLive()
        }, 120)
      }, 60)
    }

    const context = await browser.newContext({
      viewport: { width, height: width === 390 ? 844 : 960 },
      colorScheme: theme,
      reducedMotion: 'reduce',
      isMobile: width === 390,
      hasTouch: width === 390,
    })
    await context.route('**/app.js', (route) => route.fulfill({
      contentType: 'text/javascript',
      body: appSource + '\nglobalThis.__stopTest = { threads, running, state, schedule };',
    }))
    const page = await context.newPage()
    page.setDefaultTimeout(10000)
    page.on('pageerror', (e) => errors.push(e.message))

    const settle = () => page.evaluate(async () => {
      await document.fonts.ready
      await new Promise(requestAnimationFrame)
      await new Promise(requestAnimationFrame)
    })
    const snap = async (slug) => {
      await settle()
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false, `${slug} horizontal overflow`)
      if (out) await page.screenshot({ path: path.join(out, `${slug}-${width}-${theme}.png`), animations: 'disabled' })
    }
    const measureStopPills = () => page.evaluate(() => [...document.querySelectorAll('.tt-stop-btn')].map((btn) => {
      const pill = btn.querySelector('.tt-stop-pill')
      const svg = btn.querySelector('.tt-stop-icon')
      const rectEl = svg?.querySelector('rect')
      const label = btn.querySelector('.tt-stop-label')
      const br = btn.getBoundingClientRect()
      const pr = pill.getBoundingClientRect()
      const sr = svg.getBoundingClientRect()
      const rr = rectEl.getBoundingClientRect()
      const lr = label.getBoundingClientRect()
      const cs = getComputedStyle(pill)
      return {
        persona: btn.dataset.stopPersona,
        btn: { width: +br.width.toFixed(2), height: +br.height.toFixed(2), cssWidth: btn.offsetWidth, cssHeight: btn.offsetHeight },
        pill: { left: +pr.left.toFixed(2), right: +pr.right.toFixed(2), width: +pr.width.toFixed(2), height: +pr.height.toFixed(2), centerY: +((pr.top + pr.bottom) / 2).toFixed(2) },
        svg: { width: +sr.width.toFixed(2), height: +sr.height.toFixed(2), centerY: +((sr.top + sr.bottom) / 2).toFixed(2) },
        square: { width: +rr.width.toFixed(2), height: +rr.height.toFixed(2), centerY: +((rr.top + rr.bottom) / 2).toFixed(2) },
        deltaY: +(((rr.top + rr.bottom) / 2) - ((pr.top + pr.bottom) / 2)).toFixed(2),
        labelHeight: +lr.height.toFixed(2),
        bg: cs.backgroundColor,
        color: cs.color,
        viewportWidth: window.innerWidth,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
      }
    }))

    try {
      await page.goto(`${app.url}/threads/${id}`, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction(() => globalThis.__stopTest?.threads?.st?.open && !globalThis.__stopTest.threads.st.open.loading)
      await page.locator('[data-stop-persona="sprout"]').waitFor()
      await page.locator('[data-stop-persona="quill"]').waitFor()
      await settle()

      // 1. Two agents running in one thread with two Stops.
      const bothMetrics = await measureStopPills()
      assert.equal(bothMetrics.length, 2, 'two running agents show two Stop pills')
      for (const m of bothMetrics) {
        assert.ok(m.btn.cssWidth >= 44 && m.btn.cssHeight >= 44, `44px CSS hit target: ${JSON.stringify(m)}`)
        assert.ok(Math.abs(m.deltaY) <= 0.75, `square centred vertically in pill (deltaY=${m.deltaY}): ${JSON.stringify(m)}`)
        assert.ok(m.pill.right <= m.viewportWidth, `pill within viewport: ${JSON.stringify(m)}`)
        assert.equal(m.overflow <= 0, true, `no horizontal overflow: ${JSON.stringify(m)}`)
      }
      await snap('both-running')

      // 2. Tap Stop on Sprout (held DELETE verifies pending state and blocks double-tap).
      let releaseDelete
      holdDelete = new Promise((resolve) => { releaseDelete = resolve })
      await page.locator('[data-stop-persona="sprout"]').click()
      await page.waitForFunction(() => {
        const b = document.querySelector('[data-stop-persona="sprout"]')
        return b && b.disabled && b.textContent.includes('Stopping…')
      })
      // Second click while disabled/pending does not send a second DELETE.
      await page.locator('[data-stop-persona="sprout"]').click({ force: true })
      assert.equal(await page.locator('[data-stop-persona="quill"]').isDisabled(), false, 'Quill Stop stays interactive')
      assert.equal(await page.locator('#draft').inputValue(), '', 'composer stays empty; sent message is not put back')
      releaseDelete()

      // Wait for Sprout's Stop pill to vanish and grey Stopped mark to appear while Quill keeps Thinking.
      await page.locator('[data-stop-persona="sprout"]').waitFor({ state: 'detached' })
      await page.locator('[data-author="sprout"] .tt-stopped').waitFor()
      await page.locator('[data-stop-persona="quill"]').waitFor()

      assert.deepEqual(deletes, ['sess-sprout-main'], 'DELETE targeted only Sprout in this thread')
      assert.equal(await page.locator('[data-author="sprout"]').count(), 1, 'Sprout partial text and Stopped share one author run')
      assert.match(await page.locator('[data-author="sprout"]').innerText(), /Option A keeps the worker stateless/)
      assert.equal((await page.locator('[data-author="sprout"] .tt-stopped').innerText()).trim(), 'Stopped')

      const stoppedIconMetrics = await page.evaluate(() => {
        const wrap = document.querySelector('[data-author="sprout"] .tt-stopped')
        const svg = wrap.querySelector('.tt-stopped-icon')
        const rectEl = svg.querySelector('rect')
        const label = wrap.querySelector('.tt-stopped-label')
        const wr = wrap.getBoundingClientRect()
        const rr = rectEl.getBoundingClientRect()
        const lr = label.getBoundingClientRect()
        return {
          wrapCenterY: +((wr.top + wr.bottom) / 2).toFixed(2),
          squareCenterY: +((rr.top + rr.bottom) / 2).toFixed(2),
          labelCenterY: +((lr.top + lr.bottom) / 2).toFixed(2),
          deltaY: +(((rr.top + rr.bottom) / 2) - ((lr.top + lr.bottom) / 2)).toFixed(2),
          color: getComputedStyle(wrap).color,
        }
      })
      assert.ok(Math.abs(stoppedIconMetrics.deltaY) <= 1.25, `Stopped square aligned with label: ${JSON.stringify(stoppedIconMetrics)}`)
      await snap('one-stopped')

      // 3. Reload: Sprout must NOT show as running, and Stopped mark + partial text survive.
      await page.reload({ waitUntil: 'domcontentloaded' })
      await page.waitForFunction(() => globalThis.__stopTest?.threads?.st?.open && !globalThis.__stopTest.threads.st.open.loading)
      await page.locator('[data-author="sprout"] .tt-stopped').waitFor()
      await page.locator('[data-stop-persona="quill"]').waitFor()
      assert.equal(await page.locator('[data-stop-persona="sprout"]').count(), 0, 'reload does not show stopped agent as running')
      assert.match(await page.locator('[data-author="sprout"]').innerText(), /Option A keeps the worker stateless/)

      // 4. Long agent name at 390 and 1440: pill must not overflow or wrap.
      members = [...members, { persona: 'barnabas', engine: 'claude-code', model: 'claude-sonnet-4-6', running: true, busy: true, working: true, background: 0, background_tasks: [] }]
      turns = [...turns, { persona: 'barnabas', engine: 'claude-code', model: 'claude-sonnet-4-6', started_at: '2026-12-21T16:00:20Z' }]
      liveSessions = [...liveSessions, makeLiveRow('sess-barnabas-main', 'barnabas', id, 'working')]
      emit({ type: 'turn.started', persona: 'barnabas', engine: 'claude-code', model: 'claude-sonnet-4-6', started_at: '2026-12-21T16:00:20Z' })
      publish(); emitLive()
      await page.locator('[data-stop-persona="barnabas"]').waitFor()
      await settle()
      const longMetrics = (await measureStopPills()).find((m) => m.persona === 'barnabas')
      assert.ok(longMetrics, 'long-name agent renders Stop pill')
      assert.ok(longMetrics.pill.right <= longMetrics.viewportWidth, `long-name Stop pill stays inside viewport: ${JSON.stringify(longMetrics)}`)
      assert.ok(longMetrics.labelHeight <= 20, `Stop pill stays single-line: ${JSON.stringify(longMetrics)}`)
      assert.ok(Math.abs(longMetrics.deltaY) <= 0.75, `long-name square centred in pill: ${JSON.stringify(longMetrics)}`)
      assert.equal(longMetrics.overflow <= 0, true, `no horizontal overflow with long agent name: ${JSON.stringify(longMetrics)}`)
      if (width === 390) await snap('long-name')

      // Clear Barnabas before follow-up message test.
      turns = turns.filter((t) => t.persona !== 'barnabas')
      members = members.filter((m) => m.persona !== 'barnabas')
      liveSessions = liveSessions.filter((s) => s.id !== 'sess-barnabas-main')
      emit({ type: 'turn.finished', persona: 'barnabas' })
      publish(); emitLive()
      await page.locator('[data-stop-persona="barnabas"]').waitFor({ state: 'detached' })

      // 5. Stopped agent can be messaged again straight away and answers while Quill still runs.
      await page.locator('#draft').fill('@sprout Actually check the second option instead.')
      await page.locator('.roundsend').click()
      await page.getByText('Got it — checking the second option instead.', { exact: true }).waitFor()
      await page.locator('[data-stop-persona="quill"]').waitFor()

      // 6. Member sheet "End session" still routes through Activity confirmation for working Quill.
      await page.getByTitle('Thread details', { exact: true }).click()
      const endLink = page.locator('.run-member-end').first()
      await endLink.waitFor()
      await endLink.click()
      await page.locator('.run-confirm').waitFor()
      assert.equal(deletes.includes('sess-quill-main'), false, 'member sheet End session still asks to confirm')

      assert.deepEqual(errors, [], `browser page errors: ${errors.join('; ')}`)
      measurements.push({ width, theme, bothMetrics, stoppedIconMetrics, longMetrics })
      console.log(`PASS ${width} ${theme} (deltaY=${bothMetrics.map((m) => m.deltaY).join(',')}, longRight=${longMetrics.pill.right}/${longMetrics.viewportWidth})`)
    } finally {
      await context.close()
      await app.close()
    }
  }
  if (out) await writeFile(path.join(out, 'metrics.json'), JSON.stringify(measurements, null, 2) + '\n')
} finally {
  await browser.close()
}
