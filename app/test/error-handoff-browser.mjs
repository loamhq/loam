// Real Chromium check for error handoff across in-thread (banner + failed turn
// with avoidEngine) and outside-thread (Files) surfaces at 390x844 and 1440x900
// in light and dark modes.
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'
import { filesHost } from './files-host.js'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.ERROR_HANDOFF_EVIDENCE
if (out) await mkdir(out, { recursive: true })

const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

async function settle(page) {
  await page.evaluate(async () => {
    await document.fonts.ready
    await new Promise(requestAnimationFrame)
    await new Promise(requestAnimationFrame)
  })
}

try {
  for (const width of [390, 1440]) {
    for (const mode of ['light', 'dark']) {
      const wide = width === 1440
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
      const createdCalls = []
      const messagePuts = []
      const extraThreads = new Map()
      let nextId = 1
      try {
        // Give each agent an explicit engine so avoidEngine switches cleanly from claude-code -> codex
        for (const a of app.f.agents) {
          a.engine = a.id === 'quill' ? 'codex' : 'claude-code'
        }
        const host = filesHost()
        for (const [k, handler] of Object.entries(host.routes)) {
          if (k.includes('/v1/files/')) app.routes[k] = handler
        }
        app.routes['GET /v1/owner'] = (_, res) => json(res, { id: 'you', name: 'Sam', accepts: ['you', 'owner', 'person'], loam_version: '0.2.50' })
        app.routes['GET /v1/system/persona'] = (_, res) => json(res, { persona: 'quill', chosen: 'quill', default: 'sprout' })
        const appearance = { theme: 'latte', mode, size: 100, options: {} }
        app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, { phone: appearance, desktop: appearance })
        app.routes['GET /v1/files/resolve'] = (req, res, url) => {
          const ref = url.searchParams.get('ref') || ''
          if (ref === '/etc/hostname') {
            return json(res, { error: '/etc/hostname cannot be opened: outside Files’ roots.' }, 403)
          }
          return host.routes['GET /v1/files/resolve'](req, res, url)
        }
        let failFilesList = false
        const origFilesList = app.routes['GET /v1/files/list']
        app.routes['GET /v1/files/list'] = (req, res, url) => {
          if (failFilesList) return json(res, { error: 'Could not read folder right now.' }, 500)
          return origFilesList(req, res, url)
        }

        // Seed source thread with an outside-roots link + a provider-limit failed turn
        const sourceId = 'a-quieter-week'
        const sourceRecord = await app.f.api('GET', `/threads/${sourceId}`)
        const sourceTitle = sourceRecord.thread.title
        const m4 = sourceRecord.messages.find(m => m.id === 'm4')
        m4.text += '\n\nCheck [Outside note](/etc/hostname) when ready.'
        sourceRecord.messages.push({
          id: 'm-limit',
          author: 'system',
          kind: 'system',
          at: '2026-12-04T19:00:00Z',
          persona: 'sprout',
          engine: 'claude-code',
          text: "Sprout’s turn failed: You've hit your usage limit · resets 4pm",
        })
        const initialSourceCount = sourceRecord.messages.length

        app.routes[`GET /v1/threads/${sourceId}`] = (_, res) => json(res, structuredClone(sourceRecord))
        let failSourcePatch = false
        app.routes[`PATCH /v1/threads/${sourceId}`] = (req, res, url, raw) => {
          const body = JSON.parse(raw || '{}')
          if (failSourcePatch && !body.seen) return json(res, { error: 'Could not save thread model settings.' }, 500)
          return json(res, structuredClone(sourceRecord.thread))
        }
        app.routes[`PUT /v1/threads/${sourceId}/messages`] = (req, res, url, raw) => {
          const body = JSON.parse(raw || '{}')
          messagePuts.push({ threadId: sourceId, body })
          return json(res, { error: 'Must not post error_handoff into source thread' }, 500)
        }

        const origThreadsGet = app.routes['GET /v1/threads']
        app.routes['GET /v1/threads'] = async (req, res, url) => {
          const base = await app.f.api('GET', '/threads' + url.search)
          const extra = [...extraThreads.values()].map(r => structuredClone(r.thread))
          json(res, { ...base, threads: [...extra, ...base.threads] })
        }

        app.routes['POST /v1/threads'] = (req, res, url, raw) => {
          const body = JSON.parse(raw || '{}')
          createdCalls.push(body)
          const id = `err-thread-${nextId++}`
          const persona = body.persona || 'sprout'
          const agent = app.f.agents.find(a => a.id === persona)
          const now = new Date().toISOString()
          const thread = {
            id,
            title: body.title || 'New thread',
            default: persona,
            members: [{ persona, engine: agent?.engine ?? 'claude-code', model: null, effort: null, last_spoke_at: null, busy: false }],
            last: null,
            unread: 0,
            pinned: false,
            icon: null,
            archived: false,
            created: now,
          }
          const rec = { thread, messages: [], has_more: false, turn: null }
          extraThreads.set(id, rec)
          app.routes[`GET /v1/threads/${id}`] = (_, r) => json(r, structuredClone(rec))
          app.routes[`PATCH /v1/threads/${id}`] = (_, r, _u, pRaw) => {
            const patch = JSON.parse(pRaw || '{}')
            if (patch.seen) rec.thread.unread = 0
            if (patch.title) rec.thread.title = patch.title
            json(r, structuredClone(rec.thread))
          }
          app.routes[`PUT /v1/threads/${id}/messages`] = (_, r, _u, mRaw) => {
            const mBody = JSON.parse(mRaw || '{}')
            messagePuts.push({ threadId: id, body: mBody })
            const msg = {
              id: `m-${rec.messages.length + 1}`,
              author: 'you',
              at: new Date().toISOString(),
              kind: 'message',
              text: mBody.text || '',
              did: [],
              ...(mBody.submission_id ? { submission_id: mBody.submission_id } : {}),
              ...(mBody.error_handoff ? { error_handoff: mBody.error_handoff } : {}),
            }
            rec.messages.push(msg)
            rec.thread.last = { author: 'you', text: msg.text, at: msg.at }
            json(r, { accepted: true, message: structuredClone(msg) })
          }
          app.routes[`GET /v1/threads/${id}/events`] = (rq, r) => {
            r.writeHead(200, { 'content-type': 'text/event-stream' })
            r.write(': open ping=15000\n\n')
            r.write(`data: ${JSON.stringify({ type: 'thread.snapshot', thread: id, turn: null })}\n\n`)
          }
          json(res, structuredClone(thread), 201)
        }

        const page = await context.newPage()
        page.setDefaultTimeout(10000)
        page.on('pageerror', e => errors.push(e.message))

        // 1. Open source thread & leave an unsent composer draft
        await page.goto(`${app.url}/threads/${sourceId}`, { waitUntil: 'domcontentloaded' })
        await page.locator('.tt-title').waitFor()
        await settle(page)

        const draftBox = page.locator('#draft[contenteditable=true]')
        await draftBox.fill('Keep my unsent draft safe')
        assert.equal((await draftBox.textContent())?.trim(), 'Keep my unsent draft safe')

        // Tap outside-roots link to raise in-thread banner
        await page.locator('a', { hasText: 'Outside note' }).click()
        const banner = page.locator('.tt-composer .banner[role="alert"]')
        await banner.waitFor()
        const bannerBtns = await banner.locator('button').allTextContents()
        assert.deepEqual(bannerBtns, ['Refresh thread', 'Ask Sprout about this'])
        await settle(page)
        if (out) await page.screenshot({ path: path.join(out, `thread-banner-${width}-${mode}.png`) })

        // Tap "Ask Sprout about this" -> must create NEW dedicated thread, NOT post into sourceId
        await banner.locator('.ask-agent-btn').click()
        await page.locator('[data-error-handoff-card]').waitFor()
        await page.waitForFunction((sid) => location.pathname !== `/threads/${sid}` && location.pathname.startsWith('/threads/err-thread-'), sourceId)
        await settle(page)

        assert.equal(createdCalls.length, 1)
        assert.equal(createdCalls[0].persona, 'sprout')
        assert.equal(createdCalls[0].title, `Error in ${sourceTitle}`)
        assert.equal(messagePuts.length, 1)
        assert.equal(messagePuts[0].threadId, 'err-thread-1')
        assert.notEqual(messagePuts[0].threadId, sourceId)
        assert.equal(messagePuts[0].body.error_handoff.page, `Thread — ${sourceTitle}`)
        assert.equal(messagePuts[0].body.error_handoff.route, `/threads/${sourceId}`)
        assert.equal(messagePuts[0].body.error_handoff.agent, 'sprout')
        assert.equal(messagePuts[0].body.error_handoff.surface, 'thread-banner')

        const newTitle = (await page.locator('.tt-title').textContent())?.trim()
        assert.equal(newTitle, `Error in ${sourceTitle}`)
        const cardText = (await page.locator('.tt-handoff-label').textContent())?.trim()
        assert.equal(cardText, 'You asked Sprout about an error')

        // Phone: no tab bar inside the new dedicated thread
        if (!wide) {
          assert.equal(await page.locator('.nav').count(), 0, 'no tab bar inside thread on phone')
        }
        if (out) await page.screenshot({ path: path.join(out, `thread-after-${width}-${mode}.png`) })

        // Expand Details and verify original thread title + route appear
        await page.locator('.tt-handoff-summary').click()
        await settle(page)
        const factsText = await page.locator('.tt-handoff-facts').textContent()
        assert.match(factsText || '', new RegExp(`Thread — ${sourceTitle} \\(/threads/${sourceId}\\)`))
        if (out) await page.screenshot({ path: path.join(out, `thread-after-details-${width}-${mode}.png`) })

        // Core journey: reply inside the new dedicated thread
        const newComposer = page.locator('#draft[contenteditable=true]')
        await newComposer.fill('Can you inspect why that link failed?')
        await page.getByRole('button', { name: 'Send', exact: true }).click()
        await page.waitForFunction(() => [...document.querySelectorAll('.tt-bubble')].some(el => el.textContent?.includes('Can you inspect why that link failed?')))

        // Return to source thread and confirm it is completely untouched + draft preserved
        if (!wide) {
          // Back from new thread returns cleanly to previous thread, and Back again returns to Chats list
          await page.locator('.tt-head button[aria-label^="Back"]').first().click()
          await page.waitForFunction((sid) => location.pathname === `/threads/${sid}`, sourceId)
          await settle(page)
          assert.equal(await page.locator('[data-error-handoff-card]').count(), 0, 'source thread has no error handoff card')
          assert.equal((await page.locator('#draft').textContent())?.trim(), 'Keep my unsent draft safe', 'source thread draft untouched')

          // Tap Back again to return to Chats list (tab bar visible)
          await page.locator('.tt-head button[aria-label^="Back"]').first().click()
          await page.locator('.tt-list').waitFor()
          await settle(page)
          assert.equal(await page.locator('.nav').count(), 1, 'tab bar visible on Chats list')
          const listText = await page.locator('.tt-list').textContent()
          assert.match(listText || '', new RegExp(`Error in ${sourceTitle}`))
          assert.match(listText || '', new RegExp(sourceTitle))

          // Re-open source thread for failed-turn check
          await page.locator('.tt-list .tt-row', { hasText: sourceTitle }).last().click()
          await page.waitForFunction((sid) => location.pathname === `/threads/${sid}`, sourceId)
          await settle(page)
        } else {
          // Desktop: sidebar lists the new error thread and clicking the original thread swaps main back cleanly
          const listText = await page.locator('.tt-list').textContent()
          assert.match(listText || '', new RegExp(`Error in ${sourceTitle}`))
          await page.locator('.tt-list .tt-row', { hasText: sourceTitle }).last().click()
          await page.waitForFunction((sid) => location.pathname === `/threads/${sid}`, sourceId)
          await settle(page)
          assert.equal(await page.locator('[data-error-handoff-card]').count(), 0, 'source thread has no error handoff card')
          assert.equal((await page.locator('#draft').textContent())?.trim(), 'Keep my unsent draft safe', 'source thread draft untouched')
        }
        assert.equal(sourceRecord.messages.length, initialSourceCount)

        // 2. Failed turn (limit on claude-code) -> avoidEngine switches to Quill (codex) in a new dedicated thread
        const failedLine = page.locator('.tt-system-failed')
        await failedLine.waitFor()
        const failedAsk = failedLine.locator('.ask-agent-btn')
        assert.equal((await failedAsk.textContent())?.trim(), 'Ask Quill about this')
        await failedAsk.click()
        await page.waitForFunction(() => location.pathname === '/threads/err-thread-2')
        await page.locator('[data-error-handoff-card]').waitFor()
        await settle(page)

        assert.equal(createdCalls.length, 2)
        assert.equal(createdCalls[1].persona, 'quill')
        assert.equal(createdCalls[1].title, `Error in ${sourceTitle}`)
        const limitPut = messagePuts.find(p => p.threadId === 'err-thread-2')
        assert.ok(limitPut, 'posted failed-turn handoff to err-thread-2')
        assert.equal(limitPut.body.error_handoff.agent, 'quill')
        assert.equal(limitPut.body.error_handoff.route, `/threads/${sourceId}`)
        assert.equal(limitPut.body.error_handoff.page, `Thread — ${sourceTitle}`)
        assert.equal((await page.locator('.tt-handoff-label').textContent())?.trim(), 'You asked Quill about an error')

        // 3. In-thread modal/sheet (Providers & models) error handoff -> closes sheet & opens new dedicated thread
        await page.goto(`${app.url}/threads/${sourceId}`, { waitUntil: 'domcontentloaded' })
        await page.locator('.tt-title').waitFor()
        await settle(page)
        failSourcePatch = true
        await page.locator('.tt-composer button[aria-label*="model" i], .tt-composer button[aria-label*="provider" i], .tt-composer .tt-model-btn').first().click()
        await page.locator('.tt-configuration-body').waitFor()
        await page.locator('.tt-configuration-add button').first().click()
        const configBanner = page.locator('.tt-configuration-body .banner[role="alert"]')
        await configBanner.waitFor()
        await configBanner.locator('.ask-agent-btn').click()
        await page.waitForFunction(() => location.pathname === '/threads/err-thread-3')
        await page.locator('[data-error-handoff-card]').waitFor()
        await settle(page)
        assert.equal(await page.locator('.tt-configuration-body').count(), 0, 'Providers & models sheet closed on handoff')
        const configPut = messagePuts.find(p => p.threadId === 'err-thread-3')
        assert.ok(configPut, 'posted Providers & models handoff to err-thread-3')
        assert.equal(configPut.body.error_handoff.page, `Thread — ${sourceTitle} › Providers & models`)
        assert.equal(configPut.body.error_handoff.route, `/threads/${sourceId}`)
        assert.equal(createdCalls[2].title, `Error in ${sourceTitle}`)
        failSourcePatch = false

        // 4. Outside-thread error handoff regression check (Files)
        failFilesList = true
        await page.goto(`${app.url}/files/vault`, { waitUntil: 'domcontentloaded' })
        const filesBanner = page.locator('.banner[role="alert"]')
        await filesBanner.waitFor()
        await settle(page)
        assert.equal((await filesBanner.locator('.ask-agent-btn').textContent())?.trim(), 'Ask Quill about this')
        if (out) await page.screenshot({ path: path.join(out, `files-error-${width}-${mode}.png`) })

        await filesBanner.locator('.ask-agent-btn').click()
        await page.waitForFunction(() => location.pathname === '/threads/err-thread-4')
        await page.locator('[data-error-handoff-card]').waitFor()
        await settle(page)
        assert.equal(createdCalls[3].persona, 'quill')
        assert.equal(createdCalls[3].title, 'Error in Files')
        if (out) await page.screenshot({ path: path.join(out, `files-landed-${width}-${mode}.png`) })

        // 5. Core journey: Start a chat from Chats list
        await page.goto(`${app.url}/`, { waitUntil: 'domcontentloaded' })
        await page.locator('.tt-list').waitFor()
        await page.getByRole('button', { name: 'New thread', exact: true }).click()
        await page.locator('#draft[contenteditable=true]').waitFor()
        await settle(page)

        // Verify source thread NEVER received any PUT /messages
        assert.equal(messagePuts.some(p => p.threadId === sourceId), false, 'source thread never received any error_handoff PUT')
        assert.deepEqual(errors, [], `unexpected page errors: ${errors.join('; ')}`)
        console.log(`${width} ${mode} passed`)
      } finally {
        await context.close()
        await app.close()
      }
    }
  }
} finally {
  await browser.close()
}
