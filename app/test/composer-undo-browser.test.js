import test from 'node:test'
import assert from 'node:assert/strict'
import { oneProductFixture } from './one-product-fixture.mjs'

test('real composer keys undo a redraw and then undo and redo one word at a time', {
  skip: !process.env.LOAM_PLAYWRIGHT, timeout: 30000,
}, async t => {
  const { chromium } = await import(process.env.LOAM_PLAYWRIGHT)
  const app = await oneProductFixture()
  let browser
  t.after(async () => { await browser?.close(); await app.close() })
  browser = await chromium.launch({ executablePath: process.env.LOAM_CHROME, args: ['--no-sandbox'] })
  const page = await browser.newPage({ serviceWorkers: 'block' })
  await page.route('**/*', route => new URL(route.request().url()).origin === app.url ? route.continue() : route.abort())
  await page.goto(`${app.url}/threads/a-quieter-week`)
  const draft = page.locator('#draft')
  const value = () => draft.evaluate(node => node.value)
  await draft.pressSequentially('one two')
  await draft.press('Shift+Enter')
  assert.equal(await value(), 'one two\n')
  await draft.press('Control+z')
  assert.equal(await value(), 'one two')
  await draft.press('Control+z')
  assert.equal((await value()).replace(/\u00a0/g, ' '), 'one ')
  await draft.press('Control+Shift+z')
  assert.equal(await value(), 'one two')
  await draft.press('Control+y')
  assert.equal(await value(), 'one two\n')
})
