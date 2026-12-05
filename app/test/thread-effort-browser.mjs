// Real app + relay browser walk & screenshot evidence for per-thread thinking level
// (composer pill, Providers & models sheet, Thread details, response timestamp details).
import assert from 'node:assert/strict'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { createHash } from 'node:crypto'
import { oneProductFixture } from './one-product-fixture.mjs'

const out = process.env.THREAD_EFFORT_EVIDENCE
if (!out) throw new Error('Set THREAD_EFFORT_EVIDENCE')
await mkdir(out, { recursive: true })
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const source = await readFile(new URL('../public/app.js', import.meta.url), 'utf8')
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  headless: true,
  args: ['--no-sandbox'],
})

const at = '2026-12-04T21:47:00Z'
const results = []
const captures = []

const PROVIDERS = () => [
  {
    id: 'claude-code', name: 'Claude', connected: true,
    models: [
      { id: 'opus', name: 'Opus', resolves_to: 'claude-opus-5-5' },
      { id: 'fable', name: 'Fable', resolves_to: 'claude-fable-5-2' },
    ],
    efforts: ['low', 'medium', 'high', 'xhigh', 'max'],
  },
  {
    id: 'codex', name: 'ChatGPT', connected: true,
    models: [
      { id: 'gpt-6-luna', name: 'GPT-6-Luna', default: true, efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
      { id: 'gpt-6.1-sol', name: 'GPT-6.1-Sol', default: false, efforts: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'] },
    ],
    efforts: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
  },
  {
    id: 'antigravity', name: 'Gemini', connected: true,
    models: [
      { id: 'gemini-4-neon-high', name: 'Gemini 4 Neon (High)', efforts: [] },
      { id: 'gemini-pro-orchestrator-neon', name: 'Orchestrator (Neon)', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
    ],
    efforts: ['low', 'medium', 'high', 'xhigh', 'max'],
  },
]

try {
  for (const [width, height] of [[390, 844], [1440, 900]]) {
    for (const theme of ['light', 'dark']) {
      const app = await oneProductFixture()
      const errors = []
      app.f.providers.splice(0, app.f.providers.length, ...PROVIDERS())
      const id = 'a-quieter-week'
      const record = await app.f.api('GET', `/threads/${id}`)
      // Configure sprout on Claude Opus (agent default effort: high), quill on Gemini 4 Neon (no separate effort)
      await app.f.api('PATCH', `/threads/${id}`, {
        model: { sprout: 'opus' },
        engine: { quill: 'antigravity' },
      })
      await app.f.api('PATCH', `/threads/${id}`, {
        model: { quill: 'gemini-4-neon-high' },
      })
      // Attach default_effort='high' on sprout and rich replies with & without effort
      const baseGet = app.routes[`GET /v1/threads/${id}`]
      const basePatch = app.routes[`PATCH /v1/threads/${id}`]
      const replies = [
        { id: 'm1', author: 'you', kind: 'message', at: '2026-12-04T21:45:00Z', text: 'Can you summarize the plan and check the thinking details?', did: [] },
        {
          id: 'm2', author: 'sprout', kind: 'message', engine: 'claude-code', model: 'claude-opus-5-5', effort: 'high', at,
          text: 'Here is the tight plan: keep per-thread thinking beside Provider and Model, show it in the composer pill, and record it on every reply so timestamp details stay accurate.',
          did: [],
          steps: [
            { type: 'text', text: 'Here is the tight plan: keep per-thread thinking beside Provider and Model, show it in the composer pill, and record it on every reply so timestamp details stay accurate.', message: { model: 'claude-opus-5-5' } },
            { type: 'end', event: { type: 'result', usage: { input_tokens: 1420, output_tokens: 310 }, total_cost_usd: 0.018, duration_ms: 1600, is_error: false } },
          ],
        },
        {
          id: 'm3', author: 'quill', kind: 'message', engine: 'antigravity', model: 'gemini-4-neon-high', effort: 'high', at: '2026-12-04T21:48:00Z',
          text: 'And for Gemini 4 Neon, the level is already part of the model name so nothing duplicates.',
          did: [],
          steps: [
            { type: 'text', text: 'And for Gemini 4 Neon, the level is already part of the model name so nothing duplicates.', message: { model: 'gemini-4-neon-high' } },
            { type: 'end', event: { type: 'result', usage: { input_tokens: 680, output_tokens: 140 }, duration_ms: 900, is_error: false } },
          ],
        },
      ]
      const enrichMembers = (thread) => {
        for (const m of thread.members ?? []) {
          if (m.persona === 'sprout') { m.default_model = 'opus'; m.default_effort = 'high' }
          if (m.persona === 'quill') { m.default_model = 'gemini-4-neon-high'; m.default_effort = null }
        }
        return thread
      }
      app.routes[`GET /v1/threads/${id}`] = async (req, res, url, raw) => {
        const chunks = []
        const cap = { writeHead() {}, end(buf) { chunks.push(buf) } }
        await baseGet(req, cap, url, raw)
        const body = JSON.parse(Buffer.concat(chunks.map((c) => Buffer.isBuffer(c) ? c : Buffer.from(c))).toString())
        enrichMembers(body.thread)
        body.messages = replies
        body.turn = null
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(JSON.stringify(body))
      }
      app.routes[`PATCH /v1/threads/${id}`] = async (req, res, url, raw) => {
        const chunks = []
        let status = 200
        const cap = { writeHead(s) { status = s }, end(buf) { chunks.push(buf) } }
        await basePatch(req, cap, url, raw)
        const body = JSON.parse(Buffer.concat(chunks.map((c) => Buffer.isBuffer(c) ? c : Buffer.from(c))).toString())
        if (status === 200) enrichMembers(body)
        res.writeHead(status, { 'content-type': 'application/json' })
        res.end(JSON.stringify(body))
      }

      const context = await browser.newContext({
        viewport: { width, height },
        colorScheme: theme,
        timezoneId: 'America/Los_Angeles',
        reducedMotion: 'reduce',
        isMobile: width === 390,
        hasTouch: width === 390,
      })
      await context.route('**/app.js', (route) => route.fulfill({
        contentType: 'text/javascript',
        body: source + '\nglobalThis.__effort = { threads, state, schedule };',
      }))
      await context.route('**/api/health', (route) => route.fulfill({ json: { configured: true, ok: true, speech: true } }))
      await context.route('**/x/read-aloud/status', (route) => route.fulfill({ json: { speech: true } }))
      await context.route(/\/x\/read-aloud\/speech(?:\/.*)?$/, (route) => route.fulfill({ json: { status: 'none' } }))

      const page = await context.newPage()
      page.setDefaultTimeout(12000)
      await page.clock.setFixedTime(new Date(at))
      page.on('pageerror', (e) => errors.push(e.message))

      const settle = async () => page.evaluate(async () => {
        await document.fonts.ready
        await new Promise(requestAnimationFrame)
        await new Promise(requestAnimationFrame)
        await Promise.all([...document.querySelectorAll('[data-menu-surface]')].flatMap((n) => n.getAnimations().map((a) => a.finished.catch(() => {}))))
      })
      const saveShot = async (name) => {
        await page.mouse.move(0, 0)
        await settle()
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)
        assert.equal(overflow, false, `no horizontal overflow on ${name} (${width} ${theme})`)
        const file = `${name}-${width}-${theme}.png`
        const dest = path.join(out, file)
        await page.screenshot({ path: dest, animations: 'disabled' })
        captures.push({ file, width, theme, sha256: createHash('sha256').update(await readFile(dest)).digest('hex') })
        console.log(file)
      }

      try {
        await page.goto(app.url)
        await page.locator('.tt-row').first().waitFor()
        await page.evaluate((tid) => __effort.threads.open(tid), id)
        await page.locator('[data-message-id="m2"]').waitFor()
        await settle()

        // On phone, verify no bottom tab bar inside open chat
        if (width === 390) {
          const tabBarVisible = await page.evaluate(() => {
            const nav = document.querySelector('.tabbar, .navpill')
            if (!nav) return false
            const s = getComputedStyle(nav)
            const r = nav.getBoundingClientRect()
            return s.display !== 'none' && s.visibility !== 'hidden' && r.height > 0 && r.width > 0
          })
          assert.equal(tabBarVisible, false, 'no tab bar inside open chat on phone')
        }

        // 1. Composer pill shows Opus 5.5 · high and fits cleanly without wrapping
        const pill = page.locator('.tt-composer').getByRole('button', { name: 'Providers & models', exact: true })
        assert.equal(await pill.locator('.modelbtn-name').innerText(), 'Opus 5.5 · high')
        assert.match(await pill.getAttribute('title'), /Thinking: high/)
        const pillBox = await pill.boundingBox()
        assert.ok(pillBox.height <= 42, `composer pill stays single-line compact (${pillBox.height}px)`)

        // Expand m2 response timestamp details -> shows Thinking: high
        const m2Footer = page.locator('[data-message-id="m2"] .tt-reply-footer')
        await m2Footer.locator('.tt-time-button').click()
        await m2Footer.locator('.tt-turn-facts').waitFor()
        const m2Facts = await m2Footer.locator('.tt-turn-facts').innerText()
        assert.match(m2Facts, /Opus 5\.5 · Thinking: high · 1420 in \/ 310 out · 1\.6s · \$0\.0180 total/)

        // Also check m3 (Gemini 4 Neon) timestamp details -> NO duplicate Thinking
        const m3Footer = page.locator('[data-message-id="m3"] .tt-reply-footer')
        await m3Footer.locator('.tt-time-button').click()
        await m3Footer.locator('.tt-turn-facts').waitFor()
        const m3Facts = await m3Footer.locator('.tt-turn-facts').innerText()
        assert.match(m3Facts, /Gemini 4 Neon \(High\)/)
        assert.doesNotMatch(m3Facts, /Thinking:/i)

        await saveShot('composer-and-reply-details')

        // 2. Open Providers & models sheet -> Sprout has Provider + Model + Thinking; Quill (Gemini 4 Neon) hides Thinking
        await pill.click()
        const dialog = page.getByRole('dialog', { name: 'Providers & models', exact: true })
        await dialog.waitFor()
        await settle()
        assert.equal(await dialog.getByRole('button', { name: 'Thinking for Sprout', exact: true }).innerText(), 'Thinking · high')
        assert.equal(await dialog.getByRole('button', { name: 'Thinking for Quill', exact: true }).count(), 0, 'Gemini 4 Neon hides Thinking in sheet')

        // Open Thinking listbox for Sprout to verify Agent's default · high option and change to max
        await dialog.getByRole('button', { name: 'Thinking for Sprout', exact: true }).click()
        const listbox = dialog.getByRole('listbox', { name: 'Thinking for Sprout', exact: true })
        await listbox.waitFor()
        assert.match(await listbox.locator('[role=option][data-value=""]').innerText(), /Agent’s default · high/)
        await saveShot('providers-models-sheet')

        await listbox.locator('[role=option][data-value="max"]').click()
        await page.waitForFunction(() => {
          const b = document.querySelector('.tt-configuration button[aria-label="Thinking for Sprout"]')
          return b && !b.disabled && b.getAttribute('data-value') === 'max'
        })
        await dialog.getByRole('button', { name: 'Done', exact: true }).click()
        await dialog.waitFor({ state: 'detached' })
        assert.equal(await pill.locator('.modelbtn-name').innerText(), 'Opus 5.5 · max')

        // 3. Reload and verify persisted thinking level stuck
        await page.reload()
        await page.waitForFunction((tid) => globalThis.__effort?.threads.st.open?.thread.id === tid && !__effort.threads.st.open.loading, id)
        await page.locator('[data-message-id="m2"]').waitFor()
        await settle()
        assert.equal(await pill.locator('.modelbtn-name').innerText(), 'Opus 5.5 · max', 'persisted across reload')

        // 4. Open Thread details -> verify Provider, Model, Thinking for Sprout (max) and hidden for Quill (Gemini 4 Neon)
        await page.locator('button[title="Thread details"]').click()
        await page.locator('.tt-details').waitFor()
        await settle()
        const detailsSproutThinking = page.locator('.tt-details').getByRole('button', { name: 'Thinking for Sprout', exact: true })
        assert.equal(await detailsSproutThinking.innerText(), 'Thinking · max')
        assert.equal(await page.locator('.tt-details').getByRole('button', { name: 'Thinking for Quill', exact: true }).count(), 0)
        // Scroll Members into view for crisp screenshot
        await detailsSproutThinking.scrollIntoViewIfNeeded()
        await saveShot('thread-details')

        // 5. Switch default responder to Quill (Gemini 4 Neon) to screenshot composer pill with no duplicate effort
        await page.locator('.tt-details').getByRole('button', { name: 'Quill', exact: true }).click()
        await page.waitForFunction(() => __effort.threads.st.open?.thread.default === 'quill' && !__effort.threads.st.open.patching)
        // Return to chat from Thread details
        const closeDetails = page.locator('.tt-details-head .backbtn, .tt-details-head button[aria-label="Close thread details"], .tt-details-head button[aria-label^="Back"]').first()
        await closeDetails.click()
        await page.locator('[data-message-id="m2"]').waitFor()
        await settle()
        assert.equal(await pill.locator('.modelbtn-name').innerText(), 'Gemini 4 Neon', 'Gemini 4 Neon composer pill has no duplicate effort')
        await saveShot('composer-gemini-neon')

        // 6. On phone, verify clean Back to Chats
        if (width === 390) {
          await page.locator('.tt-head .tt-back, .tt-head .backbtn, .tt-head button[aria-label^="Back"]').first().click()
          await page.locator('.tt-row').first().waitFor()
          await settle()
        }

        assert.deepEqual(errors, [])
        results.push({ width, height, theme, pass: true, errors })
        console.log(`PASS ${width}x${height} ${theme}`)
      } finally {
        await context.close()
        await app.close()
      }
    }
  }
  await writeFile(path.join(out, 'browser.json'), JSON.stringify(results, null, 2) + '\n')
  await writeFile(path.join(out, 'captures.json'), JSON.stringify(captures, null, 2) + '\n')
} finally {
  await browser.close()
}
