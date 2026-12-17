// Core browser journey: browse Files, open a Markdown note, edit & save via
// the core text editor, and delete + Undo restore across phone (390) and
// desktop (1440), light and dark.
import assert from 'node:assert/strict'
import { oneProductFixture } from './one-product-fixture.mjs'
import { deleteHost } from './fixtures/files-delete.js'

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
    const host = deleteHost({ supported: true })
    const writes = []
    Object.assign(app.routes, host.routes)
    app.routes['PUT /v1/files/text'] = (req, res, url, raw) => {
      const body = JSON.parse(raw || '{}')
      writes.push(body)
      host.texts.set(body.path, body.text)
      const entry = host.entries.get(body.path)
      const revision = `sha256:r${writes.length + 1}`
      json(res, { ...entry, text: body.text, revision, saved: true })
    }
    const look = { mode, theme: 'latte', size: 100 }
    app.routes['GET /v1/settings/appearance'] = (_, res) => json(res, { phone: look, desktop: look })
    app.routes['GET /v1/plugins'] = (_, res) => json(res, { plugins: [] })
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
    page.on('dialog', (d) => { errors.push(`unexpected dialog: ${d.message()}`); d.dismiss() })

    try {
      // 1. Navigate to Files -> Your files -> Notes -> plan.md
      await page.goto(`${app.url}/files`, { waitUntil: 'domcontentloaded' })
      await page.waitForFunction((m) => document.documentElement.dataset.theme === m, mode)
      await page.getByText('Your files', { exact: true }).first().click()
      await page.locator('.fs-name').getByText('Notes', { exact: true }).click()
      await page.locator('.fs-name').getByText('plan.md', { exact: true }).click()
      await page.waitForURL('**/files/vault/Notes/plan.md')
      await page.locator('.fs-preview').getByText('The next useful step').waitFor()

      // 2. Switch to Edit mode, edit the note, verify save persists to Preview
      const editBtn = page.getByRole('button', { name: 'Edit', exact: true }).first()
      await editBtn.click()
      const editor = page.locator('textarea.fs-field')
      await editor.waitFor()
      const updated = '# Plan\n\nUpdated note from browser journey.\n'
      await editor.fill(updated)
      await page.keyboard.press('Control+s')
      await page.waitForFunction((n) => true, null)
      await page.locator('.fs-saved').getByText('Saved').waitFor()
      assert.ok(writes.length >= 1, 'PUT /v1/files/text was called')
      assert.equal(writes.at(-1).text, updated)

      await page.getByRole('button', { name: 'Preview', exact: true }).first().click()
      await page.locator('.fs-preview').getByText('Updated note from browser journey.').waitFor()

      // 3. Delete plan.md via This file menu -> confirm -> Undo restore
      await page.getByRole('button', { name: 'This file', exact: true }).click()
      const menu = page.locator('.fs-sheet:popover-open')
      await menu.waitFor()
      await menu.getByRole('button', { name: 'Delete', exact: true }).click()
      const confirm = page.locator('.fs-delete-confirm:popover-open')
      await confirm.waitFor()
      await confirm.getByRole('button', { name: 'Delete file', exact: true }).click()
      await confirm.waitFor({ state: 'detached' })
      await page.getByText('Deleted plan.md.', { exact: true }).waitFor()
      assert.equal(host.entries.has('Notes/plan.md'), false)

      await page.getByRole('button', { name: 'Undo', exact: true }).click()
      await page.getByText('Restored plan.md.', { exact: true }).waitFor()
      assert.equal(host.entries.has('Notes/plan.md'), true)

      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
      assert.equal(overflow, false, `${width} ${mode}: horizontal overflow`)
      assert.deepEqual(errors, [], `${width} ${mode}: uncaught page errors`)
      console.log(`PASS journey-files ${width} ${mode}`)
    } finally {
      await context.close()
      await app.close()
    }
  }
} finally {
  await browser.close()
}
process.exit(0)
