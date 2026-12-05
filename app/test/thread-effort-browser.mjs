// Real app + relay browser walk & screenshot evidence for separated Gemini
// model name & thinking level across composer pill, Providers & models sheet,
// Thread details, reply timestamp details, and Settings > Agents.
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
      { id: 'gemini-4-neon-high', name: 'Gemini 4 Neon (High)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-neon-xhigh', name: 'Gemini 4 Neon (XHigh)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-neon-medium', name: 'Gemini 4 Neon (Medium)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-neon-low', name: 'Gemini 4 Neon (Low)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-carbon-medium', name: 'Gemini 4 Carbon (Medium)', efforts: ['low', 'medium', 'high'] },
      { id: 'gemini-4-carbon-high', name: 'Gemini 4 Carbon (High)', efforts: ['low', 'medium', 'high'] },
      { id: 'gemini-4-carbon-low', name: 'Gemini 4 Carbon (Low)', efforts: ['low', 'medium', 'high'] },
      { id: 'gemini-4-hydrogen-high', name: 'Gemini 4 Hydrogen (High)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-hydrogen-xhigh', name: 'Gemini 4 Hydrogen (XHigh)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-hydrogen-medium', name: 'Gemini 4 Hydrogen (Medium)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-hydrogen-low', name: 'Gemini 4 Hydrogen (Low)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-pro-orchestrator-neon', name: 'Orchestrator (Neon)', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
      { id: 'gemini-pro-orchestrator', name: 'Orchestrator (Carbon)', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
      { id: 'claude-opus-5-5-low', name: 'Claude Opus 5.5 (Low)', efforts: ['low', 'medium', 'high'] },
      { id: 'claude-opus-5-5-medium', name: 'Claude Opus 5.5 (Medium)', efforts: ['low', 'medium', 'high'] },
      { id: 'claude-opus-5-5-high', name: 'Claude Opus 5.5 (High)', efforts: ['low', 'medium', 'high'] },
      { id: 'claude-sonnet-5-5-low', name: 'Claude Sonnet 5.5 (Low)', efforts: ['low', 'medium', 'high'] },
      { id: 'claude-sonnet-5-5-medium', name: 'Claude Sonnet 5.5 (Medium)', efforts: ['low', 'medium', 'high'] },
      { id: 'claude-sonnet-5-5-high', name: 'Claude Sonnet 5.5 (High)', efforts: ['low', 'medium', 'high'] },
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
      // Make Quill the default responder on Gemini (inheriting profile gemini-4-neon-high),
      // and Sprout on Claude Opus (default effort: high)
      await app.f.api('PATCH', `/threads/${id}`, {
        default: 'quill',
        model: { sprout: 'opus' },
        engine: { quill: 'antigravity' },
      })

      const baseGet = app.routes[`GET /v1/threads/${id}`]
      const basePatch = app.routes[`PATCH /v1/threads/${id}`]
      const replies = [
        { id: 'm1', author: 'you', kind: 'message', at: '2026-12-04T21:45:00Z', text: 'Can you summarize the plan and check the thinking details?', did: [] },
        {
          id: 'm2', author: 'sprout', kind: 'message', engine: 'claude-code', model: 'claude-opus-5-5', effort: 'high', at,
          text: 'Here is the tight plan: keep per-thread thinking beside Provider and Model, show it in the composer pill, and record it on every reply.',
          did: [],
          steps: [
            { type: 'text', text: 'Here is the tight plan: keep per-thread thinking beside Provider and Model, show it in the composer pill, and record it on every reply.', message: { model: 'claude-opus-5-5' } },
            { type: 'end', event: { type: 'result', usage: { input_tokens: 1420, output_tokens: 310 }, total_cost_usd: 0.018, duration_ms: 1600, is_error: false } },
          ],
        },
        {
          // Historical Gemini reply: concrete variant ID, no separate effort field
          id: 'm3', author: 'quill', kind: 'message', engine: 'antigravity', model: 'gemini-4-neon-high', at: '2026-12-04T21:48:00Z',
          text: 'And for Gemini 4 Neon, model name and thinking level stay cleanly separated everywhere.',
          did: [],
          steps: [
            { type: 'text', text: 'And for Gemini 4 Neon, model name and thinking level stay cleanly separated everywhere.', message: { model: 'gemini-4-neon-high' } },
            { type: 'end', event: { type: 'result', usage: { input_tokens: 680, output_tokens: 140 }, duration_ms: 900, is_error: false } },
          ],
        },
      ]
      const enrichMembers = (thread) => {
        for (const m of thread?.members ?? []) {
          if (m.persona === 'sprout') { m.default_model = 'opus'; m.default_effort = 'high' }
          if (m.persona === 'quill') { m.default_model = 'gemini-4-neon-high'; m.default_effort = null }
        }
        return thread
      }
      const origSub = app.f.subscribe.bind(app.f)
      app.f.subscribe = (tid, fn) => origSub(tid, (ev) => {
        if (ev?.summary) enrichMembers(ev.summary)
        fn(ev)
      })
      const origSubList = app.f.subscribeList.bind(app.f)
      app.f.subscribeList = (fn) => origSubList((ev) => {
        if (ev?.summary) enrichMembers(ev.summary)
        for (const t of ev?.threads ?? []) enrichMembers(t)
        fn(ev)
      })
      const baseList = app.routes['GET /v1/threads']
      app.routes['GET /v1/threads'] = async (req, res, url, raw) => {
        const chunks = []
        const cap = { writeHead() {}, end(buf) { chunks.push(buf) } }
        await baseList(req, cap, url, raw)
        const body = JSON.parse(Buffer.concat(chunks.map((c) => Buffer.isBuffer(c) ? c : Buffer.from(c))).toString())
        for (const t of body.threads ?? []) enrichMembers(t)
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(JSON.stringify(body))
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

      // Mutable Settings > Agents state for Quill profile, Loam engineer, and Nightly reviewer
      const quillProfile = {
        agent: { id: 'quill', name: 'Quill' },
        identity: { id: 'quill', display: 'Quill', face: null, archived: null },
        defaults: {
          provider: 'antigravity', model: 'gemini-4-neon-high', effort: null,
          effective: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null },
          not_honoured: [],
        },
        status: {},
        files: {
          workspace: { root: 'spaces', path: 'quill', exists: true },
          soul: { root: 'spaces', path: 'quill/soul.md', exists: false },
          memory: { map: { root: 'spaces', path: 'quill/map.md', exists: true } },
          skills: { root: 'spaces', path: 'quill/skills', exists: true, count: 0, names: [] },
        },
        schedule: [],
        plugins: [],
      }
      const engineersState = {
        engineers: [{
          project: 'Loam', platform: true, repo: 'loamhq/agents',
          own: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null, tiers: { quick: 'gemini-4-neon-low', standard: 'gemini-4-neon-high', hard: 'gemini-4-neon-xhigh' } },
          effective: {
            provider: 'antigravity', model: 'gemini-4-neon-high', effort: null, source: 'own',
            tiers: {
              quick: { model: 'gemini-4-neon-low', from: 'tier' },
              standard: { model: 'gemini-4-neon-high', from: 'tier' },
              hard: { model: 'gemini-4-neon-xhigh', from: 'tier' },
            },
          },
          providers: ['claude-code', 'codex', 'antigravity'],
          deploy_on_land: false, deploy_app: null,
          instructions: { root: null, note: 'Kept in the repository.' },
        }],
        default: {
          own: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null, tiers: { quick: null, standard: null, hard: null } },
          effective: {
            provider: 'antigravity', model: 'gemini-4-neon-high', effort: null, source: 'own',
            tiers: {
              quick: { model: 'gemini-4-neon-high', from: 'model' },
              standard: { model: 'gemini-4-neon-high', from: 'model' },
              hard: { model: 'gemini-4-neon-high', from: 'model' },
            },
          },
          providers: ['claude-code', 'codex', 'antigravity'],
          note: 'Every project engineer without its own setting.',
        },
        applies: 'From the next job.',
      }
      const reviewerState = {
        id: 'reviewer', name: 'Nightly reviewer', on: true,
        schedule: 'daily at 04:20 PT', plain: 'Every day at 4:20 AM',
        provider: 'antigravity', providers: ['claude-code', 'codex', 'antigravity'],
        automatic: { provider: 'antigravity', reason: null, fallback: false },
        model: 'gemini-4-neon-high', effort: null,
        effective: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null },
        instructions: { root: 'system', path: 'Reviewer/CLAUDE.md', exists: false },
        applies: 'From the next run.',
      }
      const sendJson = (res, data) => {
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(JSON.stringify(data))
      }
      app.routes['GET /v1/agents/quill'] = (req, res) => sendJson(res, quillProfile)
      app.routes['PATCH /v1/agents/quill'] = (req, res, url, raw) => {
        const body = JSON.parse(raw || '{}')
        if ('provider' in body) {
          quillProfile.defaults.provider = body.provider
          quillProfile.defaults.effective.provider = body.provider || 'claude-code'
          if (!('model' in body)) { quillProfile.defaults.model = null; quillProfile.defaults.effective.model = null }
          if (!('effort' in body)) { quillProfile.defaults.effort = null; quillProfile.defaults.effective.effort = null }
        }
        if ('model' in body) { quillProfile.defaults.model = body.model; quillProfile.defaults.effective.model = body.model }
        if ('effort' in body) { quillProfile.defaults.effort = body.effort; quillProfile.defaults.effective.effort = body.effort }
        sendJson(res, quillProfile)
      }
      app.routes['GET /v1/engineers'] = (req, res) => sendJson(res, engineersState)
      app.routes['GET /v1/engineers/Loam'] = (req, res) => sendJson(res, { ...engineersState.engineers[0], applies: engineersState.applies })
      app.routes['PATCH /v1/engineers/Loam'] = (req, res, url, raw) => {
        const body = JSON.parse(raw || '{}')
        const row = engineersState.engineers[0]
        if ('model' in body) { row.own.model = body.model; row.effective.model = body.model }
        if (body.tiers) {
          for (const [t, v] of Object.entries(body.tiers)) {
            row.own.tiers[t] = v
            row.effective.tiers[t] = v ? { model: v, from: 'tier' } : { model: row.effective.model, from: 'model' }
          }
        }
        sendJson(res, engineersState)
      }
      app.routes['GET /v1/system/reviewer'] = (req, res) => sendJson(res, reviewerState)
      app.routes['PATCH /v1/system/reviewer'] = (req, res, url, raw) => {
        const body = JSON.parse(raw || '{}')
        if ('model' in body) { reviewerState.model = body.model; reviewerState.effective.model = body.model }
        if ('effort' in body) { reviewerState.effort = body.effort; reviewerState.effective.effort = body.effort }
        sendJson(res, reviewerState)
      }
      app.routes['GET /v1/system/persona'] = (req, res) => sendJson(res, { persona: 'sprout', automatic: 'sprout' })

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
        body: source + '\nglobalThis.__effort = { threads, state, schedule, goSettings, goProfile, profiles, settingsProfiles };',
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
        // --- Journey 1: Read & reply in a chat + reply details ---
        await page.goto(app.url)
        await page.locator('.tt-row').first().waitFor()
        await page.evaluate((tid) => __effort.threads.open(tid), id)
        await page.locator('[data-message-id="m3"]').waitFor()
        await settle()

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

        // Composer pill shows Gemini 4 Neon · high on a single compact line
        const pill = page.locator('.tt-composer').getByRole('button', { name: 'Providers & models', exact: true })
        assert.equal(await pill.locator('.modelbtn-name').innerText(), 'Gemini 4 Neon · high')
        const pillBox = await pill.boundingBox()
        assert.ok(pillBox.height <= 42, `composer pill stays single-line compact (${pillBox.height}px)`)

        // Expand Claude (m2) and historical Gemini (m3) reply timestamp details
        const m2Footer = page.locator('[data-message-id="m2"] .tt-reply-footer')
        await m2Footer.locator('.tt-time-button').click()
        await m2Footer.locator('.tt-turn-facts').waitFor()
        assert.match(await m2Footer.locator('.tt-turn-facts').innerText(), /Opus 5\.5 · Thinking: high · 1420 in \/ 310 out · 1\.6s · \$0\.0180 total/)

        const m3Footer = page.locator('[data-message-id="m3"] .tt-reply-footer')
        await m3Footer.locator('.tt-time-button').click()
        await m3Footer.locator('.tt-turn-facts').waitFor()
        const m3Facts = await m3Footer.locator('.tt-turn-facts').innerText()
        assert.equal(m3Facts, 'Gemini 4 Neon · Thinking: high · 680 in / 140 out · 0.9s')
        assert.doesNotMatch(m3Facts, /\(High\)/)

        await saveShot('composer-and-reply-details')

        // --- Journey 2: Change model & thinking (Providers & models + Thread details) ---
        await pill.click()
        const dialog = page.getByRole('dialog', { name: 'Providers & models', exact: true })
        await dialog.waitFor()
        await settle()

        assert.equal(await dialog.getByRole('button', { name: 'Model for Quill', exact: true }).innerText(), 'Agent’s default')
        assert.equal(await dialog.getByRole('button', { name: 'Thinking for Quill', exact: true }).innerText(), 'Thinking · high')

        // Open Model listbox for Quill: deduplicated base models only
        await dialog.getByRole('button', { name: 'Model for Quill', exact: true }).click()
        const modelListbox = dialog.getByRole('listbox', { name: 'Model for Quill', exact: true })
        await modelListbox.waitFor()
        const modelTexts = await modelListbox.locator('[role=option]').allInnerTexts()
        assert.deepEqual(modelTexts.map((t) => t.trim()), [
          'Agent’s default',
          'Gemini 4 Neon',
          'Gemini 4 Carbon',
          'Gemini 4 Hydrogen',
          'Orchestrator (Neon)',
          'Orchestrator (Carbon)',
          'Claude Opus 5.5',
          'Claude Sonnet 5.5',
        ])
        assert.equal(modelTexts.some((t) => /\((Low|Medium|High|XHigh|Extra High)\)/i.test(t)), false, 'no level-suffixed duplicates in Model list')
        await page.keyboard.press('Escape')
        await modelListbox.waitFor({ state: 'detached' })

        // Open Thinking listbox for Quill: Agent’s default · high + exact sorted levels for Neon
        await dialog.getByRole('button', { name: 'Thinking for Quill', exact: true }).click()
        const effListbox = dialog.getByRole('listbox', { name: 'Thinking for Quill', exact: true })
        await effListbox.waitFor()
        const effOpts = await effListbox.locator('[role=option]').evaluateAll((rows) => rows.map((r) => [r.getAttribute('data-value'), r.innerText.trim()]))
        assert.deepEqual(effOpts, [
          ['', 'Agent’s default · high'],
          ['low', 'low'],
          ['medium', 'medium'],
          ['high', 'high'],
          ['xhigh', 'xhigh'],
        ])
        await saveShot('providers-models-sheet')

        // Change ONLY Thinking on Quill to xhigh
        await effListbox.locator('[role=option][data-value="xhigh"]').click()
        await page.waitForFunction(() => {
          const b = document.querySelector('.tt-configuration button[aria-label="Thinking for Quill"]')
          return b && !b.disabled && b.getAttribute('data-value') === 'xhigh'
        })
        await dialog.getByRole('button', { name: 'Done', exact: true }).click()
        await dialog.waitFor({ state: 'detached' })
        assert.equal(await pill.locator('.modelbtn-name').innerText(), 'Gemini 4 Neon · xhigh')

        // Reload and verify persisted Gemini 4 Neon · xhigh
        await page.reload()
        await page.waitForFunction((tid) => globalThis.__effort?.threads.st.open?.thread.id === tid && !__effort.threads.st.open.loading, id)
        await page.locator('[data-message-id="m3"]').waitFor()
        await settle()
        assert.equal(await pill.locator('.modelbtn-name').innerText(), 'Gemini 4 Neon · xhigh', 'Gemini thinking persisted across reload')

        // Open Thread details -> verify Gemini member has Model + Thinking (xhigh)
        await page.locator('button[title="Thread details"]').click()
        await page.locator('.tt-details').waitFor()
        await settle()
        const detailsQuillThinking = page.locator('.tt-details').getByRole('button', { name: 'Thinking for Quill', exact: true })
        assert.equal(await detailsQuillThinking.innerText(), 'Thinking · xhigh')
        await detailsQuillThinking.scrollIntoViewIfNeeded()
        await saveShot('thread-details')

        // Switch Quill from Neon (xhigh) -> Carbon (low/medium/high) inside Thread details
        await page.locator('.tt-details').getByRole('button', { name: 'Model for Quill', exact: true }).click()
        const detailsModelList = page.locator('.tt-details').getByRole('listbox', { name: 'Model for Quill', exact: true })
        await detailsModelList.waitFor()
        await detailsModelList.locator('[role=option][data-value="gemini-4-carbon"]').click()
        await page.waitForFunction(() => {
          const b = document.querySelector('.tt-details button[aria-label="Model for Quill"]')
          return b && !b.disabled && b.getAttribute('data-value') === 'gemini-4-carbon-high'
        })
        assert.equal(await page.locator('.tt-details').getByRole('button', { name: 'Model for Quill', exact: true }).innerText(), 'Gemini 4 Carbon')
        assert.equal(await page.locator('.tt-details').getByRole('button', { name: 'Thinking for Quill', exact: true }).innerText(), 'Thinking · high')

        // Return to chat -> verify composer pill shows Gemini 4 Carbon · high, then test phone Back
        const closeDetails = page.locator('.tt-details-head .backbtn, .tt-details-head button[aria-label="Close thread details"], .tt-details-head button[aria-label^="Back"]').first()
        await closeDetails.click()
        await page.locator('[data-message-id="m3"]').waitFor()
        await settle()
        assert.equal(await pill.locator('.modelbtn-name').innerText(), 'Gemini 4 Carbon · high')

        if (width === 390) {
          await page.locator('.tt-head .tt-back, .tt-head .backbtn, .tt-head button[aria-label^="Back"]').first().click()
          await page.locator('.tt-row').first().waitFor()
          await settle()
        }

        // --- Journey 3: Settings > Agents (Gemini agent profile + engineer + reviewer) ---
        await page.evaluate(() => __effort.goSettings('agents'))
        const settingsPane = page.locator(width === 1440 ? '.setmain' : '.sheet.settings')
        await settingsPane.getByText('Every other project', { exact: true }).waitFor()
        await settingsPane.getByRole('button', { name: /\bQuill\b/ }).first().click()
        await settingsPane.getByRole('tab', { name: 'Settings', exact: true }).waitFor()
        await settingsPane.getByRole('tab', { name: 'Settings', exact: true }).click()
        await settingsPane.getByLabel('Model', { exact: true }).waitFor()
        await settle()

        const agentModelOpts = await settingsPane.getByLabel('Model', { exact: true }).locator('option').evaluateAll((rows) => rows.map((r) => [r.value, r.textContent]))
        assert.deepEqual(agentModelOpts, [
          ['', 'Default'],
          ['gemini-4-neon', 'Gemini 4 Neon'],
          ['gemini-4-carbon', 'Gemini 4 Carbon'],
          ['gemini-4-hydrogen', 'Gemini 4 Hydrogen'],
          ['gemini-pro-orchestrator-neon', 'Orchestrator (Neon)'],
          ['gemini-pro-orchestrator', 'Orchestrator (Carbon)'],
          ['claude-opus-5-5', 'Claude Opus 5.5'],
          ['claude-sonnet-5-5', 'Claude Sonnet 5.5'],
        ])
        assert.equal(await settingsPane.getByLabel('Model', { exact: true }).inputValue(), 'gemini-4-neon')
        assert.equal(await settingsPane.getByLabel('Thinking', { exact: true }).inputValue(), 'high')
        assert.deepEqual(
          await settingsPane.getByLabel('Thinking', { exact: true }).locator('option').evaluateAll((rows) => rows.map((r) => r.value)),
          ['low', 'medium', 'high', 'xhigh'],
        )
        await settingsPane.getByLabel('Model', { exact: true }).scrollIntoViewIfNeeded()
        await saveShot('settings-agent-gemini')

        // Change Thinking -> xhigh, verify saved and persisted on reload
        await settingsPane.getByLabel('Thinking', { exact: true }).selectOption('xhigh')
        await page.waitForFunction(() => !__effort.settingsProfiles.st.busy && !__effort.profiles.st.busy)
        assert.equal(quillProfile.defaults.model, 'gemini-4-neon-xhigh')

        // Also verify Engineer (Loam) and Nightly reviewer show deduplicated Model + Thinking pickers
        await settingsPane.locator('.backbtn').filter({ hasText: 'Agents' }).click()
        await settingsPane.getByText('Every other project', { exact: true }).waitFor()
        await settingsPane.getByRole('button', { name: /^Loam\b/ }).click()
        await settingsPane.getByLabel('Model', { exact: true }).waitFor()
        assert.equal(await settingsPane.getByLabel('Model', { exact: true }).inputValue(), 'gemini-4-neon')
        assert.equal(await settingsPane.getByLabel('Thinking', { exact: true }).inputValue(), 'high')
        assert.equal(await settingsPane.getByLabel('Quick', { exact: true }).inputValue(), 'gemini-4-neon')
        assert.equal(await settingsPane.getByLabel('Quick thinking', { exact: true }).inputValue(), 'low')
        assert.equal(await settingsPane.getByLabel('Hard', { exact: true }).inputValue(), 'gemini-4-neon')
        assert.equal(await settingsPane.getByLabel('Hard thinking', { exact: true }).inputValue(), 'xhigh')
        await settingsPane.getByLabel('Quick thinking', { exact: true }).selectOption('medium')
        await page.waitForFunction(() => !__effort.settingsProfiles.st.busy)
        assert.equal(engineersState.engineers[0].own.tiers.quick, 'gemini-4-neon-medium')

        // Back to Agents -> Nightly reviewer
        await settingsPane.locator('.backbtn').filter({ hasText: 'Agents' }).click()
        await settingsPane.getByRole('button', { name: /^Nightly reviewer\b/ }).click()
        await settingsPane.getByLabel('Model', { exact: true }).waitFor()
        assert.equal(await settingsPane.getByLabel('Model', { exact: true }).inputValue(), 'gemini-4-neon')
        assert.equal(await settingsPane.getByLabel('Thinking', { exact: true }).inputValue(), 'high')
        await settingsPane.getByLabel('Thinking', { exact: true }).selectOption('low')
        await page.waitForFunction(() => !__effort.settingsProfiles.st.busy)
        assert.equal(reviewerState.model, 'gemini-4-neon-low')
        await settingsPane.locator('.backbtn').filter({ hasText: 'Agents' }).click()
        await settingsPane.getByText('Every other project', { exact: true }).waitFor()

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
