// Real Chromium verification for issue #80: scrolling to the bottom of a tall
// trailing card (expanded agent draft card, expansion landing at the raw bottom,
// or tall trailing approval) stays put across real pageHeartbeat redraws and
// resizes at phone (390px) and desktop (1440px), while reaching the bottom still
// marks an unread thread read and resting at the capped target keeps streaming
// replies in view above the card.
//
// Run (from app/):
//   LOAM_CHROME=/usr/bin/chromium-headless-shell node test/trailing-card-scroll-browser.mjs
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import path from 'node:path'
import { until } from './harness.js'
import { oneProductFixture } from './one-product-fixture.mjs'

const CHROME = process.env.LOAM_CHROME || process.env.APP_PREVIEW_CHROME || '/usr/bin/chromium-headless-shell'

const scout = { id: 'scout', name: 'Scout' }
const at = (minute) => new Date(Date.UTC(2026, 11, 1, 18, minute)).toISOString()
const msg = (n, author, text, extra = {}) => ({
  id: `m${n}`,
  kind: author === 'system' ? 'system' : 'message',
  author,
  text,
  at: at(n),
  ...(author !== 'you' && author !== 'system' ? { engine: 'claude-code' } : {}),
  ...extra,
})

const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' })
  res.end(JSON.stringify(body))
}
const sse = (res, event) => {
  res.writeHead(200, { 'content-type': 'text/event-stream' })
  res.write(`: open ping=15000\n\ndata: ${JSON.stringify(event)}\n\n`)
}

// Long soul + understanding so the expanded card is taller than both 390x844 and 1440x900 panes.
const LONG_SOUL = [
  '# Alder',
  '',
  'A calm archivist who keeps reading lists, book notes, and reference shelves tidy.',
  '',
  ...Array.from({ length: 18 }, (_, i) =>
    `## Principle ${i + 1}\n\nNotice recurring themes across the books finished this season and keep short, legible annotations that remain useful months later without crowding the page.`),
].join('\n')

const LONG_UNDERSTANDING = [
  '## Scope',
  '',
  '- Reading lists, book notes, and highlights in the library folder.',
  '- Never modifies project folders or sends outside messages.',
  '',
  ...Array.from({ length: 6 }, (_, i) =>
    `- Habit ${i + 1}: keep every note concise, linked to the chapter it came from, and easy to skim on a phone.`),
].join('\n')

// Medium draft: expanded card fits inside the pane (`cardH + 24 <= visibleH`)
// while still tall enough (~620–680px) that `threadPinTarget` caps above the
// raw bottom (`cap < max`), so `focusDraftCard`'s destination is the raw bottom.
const MEDIUM_SOUL_DESKTOP = [
  '# Birch',
  '',
  'A concise gardener who tracks seasonal planting windows, soil notes, and frost alerts.',
  '',
  ...Array.from({ length: 17 }, (_, i) =>
    `- Guideline ${i + 1}: keep each bed note dated by week and flag watering or frost changes early.`),
].join('\n')

const MEDIUM_SOUL_PHONE = [
  '# Birch',
  '',
  'A concise gardener who tracks seasonal planting windows and soil notes.',
  '',
  ...Array.from({ length: 8 }, (_, i) =>
    `- Guideline ${i + 1}: keep each bed note dated and call out frost risk early.`),
].join('\n')

async function launchCdp({ width, height, theme = 'light' }) {
  const dir = mkdtempSync(path.join(tmpdir(), 'loam-trailing-cdp-'))
  const proc = spawn(
    CHROME,
    [
      '--headless', '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage',
      '--hide-scrollbars', '--remote-debugging-port=0',
      `--user-data-dir=${path.join(dir, 'profile')}`,
      `--window-size=${width},${height}`, 'about:blank',
    ],
    { stdio: 'ignore', detached: true },
  )
  const exited = new Promise((resolve) => proc.once('exit', resolve))
  const port = await new Promise((resolve, reject) => {
    const start = Date.now()
    const poll = () => {
      const f = path.join(dir, 'profile', 'DevToolsActivePort')
      if (existsSync(f)) {
        const p = Number(readFileSync(f, 'utf8').split(/\r?\n/)[0])
        if (p) return resolve(p)
      }
      if (Date.now() - start > 10000) return reject(new Error('Chromium DevTools port timeout'))
      setTimeout(poll, 30)
    }
    poll()
  })
  const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json()
  const pageTarget = targets.find((t) => t.type === 'page')
  const ws = new WebSocket(pageTarget.webSocketDebuggerUrl)
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej })
  let seq = 0
  const pending = new Map()
  const errors = []
  ws.onmessage = ({ data }) => {
    const payload = JSON.parse(data)
    if (payload.method === 'Runtime.exceptionThrown') {
      errors.push(payload.params?.exceptionDetails?.exception?.description || payload.params?.exceptionDetails?.text || 'pageerror')
    }
    if (payload.id && pending.has(payload.id)) {
      const { resolve, reject } = pending.get(payload.id)
      pending.delete(payload.id)
      if (payload.error) reject(new Error(payload.error.message))
      else resolve(payload.result)
    }
  }
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq
    pending.set(id, { resolve, reject })
    ws.send(JSON.stringify({ id, method, params }))
  })
  await send('Page.enable')
  await send('Runtime.enable')
  await send('Emulation.setDeviceMetricsOverride', {
    width, height, deviceScaleFactor: 2, mobile: width <= 480,
  })
  await send('Emulation.setEmulatedMedia', {
    features: [
      { name: 'prefers-color-scheme', value: theme },
      { name: 'prefers-reduced-motion', value: 'reduce' },
    ],
  })
  const evalJs = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text)
    return r.result?.value
  }
  const waitFor = async (expression, ms = 10000) => {
    const start = Date.now()
    while (Date.now() - start < ms) {
      if (await evalJs(expression)) return
      await new Promise((r) => setTimeout(r, 40))
    }
    const diag = await evalJs(`({ href: location.href, ready: document.readyState, title: document.title, drafts: document.querySelectorAll('.agent-draft-card').length, msgs: document.querySelectorAll('[data-message-id]').length })`).catch(() => null)
    throw new Error(`Timeout waiting for: ${expression} (diag=${JSON.stringify(diag)}, errors=${JSON.stringify(errors)})`)
  }
  const settle = () => evalJs(`new Promise(r => document.fonts.ready.then(() => requestAnimationFrame(() => requestAnimationFrame(r))))`)
  const close = async () => {
    try {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ id: ++seq, method: 'Browser.close', params: {} }))
      }
    } catch {}
    try { ws.close() } catch {}
    const killGroup = (sig) => {
      try { process.kill(-proc.pid, sig) } catch { try { proc.kill(sig) } catch {} }
    }
    killGroup('SIGTERM')
    await Promise.race([exited, new Promise((r) => setTimeout(r, 1500))])
    killGroup('SIGKILL')
    rmSync(dir, { recursive: true, force: true })
  }
  return { send, evalJs, waitFor, settle, errors, close }
}

async function readStream(cdp) {
  return cdp.evalJs(`(() => {
    const s = document.querySelector('.tt-stream')
    const dock = document.querySelector('.tt-conversation .thread-dock')
    const card = document.querySelector('.agent-draft-card')
    const actions = document.querySelector('.agent-draft-actions')
    if (!s) return null
    const sr = s.getBoundingClientRect()
    const dr = dock ? dock.getBoundingClientRect() : { top: sr.bottom }
    const visTop = sr.top
    const visBottom = Math.min(sr.bottom, dr.top)
    const max = Math.max(0, s.scrollHeight - s.clientHeight)
    const ar = actions ? actions.getBoundingClientRect() : null
    const cr = card ? card.getBoundingClientRect() : null
    const dockInset = parseFloat(getComputedStyle(s).paddingBottom) || 0
    return {
      scrollTop: s.scrollTop,
      max,
      atRawBottom: max - s.scrollTop <= 2,
      clientHeight: s.clientHeight,
      visibleH: Math.max(0, s.clientHeight - dockInset),
      cardHeight: cr ? cr.height : 0,
      actionsInView: ar ? (ar.top >= visTop - 2 && ar.bottom <= visBottom + 2) : false,
    }
  })()`)
}

async function verifyViewport({ width, height, theme }) {
  const app = await oneProductFixture({})
  const cdp = await launchCdp({ width, height, theme })

  try {
    const tallThread = {
      id: 't-tall-draft',
      title: 'Draft a library archivist',
      default: scout.id,
      members: [{ persona: scout.id, engine: 'claude-code' }],
      unread: 0,
    }
    const mediumThread = {
      id: 't-medium-draft',
      title: 'Draft a garden helper',
      default: scout.id,
      members: [{ persona: scout.id, engine: 'claude-code' }],
      unread: 0,
    }
    const unreadThread = {
      id: 't-unread-draft',
      title: 'Unread review thread',
      default: scout.id,
      members: [{ persona: scout.id, engine: 'claude-code' }],
      unread: 2,
    }
    const approvalThread = {
      id: 't-tall-approval',
      title: 'Tall approval review',
      default: scout.id,
      members: [{ persona: scout.id, engine: 'claude-code' }],
      unread: 0,
    }

    const baseMessages = Array.from({ length: 12 }, (_, i) =>
      msg(
        i + 1,
        i % 2 === 0 ? 'you' : scout.id,
        i % 2 === 0
          ? `Turn ${i + 1}: let us make sure the new agent stays focused on calm, concise reading notes.`
          : `Reply ${i + 1}: noted — I will keep the soul grounded in short notes and clear boundaries so it stays easy to work with.`,
      ),
    )
    const tallMessages = [
      ...baseMessages,
      msg(13, 'system', 'Scout drafted a new agent: Alder (draft d-tall, revision 1)'),
    ]
    const mediumMessages = [
      ...baseMessages,
      msg(13, 'system', 'Scout drafted a new agent: Birch (draft d-med, revision 1)'),
    ]
    const unreadMessages = [
      ...Array.from({ length: 14 }, (_, i) =>
        msg(
          i + 1,
          i % 2 === 0 ? 'you' : scout.id,
          i % 2 === 0
            ? `Earlier message ${i + 1} with enough detail to fill several lines in the thread history.`
            : `Earlier reply ${i + 1} explaining the background and decisions so the unread boundary starts well above the bottom.`,
        ),
      ),
      msg(15, 'system', 'Scout drafted a new agent: Alder (draft d-unread, revision 1)'),
    ]

    const tallDraft = {
      draft: 'd-tall',
      id: 'alder',
      name: 'Alder',
      rev: 1,
      ready: true,
      problems: [],
      about: 'A calm archivist who keeps reading lists and book notes tidy.',
      soul: LONG_SOUL,
      understanding: LONG_UNDERSTANDING,
    }
    const mediumDraft = {
      draft: 'd-med',
      id: 'birch',
      name: 'Birch',
      rev: 1,
      ready: true,
      problems: [],
      about: 'A concise gardener who tracks seasonal planting windows.',
      soul: width <= 480 ? MEDIUM_SOUL_PHONE : MEDIUM_SOUL_DESKTOP,
    }
    const unreadDraft = {
      ...tallDraft,
      draft: 'd-unread',
      about: [
        'A calm archivist who keeps reading lists, book notes, seasonal shelves, and long-running chapter annotations tidy.',
        'Also summarizes finished books and tracks reading goals across every quarter without cluttering the library.',
        'Always verifies titles and quotes carefully before adding them to your notes, and asks before reorganizing folders.',
      ].join(' '),
    }

    const approvalQuestion = {
      type: 'broker.permission_request',
      kind: 'question',
      request_id: 'req-tall-approval',
      session_id: 's-scout-1',
      persona: scout.id,
      tool_name: 'AskUserQuestion',
      message: 'Please answer these setup questions before I apply the changes.',
      questions: Array.from({ length: 6 }, (_, i) => ({
        id: `q${i + 1}`,
        header: `Step ${i + 1}`,
        question: `How should step ${i + 1} handle notes and archives in this workspace?`,
        options: [
          { label: `Option ${i + 1}A`, description: 'Keep the layout compact and preserve existing folder structure without moving older notes.' },
          { label: `Option ${i + 1}B`, description: 'Group recent summaries together and leave reference folders untouched until review.' },
          { label: `Option ${i + 1}C`, description: 'Ask before making changes to any shared or archived directory.' },
        ],
        other: false,
      })),
    }
    let pendingApprovals = [approvalQuestion]
    const answeredApprovals = []

    const streams = new Map()
    let heartbeats = 0
    let approvalHeartbeats = 0
    const seenCalls = []
    const allThreads = [tallThread, mediumThread, unreadThread, approvalThread]

    const r = app.routes
    r['GET /v1/agents'] = (_, res) => json(res, { agents: [scout] })
    r['GET /v1/agent-availability'] = (_, res) => json(res, { agents: {} })
    r['GET /v1/threads'] = (_, res) => json(res, { threads: allThreads, agents: [scout] })
    r['GET /v1/threads/events'] = (_, res) => sse(res, { type: 'threads.snapshot', threads: allThreads, agents: [scout] })
    r['GET /v1/agents/drafts'] = (_, res, url) => {
      const thread = url.searchParams.get('thread')
      if (thread === tallThread.id) return json(res, { drafts: [tallDraft] })
      if (thread === mediumThread.id) return json(res, { drafts: [mediumDraft] })
      if (thread === unreadThread.id) return json(res, { drafts: [unreadDraft] })
      return json(res, { drafts: [] })
    }

    const wireThread = (thread, messages, extra = {}) => {
      const set = new Set()
      streams.set(thread.id, set)
      r[`GET /v1/threads/${thread.id}`] = (_, res, url) => {
        if (thread.id === tallThread.id && url.searchParams.get('seen') === '0') heartbeats += 1
        if (thread.id === approvalThread.id && url.searchParams.get('seen') === '0') approvalHeartbeats += 1
        const dynamic = typeof extra === 'function' ? extra() : extra
        json(res, {
          thread,
          messages,
          has_more: false,
          turn: null,
          turns: [],
          ...dynamic,
        })
      }
      r[`PATCH /v1/threads/${thread.id}`] = (_, res, _url, raw) => {
        const body = JSON.parse(raw || '{}')
        if (body.seen) {
          seenCalls.push(thread.id)
          thread.unread = 0
        }
        json(res, thread)
      }
      r[`GET /v1/threads/${thread.id}/events`] = (_, res) => {
        set.add(res)
        res.on('close', () => set.delete(res))
        const dynamic = typeof extra === 'function' ? extra() : extra
        sse(res, {
          type: 'thread.snapshot',
          members: thread.members,
          turns: dynamic.turns ?? [],
          ...(dynamic.pending_permissions ? { pending: dynamic.pending_permissions } : {}),
        })
      }
    }

    wireThread(tallThread, tallMessages)
    wireThread(mediumThread, mediumMessages)
    wireThread(unreadThread, unreadMessages, { first_unseen_message_id: 'm10' })
    wireThread(approvalThread, baseMessages, () => ({
      turn: pendingApprovals.length ? { persona: scout.id, engine: 'claude-code' } : null,
      turns: pendingApprovals.length ? [{ persona: scout.id, engine: 'claude-code' }] : [],
      pending_permissions: pendingApprovals,
    }))
    r[`POST /v1/sessions/s-scout-1/permissions/${approvalQuestion.request_id}`] = (_, res, _url, raw) => {
      const body = JSON.parse(raw || '{}')
      answeredApprovals.push(body)
      pendingApprovals = []
      json(res, { ok: true })
      for (const s of streams.get(approvalThread.id)) {
        s.write(`data: ${JSON.stringify({ type: 'broker.permission_resolved', request_id: approvalQuestion.request_id })}\n\n`)
      }
    }

    // ------------------------------------------------------------------
    // Journey 1: Tall expanded draft card -> scroll to raw bottom ->
    // survive >1 real pageHeartbeat (5s each) + resize + Ask for changes
    // ------------------------------------------------------------------
    await cdp.send('Page.navigate', { url: `${app.url}/threads/${tallThread.id}` })
    await cdp.waitFor(`Boolean(document.querySelector('.agent-draft-card .agent-draft-more'))`)
    await until(() => streams.get(tallThread.id).size > 0)
    await cdp.settle()

    // On fresh open (resting at capped position), newest message above the draft card is in view.
    const latestVisible = await cdp.evalJs(`(() => {
      const s = document.querySelector('.tt-stream')
      const m = document.querySelector('[data-message-id="m12"]')
      const sr = s.getBoundingClientRect(), mr = m.getBoundingClientRect()
      return mr.bottom > sr.top + 8 && mr.top < sr.bottom
    })()`)
    assert.equal(latestVisible, true, `${width}px: fresh open keeps latest message in view above draft card`)

    // Streaming reply while resting at the capped position stays in view above the draft card.
    const pushTall = (ev) => {
      for (const s of streams.get(tallThread.id)) s.write(`data: ${JSON.stringify(ev)}\n\n`)
    }
    pushTall({ type: 'turn.started', persona: scout.id, engine: 'claude-code' })
    pushTall({ type: 'message.delta', persona: scout.id, draft: 'I also added a short checklist for finished books.' })
    await cdp.waitFor(`document.body.textContent.includes('short checklist for finished books')`)
    await cdp.settle()
    const streamVisible = await cdp.evalJs(`(() => {
      const s = document.querySelector('.tt-stream')
      const dock = document.querySelector('.tt-conversation .thread-dock')
      const d = document.querySelector('[data-message-id="draft:scout"]')
      const sr = s.getBoundingClientRect(), dr = dock.getBoundingClientRect(), r = d.getBoundingClientRect()
      return r.top >= sr.top - 2 && r.bottom <= Math.min(sr.bottom, dr.top) + 2
    })()`)
    assert.equal(streamVisible, true, `${width}px: streaming reply stays in view above draft card when resting at cap`)
    pushTall({ type: 'turn.finished', persona: scout.id })
    await cdp.settle()

    // Expand the tall agent draft card.
    await cdp.evalJs(`document.querySelector('.agent-draft-more').click()`)
    await cdp.waitFor(`document.querySelector('.agent-draft-card')?.getAttribute('data-expanded') === 'true'`)
    await cdp.settle()

    const expanded = await readStream(cdp)
    assert.ok(expanded.cardHeight > expanded.visibleH, `${width}px: expanded card (${expanded.cardHeight}px) must exceed pane visible height (${expanded.visibleH}px)`)

    // Scroll all the way to the raw bottom of the expanded card.
    await cdp.evalJs(`(() => {
      const s = document.querySelector('.tt-stream')
      s.scrollTop = s.scrollHeight
    })()`)
    await cdp.settle()

    const beforeHb = await readStream(cdp)
    assert.ok(beforeHb.atRawBottom, `${width}px: reached raw bottom before heartbeats (${JSON.stringify(beforeHb)})`)
    assert.ok(beforeHb.actionsInView, `${width}px: Create / Ask for changes in view at bottom`)

    // Wait through more than two real 5s pageHeartbeat intervals (~11.5s) and confirm
    // at least one heartbeat job refresh (`seen=0`) completed as well.
    const startHb = heartbeats
    const startedWait = Date.now()
    await until(() => Date.now() - startedWait >= 11500 && heartbeats >= startHb + 1, { timeout: 18000 })
    await cdp.settle()

    const elapsedMs = Date.now() - startedWait
    const afterHb = await readStream(cdp)
    assert.ok(
      Math.abs(afterHb.scrollTop - beforeHb.scrollTop) <= 2,
      `${width}px: scrollTop jumped after ${Math.round(elapsedMs / 1000)}s / ${heartbeats - startHb} job ticks (before=${beforeHb.scrollTop}, after=${afterHb.scrollTop}, max=${afterHb.max})`,
    )
    assert.ok(afterHb.actionsInView, `${width}px: Create / Ask for changes still in view after ${Math.round(elapsedMs / 1000)}s`)

    // Trigger a real ResizeObserver resize inside .msgcol while at the bottom.
    await cdp.evalJs(`(() => {
      const doc = document.querySelector('.agent-draft-doc')
      const bump = document.createElement('div')
      bump.style.height = '24px'
      doc.appendChild(bump)
    })()`)
    await cdp.settle()
    const afterResize = await readStream(cdp)
    assert.ok(
      Math.abs(afterResize.scrollTop - beforeHb.scrollTop) <= 2,
      `${width}px: scrollTop jumped after resize at bottom of card (before=${beforeHb.scrollTop}, after=${afterResize.scrollTop})`,
    )

    // Pressing Ask for changes at the bottom works and does not throw the reader up.
    await cdp.evalJs(`(() => {
      const btns = [...document.querySelectorAll('.agent-draft-actions button')]
      btns.find((b) => b.textContent.includes('Ask for changes')).click()
    })()`)
    await cdp.settle()
    const afterAsk = await readStream(cdp)
    assert.ok(
      Math.abs(afterAsk.scrollTop - beforeHb.scrollTop) <= 2,
      `${width}px: clicking Ask for changes must not jump up (before=${beforeHb.scrollTop}, after=${afterAsk.scrollTop})`,
    )
    const placeholder = await cdp.evalJs(`document.querySelector('#draft')?.placeholder`)
    assert.equal(placeholder, 'Tell Scout what to change')

    console.log(`${width}px ${theme}: Journey 1 passed (before=${Math.round(beforeHb.scrollTop)}, after ${Math.round(elapsedMs / 1000)}s / ${heartbeats - startHb} job ticks=${Math.round(afterHb.scrollTop)}, max=${Math.round(beforeHb.max)})`)

    // Verify leaving a thread from the bottom of a tall trailing card and returning
    // (in-app navigation, preserving `visits`) lands at latest instead of scrollTop 0.
    await cdp.evalJs(`(() => {
      const back = document.querySelector('.tt-head .panel-history-back, .tt-back')
      if (back) back.click()
    })()`)
    await cdp.waitFor(`Boolean(document.querySelector('[data-thread-row="${mediumThread.id}"] button'))`)
    await cdp.evalJs(`document.querySelector('[data-thread-row="${mediumThread.id}"] button').click()`)
    await cdp.waitFor(`document.querySelector('.agent-draft-card')?.getAttribute('data-draft') === 'd-med'`)
    await cdp.settle()
    await cdp.evalJs(`(() => {
      const back = document.querySelector('.tt-head .panel-history-back, .tt-back')
      if (back) back.click()
    })()`)
    await cdp.waitFor(`Boolean(document.querySelector('[data-thread-row="${tallThread.id}"] button'))`)
    await cdp.evalJs(`document.querySelector('[data-thread-row="${tallThread.id}"] button').click()`)
    await cdp.waitFor(`document.querySelector('.agent-draft-card')?.getAttribute('data-draft') === 'd-tall'`)
    await cdp.settle()
    const returned = await readStream(cdp)
    assert.ok(returned.scrollTop > 0, `${width}px: returning after leaving at bottom of trailing card must not land at scrollTop 0 (${JSON.stringify(returned)})`)

    // ------------------------------------------------------------------
    // Journey 2: Expanded draft card whose focusDraftCard lands at raw bottom
    // must NOT be pulled back up in the same frame or on redraw.
    // ------------------------------------------------------------------
    await cdp.send('Page.navigate', { url: `${app.url}/threads/${mediumThread.id}` })
    await cdp.waitFor(`Boolean(document.querySelector('.agent-draft-card .agent-draft-more'))`)
    await until(() => streams.get(mediumThread.id).size > 0)
    await cdp.settle()

    await cdp.evalJs(`document.querySelector('.agent-draft-more').click()`)
    await cdp.waitFor(`document.querySelector('.agent-draft-card')?.getAttribute('data-expanded') === 'true'`)
    await cdp.settle()

    const medAfterExpand = await readStream(cdp)
    assert.ok(medAfterExpand.cardHeight + 24 <= medAfterExpand.visibleH, `${width}px: medium card (${medAfterExpand.cardHeight}px) should fit in visibleH (${medAfterExpand.visibleH}px)`)
    assert.ok(medAfterExpand.cardHeight > medAfterExpand.visibleH - 180, `${width}px: medium card (${medAfterExpand.cardHeight}px) must be tall enough to trigger threadPinTarget cap (visibleH=${medAfterExpand.visibleH}px)`)
    assert.ok(medAfterExpand.atRawBottom, `${width}px: focusDraftCard landing at raw bottom must not be pulled up in the same frame (${JSON.stringify(medAfterExpand)})`)
    assert.ok(medAfterExpand.actionsInView, `${width}px: medium card actions in view after expand`)

    // Trigger an SSE redraw event and confirm it stays at the raw bottom.
    for (const s of streams.get(mediumThread.id)) {
      s.write(`data: ${JSON.stringify({ type: 'thread.snapshot', members: mediumThread.members, turns: [] })}\n\n`)
    }
    await cdp.settle()
    const medAfterRedraw = await readStream(cdp)
    assert.ok(
      Math.abs(medAfterRedraw.scrollTop - medAfterExpand.scrollTop) <= 2,
      `${width}px: medium card stayed at raw bottom after redraw (before=${medAfterExpand.scrollTop}, after=${medAfterRedraw.scrollTop})`,
    )

    // ------------------------------------------------------------------
    // Journey 3: Unread thread with a tall trailing card -> scroll straight
    // to raw bottom -> marks thread read AND stays at raw bottom.
    // ------------------------------------------------------------------
    seenCalls.length = 0
    await cdp.send('Page.navigate', { url: `${app.url}/threads/${unreadThread.id}` })
    await cdp.waitFor(`Boolean(document.querySelector('.agent-draft-card .agent-draft-more'))`)
    await until(() => streams.get(unreadThread.id).size > 0)
    await cdp.settle()

    // Expand the unread thread's draft card so threadPinTarget is definitely capped below raw bottom,
    // then scroll back up to history, ensure unread is still 2, and jump straight to raw bottom.
    await cdp.evalJs(`document.querySelector('.agent-draft-more').click()`)
    await cdp.waitFor(`document.querySelector('.agent-draft-card')?.getAttribute('data-expanded') === 'true'`)
    await cdp.settle()
    await cdp.evalJs(`(() => { const s = document.querySelector('.tt-stream'); s.scrollTop = 0 })()`)
    await cdp.settle()
    seenCalls.length = 0

    // Jump straight to raw bottom (skipping the capped position).
    await cdp.evalJs(`(() => { const s = document.querySelector('.tt-stream'); s.scrollTop = s.scrollHeight })()`)
    await until(() => seenCalls.includes(unreadThread.id), { timeout: 4000 })
    await cdp.settle()

    const unreadBottom = await readStream(cdp)
    assert.ok(unreadBottom.atRawBottom, `${width}px: unread thread stayed at raw bottom after marking read`)
    assert.ok(seenCalls.includes(unreadThread.id), `${width}px: reaching raw bottom marked unread thread read`)

    // ------------------------------------------------------------------
    // Journey 4: Tall trailing approval card (taller than the pane) ->
    // pick options, scroll to bottom, survive real heartbeat + resize,
    // and submit via the answer buttons at the bottom.
    // ------------------------------------------------------------------
    await cdp.send('Page.navigate', { url: `${app.url}/threads/${approvalThread.id}` })
    await cdp.waitFor(`Boolean(document.querySelector('.approve.tt-approval .buttons .allow'))`)
    await until(() => streams.get(approvalThread.id).size > 0)
    await cdp.settle()

    const readApproval = () => cdp.evalJs(`(() => {
      const s = document.querySelector('.tt-stream')
      const dock = document.querySelector('.tt-conversation .thread-dock')
      const card = document.querySelector('.approve.tt-approval')
      const buttons = card?.querySelector('.buttons')
      if (!s || !card) return null
      const sr = s.getBoundingClientRect()
      const dr = dock ? dock.getBoundingClientRect() : { top: sr.bottom }
      const visTop = sr.top
      const visBottom = Math.min(sr.bottom, dr.top)
      const max = Math.max(0, s.scrollHeight - s.clientHeight)
      const br = buttons ? buttons.getBoundingClientRect() : null
      const dockInset = parseFloat(getComputedStyle(s).paddingBottom) || 0
      return {
        scrollTop: s.scrollTop,
        max,
        atRawBottom: max - s.scrollTop <= 2,
        visibleH: Math.max(0, s.clientHeight - dockInset),
        cardHeight: card.getBoundingClientRect().height,
        buttonsInView: br ? (br.top >= visTop - 2 && br.bottom <= visBottom + 2) : false,
      }
    })()`)

    const approvalInitial = await readApproval()
    assert.ok(
      approvalInitial.cardHeight > approvalInitial.visibleH,
      `${width}px: tall approval card (${approvalInitial.cardHeight}px) must exceed pane visible height (${approvalInitial.visibleH}px)`,
    )

    // Scroll up to the top of the approval card, select an option for each question, then scroll to the bottom.
    await cdp.evalJs(`(() => {
      const card = document.querySelector('.approve.tt-approval')
      card.scrollIntoView({ block: 'start' })
    })()`)
    await cdp.settle()
    await cdp.evalJs(`(() => {
      const card = document.querySelector('.approve.tt-approval')
      for (let i = 1; i <= 6; i++) {
        const btn = [...card.querySelectorAll('.qpick')].find((b) => b.textContent.includes(\`Option \${i}A\`))
        btn?.click()
      }
    })()`)
    await cdp.settle()
    await cdp.evalJs(`(() => {
      const s = document.querySelector('.tt-stream')
      s.scrollTop = s.scrollHeight
    })()`)
    await cdp.settle()

    const approvalBeforeHb = await readApproval()
    assert.ok(approvalBeforeHb.atRawBottom, `${width}px: reached raw bottom of tall approval card (${JSON.stringify(approvalBeforeHb)})`)
    assert.ok(approvalBeforeHb.buttonsInView, `${width}px: approval answer buttons in view at bottom`)

    // Wait through a real 5s pageHeartbeat interval and confirm a heartbeat refresh ran.
    const startApprovalHb = approvalHeartbeats
    const approvalWaitStart = Date.now()
    await until(() => Date.now() - approvalWaitStart >= 5500 && approvalHeartbeats >= startApprovalHb + 1, { timeout: 14000 })
    await cdp.settle()

    const approvalAfterHb = await readApproval()
    assert.ok(
      Math.abs(approvalAfterHb.scrollTop - approvalBeforeHb.scrollTop) <= 2,
      `${width}px: tall approval scrollTop moved after heartbeat (before=${approvalBeforeHb.scrollTop}, after=${approvalAfterHb.scrollTop})`,
    )
    assert.ok(approvalAfterHb.buttonsInView, `${width}px: approval answer buttons still in view after heartbeat`)

    // Trigger a real ResizeObserver resize inside the approval card and confirm scroll stays put.
    await cdp.evalJs(`(() => {
      const buttons = document.querySelector('.approve.tt-approval .buttons')
      const bump = document.createElement('div')
      bump.style.height = '24px'
      buttons.parentNode.insertBefore(bump, buttons)
    })()`)
    await cdp.settle()
    const approvalAfterResize = await readApproval()
    assert.ok(
      approvalAfterResize.scrollTop >= approvalBeforeHb.scrollTop - 2,
      `${width}px: tall approval must not jump up after resize (before=${approvalBeforeHb.scrollTop}, after=${approvalAfterResize.scrollTop})`,
    )
    assert.ok(approvalAfterResize.buttonsInView, `${width}px: approval answer buttons still in view after resize`)

    // Submit the answers via the button at the bottom of the tall card.
    await cdp.evalJs(`document.querySelector('.approve.tt-approval .allow').click()`)
    await cdp.waitFor(`!document.querySelector('.approve.tt-approval')`)
    assert.equal(answeredApprovals.length, 1, `${width}px: tall approval submission posted`)
    assert.deepEqual(answeredApprovals[0], {
      behavior: 'allow',
      answers: {
        q1: ['Option 1A'],
        q2: ['Option 2A'],
        q3: ['Option 3A'],
        q4: ['Option 4A'],
        q5: ['Option 5A'],
        q6: ['Option 6A'],
      },
    })

    assert.deepEqual(cdp.errors, [], `zero page errors at ${width}px ${theme}`)
    console.log(`${width}px ${theme}: Journeys 1-4 passed (zero errors)`)
  } finally {
    await cdp.close()
    await app.close()
  }
}

for (const vp of [
  { width: 390, height: 844, theme: 'light' },
  { width: 1440, height: 900, theme: 'dark' },
]) {
  await verifyViewport(vp)
}
