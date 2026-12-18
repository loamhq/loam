// Core browser journey: create a new thread, send a message, receive a
// streamed agent reply, pin/unpin, and archive/find in Archived threads
// across phone (390) and desktop (1440), light and dark.
import assert from 'node:assert/strict'
import { oneProductFixture } from './one-product-fixture.mjs'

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
    const look = { mode, theme: 'latte', size: 100 }
    app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, { phone: look, desktop: look })
    app.routes['GET /v1/plugin-updates'] = (_, res) => json(res, { updates: [], held: [] })
    app.routes['GET /v1/cards'] = (_, res) => json(res, { cards: [] })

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
      await page.goto(app.url, { waitUntil: 'domcontentloaded' })
      await page.locator('.tt-row').first().waitFor()
      await page.waitForFunction((m) => document.documentElement.dataset.theme === m, mode)

      // 1. Start a new thread from Chats and wait for the created thread route
      const prevPath = new URL(page.url()).pathname
      await Promise.all([
        page.waitForResponse((r) => r.url().endsWith('/api/threads') && r.request().method() === 'POST' && r.ok()),
        page.getByRole('button', { name: 'New thread', exact: true }).first().click(),
      ])
      await page.waitForFunction((before) => location.pathname.startsWith('/threads/') && location.pathname !== '/threads/new-thread' && location.pathname !== before, prevPath)
      const threadId = new URL(page.url()).pathname.split('/').pop()
      const draft = page.locator('#draft')
      await draft.waitFor()
      await draft.fill('Plan our weekend hike')
      assert.equal(await draft.inputValue(), 'Plan our weekend hike')

      // 2. Send the first message and wait for it to land in the created thread
      await page.getByRole('button', { name: 'Send', exact: true }).click()
      await page.locator('.tt-message', { hasText: 'Plan our weekend hike' }).waitFor()
      await page.waitForFunction(() => document.querySelector('#draft')?.value === '')
      assert.equal(await draft.inputValue(), '', 'composer clears after send')

      // 3. Stream an agent reply into the open thread
      app.emit(threadId, { type: 'turn.started', thread: threadId, persona: 'sprout', turn: 't-1' })
      app.emit(threadId, { type: 'message.delta', thread: threadId, persona: 'sprout', text: 'Let us take the ridge trail.' })
      await page.locator('.tt-stream').getByText('Let us take the ridge trail.').waitFor()
      const replyMsg = {
        id: 'm-stream-1',
        author: 'sprout',
        kind: 'message',
        at: new Date().toISOString(),
        text: 'Let us take the ridge trail at sunrise.',
      }
      app.emit(threadId, { type: 'message.done', thread: threadId, message: replyMsg })
      app.emit(threadId, { type: 'turn.done', thread: threadId, persona: 'sprout', turn: 't-1' })
      await page.locator('[data-message-id="m-stream-1"]').getByText('Let us take the ridge trail at sunrise.').waitFor()

      // 4. Pin, then archive the thread via thread header menu
      const isPatch = (r, field, value) => {
        if (!r.url().endsWith(`/api/threads/${threadId}`) || r.request().method() !== 'PATCH' || !r.ok()) return false
        try { return r.request().postDataJSON()?.[field] === value } catch { return false }
      }
      const threadActions = page.locator('.tt-head button[aria-label="Thread actions"], .tt-head button[title="Thread actions"]').first()
      await threadActions.click()
      await Promise.all([
        page.waitForResponse((r) => isPatch(r, 'pinned', true)),
        page.getByText('Pin thread', { exact: true }).click(),
      ])
      await page.locator('.tt-header-menu').waitFor({ state: 'detached' })
      await threadActions.click()
      await page.locator('.tt-header-menu').waitFor()
      try {
        await page.getByText('Unpin thread', { exact: true }).waitFor()
      } catch (err) {
        const diag = await page.evaluate(() => {
          const btn = document.querySelector('.tt-head button[aria-label="Thread actions"]')
          const menu = document.querySelector('.tt-header-menu')
          return {
            url: location.pathname,
            ariaExpanded: btn?.getAttribute('aria-expanded') ?? null,
            menuText: menu?.innerText ?? null,
            surfaces: [...document.querySelectorAll('[data-menu-surface]')].map((n) => n.className),
          }
        })
        throw new Error(`${err.message}\n[${width} ${mode}] Unpin diagnostic: ${JSON.stringify(diag)}`)
      }
      await Promise.all([
        page.waitForResponse((r) => isPatch(r, 'archived', true)),
        page.getByText('Archive thread', { exact: true }).click(),
      ])

      // 5. Verify it appears in Archived threads
      if (!wide) {
        const back = page.locator('.tt-head button[aria-label^="Back"]')
        if (await back.count()) await back.first().click()
        await page.locator('.tt-list').waitFor()
      }
      await page.getByRole('button', { name: 'Thread list actions', exact: true }).click()
      await page.getByText('Archived threads', { exact: true }).click()
      await page.getByRole('heading', { name: 'Archived threads', exact: true }).waitFor()
      await page.locator('.tt-row', { hasText: 'Plan our weekend hike' }).waitFor()

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
      assert.equal(overflow, false, `${width} ${mode}: horizontal overflow`)
      assert.deepEqual(errors, [], `${width} ${mode}: uncaught page errors`)
      console.log(`PASS journey-threads ${width} ${mode}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
process.exit(0)
