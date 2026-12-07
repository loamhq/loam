// Real-Chromium check for failed-turn card dismiss button, persistence across reload,
// SSE live removal, and core read/reply journey at 390x844 and 1440x900 in light and dark modes.
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.FAILED_TURN_EVIDENCE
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

const results = []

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
      const dismissCalls = []
      try {
        const sourceId = 'a-quieter-week'
        // Ensure multiple connected providers so Choose another model + Try again + Ask + Details all appear.
        for (const p of app.f.providers) p.connected = true
        for (const a of app.f.agents) {
          a.engine = a.id === 'sprout' ? 'antigravity' : 'claude-code'
        }
        const appearance = { theme: 'latte', mode, size: 100, options: {} }
        app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, { phone: appearance, desktop: appearance })
        app.routes['GET /v1/owner'] = (_, res) => json(res, { id: 'you', name: 'Sam', accepts: ['you', 'owner', 'person'], loam_version: '0.2.55' })
        app.routes['GET /v1/system/persona'] = (_, res) => json(res, { persona: 'quill', chosen: 'quill', default: 'sprout' })

        const initialMark = {
          persona: 'sprout',
          text: 'Sprout’s turn failed: --effort is not supported for model "gemini-pro-orchestrator-neon"',
          at: '2099-12-07T15:09:10Z',
          kind: 'provider_error',
          provider: 'antigravity',
          error: '--effort is not supported for model "gemini-pro-orchestrator-neon"',
          message_id: 'm1',
          retryable: true,
        }
        let marks = [initialMark]

        const origGet = app.routes[`GET /v1/threads/${sourceId}`]
        app.routes[`GET /v1/threads/${sourceId}`] = async (req, res, url, raw) => {
          const origEnd = res.end.bind(res)
          res.end = (chunk) => {
            try {
              const data = JSON.parse(String(chunk))
              data.marks = marks
              if (Array.isArray(data.thread?.members)) {
                for (const m of data.thread.members) {
                  if (m.persona === 'sprout') m.engine = 'antigravity'
                }
              }
              return origEnd(JSON.stringify(data))
            } catch {
              return origEnd(chunk)
            }
          }
          return await origGet(req, res, url, raw)
        }

        let sseConnections = 0
        const origEvents = app.routes[`GET /v1/threads/${sourceId}/events`]
        app.routes[`GET /v1/threads/${sourceId}/events`] = (req, res, url, raw) => {
          sseConnections += 1
          return origEvents(req, res, url, raw)
        }

        app.routes[`POST /v1/threads/${sourceId}/dismiss-mark`] = (req, res, url, raw) => {
          const body = raw ? JSON.parse(raw) : {}
          dismissCalls.push(body)
          const key = body.persona ?? null
          const before = marks.length
          marks = marks.filter((m) => (m.persona ?? null) !== key)
          app.emit(sourceId, { type: 'turn.mark', persona: key, text: null })
          return json(res, { ok: true, cleared: marks.length !== before, marks })
        }

        const page = await context.newPage()
        page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`))
        page.on('console', (m) => {
          if (m.type() === 'error' && !/status of 404/.test(m.text())) errors.push(`console.error: ${m.text()}`)
        })

        await page.goto(`${app.url}/threads/${sourceId}`, { waitUntil: 'domcontentloaded' })
        const card = page.locator('.tt-system-failed')
        await card.waitFor()
        await settle(page)

        // Check phone tab bar absence inside chat and zero horizontal overflow
        const layout = await page.evaluate(() => {
          const doc = document.documentElement
          const cardEl = document.querySelector('.tt-system-failed')
          const btn = cardEl?.querySelector('.tt-failed-dismiss')
          const summary = cardEl?.querySelector('.tt-failed-summary')
          const note = cardEl?.querySelector('.tt-failed-note')
          const actions = cardEl?.querySelector('.tt-failed-actions')
          const rect = (el) => {
            if (!el) return null
            const r = el.getBoundingClientRect()
            return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height }
          }
          const overlaps = (a, b) => a && b && !(a.right <= b.left + 1 || a.left >= b.right - 1 || a.bottom <= b.top + 1 || a.top >= b.bottom - 1)
          const btnRect = rect(btn)
          const sumRect = rect(summary)
          const noteRect = rect(note)
          const actRect = rect(actions)
          const navVisible = Array.from(document.querySelectorAll('.nav')).some((n) => {
            const s = getComputedStyle(n)
            const r = n.getBoundingClientRect()
            return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0
          })
          return {
            overflow: doc.scrollWidth - window.innerWidth,
            navVisible,
            btnRect,
            sumRect,
            noteRect,
            overlapsSummary: overlaps(btnRect, sumRect),
            overlapsNote: overlaps(btnRect, noteRect),
            overlapsActions: overlaps(btnRect, actRect),
            hasModel: Boolean(cardEl?.querySelector('.tt-failed-model')),
            hasRetry: Boolean(cardEl?.querySelector('.tt-failed-retry')),
            hasAsk: Boolean(cardEl?.querySelector('.tt-failed-ask')),
            hasDetails: Boolean(cardEl?.querySelector('.tt-failed-details')),
          }
        })

        assert.ok(layout.overflow <= 0, `no horizontal overflow at ${width} ${mode}: ${layout.overflow}`)
        if (!wide) assert.equal(layout.navVisible, false, `no phone tab bar inside chat at ${width} ${mode}`)
        assert.ok(layout.btnRect.width >= 44 && layout.btnRect.height >= 44, `dismiss touch target >= 44px: ${JSON.stringify(layout.btnRect)}`)
        assert.equal(layout.overlapsSummary, false, `dismiss button must not overlap summary: ${JSON.stringify(layout)}`)
        assert.equal(layout.overlapsNote, false, `dismiss button must not overlap note: ${JSON.stringify(layout)}`)
        assert.equal(layout.overlapsActions, false, `dismiss button must not overlap actions: ${JSON.stringify(layout)}`)
        assert.equal(layout.hasModel, true, 'Choose another model rendered')
        assert.equal(layout.hasRetry, true, 'Try again rendered')
        assert.equal(layout.hasAsk, true, 'Ask agent rendered')
        assert.equal(layout.hasDetails, true, 'Details rendered')

        // Scroll card cleanly into view and capture screenshot before dismiss
        await card.scrollIntoViewIfNeeded()
        await settle(page)
        if (out) {
          await page.screenshot({ path: path.join(out, `failed-card-${width}-${mode}.png`) })
        }

        // Verify keyboard focus on dismiss button
        const dismissBtn = card.locator('.tt-failed-dismiss')
        await dismissBtn.focus()
        const isFocused = await dismissBtn.evaluate((el) => document.activeElement === el)
        assert.equal(isFocused, true, 'dismiss button accepts keyboard focus')

        // Click dismiss -> clears immediately
        await dismissBtn.click()
        await card.waitFor({ state: 'detached' })
        assert.deepEqual(dismissCalls, [{ persona: 'sprout' }])

        // Reload -> stays gone persistently
        const beforeReloadSse = sseConnections
        await page.reload({ waitUntil: 'domcontentloaded' })
        await page.locator('.tt-title').waitFor()
        for (let i = 0; i < 60 && sseConnections <= beforeReloadSse; i += 1) {
          await new Promise((r) => setTimeout(r, 25))
        }
        await settle(page)
        assert.equal(await page.locator('.tt-system-failed').count(), 0, 'dismissed card stays gone after reload')

        if (out) {
          await page.screenshot({ path: path.join(out, `after-dismiss-${width}-${mode}.png`) })
        }

        // Verify SSE live removal (e.g. out-of-band post or dismiss on another device)
        app.emit(sourceId, { type: 'turn.mark', ...initialMark })
        await card.waitFor()
        app.emit(sourceId, { type: 'turn.mark', persona: 'sprout', text: null })
        await card.waitFor({ state: 'detached' })

        // Core journey: read and reply in the chat
        const replyText = `Checking reply flow (${width} ${mode})`
        const draft = page.locator('#draft')
        await draft.click()
        await draft.fill(replyText)
        await page.locator('.roundsend').click()
        await page.locator('.tt-message', { hasText: replyText }).waitFor()
        await settle(page)

        const afterReplyOverflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
        assert.ok(afterReplyOverflow <= 0, `no horizontal overflow after reply at ${width} ${mode}: ${afterReplyOverflow}`)
        if (!wide) {
          const navAfter = await page.evaluate(() => Array.from(document.querySelectorAll('.nav')).some((n) => getComputedStyle(n).display !== 'none' && n.getBoundingClientRect().height > 0))
          assert.equal(navAfter, false, `no phone tab bar after reply at ${width} ${mode}`)
        }

        assert.deepEqual(errors, [], `zero console/page errors at ${width} ${mode}: ${errors.join('; ')}`)
        results.push({ width, mode, layout, dismissCalls: dismissCalls.length, errors })
        console.log(`PASS ${width} ${mode}: failed-turn card + dismiss + reload persistence + SSE clear + reply journey`)
      } finally {
        await context.close()
        await app.close()
      }
    }
  }
  if (out) {
    await writeFile(path.join(out, 'results.json'), JSON.stringify(results, null, 2))
  }
} finally {
  await browser.close()
}
