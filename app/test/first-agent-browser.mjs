import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import path from 'node:path'
import { until } from './harness.js'
import { oneProductFixture } from './one-product-fixture.mjs'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.FIRST_AGENT_EVIDENCE
if (out) await mkdir(out, { recursive: true })
const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, args: ['--no-sandbox'] })

const iris = { id: 'iris', name: 'Iris', face: null, face_slot: 0, starter: true }
const helloThread = {
  id: 't-hello001',
  title: 'Hello',
  default: 'iris',
  pinned: true,
  hello: true,
  unread: 1,
  members: [{ persona: 'iris', engine: null }],
  last: {
    id: 'm1',
    author: 'iris',
    kind: 'message',
    at: '2026-12-27T20:00:00Z',
    text: "Welcome to your Loam! I'm Iris, your first agent.",
  },
}
const helloMessages = [
  {
    id: 'm1',
    author: 'iris',
    kind: 'message',
    preset: true,
    at: '2026-12-27T20:00:00Z',
    text: "Welcome to your Loam! I'm Iris, your first agent.\n\nTell me a bit about what you'd like to do here, or ask me to help you make another agent whenever you're ready.",
  },
]

function json(res, body, status = 200) {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}
function sse(res, event) {
  res.writeHead(200, { 'content-type': 'text/event-stream' })
  res.write(`data: ${JSON.stringify(event)}\n\n`)
}

async function walk(width, theme) {
  const app = await oneProductFixture()
  const context = await browser.newContext({
    viewport: { width, height: width === 390 ? 844 : 900 },
    colorScheme: theme, isMobile: width === 390, hasTouch: width === 390, reducedMotion: 'reduce',
  })
  try {
    let roster = []
    let threads = []
    let archived = []
    let mode = 'fail'
    let newCalls = 0
    let releasePending = null

    const routes = app.routes
    routes['GET /v1/agents'] = (_, res, url) => {
      if (url.searchParams.get('archived') === '1') return json(res, { agents: archived })
      json(res, { agents: roster })
    }
    routes['GET /v1/threads'] = (_, res) => json(res, { threads, agents: roster })
    routes['GET /v1/threads/events'] = (_, res) => sse(res, { type: 'threads.snapshot', threads, agents: roster })
    routes['GET /v1/engineers'] = (_, res) => json(res, {
      engineers: [{ project: 'Loam', platform: true, effective: { provider: 'claude-code' } }],
      default: { effective: { provider: 'claude-code' } },
      applies: 'next job',
    })
    routes['GET /v1/system/reviewer'] = (_, res) => json(res, {
      name: 'Reviewer', on: true, effective: { provider: 'claude-code' },
    })
    routes['GET /v1/system/persona'] = (_, res) => json(res, {
      chosen: null, default: null, effective: null,
    })
    routes['GET /v1/agents/drafts'] = (_, res) => json(res, { drafts: [] })
    routes[`GET /v1/threads/${helloThread.id}`] = (_, res) => json(res, {
      thread: helloThread, messages: helloMessages, has_more: false, turn: null,
    })
    routes[`GET /v1/threads/${helloThread.id}/events`] = (_, res) => sse(res, {
      type: 'thread.snapshot', members: helloThread.members, turns: [],
    })
    routes['POST /v1/agents/new'] = async (_, res) => {
      newCalls += 1
      if (mode === 'fail') {
        return json(res, {
          error: 'Could not set up Iris, your first agent. Tap Try again, or run `loam status` on your server to see what stopped it.',
        }, 500)
      }
      if (mode === 'all-archived') {
        return json(res, {
          error: 'All of your agents are archived. Open Archived here to restore one, then talk with them to make another.',
        }, 409)
      }
      await new Promise(resolve => { releasePending = resolve })
      roster = [iris]
      threads = [helloThread]
      json(res, { ...helloThread, seeded_agent: iris }, 201)
    }

    const page = await context.newPage()
    page.setDefaultTimeout(12000)
    const errors = []
    page.on('pageerror', error => errors.push(error.message))

    const screenshot = async name => {
      await page.evaluate(async () => {
        await document.fonts.ready
        await new Promise(requestAnimationFrame)
        await new Promise(requestAnimationFrame)
      })
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false)
      if (out) await page.screenshot({ path: path.join(out, `${name}-${width}-${theme}.png`), animations: 'disabled' })
    }

    await page.goto(`${app.url}/settings/agents`)
    await page.getByText('No agents are available yet.', { exact: true }).waitFor()
    assert.equal(await page.locator('html').getAttribute('data-theme'), theme)
    await screenshot('empty-agents')

    // 1. Failure state: plain error message, working Try again button, no "Ask agent" handoff.
    const newBtn = page.getByRole('button', { name: 'New agent', exact: true })
    await newBtn.click()
    await page.getByText(/Could not set up Iris, your first agent/).waitFor()
    assert.equal(await page.locator('.ask-agent-btn').count(), 0)
    assert.equal(newCalls, 1)
    await screenshot('first-agent-failed')

    // 2. All-archived 409 state: tells owner to restore one and offers Open Archived.
    mode = 'all-archived'
    archived = [{ id: 'iris', name: 'Iris', face: null, archived: true }]
    await page.getByRole('button', { name: 'Try again', exact: true }).click()
    await page.getByText(/All of your agents are archived/).waitFor()
    assert.equal(newCalls, 2)
    await screenshot('all-archived')
    await page.getByRole('button', { name: 'Open Archived', exact: true }).click()
    await page.getByRole('button', { name: 'Restore Iris', exact: true }).waitFor()
    await page.locator('button.backbtn', { hasText: 'Agents' }).click()
    await page.getByText('No agents are available yet.', { exact: true }).waitFor()

    // 3. Working state + double-tap guard -> opens Hello conversation with Iris.
    archived = []
    mode = 'seed'
    await newBtn.click()
    await until(() => releasePending !== null)
    await page.locator('.agent-setup-status').waitFor()
    assert.equal(await newBtn.isDisabled(), true)
    assert.match(await newBtn.textContent(), /Setting up…/)
    // A second tap while busy must not trigger another POST /v1/agents/new.
    await newBtn.evaluate(btn => btn.click())
    assert.equal(newCalls, 3)
    await screenshot('first-agent-working')

    releasePending()
    await page.waitForURL(`**/threads/${helloThread.id}`)
    await page.getByText(/I'm Iris, your first agent/).waitFor()
    await screenshot('first-agent-hello')

    assert.deepEqual(errors, [])
    console.log(`${width}px ${theme}: empty -> failure -> all-archived -> working (double-tap guarded) -> Hello verified`)
  } finally {
    await context.close()
    await app.close()
  }
}

try {
  for (const width of [390, 1440]) for (const theme of ['light', 'dark']) await walk(width, theme)
} finally {
  await browser.close()
}
