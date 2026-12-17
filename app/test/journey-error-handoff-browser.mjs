// Core browser journey: "Ask <agent> about this" error handoff from both an
// in-thread failed-turn / banner error (creating a dedicated thread without
// polluting the source thread or losing its draft) and an outside-thread Files
// error (phone 390 & desktop 1440, light & dark).
import assert from 'node:assert/strict'
import { oneProductFixture } from './one-product-fixture.mjs'
import { filesHost } from './files-host.js'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const json = (res, value, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' })
  res.end(JSON.stringify(value))
}

try {
  for (const [width, mode] of [[1440, 'light'], [390, 'dark']]) {
    const wide = width >= 1100
    const app = await oneProductFixture()
    const createdCalls = []
    const messagePuts = []
    const extraThreads = new Map()
    let nextId = 1

    for (const a of app.f.agents) a.engine = a.id === 'quill' ? 'codex' : 'claude-code'
    const files = filesHost()
    for (const [k, handler] of Object.entries(files.routes)) {
      if (k.includes('/v1/files/')) app.routes[k] = handler
    }
    const look = { mode, theme: 'latte', size: 100 }
    app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, { phone: look, desktop: look })
    app.routes['GET /v1/plugins'] = (_, res) => json(res, { plugins: [] })
    app.routes['GET /v1/plugin-updates'] = (_, res) => json(res, { updates: [], held: [] })
    app.routes['GET /v1/cards'] = (_, res) => json(res, { cards: [] })
    app.routes['GET /v1/system/persona'] = (_, res) => json(res, { persona: 'quill', chosen: 'quill', default: 'sprout' })
    app.routes['GET /v1/files/resolve'] = (req, res, url) => {
      if ((url.searchParams.get('ref') || '') === '/etc/hostname') {
        return json(res, { error: '/etc/hostname cannot be opened: outside Files’ roots.' }, 403)
      }
      return files.routes['GET /v1/files/resolve'](req, res, url)
    }
    let failFilesList = false
    const origList = app.routes['GET /v1/files/list']
    app.routes['GET /v1/files/list'] = (req, res, url) => {
      if (failFilesList) return json(res, { error: 'Could not read folder right now.' }, 500)
      return origList(req, res, url)
    }

    const sourceId = 'a-quieter-week'
    const sourceRecord = await app.f.api('GET', `/threads/${sourceId}`)
    const sourceTitle = sourceRecord.thread.title
    sourceRecord.messages.find((m) => m.id === 'm4').text += '\n\nCheck [Outside note](/etc/hostname) when ready.'
    app.routes[`GET /v1/threads/${sourceId}`] = (_, res) => json(res, structuredClone(sourceRecord))
    app.routes[`PUT /v1/threads/${sourceId}/messages`] = (req, res, url, raw) => {
      messagePuts.push({ threadId: sourceId, body: JSON.parse(raw || '{}') })
      return json(res, { error: 'Must not post error_handoff into source thread' }, 500)
    }
    app.routes['GET /v1/threads'] = async (req, res, url) => {
      const base = await app.f.api('GET', '/threads' + url.search)
      json(res, { ...base, threads: [...[...extraThreads.values()].map((r) => structuredClone(r.thread)), ...base.threads] })
    }
    app.routes['POST /v1/threads'] = (req, res, url, raw) => {
      const body = JSON.parse(raw || '{}')
      createdCalls.push(body)
      const id = `err-thread-${nextId++}`
      const persona = body.persona || 'sprout'
      const now = new Date().toISOString()
      const thread = {
        id, title: body.title || 'New thread', default: persona, pinned: false, archived: false, unread: 0,
        created: now, members: [{ persona, engine: 'claude-code', working: false }],
      }
      const rec = { thread, messages: [], has_more: false, ordered_submissions: true, turn: null, turns: [], marks: [], pending_permissions: [] }
      extraThreads.set(id, rec)
      app.routes[`GET /v1/threads/${id}`] = (_, r) => json(r, structuredClone(rec))
      app.routes[`PUT /v1/threads/${id}/messages`] = (rq, r, u, mRaw) => {
        const mBody = JSON.parse(mRaw || '{}')
        messagePuts.push({ threadId: id, body: mBody })
        const msg = { id: `m-${rec.messages.length + 1}`, author: 'you', kind: 'message', at: new Date().toISOString(), text: mBody.text || '', did: [], ...(mBody.error_handoff ? { error_handoff: mBody.error_handoff } : {}) }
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
      // 1. In-thread error banner -> "Ask Sprout about this" opens a dedicated thread
      await page.goto(`${app.url}/threads/${sourceId}`, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction((m) => document.documentElement.dataset.theme === m, mode)
      const draft = page.locator('#draft')
      await draft.waitFor()
      await draft.fill('Keep my unsent draft safe')

      await page.locator('a', { hasText: 'Outside note' }).click()
      const banner = page.locator('.tt-composer .banner[role="alert"]')
      await banner.waitFor()
      await Promise.all([
        page.waitForResponse((r) => r.url().includes('/api/threads/err-thread-1/messages') && r.request().method() === 'PUT' && r.ok()),
        banner.locator('.ask-agent-btn').click(),
      ])

      await page.locator('[data-error-handoff-card]').waitFor()
      await page.waitForFunction(() => location.pathname.startsWith('/threads/err-thread-'))
      assert.equal(createdCalls.length, 1)
      assert.equal(createdCalls[0].title, `Error in ${sourceTitle}`)
      assert.equal(messagePuts.length, 1)
      assert.equal(messagePuts[0].threadId, 'err-thread-1')
      assert.equal(messagePuts[0].body.error_handoff.route, `/threads/${sourceId}`)

      // Send a follow-up in the new error thread
      await page.locator('#draft').fill('Can you inspect why that link failed?')
      await page.getByRole('button', { name: 'Send', exact: true }).click()
      await page.locator('.tt-bubble', { hasText: 'Can you inspect why that link failed?' }).waitFor()

      // 2. Outside-thread Files error -> error handoff creates another dedicated thread
      failFilesList = true
      await page.goto(`${app.url}/files/vault`, { waitUntil: 'domcontentloaded' })
      const filesAsk = page.locator('.ask-agent-btn').first()
      await filesAsk.waitFor()
      await Promise.all([
        page.waitForResponse((r) => r.url().includes('/api/threads/err-thread-2/messages') && r.request().method() === 'PUT' && r.ok()),
        filesAsk.click(),
      ])
      await page.waitForFunction(() => location.pathname === '/threads/err-thread-2')
      await page.locator('[data-error-handoff-card]').waitFor()
      assert.equal(createdCalls.length, 2)
      assert.equal(messagePuts.at(-1).threadId, 'err-thread-2')

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
      assert.equal(overflow, false, `${width} ${mode}: horizontal overflow`)
      assert.deepEqual(errors, [], `${width} ${mode}: uncaught page errors`)
      console.log(`PASS journey-error-handoff ${width} ${mode}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
process.exit(0)
