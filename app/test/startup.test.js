import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { once } from 'node:events'
import { cp, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { appAgainst, shut } from './harness.js'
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

test('the local shell opens offline and takes a complete new release on the next launch', { skip: !process.env.LOAM_PLAYWRIGHT }, async t => {
  const { chromium } = await import(process.env.LOAM_PLAYWRIGHT)
  const app = await oneProductFixture()
  t.after(app.close)
  const publicDir = await mkdtemp(join(tmpdir(), 'loam-shell-test-'))
  t.after(() => rm(publicDir, { recursive: true, force: true }))
  await cp(new URL('../public/', import.meta.url), publicDir, { recursive: true })
  const index = join(publicDir, 'index.html')
  await writeFile(index, (await readFile(index, 'utf8')).replace('</head>', '<meta name="test-release" content="next" /></head>'))
  const module = join(publicDir, 'app.js')
  await writeFile(module, (await readFile(module, 'utf8')) + '\n// Next release.\n')
  const next = await appAgainst(app.broker, {}, { publicDir })
  t.after(() => shut(next.server))

  let upstream = app.url, online = true, signedIn = true
  const relay = http.createServer((req, res) => {
    if (!online) return req.destroy()
    if (req.url === '/x/example/') return res.end('Plugin door from the network')
    if (!signedIn) {
      if (req.url === '/portal') return res.end('Sign in at the portal')
      res.writeHead(303, { location: '/portal' }); return res.end()
    }
    const request = http.request(new URL(req.url, upstream), { method: req.method, headers: req.headers }, response => {
      res.writeHead(response.statusCode, response.headers); response.pipe(res)
    })
    request.on('error', () => res.destroy())
    res.on('close', () => request.destroy())
    req.pipe(request)
  })
  relay.listen(0, '127.0.0.1')
  await once(relay, 'listening')
  t.after(() => shut(relay))
  const url = `http://127.0.0.1:${relay.address().port}`
  const browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, args: ['--no-sandbox'] })
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, colorScheme: 'dark' })
  const title = 'A little room for the week', draft = 'Keep this across an offline launch.'
  const row = page => page.locator('button.tt-row').filter({ hasText: title })
  try {
    const first = await context.newPage()
    await first.goto(url)
    await row(first).click()
    await first.locator('.tt-message').first().waitFor()
    await first.locator('#draft').fill(draft)
    await first.waitForFunction(() => navigator.serviceWorker.controller)
    const original = (await fetch(url)).headers.get('x-loam-shell')
    await first.close()

    online = false
    await context.setOffline(true)
    const offline = await context.newPage()
    const home = await offline.goto(url, { waitUntil: 'commit' })
    assert.equal(home.fromServiceWorker(), true)
    await row(offline).click()
    await offline.locator('.tt-message').first().waitFor()
    assert.equal(await offline.locator('#draft').evaluate(node => node.value), draft)
    assert.equal(await offline.getByRole('button', { name: 'Send', exact: true }).isDisabled(), true)
    assert.equal(await offline.locator('html').getAttribute('data-theme'), 'dark')
    const threadLink = await offline.reload({ waitUntil: 'commit' })
    assert.equal(threadLink.fromServiceWorker(), true)
    await offline.waitForFunction(value => document.querySelector('#draft')?.value === value, draft)
    assert.match(offline.url(), /\/threads\/a-quieter-week$/)
    await offline.close()

    online = true
    await context.setOffline(false)
    upstream = next.url
    const expected = (await fetch(next.url)).headers.get('x-loam-shell')
    assert.notEqual(expected, original)
    const returning = await context.newPage()
    await returning.goto(url, { waitUntil: 'commit' })
    await row(returning).waitFor()
    await returning.evaluate(async id => {
      const deadline = performance.now() + 12000
      while (performance.now() < deadline) {
        const saved = await caches.match('/', { cacheName: `loam-shell:${id}` })
        if (saved?.headers.get('x-loam-shell') === id) return
        await new Promise(resolve => setTimeout(resolve, 50))
      }
      throw new Error('The new release was not saved')
    }, expected)
    const launch = await context.newPage()
    const latest = await launch.goto(url, { waitUntil: 'commit' })
    assert.equal(latest.fromServiceWorker(), true)
    assert.equal(await latest.headerValue('x-loam-shell'), expected)
    assert.equal(await launch.locator('meta[name="test-release"]').getAttribute('content'), 'next')
    await row(launch).waitFor()
    const door = await launch.goto(`${url}/x/example/`)
    assert.equal(door.fromServiceWorker(), false)
    assert.equal(await launch.locator('body').textContent(), 'Plugin door from the network')

    signedIn = false
    await launch.goto(url, { waitUntil: 'commit' })
    const signIn = launch.getByRole('link', { name: 'Sign in again', exact: true })
    await signIn.click()
    await launch.waitForURL('**/portal')
    assert.equal(await launch.locator('body').textContent(), 'Sign in at the portal')
    assert.equal(await launch.evaluate(() => localStorage.getItem('loam.chats.launch.v1')), null)
  } finally { await browser.close() }
})
