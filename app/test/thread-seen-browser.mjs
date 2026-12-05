// Real-Chromium browser QA for reliable thread seen state, per-thread row menu
// "Mark as seen", and Thread list actions "Mark all as seen" at 390x844 and 1440x900
// in light and dark modes.
import assert from 'node:assert/strict'
import path from 'node:path'
import { mkdir } from 'node:fs/promises'
import { fakeBroker, appAgainst, closing } from './harness.js'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.THREAD_SEEN_EVIDENCE || ''
if (out) await mkdir(out, { recursive: true })

const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}

const agents = [
  { id: 'sprout', name: 'Sprout', provider: 'claude-code', model: 'claude-sonnet-4-6', role: 'Chief of staff' },
  { id: 'quill', name: 'Quill', provider: 'codex', model: 'gpt-5.4', role: 'Writer' },
  { id: 'nora', name: 'Nora', provider: 'antigravity', model: 'gemini-3-pro', role: 'Researcher' },
]

const providers = [
  { id: 'claude-code', name: 'Claude Code', connected: true, models: ['claude-sonnet-4-6'] },
  { id: 'codex', name: 'Codex', connected: true, models: ['gpt-5.4'] },
  { id: 'antigravity', name: 'Antigravity', connected: true, models: ['gemini-3-pro'] },
]

function makeWorld() {
  const listStreams = new Set()
  const threadStreams = new Map()
  const records = new Map()

  const addThread = (id, title, persona, messages, extra = {}) => {
    const last = messages.at(-1) ?? null
    const row = {
      id,
      title,
      default: persona,
      icon: null,
      members: persona ? [{
        persona, engine: 'claude-code', model: null, effort: null,
        last_spoke_at: last?.at ?? null, working: false, running: false, busy: false, background: 0,
      }] : [],
      last: last ? { author: last.author, text: last.text, at: last.at } : null,
      unread: 0,
      pinned: false,
      archived: false,
      created: messages[0]?.at ?? '2026-12-05T09:00:00Z',
      ...extra,
    }
    records.set(id, { thread: row, messages: structuredClone(messages), has_more: false, turn: null, turns: [], marks: [], pending_permissions: [] })
  }

  addThread('quiet-chat', 'Weekly planning', 'sprout', [
    { id: 'm1', author: 'owner', at: '2026-12-05T08:00:00Z', kind: 'message', text: 'Let us keep the schedule light this week.' },
    { id: 'm2', author: 'sprout', at: '2026-12-05T08:02:00Z', kind: 'message', text: 'Cleared Tuesday afternoon and grouped the errands.' },
  ], { pinned: true, unread: 0 })

  addThread('short-note', 'Quick check-in', 'sprout', [
    { id: 'm1', author: 'owner', at: '2026-12-05T09:10:00Z', kind: 'message', text: 'Still on for 3pm?' },
    { id: 'm2', author: 'sprout', at: '2026-12-05T09:11:00Z', kind: 'message', text: 'Yes, see you at 3!' },
  ], { unread: 1 })

  addThread('pinned-unread', 'Release notes draft', 'quill', [
    { id: 'm1', author: 'owner', at: '2026-12-05T09:20:00Z', kind: 'message', text: 'Draft the release summary when ready.' },
    { id: 'm2', author: 'quill', at: '2026-12-05T09:22:00Z', kind: 'message', text: 'Draft is ready for your quick pass.' },
  ], { pinned: true, unread: 1 })

  addThread('recent-unread', 'Reading list update', 'nora', [
    { id: 'm1', author: 'nora', at: '2026-12-05T09:25:00Z', kind: 'message', text: 'Added two essays on local-first software.' },
  ], { unread: 1 })

  addThread('system-unread', 'New thread with Nora', 'nora', [
    { id: 'm1', author: 'system', at: '2026-12-05T09:18:00Z', kind: 'system', text: 'Nora started this thread' },
  ], { unread: 1 })

  addThread('archived-unread', 'Old migration notes', 'sprout', [
    { id: 'm1', author: 'sprout', at: '2026-12-04T15:00:00Z', kind: 'message', text: 'Archived summary attached.' },
  ], { archived: true, unread: 1 })

  const broadcastRow = (row) => {
    const evt = `data: ${JSON.stringify({ type: 'thread.changed', thread: row.id, summary: structuredClone(row) })}\n\n`
    for (const res of listStreams) res.write(evt)
    for (const res of threadStreams.get(row.id) ?? []) res.write(evt)
  }

  const routes = {
    'GET /v1/agents': (_req, res) => json(res, { agents }),
    'GET /v1/providers': (_req, res) => json(res, { providers }),
    'GET /v1/threads': (_req, res, url) => {
      const archived = url.searchParams.get('archived') === '1'
      const list = [...records.values()].map(r => structuredClone(r.thread)).filter(t => archived || !t.archived)
      json(res, { threads: list, agents })
    },
    'GET /v1/threads/events': (_req, res) => {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(': open ping=15000\n\n')
      res.write(`data: ${JSON.stringify({ type: 'threads.snapshot', threads: [...records.values()].map(r => structuredClone(r.thread)), agents })}\n\n`)
      listStreams.add(res)
      res.on('close', () => listStreams.delete(res))
    },
    'POST /v1/threads/seen': (_req, res) => {
      const marked = []
      for (const rec of records.values()) {
        if (rec.thread.unread > 0) {
          rec.thread.unread = 0
          marked.push(rec.thread.id)
          broadcastRow(rec.thread)
        }
      }
      json(res, { marked: marked.length, threads: marked })
    },
  }

  for (const id of records.keys()) {
    routes[`GET /v1/threads/${id}`] = (_req, res, url) => {
      const rec = records.get(id)
      const wantSeen = !url.searchParams.get('before') && !['0', 'false'].includes(String(url.searchParams.get('seen') ?? '1'))
      if (wantSeen && rec.thread.unread > 0) {
        rec.thread.unread = 0
        broadcastRow(rec.thread)
      }
      json(res, structuredClone(rec))
    }
    routes[`PATCH /v1/threads/${id}`] = (_req, res, _url, raw) => {
      const rec = records.get(id)
      const body = raw ? JSON.parse(raw) : {}
      if (body.seen) rec.thread.unread = 0
      if (Object.hasOwn(body, 'pinned')) rec.thread.pinned = body.pinned
      broadcastRow(rec.thread)
      json(res, structuredClone(rec.thread))
    }
    routes[`GET /v1/threads/${id}/events`] = (_req, res) => {
      res.writeHead(200, { 'content-type': 'text/event-stream' })
      res.write(': open ping=15000\n\n')
      if (!threadStreams.has(id)) threadStreams.set(id, new Set())
      threadStreams.get(id).add(res)
      res.write(`data: ${JSON.stringify({ type: 'thread.snapshot', thread: id, turn: null, turns: [] })}\n\n`)
      res.on('close', () => threadStreams.get(id)?.delete(res))
    }
  }

  const pushReply = (id, author, text) => {
    const rec = records.get(id)
    const msg = { id: `m${rec.messages.length + 1}`, author, at: '2026-12-05T10:00:00Z', kind: 'message', text }
    rec.messages.push(msg)
    rec.thread.last = { author, text, at: msg.at }
    rec.thread.unread += 1
    broadcastRow(rec.thread)
  }

  return { routes, records, pushReply }
}

async function openRowMenu(page, rowLocator, isMobile) {
  if (isMobile) {
    // Trigger touch long-press (pointerdown touch -> hold 550ms -> pointerup).
    const box = await rowLocator.boundingBox()
    assert.ok(box, 'row bounding box exists')
    const x = box.x + box.width / 2
    const y = box.y + box.height / 2
    await rowLocator.evaluate((el, { x, y }) => {
      el.dispatchEvent(new PointerEvent('pointerdown', { pointerType: 'touch', clientX: x, clientY: y, bubbles: true }))
    }, { x, y })
    await page.waitForTimeout(560)
    await rowLocator.evaluate((el, { x, y }) => {
      el.dispatchEvent(new PointerEvent('pointerup', { pointerType: 'touch', clientX: x, clientY: y, bubbles: true }))
    }, { x, y })
  } else {
    await rowLocator.click({ button: 'right' })
  }
  await page.locator('.tt-row-menu').waitFor()
}

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  headless: true,
  args: ['--no-sandbox', '--disable-gpu'],
})

try {
  for (const [width, height] of [[390, 844], [1440, 900]]) {
    const isMobile = width === 390
    for (const theme of ['light', 'dark']) {
      const world = makeWorld()
      const broker = await fakeBroker(world.routes)
      const app = await appAgainst(broker)
      const context = await browser.newContext({
        viewport: { width, height },
        colorScheme: theme,
        isMobile,
        hasTouch: isMobile,
      })
      const page = await context.newPage()
      const peer = await context.newPage()
      const errors = []
      page.on('pageerror', e => { errors.push(e.message); console.error(e.message) })
      peer.on('pageerror', e => { errors.push(e.message); console.error(e.message) })

      const shot = async (name) => {
        await page.evaluate(async () => {
          await document.fonts.ready
          await new Promise(requestAnimationFrame)
          await new Promise(requestAnimationFrame)
        })
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)
        assert.equal(overflow, false, `horizontal overflow on ${name}-${width}-${theme}`)
        if (out) {
          await page.screenshot({ path: path.join(out, `${name}-${width}-${theme}.png`), animations: 'disabled' })
        }
      }

      await page.goto(app.url)
      await peer.goto(app.url)
      await page.locator('.tt-row').filter({ hasText: 'Quick check-in' }).waitFor()
      await peer.locator('.tt-row').filter({ hasText: 'Quick check-in' }).waitFor()

      // On desktop, open quiet-chat first and type a draft to verify later right-click / Mark all does not disturb it.
      if (!isMobile) {
        await page.locator('.tt-row').filter({ hasText: 'Weekly planning' }).click()
        await page.locator('#draft[contenteditable=true]').waitFor()
        await page.locator('#draft[contenteditable=true]').fill('Keep this draft intact')
      }

      // Capture before-state list with multiple unread indicators (dots + "<Agent> replied" + system-only "Quiet" unread).
      await shot('before-unread-list')

      // --- Journey 1: Short unread thread -> open -> back without replying ---
      const shortRow = page.locator('[data-thread-row="short-note"] .tt-row')
      assert.equal(await shortRow.locator('.tt-unread').count(), 1, 'short thread starts unread')
      await shortRow.click()
      await page.getByText('Yes, see you at 3!').waitFor()
      await page.locator('#draft[contenteditable=true]').waitFor()
      if (isMobile) {
        // No bottom tab bar inside an open chat on phone.
        assert.equal(await page.locator('.nav').count(), 0, 'no tab bar inside chat on phone')
        await page.getByRole('button', { name: 'Back' }).click()
        await shortRow.waitFor()
      } else {
        // Return focus to quiet-chat and re-type draft for the panel-undisturbed check.
        await page.locator('.tt-row').filter({ hasText: 'Weekly planning' }).click()
        await page.locator('#draft[contenteditable=true]').waitFor()
        await page.locator('#draft[contenteditable=true]').fill('Keep this draft intact')
      }
      await shortRow.locator('.tt-unread').waitFor({ state: 'detached' })
      await peer.locator('[data-thread-row="short-note"] .tt-unread').waitFor({ state: 'detached' })
      assert.equal(await shortRow.locator('.tt-unread').count(), 0, 'short thread unread dot cleared on open/back without reply')
      assert.equal(await peer.locator('[data-thread-row="short-note"] .tt-unread').count(), 0, 'peer tab synced seen via SSE')

      // --- Journey 2: Row context menu "Mark as seen" (and omitted on already-seen) ---
      const pinnedUnreadRow = page.locator('[data-thread-row="pinned-unread"] .tt-row')
      assert.equal(await pinnedUnreadRow.locator('.tt-unread').count(), 1)
      await openRowMenu(page, pinnedUnreadRow, isMobile)
      const markSeenBtn = page.locator('.tt-row-menu').getByRole('menuitem', { name: 'Mark as seen', exact: true })
      await markSeenBtn.waitFor()
      await shot('row-menu-unread')
      await markSeenBtn.click()
      await page.locator('.tt-row-menu').waitFor({ state: 'detached' })
      await pinnedUnreadRow.locator('.tt-unread').waitFor({ state: 'detached' })
      await peer.locator('[data-thread-row="pinned-unread"] .tt-unread').waitFor({ state: 'detached' })
      assert.equal(await pinnedUnreadRow.locator('.tt-unread').count(), 0, 'pinned-unread cleared via row menu')
      assert.equal(await peer.locator('[data-thread-row="pinned-unread"] .tt-unread').count(), 0, 'peer synced row mark as seen')
      if (!isMobile) {
        assert.equal(await page.locator('#draft[contenteditable=true]').innerText(), 'Keep this draft intact', 'desktop open pane & draft undisturbed')
      }

      // Already-seen row omits "Mark as seen" in row menu.
      await openRowMenu(page, pinnedUnreadRow, isMobile)
      assert.equal(await page.locator('.tt-row-menu').getByRole('menuitem', { name: 'Mark as seen', exact: true }).count(), 0, 'already-seen thread omits Mark as seen')
      await page.keyboard.press('Escape')
      await page.locator('.tt-row-menu').waitFor({ state: 'detached' })

      // --- Journey 3: Thread list actions -> "Mark all as seen" ---
      assert.equal(await page.locator('[data-thread-row="recent-unread"] .tt-unread').count(), 1)
      assert.equal(await page.locator('[data-thread-row="system-unread"] .tt-unread').count(), 1)
      await page.getByRole('button', { name: 'Thread list actions', exact: true }).click()
      const markAllBtn = page.locator('.tt-list-menu').getByRole('button', { name: 'Mark all as seen', exact: true })
      await markAllBtn.waitFor()
      assert.equal(await markAllBtn.isDisabled(), false, 'Mark all as seen enabled when unread rows exist')
      await shot('list-menu-mark-all')
      await markAllBtn.click()
      await page.locator('.tt-list-menu').waitFor({ state: 'detached' })
      await page.waitForFunction(() => document.querySelectorAll('.tt-unread').length === 0)
      await peer.waitForFunction(() => document.querySelectorAll('.tt-unread').length === 0)

      assert.equal(await page.locator('.tt-unread').count(), 0, 'all unread dots cleared')
      assert.equal(await peer.locator('.tt-unread').count(), 0, 'peer tab cleared all unread dots via SSE')
      assert.equal(world.records.get('archived-unread').thread.unread, 0, 'archived thread also marked seen')
      if (!isMobile) {
        assert.equal(await page.locator('#draft[contenteditable=true]').innerText(), 'Keep this draft intact', 'desktop open pane still undisturbed after Mark all')
      }
      await shot('after-mark-all')

      // Reopen Thread list actions -> Mark all as seen is gracefully disabled.
      await page.getByRole('button', { name: 'Thread list actions', exact: true }).click()
      const disabledBtn = page.locator('.tt-list-menu').getByRole('button', { name: 'Mark all as seen', exact: true })
      await disabledBtn.waitFor()
      assert.equal(await disabledBtn.isDisabled(), true, 'Mark all as seen disabled when nothing is unread')
      await page.keyboard.press('Escape')
      await page.locator('.tt-list-menu').waitFor({ state: 'detached' })

      // --- Journey 4: New reply re-marks unread ---
      world.pushReply('recent-unread', 'nora', 'One more essay just came out!')
      await page.locator('[data-thread-row="recent-unread"] .tt-unread').waitFor()
      await peer.locator('[data-thread-row="recent-unread"] .tt-unread').waitFor()

      assert.deepEqual(errors, [], `unexpected page errors on ${width}-${theme}`)
      await context.close()
      await closing(app, broker)()
    }
  }
  console.log('PASS  thread-seen-browser.mjs (390x844 & 1440x900, light & dark, all 4 journeys)')
} finally {
  await browser.close()
}
