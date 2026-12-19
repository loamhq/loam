// Real app + relay browser test & screenshot capture for schedule model and
// thinking-level display on Agent profile -> Schedules and Manage schedules,
// on phone (390) and desktop (1440), in light and dark modes.
import assert from 'node:assert/strict'
import { mkdir, mkdtemp, rm } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { oneProductFixture } from './one-product-fixture.mjs'

const customOut = process.env.SCHEDULE_THINKING_EVIDENCE
const out = customOut || await mkdtemp(path.join(os.tmpdir(), 'loam-schedule-thinking-'))
await mkdir(out, { recursive: true })
const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  headless: true,
  args: ['--no-sandbox'],
})

const at = '2026-12-19T19:00:00Z'
const PROVIDERS = () => [
  {
    id: 'claude-code', name: 'Claude', connected: true,
    models: [
      { id: 'opus', name: 'Claude Opus 5.5', resolves_to: 'claude-opus-5-5' },
      { id: 'sonnet', name: 'Claude Sonnet 5.5', resolves_to: 'claude-sonnet-5-5' },
    ],
    efforts: ['low', 'medium', 'high', 'xhigh', 'max'],
  },
  {
    id: 'antigravity', name: 'Gemini', connected: true,
    models: [
      { id: 'gemini-4-neon-high', name: 'Gemini 4 Neon (High)', efforts: ['low', 'medium', 'high', 'xhigh'] },
      { id: 'gemini-4-neon-xhigh', name: 'Gemini 4 Neon (XHigh)', efforts: ['low', 'medium', 'high', 'xhigh'] },
    ],
    efforts: ['low', 'medium', 'high', 'xhigh', 'max'],
  },
]

const SPROUT_SCHEDULES = () => [
  {
    agent: 'sprout', name: 'reflection', kind: 'reflection', label: 'Nightly wake',
    state: 'live', running: 'this', state_words: 'Live.', problem: null,
    schedule: 'daily at 03:20 PT', words: 'daily at 03:20 PT', plain: 'Every day at 3:20 AM',
    note: '', model: null, effort: null, enabled: true, done: '',
    body: 'Daily wake.', timer: 'loam-wake-sprout.timer',
    file: { root: 'spaces', path: 'sprout/crons/reflection.md' },
    next_fire: '2026-12-20T11:20:00Z', running_since: null,
    last_fire: { id: 'f1', ts: '2026-12-19T11:20:00Z', outcome: 'ran', stage: null },
    last_edit: { id: 'e1', ts: '2026-12-18T18:00:00Z', actor: 'you', by: 'owner', lane: 'app', taken: true },
    changed_since_seen: false, unseen: [], refused: null, error: null,
  },
  {
    agent: 'sprout', name: 'their-year', kind: 'one-off', label: 'Their year',
    state: 'live', running: 'this', state_words: 'Live.', problem: null,
    schedule: '2026-12-23 04:00 PT', words: 'once, 2026-12-23 04:00 PT', plain: 'Once, Dec 23 at 4:00 AM',
    note: 'Write the yearly piece', model: 'opus', effort: 'max', enabled: true, done: '',
    body: 'Compose the yearly piece.', timer: 'loam-cron-sprout-their-year.timer',
    file: { root: 'spaces', path: 'sprout/crons/their-year.md' },
    next_fire: '2026-12-23T12:00:00Z', running_since: null,
    last_fire: null,
    last_edit: { id: 'e2', ts: '2026-12-19T18:10:00Z', actor: 'sprout', by: 'agent', lane: 'wake', taken: true },
    changed_since_seen: false, unseen: [], refused: null, error: null,
  },
  {
    agent: 'sprout', name: 'weekly-synthesis', kind: 'recurring', label: 'Weekly synthesis',
    state: 'live', running: 'this', state_words: 'Live.', problem: null,
    schedule: 'Sundays at 06:00 PT', words: 'Sundays at 06:00 PT', plain: 'Sundays at 6:00 AM',
    note: '', model: null, effort: 'xhigh', enabled: true, done: '',
    body: 'Synthesize the week.', timer: 'loam-cron-sprout-weekly-synthesis.timer',
    file: { root: 'spaces', path: 'sprout/crons/weekly-synthesis.md' },
    next_fire: '2026-12-20T14:00:00Z', running_since: null,
    last_fire: null,
    last_edit: { id: 'e3', ts: '2026-12-19T17:00:00Z', actor: 'sprout', by: 'agent', lane: 'wake', taken: true },
    changed_since_seen: false, unseen: [], refused: null, error: null,
  },
]

const QUILL_SCHEDULES = () => [
  {
    agent: 'quill', name: 'year-neon', kind: 'one-off', label: 'Year neon',
    state: 'live', running: 'this', state_words: 'Live.', problem: null,
    schedule: '2026-12-23 04:00 PT', words: 'once, 2026-12-23 04:00 PT', plain: 'Once, Dec 23 at 4:00 AM',
    note: 'Write the yearly piece on Neon', model: 'gemini-4-neon-xhigh', effort: null, enabled: true, done: '',
    body: 'Compose the yearly piece.', timer: 'loam-cron-quill-year-neon.timer',
    file: { root: 'spaces', path: 'quill/crons/year-neon.md' },
    next_fire: '2026-12-23T12:00:00Z', running_since: null,
    last_fire: null,
    last_edit: { id: 'e4', ts: '2026-12-19T18:15:00Z', actor: 'quill', by: 'agent', lane: 'wake', taken: true },
    changed_since_seen: false, unseen: [], refused: null, error: null,
  },
]

const sendJson = (res, data) => {
  res.writeHead(200, { 'content-type': 'application/json' })
  res.end(JSON.stringify(data))
}

try {
  for (const [width, height] of [[390, 844], [1440, 900]]) {
    for (const theme of ['light', 'dark']) {
      const app = await oneProductFixture()
      const errors = []
      app.f.providers.splice(0, app.f.providers.length, ...PROVIDERS())
      const sproutRows = SPROUT_SCHEDULES()
      const quillRows = QUILL_SCHEDULES()

      app.routes['GET /v1/agents/sprout'] = (req, res) => sendJson(res, {
        agent: { id: 'sprout', name: 'Sprout', emoji: null },
        identity: { display: 'Sprout', emoji: null, face: null, archived: null },
        defaults: {
          provider: 'claude-code', model: 'sonnet', effort: 'medium',
          effective: { provider: 'claude-code', model: 'sonnet', effort: 'medium' },
        },
        status: {},
        files: {
          workspace: { root: 'spaces', path: 'sprout', exists: true },
          soul: { root: 'spaces', path: 'sprout/soul.md', exists: true },
          memory: {}, skills: { root: 'spaces', path: 'sprout/skills', count: 0, names: [] },
        },
        schedule: sproutRows,
        plugins: [],
      })
      app.routes['GET /v1/agents/quill'] = (req, res) => sendJson(res, {
        agent: { id: 'quill', name: 'Quill', emoji: null },
        identity: { display: 'Quill', emoji: null, face: null, archived: null },
        defaults: {
          provider: 'antigravity', model: 'gemini-4-neon-high', effort: null,
          effective: { provider: 'antigravity', model: 'gemini-4-neon-high', effort: null },
        },
        status: {},
        files: {
          workspace: { root: 'spaces', path: 'quill', exists: true },
          soul: { root: 'spaces', path: 'quill/soul.md', exists: true },
          memory: {}, skills: { root: 'spaces', path: 'quill/skills', count: 0, names: [] },
        },
        schedule: quillRows,
        plugins: [],
      })
      app.routes['GET /v1/schedules'] = (req, res, url) => {
        const agent = url.searchParams.get('agent')
        sendJson(res, { schedules: agent === 'quill' ? quillRows : sproutRows, unread: 0 })
      }
      app.routes['GET /v1/files/read'] = (req, res) => sendJson(res, {
        text: 'Thoughtful, direct, and careful with shared work.\n',
      })
      app.routes['GET /v1/system/persona'] = (req, res) => sendJson(res, { persona: 'sprout', automatic: 'sprout' })

      const context = await browser.newContext({
        viewport: { width, height },
        colorScheme: theme,
        timezoneId: 'America/Los_Angeles',
        reducedMotion: 'reduce',
        isMobile: width === 390,
        hasTouch: width === 390,
      })
      await context.route('**/api/health', (route) => route.fulfill({ json: { configured: true, ok: true, speech: true } }))

      const page = await context.newPage()
      page.setDefaultTimeout(12000)
      await page.clock.setFixedTime(new Date(at))
      page.on('pageerror', (e) => { errors.push(e.message); console.error('PAGEERROR:', e.message) })

      const settle = async () => page.evaluate(async () => {
        await document.fonts.ready
        await new Promise(requestAnimationFrame)
        await new Promise(requestAnimationFrame)
      })

      try {
        await page.goto(`${app.url}/settings/agents`)
        const pane = page.locator(width === 1440 ? '.setmain' : '.sheet.settings')
        await pane.getByRole('button', { name: /\bSprout\b/ }).first().waitFor()
        await pane.getByRole('button', { name: /\bSprout\b/ }).first().click()
        await pane.getByRole('tab', { name: 'Schedules', exact: true }).click()
        await pane.locator('.schedule-run-choice').first().waitFor()

        // Verify Schedules summary group shows overrides ONLY on overridden schedules
        const profileChoices = await pane.locator('.schedule-run-choice').allInnerTexts()
        assert.deepEqual(profileChoices, [
          'Runs on Opus 5.5 · max thinking',
          'Runs with xhigh thinking',
        ], 'Nightly wake has no override line; overridden schedules show plain words')

        // Open Manage schedules and verify both views show plain words cleanly
        await pane.getByRole('button', { name: 'Manage schedules', exact: true }).click()
        await pane.locator('.schedule-choice').first().waitFor()
        const manageChoices = await pane.locator('.schedule-choice').allInnerTexts()
        assert.deepEqual(manageChoices, [
          'Runs on Opus 5.5 · max thinking',
          'Runs with xhigh thinking',
        ])

        await settle()
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)
        assert.equal(overflow, false, `no horizontal overflow at ${width} ${theme}`)

        const kind = width === 390 ? 'phone' : 'desktop'
        const file = `schedules-${kind}-${theme}.png`
        await page.screenshot({ path: path.join(out, file), animations: 'disabled' })
        console.log(file)

        await pane.locator('.schedule-choice').last().scrollIntoViewIfNeeded()
        await settle()
        const manageFile = `schedules-manage-${kind}-${theme}.png`
        await page.screenshot({ path: path.join(out, manageFile), animations: 'disabled' })
        console.log(manageFile)

        // Also check Quill (Antigravity level-encoded model ID) shows Gemini 4 Neon · xhigh thinking without duplication
        await pane.locator('.backbtn, button[aria-label="Back"]').first().click()
        await pane.getByRole('button', { name: /\bQuill\b/ }).first().click()
        await pane.getByRole('tab', { name: 'Schedules', exact: true }).click()
        await pane.locator('.schedule-run-choice').first().waitFor()
        const quillChoice = await pane.locator('.schedule-run-choice').innerText()
        assert.equal(quillChoice, 'Runs on Gemini 4 Neon · xhigh thinking')

        assert.deepEqual(errors, [], `zero pageerrors at ${width} ${theme}`)
      } finally {
        await context.close()
        await app.close()
      }
    }
  }
  console.log('ALL 4 VIEWPORTS/THEMES PASSED')
} finally {
  await browser.close()
  if (!customOut) await rm(out, { recursive: true, force: true })
}
