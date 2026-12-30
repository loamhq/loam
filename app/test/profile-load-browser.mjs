// Real Chromium check of progressive Agent Profile loading (issue #79):
// header and Threads tab open immediately while schedules and live status are
// still in flight; honest waiting words appear in the status line, Schedules
// tab and unloaded Threads tab; per-part failures only error that part and
// retry cleanly; switching agents ignores stale late parts; layout, edit in
// progress, chosen tab and focus survive late arrivals; Settings and side
// panel profiles keep working.
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { profileHost } from './agent-profile-host.mjs'
import { createFakeSchedules } from '../tools/fake-schedules.js'

const { chromium } = await import(process.env.LOAM_PLAYWRIGHT || 'playwright')
const out = process.env.PROFILE_PROGRESSIVE_EVIDENCE || path.join(process.env.TMPDIR || '/tmp', 'agent-profile-progressive')
await mkdir(out, { recursive: true })

function gate() {
  let resolve
  const promise = new Promise(r => { resolve = r })
  return { promise, open: () => resolve() }
}

const app = await profileHost()
const json = (res, body, status = 200) => {
  res.writeHead(status, { 'content-type': 'application/json' })
  res.end(JSON.stringify(body))
}
const schedules = createFakeSchedules(app.f.agents.map(a => a.id))
app.routes['GET /v1/schedules'] = (req, res, url) => json(res, schedules.handleAnswer('GET', '/v1/schedules', url).body)
app.routes['GET /v1/activity'] = (req, res) => json(res, { items: [], jobs: { slots: [], queue: [], landing: [] }, total: 0, next_offset: null })

// Give Quill a distinct schedule and status so agent-switch assertions prove
// Sprout's stale late arrivals never land on Quill.
const quillProfile = app.profiles.get('quill')
quillProfile.schedule = [{
  agent: 'quill', name: 'reflection', kind: 'reflection',
  label: 'Nightly wake', plain: 'Every day at 4:45 AM',
  schedule: 'daily at 04:45 PT', enabled: true,
  next_fire: '2026-11-15T12:45:00Z',
  last_fire: { ts: '2026-11-14T12:45:00Z', outcome: 'ran' },
  file: { root: 'spaces', path: 'quill/crons/reflection.md', exists: true },
}]
quillProfile.status = {
  threads: [], jobs: [{ job: 'quill-job' }], queued: [], run: null,
  next_wake: '2026-11-15T12:45:00Z', box_read: true,
}

// Per-agent gates and fault injection controlled by each test phase.
const controls = {
  sprout: { scheduleGate: null, statusGate: null, failSchedule: false, failStatus: false },
  quill: { scheduleGate: null, statusGate: null, failSchedule: false, failStatus: false },
  threadsGate: null,
}

const origThreadsRoute = app.routes['GET /v1/threads']
app.routes['GET /v1/threads'] = async (req, res, url) => {
  if (controls.threadsGate) await controls.threadsGate.promise
  return origThreadsRoute(req, res, url)
}

for (const [id, p] of app.profiles) {
  app.routes[`GET /v1/agents/${id}`] = async (req, res, url) => {
    const part = url.searchParams.get('part') || ''
    const ctrl = controls[id] || {}
    if (part === 'core') {
      const { schedule: _s, status: _st, ...core } = p
      return json(res, core)
    }
    if (part === 'schedule') {
      if (ctrl.scheduleGate) await ctrl.scheduleGate.promise
      if (ctrl.failSchedule) return json(res, { error: 'Could not read schedules.' }, 500)
      return json(res, { agent: p.agent, schedule: p.schedule })
    }
    if (part === 'status') {
      if (ctrl.statusGate) await ctrl.statusGate.promise
      if (ctrl.failStatus) return json(res, { error: 'Could not read live status.' }, 500)
      return json(res, { agent: p.agent, status: { ...p.status, next_wake: null } })
    }
    // Unsplit full request (legacy behavior): must wait on both slow gates.
    if (ctrl.scheduleGate) await ctrl.scheduleGate.promise
    if (ctrl.statusGate) await ctrl.statusGate.promise
    return json(res, p)
  }
}

const browser = await chromium.launch({
  executablePath: process.env.LOAM_CHROME,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const results = []
try {
  for (const width of [390, 1440]) {
    for (const theme of ['light', 'dark']) {
      const context = await browser.newContext({
        viewport: { width, height: 900 },
        colorScheme: theme,
        isMobile: width === 390,
        hasTouch: width === 390,
      })
      const page = await context.newPage()
      const errors = []
      page.setDefaultTimeout(10000)
      page.on('pageerror', e => errors.push(e.message))
      const tap = locator => width === 390 ? locator.tap() : locator.click()
      const shot = async name => {
        await page.evaluate(() => document.fonts.ready)
        await page.waitForTimeout(180)
        await page.screenshot({ path: path.join(out, `${name}-${width}-${theme}.png`) })
      }

      // 1. Open Sprout's profile while schedules and status are held open.
      controls.sprout.scheduleGate = gate()
      controls.sprout.statusGate = gate()
      controls.sprout.failSchedule = false
      controls.sprout.failStatus = false

      await page.goto(app.url)
      await page.locator('.tt-row').first().waitFor()
      const schedBefore = app.broker.seen.filter(r => r.path === '/v1/schedules').length

      await tap(page.getByRole('button', { name: 'Sprout menu', exact: true }))
      const menu = page.getByRole('dialog', { name: 'Sprout', exact: true })
      await menu.waitFor()
      await tap(menu.getByRole('button', { name: 'Profile', exact: true }))

      // Header, soul quote and Threads tab must appear immediately while gates stay closed.
      await page.locator('.profile-hero .profile-name').waitFor({ timeout: 3000 })
      assert.equal(await page.locator('.profile-hero .profile-name').textContent(), 'Sprout')
      await page.locator('.profile-threads .tt-row').first().waitFor({ timeout: 3000 })
      await page.locator('.profile-soul').waitFor({ timeout: 3000 })

      const waitingStatus = await page.locator('.profile-status').textContent()
      assert.equal(waitingStatus, 'Checking status…')
      assert.doesNotMatch(waitingStatus, /Ready for a new thread/)
      // Opening profile must not trigger a duplicate GET /v1/schedules read.
      assert.equal(app.broker.seen.filter(r => r.path === '/v1/schedules').length, schedBefore)
      await shot('waiting-threads')

      // Schedules tab shows honest waiting words, never "No schedules yet."
      await tap(page.getByRole('tab', { name: 'Schedules', exact: true }))
      await page.locator('.profile-tab-content').getByText('Loading schedules…').waitFor()
      assert.equal(await page.locator('.profile-tab-content').getByText('No schedules yet.').count(), 0)
      await shot('waiting-schedules')

      // Open display name edit, type text, keep focus, and switch back to Threads
      // before releasing both late gates — edit, focus and layout must survive.
      await tap(page.getByRole('tab', { name: 'Threads', exact: true }))
      await page.locator('.profile-threads .tt-row').first().waitFor()
      const tabsIdleBefore = await page.locator('.profile-tabs').boundingBox()
      await tap(page.locator('.profile-hero .profile-name'))
      const editInput = page.locator('#profile-display')
      await editInput.waitFor()
      await editInput.fill('Sprout editing')
      await editInput.focus()
      const tabsEditBefore = await page.locator('.profile-tabs').boundingBox()

      controls.sprout.statusGate.open()
      controls.sprout.scheduleGate.open()

      await page.waitForFunction(() => /Working in 1 thread/.test(document.querySelector('.profile-status')?.textContent || ''))
      await page.waitForFunction(() => /Next wake/.test(document.querySelector('.profile-status')?.textContent || ''))

      // Edit value, focus, and tab-bar position survived the late arrivals.
      assert.equal(await editInput.inputValue(), 'Sprout editing')
      assert.equal(await editInput.evaluate(el => el === document.activeElement), true)
      const tabsEditAfter = await page.locator('.profile-tabs').boundingBox()
      if (width === 1440) {
        assert.ok(Math.abs(tabsEditAfter.y - tabsEditBefore.y) < 1, `unexpected tab jump while editing: ${tabsEditBefore.y} -> ${tabsEditAfter.y}`)
      }
      await tap(page.locator('.profile-editor').getByRole('button', { name: 'Cancel', exact: true }))
      await editInput.waitFor({ state: 'detached' })

      const tabsIdleAfter = await page.locator('.profile-tabs').boundingBox()
      if (width === 1440) {
        assert.ok(Math.abs(tabsIdleAfter.y - tabsIdleBefore.y) < 1, `unexpected tab jump: ${tabsIdleBefore.y} -> ${tabsIdleAfter.y}`)
      }
      await shot('complete-threads')

      await tap(page.getByRole('tab', { name: 'Schedules', exact: true }))
      await page.locator('.profile-tab-content').getByText('Nightly wake').waitFor()
      await shot('complete-schedules')

      assert.deepEqual(errors, [])
      results.push({ width, theme, waitingStatus, errors })
      await context.close()
    }
  }

  // 2. Targeted behavioral checks at 1440 light:
  //    (a) one late read failing + retry (schedule, then status)
  //    (b) switching agents while first agent's late reads are pending
  //    (c) chosen tab survival while late parts land
  //    (d) unloaded chat list shows Loading threads… (never No threads yet)
  //    (e) Settings -> Agents -> Sprout and Side panel profile
  {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: 'light' })
    const page = await context.newPage()
    const errors = []
    page.setDefaultTimeout(10000)
    page.on('pageerror', e => errors.push(e.message))

    // (a1) Schedule read fails, status succeeds -> rest stands, Schedules retries alone
    controls.sprout.scheduleGate = null
    controls.sprout.statusGate = null
    controls.sprout.failSchedule = true
    controls.sprout.failStatus = false
    await page.goto(app.url)
    await page.locator('.tt-row').first().waitFor()
    await page.getByRole('button', { name: 'Sprout menu', exact: true }).click()
    await page.getByRole('dialog', { name: 'Sprout', exact: true }).getByRole('button', { name: 'Profile', exact: true }).click()
    await page.locator('.profile-hero .profile-name').waitFor()
    await page.waitForFunction(() => /Working in 1 thread/.test(document.querySelector('.profile-status')?.textContent || ''))
    await page.locator('.profile-threads .tt-row').first().waitFor()
    await page.getByRole('tab', { name: 'Schedules', exact: true }).click()
    await page.locator('.profile-tab-content').getByText('Could not read schedules.').waitFor()
    assert.equal(await page.locator('.profile-tab-content').getByText('No schedules yet.').count(), 0)
    controls.sprout.failSchedule = false
    const beforeRetry = app.broker.seen.length
    await page.locator('.profile-tab-content').getByRole('button', { name: 'Try again', exact: true }).click()
    await page.locator('.profile-tab-content').getByText('Nightly wake').waitFor()
    const retryPaths = app.broker.seen.slice(beforeRetry).filter(r => r.path === '/v1/agents/sprout').map(r => r.search)
    assert.deepEqual(retryPaths, ['?part=schedule'])

    // (a2) Status read fails, schedule succeeds -> Schedules stands, status retries alone
    controls.sprout.failSchedule = false
    controls.sprout.failStatus = true
    await page.goto(app.url)
    await page.locator('.tt-row').first().waitFor()
    await page.getByRole('button', { name: 'Sprout menu', exact: true }).click()
    await page.getByRole('dialog', { name: 'Sprout', exact: true }).getByRole('button', { name: 'Profile', exact: true }).click()
    await page.locator('.profile-status-error').waitFor()
    assert.match(await page.locator('.profile-status').textContent(), /Could not read live status\./)
    await page.getByRole('tab', { name: 'Schedules', exact: true }).click()
    await page.locator('.profile-tab-content').getByText('Nightly wake').waitFor()
    controls.sprout.failStatus = false
    const beforeStatusRetry = app.broker.seen.length
    await page.locator('.profile-status-retry').click()
    await page.waitForFunction(() => /Working in 1 thread/.test(document.querySelector('.profile-status')?.textContent || ''))
    const statusRetryPaths = app.broker.seen.slice(beforeStatusRetry).filter(r => r.path === '/v1/agents/sprout').map(r => r.search)
    assert.deepEqual(statusRetryPaths, ['?part=status'])

    // (b) Switch from Sprout to Quill while Sprout's late parts are still pending
    controls.sprout.scheduleGate = gate()
    controls.sprout.statusGate = gate()
    controls.sprout.failSchedule = false
    controls.sprout.failStatus = true
    controls.quill.scheduleGate = null
    controls.quill.statusGate = null
    await page.goto(app.url)
    await page.locator('.tt-row').first().waitFor()
    await page.getByRole('button', { name: 'Sprout menu', exact: true }).click()
    await page.getByRole('dialog', { name: 'Sprout', exact: true }).getByRole('button', { name: 'Profile', exact: true }).click()
    await page.locator('.profile-hero .profile-name').waitFor()
    assert.equal(await page.locator('.profile-status').textContent(), 'Checking status…')
    // Switch to Quill before Sprout's gates open
    await page.getByRole('button', { name: 'Quill menu', exact: true }).click()
    await page.getByRole('dialog', { name: 'Quill', exact: true }).getByRole('button', { name: 'Profile', exact: true }).click()
    await page.waitForFunction(() => document.querySelector('.profile-hero .profile-name')?.textContent === 'Quill')
    await page.waitForFunction(() => /1 job running/.test(document.querySelector('.profile-status')?.textContent || ''))
    // Release Sprout's stale schedule (success) and stale status (500 failure)
    controls.sprout.scheduleGate.open()
    controls.sprout.statusGate.open()
    await page.waitForTimeout(200)
    assert.equal(await page.locator('.profile-hero .profile-name').textContent(), 'Quill')
    assert.match(await page.locator('.profile-status').textContent(), /1 job running/)
    assert.equal(await page.locator('.profile-status-error').count(), 0)
    await page.getByRole('tab', { name: 'Schedules', exact: true }).click()
    await page.locator('.profile-tab-content').getByText('Every day at 4:45 AM').waitFor()

    // (c) Chosen tab (Settings) survives late arrivals + plugin fields show immediately
    controls.sprout.scheduleGate = gate()
    controls.sprout.statusGate = gate()
    controls.sprout.failStatus = false
    await page.getByRole('button', { name: 'Sprout menu', exact: true }).click()
    await page.getByRole('dialog', { name: 'Sprout', exact: true }).getByRole('button', { name: 'Profile', exact: true }).click()
    await page.waitForFunction(() => document.querySelector('.profile-hero .profile-name')?.textContent === 'Sprout')
    await page.getByRole('tab', { name: 'Settings', exact: true }).click()
    await page.locator('.profile-tab-content').getByText('Read aloud').waitFor()
    controls.sprout.scheduleGate.open()
    controls.sprout.statusGate.open()
    await page.waitForFunction(() => /Working in 1 thread/.test(document.querySelector('.profile-status')?.textContent || ''))
    assert.equal(await page.getByRole('tab', { name: 'Settings', exact: true }).getAttribute('aria-selected'), 'true')
    await page.locator('.profile-tab-content').getByText('Read aloud').waitFor()

    // (d) Deep-link while GET /v1/threads is held open -> "Loading threads…", never "No threads yet"
    controls.sprout.scheduleGate = null
    controls.sprout.statusGate = null
    controls.threadsGate = gate()
    await page.goto(`${app.url}/panel?kind=profile&id=sprout`)
    await page.locator('.profile-hero .profile-name').waitFor()
    await page.locator('.profile-tab-content').getByText('Loading threads…').waitFor()
    assert.equal(await page.locator('.profile-tab-content').getByText('No threads yet').count(), 0)
    controls.threadsGate.open()
    controls.threadsGate = null
    await page.locator('.profile-threads .tt-row').first().waitFor()

    // (e) Agent profile inside Settings opens immediately while late parts are held
    controls.sprout.scheduleGate = gate()
    controls.sprout.statusGate = gate()
    await page.getByRole('button', { name: 'Settings', exact: true }).first().click()
    await page.locator('.navrow').filter({ hasText: 'Agents' }).first().click()
    await page.locator('.setmain .setrow').filter({ hasText: 'Sprout' }).first().click()
    await page.locator('.setmain .profile-hero .profile-name').waitFor()
    assert.equal(await page.locator('.setmain .profile-status').textContent(), 'Checking status…')
    controls.sprout.scheduleGate.open()
    controls.sprout.statusGate.open()
    await page.waitForFunction(() => /Working in 1 thread/.test(document.querySelector('.setmain .profile-status')?.textContent || ''))

    // (f) Side panel profile opens immediately with Threads from the chat list while late parts are held
    controls.sprout.scheduleGate = gate()
    controls.sprout.statusGate = gate()
    await page.goto(`${app.url}/?side=${encodeURIComponent(JSON.stringify({ kind: 'profile', id: 'sprout' }))}`)
    await page.locator('[data-panel="side"] .profile-hero .profile-name').waitFor()
    assert.equal(await page.locator('[data-panel="side"] .profile-status').textContent(), 'Checking status…')
    await page.locator('[data-panel="side"] .profile-threads .tt-row').first().waitFor()
    controls.sprout.scheduleGate.open()
    controls.sprout.statusGate.open()
    await page.waitForFunction(() => /Working in 1 thread/.test(document.querySelector('[data-panel="side"] .profile-status')?.textContent || ''))

    assert.deepEqual(errors, [])
    await context.close()
  }

  await writeFile(path.join(out, 'results.json'), JSON.stringify({ browser: browser.version(), results }, null, 2) + '\n')
  console.log('PASS: progressive agent profile verified at 390/1440 light/dark, failure/retry, agent switch, tab/edit/focus survival, unloaded threads, Settings profile; no page errors.')
} finally {
  await browser.close()
  await app.close()
}
