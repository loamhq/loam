import test from 'node:test'
import assert from 'node:assert/strict'
import { oneProductFixture } from './one-product-fixture.mjs'
import { u4Fixture } from './release-u4-fixture.mjs'

test('a returning phone can read and keep typing while the startup reads are held', { skip: !process.env.LOAM_PLAYWRIGHT }, async t => {
  const { chromium } = await import(process.env.LOAM_PLAYWRIGHT)
  const app = await oneProductFixture()
  t.after(app.close)
  const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, args: ['--no-sandbox'] })
  t.after(() => browser.close())
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true })
  const id = 'a-quieter-week'
  const row = page => page.locator('.tt-row').filter({ hasText: 'A little room for the week' })
  const hasDraft = (page, text) => page.waitForFunction(text => document.querySelector('#draft')?.value === text, text)

  const first = await context.newPage()
  await first.goto(app.url)
  await row(first).click()
  await first.locator('.tt-message').first().waitFor()
  await first.evaluate(async () => (await import('/image-view.js')).openImageView([{ src: '/icon-32.png', name: 'Preview' }]))
  await first.locator('.image-view').waitFor()
  await first.keyboard.press('Escape')
  await first.locator('.image-view').waitFor({ state: 'hidden' })
  await first.close()

  let release
  const held = new Promise(resolve => { release = resolve })
  let offline = false
  await context.route('**/api/**', async route => {
    const { pathname } = new URL(route.request().url())
    if (pathname === `/api/threads/${id}` || ['/api/providers', '/api/threads'].includes(pathname)) {
      if (offline) return route.abort()
      await held
    }
    return route.continue()
  })
  const page = await context.newPage()
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  try {
    await page.goto(app.url, { waitUntil: 'domcontentloaded' })
    await row(page).click()
    await page.locator('.tt-message').first().waitFor()
    const draft = page.locator('#draft[contenteditable="true"]')
    await draft.fill('Keep this while the connection is down.')
    await hasDraft(page, 'Keep this while the connection is down.')
    assert.equal(await page.getByRole('button', { name: 'Send', exact: true }).isDisabled(), true)

    offline = true
    release()
    await page.reload({ waitUntil: 'domcontentloaded' })
    await hasDraft(page, 'Keep this while the connection is down.')
    await page.locator('.tt-message').first().waitFor()

    offline = false
    await page.evaluate(() => window.dispatchEvent(new Event('online')))
    await page.getByRole('button', { name: 'Send', exact: true }).waitFor({ state: 'visible' })
    await page.waitForFunction(() => !document.querySelector('.roundsend')?.disabled)
    await hasDraft(page, 'Keep this while the connection is down.')
    assert.deepEqual(errors, [])
    assert.equal(app.broker.seen.some(request => ['POST', 'PUT'].includes(request.method) && request.path.endsWith('/messages')), false)
  } finally { release(); await context.close() }
})

test('a fresh installation still offers setup and opens an untouched Hello', { skip: !process.env.LOAM_PLAYWRIGHT }, async t => {
  const { chromium } = await import(process.env.LOAM_PLAYWRIGHT)
  const app = await u4Fixture({ fresh: true })
  t.after(app.close)
  const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, args: ['--no-sandbox'] })
  t.after(() => browser.close())
  const phone = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true }

  const disconnected = await browser.newPage(phone)
  await disconnected.goto(app.url)
  await disconnected.getByRole('heading', { name: 'Welcome to Loam' }).waitFor()
  assert.equal(await disconnected.getByRole('button', { name: 'Meet your first agent' }).isDisabled(), true)
  await disconnected.close()

  app.u4.providers[0].connected = true
  const connected = await browser.newPage(phone)
  await connected.goto(app.url)
  await connected.locator('.tt-message').filter({ hasText: 'What would you like me to call you?' }).waitFor()
  assert.match(connected.url(), /\/threads\//)
  assert.equal(await connected.locator('#draft[contenteditable="true"]').isVisible(), true)
})
